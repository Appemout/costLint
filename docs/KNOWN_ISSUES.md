# CostLint — Known Issues Register

> **Historical.** This register records the first audit (0.2.0, November 2026) and how each issue was fixed. The dollar figures below come from estimates that 0.4.0 removed ([COST_MODEL.md](COST_MODEL.md)). For the current accuracy of each rule and its known limits, see [REAL_WORLD_TESTING.md](REAL_WORLD_TESTING.md) and the [changelog](../CHANGELOG.md); new problems go to [GitHub issues](https://github.com/Appemout/costLint/issues).

Audit of `main` @ `2ff1af4` (2026-11-29). Baseline: 29/29 tests pass; `costlint scan samples/bad_support_agent.py --no-ai` reports 4 findings / $660 → $130.53.

Each issue has a stable ID used by [FIX_PLAN.md](FIX_PLAN.md).

**Severity:** P0 = broken for users today · P1 = wrong results / misleading claims · P2 = quality, edge cases · P3 = housekeeping
**Found:** ✅ confirmed by running code · 🔍 confirmed by reading code (not executed)

**Status (2026-11-30):** all issues resolved on branches `fix/p0-breakages` (PR #2) and `fix/phases-2-5`; 117 offline tests. Issues CI-4..6, PAT-6..9 and APP-3 were found while fixing. Live auto-fix verified with a real Copilot login on 2026-11-30. The details below describe the problems as originally found.

**Real-world testing (2026-11-30):** scanning 33 public agent repos found 14 more issues (RW-1..RW-14), fixed on branch `fix/real-world-accuracy`. See [REAL_WORLD_TESTING.md](REAL_WORLD_TESTING.md) for each issue, the method and the precision numbers.

---

## Summary

| ID | Sev | Area | Issue | Found | Resolution |
|----|-----|------|-------|-------|------------|
| CI-1 | P0 | CI | Workflow runs `python -m copilot` without installing the SDK → job likely fails | 🔍 | ✔ Phase 1 (#2) |
| CI-2 | P0 | CI | `--fail-on-high` step has `continue-on-error: true` → never blocks a merge | 🔍 | ✔ Phase 1 (#2) |
| CI-3 | P2 | CI | Scan runs twice; changed-file list breaks on paths with spaces | 🔍 | ✔ Phase 1 (#2) |
| APP-1 | P0 | UI | Patch error path builds `PatchResult(mode="error")` → `ValidationError` crash | ✅ | ✔ Phase 1 (#2) |
| APP-2 | P2 | UI | Folder-scan results render twice | 🔍 | ✔ Phase 1 (#2) |
| CLI-1 | P0 | CLI | Live patching only patches the first file | 🔍 | ✔ Phase 1 (#2) |
| CLI-2 | P0 | CLI | Live patching opens the *relativised* path → file not found when scanning a directory | 🔍 | ✔ Phase 1 (#2) |
| CLI-3 | P2 | CLI | "Scanned Files" count includes `tests/` that the scanner skips | 🔍 | ✔ Phase 3 |
| CLI-4 | P2 | CLI | PR comment shows only the file basename | 🔍 | ✔ Phase 3 |
| CLI-5 | P2 | CLI | Report/patch files written without `encoding="utf-8"` | 🔍 | ✔ Phase 1 (#2) |
| PAT-1 | P1 | Patcher | Live prompt hardcodes all 4 fixes and the model name `claude-opus-5.5` | 🔍 | ✔ Phase 4 |
| PAT-2 | P1 | Patcher | Sends whole file (spec: ≤250 lines around findings) | 🔍 | ✔ Phase 4 |
| PAT-3 | P1 | Patcher | No fallback to dry-run comments when AI output still fails `ast.parse` | 🔍 | ✔ Phase 4 |
| PAT-4 | P2 | Patcher | Dry-run drops findings that share a line | 🔍 | ✔ Phase 4 |
| PAT-5 | P2 | Patcher | `microsoft-copilot-sdk` package name and API not verified | 🔍 | ✔ Phase 4 — verified against SDK 2.0.4 |
| SCN-1 | P1 | Scanner | CL005 has no detector at all | 🔍 | ✔ Phase 2 — informational (low) rule |
| SCN-2 | P1 | Scanner | CL002 flags any `+`, `.format`, `.join` — false positives on constant concatenation | ✅ | ✔ Phase 2 |
| SCN-3 | P1 | Scanner | CL002 ignores the "first 250 chars" rule — flags dynamic content anywhere | ✅ | ✔ Phase 2 |
| SCN-4 | P1 | Scanner | CL001 only handles `while True` — misses `while not done:` and `for` retry loops | ✅ | ✔ Phase 2 |
| SCN-5 | P2 | Scanner | CL001 LLM-call detection uses loose substrings (`run`, `process`, `query`) | 🔍 | ✔ Phase 2 |
| SCN-6 | P2 | Scanner | CL001 guard check only finds `max_*` on the right side of a comparison | 🔍 | ✔ Phase 2 |
| SCN-7 | P2 | Scanner | CL004 "≤35 lines" makes almost every function "lightweight" | 🔍 | ✔ Phase 2 |
| SCN-8 | P2 | Scanner | CL002 dict check only looks at the key immediately after `"role"` | 🔍 | ✔ Phase 2 |
| EST-1 | P1 | Estimator | "Current Monthly Spend" is actually total *waste* | 🔍 | ✔ Phase 3 |
| EST-2 | P1 | Estimator | CL003 saves only 50% of tokens that are, by definition, all removed by the cap | 🔍 | ✔ Phase 3 |
| EST-3 | P1 | Estimator | CL004 applies a 0.97 factor on top of an already-computed price delta | 🔍 | ✔ Phase 3 |
| DOC-1 | P1 | Docs | README claims "detect all 5 patterns" and "merge blocking" | 🔍 | ✔ Phase 5 |
| DOC-2 | P3 | Docs | README says 18 tests (actual: 29) | ✅ | ✔ Phase 5 |
| DOC-3 | P3 | Repo | Inconsistent repo URLs; `pyproject` author is "Copilot" | 🔍 | ✔ Phase 5 |
| CI-4 | P2 | CI | Fork PRs get a read-only token → comment step fails | 🔍 | ✔ Phase 5 — `costlint-comment.yml` (active once on `main`) |
| CI-5 | P3 | CI | `xargs` can split a huge file list → only the last batch is reported | 🔍 | ✔ Phase 3/5 — `--files-from` |
| CI-6 | P3 | CI | Actions target deprecated Node 20 (`checkout@v4`, `setup-python@v5`, `github-script@v7`) | ✅ | ✔ Phase 5 — node24 majors |
| PAT-6 | P1 | Patcher | `session.disconnect()` is async but was never awaited → sessions leak | ✅ | ✔ Phase 4 |
| PAT-7 | P1 | Patcher | Unified diffs malformed (`--- a.py+++ a.py (patched)@@ …` on one line) → `.patch` files don't apply | ✅ | ✔ Phase 4 |
| PAT-8 | P2 | Patcher | Empty AI reply passed `ast.parse("")` and was accepted as a valid patch | 🔍 | ✔ Phase 4 |
| PAT-9 | P1 | Patcher | AI replies lack a final newline and the diff had no `\ No newline at end of file` marker → `git apply` rejects live `.patch` files as corrupt | ✅ found in first live run | ✔ Phase 4 follow-up |
| APP-3 | P2 | UI | `requirements.txt` didn't install CostLint itself (`src/` layout) → `import costlint` likely fails on Streamlit Cloud | 🔍 | ✔ Phase 5 — `.[ui,ai]` (not verified on Cloud) |
| DOC-4 | P3 | Repo | Six AI-generated status files clutter the root; stray `src/__init__.py` | 🔍 | ✔ Phase 5 — moved to docs/archive/ |
| RW-1..14 | P1/P2 | Scanner, patcher, CLI | False alarms and missed leaks found on 33 real repos: CL005 noise, human-paced loops, missed retry loops and LiteLLM calls, substring endpoint matching, module-level/date-only CL002, fixed `max_tokens=250` auto-fix, Windows console crash | ✅ real repos | ✔ `fix/real-world-accuracy`, see [REAL_WORLD_TESTING.md](REAL_WORLD_TESTING.md) |
| CI-7 | P2 | Tests | Test snippets used Python 3.12-only f-string quoting; on 3.10/3.11 they failed to parse and some "not flagged" tests passed without testing anything (caught by CI on PR #5) | ✅ CI | ✔ Quoting fixed; CL002 test helper now asserts every snippet parses |
| PKG-1 | P1 | Packaging | `microsoft-copilot-sdk` requires Python 3.11+, but `costlint[ai]` claimed 3.10 support, so installing it failed on 3.10 | ✅ uv on 3.10 | ✔ `python_version >= '3.11'` marker; on 3.10 live mode explains it needs 3.11+ |

---

## Details

### CI — GitHub Actions ([.github/workflows/costlint.yml](../.github/workflows/costlint.yml))

**CI-1 — Copilot runtime step will fail** (P0) · [costlint.yml:32-34](../.github/workflows/costlint.yml#L32-L34)
`pip install .` installs only core deps (pydantic). The `ai` extra is optional, so `python -m copilot download-runtime --in-process` should fail with `No module named copilot` and stop the job. The step isn't needed anyway: the scan uses `--no-ai`.

**CI-2 — Merge is never blocked** (P0) · [costlint.yml:72-76](../.github/workflows/costlint.yml#L72-L76)
The `--fail-on-high` step has `continue-on-error: true`, so high-severity findings never fail the check. This contradicts the README's "Automated PR Merge Blocking".

**CI-3 — Duplicate scan, fragile file list** (P2)
The scan runs twice (once for the report, once for `--fail-on-high`). It can run once with `--fail-on-high` after the comment is posted. `xargs` plus unquoted `${{ steps.changed_files.outputs.files }}` breaks on paths with spaces. `actions/setup-python@v4` and `actions/github-script@v6` are outdated majors.

### UI — Streamlit ([app.py](../app.py))

**APP-1 — Crash in the patch error handler** (P0) · [app.py:472-480](../app.py#L472-L480)
`PatchResult.mode` is `Literal["copilot_sdk", "dry_run"]` ([models.py:36](../src/costlint/models.py#L36)). Building `PatchResult(mode="error", ...)` inside the `except` block raises a `ValidationError`, so any patch failure crashes the page instead of showing the error. Reproduced.

**APP-2 — Folder scan renders twice** (P2) · [app.py:410-427](../app.py#L410-L427)
The folder scan renders metrics and findings inline and also stores `scan_results`. The shared block at the bottom of `main()` then renders them a second time.

### CLI ([src/costlint/cli.py](../src/costlint/cli.py))

**CLI-1 — Only the first file is patched** (P0) · [cli.py:174](../src/costlint/cli.py#L174)
`break  # Only process first file for now` stops after one file. Multi-file scans silently get one patch.

**CLI-2 — Live patching reads the wrong path** (P0) · [cli.py:108](../src/costlint/cli.py#L108), [cli.py:162](../src/costlint/cli.py#L162)
`finding.file_path` is rewritten to be relative to `scan_root` (the scanned directory) before patching, then opened relative to the CWD. `costlint scan somedir/` (without `--no-ai`) fails with "file not found". The real path must be kept separately from the display path.

**CLI-3 — Wrong scanned-file count** (P2) · [cli.py:182-189](../src/costlint/cli.py#L182-L189)
`_count_py_files` doesn't skip `tests`/`test` dirs or `test_*.py`, but `scan_path` does ([scanner.py:55-61](../src/costlint/scanner.py#L55-L61)). The two lists of exclusions should be one shared function.

**CLI-4 — PR comment loses directories** (P2) · [cli.py:294](../src/costlint/cli.py#L294), [cli.py:302](../src/costlint/cli.py#L302)
`Path(f.file_path).name` collapses `a/utils.py` and `b/utils.py` into the same name. The relative path should be shown. Unescaped `|` in fix text would also break the table.

**CLI-5 — Encoding** (P2) · [cli.py:248](../src/costlint/cli.py#L248), [cli.py:259](../src/costlint/cli.py#L259), [cli.py:263](../src/costlint/cli.py#L263)
`report.json`, `.patch` and `_patched.py` are written with the platform default encoding (cp1252 on Windows), so non-ASCII source raises `UnicodeEncodeError`.

### Patcher ([src/costlint/patcher.py](../src/costlint/patcher.py))

**PAT-1 — Hardcoded prompt** (P1) · [patcher.py:198-216](../src/costlint/patcher.py#L198-L216)
The prompt always asks for all four fixes and names `claude-opus-5.5` explicitly, whatever was actually found. The model may then make changes nobody asked for (for example, inventing a loop bound when there is no CL001 finding). The instructions should be built from the actual findings, with the detected model value.

**PAT-2 — Whole file sent** (P1)
The spec ([original spec §2.2](archive/ORIGINAL_SPEC.md)) says to send at most 250 lines around the findings. The code sends the full file, which costs more and exposes more code.

**PAT-3 — No fallback on invalid output** (P1) · [patcher.py:222-236](../src/costlint/patcher.py#L222-L236)
If the single repair retry still fails `ast.parse`, the result is returned with `syntax_valid=False`. The spec says to fall back to `_generate_dry_run_patch`.

**PAT-4 — Dry-run drops findings on the same line** (P2) · [patcher.py:53](../src/costlint/patcher.py#L53)
`{f.line_number: f for f in findings}` keeps only the last finding per line. It should group findings into a list per line.

**PAT-5 — SDK unverified** (P2)
`microsoft-copilot-sdk`, `CopilotClient(mode="coding-agent")`, `create_session(system_message=...)` and `send_and_wait(..., max_tool_turns=...)` haven't been checked against a real installed package. The spec also requires `on_permission_request`, which isn't passed. Needs a manual check with real credentials.

### Scanner ([src/costlint/scanner.py](../src/costlint/scanner.py))

**SCN-1 — CL005 not implemented** (P1)
The model, estimator ([estimator.py:130](../src/costlint/estimator.py#L130)) and README define CL005 (browser MCP when plain HTTP fetching would do), but no visitor ever emits it.

**SCN-2 — CL002 false positives** (P1) · [scanner.py:576-580](../src/costlint/scanner.py#L576-L580)
Any `+` concatenation, `.format()` or `.join()` assigned to a `*system*`/`*instruction*` name is flagged. Reproduced:
```python
BASE = "a"; EXTRA = "b"
SYSTEM_PROMPT = BASE + EXTRA   # → CL002 (wrong)
```

**SCN-3 — No 250-char prefix check** (P1)
`_has_dynamic_prefix` checks the whole string, not only the prefix that gets cached. Reproduced: an f-string with 400 static chars followed by `{datetime.now()}` is flagged, even though the cache prefix is intact.

**SCN-4 — CL001 coverage is narrow** (P1) · [scanner.py:242-244](../src/costlint/scanner.py#L242-L244)
Only the literal `while True` counts as infinite. Reproduced: `while not done: client.messages.create(...)` → no finding. Other misses: `while 1:`, and `for _ in itertools.count()` retry loops.

**SCN-5 — Loose LLM-call heuristic** (P2) · [scanner.py:315-323](../src/costlint/scanner.py#L315-L323)
Bare-name calls match if they contain substrings such as `run`, `process`, `query` or `ask` (so `rerun_cleanup()`, `task_list()` and `process_csv()` all match). Any method on objects named `client`/`session`/`agent` also counts as an LLM call.

**SCN-6 — Guard check is one-sided** (P2) · [scanner.py:246-256](../src/costlint/scanner.py#L246-L256)
It only checks `Compare.comparators`, so `attempts < max_turns` passes but `max_turns > attempts` and `attempts < 5` are missed. `_has_break_guard` ([scanner.py:337](../src/costlint/scanner.py#L337)) accepts any `if: break`, even ones that don't limit retries, and ignores `return`/`raise`.

**SCN-7 — CL004 "lightweight" is too broad** (P2) · [scanner.py:446-449](../src/costlint/scanner.py#L446-L449), [scanner.py:500](../src/costlint/scanner.py#L500)
`is_lightweight = (≤35 lines) OR (name hint)`. Nearly every function is ≤35 lines, so the name hint barely matters and a short complex reasoning function using Opus gets flagged. Substring matching on `"o1"`/`"o3"` can also hit unrelated model IDs.

**SCN-8 — CL002 dict key order** (P2)
`visit_Dict` only checks the `"content"` key immediately after `"role"`. `{"content": f"...{uuid4()}", "role": "system"}` is missed.

### Estimator ([src/costlint/estimator.py](../src/costlint/estimator.py))

**EST-1 — "Current spend" is total waste** (P1) · [estimator.py:49](../src/costlint/estimator.py#L49)
`current_spend = total_waste`. The UI, CLI and PR comment label it "Current Monthly Spend", and "Savings %" is really savings ÷ waste. Either relabel ("Estimated waste", "Recoverable") or model a baseline spend.

**EST-2 — CL003 halves a full saving** (P1) · [estimator.py:98-108](../src/costlint/estimator.py#L98-L108)
Waste is defined as the 650 excess output tokens that the cap removes, then savings = 50% of that. Either waste should be total output cost (900 tokens) with savings equal to the excess, or savings should be 100% of the defined waste. The model needs to be consistent and documented.

**EST-3 — CL004 double discount** (P1) · [estimator.py:115](../src/costlint/estimator.py#L115), [estimator.py:127](../src/costlint/estimator.py#L127)
`savings = (flagship − lightweight) × runs × 0.97`. The difference already reflects the cheaper model, so the extra 0.97 understates savings by 3%.

*General:* `PRICING_TIERS` uses three generic tiers, not per-model prices. Outputs should be labelled "illustrative", and a pricing config would let users plug in real prices.

### Docs & repo

**DOC-1 — Overclaiming README** (P1): "Detect all 5 cost patterns" (CL005 missing), "Automated PR Merge Blocking" (CI-2), "Surgical AST-Verified Patches" (PAT-3).
**DOC-2 — Stale test count** (P3): README shows 18 tests and their output; the suite has 29.
**DOC-3 — URLs/metadata** (P3): README and `pyproject` point to `madhav-fd/customer-delivery-copilot-app`; the app sidebar ([app.py:316](../app.py#L316)) points to `Appemout/costLint`; the `pyproject` author is "Copilot".
**DOC-4 — Clutter** (P3): `APP_CODE_CHANGES.md`, `APP_FIXES_COMPLETE.md`, `APP_FIXES_SUMMARY.md`, `APP_FIX_INDEX.md`, `BUILD_COMPLETE.md`, `GITHUB_PUSH_READY.md`, `PRODUCTION_READINESS.md` are AI-generated build logs. `src/__init__.py` is unused (the package lives in `src/costlint/`).
