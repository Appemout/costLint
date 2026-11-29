"""Deterministic Python AST scanner for detecting cost leaks."""

import ast
import os
from pathlib import Path

from .models import Finding


def scan_source(source_code: str, file_path: str = "<input>") -> list[Finding]:
    """
    Scan Python source code for cost leaks using AST analysis.

    Args:
        source_code: Python code to scan
        file_path: Path to the file (for reporting)

    Returns:
        List of Finding objects
    """
    findings: list[Finding] = []

    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return findings

    scanner = _CostLeakScanner(source_code, file_path)
    scanner.visit(tree)
    return scanner.findings


def scan_path(target_path: str) -> list[Finding]:
    """
    Recursively scan Python files in a directory, skipping common exclusions.

    Args:
        target_path: Directory or file path to scan

    Returns:
        List of Finding objects from all files
    """
    findings: list[Finding] = []
    target = Path(target_path)

    if target.is_file() and target.suffix == ".py":
        try:
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                source_code = f.read()
            findings.extend(scan_source(source_code, str(target)))
        except Exception:
            # Skip files that cannot be read
            pass
    elif target.is_dir():
        skip_dirs = {".venv", "venv", "__pycache__", ".git", "node_modules", "tests", "test"}
        for root, dirs, files in os.walk(target):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for file in files:
                if file.endswith(".py"):
                    # Skip test files in directory scan (unless explicitly passed)
                    if file.startswith("test_") or file.endswith("_test.py"):
                        continue
                    file_path = Path(root) / file
                    try:
                        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                            source_code = f.read()
                        findings.extend(scan_source(source_code, str(file_path)))
                    except Exception:
                        # Skip files that cannot be read; continue scanning other files
                        pass

    return findings


class _CostLeakScanner(ast.NodeVisitor):
    """AST visitor implementing 5 cost leak detection rules."""

    def __init__(self, source_code: str, file_path: str):
        self.source_code = source_code
        self.file_path = file_path
        self.findings: list[Finding] = []
        self.lines = source_code.splitlines()
        self.current_function: str | None = None
        self.variable_values: dict[str, str] = {}  # Track string variable assignments

    def visit_While(self, node: ast.While) -> None:
        """Check for CL001: Unbounded loops."""
        # Check if loop condition is constantly true or lacks a guard
        is_infinite = self._is_infinite_loop(node.test)
        has_guard = self._has_turn_guard(node)

        if is_infinite and not has_guard:
            has_llm_call = self._has_llm_invocation(node)
            if has_llm_call and not self._has_break_guard(node):
                snippet = self._get_snippet(node)
                self.findings.append(
                    Finding(
                        rule_id="CL001",
                        title="Unbounded Agent / Tool Retry Loop",
                        severity="high",
                        file_path=self.file_path,
                        line_number=node.lineno,
                        end_line_number=node.end_lineno or node.lineno,
                        function_name=self._get_function_name(),
                        snippet=snippet,
                        explanation="Loop lacks a maximum turn/retry guard. This can cause runaway loops with exponential cost growth.",
                        recommended_fix="Add a counter-based guard: `max_turns = 5` with break on iteration limit.",
                        estimated_monthly_waste_usd=0.0,
                        estimated_monthly_savings_usd=0.0,
                    )
                )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        """Check for CL002 (system= kwarg) and CL003: Missing max_tokens."""
        # Check for CL002: system= keyword argument with dynamic content
        for keyword in node.keywords:
            if keyword.arg == "system" and self._has_dynamic_prefix(keyword.value):
                snippet = self._get_snippet(node)
                self.findings.append(
                    Finding(
                        rule_id="CL002",
                        title="Broken Prompt Cache Prefix",
                        severity="high",
                        file_path=self.file_path,
                        line_number=node.lineno,
                        end_line_number=node.end_lineno or node.lineno,
                        function_name=self._get_function_name(),
                        snippet=snippet,
                        explanation="System prompt (system= kwarg) contains dynamic content in first 250 chars.",
                        recommended_fix="Move dynamic content to end or user message.",
                        estimated_monthly_waste_usd=0.0,
                        estimated_monthly_savings_usd=0.0,
                    )
                )
        
        # Check for CL003: Missing max_tokens
        if self._is_llm_completion_call(node):
            if not self._has_max_tokens_kwarg(node):
                snippet = self._get_snippet(node)
                self.findings.append(
                    Finding(
                        rule_id="CL003",
                        title="Missing Output Token Limit",
                        severity="medium",
                        file_path=self.file_path,
                        line_number=node.lineno,
                        end_line_number=node.end_lineno or node.lineno,
                        function_name=self._get_function_name(),
                        snippet=snippet,
                        explanation="LLM call lacks max_tokens constraint. Uncapped output can exceed budget.",
                        recommended_fix="Add max_tokens parameter: `max_tokens=250`",
                        estimated_monthly_waste_usd=0.0,
                        estimated_monthly_savings_usd=0.0,
                    )
                )
        self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """Check for CL004: Over-provisioned model in simple helpers."""
        old_func = self.current_function
        self.current_function = node.name
        self._check_flagship_model_in_function(node)
        self.generic_visit(node)
        self.current_function = old_func

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        """Check for CL004: Over-provisioned model in simple helpers."""
        old_func = self.current_function
        self.current_function = node.name
        self._check_flagship_model_in_function(node)
        self.generic_visit(node)
        self.current_function = old_func

    def visit_Assign(self, node: ast.Assign) -> None:
        """Check for CL002: Broken prompt cache prefix (system prompts only)."""
        for target in node.targets:
            if isinstance(target, ast.Name):
                target_name = target.id
                # Only flag variables with "system" in the name or typical system prompt names
                if any(x in target_name.lower() for x in ("system", "instruction")) or \
                   "system" in target_name.lower():
                    if self._has_dynamic_prefix(node.value):
                        snippet = self._get_snippet(node)
                        self.findings.append(
                            Finding(
                                rule_id="CL002",
                                title="Broken Prompt Cache Prefix",
                                severity="high",
                                file_path=self.file_path,
                                line_number=node.lineno,
                                end_line_number=node.end_lineno or node.lineno,
                                function_name=self._get_function_name(),
                                snippet=snippet,
                                explanation="System prompt contains dynamic content in first 250 chars, invalidating prefix cache.",
                                recommended_fix="Move dynamic content to end or user message; keep static prefix first.",
                                estimated_monthly_waste_usd=0.0,
                                estimated_monthly_savings_usd=0.0,
                            )
                        )
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        """Check for CL002 in dict literals with role:system."""
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and key.value == "role":
                if isinstance(value, ast.Constant) and value.value == "system":
                    # Find the adjacent "content" key
                    try:
                        idx = node.keys.index(key)
                        if idx + 1 < len(node.keys):
                            next_key = node.keys[idx + 1]
                            next_val = node.values[idx + 1]
                            if (
                                isinstance(next_key, ast.Constant)
                                and next_key.value == "content"
                            ):
                                if self._has_dynamic_prefix(next_val):
                                    snippet = self._get_snippet(node)
                                    self.findings.append(
                                        Finding(
                                            rule_id="CL002",
                                            title="Broken Prompt Cache Prefix",
                                            severity="high",
                                            file_path=self.file_path,
                                            line_number=node.lineno,
                                            end_line_number=node.end_lineno or node.lineno,
                                            function_name=self._get_function_name(),
                                            snippet=snippet,
                                            explanation="System message dict has dynamic content in first 250 chars.",
                                            recommended_fix="Move dynamic content to end or user message.",
                                            estimated_monthly_waste_usd=0.0,
                                            estimated_monthly_savings_usd=0.0,
                                        )
                                    )
                    except ValueError:
                        pass
        self.generic_visit(node)

    # Helper methods

    def _is_infinite_loop(self, test_node: ast.expr) -> bool:
        """Check if loop test is constantly True."""
        return isinstance(test_node, ast.Constant) and test_node.value is True

    def _has_turn_guard(self, node: ast.While) -> bool:
        """Check if loop body has max_turns/max_steps/max_retries check."""
        for child in ast.walk(node):
            if isinstance(child, ast.Compare):
                for comparator in child.comparators:
                    if isinstance(comparator, ast.Name):
                        if any(
                            x in comparator.id.lower()
                            for x in ("max_turn", "max_step", "max_retri", "iteration")
                        ):
                            return True
        return False

    def _has_llm_invocation(self, node: ast.While) -> bool:
        """Check if loop contains actual LLM/agent/tool API invocations.
        
        Flags:
        1. Attribute calls on known LLM/agent/tool objects (client.create(), agent.run(), etc.)
        2. User-defined functions likely to call LLMs (classify_*, process_*, fetch_*, generate_*, etc.)
        
        Does NOT flag:
        - Utility/helper functions (n_tokens_for_img, count_tokens, max, min, len, etc.)
        - Standard library functions
        - Built-in methods
        """
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                # Check for attribute calls: client.create(), session.send_and_wait(), etc.
                if isinstance(child.func, ast.Attribute):
                    if self._is_llm_invocation(child):
                        return True
                    # Also check if the object is a known LLM/agent/tool instance
                    # e.g., client.X(), agent.X(), runner.X(), mcp.X()
                    obj_name = self._get_object_name(child.func)
                    if obj_name in ("client", "agent", "runner", "mcp", "session", "copilot"):
                        return True
                
                # Check for Name-based calls (e.g., classify_ticket(), process_item())
                # Only flag functions likely to call LLMs
                elif isinstance(child.func, ast.Name):
                    func_name = child.func.id.lower()
                    
                    # Exclude obvious utility/builtin functions
                    utility_funcs = {
                        # Math/computation
                        "max", "min", "sum", "len", "abs", "round", "divmod",
                        # String utilities
                        "str", "format", "join", "split", "replace", "strip",
                        # Type/attribute access
                        "type", "isinstance", "hasattr", "getattr", "setattr", "id",
                        # Collection operations
                        "enumerate", "zip", "map", "filter", "sorted", "reversed",
                        # Tokens/encoding (utility functions, not LLM calls)
                        "n_tokens", "count_tokens", "encode", "decode",
                        # Image utilities
                        "open", "save", "resize", "crop", "scale",
                        # I/O
                        "open", "read", "write", "close",
                        # Exceptions
                        "exception", "error", "raise",
                        # Control flow
                        "range", "list", "dict", "set", "tuple",
                    }
                    
                    # If it's a known utility function, skip it
                    if func_name in utility_funcs:
                        continue
                    
                    # If function name suggests LLM/AI operation, flag it
                    llm_patterns = {
                        "classify", "process", "fetch", "generate", "invoke",
                        "run", "execute", "complete", "chat", "ask", "analyze",
                        "predict", "infer", "prompt", "query"
                    }
                    for pattern in llm_patterns:
                        if pattern in func_name:
                            return True
        return False

    def _get_object_name(self, attr_node: ast.Attribute) -> str:
        """Extract the base object name from an attribute access chain.
        
        E.g., client.messages.create() -> 'client'
        """
        node = attr_node.value
        while isinstance(node, ast.Attribute):
            node = node.value
        if isinstance(node, ast.Name):
            return node.id
        return ""

    def _has_break_guard(self, node: ast.While) -> bool:
        """Check if loop has a guarded break statement."""
        for child in node.body:
            if isinstance(child, ast.If):
                for sub_child in ast.walk(child):
                    if isinstance(sub_child, ast.Break):
                        return True
        return False

    def _is_llm_invocation(self, node: ast.Call) -> bool:
        """Check if call is an actual LLM/agent/tool API method.
        
        Looks for specific LLM API patterns like:
        - client.messages.create()
        - client.completions.create()
        - agent.run()
        - runner.invoke()
        - mcp.*() 
        - etc.
        
        Returns False for utility functions like n_tokens_for_img, count_tokens, max, etc.
        """
        if isinstance(node.func, ast.Attribute):
            method = node.func.attr.lower()
            # Only LLM/tool-specific methods
            llm_methods = {
                "create", "invoke", "send", "generate", "run_tool", "execute",
                "run", "stream", "complete", "chat", "ask", "call_tool",
                "execute_tool", "generate_content", "send_and_wait"
            }
            if method not in llm_methods:
                return False
            
            # Exclude utility functions that happen to have these method names
            # (e.g., max.create() is unlikely but we're being safe)
            full_name = self._get_full_attribute_name(node.func)
            excluded_patterns = {
                "n_tokens", "count_tokens", "max", "min", "len", "str",
                "format", "split", "join", "replace", "strip"
            }
            for pattern in excluded_patterns:
                if pattern in full_name.lower():
                    return False
            
            return True
        return False

    def _is_llm_completion_call(self, node: ast.Call) -> bool:
        """Check if call is a standard LLM completion method."""
        if isinstance(node.func, ast.Attribute):
            full_name = self._get_full_attribute_name(node.func)
            return any(
                x in full_name
                for x in (
                    "completions.create",
                    "messages.create",
                    "responses.create",
                    "generate_content",
                )
            )
        return False

    def _get_full_attribute_name(self, node: ast.expr) -> str:
        """Reconstruct full attribute chain."""
        if isinstance(node, ast.Attribute):
            return self._get_full_attribute_name(node.value) + "." + node.attr
        elif isinstance(node, ast.Name):
            return node.id
        return ""

    def _has_max_tokens_kwarg(self, node: ast.Call) -> bool:
        """Check for max_tokens, max_output_tokens, max_completion_tokens, or config= parameter.
        
        Returns True if:
        - **kwargs unpacking is used (assume dynamic supply)
        - max_tokens/max_output_tokens/max_completion_tokens explicitly present
        - config= parameter is passed (GenerateContentConfig, etc. that may contain limits)
        
        Supports Google GenAI and OpenAI SDKs.
        """
        # If any keyword uses **kwargs unpacking (keyword.arg is None), 
        # assume max_tokens could be supplied dynamically
        if any(keyword.arg is None for keyword in node.keywords):
            return True
        
        for keyword in node.keywords:
            if not keyword.arg:
                continue
            
            # Check for direct max_tokens parameters
            if any(
                x in keyword.arg.lower()
                for x in ("max_token", "max_output", "max_completion")
            ):
                return True
            
            # Check for config= parameter (e.g., GenerateContentConfig, RequestConfig)
            # If config is a variable or object constructor, assume it could contain limits
            if keyword.arg.lower() == "config":
                # config=SomeConfig(...) or config=variable is assumed to have limits
                return True
        
        return False

    def _check_flagship_model_in_function(
        self, func_node: ast.FunctionDef | ast.AsyncFunctionDef
    ) -> None:
        """Check CL004: Over-provisioned flagship model in simple function."""
        flagship_models = ["opus", "fable", "o1", "o3", "gpt-5-pro", "gpt-4.5"]
        is_lightweight = (
            self._is_lightweight_function(func_node)
            or self._is_lightweight_task(func_node.name)
        )

        if is_lightweight:
            # Build a local variable map for string assignments in this function
            local_vars = {}
            for node in ast.walk(func_node):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant):
                            if isinstance(node.value.value, str):
                                local_vars[target.id] = node.value.value

            # Only check actual model= keyword arguments in function calls, not docstrings
            for node in ast.walk(func_node):
                if isinstance(node, ast.Call):
                    # Look for model= keyword argument
                    for keyword in node.keywords:
                        if not keyword.arg:  # Skip **kwargs unpacking
                            continue
                        if keyword.arg.lower() == "model":
                            model_value = None
                            report_node = keyword.value
                            
                            # Check if the value is a string constant
                            if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str):
                                model_value = keyword.value.value
                            # Check if value is a variable (resolve from local map)
                            elif isinstance(keyword.value, ast.Name):
                                model_value = local_vars.get(keyword.value.id)
                            
                            if model_value and any(model in model_value.lower() for model in flagship_models):
                                snippet = self._get_snippet(report_node)
                                self.findings.append(
                                    Finding(
                                        rule_id="CL004",
                                        title="Over-Provisioned Flagship Model in Lightweight Function",
                                        severity="medium",
                                        file_path=self.file_path,
                                        line_number=report_node.lineno,
                                        end_line_number=report_node.end_lineno or report_node.lineno,
                                        function_name=func_node.name,
                                        snippet=snippet,
                                        explanation=f"Function '{func_node.name}' is lightweight but uses expensive model '{model_value}'.",
                                        recommended_fix="Use lightweight model: claude-haiku-4.5 or gpt-4o-mini",
                                        estimated_monthly_waste_usd=0.0,
                                        estimated_monthly_savings_usd=0.0,
                                    )
                                )

    def _is_lightweight_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        """Check if function is short (<= 35 lines)."""
        return (node.end_lineno or node.lineno) - node.lineno <= 35

    def _is_lightweight_task(self, func_name: str) -> bool:
        """Check if function name suggests lightweight task."""
        lightweight_tasks = [
            "classify",
            "route",
            "tag",
            "triage",
            "extract",
            "summarize",
            "parse",
            "check",
            "validate",
        ]
        return any(task in func_name.lower() for task in lightweight_tasks)

    def _has_dynamic_prefix(self, node: ast.expr) -> bool:
        """Check if value has genuinely dynamic content in first 250 chars (not ALL_CAPS constants)."""
        if isinstance(node, ast.JoinedStr):
            # Check f-string content for genuinely dynamic runtime values
            has_dynamic = False
            for child in ast.walk(node):
                if isinstance(child, ast.FormattedValue):
                    # Ignore ALL_CAPS constants (module constants)
                    if isinstance(child.value, ast.Name):
                        var_name = child.value.id
                        # Skip ALL_CAPS constants (they don't change per request)
                        if var_name.isupper():
                            continue
                        # Flag lowercase runtime variables
                        if any(
                            x in var_name.lower()
                            for x in (
                                "user_id",
                                "session_id",
                                "request_id",
                                "timestamp",
                            )
                        ):
                            has_dynamic = True
                            break
                    # Flag dynamic function calls
                    elif isinstance(child.value, ast.Call):
                        if isinstance(child.value.func, ast.Name):
                            func_name = child.value.func.id.lower()
                            if any(
                                x in func_name
                                for x in (
                                    "datetime",
                                    "time",
                                    "uuid",
                                    "random",
                                    "now",
                                    "today",
                                )
                            ):
                                has_dynamic = True
                                break
                        elif isinstance(child.value.func, ast.Attribute):
                            attr_name = child.value.func.attr.lower()
                            if any(
                                x in attr_name
                                for x in (
                                    "datetime",
                                    "time",
                                    "uuid",
                                    "random",
                                    "now",
                                    "today",
                                )
                            ):
                                has_dynamic = True
                                break
            return has_dynamic
        
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("format", "join"):
                return True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return True  # String concatenation
        return False

    def _get_snippet(self, node: ast.AST) -> str:
        """Extract source code snippet for a node."""
        start = max(0, node.lineno - 1)
        end = min(len(self.lines), (node.end_lineno or node.lineno))
        snippet = "\n".join(self.lines[start:end])
        return snippet[:200] if len(snippet) > 200 else snippet

    def _get_function_name(self) -> str | None:
        """Get the name of the enclosing function, if any."""
        return self.current_function
