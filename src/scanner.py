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
        with open(target, "r", encoding="utf-8") as f:
            source_code = f.read()
        findings.extend(scan_source(source_code, str(target)))
    elif target.is_dir():
        skip_dirs = {".venv", "venv", "__pycache__", ".git", "node_modules"}
        for root, dirs, files in os.walk(target):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for file in files:
                if file.endswith(".py"):
                    file_path = Path(root) / file
                    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                        source_code = f.read()
                    findings.extend(scan_source(source_code, str(file_path)))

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
        """Check for CL003: Missing max_tokens."""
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
        """Check for CL002: Broken prompt cache prefix."""
        for target in node.targets:
            if isinstance(target, ast.Name):
                target_name = target.id
                if any(x in target_name.lower() for x in ("prompt", "instruction")):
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
        """Check if loop contains LLM/tool calls or calls to functions that might call LLMs."""
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                # Direct LLM API calls (e.g., client.create(), session.send_and_wait())
                if self._is_llm_invocation(child):
                    return True
                # Calls to functions that might invoke LLMs (e.g., classify_ticket())
                # Conservative: treat any non-builtin function call as potentially LLM-related
                if isinstance(child.func, ast.Name):
                    func_name = child.func.id
                    # Exclude obvious non-LLM builtins
                    builtin_funcs = {
                        "print", "len", "str", "int", "float", "bool", "list", "dict",
                        "set", "tuple", "range", "enumerate", "zip", "map", "filter",
                        "isinstance", "type", "getattr", "setattr", "hasattr", "open",
                        "Exception", "ValueError", "TypeError", "KeyError", "IndexError"
                    }
                    if func_name not in builtin_funcs:
                        return True
        return False

    def _has_break_guard(self, node: ast.While) -> bool:
        """Check if loop has a guarded break statement."""
        for child in node.body:
            if isinstance(child, ast.If):
                for sub_child in ast.walk(child):
                    if isinstance(sub_child, ast.Break):
                        return True
        return False

    def _is_llm_invocation(self, node: ast.Call) -> bool:
        """Check if call is LLM-related."""
        if isinstance(node.func, ast.Attribute):
            method = node.func.attr.lower()
            return any(
                x in method
                for x in (
                    "create",
                    "invoke",
                    "send",
                    "generate",
                    "run_tool",
                    "execute",
                )
            )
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
        """Check for max_tokens, max_output_tokens, max_completion_tokens."""
        for keyword in node.keywords:
            if any(
                x in keyword.arg.lower()
                for x in ("max_token", "max_output", "max_completion")
            ):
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
                        if keyword.arg and keyword.arg.lower() == "model":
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
                                        recommended_fix="Use lightweight model: claude-haiku-5.5 or gpt-4-mini",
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
        """Check if value has dynamic content in first 250 chars."""
        if isinstance(node, ast.JoinedStr):
            return True  # f-strings are dynamic
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ("format", "join"):
                return True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return True  # String concatenation
        # Check for dynamic variable names in JoinedStr values
        for child in ast.walk(node):
            if isinstance(child, ast.FormattedValue):
                if isinstance(child.value, ast.Call):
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
                            return True
                elif isinstance(child.value, ast.Name):
                    var_name = child.value.id.lower()
                    if any(
                        x in var_name
                        for x in (
                            "user_id",
                            "session_id",
                            "request_id",
                            "timestamp",
                        )
                    ):
                        return True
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
