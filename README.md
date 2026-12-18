# CostLint — Pre-Merge AI Cost & Loop Safety Linter

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/Appemout/costLint/blob/main/LICENSE)
[![Tests](https://github.com/Appemout/costLint/actions/workflows/tests.yml/badge.svg)](https://github.com/Appemout/costLint/actions/workflows/tests.yml)

**CostLint** finds code patterns that inflate LLM API bills, such as runaway agent loops, broken prompt caches, uncapped output and oversized models, in Python code **before it's merged**.

- **Static, free and quiet.** The scanner uses Python's `ast` module. By default nothing leaves your machine, no AI credits are spent and no files are written: results go to the terminal.
- **Facts, not guesses.** Each finding shows what CostLint read in the code: the model, the call, the value that breaks the prompt cache, the loop with no limit. There are no dollar estimates, because your traffic and prices aren't in the code ([why](https://github.com/Appemout/costLint/blob/main/docs/COST_MODEL.md)).
- **Easy to tune.** Silence a false alarm with `# costlint: ignore[CL003]`, or turn rules off and skip paths in `pyproject.toml`.
- **CI-ready.** A GitHub Action (`uses: Appemout/costLint@v0.7.1`) scans only the files a PR changes, posts a comment, and fails the check on high-severity findings (or on medium too, with `fail-on: medium`).
- **Optional auto-fix.** With `--fix`, a Copilot SDK patcher proposes a refactor and checks that it parses and won't crash on a `str.format()` call. If it can't produce a safe patch, it falls back to TODO comments.

---

## Detection rules

| Rule | Severity | Flags | Recommended fix |
|------|----------|-------|-----------------|
| **CL001** (experimental, off by default) | 🔴 High | A loop that keeps calling (and billing) an LLM with no turn, attempt, time or budget limit: an **agent loop** that feeds the model's answer or tool results back until the model itself stops, a **retry** on errors or on a failed check of the reply with no attempt limit, or a loop with **no exit**. Only real LLM calls count (SDK endpoints, functions in the file that make one, LangChain chat models, names such as `ask_llm()`). Loops paced by a person, a queue or a clock, and retries of errors that aren't billed (429, 404, context too long), are skipped | Count the turns (`for turn in range(MAX_TURNS):`) and stop or raise at the limit |
| **CL002** | 🟡 Medium | A system prompt **built inside a function** (so per call) has a changing value (`datetime.now()`, `uuid4()`, a request ID, …) **before content the provider could cache**: the chat history, or about 1,000 tokens (4,000 characters) or more of fixed text. Checked in a `*system*`/`*instructions*` variable, a `system=`/`instructions=`/`system_instruction=` argument, a `SystemMessage(...)`, or a `{"role": "system"}` message. A value that differs per user or conversation (`user_id`, `session_id`, …) is reported only when shared fixed text of cache size follows it, since that user's own history can't be shared anyway. Not flagged: module-level prompts (built once at import), date-only values (`%Y-%m-%d`, `date.today()`), prompts built once per conversation (`if messages is None:`), a short prompt for one question with no history after it, which was never cached, and prompts sent only to a local model (Ollama, a `localhost` server), which has no per-token bill. (Before the CL002 rebuild, the rule looked only at whether the value was in the first 250 characters.) | Move the changing value to the end: after the fixed text and the history, for example into the newest user message |
| **CL003** | 🟡 Medium | Completion calls with no output limit (`max_tokens`, `max_output_tokens`, `max_completion_tokens`, ...): OpenAI (`chat.completions.create`/`.parse`, also through `with_raw_response`, `responses.create`, legacy `ChatCompletion.create`), Anthropic (`messages.create`), Gemini (`generate_content`, `chats.create`, `start_chat`), instructor, and LiteLLM (`completion`/`acompletion`). A config written in the code (`config=GenerateContentConfig(temperature=0)`, `GenerativeModel(generation_config=...)`) and a request dict whose keys are visible (`params = {...}; create(**params)`, `**self.options` set once in the class) are read too; a config, dict or `**kwargs` built elsewhere is assumed to carry the limit, so it is not flagged. Not flagged: local models (a `localhost` `base_url` or placeholder key, Ollama/vLLM LiteLLM models, `MLCEngine`), test doubles, gpt4free and image models, which have no per-token text bill. Since 0.5.0, also LangChain chat models built without a limit (`ChatOpenAI`, `AzureChatOpenAI`, `ChatGoogleGenerativeAI`, `ChatVertexAI`, `ChatDeepSeek`, `ChatXAI`, `ChatMistralAI`, `ChatGroq`, ..., and `init_chat_model` with a visible provider), plus `ChatBedrockConverse`, `ChatBedrock` with an Amazon Nova model, and subclasses of these classes defined in the same file. `ChatAnthropic` (which sends a default limit), `ChatBedrock` with other models and local models such as `ChatOllama` are not flagged | Add an output limit sized to the expected reply |
| **CL004** | 🟡 Medium | A top-tier model (`opus`, `fable`, `mythos`, `astra`, `o1`, `o3`, `gpt-4.5`, `gpt-*-pro`, Gemini Pro from 1.5 on, Gemini Ultra, plus your `flagship-models`) where the code shows a simple task: the function name says classify/categorize/route/triage/tag/label/sentiment/intent, the prompt asks for one word, a label or yes/no, or the output limit is 300 tokens or less. Not reported when the same prompt asks for reasoning or long output, the call gets images, video or documents, tools or the chat history, where the model is only named (price tables, model lists) and not called, or in test, evaluation, benchmark and model-comparison code | If quality allows, use the provider's small tier (a Haiku-, mini- or Flash-class model) |
| **CL005** | 🟢 Low | A browser-automation MCP server package or command (e.g. `@playwright/mcp`, `puppeteer-mcp-server`, `@modelcontextprotocol/server-puppeteer`, `chrome-devtools-mcp`), also as a whole command line (`npx -y @playwright/mcp@latest --headless`), with a version added in code, or started from an installed path such as `node_modules/.bin/playwright-mcp` or `node_modules/@playwright/mcp/cli.js`, reported once per file. Catalogs that only list servers (dict keys, lists of several MCP packages, `KNOWN_`/`POPULAR_`/`RECOMMENDED_`/`PRESETS` lists, `catalog`/`registry`/`marketplace` files) and entries switched off by default are not reported. Informational: it can't tell whether the agent only reads pages | If pages are only read, use a plain HTTP fetch tool |

**Which findings fail a check.** Only CL001 is high severity, and it is off by default. So with the default settings, `--fail-on-high`, the pre-commit hook and the GitHub Action report findings but don't fail. To fail on CL002, CL003 and CL004 findings too, use `--fail-on medium` (CLI and pre-commit) or `fail-on: medium` (GitHub Action). CL002 was high severity until 0.7.0.

All rules are heuristics. They are tuned to avoid noise, but they will sometimes miss leaks or flag intended code. See [real-world testing](https://github.com/Appemout/costLint/blob/main/docs/REAL_WORLD_TESTING.md) for results on 104 open-source AI repos (about 42,500 Python files, not counting tests), 80 more in blind rounds 9 to 12 (about 57,100 files), and about 8,400 files found by GitHub code searches to build and check single rules. On code it hadn't been tuned on, two independent AI reviewers (Claude and GPT, agreeing at Cohen's kappa 0.84) found **89 to 93% of findings correct** in blind rounds 5 and 6. In blind round 8 (18 new repos, scanned with 0.5.0 from PyPI), **22 of 25 CL003 findings (88%)** were correct, judged by Claude; in blind round 11 (20 new repos, the code before release, judges not told which calls were reported), **25 of 31 (81%)**, about 94% weighted by each repo's findings; in blind round 12 (20 more new repos, the code before 0.7.1, same method), **42 of 46 (91%)**, about 95% weighted, and the project owner's check of 15 random sites agreed with the judges on 10 of 11. Almost all findings are CL003, which is also most of what CostLint reports. The other rules are less certain: in 0.5.0's targeted searches, 53% of CL002 findings were real cost problems (15 findings); the rebuilt CL002 was right on 7 of 11 decided findings (64%) on 868 new GitHub files before that round's fixes and 83% of CL005 findings were real browser MCP configurations (30 sampled; 84% of 97 decided in a later blind search); CL004 was rebuilt to need a sign of a simple task in the code: on 1,314 new GitHub files, 30 of 41 decided findings (73%) were correct before that round's fixes; and CL001 was wrong in all 17 of its findings in blind rounds 4 to 10, so it was rebuilt: on 670 new files from a fresh GitHub search, 55 of 69 decided findings (80%) of the rebuilt rule were correct before that round's fixes. These were judged by Claude, not by independent reviewers. Every false alarm we could fix without context from outside the file was fixed and covered by a regression test.

Each finding shows its rule's **confidence**: CL002, CL003, CL004 and CL005 are *medium* (CL003 was *high* until blind round 9, where 0.6.0 was right on about half its findings; in blind round 11 it was right on 25 of 31 sampled findings (81%) and in blind round 12 on 42 of 46 (91%, 95% confidence interval 80 to 97%); it stays *medium* until a second blind round also reaches 90%; CL004 was *unverified* before its rebuild) and CL001 is *low*.

**CL001 is experimental and off by default.** It was rebuilt after its findings were almost always false alarms; it stays off until a fresh blind round confirms the rebuild. Turn it on with `enable = ["CL001"]` in `[tool.costlint]` or `--enable CL001`. Even then, its low-confidence findings are shown but don't fail `--fail-on-high` or the GitHub Action; set `strict = true` (or `--strict`) to make them block too. The Python API (`scan_source`, `scan_path`) still returns every rule's findings.

CostLint doesn't analyze LLM calls made through LlamaIndex, DSPy, Haystack, Semantic Kernel, CrewAI, Pydantic AI, AutoGen, smolagents, Agno or Mirascope yet. Since 0.5.0, when scanned files import one of them, the result says so, so that "no findings" isn't read as "no problems" in those calls.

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
costlint scan . --ignore CL005      # turn a rule off for this run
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
Rule    Severity Conf.  Line   File                         Title
----------------------------------------------------------------------------------------------------
CL002   [MED]    med    26     samples/bad_support_agent.py Broken Prompt Cache Prefix
CL003   [MED]    med    32     samples/bad_support_agent.py Missing Output Token Limit
CL004   [MED]    med    33     samples/bad_support_agent.py Top-Tier Model for a Simple Task

====================================================================================================
DETAILS
====================================================================================================

CL002  samples/bad_support_agent.py:26  Broken Prompt Cache Prefix
  Confidence: medium (usually right in review, but under 90% or on few findings; check before acting)
  Why:  The system prompt has a value that changes on every request, and the chat history and 229 characters (about 57 tokens) of fixed text come after it. Providers cache only an identical prompt start, so everything after the changing value is billed at the full input price on every call instead of the cached price.
  Changing value: datetime.now()
  Changes: on every request
  Cacheable content after it: the chat history and 229 characters (about 57 tokens) of fixed text
  Fix:  Move the changing value to the end: after the fixed text and the history, for example into the newest user message.
  Benefit: A fixed prompt start can be served from the provider's prompt cache, where repeated input tokens are billed at a discounted rate and can be processed faster. This applies only when the fixed part is longer than the provider's minimum for caching (a few hundred to a few thousand tokens, depending on the provider and model; Anthropic also needs cache_control).

CL003  samples/bad_support_agent.py:32  Missing Output Token Limit
  Confidence: medium (usually right in review, but under 90% or on few findings; check before acting)
  Why:  LLM call has no output token limit, so the length (and cost) of every reply is decided by the model, up to its maximum.
  Call: client.chat.completions.create()
  Model: claude-opus-5.5
  Output limit: none
  Fix:  Add an output limit sized to the expected reply (e.g. `max_tokens=...`).
  Benefit: An output limit caps what each reply can cost: a long-winded or stuck generation stops at the limit instead of running to the model's maximum output, which can be tens of thousands of tokens.
...
```

Every fact comes from the code, so you can check it by opening the file. `Benefit` says what fixing the finding gains, in general terms: how much it saves depends on your traffic and prices, which aren't in the code. Token counts are approximate (about 4 characters per token).

**Why no dollar amounts?** What a leak costs depends on how often the code runs and what you pay per token, and neither is in the code. Earlier versions showed estimates based on assumed traffic and token counts; 0.4.0 removed them so that every number CostLint shows can be verified. See [docs/COST_MODEL.md](https://github.com/Appemout/costLint/blob/main/docs/COST_MODEL.md).

### False alarms and settings

Silence a finding with a comment on the reported line (for a multi-line call, the first or last line):

```python
reply = client.messages.create(model=MODEL, messages=msgs)  # costlint: ignore[CL003]
while True:  # costlint: ignore[CL001]  -- paced by the job scheduler
```

`# costlint: ignore` without a rule list silences every rule on that line.

Is a warning wrong, or did CostLint miss a real problem? Please [report a wrong warning](https://github.com/Appemout/costLint/issues/new?template=wrong-warning.yml) or [a missed problem](https://github.com/Appemout/costLint/issues/new?template=missed-problem.yml) (a small made-up snippet is enough). Each confirmed report is fixed and added to the answer key in `benchmark/`, so it can't come back.

Project settings go in `pyproject.toml`. CostLint uses the nearest one (from the current directory upwards) that has a `[tool.costlint]` table, or the file passed with `--config`:

```toml
[tool.costlint]
exclude = ["examples", "scripts/*.py"]   # paths not to scan
ignore = ["CL005"]                       # rules to turn off
enable = ["CL001"]                       # experimental rules to turn on (off by default)
baseline = ".costlint-baseline.json"     # report only findings not in this file
```

`exclude` patterns are relative to the `pyproject.toml`. A pattern without `/` (`examples`, `*_demo.py`) matches any folder or file name; one with `/` (`scripts/*.py`, `src/legacy`) matches from the project root. Excluded paths are skipped even when passed explicitly, as the GitHub Action does.

### New SDKs, models and parameters

CostLint knows the common LLM APIs: OpenAI and every OpenAI-compatible provider (DeepSeek, Groq, xAI, Mistral, ...), Anthropic, Gemini/Vertex, LiteLLM and instructor. It also recognises the usual output-limit spellings (`max_tokens`, `max_output_tokens`, `maxOutputTokens`, `max_completion_tokens`, `max_new_tokens`, `num_predict`, `max_gen_len`, ...).

When a new SDK, an in-house wrapper or a new model isn't covered yet, teach CostLint in `pyproject.toml` instead of waiting for a release:

```toml
[tool.costlint]
llm-calls = ["think", "client.respond"]  # calls that send a prompt to a model
flagship-models = ["titan"]              # expensive models CL004 should know (name fragments)
output-limit-args = ["output_budget"]    # argument names that set an output limit
```

- `llm-calls`: a method name (`think`) or a dotted suffix (`client.respond`, matched on whole name parts). Matching calls are checked by CL003 for an output limit, and count as LLM calls for CL001 and CL004.
- `flagship-models`: plain text, matched case-insensitively anywhere in the model name.
- `output-limit-args`: exact argument names, case-insensitive.

### Adopting CostLint in an existing project (baseline)

An older codebase may already have dozens of findings. To start blocking new leaks without fixing every old one first, record the current findings once and commit the file:

```bash
costlint scan . --write-baseline .costlint-baseline.json
```

Then point CostLint at it, with `baseline = ".costlint-baseline.json"` in `[tool.costlint]` or `--baseline FILE`. Findings in the baseline are hidden and counted ("In baseline (not shown): 12"); only new ones are reported, and only they can fail `--fail-on-high`. A finding is matched by rule, file and the code on its line, not by line number, so editing other parts of the file doesn't bring old findings back. Re-run `--write-baseline` after fixing old findings to shrink the file.

### SARIF (GitHub code scanning, IDEs)

```bash
costlint scan . --sarif costlint.sarif
```

writes the findings as [SARIF 2.1.0](https://docs.oasis-open.org/sarif/sarif/v2.1.0/sarif-v2.1.0.html), with paths relative to the current directory. Upload it to GitHub code scanning (the action can do this, see below) to list findings under **Security → Code scanning**, or open it in an IDE with a SARIF viewer.

### pre-commit

To check staged files before every commit with [pre-commit](https://pre-commit.com), add to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/Appemout/costLint
    rev: v0.7.1
    hooks:
      - id: costlint
```

The commit is blocked only by high-severity findings; to block medium findings too (CL002, CL003, CL004, CL005), set `args: [--fail-on, medium]` on the hook. Since 0.5.0, every finding is printed, also when the hook passes (in 0.4.0, a passing hook prints nothing). Set `args: []` on the hook to report without blocking. `[tool.costlint]` settings apply.

### `costlint scan` options

| Option | Default | Description |
|--------|---------|-------------|
| `PATH ...` | | Files and/or directories. Directories skip `tests/`, `test_*.py`, virtualenvs, `build/`, etc. |
| `--files-from FILE` | | Read paths from a file (NUL- or newline-separated, `-` for stdin) |
| `--ignore RULES` | | Comma-separated rules to turn off (added to the `ignore` setting) |
| `--enable RULES` | | Comma-separated experimental rules to turn on, e.g. `CL001` (added to the `enable` setting) |
| `--config FILE` | nearest `pyproject.toml` | Where to read `[tool.costlint]` settings from |
| `--baseline FILE` | the `baseline` setting | Report only findings that aren't in this baseline |
| `--write-baseline FILE` | | Save all current findings as a baseline |
| `--sarif FILE` | | Also write the findings as SARIF 2.1.0 |
| `--fix` | off | Generate fixes with the Copilot SDK (sends affected files to Copilot); patches go to `--out` or `./costlint_out` |
| `--no-ai` | | No-op; scanning without AI is the default (kept for compatibility) |
| `--model NAME` | `$COSTLINT_MODEL` or `claude-haiku-4.5` | Model for live patching |
| `--out DIR` | none | Save `report.json`, `pr_comment.md` (and `--fix` patches) here. Without it, nothing is written |
| `--fail-on LEVEL` | off | Exit 1 if any finding of this severity or higher exists: `high`, `medium` or `low` (low-confidence rules excluded unless `--strict`) |
| `--fail-on-high` | off | Same as `--fail-on high` |
| `--strict` | off | Let low-confidence rules (CL001, when enabled) fail `--fail-on` / `--fail-on-high` too; also `strict = true` in `[tool.costlint]` |

`--runs` and `--pricing` were removed in 0.4.0 along with the dollar estimates. They are still accepted, with a warning, so existing scripts don't break.

Files written to `--out`:
- `report.json`: every finding with its facts, how many findings were ignored, and the files that couldn't be parsed or read (`skipped_files`), with the reason.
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

From a clone, `streamlit run app.py` also works. You can paste code (the leaky sample is pre-loaded) or scan a local folder or file. The UI shows each finding with the facts found in the code, and lets you preview and download the patch and diff. **Dry-run mode** is on by default and spends no AI credits.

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
      - uses: Appemout/costLint@v0.7.1
```

On every PR the action:
- scans the added or modified `.py` files, skipping test directories;
- marks each finding on its line in the PR's **Files changed** view (annotations);
- posts the report as a PR comment, and updates that same comment on later pushes;
- **fails the check if there are high-severity findings** (only CL001, which is off by default; set `fail-on: medium` to fail on CL002, CL003 and CL004 findings too).

To actually block merging, mark the check as **required** in your branch protection rules.

| Input | Default | Description |
|-------|---------|-------------|
| `paths` | changed files | Space-separated files/directories to scan instead |
| `exclude` | `(^\|/)tests?/` | Regex of changed paths to skip |
| `fail-on` | `high` | Lowest severity that fails the check: `high`, `medium` or `low` |
| `fail-on-high` | `true` | Set to `false` to never fail the check (comment only), whatever `fail-on` says |
| `comment` | `true` | Post/update the PR comment |
| `annotations` | `true` | Show findings on the changed lines of the PR |
| `upload-sarif` | `false` | Upload findings to GitHub code scanning (Security tab). Needs `security-events: write` in the workflow's `permissions` |
| `python-version` | `3.15` | Python used to run CostLint. Files with syntax newer than this Python are skipped (and listed), so use your project's version or newer |

The action reads `[tool.costlint]` from your repository's `pyproject.toml` (including `baseline`) and honours `# costlint: ignore` comments. These come from the PR's own branch, so a PR can silence its own findings by adding an ignore comment, an `ignore` rule or baseline entries, just as it could with any linter's suppressions. Review changes to them like any other code; a CODEOWNERS entry for `pyproject.toml` and the baseline file helps. The old `runs-per-month` input is ignored.

Outputs: `findings`, `high-findings`, `blocking-findings` (findings at the `fail-on` level that fail the check), `report-dir` (contains `report.json`, `pr_comment.md` and `costlint.sarif`), `sarif-file`. Fork PRs get a read-only token, so the comment is skipped with a warning; the check still runs. To comment on fork PRs too, copy [`costlint-comment.yml`](https://github.com/Appemout/costLint/blob/main/.github/workflows/costlint-comment.yml).

This repository runs the same action on its own PRs ([`costlint.yml`](https://github.com/Appemout/costLint/blob/main/.github/workflows/costlint.yml)). [`tests.yml`](https://github.com/Appemout/costLint/blob/main/.github/workflows/tests.yml) runs the test suite on Python 3.10–3.13.

---

## Python API

```python
import asyncio
from costlint.scanner import scan_source, scan_path
from costlint.patcher import generate_patch

findings = scan_path("src/")                       # or scan_source(code, "file.py")
for f in findings:
    print(f.rule_id, f.file_path, f.line_number, f.facts)

# Patch one file (dry_run=True: TODO comments only, no AI)
source = open("src/agent.py", encoding="utf-8").read()
file_findings = [f for f in findings if f.file_path.endswith("agent.py")]
patch = asyncio.run(generate_patch("src/agent.py", source, file_findings, dry_run=True))
print(patch.unified_diff)
```

> 0.4.0 removed `costlint.estimator`, `CostSummary`, `ScanReport.cost_summary` and the per-finding `estimated_monthly_*_usd` fields. Findings now have a `facts` dict instead.

---

## Development

```bash
pip install -e ".[dev]"
pytest -q                 # all offline (the Copilot SDK is faked)
python -m py_compile app.py src/costlint/app.py
```

```
costLint/
├── src/costlint/
│   ├── scanner.py      # AST rules CL001–CL005
│   ├── config.py       # [tool.costlint] settings
│   ├── baseline.py     # --baseline / --write-baseline
│   ├── sarif.py        # --sarif output
│   ├── patcher.py      # dry-run and Copilot SDK patching
│   ├── cli.py          # `costlint scan` / `costlint ui` (also `python -m costlint`)
│   ├── app.py          # Streamlit UI
│   └── models.py       # Pydantic v2 schemas
├── action.yml          # GitHub Action
├── app.py              # Streamlit Cloud entry point (runs costlint.app)
├── samples/            # leaky and clean example agents
├── tests/
├── benchmark/          # answer key: judged findings from real repos, checked in CI
└── docs/
    ├── COST_MODEL.md   # why CostLint shows facts, not dollar estimates
    ├── REAL_WORLD_TESTING.md # how accurate each rule is on real repos, round by round
    ├── RELEASING.md    # how to publish to PyPI
    ├── KNOWN_ISSUES.md # issue register and resolutions
    ├── FIX_PLAN.md
    └── archive/        # original spec and build logs (historical)
```

---

## License

MIT, see [LICENSE](https://github.com/Appemout/costLint/blob/main/LICENSE).

Issues and discussion: [github.com/Appemout/costLint/issues](https://github.com/Appemout/costLint/issues)

Security problems: please report them privately, as described in [SECURITY.md](https://github.com/Appemout/costLint/blob/main/SECURITY.md).
