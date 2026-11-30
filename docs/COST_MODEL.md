# CostLint Cost Model

CostLint's dollar figures are **illustrative**. They estimate what each detected leak costs per month under stated assumptions, so findings can be ranked and discussed. They are not a forecast of your bill. Every assumption is in `DEFAULT_ASSUMPTIONS` in [src/costlint/estimator.py](../src/costlint/estimator.py), and you can override any of them (see below).

## What the summary numbers mean

| Field | Meaning |
|---|---|
| `estimated_monthly_waste_usd` | Sum of the monthly cost attributed to each finding |
| `estimated_monthly_recoverable_usd` | Part of that waste the recommended fixes remove |
| `estimated_monthly_residual_usd` | Waste left after fixing (`waste − recoverable`) |
| `recoverable_percentage` | `recoverable ÷ waste × 100` |

Before 0.2.0 these were called "Current Monthly Spend", "Optimized Monthly Spend", "Monthly Savings" and "Savings %". Those labels suggested total API spend, which the model never measured. The old JSON keys (`estimated_current_monthly_usd`, `estimated_optimized_monthly_usd`, `estimated_monthly_savings_usd`, `savings_percentage`) are still written to `report.json` as deprecated aliases and will be removed in a later release.

## Prices

Three generic tiers, USD per 1M tokens:

| Tier | Input | Output |
|---|---|---|
| `flagship` | 4.00 | 20.00 |
| `standard` | 2.00 | 10.00 |
| `lightweight` | 0.10 | 0.50 |

## Per-rule formulas

`R` = runs per month (`--runs`, default 25,000). `in(n)` / `out(n)` = cost of *n* input/output tokens at the rule's tier.

| Rule | Waste | Recoverable | Defaults at R = 25,000 |
|---|---|---|---|
| **CL001** unbounded loop | `R × 1% × (in(30,000) + out(3,000))`: 1% of runs spiral into a long retry loop | `waste × 70%` (a turn cap stops most of the spiral) | $22.50 / $15.75 |
| **CL002** broken cache prefix | `R × in(3,500)`: the static prompt is billed at full price | `waste × 85%` (the cached-read discount) | $175.00 / $148.75 |
| **CL003** no output cap | `R × out(900 − 250)`: average uncapped output vs. the cap | `waste` (the cap removes exactly the excess) | $162.50 / $162.50 |
| **CL004** flagship in helper | `R × (in(1,500) + out(300))` at flagship | `R × (flagship − lightweight)` per-run cost | $300.00 / $292.50 |
| **CL005** browser MCP | `R × 10% × in(110,000 − 25,000)`: page snapshots vs. HTTP fetch on runs that browse | `waste` | $425.00 / $425.00 |

Each finding is costed on its own, so two findings on the same call path are both counted.

## Overriding assumptions

Write a JSON file that contains only the keys you want to change, and pass it with `--pricing`:

```json
{
  "pricing_per_million_tokens": {
    "standard": {"input": 3.00, "output": 15.00},
    "my-cheap-model": {"input": 0.25, "output": 1.25}
  },
  "rules": {
    "CL002": {"static_prompt_tokens": 8000},
    "CL004": {"to_tier": "my-cheap-model"}
  }
}
```

```bash
costlint scan . --no-ai --runs 100000 --pricing pricing.json
```

The file is checked when it's loaded:
- Unknown keys are rejected, so a typo can't silently do nothing. The exception is new pricing tiers, which you're allowed to add.
- Numbers must be non-negative.
- Every tier a rule refers to must exist and have both `input` and `output` prices.
