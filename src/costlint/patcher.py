"""Copilot SDK Auto-Patcher with dry-run and live refactoring modes."""

import ast
import difflib
import os
from pathlib import Path

from .models import PatchResult


async def generate_patch(
    file_path: str,
    source_code: str,
    findings: list,
    model: str | None = None,
    dry_run: bool = False,
) -> PatchResult:
    """
    Generate a patched version of Python code using dry-run or Copilot SDK mode.

    Args:
        file_path: Path to the original file
        source_code: Original Python source code
        findings: List of Finding objects from scanner
        model: LLM model to use (defaults to lightweight tier)
        dry_run: If True, insert inline comments; if False, use Copilot SDK

    Returns:
        PatchResult with patched code, diff, and validation status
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
    else:
        return await _generate_copilot_patch(
            file_path, source_code, findings, model
        )


def _generate_dry_run_patch(file_path: str, source_code: str, findings: list) -> PatchResult:
    """Generate a dry-run patch with inline TODO comments."""
    lines = source_code.splitlines(keepends=True)
    finding_lines = {f.line_number: f for f in findings}

    # Insert TODO comments above each finding, preserving indentation
    patched_lines = []
    for i, line in enumerate(lines):
        line_num = i + 1
        if line_num in finding_lines:
            finding = finding_lines[line_num]
            # Extract leading indentation from the target line
            leading_spaces = len(line) - len(line.lstrip())
            indent = line[:leading_spaces]
            todo_comment = f"{indent}# TODO(CostLint {finding.rule_id}): {finding.recommended_fix}\n"
            patched_lines.append(todo_comment)
        patched_lines.append(line)

    patched_code = "".join(patched_lines)

    # Validate syntax
    syntax_valid = True
    try:
        ast.parse(patched_code)
    except SyntaxError as e:
        syntax_valid = False

    # Generate unified diff
    unified_diff = "".join(
        difflib.unified_diff(
            source_code.splitlines(keepends=True),
            patched_code.splitlines(keepends=True),
            fromfile=file_path,
            tofile=file_path + " (patched)",
            lineterm="",
        )
    )

    return PatchResult(
        mode="dry_run",
        file_path=file_path,
        original_code=source_code,
        patched_code=patched_code,
        unified_diff=unified_diff,
        syntax_valid=syntax_valid,
        agent_notes=f"Dry-run mode: Added {len(findings)} inline TODO comments for manual review.",
    )


async def _generate_copilot_patch(
    file_path: str,
    source_code: str,
    findings: list,
    model: str | None,
) -> PatchResult:
    """Generate a patch using Copilot SDK with AI refactoring."""
    try:
        import copilot
    except ImportError:
        return PatchResult(
            mode="copilot_sdk",
            file_path=file_path,
            original_code=source_code,
            patched_code=source_code,
            unified_diff="",
            syntax_valid=True,
            agent_notes="Error: copilot SDK not available. Run: pip install microsoft-copilot-sdk",
        )

    # Determine model (prefer lightweight to conserve credits)
    if not model:
        # Support COSTLINT_MODEL environment variable override
        model = os.environ.get("COSTLINT_MODEL", "claude-haiku-4.5")

    # Create Copilot client with async context manager
    # Use mode='coding-agent' which requires auth but is simpler than mode='empty' with session_fs
    try:
        async with copilot.CopilotClient(mode="coding-agent") as client:
            return await _run_copilot_patch(
                client, file_path, source_code, findings, model
            )
    except TypeError as e:
        return PatchResult(
            mode="copilot_sdk",
            file_path=file_path,
            original_code=source_code,
            patched_code=source_code,
            unified_diff="",
            syntax_valid=True,
            agent_notes=f"[TypeError] CopilotClient initialization failed: {str(e)}",
        )
    except Exception as e:
        error_msg = str(e)
        if "not signed in" in error_msg.lower():
            notes = f"[Authentication Error] Session requires Copilot authentication. {error_msg[:150]}"
        elif "json-rpc error" in error_msg.lower():
            notes = f"[JSON-RPC Error] {error_msg[:200]}"
        elif "maxToolTurns" in error_msg:
            notes = f"[Tool Turns Error] Reached maximum tool turns. {error_msg[:150]}"
        else:
            notes = f"[{type(e).__name__}] Copilot SDK initialization error: {error_msg[:200]}"
        
        return PatchResult(
            mode="copilot_sdk",
            file_path=file_path,
            original_code=source_code,
            patched_code=source_code,
            unified_diff="",
            syntax_valid=True,
            agent_notes=notes,
        )


async def _run_copilot_patch(
    client,
    file_path: str,
    source_code: str,
    findings: list,
    model: str,
) -> PatchResult:
    """Execute Copilot refactoring within an active client context."""
    # Build findings summary for the AI
    findings_summary = "\n".join(
        [
            f"- {f.rule_id} ({f.severity}): Line {f.line_number} - {f.title}\n  {f.explanation}\n  Fix: {f.recommended_fix}"
            for f in findings
        ]
    )

    # Create session and send refactoring request with automatic fallback for unavailable models
    original_model = model
    fallback_attempted = False
    
    while True:
        try:
            session = await client.create_session(
                model=model,
                system_message={
                    "mode": "append",
                    "content": """You are a Python code optimization expert specializing in AI cost reduction.
Your task: Refactor the provided Python code to fix the following CostLint findings.
Return ONLY valid, complete Python code that fixes all issues while preserving original business logic.
Do NOT call any tools or read/write files on disk. All code is provided inline below.
Reply ONLY with the complete refactored Python file.
Do not add explanations, comments, or markdown formatting.
Ensure the output is valid Python that passes ast.parse().""",
                },
            )

            prompt = f"""Fix ALL of these CostLint findings in the following Python code:

{findings_summary}

SPECIFIC FIXES REQUIRED:
1. CL001: Replace `while True:` with a bounded loop using a counter. Add `max_turns = 5` with a break condition.
2. CL002: CRITICAL - For CL002, remove the `f` prefix and ALL dynamic expressions (datetime.now(), uuid.uuid4(), request/session IDs, timestamps, etc.) from `SYSTEM_PROMPT` completely. The SYSTEM_PROMPT must become a 100% static string with ZERO dynamic content. Move any dynamic content into the `user` message content inside `messages=[...]` instead. Example: If SYSTEM_PROMPT was `f"Time: {{datetime.now()}} ..."`, remove the f-string and all variables, then add a new line in the user message like `"content": f"Dynamic context: {{datetime.now()}}...\\n\\nActual message..."`.
3. CL003: Add `max_tokens=250` parameter to the LLM API call.
4. CL004: Replace the expensive model (claude-opus-5.5) with a lightweight model like `claude-haiku-5.5`.

Original Code:
```python
{source_code}
```

Do NOT use tools or access the filesystem. Reply ONLY with the complete refactored Python file (no markdown fences, no explanations)."""

            # Send and wait for response (allow more tool turns in case model needs them)
            response = await session.send_and_wait(prompt, max_tool_turns=5)

            if not response:
                raise Exception("No response from Copilot SDK")

            # Extract refactored code from response
            patched_code = _extract_refactored_code(response)

            # Validate syntax
            syntax_valid = True
            try:
                ast.parse(patched_code)
            except SyntaxError as e:
                syntax_valid = False
                # Try once more with error message
                try:
                    error_prompt = f"The refactored code had syntax error: {str(e)}. Please fix it and return only the corrected Python code (no markdown):\n\n{patched_code}"
                    retry_response = await session.send_and_wait(error_prompt, max_tool_turns=3)
                    patched_code = _extract_refactored_code(retry_response)
                    ast.parse(patched_code)
                    syntax_valid = True
                except Exception:
                    syntax_valid = False

            # Generate unified diff
            unified_diff = "".join(
                difflib.unified_diff(
                    source_code.splitlines(keepends=True),
                    patched_code.splitlines(keepends=True),
                    fromfile=file_path,
                    tofile=file_path + " (patched)",
                    lineterm="",
                )
            )

            # Clean up session (async with handles cleanup, but disconnect if needed)
            try:
                session.disconnect()
            except Exception:
                pass

            agent_notes = f"Refactored using {model}. Fixed {len(findings)} findings."
            if fallback_attempted and model == "auto":
                agent_notes += f" [Fallback: original model '{original_model}' was unavailable]"

            return PatchResult(
                mode="copilot_sdk",
                file_path=file_path,
                original_code=source_code,
                patched_code=patched_code,
                unified_diff=unified_diff,
                syntax_valid=syntax_valid,
                agent_notes=agent_notes,
            )

        except Exception as e:
            error_msg = str(e)
            # Check if model is not available and attempt fallback
            if not fallback_attempted and "not available" in error_msg.lower():
                fallback_attempted = True
                model = "auto"
                continue  # Retry with fallback model
            
            # If fallback also failed or other error, return error result
            if "not signed in" in error_msg.lower():
                notes = f"[Authentication Error] Session requires Copilot authentication. {error_msg[:150]}"
            elif "maxToolTurns" in error_msg:
                notes = f"[Tool Turns Error] Reached maximum tool turns. {error_msg[:150]}"
            elif "json-rpc error" in error_msg.lower():
                notes = f"[JSON-RPC Error] {error_msg[:200]}"
            elif isinstance(e, TypeError):
                notes = f"[TypeError] Session or send_and_wait failed: {error_msg[:200]}"
            elif "not available" in error_msg.lower():
                notes = f"[Model Not Available] Model '{original_model}' and fallback 'auto' both unavailable. {error_msg[:150]}"
            else:
                notes = f"[{type(e).__name__}] Copilot SDK patching error: {error_msg[:200]}"
            
            return PatchResult(
                mode="copilot_sdk",
                file_path=file_path,
                original_code=source_code,
                patched_code=source_code,
                unified_diff="",
                syntax_valid=True,
                agent_notes=notes,
            )


def _extract_refactored_code(response) -> str:
    """Extract Python code from Copilot SDK response."""
    # Handle different response object structures
    content = None
    
    # Try response.data.content (newer SDK format)
    if hasattr(response, "data") and hasattr(response.data, "content"):
        content = response.data.content
    # Try response.content
    elif hasattr(response, "content"):
        content = response.content
    # Try response.text
    elif hasattr(response, "text"):
        content = response.text
    # Fallback to string conversion
    else:
        content = str(response)

    if not content:
        return ""

    content = str(content).strip()

    # Remove markdown code fences if present
    if "```python" in content:
        try:
            start = content.index("```python") + len("```python")
            if "```" in content[start:]:
                end = content.index("```", start)
                return content[start:end].strip()
        except (ValueError, IndexError):
            pass

    if "```" in content:
        try:
            start = content.index("```") + len("```")
            if "```" in content[start:]:
                end = content.index("```", start)
                return content[start:end].strip()
        except (ValueError, IndexError):
            pass

    return content.strip()
