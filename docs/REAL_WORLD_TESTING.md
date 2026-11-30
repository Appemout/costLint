# Real-World Testing

CostLint's rules are heuristics, so we measured them on real code rather than only on unit tests. This page records how, what we found, what we fixed, and the numbers, including the unflattering ones.

**Date:** 2026-11-30 · **Version:** 0.2.0 + the fixes on branch `fix/real-world-accuracy`

## Method

1. Built the wheel and installed it into a fresh virtualenv (`pip install costlint-0.2.0-py3-none-any.whl`), the way a user would.
2. Shallow-cloned public AI-agent repositories from GitHub and ran `costlint scan <repo> --no-ai` on each. As by default, `tests/`, `test_*.py`, virtualenvs and build directories were skipped.
3. Opened the source of **every** finding and judged it by hand:
   - **Correct:** the code really has the pattern the rule describes, and it costs money.
   - **False alarm:** it doesn't.
4. To avoid grading our own homework, we tested in rounds. Each round was scanned and judged **before** any rule changes based on it ("blind"). Its false alarms were then fixed and added as regression tests.
5. Ran the live auto-fixer (Copilot SDK, `claude-haiku-4.5`) on real files. Each patch was checked with `git apply --check`, and the patched file was rescanned.

## Results

### Precision by round

| Round | Repos | Python files | Findings | Correct | Precision |
|-------|------:|------------:|---------:|--------:|----------:|
| Initial run (0.2.0 as released) | 8 | 2,104 | 35 | 15 | **43%** |
| Blind round 1 | 6 | 5,165 | 15 | 9 | **60%** |
| Blind round 2 | 5 | 2,638 | 15 | 9 | **60%** |
| Blind round 3 | 4 | 1,213 | 5 | 3 | **60%** |
| **All 33 repos, final code** | 33 | 16,308 | 57 | 57 | 100%* |

\* The final 100% is measured on repos whose false alarms we fixed, so it is an upper bound. **The blind rounds (about 60%) are the honest estimate for code CostLint hasn't seen.** Each blind round turned up a new kind of false alarm. These were mostly in CL001 (loops) and CL002 (prompt cache). Expect the same on your code, and please [report them](https://github.com/Appemout/costLint/issues).

### Per-rule reliability (blind rounds)

| Rule | Blind findings | Correct | Notes |
|------|---------------:|--------:|-------|
| CL003 missing output limit | 21 | 19 | Both misses were a limit set on the Gemini model object; fixed. |
| CL005 browser MCP server | 1 | 1 | |
| CL001 unbounded loop | 3 | 1 | Misses were loops paced by a human (voice input, setup wizard); fixed. |
| CL002 prompt cache | 10 | 0 | All were date-only values or non-prompt variables; fixed. |
| CL004 flagship model | 0 | – | Not seen in the wild; only covered by unit tests. |

### Final per-repo results

| Repo | Files | Findings | |
|------|------:|---------:|---|
| yoheinakajima/babyagi | 41 | 17 | 5× CL001 retry-until-valid-JSON loops, 12× CL003 (LiteLLM) |
| crewAIInc/crewAI | 992 | 7 | CL003 in dev tooling |
| patchy631/ai-engineering-hub | 330 | 9 | CL003 across example apps |
| openai/openai-agents-python | 566 | 3 | CL003 (docs translation script) |
| microsoft/autogen | 424 | 3 | CL003 |
| Significant-Gravitas/AutoGPT | 1,992 | 2 | CL003 |
| camel-ai/camel | 858 | 2 | CL003, CL005 (`@playwright/mcp`) |
| agno-agi/agno | 3,879 | 2 | CL003, CL005 (browserbase) |
| mem0ai/mem0 | 277 | 2 | CL003 (Grok, LiteLLM) |
| anthropics/anthropic-quickstarts | 119 | 1 | CL005 (`puppeteer-mcp-server`) |
| kyegomez/swarms | 912 | 1 | CL001: block monitor re-analyses the same block every second, forever |
| TaskWeaver, pr-agent, khoj, pydantic-ai, gpt-researcher, smolagents, swarm, awesome-llm-apps | 2,285 | 1 each | CL003 |
| langchain, langgraph, dspy, haystack, aider, open-interpreter, SWE-agent, MetaGPT, gpt-engineer, browser-use, ChatDev, SuperAGI, open_deep_research, tree-of-thought-llm | 3,633 | 0 | |

Three clones (letta, semantic-kernel, generative_agents) failed on Windows path limits and were skipped.

**Speed:** about 1,800 files in 10 s (langchain); the largest repo, agno with 3,879 files, took under a minute. No crashes on any repo.

### Live auto-fix on real files

| File | Finding | Patch | Applies | Rescan |
|------|---------|-------|---------|--------|
| gpt-researcher `evals/context_filter/judge.py` | CL003 | `max_tokens=250` | ✅ | 0 findings |
| babyagi `plugins/e2b.py` (code generation) | CL003 | `max_tokens=4096` | ✅ | 0 |
| swarm `triage_agent/evals_util.py` (true/false eval) | CL003 | `max_tokens=300` | ✅ | 0 |
| gpt-researcher `deep_agents/benchmark.py` | CL002 | date moved to the end of the prompt | ✅ | 0 |

The first CL002 patch **deleted** the date from the prompt, which would have changed the agent's behaviour. The fix prompt now says to move such values and never delete them (RW-13).

## What we fixed

Each item has regression tests in [tests/test_real_world_patterns.py](../tests/test_real_world_patterns.py), taken from the real code. 36 of its 66 tests fail on 0.2.0.

| ID | Problem (where found) | Fix |
|----|----------------------|-----|
| RW-1 | CL005 matched any string containing "mcp" + "browser", such as Python module paths and identifiers, and reported each string separately (9 false alarms in browser-use; 8 findings for one server in anthropic-quickstarts) | Match package/command-shaped names only (`@playwright/mcp`, `puppeteer-mcp-server`, …); report once per file |
| RW-2 | CL001 flagged loops paced by a person or by incoming work: `input()` REPLs, `get_input()`, voice recording, websocket/queue/mailbox receives, `event.wait()`, setup wizards (swarm, aider, pydantic-ai, openai-agents, mem0, khoj) | These loops are skipped, including when the input call is inside a local helper function |
| RW-3 | CL001 **missed** retry-until-valid loops: `try: …; return` with `except: continue`, which retries forever when the model keeps returning bad output (babyagi) | Flag swallowing `except` handlers that skip the exit, unless the retry count is tracked (`max_retries`, `*_attempt()` helpers) |
| RW-4 | LLM endpoints matched by substring, so `self._messages.create_index()` (MongoDB) counted as an LLM call (openai-agents) | Match whole attribute segments |
| RW-5 | `client.beta.threads.messages.create` (Assistants: adds a message) and SMS APIs (`client.messages.create(to=, body=)`, Twilio/Plivo) flagged as missing `max_tokens` (swarm, camel) | Exclude `threads.*`; require an LLM argument (`model=`, `messages=`, …) |
| RW-6 | **Missed** LiteLLM `completion()`/`acompletion()` and legacy `openai.ChatCompletion.create` (babyagi, mem0) | Detected (bare `completion()` needs `model=`/`messages=`) |
| RW-7 | Any function named `*completion*` was treated as an LLM call, and `self.other.method()` was confused with `self.method()` (Codex SDK in open-interpreter) | Removed the name heuristic; only direct `self.method()` calls resolve to local methods |
| RW-8 | `while not self._pending:` was treated as unbounded when the body updates it with `self._pending.extend(...)` (open-interpreter) | Method calls on the tested object count as updates |
| RW-9 | CL002 flagged prompts built at module level, which run once at import so every request shares them, and date-only values (`%Y-%m-%d`, `get_today_str()`), which change once a day (gpt-researcher, quickstarts, agno, khoj, open_deep_research) | Only prompts built inside functions are checked, and date-level values are ignored. The demo sample now builds its prompt per call, so its CL002 finding is a real leak |
| RW-10 | CL002 checked any value assigned to a `system*` variable, including `SystemPromptPart(..., timestamp=)` objects and `system_tokens = count(...)`, and also singular `instruction` variables, which are usually user task text (pydantic-ai, langchain, camel) | Only string-building values are checked; the variable must be `system*` or `instructions` |
| RW-11 | CL003 ignored a Gemini limit set on the model object: `GenerativeModel(..., generation_config=…)` (TaskWeaver) | Respected |
| RW-12 | The auto-fix always added `max_tokens=250`, which would truncate document translation and code generation (crewAI, openai-agents) | The model sizes the limit to the expected reply (verified live: 300 for a boolean, 4096 for code) |
| RW-13 | The CL002 auto-fix deleted dynamic values instead of moving them (live run) | The prompt requires moving them to the end, never deleting |
| RW-14 | The CLI crashed with `UnicodeEncodeError` on Windows consoles when printing `⚠`, and showed `�` for `…`/`—` | Output is ASCII; the console uses `errors="replace"` |

## Known limitations

- **Recall was not measured systematically.** We confirmed some leaks are now caught (RW-3, RW-6), but we didn't hand-audit every LLM call in these repos.
- CL001 flags daemon/monitor loops that call an LLM on a timer with no exit (e.g. swarms). That is usually worth a look, but it may be intended.
- Interprocedural analysis is limited to one file. A limit or input call in another module isn't seen.
- CL004 never fired on real code; its precision in the wild is unknown.
- Files are parsed with the grammar of the Python running CostLint. If you scan code that uses newer syntax (e.g. 3.12 f-string quoting) from Python 3.10/3.11, those files are skipped silently. Run CostLint on the same Python version as your project.

## Reproduce

```bash
pip install costlint   # or the wheel / pip install -e .
git clone --depth 1 https://github.com/yoheinakajima/babyagi
costlint scan babyagi --no-ai --out ./babyagi-report
```
