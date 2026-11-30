# Changelog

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
