"""Illustrative monthly cost model for CostLint findings.

Every number used here lives in DEFAULT_ASSUMPTIONS and can be overridden with a JSON
file (``costlint scan --pricing my_pricing.json``). See docs/COST_MODEL.md for the
formula behind each rule.
"""

import copy
import json
from pathlib import Path
from typing import Any

from .models import CostSummary, Finding

DEFAULT_ASSUMPTIONS: dict[str, Any] = {
    # USD per 1M tokens for three generic tiers (not specific vendor prices).
    "pricing_per_million_tokens": {
        "flagship": {"input": 4.00, "output": 20.00},
        "standard": {"input": 2.00, "output": 10.00},
        "lightweight": {"input": 0.10, "output": 0.50},
    },
    "rules": {
        # A share of runs hit a long retry spiral; a turn cap removes most of it.
        "CL001": {
            "tier": "standard",
            "incident_rate": 0.01,
            "input_tokens_per_incident": 30_000,
            "output_tokens_per_incident": 3_000,
            "recoverable_fraction": 0.70,
        },
        # The static prompt is re-billed at full price instead of the cached rate.
        "CL002": {
            "tier": "standard",
            "static_prompt_tokens": 3_500,
            "cache_discount": 0.85,
        },
        # Average uncapped output vs. the recommended cap; the excess is removed by the cap.
        "CL003": {
            "tier": "standard",
            "uncapped_output_tokens": 900,
            "capped_output_tokens": 250,
        },
        # Same call on a flagship vs. a lightweight model.
        "CL004": {
            "from_tier": "flagship",
            "to_tier": "lightweight",
            "input_tokens": 1_500,
            "output_tokens": 300,
        },
        # Browser MCP page snapshots vs. plain HTTP fetch, on the runs that browse.
        "CL005": {
            "tier": "standard",
            "incident_rate": 0.10,
            "browser_tokens": 110_000,
            "http_tokens": 25_000,
        },
    },
}

# Backwards-compatible alias (0.1.x).
PRICING_TIERS = DEFAULT_ASSUMPTIONS["pricing_per_million_tokens"]


def load_assumptions(path: str | Path) -> dict[str, Any]:
    """Load a JSON override and deep-merge it over DEFAULT_ASSUMPTIONS.

    Only keys that exist in the defaults may be overridden, so typos fail loudly.
    """
    with open(path, encoding="utf-8") as f:
        override = json.load(f)
    merged = copy.deepcopy(DEFAULT_ASSUMPTIONS)
    _merge(merged, override, path_prefix="")
    tiers = merged["pricing_per_million_tokens"]
    for name, tier in tiers.items():
        if not {"input", "output"} <= set(tier):
            raise ValueError(f"Pricing tier '{name}' needs 'input' and 'output' prices")
    for rule_id, rule in merged["rules"].items():
        for key in ("tier", "from_tier", "to_tier"):
            if key in rule and rule[key] not in tiers:
                raise ValueError(f"rules.{rule_id}.{key} refers to unknown tier '{rule[key]}'")
    return merged


def _merge(base: dict, override: dict, path_prefix: str) -> None:
    if not isinstance(override, dict):
        raise ValueError(f"Expected an object at '{path_prefix or '<root>'}'")
    for key, value in override.items():
        where = f"{path_prefix}.{key}" if path_prefix else key
        if key not in base:
            # New pricing tiers are allowed; anything else must already exist.
            if path_prefix == "pricing_per_million_tokens" and isinstance(value, dict):
                base[key] = value
                continue
            raise ValueError(f"Unknown assumption '{where}'")
        if isinstance(base[key], dict):
            _merge(base[key], value, where)
        elif isinstance(base[key], str):
            if not isinstance(value, str):
                raise ValueError(f"Assumption '{where}' must be a string")
            base[key] = value
        else:
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                raise ValueError(f"Assumption '{where}' must be a non-negative number")
            base[key] = value


def estimate_costs(
    findings: list[Finding],
    runs_per_month: int = 25_000,
    assumptions: dict[str, Any] | None = None,
) -> tuple[list[Finding], CostSummary]:
    """Attach monthly waste/recoverable estimates to findings and summarise them.

    Args:
        findings: Detected cost leaks (updated in place).
        runs_per_month: Estimated LLM invocations per month.
        assumptions: Cost model; defaults to DEFAULT_ASSUMPTIONS.

    Returns:
        (findings, CostSummary)
    """
    model = assumptions or DEFAULT_ASSUMPTIONS
    for finding in findings:
        waste, recoverable = _estimate_rule_impact(finding.rule_id, runs_per_month, model)
        finding.estimated_monthly_waste_usd = waste
        finding.estimated_monthly_savings_usd = recoverable

    total_waste = sum(f.estimated_monthly_waste_usd for f in findings)
    total_recoverable = sum(f.estimated_monthly_savings_usd for f in findings)
    pct = (total_recoverable / total_waste * 100) if total_waste > 0 else 0.0

    summary = CostSummary(
        runs_per_month=runs_per_month,
        estimated_monthly_waste_usd=total_waste,
        estimated_monthly_recoverable_usd=total_recoverable,
        estimated_monthly_residual_usd=max(0.0, total_waste - total_recoverable),
        recoverable_percentage=min(100.0, pct),
    )
    return findings, summary


def _cost(tokens: float, tier: dict[str, float], kind: str) -> float:
    return tokens * tier[kind] / 1_000_000


def _estimate_rule_impact(
    rule_id: str, runs_per_month: int, model: dict[str, Any] | None = None
) -> tuple[float, float]:
    """Return (monthly_waste_usd, monthly_recoverable_usd) for one finding."""
    model = model or DEFAULT_ASSUMPTIONS
    prices = model["pricing_per_million_tokens"]
    rule = model["rules"].get(rule_id)
    if rule is None:
        return 0.0, 0.0

    if rule_id == "CL001":
        tier = prices[rule["tier"]]
        incidents = runs_per_month * rule["incident_rate"]
        per_incident = _cost(rule["input_tokens_per_incident"], tier, "input") + _cost(
            rule["output_tokens_per_incident"], tier, "output"
        )
        waste = per_incident * incidents
        return waste, waste * rule["recoverable_fraction"]

    if rule_id == "CL002":
        tier = prices[rule["tier"]]
        waste = _cost(rule["static_prompt_tokens"], tier, "input") * runs_per_month
        return waste, waste * rule["cache_discount"]

    if rule_id == "CL003":
        tier = prices[rule["tier"]]
        excess = max(0, rule["uncapped_output_tokens"] - rule["capped_output_tokens"])
        waste = _cost(excess, tier, "output") * runs_per_month
        return waste, waste  # the cap removes exactly the excess tokens

    if rule_id == "CL004":
        expensive, cheap = prices[rule["from_tier"]], prices[rule["to_tier"]]

        def per_run(tier: dict[str, float]) -> float:
            return _cost(rule["input_tokens"], tier, "input") + _cost(rule["output_tokens"], tier, "output")

        waste = per_run(expensive) * runs_per_month
        recoverable = max(0.0, per_run(expensive) - per_run(cheap)) * runs_per_month
        return waste, recoverable

    if rule_id == "CL005":
        tier = prices[rule["tier"]]
        incidents = runs_per_month * rule["incident_rate"]
        excess = max(0, rule["browser_tokens"] - rule["http_tokens"])
        waste = _cost(excess, tier, "input") * incidents
        return waste, waste  # switching to HTTP fetch removes the excess

    return 0.0, 0.0
