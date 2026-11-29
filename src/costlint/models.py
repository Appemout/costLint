"""Pydantic v2 schemas for CostLint findings, cost breakdown, and patches."""

from typing import Literal
from pydantic import BaseModel, Field


class Finding(BaseModel):
    """Represents a single cost leak finding."""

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
    estimated_monthly_waste_usd: float = Field(default=0.0, ge=0.0)
    estimated_monthly_savings_usd: float = Field(default=0.0, ge=0.0)


class CostSummary(BaseModel):
    """Aggregated cost summary across all findings."""

    runs_per_month: int = Field(ge=1)
    estimated_current_monthly_usd: float = Field(ge=0.0)
    estimated_optimized_monthly_usd: float = Field(ge=0.0)
    estimated_monthly_savings_usd: float = Field(ge=0.0)
    savings_percentage: float = Field(ge=0.0, le=100.0)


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
    """Complete scan report with findings, costs, and patches."""

    scanned_files: int = Field(ge=0)
    findings: list[Finding] = Field(default_factory=list)
    cost_summary: CostSummary
    patches: list[PatchResult] = Field(default_factory=list)
