# CostLint — Pre-Merge AI Token Cost & Loop Safety Linter + Auto-Patcher

> **Instructions for GitHub Copilot (VS Code Agent Mode):**
> You are the lead Python engineer building **CostLint**. Read this entire specification before creating files. Build **one phase at a time**, run the verification command at the end of each phase, fix any errors immediately, and ensure all offline tests pass.

---

## 1. Project Overview & Architecture

**CostLint** catches preventable AI API cost leaks and runaway agent loops in Python codebases before code is merged. It operates as a two-stage pipeline:

1. **Deterministic AST Scanner & Cost Estimator (`src/scanner.py`, `src/estimator.py`):** Parses `.py` files using Python's built-in `ast` module to detect concrete anti-patterns (unbounded agent loops, broken prompt-cache prefixes, missing `max_tokens` caps, over-provisioned flagship models in simple helpers, and heavy browser MCP usage) with exact line numbers and illustrative monthly spend projections—consuming no AI credits.
2. **Copilot SDK Auto-Patcher (`src/patcher.py`):** Sends only flagged code snippets and AST findings to a `CopilotClient` session (`microsoft-copilot-sdk`) to filter false positives, generate a refactored Python file, validate the patched code via `ast.parse()`, and produce a unified diff.
3. **Dual Interface (`src/cli.py`, `app.py`):** Ships with both a **CLI** (`python -m src.cli scan ...` for terminal checks and GitHub Actions PR workflows) and a **Streamlit Web UI** (`app.py`) pre-loaded with a leaky sample agent script for immediate visual demos.

---

## 2. Engineering Guardrails & SDK Rules

1. **Microsoft Copilot SDK Setup & Runtime Inspection (`Python 3.11+`):**
   - Use **`microsoft-copilot-sdk`** (not deprecated `github-copilot-sdk`) and download the in-process runtime via `python -m copilot download-runtime --in-process`.
   - **Mandatory Runtime Signature Check Before Writing `src/patcher.py`:** Because `microsoft-copilot-sdk` v2.0 introduced updated session options, run a quick inspection command during Phase 1:
     `python -c "import copilot, inspect; print(dir(copilot)); print(inspect.signature(copilot.CopilotClient.create_session)); print(inspect.signature(copilot.CopilotSession.send_and_wait))"`
     Use the inspected module attributes (`CopilotClient`, `PermissionHandler`, `define_tool`) and keyword arguments (`on_permission_request=PermissionHandler.approve_all`, `send_and_wait`) so all calls match the installed SDK version.
   - Manage `CopilotClient` and session lifecycles cleanly using `async with` or `try...finally` blocks that call `destroy()` and `stop()`.
2. **Credit Conservation Controls:**
   - Keep `src/scanner.py` and `src/estimator.py` 100% deterministic Python with no LLM calls.
   - Provide a `--no-ai` CLI flag and a **Dry-Run Mode (0 AI Credits)** toggle in Streamlit so scanning, cost estimation, and UI testing work offline without spending Copilot premium requests.
   - Pass only the target file (capped at `250` lines around flagged findings) rather than whole multi-file repositories to the Copilot SDK.
3. **Syntax Safety Validation:**
   - Validate every AI-generated refactored file with `ast.parse(patched_code)` before accepting it. If `ast.parse()` raises `SyntaxError`, send the error message back to the session once for repair; if validation still fails, fall back cleanly to rule-level inline comment patches.

---

## 3. Target Repository Structure

```text
costlint/
├── costLint.md
├── README.md
├── requirements.txt
├── .github/
│   └── workflows/
│       └── costlint.yml              # Ready-to-use GitHub Actions workflow for PR scans
├── src/
│   ├── __init__.py
│   ├── models.py                     # Pydantic v2 schemas for findings, cost breakdown, and patches
│   ├── scanner.py                    # Python AST static analyzer (5 concrete rules)
│   ├── estimator.py                  # Configurable monthly token & dollar savings calculator
│   ├── patcher.py                    # Copilot SDK refactorer + ast.parse() validator + unified diff
│   └── cli.py                        # CLI (`scan`, markdown PR comment formatter, JSON/patch export)
├── app.py                            # Streamlit Web UI (Paste Code or Scan Path -> Metrics -> Diff)
├── samples/
│   ├── bad_support_agent.py          # Deliberately leaky Python AI agent (4 planted bugs for demo)
│   └── clean_support_agent.py        # Reference optimized version for automated test verification
└── tests/
    └── test_scanner_estimator.py     # Offline pytest suite (0 AI credits)
```

---

## 4. Detailed Module Specifications

### 4.1 `requirements.txt`
```text
microsoft-copilot-sdk>=2.0.0
streamlit>=1.38.0
pydantic>=2.7.0
pytest>=8.0.0
pytest-asyncio>=0.24.0
```

### 4.2 `src/models.py` (Pydantic v2 Schemas)
Define clean, JSON-serializable data models:
- `Finding`:
  - `rule_id: Literal["CL001", "CL002", "CL003", "CL004", "CL005"]`
  - `title: str`
  - `severity: Literal["high", "medium", "low"]`
  - `file_path: str`
  - `line_number: int`
  - `end_line_number: int`
  - `function_name: str | None`
  - `snippet: str`
  - `explanation: str`
  - `recommended_fix: str`
  - `estimated_monthly_waste_usd: float`
  - `estimated_monthly_savings_usd: float`
- `CostSummary`:
  - `runs_per_month: int`
  - `estimated_current_monthly_usd: float`
  - `estimated_optimized_monthly_usd: float`
  - `estimated_monthly_savings_usd: float`
  - `savings_percentage: float`
- `PatchResult`:
  - `mode: Literal["copilot_sdk", "dry_run"]`
  - `file_path: str`
  - `original_code: str`
  - `patched_code: str`
  - `unified_diff: str`
  - `syntax_valid: bool`
  - `agent_notes: str`
- `ScanReport`:
  - `scanned_files: int`
  - `findings: list[Finding]`
  - `cost_summary: CostSummary`
  - `patches: list[PatchResult]`

### 4.3 `src/scanner.py` (Deterministic Python AST Scanner)
Implement `def scan_source(source_code: str, file_path: str = "<input>") -> list[Finding]` and `def scan_path(target_path: str) -> list[Finding]` (recursively scanning `.py` files while skipping `.venv`, `venv`, `__pycache__`, `.git`, `node_modules`).

Implement these **5 concrete AST detection rules**:
1. **`CL001` — Unbounded Agent / Tool Retry Loop (`high`):**
   - Detect `ast.While` nodes where `test` is constant truthy (`while True:`) or lacks a numeric comparison/turn guard (`max_turns`, `max_steps`, `max_retries`, `iterations`), AND the loop body contains an LLM or tool invocation (`create`, `invoke`, `send`, `send_and_wait`, `generate_content`, `run_tool`, `execute`).
   - Check whether the loop body contains an explicit `break` guarded by a counter; if absent, emit `CL001` with exact `line_number` and `end_line_number`.
2. **`CL002` — Broken Prompt Cache Prefix (`high`):**
   - Detect prompt assignments (`system_prompt`, `SYSTEM_PROMPT`, `instructions`, `base_prompt`) or `dict` literals containing `"role": "system"` where the value is an `ast.JoinedStr` (f-string), `.format()` call, or `+` binary string concatenation containing dynamic expressions (`datetime`, `time`, `uuid`, `random`, `now`, `today`, `user_id`, `session_id`, `request_id`, `timestamp`) in the **first 250 characters** of the prompt.
   - Explanation: Dynamic variables at the start of a system prompt invalidate provider prefix caching on every call; moving dynamic context to the end of the prompt or into the user message preserves the static prefix cache.
3. **`CL003` — Missing Output Token Limit (`max_tokens`) (`medium`):**
   - Detect `ast.Call` nodes invoking common LLM completion methods (`completions.create`, `messages.create`, `responses.create`, `generate_content`) that omit `max_tokens`, `max_output_tokens`, or `max_completion_tokens` in keyword arguments.
4. **`CL004` — Over-Provisioned Flagship Model in Lightweight Function (`medium`):**
   - Detect `ast.Constant` string arguments matching expensive flagship model identifiers (`opus`, `fable`, `o1`, `o3`, `gpt-5-pro`, `gpt-4.5`) inside functions (`ast.FunctionDef` / `ast.AsyncFunctionDef`) that are either short (`<= 35` lines) or have lightweight task names (`classify`, `route`, `tag`, `triage`, `extract`, `summarize`, `parse`, `check`, `validate`).
5. **`CL005` — Stateful Browser MCP Server in Config/Code (`low`):**
   - Detect string literals referencing `@playwright/mcp` or `mcp-server-puppeteer` where lightweight HTTP fetching or CLI browser invocations can substantially reduce per-turn token overhead.

### 4.4 `src/estimator.py` (Illustrative Monthly Cost & Savings Engine)
Implement `def estimate_costs(findings: list[Finding], runs_per_month: int = 25_000) -> tuple[list[Finding], CostSummary]`:
- Define clear, configurable illustrative per-1M token reference rates (USD):
  - **Flagship Tier:** `$4.00` input / `$20.00` output per 1M tokens
  - **Standard Tier:** `$2.00` input / `$10.00` output per 1M tokens
  - **Lightweight Tier:** `$0.10` input / `$0.50` output per 1M tokens
- Apply transparent per-rule baseline assumptions (scaled proportionally to `runs_per_month`):
  - `CL001` (Unbounded loop): Models 1% of runs hitting a 15-turn retry loop (~30K input + 3K output tokens per incident) vs. capped `max_turns=4` (~70% waste reduction).
  - `CL002` (Broken prompt cache): Models a 3,500-token static system prompt re-billed at full Standard input rate every run vs. an ~85% cached prefix discount when the static prefix is placed first.
  - `CL003` (Missing `max_tokens`): Models uncapped output averaging 900 tokens vs. 250 tokens with an explicit `max_tokens` cap at Standard output rate.
  - `CL004` (Flagship model in simple helper): Models 1,500 input + 300 output tokens per run at Flagship rate vs. Lightweight rate (~97% reduction).
  - `CL005` (Heavy browser MCP): Models ~110K tokens vs. ~25K tokens per browser task across 10% of runs.
- Populate `estimated_monthly_waste_usd` and `estimated_monthly_savings_usd` on each `Finding` and aggregate totals into `CostSummary`.

### 4.5 `src/patcher.py` (Copilot SDK Refactorer & Diff Engine)
Implement `async def generate_patch(file_path: str, source_code: str, findings: list[Finding], model: str | None = None, dry_run: bool = False) -> PatchResult`:
1. If `findings` is empty, return immediately with `patched_code = source_code`, `unified_diff = ""`, and `syntax_valid = True`.
2. **Dry-Run Mode (`dry_run=True`):** Generate a clean annotated version of `source_code` inserting inline `# TODO(CostLint <rule_id>): <recommended_fix>` comments above each flagged line, validate via `ast.parse()`, compute `unified_diff`, and consume 0 AI credits.
3. **Live Copilot SDK Mode (`dry_run=False`):**
   - Start `CopilotClient()` inside `async with`.
   - Register a lightweight read-only tool via `define_tool` (`lookup_costlint_rule_pattern`) returning concrete Python refactor patterns for `CL001`–`CL005`.
   - Create a session with `on_permission_request=PermissionHandler.approve_all`, a lightweight default model (preferring `gpt-5-mini` or `gpt-6-luna` if listed by `client.list_models()`, otherwise SDK default), and `system_message={"mode": "append", "content": "..."}` instructing the model to return **only valid, complete refactored Python code** preserving original business logic while resolving every reported `Finding`.
   - Strip markdown code fences if present, validate with `ast.parse(patched_code)` (performing at most 1 self-correction turn if `SyntaxError` occurs), and generate `unified_diff` via `difflib.unified_diff`.
   - Handle missing CLI authentication gracefully with a clear error message guiding the user to run `copilot login` or use `--no-ai` mode.

### 4.6 `src/cli.py` & `.github/workflows/costlint.yml`
- **`src/cli.py`:** Use `argparse` to support:
  `python -m src.cli scan <target_path> [--runs 25000] [--no-ai] [--model <model_id>] [--out ./costlint_out] [--fail-on-high]`
  - Print a readable terminal summary table (Rule ID, Line, Severity, Monthly Savings, Total Savings).
  - Write `report.json`, `pr_comment.md` (formatted GitHub PR review comment with cost table + diff), and patched `.py` / `.patch` files into `--out`.
  - Exit with code `1` when `--fail-on-high` is passed and at least one `high` severity finding exists.
- **`.github/workflows/costlint.yml`:** Provide a ready-to-copy GitHub Actions workflow triggered on `pull_request` that runs `python -m src.cli scan . --no-ai --out ./costlint_out` and posts `pr_comment.md` to the PR via `gh pr comment`.

### 4.7 `app.py` (Streamlit Web Dashboard)
Build a clean, responsive Streamlit UI (`streamlit run app.py`):
- **Sidebar:**
  - Branding: **CostLint** — *Catch AI Token Leaks Before Merge*
  - **Runs / Month** number input / slider (default `25,000`, step `5,000`).
  - **Dry-Run Mode (0 AI Credits)** checkbox (allows offline testing of UI & AST engine; uncheck to run live Copilot SDK code refactoring).
  - **Copilot Model** text/select input (defaults to lightweight tier to conserve monthly credits).
- **Main Area:**
  - Two tabs:
    - **Tab 1 — Paste Python Code:** Pre-populated with `samples/bad_support_agent.py` so clicking **"Scan & Optimize"** immediately demonstrates a multi-bug catch and refactor.
    - **Tab 2 — Scan Local Folder / File Path:** Text input for a local directory or `.py` file path.
  - **Results Dashboard:**
    - 4 top metric cards: **Leaks Found**, **Current Est. Spend (`/mo`)**, **Optimized Spend (`/mo`)**, **Projected Savings (`/mo` & `%`)**.
    - **Detected Issues List:** Expandable cards per finding showing Rule ID, Severity badge, exact Line Numbers, Code Snippet, Monthly Waste, and Concrete Fix.
    - **Refactored Code & Unified Diff:** Tabs (`Unified Diff` vs `Full Patched File`) with syntax validation badge (`AST Validated`) and **Download Patched `.py`**, **Download `.patch`**, and **Download `report.json`** buttons.

### 4.8 `samples/` & `tests/test_scanner_estimator.py`
1. **`samples/bad_support_agent.py`:** Realistic ~65-line Python customer-support agent containing 4 deliberate leaks:
   - `CL002`: `SYSTEM_PROMPT = f"Current time: {datetime.now()} | Request: {uuid.uuid4()}\nYou are an enterprise billing assistant..."`
   - `CL004`: `def classify_ticket(text: str)` using `model="claude-opus-5.5"` for a 3-way routing label.
   - `CL003`: `client.chat.completions.create(...)` with no `max_tokens` parameter.
   - `CL001`: `while True:` tool-calling loop with no turn cap.
2. **`samples/clean_support_agent.py`:** Fixed version of the same agent (static prompt prefix, `claude-haiku-5.5` for classification, `max_tokens=300`, `max_turns=5` loop guard) that produces `0` findings.
3. **`tests/test_scanner_estimator.py`:** Offline `pytest` suite verifying:
   - `scan_source` on `samples/bad_support_agent.py` detects all 4 rules (`CL001`, `CL002`, `CL003`, `CL004`) with accurate line numbers.
   - `scan_source` on `samples/clean_support_agent.py` returns `0` findings.
   - `estimate_costs` scales linearly with `runs_per_month` and calculates positive savings.
   - `generate_patch(..., dry_run=True)` produces valid `ast.parse()` output and a non-empty `unified_diff`.

---

## 5. Step-by-Step Build & Verification Phases

Execute sequentially. Run every verification command before advancing to the next phase.

- **Phase 1 — Bootstrap & SDK Inspection:**
  1. Create directories (`src/`, `samples/`, `tests/`, `.github/workflows/`), `requirements.txt`, and `README.md`.
  2. Install dependencies inside `.venv`:
     `pip install -r requirements.txt && python -m copilot download-runtime --in-process`
  3. Inspect the installed `copilot` Python package signatures (`CopilotClient`, `create_session`, `PermissionHandler`, `define_tool`, `send_and_wait`) to ensure exact v2 compatibility.

- **Phase 2 — Models, AST Scanner & Cost Estimator:**
  1. Implement `src/models.py`, `src/scanner.py`, and `src/estimator.py`.
  2. Create `samples/bad_support_agent.py`, `samples/clean_support_agent.py`, and `tests/test_scanner_estimator.py`.
  3. **Verify:** Run `pytest -v`. All tests must pass offline.

- **Phase 3 — Copilot SDK Auto-Patcher (`src/patcher.py`):**
  1. Implement `generate_patch` with `dry_run=True` support, `ast.parse()` verification, and `CopilotClient` refactoring.
  2. **Verify:** Run `pytest -v`, then run a single live Copilot SDK smoke test on `samples/bad_support_agent.py` and confirm `syntax_valid=True` via `ast.parse()`.

- **Phase 4 — CLI, GitHub Workflow & Streamlit UI (`src/cli.py`, `app.py`):**
  1. Implement `src/cli.py`, `.github/workflows/costlint.yml`, and `app.py`.
  2. **Verify:** Run `python -m src.cli scan samples/bad_support_agent.py --no-ai --out ./demo_out` and confirm `report.json`, `pr_comment.md`, and `.patch` files are generated cleanly.

- **Phase 5 — Final Live Demo Check & Documentation:**
  1. Launch `streamlit run app.py` and verify both the pre-loaded `bad_support_agent.py` tab and local folder scan tab render metrics, findings, and downloadable diffs cleanly.
  2. Update `README.md` with clear setup commands, sample CLI output, and architecture overview.