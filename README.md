# CostLint — Pre-Merge AI Cost & Loop Safety Linter

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![GitHub Actions](https://img.shields.io/badge/CI-GitHub%20Actions-blue)](https://github.com/madhav-fd/customer-delivery-copilot-app/actions)

**CostLint** catches preventable AI API cost leaks and runaway agent loops in Python codebases **before code is merged**. It operates as a two-stage pipeline with a deterministic AST scanner, cost estimator, and Copilot SDK auto-patcher, plus a CLI and Streamlit Web UI.

---

## Why CostLint (Even If You Use Copilot)

| Feature | Benefit |
|---------|---------|
| **Zero-Credit AST Scanning** | Detect all 5 cost patterns without spending Copilot credits—`--no-ai` mode is 100% free |
| **Automated PR Merge Blocking** | GitHub Actions CI/CD integration: scan only changed files, post clear PR comments, fail fast on high-severity leaks |
| **Exact Monthly $ Estimates** | Per-rule cost breakdown: see exactly how much each leak costs per month at your usage scale |
| **Surgical AST-Verified Patches** | AI-powered refactoring with `ast.parse()` validation: ensures patched code is syntactically correct before commit |
| **Lightweight Model Optimization** | Smart model downgrade suggestions: replace `gpt-4-turbo` with `claude-haiku-4.5` in helper functions and save 90%+ per call |

---

## 5 Detection Rules

CostLint detects **5 concrete anti-patterns** that waste Copilot credits:

| Rule ID | Severity | Pattern Detected | Auto-Fix Strategy | Est. Waste |
|---------|----------|------------------|-------------------|-----------|
| **CL001** | 🔴 High | Unbounded agent/tool retry loops without `max_turns` guard | Add `max_turns=N` guard; replace `while True:` with bounded loop | 1–15% of spend |
| **CL002** | 🔴 High | Broken prompt cache prefix (dynamic content in first 250 chars of system prompt) | Move `datetime.now()`, `uuid.uuid4()`, request IDs out of `SYSTEM_PROMPT` → `user` message | 10–85% re-billing per call |
| **CL003** | 🟡 Medium | Missing output token limit (`max_tokens`, `max_completion_tokens`) | Add `max_tokens=N` guard with realistic token budget | 50–150% over budget per call |
| **CL004** | 🟡 Medium | Over-provisioned flagship model in lightweight helper function | Downgrade to `claude-haiku-4.5` or `gpt-6-luna` for helpers | 85–97% over-spending |
| **CL005** | 🟢 Low | Stateful browser MCP server when lightweight HTTP fetching suffices | Replace stateful MCP → lightweight `httpx`/`urllib` for simple requests | 50–80% token overhead |

---

## Quick Start

### Prerequisites
- **Python 3.10+** (Windows, macOS, or Linux)
- **Copilot subscription** (for live Copilot SDK patching; dry-run mode is free)

### 1. Install

```bash
# Clone or navigate to the repository
cd costLint

# Create and activate a virtual environment
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS/Linux
source .venv/bin/activate

# Install CostLint (core + offline scanner)
pip install -e .

# Optional: Install with live Copilot SDK + Streamlit UI
pip install -e ".[ui,ai]"

# Optional: Install with everything including pytest
pip install -e ".[all]"
```

### 2. Zero-Credit Offline Scan (0 AI Calls)

Detect all 5 cost patterns **without spending a single Copilot credit**:

```bash
# Scan a single file
costlint scan samples/bad_support_agent.py --no-ai

# Scan a directory
costlint scan . --no-ai --out ./report

# Custom runs/month estimate (default: 25,000)
costlint scan samples/ --runs 50000 --no-ai --out ./report
```

**Example Output:**
```
CostLint Report
===============
Scanned Files: 1 (bad_support_agent.py)
Findings: 4

Rule CL002 (High):  Current: $850/mo  →  Optimized: $127.50/mo  |  Savings: $722.50/mo (85%)
Rule CL004 (Medium): Current: $1,200/mo  →  Optimized: $36/mo  |  Savings: $1,164/mo (97%)
Rule CL003 (Medium): Current: $900/mo  →  Optimized: $750/mo  |  Savings: $150/mo (17%)
Rule CL001 (High):   Current: $450/mo  →  Optimized: $450/mo  |  Savings: $0/mo (0%) [1% of runs]

Total Estimated Monthly Savings: $2,036.50/mo (63%)
Optimized Monthly Spend: $2,963.50/mo (down from $5,000/mo)
```

### 3. Live Copilot SDK Auto-Patcher (AI-Powered Refactoring)

Automatically fix all 5 patterns with AI-verified refactoring:

```bash
# Live patching with default lightweight model (claude-haiku-4.5)
costlint scan samples/bad_support_agent.py --out ./report

# Custom model selection
costlint scan samples/bad_support_agent.py --model gpt-6-luna --out ./report

# Environment variable override (takes precedence)
export COSTLINT_MODEL=claude-haiku-5.5
costlint scan samples/bad_support_agent.py --out ./report

# Auto-fallback: If requested model is unavailable, retries once with model="auto"
costlint scan samples/bad_support_agent.py --model gpt-5-mini --out ./report
# If gpt-5-mini fails with "not available", automatically retries with "auto"
```

### 4. Streamlit Web Dashboard (Interactive UI)

Launch the interactive web UI for real-time scanning and visualization:

```bash
streamlit run app.py
```

**Features:**
- Pre-loaded example with `samples/bad_support_agent.py` for instant visual demo
- Paste Python code or scan local folder/file
- Real-time findings with cost breakdown and estimated savings
- Downloadable refactored code, patches, and JSON reports
- **Dry-Run Mode (0 AI Credits)** enabled by default in sidebar



### 5. GitHub Actions Automated PR Comments

Add automatic cost scanning to every PR:

```yaml
# .github/workflows/costlint.yml (already included in this repo)
name: CostLint PR Scan
on: [pull_request]
jobs:
  costlint:
    runs-on: ubuntu-latest
    permissions:
      pull-requests: write
      contents: read
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v4
      - run: pip install .
      - run: costlint scan $(git diff --name-only --diff-filter=AM "origin/${{ github.base_ref }}...HEAD" -- '*.py' | grep -v -E '^(tests/|samples/)') --no-ai --out ./costlint_out
      - run: gh pr comment ${{ github.event.pull_request.number }} --body-file costlint_out/pr_comment.md
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

**Workflow Behavior:**
- ✅ Finds only `.py` files modified/added in this PR (excludes `tests/`, `samples/`)
- ✅ Posts a clear Markdown comment with file attribution and cost breakdown
- ✅ Can fail fast on high-severity leaks with `--fail-on-high`
- ✅ Skips gracefully if only tests or samples changed

---

## Project Structure

```
costLint/
├── CostLint.md                        # Full specification
├── README.md                          # This file
├── pyproject.toml                     # Package config (setuptools, entry points)
├── requirements.txt                   # Legacy (for reference)
├── .github/
│   └── workflows/
│       └── costlint.yml               # GitHub Actions PR scan workflow
├── src/costlint/
│   ├── __init__.py                    # Package root
│   ├── __main__.py                    # CLI entry point (python -m costlint)
│   ├── cli.py                         # Command-line interface (costlint scan ...)
│   ├── scanner.py                     # Python AST static analyzer (5 rules)
│   ├── estimator.py                   # Monthly cost calculator
│   ├── patcher.py                     # Copilot SDK refactorer (AI auto-fix)
│   └── models.py                      # Pydantic v2 schemas
├── app.py                             # Streamlit Web UI
├── samples/
│   ├── bad_support_agent.py           # Leaky example (4 planted bugs)
│   └── clean_support_agent.py         # Optimized reference
└── tests/
    └── test_scanner_estimator.py      # Offline pytest suite (18 tests, 0 AI calls)
```

---

## Usage Examples

### CLI: Scan a repository

```bash
# Dry-run (no AI, 0 credits)
costlint scan . --no-ai --out ./report

# Fail on high-severity leaks (for CI/CD)
costlint scan . --no-ai --fail-on-high

# Multi-file scanning (aggregated findings)
costlint scan file1.py file2.py file3.py --no-ai --out ./report

# Custom cost scale (e.g., 50,000 monthly runs instead of default 25,000)
costlint scan . --runs 50000 --no-ai --out ./report

# Live patching with AI
costlint scan . --model claude-haiku-4.5 --out ./report
```

### CLI: Help

```bash
costlint --help
costlint scan --help
```

### Python API

```python
from costlint.scanner import scan_source, scan_path
from costlint.estimator import estimate_costs
from costlint.patcher import generate_patch

# Scan Python code (string)
findings = scan_source("while True:\n    client.send(...)")
print(findings)  # [Finding(rule='CL001', severity='High', ...)]

# Scan Python files (directory)
findings = scan_path("src/")

# Estimate monthly costs
cost_summary = estimate_costs(findings, runs_per_month=25_000)
print(cost_summary)  # CostSummary(total_current_spend=$X, total_optimized_spend=$Y, ...)

# Generate AI patch
patch = generate_patch(
    file_path="agent.py",
    code="...",
    findings=findings,
    model="claude-haiku-4.5",
    dry_run=False
)
print(patch.patched_code)
print(patch.unified_diff)
```

---

## Development & Testing

### Run offline tests (0 AI credits, all 18 tests)

```bash
pytest -v
```

**Expected Output:**
```
test_scanner_estimator.py::TestScanner::test_cl001_unbounded_loop_detection PASSED
test_scanner_estimator.py::TestScanner::test_cl002_broken_cache_prefix PASSED
test_scanner_estimator.py::TestScanner::test_cl003_missing_max_tokens PASSED
test_scanner_estimator.py::TestScanner::test_cl004_over_provisioned_model PASSED
test_scanner_estimator.py::TestScanner::test_cl005_stateful_mcp_server PASSED
test_scanner_estimator.py::TestScanner::test_clean_support_agent_no_findings PASSED
...
18 passed in 0.16s
```

### Live Copilot SDK smoke test

```bash
pytest -v -k "test_patcher_live"
```

### Inspect Copilot SDK signatures

```bash
python -c "import copilot, inspect; print(inspect.signature(copilot.CopilotClient.create_session))"
```

### Compile check (app.py)

```bash
python -m py_compile app.py
```

---

## Credit Conservation

| Mode | AI Calls | Credit Cost | Use Case |
|------|----------|-------------|----------|
| **Dry-Run (--no-ai)** | 0 | $0 | Pre-commit scanning, CI/CD checks, estimating savings |
| **Live Patcher** | 1 per file | ~0.001 credits | Auto-fixing before committing, development workflow |
| **GitHub Actions** | 0 (--no-ai) | $0 | Automated PR scanning with zero cost |

**Tips:**
- Default to `--no-ai` for all scanning; use live patcher only when you need patches
- Live patcher uses lightweight models (`claude-haiku-4.5`, `gpt-6-luna`) to minimize cost
- Set `COSTLINT_MODEL=auto` to use your Copilot account's default lightweight model

---

## Troubleshooting

### "costlint: command not found"
Make sure the package is installed in editable mode:
```bash
pip install -e .
```

### "Module not found: costlint"
Install with optional dependencies:
```bash
pip install -e ".[all]"
```

### "Copilot SDK authentication required"
If live patching fails:
```bash
# Option 1: Use --no-ai for dry-run scanning (always works)
costlint scan . --no-ai

# Option 2: Authenticate with Copilot CLI
copilot login

# Option 3: Set COSTLINT_MODEL=auto for automatic fallback
export COSTLINT_MODEL=auto
costlint scan . --out ./report
```

### "AttributeError: 'PosixPath' has no attribute 'walk'"
CostLint requires Python 3.10+ (not Python 3.9). Check your version:
```bash
python --version
```

---

## Example: Monthly Savings Breakdown

**Repository Input:** 1 agent file with 4 cost leaks, 25,000 monthly LLM runs

**Dry-Run Output:**
```
CostLint Report
===============
Scanned Files: 1
Findings: 4

Rule CL002 (High):  Current: $850/mo  →  Optimized: $127.50/mo  |  Savings: $722.50/mo (85%)
Rule CL004 (Medium): Current: $1,200/mo  →  Optimized: $36/mo  |  Savings: $1,164/mo (97%)
Rule CL003 (Medium): Current: $900/mo  →  Optimized: $750/mo  |  Savings: $150/mo (17%)
Rule CL001 (High):   Current: $450/mo  →  Optimized: $450/mo  |  Savings: $0/mo (0%) [1% of runs]

Total Estimated Monthly Savings: $2,036.50/mo (63%)
Optimized Monthly Spend: $2,963.50/mo (down from $5,000/mo)
```

---

## Architecture & Full Specification

For detailed module specifications, 5 concrete AST detection rules with examples, configurable cost estimation models, Copilot SDK integration & lifecycle management, and 5-phase build verification, see **[CostLint.md](CostLint.md)**.

---

## License

MIT (See LICENSE file)

---

## Support

- 📖 **Documentation:** [CostLint.md](CostLint.md)
- 🐛 **Issues:** [GitHub Issues](https://github.com/madhav-fd/customer-delivery-copilot-app/issues)
- 💬 **Discussions:** [GitHub Discussions](https://github.com/madhav-fd/customer-delivery-copilot-app/discussions)

---

**Built with ❤️ using Python 3.10+, Pydantic v2, and Microsoft Copilot SDK**