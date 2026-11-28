# # CostLint — Pre-Merge AI Token Cost & Loop Safety Linter

**CostLint** catches preventable AI API cost leaks and runaway agent loops in Python codebases before code is merged. It operates as a two-stage pipeline with a deterministic AST scanner, cost estimator, and Copilot SDK auto-patcher, plus a CLI and Streamlit Web UI.

## Quick Start

### Prerequisites
- Python 3.11 or later
- Windows, macOS, or Linux
- Copilot subscription (for live Copilot SDK patching; dry-run mode is free)

### Setup

1. **Clone or navigate to the repository:**
   ```bash
   cd costLint
   ```

2. **Create and activate a virtual environment:**
   ```bash
   # Windows
   python -m venv .venv
   .venv\Scripts\activate
   
   # macOS/Linux
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Download the Copilot SDK in-process runtime:**
   ```bash
   python -m copilot download-runtime --in-process
   ```

### Usage

#### CLI — Scan a Python file or folder for cost leaks:
```bash
# Scan without AI (0 credits, offline)
python -m src.cli scan samples/bad_support_agent.py --no-ai --out ./demo_out

# Scan with AI refactoring
python -m src.cli scan samples/bad_support_agent.py --out ./demo_out

# Custom runs/month estimate
python -m src.cli scan . --runs 50000 --out ./report

# Fail on high-severity findings (for CI/CD)
python -m src.cli scan . --no-ai --fail-on-high
```

#### Web UI — Interactive Streamlit dashboard:
```bash
streamlit run app.py
```

The web UI includes:
- Pre-loaded example with `samples/bad_support_agent.py` for instant visual demo
- Paste Python code or scan local folder/file
- Real-time findings with cost breakdown and estimated savings
- Downloadable refactored code, patches, and JSON reports
- **Dry-Run Mode (0 AI Credits)** enabled by default in sidebar

### Project Structure

```text
costLint/
├── CostLint.md                        # Full specification
├── README.md                          # This file
├── requirements.txt                   # Python dependencies
├── .github/
│   └── workflows/
│       └── costlint.yml               # GitHub Actions workflow
├── src/
│   ├── __init__.py
│   ├── models.py                      # Pydantic v2 schemas
│   ├── scanner.py                     # Python AST static analyzer
│   ├── estimator.py                   # Monthly cost calculator
│   ├── patcher.py                     # Copilot SDK refactorer
│   └── cli.py                         # CLI interface
├── app.py                             # Streamlit Web UI
├── samples/
│   ├── bad_support_agent.py           # Leaky example (4 planted bugs)
│   └── clean_support_agent.py         # Optimized reference
└── tests/
    └── test_scanner_estimator.py      # Offline pytest suite
```

## Detection Rules

CostLint detects **5 concrete anti-patterns**:

| Rule | Severity | Description | Estimated Monthly Waste |
|------|----------|-------------|------------------------|
| **CL001** | High | Unbounded agent/tool retry loops without `max_turns` guard | 1–15% of monthly spend |
| **CL002** | High | Broken prompt cache prefix (dynamic content in first 250 chars of system prompt) | 10–85% re-billing per call |
| **CL003** | Medium | Missing output token limit (`max_tokens`, `max_completion_tokens`) | 50–150% over budget per call |
| **CL004** | Medium | Over-provisioned flagship model in lightweight helper function | 85–97% over-spending per call |
| **CL005** | Low | Stateful browser MCP server when lightweight HTTP fetching suffices | 50–80% token overhead |

## Example: Monthly Savings

**Input:** Repository with 4 cost leaks, 25,000 monthly LLM runs

**Output (Dry-Run, 0 AI Credits):**
```
CostLint Report
===============
Scanned Files: 1
Findings:  4

Rule CL002 (High):  Current: $850/mo  →  Optimized: $127.50/mo  |  Savings: $722.50/mo (85%)
Rule CL004 (Medium): Current: $1,200/mo  →  Optimized: $36/mo  |  Savings: $1,164/mo (97%)
Rule CL003 (Medium): Current: $900/mo  →  Optimized: $750/mo  |  Savings: $150/mo (17%)
Rule CL001 (High):   Current: $450/mo  →  Optimized: $450/mo  |  Savings: $0/mo (0%) [1% of runs]

Total Estimated Monthly Savings: $2,036.50/mo (63%)
Optimized Monthly Spend: $2,963.50/mo (down from $5,000/mo)
```

## GitHub Actions Integration

Use `.github/workflows/costlint.yml` to automatically scan PRs:

```yaml
name: CostLint PR Scan
on: [pull_request]
jobs:
  costlint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v3
      - uses: actions/setup-python@v4
        with:
          python-version: '3.11'
      - run: |
          pip install -r requirements.txt
          python -m src.cli scan . --no-ai --out ./costlint_out
      - run: |
          gh pr comment ${{ github.event.pull_request.number }} \
            --body-file costlint_out/pr_comment.md
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

## Development & Testing

### Run offline tests (0 AI credits):
```bash
pytest -v
```

### Live Copilot SDK smoke test:
```bash
python -m pytest -v -k "test_patcher_live"
```

### Inspect Copilot SDK signatures (Phase 1 verification):
```bash
python -c "import copilot, inspect; print(dir(copilot)); print(inspect.signature(copilot.CopilotClient.create_session)); print(inspect.signature(copilot.CopilotSession.send_and_wait))"
```

## Credit Conservation

- **Dry-Run Mode (0 AI Credits):** Use `--no-ai` CLI flag or toggle the **Dry-Run Mode** checkbox in Streamlit to scan, estimate costs, and test the UI without spending Copilot credits.
- **Live Patcher (Copilot Credits):** Only the `src/patcher.py` module invokes the Copilot SDK; all scanning and cost estimation is 100% deterministic Python AST analysis.
- **Lightweight Model Selection:** Live patching defaults to `gpt-5-mini` or `gpt-6-luna` to conserve monthly Copilot credits.

## Troubleshooting

### "Copilot CLI not found"
Ensure the Copilot SDK runtime is downloaded:
```bash
python -m copilot download-runtime --in-process
```

### "Authentication required"
Run:
```bash
copilot login
```

Or use `--no-ai` mode for offline scanning.

### AST Validation Failure
If the AI-generated patch fails `ast.parse()` validation, CostLint falls back to inline `# TODO(CostLint <rule_id>)` comment patches.

## Architecture & Design

See **CostLint.md** for the full specification, including:
- Detailed module specifications
- 5 concrete AST detection rules with examples
- Configurable cost estimation models
- Copilot SDK integration & lifecycle management
- 5-phase build process with verification commands

## License

MIT (or your chosen license)

---

**Built with** ❤️ **using Python 3.11+, Pydantic v2, and Microsoft Copilot SDK