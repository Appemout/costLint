# Changelog

## 0.3.1

**New**
- **GitHub Action.** `uses: Appemout/costLint@v0.3.1` scans a PR's changed Python files, posts the report as a PR comment (updating it on later pushes, not adding new ones) and fails the check on high-severity findings. Before, using CostLint in another repo meant copying about 100 lines of workflow YAML.
- **`costlint ui`** opens the web UI from a pip install. The app and its demo now ship inside the package; before, they only existed in a clone of the repo.
- **`costlint --version`.**

**Changed**
- **Terminal-only by default.** `costlint scan .` only prints results, like other linters. It never writes files into your project and never sends code to Copilot.
  - Before, every scan created `./costlint_out/` in your project, and scans without `--no-ai` sent code to Copilot.
  - `--out DIR` saves `report.json` and `pr_comment.md`.
  - AI auto-fix is opt-in with the new `--fix` flag; patches go to `--out` or `./costlint_out`.
  - `--no-ai` still works, but it is now the default, so it does nothing.

**Scanner**
- CL003 now detects Gemini chat sessions created without an output limit: `client.chats.create(model=...)` with no `config=` (google-genai) and `GenerativeModel(...).start_chat()` with no `generation_config` (legacy SDK). The fix it suggests is Gemini-specific (`GenerateContentConfig(max_output_tokens=...)`). CL001 also counts `chat.send_message()` as an LLM call; `bot.send_message()` is not counted. Found by a user's Gemini chatbot; re-scanning the 33 real-world test repos gives the same 57 findings, so no new false alarms.
- CL002 with `str.format()`: it now measures the position of the first field that receives a dynamic value. Before, it used the first `{`, including escaped `{{ }}` and literal JSON braces.

**Fixed (found by end-to-end testing with a live Copilot run)**
- **`--fix` could produce code that crashes.** Copilot rewrote a prompt with `"...{"urgency": ...}... {now}".format(now=...)`. That passes `ast.parse()` but raises `KeyError` when run.
  - Patches are now also checked for `str.format()` fields with no matching argument. A broken patch is sent back for one repair; if it is still broken, CostLint falls back to TODO comments.
- **Clearer `--fix` results.**
  - CL002 fixes prefer moving per-request values into the user message.
  - The patch notes say how many findings are still detected in the patched file.

## 0.3.0 (first PyPI release)

Accuracy fixes from scanning 33 public AI-agent repositories (16,308 files). See [docs/REAL_WORLD_TESTING.md](https://github.com/Appemout/costLint/blob/main/docs/REAL_WORLD_TESTING.md).

**Scanner**
- CL001:
  - Now catches retry-until-valid loops (`except: continue`) with no attempt limit.
  - Skips loops paced by a human or by incoming work: input, websocket, queue, `event.wait()`.
- CL002:
  - Only checks prompts built inside functions.
  - Ignores date-only values and non-text `system*` variables.
- CL003:
  - Now detects LiteLLM `completion()`/`acompletion()` and `openai.ChatCompletion.create`.
  - Respects Gemini `GenerativeModel(generation_config=...)`.
  - Ignores SMS `messages.create` (Twilio, Plivo) and Assistants `threads.messages.create`.
- CL005: only flags real browser MCP server packages, once per file.
- LLM endpoints are matched on whole attribute segments, so names like `_messages.create_index` no longer match.

**Auto-fix**
- `max_tokens` is now sized to the expected reply instead of a fixed 250.
- CL002 fixes move per-request values instead of deleting them.

**Other**
- CLI: no more crashes on Windows consoles that can't print non-ASCII characters.
- Streamlit demo: on public deployments it is dry-run only, and pastes are limited to 100,000 characters.
- `costlint[ai]` installs on Python 3.10. Live patching needs 3.11+, as the Copilot SDK does.
- The `costlint` CI check runs on every PR, so it can be made a required check.

## 0.2.0 (not published)

Fixed CI, CLI, Streamlit, scanner, estimator and patcher issues found in the initial audit. See [docs/KNOWN_ISSUES.md](https://github.com/Appemout/costLint/blob/main/docs/KNOWN_ISSUES.md).
- Cost fields renamed to waste/recoverable/residual; the old names are kept as deprecated aliases.
- Added `--pricing`, `--files-from` and `--runs`.
