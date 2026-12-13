"""Pydantic v2 schemas for CostLint findings, reports and patches."""

from typing import Literal
from pydantic import BaseModel, Field


class Finding(BaseModel):
    """A single cost leak finding.

    CostLint reports what it can see in the code and nothing it has to guess: there are
    no dollar amounts. ``facts`` holds details read from the source (the model name, the
    value that breaks the prompt cache, ...), so every claim can be checked by opening
    the file.
    """

    rule_id: Literal["CL001", "CL002", "CL003", "CL004", "CL005"]
    title: str
    severity: Literal["high", "medium", "low"]
    file_path: str
    line_number: int
    end_line_number: int
    function_name: str | None = None
    snippet: str
    explanation: str
    recommended_fix: str
    # What fixing it gains, in general terms (no amounts: those depend on traffic and prices).
    benefit: str = ""
    # How far the rule's findings can be trusted, measured on code CostLint wasn't tuned on
    # (docs/REAL_WORLD_TESTING.md): high, medium, low or unverified.
    confidence: Literal["high", "medium", "low", "unverified"] = "medium"
    # Whether this finding can fail --fail-on / --fail-on-high / the GitHub Action. Low-confidence rules
    # don't block unless `strict` is set.
    blocking: bool = True
    # Human-readable facts read from the code, in display order, e.g.
    # {"Model": "gpt-5.5", "Output limit": "none"}.
    facts: dict[str, str] = Field(default_factory=dict)
    # Rule-specific values the patcher can use, e.g. {"model": "claude-opus-5.5"} for CL004.
    metadata: dict[str, str] = Field(default_factory=dict)


class PatchResult(BaseModel):
    """Result of AI-powered or dry-run code patching."""

    mode: Literal["copilot_sdk", "dry_run", "error"]
    file_path: str
    original_code: str
    patched_code: str
    unified_diff: str
    syntax_valid: bool
    agent_notes: str = ""


class ScanReport(BaseModel):
    """Complete scan report with findings and patches."""

    scanned_files: int = Field(ge=0)
    findings: list[Finding] = Field(default_factory=list)
    # Findings silenced by `# costlint: ignore` comments or the `ignore` setting.
    ignored_findings: int = Field(default=0, ge=0)
    # Findings left out because they are in the baseline (--baseline).
    baseline_findings: int = Field(default=0, ge=0)
    # LLM frameworks CostLint doesn't check yet, with how many scanned files import each.
    # Their calls aren't covered, so an empty result doesn't mean those calls are fine.
    unchecked_frameworks: dict[str, int] = Field(default_factory=dict)
    # Files that couldn't be checked (syntax error, unreadable, ...): path -> reason.
    # They count in scanned_files but have no findings, whatever their code holds.
    skipped_files: dict[str, str] = Field(default_factory=dict)
    patches: list[PatchResult] = Field(default_factory=list)
