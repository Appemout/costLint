# CostLint — Fix Plan

Fixes for every item in [KNOWN_ISSUES.md](KNOWN_ISSUES.md), grouped into phases. Each phase is one branch and one PR, kept green with `pytest`, and adds a **regression test for every bug it fixes** (written to fail before the fix).

Order: make what users touch today work (Phase 1), make results trustworthy (Phases 2–3), then the AI path (Phase 4), then docs (Phase 5).

> **Status (2026-11-30): all phases complete.** Phase 1 is in PR #2; Phases 2–5 are on `fix/phases-2-5`. See the Resolution column in [KNOWN_ISSUES.md](KNOWN_ISSUES.md).
>
> Open decisions were resolved with the recommended options (all easy to revisit):
> 1. **APP-1:** added `"error"` to `PatchResult.mode`.
> 2. **EST-1:** relabelled to waste / recoverable / residual; old JSON keys kept as deprecated aliases.
> 3. **PAT-5:** kept the Copilot SDK. `microsoft-copilot-sdk` 2.0.4 exists and its API was checked; it's pinned to `>=2.0.4,<3`. Not yet run live with credentials.
> 4. **DOC-4:** archived (moved to `docs/archive/`), not deleted.
> 5. **DOC-3:** canonical repo is `github.com/Appemout/costLint` (the git remote).
>
> Deviations from the plan below:
> - **CL005:** shipped as the informational "identifier" rule (option a).
> - **PAT-2:** files over 250 lines fall back to dry-run; region-based patching is not done.
> - **CI:** also added a fork-safe comment workflow (CI-4) and Node 24 action upgrades (CI-6).

---

## Phase 1 — Unbreak CI, CLI and UI (P0) · branch `fix/p0-breakages`

| Issue | Change | Test |
|-------|--------|------|
| CI-1 | Delete the "Download Copilot SDK runtime" step. | Workflow run on a test PR goes green. |
| CI-2, CI-3 | Run the scan **once** with `--fail-on-high` (`id: scan`, `continue-on-error: true`), post the comment with `if: always()`, then add a final step `if: steps.scan.outcome == 'failure'` → `exit 1`. Build the file list with `git diff -z … \| xargs -0`. Bump to `setup-python@v5`, `github-script@v7`. | Test PR with a planted CL001 → comment posted **and** check fails. Clean PR → passes. |
| APP-1 | Add `"error"` to the `PatchResult.mode` Literal (preferred: honest state), or reuse `mode="copilot_sdk"` with `syntax_valid=False`. | Unit test: `PatchResult(mode="error", …)` validates. |
| APP-2 | Folder scan only writes `st.session_state.scan_results`; remove the inline render. | Manual: scan `./samples`, results appear once. |
| CLI-1, CLI-2 | Keep the absolute path: add `Finding.display_path` (or keep a `{display: abs}` map in the CLI). Group findings by file, then patch each file once. Remove `break`. | Test with a fake `generate_patch` (monkeypatched): scanning a dir with 2 leaky files → 2 calls, each with the right absolute path. |

**Exit:** CI blocks a leaky PR; `costlint scan dir/` (live) patches every file; the Streamlit error path shows the error instead of crashing.

---

## Phase 2 — Scanner accuracy (P1/P2) · branch `fix/scanner-accuracy`

Start by adding the reproductions from KNOWN_ISSUES as failing tests in `tests/test_scanner_estimator.py` (or a new `tests/test_scanner_edge_cases.py`).

| Issue | Change |
|-------|--------|
| SCN-2 | Treat `+`, `.format`, `.join` as dynamic only if an operand is dynamic. Add `_is_dynamic_expr(node)`: string constants and `ALL_CAPS` names are static; calls to time/uuid/random and names containing `user_id/session_id/request_id/timestamp` are dynamic. Recurse through `BinOp` and `.format` args. |
| SCN-3 | Walk the `JoinedStr.values` in order, adding up the length of the static parts. Only flag a `FormattedValue` that starts before character 250. For `BinOp`, apply the same running offset left to right. Constant `PREFIX_WINDOW = 250`. |
| SCN-8 | In `visit_Dict`, build `{key: value}` for constant keys and check `role == "system"` → `content`, in any order. |
| SCN-4 | Infinite-loop check: `while True`, `while 1`, and `while <Name>` / `while not <Name>` where the name is never assigned a value inside the loop body and has no bound. Also visit `For` over `itertools.count()` / `iter(int, 1)`. |
| SCN-5 | LLM-call check: match **whole words** of snake_case bare-name calls (`classify_ticket` matches, `process_csv` doesn't), plus a small allowlist of known SDK call chains (`*.messages.create`, `*.chat.completions.create`, `*.responses.create`, `*.generate_content`, `*.invoke`, `*.send_and_wait`). Drop the "any method on `client`" rule. |
| SCN-6 | Guard check: look at both sides of every `Compare`, and accept an integer-literal bound when the other side is a counter incremented in the loop. Count `return`/`raise` under an `if` as exits, as well as `break`. |
| SCN-7 | CL004 lightweight = name hint **OR** (≤15 lines **AND** exactly one LLM call **AND** no loops). Match flagship models with a regex on token boundaries (`\bo[13]\b`, `opus`, `fable`, …), configurable in one list. |
| SCN-1 | Implement CL005: flag (a) MCP server configs/launch calls whose name or args contain `playwright`, `puppeteer`, `browser`, `chrome-devtools`, and (b) raise severity only when the surrounding function does nothing beyond a GET/fetch (no clicks, form fills or `evaluate`). Severity `low`. **If (b) proves too noisy, ship (a) alone as an informational finding and say so in the README.** |

**Exit:** all new edge-case tests pass; `bad_support_agent.py` still gives exactly 4 findings; `clean_support_agent.py` gives 0. Also run on 2–3 real open-source agent repos and note the false-positive rate in the PR description.

---

## Phase 3 — Honest cost numbers (P1) · branch `fix/estimator`

| Issue | Change |
|-------|--------|
| EST-1 | Rename the fields and labels to what they are: `estimated_waste_monthly_usd`, `estimated_recoverable_monthly_usd`, `recoverable_pct`. Keep the old `CostSummary` field names as aliases for one release so JSON readers don't break. Update CLI table, PR comment and Streamlit cards ("Estimated waste / mo", "Recoverable / mo"). |
| EST-2 | CL003: waste = excess tokens (900 − 250) × output rate; savings = waste (100%). Explain the assumption in a docstring. |
| EST-3 | CL004: remove `efficiency_gain`; savings = (flagship − lightweight) × runs. |
| General | Move the assumptions (`PRICING_TIERS`, per-rule token counts and rates) into one `ASSUMPTIONS` dict, add an optional `--pricing pricing.json` override, and print "Illustrative estimate — see docs/COST_MODEL.md" under every summary. Write `docs/COST_MODEL.md` with the formula for each rule. |

**Exit:** estimator tests updated to the new formulas (hand-computed expected values in each test); README example output regenerated.

---

## Phase 4 — Patcher hardening (P1/P2) · branch `fix/patcher`

| Issue | Change |
|-------|--------|
| PAT-1 | Build the "SPECIFIC FIXES" section from the findings: one instruction template per rule, filled with the detected values (model string, line, function). Unit-test the prompt builder (no SDK needed). |
| PAT-2 | `_build_context(source, findings, max_lines=250)`: send the file if it's ≤250 lines; otherwise send ±N lines around each finding plus imports, and ask for a patch to those regions only. Start with the simple rule: **files over 250 lines fall back to dry-run with a note**. Region patching can come later. |
| PAT-3 | After the repair retry fails, return `_generate_dry_run_patch(...)` with `agent_notes` explaining that the AI output was invalid. |
| PAT-4 | `finding_lines: dict[int, list[Finding]]`; emit one TODO per finding. |
| PAT-5 | Manual check (needs Copilot credentials): `pip install -e ".[ai]"`, run the signature check from the original spec §2.1 (docs/archive/ORIGINAL_SPEC.md), fix the calls (add `on_permission_request`), and record the verified SDK version as a pinned range in `pyproject.toml`. **If the package/API doesn't exist as described, decide whether to switch the live patcher to the Anthropic SDK instead. Owner decision.** |

**Exit:** prompt-builder and fallback unit tests pass using a fake client; one manual live run on `bad_support_agent.py` gives a valid patch.

---

## Phase 5 — Docs & repo tidy (P1/P3) · branch `chore/docs-cleanup`

| Issue | Change |
|-------|--------|
| DOC-1 | Rewrite the README claims to match what ships after Phases 1–4 (CL005 status, merge blocking, fallback behaviour). |
| DOC-2 | Regenerate the test list/count and example output from real runs. |
| DOC-3 | Choose the canonical repo URL; update `pyproject.toml` `[project.urls]`, README badges/links, `app.py:316`. Set the real author. |
| DOC-4 | Move the AI build logs into `docs/archive/` or delete them (owner decision); delete `src/__init__.py`. |
| CLI-3 | Shared `iter_python_files(path)` in `scanner.py`, used by both scanning and counting. *(Can be done in Phase 1 if convenient.)* |
| CLI-4 | Show the relative path in the PR comment; escape `\|` in cells. |
| CLI-5 | `encoding="utf-8"` on every `open(..., "w")`. |

Also add a small CI workflow (`tests.yml`) that runs `pytest` on 3.10–3.12 for every PR, so the 29+ tests guard every later change.

---

## Tracking

The phases map to GitHub issues/milestones. With `gh` authenticated (`gh auth login`), the register can be turned into issues:

```bash
gh label create P0 --color B60205; gh label create P1 --color D93F0B
gh label create P2 --color FBCA04; gh label create P3 --color C5DEF5
gh issue create --title "CI-1: Workflow installs Copilot runtime without SDK" \
  --label P0 --body "See docs/KNOWN_ISSUES.md#ci--github-actions"
```

## Open decisions for the owner

1. **APP-1:** add `"error"` to the `mode` Literal (recommended), or reuse the existing modes?
2. **EST-1:** rename to "waste/recoverable" (recommended), or model a true baseline spend (needs user input on total traffic)?
3. **PAT-5:** keep the Copilot SDK, or move the live patcher to the Anthropic API?
4. **DOC-4:** archive or delete the AI-generated status files?
5. **Canonical repo URL** for DOC-3.
