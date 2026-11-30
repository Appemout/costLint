"""Deterministic Python AST scanner for detecting cost leaks."""

import ast
import os
import re
from collections.abc import Iterator
from pathlib import Path

from .models import Finding

# Prompt caches key on the leading part of the prompt; dynamic content after this many
# characters is assumed not to break the cacheable prefix (CL002).
PREFIX_WINDOW = 250

SKIP_DIRS = {
    ".venv", "venv", "env", "__pycache__", ".git", "node_modules", "tests", "test",
    ".tox", ".nox", ".mypy_cache", ".pytest_cache", "build", "dist", "site-packages", ".eggs",
}

# --- LLM call detection (CL001, CL004) -------------------------------------------------

# Attribute chains that are unambiguously LLM completion endpoints (also used by CL003).
LLM_ENDPOINTS = ("completions.create", "messages.create", "responses.create", "generate_content")
# Methods that are LLM/agent calls regardless of the object they're called on.
ALWAYS_LLM_METHODS = {"send_and_wait", "generate_content", "call_tool", "run_tool", "execute_tool"}
# Methods that are LLM calls only when the object chain looks LLM-related.
GENERIC_LLM_METHODS = {
    "create", "acreate", "invoke", "ainvoke", "send", "generate", "run", "arun", "stream",
    "complete", "chat", "ask", "execute", "kickoff", "predict",
}
LLM_OBJECT_TOKENS = {
    "client", "agent", "agents", "runner", "llm", "llms", "chat", "chain", "openai",
    "anthropic", "copilot", "mcp", "genai", "gemini", "claude", "gpt", "completions",
    "messages", "responses", "assistant", "crew",
}
NON_LLM_TOKENS = {
    "http", "httpx", "requests", "redis", "db", "sql", "sqlite", "s3", "boto", "boto3", "sqs",
    "kafka", "socket", "smtp", "ftp", "queue", "cursor", "subprocess", "process", "pool",
    "executor", "thread",
}
# Whole-word tokens in a bare function name that suggest it calls an LLM.
LLM_NAME_TOKENS = {
    "classify", "generate", "invoke", "chat", "ask", "predict", "infer", "inference", "prompt",
    "llm", "agent", "summarize", "summarise", "gpt", "claude", "openai", "anthropic", "gemini",
    "copilot", "completion",
}
UTILITY_FUNCS = {
    "max", "min", "sum", "len", "abs", "round", "divmod", "str", "format", "type", "isinstance",
    "hasattr", "getattr", "setattr", "id", "enumerate", "zip", "map", "filter", "sorted",
    "reversed", "range", "list", "dict", "set", "tuple", "print", "open",
}
TURN_GUARD_HINTS = ("max_turn", "max_step", "max_retri", "max_attempt", "max_iter", "iteration")

# --- Dynamic content detection (CL002) -------------------------------------------------

# A name is dynamic if its tokens contain every token of one of these hints.
DYNAMIC_NAME_HINTS = [
    {"timestamp"}, {"now"}, {"today"}, {"uuid"},
    {"user", "id"}, {"session", "id"}, {"request", "id"}, {"trace", "id"},
    {"conversation", "id"}, {"thread", "id"}, {"current", "time"}, {"current", "date"},
]
DYNAMIC_CALL_TOKENS = {
    "now", "utcnow", "today", "time", "uuid", "random", "randint", "choice", "urandom",
    "token", "perf", "monotonic",
}
SYSTEM_KWARGS = {"system", "system_instruction", "system_prompt", "instructions"}

# --- Flagship models (CL004) -----------------------------------------------------------

FLAGSHIP_MODEL_PATTERNS = [
    re.compile(p)
    for p in (
        r"opus",
        r"fable",
        r"gpt-5-pro",
        r"gpt-4\.5",
        r"(?<![a-z0-9])o[13](?![a-z0-9])(?!-mini)",  # o1 / o3 / o1-preview, not o1-mini / gpt-4o
    )
]
LIGHTWEIGHT_NAME_HINTS = (
    "classify", "route", "tag", "triage", "extract", "summarize", "parse", "check", "validate",
)
LIGHTWEIGHT_MAX_LINES = 15

# --- Browser MCP (CL005) ---------------------------------------------------------------

BROWSER_MCP_TOKENS = ("playwright", "puppeteer", "browser", "chrome-devtools", "selenium")


def _tokens(name: str) -> set[str]:
    """Split a dotted/snake_case/camelCase identifier into lowercase word tokens."""
    out: set[str] = set()
    for part in re.split(r"[._\-]+", name):
        for tok in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", part):
            out.add(tok.lower())
    return out


def _full_name(node: ast.expr) -> str:
    """Reconstruct an attribute chain: client.chat.completions.create."""
    if isinstance(node, ast.Attribute):
        base = _full_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call):
        return _full_name(node.func)
    return ""


def _base_name(node: ast.expr) -> str:
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else ""


def _walk_shallow(node: ast.AST) -> Iterator[ast.AST]:
    """Like ast.walk, but doesn't descend into nested functions, classes or lambdas."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        yield child
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(child))


def iter_python_files(target_path: str | Path) -> Iterator[Path]:
    """Yield the Python files CostLint scans for a path.

    An explicitly passed file is always yielded. Directories are walked in sorted order,
    skipping SKIP_DIRS and test files (test_*.py, *_test.py).
    """
    target = Path(target_path)
    if target.is_file():
        if target.suffix == ".py":
            yield target
        return
    if not target.is_dir():
        return
    for root, dirs, files in os.walk(target):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            if name.startswith("test_") or name.endswith("_test.py"):
                continue
            yield Path(root) / name


def scan_source(source_code: str, file_path: str = "<input>") -> list[Finding]:
    """Scan Python source code for cost leaks. Returns [] for code that doesn't parse."""
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return []

    scanner = _CostLeakScanner(source_code, file_path, tree)
    scanner.visit(tree)
    return sorted(scanner.findings, key=lambda f: (f.line_number, f.rule_id))


def scan_path(target_path: str) -> list[Finding]:
    """Scan a file or directory tree (see iter_python_files for what is included)."""
    findings: list[Finding] = []
    for file_path in iter_python_files(target_path):
        try:
            source_code = file_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue  # unreadable file; keep scanning the rest
        findings.extend(scan_source(source_code, str(file_path)))
    return findings


class _CostLeakScanner(ast.NodeVisitor):
    """AST visitor implementing the 5 cost leak detection rules."""

    def __init__(self, source_code: str, file_path: str, tree: ast.Module):
        self.file_path = file_path
        self.findings: list[Finding] = []
        self.lines = source_code.splitlines()
        self.current_function: str | None = None
        self._cl005_lines: set[int] = set()

        # Module-level string constants, used to resolve model names and prompt lengths.
        self.variable_values: dict[str, str] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) \
                    and isinstance(stmt.value.value, str):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        self.variable_values[target.id] = stmt.value.value

        # String statements (docstrings, string "comments") are ignored by CL005.
        self._docstring_ids = {
            id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
            and isinstance(n.value.value, str)
        }

        # Functions in this module that (transitively) make an LLM call, so that a loop
        # calling e.g. `classify_ticket()` is recognised as an LLM loop.
        self.local_llm_functions: set[str] = set()
        funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        changed = True
        while changed:
            changed = False
            for func in funcs:
                if func.name not in self.local_llm_functions and any(
                    isinstance(n, ast.Call) and self._is_llm_call(n) for n in _walk_shallow(func)
                ):
                    self.local_llm_functions.add(func.name)
                    changed = True

    # ------------------------------------------------------------------ visitors

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        old_func = self.current_function
        self.current_function = node.name
        self._check_flagship_model_in_function(node)
        self.generic_visit(node)
        self.current_function = old_func

    def visit_While(self, node: ast.While) -> None:
        self._check_unbounded_loop(node)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self._check_unbounded_loop(node)
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._check_unbounded_loop(node)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if keyword.arg in SYSTEM_KWARGS:
                self._check_prompt_prefix(
                    keyword.value, node,
                    f"System prompt ({keyword.arg}= argument) has dynamic content in its first "
                    f"{PREFIX_WINDOW} characters, so the prompt cache prefix changes on every call.",
                )

        if self._is_llm_completion_call(node) and not self._has_max_tokens_kwarg(node):
            self._add(
                "CL003", "Missing Output Token Limit", "medium", node,
                explanation="LLM call lacks max_tokens constraint. Uncapped output can exceed budget.",
                fix="Add max_tokens parameter: `max_tokens=250`",
            )
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._check_system_assignment(target.id, node.value, node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name) and node.value is not None:
            self._check_system_assignment(node.target.id, node.value, node)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        entries = {
            k.value: v for k, v in zip(node.keys, node.values)
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
        role = entries.get("role")
        content = entries.get("content")
        if isinstance(role, ast.Constant) and role.value in ("system", "developer") and content is not None:
            self._check_prompt_prefix(
                content, node,
                f"System message has dynamic content in its first {PREFIX_WINDOW} characters, "
                "so the prompt cache prefix changes on every call.",
            )
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        """CL005: browser-automation MCP server referenced in config/launch code."""
        value = node.value
        if not isinstance(value, str) or id(node) in self._docstring_ids:
            return
        lowered = value.lower()
        if (
            len(value) <= 120
            and not any(c.isspace() for c in value)
            and "mcp" in lowered
            and any(tok in lowered for tok in BROWSER_MCP_TOKENS)
            and node.lineno not in self._cl005_lines
        ):
            self._cl005_lines.add(node.lineno)
            self._add(
                "CL005", "Stateful Browser MCP Server", "low", node,
                explanation=(
                    f"Browser-automation MCP server '{value}' is configured. Browser MCP tools send "
                    "large page snapshots on every step; if the agent only reads pages, a plain "
                    "HTTP fetch tool uses far fewer tokens."
                ),
                fix="If pages are only read (no clicks/forms/JS), use an HTTP fetch tool (httpx/urllib) instead.",
            )

    # ------------------------------------------------------------------ CL001

    def _check_unbounded_loop(self, node: ast.While | ast.For | ast.AsyncFor) -> None:
        if not self._loop_is_unbounded(node):
            return
        if not any(isinstance(n, ast.Call) and self._is_llm_call(n) for n in _walk_shallow(node)):
            return
        self._add(
            "CL001", "Unbounded Agent / Tool Retry Loop", "high", node,
            explanation="Loop lacks a maximum turn/retry guard. This can cause runaway loops with exponential cost growth.",
            fix="Add a counter-based guard: `max_turns = 5` with break on iteration limit.",
        )

    def _loop_is_unbounded(self, node: ast.While | ast.For | ast.AsyncFor) -> bool:
        if isinstance(node, ast.While):
            test = node.test
            if isinstance(test, ast.Constant):
                if not test.value:
                    return False  # while False / while 0: never runs
            elif any(isinstance(n, ast.Compare) for n in ast.walk(test)):
                return False  # while attempts < max_turns: bounded by its condition
            elif any(isinstance(n, (ast.Call, ast.NamedExpr, ast.Await)) for n in ast.walk(test)):
                return False  # while queue.get(): / while (chunk := read()): the test can change
            else:
                # while not done: / while self.running: is bounded if the body updates the flag
                test_names = {_full_name(n) for n in ast.walk(test) if isinstance(n, (ast.Name, ast.Attribute))}
                if test_names & self._assigned_names(node.body):
                    return False
        else:
            if not self._is_infinite_iterator(node.iter):
                return False  # for x in items / range(n): bounded
        return not self._has_exit(node.body) and not self._has_turn_guard(node)

    @staticmethod
    def _is_infinite_iterator(node: ast.expr) -> bool:
        if not isinstance(node, ast.Call):
            return False
        name = _full_name(node.func)
        if name in ("count", "itertools.count", "cycle", "itertools.cycle", "repeat", "itertools.repeat"):
            return not (name.endswith("repeat") and len(node.args) >= 2)  # repeat(x, n) is bounded
        return name == "iter" and len(node.args) == 2  # iter(callable, sentinel)

    @staticmethod
    def _assigned_names(body: list[ast.stmt]) -> set[str]:
        names: set[str] = set()
        for stmt in body:
            for n in ast.walk(stmt):
                targets: list[ast.expr] = []
                if isinstance(n, ast.Assign):
                    targets = n.targets
                elif isinstance(n, (ast.AugAssign, ast.AnnAssign)):
                    targets = [n.target]
                elif isinstance(n, ast.NamedExpr):
                    targets = [n.target]
                for t in targets:
                    for sub in ast.walk(t):
                        if isinstance(sub, (ast.Name, ast.Attribute)):
                            names.add(_full_name(sub))
        return names

    @staticmethod
    def _has_exit(body: list[ast.stmt]) -> bool:
        """True if the loop body can leave the loop: break, return, raise, or sys.exit()."""
        stack: list[tuple[ast.AST, bool]] = [(stmt, False) for stmt in body]
        while stack:
            node, in_nested_loop = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(node, ast.Break) and not in_nested_loop:
                return True
            if isinstance(node, (ast.Return, ast.Raise)):
                return True
            if isinstance(node, ast.Call) and _full_name(node.func) in ("sys.exit", "exit", "quit", "os._exit"):
                return True
            nested = in_nested_loop or isinstance(node, (ast.For, ast.AsyncFor, ast.While))
            stack.extend((child, nested) for child in ast.iter_child_nodes(node))
        return False

    @staticmethod
    def _has_turn_guard(node: ast.AST) -> bool:
        """A comparison against a max_turns-style name on either side."""
        for child in ast.walk(node):
            if isinstance(child, ast.Compare):
                for operand in [child.left, *child.comparators]:
                    if isinstance(operand, (ast.Name, ast.Attribute)):
                        name = _full_name(operand).lower()
                        if any(h in name for h in TURN_GUARD_HINTS):
                            return True
        return False

    def _is_llm_call(self, node: ast.Call) -> bool:
        func = node.func
        if isinstance(func, ast.Attribute):
            full = _full_name(func)
            if any(endpoint in full for endpoint in LLM_ENDPOINTS):
                return True
            if func.attr in ALWAYS_LLM_METHODS:
                return True
            if _base_name(func) in ("self", "cls") and func.attr in self.local_llm_functions:
                return True
            if func.attr.lower() in GENERIC_LLM_METHODS:
                chain_tokens = _tokens(full.rsplit(".", 1)[0]) if "." in full else set()
                if chain_tokens & NON_LLM_TOKENS:
                    return False
                return bool(chain_tokens & LLM_OBJECT_TOKENS)
            return False
        if isinstance(func, ast.Name):
            if func.id in self.local_llm_functions:
                return True
            if func.id.lower() in UTILITY_FUNCS:
                return False
            return bool(_tokens(func.id) & LLM_NAME_TOKENS)
        return False

    # ------------------------------------------------------------------ CL002

    def _check_system_assignment(self, name: str, value: ast.expr, node: ast.AST) -> None:
        lowered = name.lower()
        if "system" in lowered or "instruction" in lowered:
            self._check_prompt_prefix(
                value, node,
                f"System prompt has dynamic content in its first {PREFIX_WINDOW} characters, "
                "invalidating the prompt cache prefix on every call.",
            )

    def _check_prompt_prefix(self, value: ast.expr, node: ast.AST, explanation: str) -> None:
        offset = self._dynamic_offset(value)
        if offset is not None and offset < PREFIX_WINDOW:
            self._add(
                "CL002", "Broken Prompt Cache Prefix", "high", node,
                explanation=explanation,
                fix="Move dynamic content (times, IDs) to the end of the prompt or into the user message; keep the prefix static.",
            )

    def _dynamic_offset(self, node: ast.expr) -> int | None:
        """Character offset of the first dynamic content in a string expression, or None."""
        if isinstance(node, ast.Constant):
            return None
        if isinstance(node, ast.JoinedStr):
            offset = 0
            for part in node.values:
                if isinstance(part, ast.Constant):
                    offset += len(str(part.value))
                elif isinstance(part, ast.FormattedValue):
                    if self._is_dynamic_expr(part.value):
                        return offset
                    offset += self._static_len(part.value)
            return None
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self._dynamic_offset(node.left)
            if left is not None:
                return left
            right = self._dynamic_offset(node.right)
            return None if right is None else self._static_len(node.left) + right
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            if not self._is_dynamic_expr(node.right):
                return None
            return self._placeholder_offset(node.left, "%")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "format":
                args = [*node.args, *(k.value for k in node.keywords)]
                if not any(self._is_dynamic_expr(a) for a in args):
                    return None
                return self._placeholder_offset(node.func.value, "{")
            if node.func.attr == "join":
                return 0 if any(self._is_dynamic_expr(a) for a in node.args) else None
        return 0 if self._is_dynamic_expr(node) else None

    @staticmethod
    def _placeholder_offset(template: ast.expr, marker: str) -> int:
        if isinstance(template, ast.Constant) and isinstance(template.value, str):
            return max(template.value.find(marker), 0)
        return 0

    def _static_len(self, node: ast.expr) -> int:
        """Length of a static string expression when known (unknown counts as 0)."""
        if isinstance(node, ast.Constant):
            return len(str(node.value))
        if isinstance(node, ast.Name):
            return len(self.variable_values.get(node.id, ""))
        if isinstance(node, ast.JoinedStr):
            return sum(
                len(str(p.value)) if isinstance(p, ast.Constant) else self._static_len(p.value)
                for p in node.values
                if isinstance(p, (ast.Constant, ast.FormattedValue))
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self._static_len(node.left) + self._static_len(node.right)
        return 0

    @staticmethod
    def _name_is_dynamic(name: str) -> bool:
        if name.isupper():
            return False  # ALL_CAPS module constant
        toks = _tokens(name)
        return any(hint <= toks for hint in DYNAMIC_NAME_HINTS)

    def _is_dynamic_expr(self, node: ast.AST | None) -> bool:
        """True if the expression's value changes per request (times, IDs, randomness)."""
        if node is None or isinstance(node, ast.Constant):
            return False
        if isinstance(node, ast.Name):
            return self._name_is_dynamic(node.id)
        if isinstance(node, ast.Attribute):
            if _base_name(node).isupper():
                return False  # CONFIG.value
            return self._name_is_dynamic(node.attr) or self._is_dynamic_expr(node.value)
        if isinstance(node, ast.Call):
            func_name = node.func.attr if isinstance(node.func, ast.Attribute) else _full_name(node.func)
            if _tokens(func_name) & DYNAMIC_CALL_TOKENS:
                return True
            if isinstance(node.func, ast.Attribute) and self._is_dynamic_expr(node.func.value):
                return True  # datetime.now().isoformat()
            return any(self._is_dynamic_expr(a) for a in [*node.args, *(k.value for k in node.keywords)])
        if isinstance(node, ast.Subscript):
            key = node.slice
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and self._name_is_dynamic(key.value):
                return True
            return self._is_dynamic_expr(node.value)
        if isinstance(node, ast.JoinedStr):
            return any(self._is_dynamic_expr(p.value) for p in node.values if isinstance(p, ast.FormattedValue))
        if isinstance(node, ast.FormattedValue):
            return self._is_dynamic_expr(node.value)
        if isinstance(node, ast.BinOp):
            return self._is_dynamic_expr(node.left) or self._is_dynamic_expr(node.right)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(self._is_dynamic_expr(e) for e in node.elts)
        if isinstance(node, ast.Dict):
            return any(self._is_dynamic_expr(v) for v in node.values)
        if isinstance(node, ast.IfExp):
            return self._is_dynamic_expr(node.body) or self._is_dynamic_expr(node.orelse)
        return False

    # ------------------------------------------------------------------ CL003

    @staticmethod
    def _is_llm_completion_call(node: ast.Call) -> bool:
        if isinstance(node.func, ast.Attribute):
            full = _full_name(node.func)
            return any(endpoint in full for endpoint in LLM_ENDPOINTS)
        return False

    @staticmethod
    def _has_max_tokens_kwarg(node: ast.Call) -> bool:
        """True if an output limit is (or may be) supplied.

        Covers max_tokens / max_output_tokens / max_completion_tokens, a config= object
        (e.g. Google GenerateContentConfig), and **kwargs unpacking.
        """
        for keyword in node.keywords:
            if keyword.arg is None:
                return True  # **kwargs may carry the limit
            arg = keyword.arg.lower()
            if any(x in arg for x in ("max_token", "max_output", "max_completion")):
                return True
            if arg == "config":
                return True
        return False

    # ------------------------------------------------------------------ CL004

    def _check_flagship_model_in_function(self, func: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        body_nodes = list(_walk_shallow(func))
        llm_calls = sum(1 for n in body_nodes if isinstance(n, ast.Call) and self._is_llm_call(n))
        has_loop = any(isinstance(n, (ast.For, ast.AsyncFor, ast.While)) for n in body_nodes)
        length = (func.end_lineno or func.lineno) - func.lineno
        name_hint = any(hint in func.name.lower() for hint in LIGHTWEIGHT_NAME_HINTS)
        if not (name_hint or (length <= LIGHTWEIGHT_MAX_LINES and llm_calls == 1 and not has_loop)):
            return

        local_vars = dict(self.variable_values)
        for n in body_nodes:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                for target in n.targets:
                    if isinstance(target, ast.Name):
                        local_vars[target.id] = n.value.value

        for n in body_nodes:
            if not isinstance(n, ast.Call):
                continue
            for keyword in n.keywords:
                if keyword.arg is None or keyword.arg.lower() != "model":
                    continue
                value = keyword.value
                model = None
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    model = value.value
                elif isinstance(value, ast.Name):
                    model = local_vars.get(value.id)
                if model and any(p.search(model.lower()) for p in FLAGSHIP_MODEL_PATTERNS):
                    self._add(
                        "CL004", "Over-Provisioned Flagship Model in Lightweight Function", "medium", value,
                        function_name=func.name,
                        explanation=f"Function '{func.name}' is lightweight but uses expensive model '{model}'.",
                        fix="Use lightweight model: claude-haiku-4.5 or gpt-4o-mini",
                        metadata={"model": model},
                    )

    # ------------------------------------------------------------------ helpers

    def _add(
        self,
        rule_id: str,
        title: str,
        severity: str,
        node: ast.AST,
        *,
        explanation: str,
        fix: str,
        function_name: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> None:
        self.findings.append(
            Finding(
                rule_id=rule_id,
                title=title,
                severity=severity,
                file_path=self.file_path,
                line_number=node.lineno,
                end_line_number=node.end_lineno or node.lineno,
                function_name=function_name or self.current_function,
                snippet=self._get_snippet(node),
                explanation=explanation,
                recommended_fix=fix,
                metadata=metadata or {},
            )
        )

    def _get_snippet(self, node: ast.AST) -> str:
        start = max(0, node.lineno - 1)
        end = min(len(self.lines), node.end_lineno or node.lineno)
        snippet = "\n".join(self.lines[start:end])
        return snippet[:200]
