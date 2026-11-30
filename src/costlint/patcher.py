"""Copilot SDK auto-patcher with dry-run and live refactoring modes.

Live mode sends one file plus instructions generated from its findings to a Copilot
session, validates the reply with ast.parse() (one repair retry), and falls back to
dry-run TODO comments whenever the AI path can't produce valid code.
"""

import ast
import difflib
import os
import sys

from .models import Finding, PatchResult

DEFAULT_MODEL = "claude-haiku-4.5"
FALLBACK_MODEL = "auto"
MAX_AI_LINES = 250  # files longer than this are not sent to the model
SEND_TIMEOUT_SECONDS = 180.0

SYSTEM_PROMPT = """You are a Python code optimization expert specializing in AI cost reduction.
Refactor the provided Python file to fix ONLY the listed CostLint findings, preserving all other behaviour.
Do NOT call any tools or read/write files; everything you need is in the message.
Reply with the complete refactored Python file only: no explanations, no markdown fences.
The output must pass ast.parse()."""

FIX_TEMPLATES = {
    "CL001": (
        "the loop has no attempt limit. Bound it with a counter (e.g. `max_turns = 5`) and "
        "stop when the limit is reached; keep its other behaviour unchanged."
    ),
    "CL002": (
        "the system prompt contains per-request values (timestamps, IDs, random values) in its "
        "first 250 characters. Keep the information but move it out of the prefix: put it at the "
        "END of the system prompt (after all static text), or into the user message if that is "
        "built in this file. Never delete the values; the model may rely on them."
    ),
    "CL003": (
        "the LLM call has no output limit. Add `max_tokens` (or this SDK's equivalent "
        "output-limit parameter) sized to the reply the code expects, so legitimate output is "
        "never truncated: small (e.g. 50-300) for labels, yes/no or short JSON; large (e.g. "
        "4096-16384) for documents, translations or code. If unsure, choose the larger value."
    ),
    "CL004": (
        "`{model}` is a flagship model used for a lightweight task. Replace it with the "
        "lightweight model `{replacement}`."
    ),
    "CL005": (
        "a browser-automation MCP server is configured. Only if the code just reads pages "
        "(no clicks, forms or JavaScript), replace it with a plain HTTP fetch; otherwise leave it."
    ),
}


def suggest_lightweight_model(model: str) -> str:
    lowered = model.lower()
    if "claude" in lowered or "opus" in lowered or "fable" in lowered:
        return "claude-haiku-4.5"
    if "gemini" in lowered:
        return "gemini-2.5-flash"
    return "gpt-4o-mini"


def build_fix_instructions(findings: list[Finding]) -> str:
    """One numbered instruction per finding, generated from what was actually detected."""
    lines = []
    for i, f in enumerate(sorted(findings, key=lambda x: (x.line_number, x.rule_id)), start=1):
        model = f.metadata.get("model", "the current model")
        detail = FIX_TEMPLATES.get(f.rule_id, f.recommended_fix).format(
            model=model, replacement=suggest_lightweight_model(model)
        )
        where = f"line {f.line_number}" + (f" (in `{f.function_name}`)" if f.function_name else "")
        lines.append(f"{i}. {f.rule_id} at {where}: {detail}")
    return "\n".join(lines)


def build_prompt(source_code: str, findings: list[Finding]) -> str:
    return (
        "Fix these CostLint findings, and nothing else, in the Python file below:\n\n"
        f"{build_fix_instructions(findings)}\n\n"
        "Original file:\n```python\n"
        f"{source_code}\n```\n\n"
        "Reply ONLY with the complete refactored Python file (no markdown fences, no explanations)."
    )


async def generate_patch(
    file_path: str,
    source_code: str,
    findings: list,
    model: str | None = None,
    dry_run: bool = False,
) -> PatchResult:
    """Generate a patched version of Python code using dry-run or Copilot SDK mode.

    Args:
        file_path: Path of the file (used in the diff header)
        source_code: Original Python source code
        findings: Finding objects for this file
        model: Copilot model (default: $COSTLINT_MODEL or claude-haiku-4.5)
        dry_run: If True, insert TODO comments instead of calling Copilot

    Returns:
        PatchResult with patched code, diff and validation status
    """
    if not findings:
        return PatchResult(
            mode="dry_run",
            file_path=file_path,
            original_code=source_code,
            patched_code=source_code,
            unified_diff="",
            syntax_valid=True,
            agent_notes="No findings; no patching needed.",
        )

    if dry_run:
        return _generate_dry_run_patch(file_path, source_code, findings)

    line_count = len(source_code.splitlines())
    if line_count > MAX_AI_LINES:
        return _generate_dry_run_patch(
            file_path, source_code, findings,
            note=(
                f"File has {line_count} lines (limit {MAX_AI_LINES}), so it was not sent to "
                "Copilot. Added TODO comments instead."
            ),
        )

    return await _generate_copilot_patch(file_path, source_code, findings, model)


def _unified_diff(file_path: str, original: str, patched: str) -> str:
    """Unified diff that `git apply` / `patch` accept, including files without a final newline."""
    out = []
    for line in difflib.unified_diff(
        original.splitlines(keepends=True),
        patched.splitlines(keepends=True),
        fromfile=file_path,
        tofile=file_path + " (patched)",
    ):
        out.append(line)
        if not line.endswith("\n"):
            out.append("\n\\ No newline at end of file\n")
    return "".join(out)


def _is_valid_python(code: str) -> bool:
    if not code.strip():
        return False  # ast.parse("") succeeds, but an empty reply is not a valid patch
    try:
        ast.parse(code)
    except SyntaxError:
        return False
    return True


def _generate_dry_run_patch(
    file_path: str, source_code: str, findings: list, note: str | None = None
) -> PatchResult:
    """Insert a TODO comment above each finding's line, preserving indentation."""
    by_line: dict[int, list] = {}
    for f in sorted(findings, key=lambda x: x.rule_id):
        by_line.setdefault(f.line_number, []).append(f)

    patched_lines = []
    for line_num, line in enumerate(source_code.splitlines(keepends=True), start=1):
        indent = line[: len(line) - len(line.lstrip())]
        for f in by_line.get(line_num, []):
            patched_lines.append(f"{indent}# TODO(CostLint {f.rule_id}): {f.recommended_fix}\n")
        patched_lines.append(line)
    patched_code = "".join(patched_lines)

    summary = f"Dry-run mode: Added {len(findings)} inline TODO comments for manual review."
    return PatchResult(
        mode="dry_run",
        file_path=file_path,
        original_code=source_code,
        patched_code=patched_code,
        unified_diff=_unified_diff(file_path, source_code, patched_code),
        syntax_valid=_is_valid_python(patched_code),
        agent_notes=f"{note} {summary}" if note else summary,
    )


def _deny_all_permissions(request, invocation):
    """The patcher never needs tools; refuse every permission request."""
    from copilot.rpc import PermissionDecisionReject

    return PermissionDecisionReject(feedback="CostLint's patcher does not allow tool use. Reply with code only.")


def _describe_error(e: Exception) -> str:
    msg = str(e)
    lowered = msg.lower()
    if "not signed in" in lowered or "auth" in lowered:
        return f"[Authentication Error] Copilot authentication required (run `copilot login`). {msg[:150]}"
    if "not available" in lowered:
        return f"[Model Not Available] {msg[:150]}"
    if "maxtoolturns" in lowered:
        return f"[Tool Turns Error] {msg[:150]}"
    if "json-rpc" in lowered:
        return f"[JSON-RPC Error] {msg[:200]}"
    return f"[{type(e).__name__}] {msg[:200]}"


async def _generate_copilot_patch(
    file_path: str, source_code: str, findings: list, model: str | None
) -> PatchResult:
    """Patch with Copilot; any failure falls back to a dry-run patch with an explanation."""
    try:
        import copilot
    except ImportError:
        if sys.version_info < (3, 11):
            note = "Live patching needs Python 3.11+ (Copilot SDK requirement); added TODO comments instead."
        else:
            note = "Copilot SDK not installed (pip install \"costlint[ai]\"); added TODO comments instead."
        return _generate_dry_run_patch(file_path, source_code, findings, note=note)

    model = model or os.environ.get("COSTLINT_MODEL") or DEFAULT_MODEL
    try:
        async with copilot.CopilotClient(mode="coding-agent") as client:
            return await _run_copilot_patch(client, file_path, source_code, findings, model)
    except Exception as e:
        return _generate_dry_run_patch(
            file_path, source_code, findings,
            note=f"{_describe_error(e)} Live patch failed; added TODO comments instead.",
        )


async def _run_copilot_patch(client, file_path: str, source_code: str, findings: list, model: str) -> PatchResult:
    """Run one refactoring session, retrying once with model="auto" if the model is unavailable."""
    requested_model = model
    try:
        session = await client.create_session(
            model=model,
            system_message={"mode": "append", "content": SYSTEM_PROMPT},
            permissions={"on_request": _deny_all_permissions},
        )
    except Exception as e:
        if "not available" not in str(e).lower() or model == FALLBACK_MODEL:
            raise
        model = FALLBACK_MODEL
        session = await client.create_session(
            model=model,
            system_message={"mode": "append", "content": SYSTEM_PROMPT},
            permissions={"on_request": _deny_all_permissions},
        )

    try:
        response = await session.send_and_wait(
            build_prompt(source_code, findings), max_tool_turns=2, timeout=SEND_TIMEOUT_SECONDS
        )
        patched_code = _extract_refactored_code(response)
        repaired = False

        if not _is_valid_python(patched_code):
            error = "empty reply"
            if patched_code.strip():
                try:
                    ast.parse(patched_code)
                except SyntaxError as e:
                    error = f"line {e.lineno}: {e.msg}"
            retry = await session.send_and_wait(
                f"Your reply was not valid Python ({error}). Return only the corrected, complete "
                f"Python file (no markdown):\n\n{patched_code}",
                max_tool_turns=2,
                timeout=SEND_TIMEOUT_SECONDS,
            )
            patched_code = _extract_refactored_code(retry)
            repaired = True

        if not _is_valid_python(patched_code):
            return _generate_dry_run_patch(
                file_path, source_code, findings,
                note=f"{model} returned invalid Python twice; added TODO comments instead.",
            )
        # Model replies are stripped; keep the original file's trailing newline.
        if source_code.endswith("\n") and not patched_code.endswith("\n"):
            patched_code += "\n"
    finally:
        try:
            await session.disconnect()
        except Exception:
            pass

    notes = f"Refactored using {model}. Addressed {len(findings)} finding(s)."
    if repaired:
        notes += " (Syntax repaired on retry.)"
    if model != requested_model:
        notes += f" [Fallback: requested model '{requested_model}' was unavailable]"
    return PatchResult(
        mode="copilot_sdk",
        file_path=file_path,
        original_code=source_code,
        patched_code=patched_code,
        unified_diff=_unified_diff(file_path, source_code, patched_code),
        syntax_valid=True,
        agent_notes=notes,
    )


def _extract_refactored_code(response) -> str:
    """Extract Python code from a Copilot SDK response event."""
    if response is None:
        return ""
    if hasattr(response, "data") and hasattr(response.data, "content"):
        content = response.data.content
    elif hasattr(response, "content"):
        content = response.content
    elif hasattr(response, "text"):
        content = response.text
    else:
        content = str(response)
    if not content:
        return ""

    content = str(content).strip()
    for fence in ("```python", "```py", "```"):
        start = content.find(fence)
        if start == -1:
            continue
        start += len(fence)
        end = content.find("```", start)
        if end != -1:
            return content[start:end].strip("\r\n")
    return content
