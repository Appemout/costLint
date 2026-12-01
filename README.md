# CostLint — Pre-Merge AI Cost & Loop Safety Linter

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/Appemout/costLint/blob/main/LICENSE)
[![Tests](https://github.com/Appemout/costLint/actions/workflows/tests.yml/badge.svg)](https://github.com/Appemout/costLint/actions/workflows/tests.yml)

**CostLint** finds code patterns that inflate LLM API bills, such as runaway agent loops, broken prompt caches, uncapped output and oversized models, in Python code **before it's merged**.

- **Static, free and quiet.** The scanner uses Python's `ast` module. By default nothing leaves your machine, no AI credits are spent and no files are written: results go to the terminal.
- **Ranked by cost.** Each finding gets an illustrative monthly cost estimate, and every assumption can be overridden ([cost model](https://github.com/Appemout/costLint/blob/main/docs/COST_MODEL.md)).
- **CI-ready.** A GitHub Action (`uses: Appemout/costLint@v0.3.1`) scans only the files a PR changes, posts a comment, and fails the check on high-severity findings.
- **Optional auto-fix.** With `--fix`, a Copilot SDK patcher proposes a refactor and checks that it parses and won't crash on a `str.format()` call. If it can't produce a safe patch, it falls back to TODO comments.

---

## Detection rules

| Rule | Severity | Flags | Recommended fix |
|------|----------|-------|-----------------|
| **CL001** | 🔴 High | A loop that calls an LLM/agent and can run forever: `while True`/`while 1`, `while not done` where `done` is never updated, or `for` over `itertools.count()`/`cycle()`, with no `max_turns`-style guard and either no `break`/`return`/`raise` or an `except` that swallows errors and retries (`except: continue`). Loops that wait on `input()`, a websocket or a work queue are human/work-paced and skipped | Bound the loop with a turn/attempt counter |
| **CL002** | 🔴 High | A system prompt **built inside a function** (so per call) with per-request values (`datetime.now()`, `uuid4()`, `session_id`, …) in its **first 250 characters**: a `*system*`/`*instructions*` variable, a `system=`/`instructions=`/`system_instruction=` argument, or a `{"role": "system"}` message. This changes the cacheable prefix on every call. Module-level prompts (built once at import) and date-only values (`%Y-%m-%d`, `date.today()`, changing once a day) are not flagged | Keep the prompt prefix static; move dynamic values to the end or into the user message |
| **CL003** | 🟡 Medium | Completion calls without `max_tokens`, `max_output_tokens`, `max_completion_tokens`, a `config=`/`generation_config=` object or `**kwargs`: OpenAI (`chat.completions.create`/`.parse`, `responses.create`, legacy `ChatCompletion.create`), Anthropic (`messages.create`), Gemini (`generate_content`, `chats.create`, `start_chat`), instructor, and LiteLLM (`completion`/`acompletion`) | Add an output limit sized to the expected reply |
| **CL004** | 🟡 Medium | A flagship model (`opus`, `fable`, `o1`, `o3`, `gpt-4.5`, `gpt-5-pro`) in a lightweight function: one whose name says classify/route/tag/extract/parse/…, or one that is short (≤15 lines) with a single LLM call and no loops | Use a lightweight model (e.g. `claude-haiku-4.5`, `gpt-4o-mini`) |
| **CL005** | 🟢 Low | A browser-automation MCP server package or command (e.g. `@playwright/mcp`, `puppeteer-mcp-server`, `@modelcontextprotocol/server-puppeteer`, `chrome-devtools-mcp`), reported once per file. Informational: it can't tell whether the agent only reads pages | If pages are only read, use a plain HTTP fetch tool |

All rules are heuristics. They are tuned to avoid noise, but they will sometimes miss leaks or flag intended code. See [real-world testing](https://github.com/Appemout/costLint/blob/main/docs/REAL_WORLD_TESTING.md) for results on 33 open-source agent repos (16,000+ files): about 60% precision on code it hadn't seen before, with every false alarm found fixed and covered by a regression test. CL003 was the most reliable rule (19 of 21 correct); review CL001 and CL002 findings before acting on them.

---

## Quick start

Requires Python 3.10+ (live auto-patching with the Copilot SDK needs 3.11+).

```bash
pip install costlint             # scanner + CLI
pip install "costlint[ui,ai]"    # + Streamlit UI and Copilot patcher
```

Or from a clone, for development:

```bash
git clone https://github.com/Appemout/costLint && cd costLint
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[ui,ai,dev]"
```

### Scan (no AI, free)

```bash
costlint scan .                     # whole project (recursive)
costlint scan src/ agent.py         # specific folders/files
costlint scan . --out ./report      # also save report.json + pr_comment.md
costlint scan src/ --runs 50000 --pricing pricing.json
costlint --version
```

CostLint only scans the paths you give it. Directories are walked recursively, skipping tests, virtualenvs and build output.

**It only prints to the terminal.** Like ruff or eslint, a scan never creates files or folders in your project and never sends code anywhere. Files are written only when you ask:
- `--out DIR` saves the reports;
- `--fix` generates AI fixes and writes the patches.

Output for the bundled leaky sample:

```
COST LEAK FINDINGS:
----------------------------------------------------------------------------------------------------
Rule    Severity Line   File                         Title                          Waste/mo
----------------------------------------------------------------------------------------------------
CL002   [HIGH]   25     samples/bad_support_agent.py Broken Prompt Cache Prefix   $   175.00
CL003   [MED]    31     samples/bad_support_agent.py Missing Output Token Limit   $   162.50
CL004   [MED]    32     samples/bad_support_agent.py Over-Provisioned Flagship Mo $   300.00
CL001   [HIGH]   55     samples/bad_support_agent.py Unbounded Agent / Tool Retry $    22.50

====================================================================================================
ESTIMATED COST OF DETECTED LEAKS (per month)
====================================================================================================
Estimated waste:           $    660.00
Recoverable with fixes:    $    619.50  (93.9%)
Remaining after fixes:     $     40.50
Illustrative estimate based on generic token prices; see docs/COST_MODEL.md.
```

These dollar figures estimate what the **detected leaks** cost at the assumed volume. They are not your total API spend. See [docs/COST_MODEL.md](https://github.com/Appemout/costLint/blob/main/docs/COST_MODEL.md) for each formula and how to plug in your own prices.

### `costlint scan` options

| Option | Default | Description |
|--------|---------|-------------|
| `PATH ...` | | Files and/or directories. Directories skip `tests/`, `test_*.py`, virtualenvs, `build/`, etc. |
| `--files-from FILE` | | Read paths from a file (NUL- or newline-separated, `-` for stdin) |
| `--runs N` | `25000` | LLM runs per month used for cost estimates |
| `--pricing JSON` | | Override cost-model assumptions ([format](https://github.com/Appemout/costLint/blob/main/docs/COST_MODEL.md#overriding-assumptions)) |
| `--fix` | off | Generate fixes with the Copilot SDK (sends affected files to Copilot); patches go to `--out` or `./costlint_out` |
| `--no-ai` | | No-op; scanning without AI is the default (kept for compatibility) |
| `--model NAME` | `$COSTLINT_MODEL` or `claude-haiku-4.5` | Model for live patching |
| `--out DIR` | none | Save `report.json`, `pr_comment.md` (and `--fix` patches) here. Without it, nothing is written |
| `--fail-on-high` | off | Exit 1 if any high-severity finding exists |

Files written to `--out`:
- `report.json`: every finding plus the cost summary.
- `pr_comment.md`: the Markdown used for PR comments.
- With `--fix`, `<name>.patch` and `<name>_patched.py` for each patched file. `<name>` is the file's path with `/` replaced by `__`, so `src/agent.py` becomes `src__agent.patch`.

---

## Live auto-patching (optional)

With `--fix`, CostLint sends each affected file to a [Copilot SDK](https://pypi.org/project/microsoft-copilot-sdk/) session (requires Python 3.11+, `pip install "costlint[ai]"`, a Copilot subscription and `copilot login`):

```bash
costlint scan samples/bad_support_agent.py --fix                 # patches in ./costlint_out
COSTLINT_MODEL=claude-haiku-5.5 costlint scan src/ --fix --out ./report
```

- **Targeted prompt.** The model is told only about the findings in that file, including the line, function and detected model.
- **Size limit.** Files over 250 lines are not sent; they get TODO comments instead.
- **No tools.** Every tool or permission request the model makes is refused.
- **Validated output.** The reply must pass `ast.parse()`, and every new `str.format()` call must have an argument for each `{field}`; otherwise it would raise at runtime. CostLint asks once for a repair. If the reply is still invalid, or the SDK, auth or model is unavailable, you get a dry-run patch with TODO comments and a note explaining why.
- **Re-scanned.** The patch notes say if any findings are still detected in the patched file.
- **Model fallback.** If the requested model isn't available, CostLint retries once with `model="auto"`.

Always review the generated patch before applying it.

---

## Streamlit UI

```bash
pip install "costlint[ui]"
costlint ui                 # opens http://localhost:8501 (--port to change)
```

From a clone, `streamlit run app.py` also works. You can paste code (the leaky sample is pre-loaded) or scan a local folder or file. The UI shows each finding and its cost, and lets you preview and download the patch and diff. **Dry-run mode** is on by default and spends no AI credits.

On public deployments (Streamlit Community Cloud, or `COSTLINT_CLOUD_MODE=1`), folder scanning and live AI patching are turned off, and pasted code is limited to 100,000 characters. Pasted code is processed in memory and not stored. For private code, run the CLI locally instead.

---

## GitHub Actions

Add CostLint to your repository with the bundled action. In `.github/workflows/costlint.yml`:

```yaml
name: CostLint
on: pull_request

permissions:
  contents: read
  pull-requests: write   # for the PR comment

jobs:
  costlint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0          # needed to find the PR's changed files
      - uses: Appemout/costLint@v0.3.1
```

On every PR the action:
- scans the added or modified `.py` files, skipping test directories;
- posts the report as a PR comment, and updates that same comment on later pushes;
- **fails the check if there are high-severity findings**.

To actually block merging, mark the check as **required** in your branch protection rules.

| Input | Default | Description |
|-------|---------|-------------|
| `paths` | changed files | Space-separated files/directories to scan instead |
| `exclude` | `(^\|/)tests?/` | Regex of changed paths to skip |
| `fail-on-high` | `true` | Fail the check on high-severity findings |
| `comment` | `true` | Post/update the PR comment |
| `runs-per-month` | `25000` | Volume used for cost estimates |
| `python-version` | `3.12` | Python used to run CostLint |

Outputs: `findings`, `high-findings`, `report-dir` (contains `report.json` and `pr_comment.md`). Fork PRs get a read-only token, so the comment is skipped with a warning; the check still runs. To comment on fork PRs too, copy [`costlint-comment.yml`](https://github.com/Appemout/costLint/blob/main/.github/workflows/costlint-comment.yml).

This repository runs the same action on its own PRs ([`costlint.yml`](https://github.com/Appemout/costLint/blob/main/.github/workflows/costlint.yml)). [`tests.yml`](https://github.com/Appemout/costLint/blob/main/.github/workflows/tests.yml) runs the test suite on Python 3.10–3.13.

---

## Python API

```python
import asyncio
from costlint.scanner import scan_source, scan_path
from costlint.estimator import estimate_costs, load_assumptions
from costlint.patcher import generate_patch

findings = scan_path("src/")                       # or scan_source(code, "file.py")
findings, summary = estimate_costs(findings, runs_per_month=25_000)
print(summary.estimated_monthly_waste_usd, summary.estimated_monthly_recoverable_usd)

# Custom assumptions
findings, summary = estimate_costs(findings, assumptions=load_assumptions("pricing.json"))

# Patch one file (dry_run=True: TODO comments only, no AI)
source = open("src/agent.py", encoding="utf-8").read()
file_findings = [f for f in findings if f.file_path.endswith("agent.py")]
patch = asyncio.run(generate_patch("src/agent.py", source, file_findings, dry_run=True))
print(patch.unified_diff)
```

> `CostSummary` field names changed in 0.2.0. The old names (`estimated_current_monthly_usd`, `estimated_optimized_monthly_usd`, `estimated_monthly_savings_usd`, `savings_percentage`) still work as deprecated aliases.

---

## Development

```bash
pip install -e ".[dev]"
pytest -q                 # 227 tests, all offline (the Copilot SDK is faked)
python -m py_compile app.py src/costlint/app.py
```

```
costLint/
├── src/costlint/
│   ├── scanner.py      # AST rules CL001–CL005
│   ├── estimator.py    # cost model + --pricing overrides
│   ├── patcher.py      # dry-run and Copilot SDK patching
│   ├── cli.py          # `costlint scan` / `costlint ui` (also `python -m costlint`)
│   ├── app.py          # Streamlit UI
│   └── models.py       # Pydantic v2 schemas
├── action.yml          # GitHub Action
├── app.py              # Streamlit Cloud entry point (runs costlint.app)
├── samples/            # leaky and clean example agents
├── tests/
└── docs/
    ├── COST_MODEL.md   # formulas and assumptions
    ├── REAL_WORLD_TESTING.md # results on 33 public agent repos
    ├── RELEASING.md    # how to publish to PyPI
    ├── KNOWN_ISSUES.md # issue register and resolutions
    ├── FIX_PLAN.md
    └── archive/        # original spec and build logs (historical)
```

---

## License

MIT, see [LICENSE](https://github.com/Appemout/costLint/blob/main/LICENSE).

Issues and discussion: [github.com/Appemout/costLint/issues](https://github.com/Appemout/costLint/issues)
