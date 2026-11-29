"""Configurable monthly token & dollar savings calculator."""

from .models import CostSummary, Finding


# Reference per-1M token rates (USD)
PRICING_TIERS = {
    "flagship": {"input": 4.00, "output": 20.00},
    "standard": {"input": 2.00, "output": 10.00},
    "lightweight": {"input": 0.10, "output": 0.50},
}


def estimate_costs(
    findings: list[Finding], runs_per_month: int = 25_000
) -> tuple[list[Finding], CostSummary]:
    """
    Estimate monthly token costs and savings based on findings.

    Args:
        findings: List of detected cost leaks
        runs_per_month: Estimated LLM invocations per month

    Returns:
        Tuple of (updated findings with cost estimates, cost summary)
    """
    if not findings:
        return findings, CostSummary(
            runs_per_month=runs_per_month,
            estimated_current_monthly_usd=0.0,
            estimated_optimized_monthly_usd=0.0,
            estimated_monthly_savings_usd=0.0,
            savings_percentage=0.0,
        )

    # Apply rule-specific cost models
    for finding in findings:
        waste_usd, savings_usd = _estimate_rule_impact(
            finding.rule_id, runs_per_month
        )
        finding.estimated_monthly_waste_usd = waste_usd
        finding.estimated_monthly_savings_usd = savings_usd

    # Aggregate totals
    total_waste = sum(f.estimated_monthly_waste_usd for f in findings)
    total_savings = sum(f.estimated_monthly_savings_usd for f in findings)

    # Calculate percentages
    current_spend = total_waste
    optimized_spend = current_spend - total_savings
    savings_percentage = (
        (total_savings / current_spend * 100) if current_spend > 0 else 0.0
    )

    cost_summary = CostSummary(
        runs_per_month=runs_per_month,
        estimated_current_monthly_usd=current_spend,
        estimated_optimized_monthly_usd=max(0, optimized_spend),
        estimated_monthly_savings_usd=total_savings,
        savings_percentage=min(100.0, savings_percentage),
    )

    return findings, cost_summary


def _estimate_rule_impact(rule_id: str, runs_per_month: int) -> tuple[float, float]:
    """
    Estimate monthly waste and savings for a specific rule.

    Returns:
        (estimated_monthly_waste_usd, estimated_monthly_savings_usd)
    """
    if rule_id == "CL001":
        # Unbounded loop: 1% of runs hit 15-turn retry (~30K input + 3K output)
        # vs. max_turns=4 saves 70% per incident
        incident_rate = runs_per_month * 0.01
        input_tokens_per_incident = 30_000
        output_tokens_per_incident = 3_000
        flagship_rate = PRICING_TIERS["standard"]
        waste = (
            (input_tokens_per_incident * flagship_rate["input"]) / 1_000_000
            + (output_tokens_per_incident * flagship_rate["output"]) / 1_000_000
        ) * incident_rate
        savings = waste * 0.70
        return waste, savings

    elif rule_id == "CL002":
        # Broken cache: 3,500 token static prompt re-billed at full Standard rate
        # Prefix cache discount = 85%
        static_prompt_tokens = 3_500
        cache_discount = 0.85
        standard_rate = PRICING_TIERS["standard"]
        waste = (static_prompt_tokens * standard_rate["input"]) / 1_000_000 * runs_per_month
        savings = waste * cache_discount
        return waste, savings

    elif rule_id == "CL003":
        # Missing max_tokens: uncapped output ~900 tokens vs. 250 with cap
        # Realistic savings: ~50% (token limit reduces waste by half, baseline cost remains)
        uncapped_output = 900
        capped_output = 250
        excess_tokens = uncapped_output - capped_output
        standard_rate = PRICING_TIERS["standard"]
        # Waste is from excess tokens without cap
        waste = (excess_tokens * standard_rate["output"]) / 1_000_000 * runs_per_month
        # Savings is realistic: ~50% reduction (we still pay base for capped output)
        savings = waste * 0.50
        return waste, savings

    elif rule_id == "CL004":
        # Over-provisioned flagship in helper: 1,500 input + 300 output per run
        # Flagship vs Lightweight rate = 97% reduction
        input_tokens = 1_500
        output_tokens = 300
        efficiency_gain = 0.97
        flagship_rate = PRICING_TIERS["flagship"]
        lightweight_rate = PRICING_TIERS["lightweight"]
        flagship_cost = (
            (input_tokens * flagship_rate["input"])
            + (output_tokens * flagship_rate["output"])
        ) / 1_000_000
        lightweight_cost = (
            (input_tokens * lightweight_rate["input"])
            + (output_tokens * lightweight_rate["output"])
        ) / 1_000_000
        waste = flagship_cost * runs_per_month
        savings = (flagship_cost - lightweight_cost) * runs_per_month * efficiency_gain
        return waste, savings

    elif rule_id == "CL005":
        # Heavy browser MCP: ~110K tokens vs. ~25K with lightweight HTTP
        # Affects 10% of runs
        heavy_tokens = 110_000
        lightweight_tokens = 25_000
        excess_tokens = heavy_tokens - lightweight_tokens
        incident_rate = runs_per_month * 0.10
        standard_rate = PRICING_TIERS["standard"]
        waste = (excess_tokens * standard_rate["input"]) / 1_000_000 * incident_rate
        savings = waste  # Full savings from replacing MCP
        return waste, savings

    return 0.0, 0.0
