# Real-World Testing

CostLint's rules are heuristics, so we measured them on real code rather than only on unit tests. This page records how, what we found, what we fixed, and the numbers, including the unflattering ones.

Judged findings from these rounds are kept as an answer key in [benchmark/](../benchmark/README.md), which CI runs on every pull request.

## What we tested (as of 2026-12-18)

| Test set | Repos | Python files (not counting tests) | Used for |
|---|---:|---:|---|
| Frozen test repos (rounds 1 to 8, 10 LangChain apps, ai-hedge-fund and AI_Tutor) | 104 | about 42,500 | Before/after rescans of every change; blind rounds 1 to 8 |
| Blind rounds 9, 10, 11 and 12 | 80 (20 each) | about 57,100 | Blind accuracy of the released or pre-release code |
| Extra round 9 clones | 4 | about 4,400 | Cloned for round 9 but not in its 20 after the selection was redone; only in rescans |
| GitHub code searches to check rebuilt rules (CL001, CL002, CL004, CL005) | about 3,000 | 3,232 files | Blind checks of each rebuilt rule (sections below) |
| GitHub code searches to build rules | over 2,400 (CL001 not counted by repo) | 3,795 files | Finding the patterns each rebuilt rule looks for (not counted as accuracy) |
| 0.5.0 GitHub code searches (CL002, CL005, CL004) | | 1,407 files | Targeted checks of single rules |

In all, about 190 whole repos (roughly 104,000 Python files without tests) and about 8,400 single files from GitHub searches. The file counts for whole repos leave out test folders, `test_*.py` files and virtualenvs; they are rounded because CostLint's own skip rules differ slightly. "The frozen test repos" below usually means the 104. The rescans from 2026-12-12 on (CL001 and CL002 rebuilds, CL003 fixes) also covered the round 9 and 10 repos and the extra clones, about 170 repos in all; from 2026-12-18 also round 12, 188 repos.

## Where each rule stands (2026-12-13)

| Rule | Confidence | Latest measurement | Default |
|---|---|---|---|
| CL003 missing output limit | medium (was high until round 9) | 91% (42 of 46), blind round 12 on 20 new repos (about 95% weighted by each repo's findings); 81% (25 of 31) in round 11 (about 94% weighted); 51% (23 of 45 decided) in round 9 with 0.6.0; 88% (22 of 25) in round 8 | on |
| CL002 prompt cache | medium | rebuilt: 64% (7 of 11 decided) on 868 new GitHub files before that round's fixes; 7 of 7 on the frozen test repos | on |
| CL005 browser MCP | medium | 84% (81 of 97 decided) on 380 new GitHub files; 79% (92 of 116) with 0.6.0's rule on the build search | on |
| CL004 top-tier model for a simple task | medium (was unverified) | rebuilt: 73% (30 of 41 decided) on 1,314 new GitHub files before that round's fixes | on |
| CL001 runaway loop | low | rebuilt: 80% (55 of 69 decided) on 670 new GitHub files before that round's fixes; the old rule was 0 of 17 in blind rounds 4 to 10 | **off** (turn on with `enable`) |

Most numbers were judged by Claude, not by independent reviewers; rounds 5 and 6 were also labeled by GPT (Cohen's kappa 0.84). The sections below give each measurement, newest first.

## Blind round 12 (2026-12-18)

The code on `main` after the Fix 3 changes (PR #57, commit 09fb954), run on Python 3.15, scanned 20 repos it had never seen, picked by the same rule as rounds 9 to 11 and fixed before any scan: Python repos with more than 300 stars on the GitHub topics llm, ai-agent, rag, openai, langchain, llm-agent and agentic-ai, updated in the last six months, not used in any earlier round, rule search or answer-key label (about 5,560 repos excluded), skipping the same inference engines, and importing an LLM SDK; the first 20 by stars. They include ragas, phoenix, bisheng, gorilla, txtai, ms-swift, PentestGPT, browser-use web-ui, FlagEmbedding and LMCache.

It scanned about 11,400 files (9 skipped, no crashes) and reported 94 CL003 findings in 12 of the 20 repos, and nothing for the other rules.

**Judging was blind to what CostLint reported.** We sampled up to 5 random CL003 findings per repo (46) and 30 LLM calls CostLint was silent on (at most 2 per repo), shuffled them together and split them among four Claude judges, who saw only the location and the rule's question.

| | Sites | Result |
|---|---:|---|
| CL003 findings | 46 | 42 correct (91%, 95% CI 80 to 97%), 4 false alarms |
| CL003 silent calls | 30 | 25 rightly silent, 4 misses, 1 unsure |

Weighting each repo by its number of findings gives about 95%. The false alarms: two image-generation calls in banana-slides (`modalities=["text", "image"]`, fixed below), a ChatGPT-subscription backend in Horizon (no per-token bill; the owner judged it a real problem, see below), and a Fireworks call that one judge called capped by a provider default of about 2,000 tokens. That default is not in Fireworks' API reference (`max_tokens` has no default there; it is only lowered to fit the context window), so this one is more likely correct: 43 of 46 (93%). The misses: three API handlers (gorilla, PentestGPT) whose callers in other functions never pass a limit, and a LangChain model built with `**model_kwargs` whose default has no limit (FlagEmbedding). All four need context from outside the call (other functions or callers) and are left for whole-project analysis.

**Human check.** The project owner judged 15 of the round's sites, picked at random (fixed seed), in a sheet that showed 50 lines of code around each call but not whether CostLint had reported it. They decided 11 (4 not sure: the client is built elsewhere) and agreed with the Claude judges on 10 of 11; the difference was Horizon's ChatGPT-subscription call (owner: a real problem). Against the owner's answers, CostLint was right on 10 of 11: 5 of 6 findings were real problems (the miss was a banana-slides image call, fixed below) and all 5 silent calls were rightly silent.

**Fixed after the round** (regression tests in `tests/test_blind12_patterns.py`): CL003 treats `modalities` containing `"image"` as image generation. On the 168 frozen repos plus round 12 this removes exactly the two banana-slides findings and changes nothing else.

## Blind round 11 (2026-12-13)

The code on `main` after the CL001 to CL005 rebuilds and the CL003 miss fixes (commit b92b9c2) scanned 20 repos it had never seen, picked by the same rule as rounds 9 and 10, fixed before any scan: Python repos with more than 300 stars on the GitHub topics llm, ai-agent, rag, openai, langchain, llm-agent and agentic-ai, updated in the last six months, not used in any earlier round or rule search (about 5,500 repos excluded), skipping the same inference engines as before, and importing an LLM SDK; the first 20 by stars. They include kotaemon, MaxKB, DB-GPT, deepwiki-open, WrenAI, Memori, DocsGPT, pr-agent, parlant, awesome-ai-apps and mlc-llm.

With all five rules on, it reported 97 findings: 96 CL003 and 1 CL001. CL002, CL004 and CL005 found nothing in these repos: the patterns they look for are rare in whole repos, so their measurements come from targeted GitHub searches (sections below).

**Judging was blind to what CostLint reported.** We sampled up to 5 random CL003 findings per repo (31), the CL001 finding, and 30 LLM calls CostLint was silent on (at most 2 per repo, found by searching for SDK call names), shuffled them together and split them among three Claude judges. The judges saw only the location and the rule's question ("is this call missing an output limit, per the guidelines?"), not whether CostLint had reported it.

| | Sites | Result |
|---|---:|---|
| CL003 findings | 31 | 25 correct (81%), 6 false alarms |
| CL003 silent calls | 30 | 26 rightly silent, 4 misses |
| CL001 finding | 1 | correct (an agent loop with no turn limit) |

Weighting each repo by its number of findings gives about 94%: 5 of the 6 false alarms were in one repo, mlc-llm, an inference engine whose examples talk to a model on the same machine (the legacy `openai.api_base = "http://127.0.0.1:8000/v1"`, an in-process `MLCEngine`, and LangChain with the local address set only in the environment). The sixth was a short "Hello" login check for a text-to-image model (MaxKB). The misses: kotaemon forwards `max_tokens=self.max_tokens`, whose default is `None` (2), deepwiki-open forwards settings from a JSON config without a limit, and deepwiki-open builds a Gemini model with `GenerationConfig(temperature=..., top_p=..., top_k=...)` and no output limit.

**Human check.** The project owner judged 12 of the round's sites, picked at random (fixed seed) from the 61 CL003 sites, in a sheet that showed the code but not whether CostLint had reported it. They agreed with the Claude judges on 11 of 12. The one disagreement was MaxKB's short "Hello" check (Claude: not a problem, since the model is used for images; the owner: a real paid text call with no limit). Against the owner's answers, the code that was tested matched on 10 of 12: a false alarm (an mlc-llm example on a local server) and a miss (deepwiki-open's Gemini config), both fixed below. On the 7 sites CostLint reported, the owner found 6 real problems.

**Fixed after the round** (each with a regression test in `tests/test_blind11_patterns.py`):
- CL003 treats the legacy module-level setup, `openai.api_base`/`openai.base_url` set to a local address or `openai.api_key` set to a placeholder, as a local server for the file's `openai.*` calls, and `MLCEngine`/`AsyncMLCEngine` as a model running in the same process.
- CL003 no longer assumes that any `GenerativeModel(generation_config=...)` sets a limit: an inline config without `max_output_tokens` doesn't.

On the judged sample this removes 4 of the 6 false alarms and finds 1 of the 4 misses (not blind: tuned on these findings). On the frozen test repos plus round 11, CL003 now reports 809 lines instead of 796: the 4 mlc-llm false alarms are gone, and the 17 new ones are the deepwiki-open miss and 16 Gemini calls in Google's generative-ai invoice-processing agent, all built with `GenerationConfig(temperature=0, ...)` and no limit (judged correct by Claude).

## CL005 noise fixes (2026-12-13)

CL005 says a file configures a browser-automation MCP server. That is informational: such servers send page snapshots back to the model at every step, which costs a lot only if the agent just reads pages, and CL005 can't tell that. We kept that claim (per the project owner's choice) and measured how often it is true. The CL005 section of `benchmark/GUIDELINES.md` was rewritten to say what counts as a configuration (launch arguments, an `mcpServers` entry, a binary path, an installer, an app's default settings) and what doesn't (catalogs, allowed-lists, version labels, messages, tests of a parser, Playwright used as a Python library).

**Build search.** 16 code searches for browser MCP packages gave 1,164 files from 885 repos; 0.6.0's CL005 reported 808 of them. Claude agents judged a random sample of 120 reported and 60 silent files (one per repo), without being told which was which: 92 of the 116 decided findings (79%) were configurations, and 13 of the 60 silent files configured a server. Most false alarms were catalogs and marketplaces of servers a user may add (`KNOWN_MCP_SERVERS`, `WELL_KNOWN`, `MCP_MARKET`, preset lists, `build_catalog()`, files named `catalog.py` or `registry.py`) and seeded entries switched off by default. Most misses were a whole command line in one string (`MCPTools(command="npx -y @playwright/mcp@latest")`), a version added in code (`f"@playwright/mcp@{VERSION}"`) or a path to the installed package's `cli.js`. After the fixes, on the same sample: 98 correct, 10 false alarms, 7 misses (not blind). Two variable names were kept out on purpose: apps call their own server table `MCP_SERVER_REGISTRY` or `MCP_SERVER_CATALOG` too, so only function and file names with "catalog" or "registry" count.

**Blind check.** A second search with 14 different queries, skipping every repo seen before, gave 380 files from 335 repos. The new CL005 reported 195. A random sample of 100 reported and 50 silent files was judged without telling the judges which ones CostLint reported:

| | Count |
|---|---|
| correct | 81 |
| false alarm | 16 |
| unsure | 3 |
| missed (in the 50 silent) | 4 |

That is 84% of decided findings. The false alarms: three lists named `POPULAR_SERVERS`, `POPULAR_MCP_SERVERS` and `RECOMMENDED_MCP` (fixed: those words now mark a catalog), and one-off cases a single string can't tell apart: lists of repos to research or scan, config validators and comparisons, a `pgrep`/`kill` of stale server processes, container names, a build argument that unpacks the package, an opt-in built-in list, and a heuristic that detects browser servers. The misses: an app's server table named `COMMUNITY_MCP_SERVERS`, skipped by the new catalog-name check; two copies of an example whose launch path is a placeholder (`/path/to/mcp-server-browserbase/stagehand/dist/index.js`); and a TOML config written with `re.sub`. After the fix: 81 correct, 13 false alarms on the same sample (not blind).

**Frozen test repos.** CL005 reports the same 6 files as before (anthropic-quickstarts, camel, agno, two langroid examples, agentscope), all real configurations.

All verdicts were made by Claude, not by people. CL005 stays *medium* confidence.

## CL004 rebuild (2026-12-13)

The old CL004 reported a top-tier model in a function whose name contained a hint word as a substring (`tag` in `stage`, `check`, `extract`) or that was short (≤15 lines) with one LLM call and no loop. Length says nothing about the task, and in 0.5.0's search it found no real cost problem. The rebuilt rule needs a sign in the code that the task is simple: a classify/route/triage/tag/label/sentiment/intent word in the function name, a prompt asking for one word, a label or yes/no, or an output limit of 300 tokens or less. It stays silent when the prompt also asks for reasoning or long output, or when the call gets media, tools or the chat history, in tests and in evaluation, benchmark and model-comparison code.

It was built from 672 GitHub files (596 repos) found by 16 code searches for top-tier models (Opus, o1/o3, GPT-4.5, GPT-5 Pro, Gemini 1.5/2.5/3 Pro) next to simple-task words. Claude agents judged all 351 top-model calls in them (one per function) against the CL004 section of `benchmark/GUIDELINES.md`, which was rewritten for the new rule, and noted which signs each had. What that showed:
- a prompt asking for one label or yes/no was the best sign (35 simple calls, 8 not);
- a JSON prompt was not a sign (16 simple, 48 not): complex tasks return JSON too;
- the name word `extract` was never on a simple task (5 of 5 complex or unclear), so it was dropped;
- many "not a problem" calls were benchmark or evaluation code running the top model on purpose.

**Blind check.** A second GitHub search with 18 different queries, skipping every repo seen before, gave 1,314 files from 1,190 repos with 405 top-model calls. All 405 were judged without telling the judges which ones CostLint reported. The rebuilt CL004 reported 44:

| | Count |
|---|---|
| correct | 30 |
| not a simple task | 7 |
| not a problem (research or tests of the model itself, a price table) | 4 |
| unsure | 3 |

That is 73% of decided findings. It is strict on purpose: the judges found 87 simple-task calls, and it reported 30 of them. The misses mostly have no sign in the code (a simple prompt with no limit and a generic function name), call the model through a wrapper CostLint doesn't know, or send an image. I read each wrong finding in the code:
- three open chatbots with a small output limit (200 to 300 tokens); one of them is sent the chat history (`messages=conversation_history`) and is now skipped; the other two send one user message, which looks the same as a simple task from the code;
- two functions named `triage` that do security or root-cause analysis, and one whose prompts are in another file (unsure); six other `triage` functions were simple;
- a function that writes SQL, whose prompt also asks for a yes/no answer;
- a `classify` function that checks facts against search results;
- research code that studies Opus's own behaviour (three calls), and a price table naming `o1` with no LLM call (now skipped).

After the fixes, on the same files: 29 correct, 8 wrong, 3 unsure (not blind; one correct finding was lost, a call made through a custom `session.create()`).

**Frozen test repos.** Neither the old nor the new CL004 reports anything there. While building the rule it reported two lines there, both judged false alarms and fixed: an Opus prompt-caching demo in swarms (`max_tokens=64` to keep the demo cheap; the agent's `run()` isn't a known LLM call, so it is now skipped) and a rule-writing prompt in anthropic-cookbook whose prompt text (about 4,500 characters) mentions a "yes/no" field (short-answer words now count only in prompts up to 3,000 characters).

All verdicts were made by Claude, not by people. CL004 goes from *unverified* to *medium* confidence: usually right in review, but under 90%.

## CL001 rebuild (2026-12-12)

The old CL001 was wrong on all 17 of its findings in blind rounds 4 to 10: it took names that looked like LLM calls for LLM calls, missed limits written in ways it didn't know, and never looked at the most common runaway shape, an agent loop that feeds tool results back with no turn limit. It was rebuilt from 923 GitHub files with loops around LLM calls (code searches for tool-call loops, retry loops and agent frameworks); its loops were judged by Claude agents against `benchmark/GUIDELINES.md` and added to the answer key.

**Blind check.** A second GitHub search with different queries, skipping every repo seen before, gave 670 files from 648 repos with 479 loops around LLM calls. The rebuilt CL001 reported 71 of them:

| | Count |
|---|---|
| correct | 55 |
| false alarm | 14 |
| unsure | 2 |

That is 80% of decided findings. In a random sample of 40 loops it stayed silent on, 9 hid a real problem (three of them outer chat loops around an inner agent loop, counted once in the labels). I read each false alarm and miss in the code. The false alarms were loops paced by a queue or a human approval step, limits checked through a flag or a doubling budget, retries of errors that aren't billed (404, context too long), loops that always run once, and helpers that stop the loop when they run out of fallbacks. The misses were handlers that leave only for one special error and retry everything else, a sleep before each retry taken for a schedule, retrying until the reply passes a check, and an agent loop calling a function that sends a global history. After the fixes, on the same files: 65 correct, 2 false alarms (a retry against a configurable server, and a per-tool limit), 2 misses left. These after-fix numbers are not blind.

**Frozen test repos.** On the frozen test repos (the 104, plus the repos of blind rounds 9 and 10 and the round 9 extras, about 170) the rebuilt rule reported 61 loops: 40 correct (30 agent loops in learn-claude-code, five retry loops in babyagi, and agent loops in agentops, generative-ai, anthropic-cookbook, deepeval and openai-cookbook) and 21 false alarms. 18 of the false alarms were openai-agents-python examples whose loops wait for a person through helpers defined in another file (`input_with_fallback()`, `confirm_with_fallback()`), `prompt_yes_no()`, `loop.run_in_executor(None, input)` or the SDK's `while result.interruptions:` approval loop. After the fixes it reports 40 loops there, all judged correct. The old CL001 reported 9.

All verdicts were made by Claude, not by people. CL001 stays off by default and *low* confidence until a fresh blind round confirms the fixes.

## CL002 rebuild (2026-12-12)

The old CL002 reported a changing value (a time, an ID) in the first 250 characters of a system prompt. That misses the point of prompt caching: a provider caches an identical prompt *start*, so the changing value costs money only when something cacheable comes *after* it. A one-off question with a short prompt was never cached, and a time at the very end of a system prompt still breaks the cache for the chat history that follows it. The rebuilt rule reports a changing value only when the chat history follows it in the request, or about 1,000 tokens (4,000 characters) of fixed text do. A value that changes per user or conversation (a user or session ID, data looked up by the user's ID) is reported only before shared fixed text of that size.

It was built from 1,036 GitHub files (988 repos) found by 12 code searches for times, dates and IDs in system prompts. Claude agents judged 110 of their system prompts against the CL002 section of `benchmark/GUIDELINES.md`, which was rewritten for the new rule (two kinds of changing value, and the cases that are not a problem: date-only values, prompts built once, nothing cacheable after the value, short one-off questions).

**Blind check.** A second GitHub search with different queries, skipping every repo seen before, gave 868 files from 839 repos (10 queries; 2 more failed on GitHub's side) with 1,040 system prompts, 126 of them containing a changing value. The rebuilt CL002 reported 12 lines. Those, mixed with 40 random silent prompts that contain a changing value, were judged without telling the judges which ones CostLint had reported:

| | Count |
|---|---|
| correct | 7 |
| false alarm | 4 |
| unsure | 1 |
| missed (in the 40 silent) | 2 |

That is 64% of decided findings. I read each false alarm and miss in the code:
- two copies of one app put the user's saved data, read by the user's ID, in the prompt; it was taken for a value that changes on every request;
- a time note was added *after* the history (`[system] + history + [time_note]`), where it breaks nothing;
- an app keeps its history in a LangGraph checkpointer, so a system message built in a loop over the new messages looked like it came before the history (not fixed: telling the two apart needs code from other files);
- missed: an agent given a `session_manager=` that sends the earlier turns, with the time passed to a template from another file as a keyword argument;
- missed: app state (the step of a sign-up flow) before the history; not a time or ID, so it is out of scope.

After the fixes, on the same files: 12 correct, 1 false alarm, 1 unsure. These after-fix numbers are not blind. Two of the 12 send the prompt to Ollama on the same machine; since CL002 now skips local models (they have no per-token bill), they are no longer reported, and the answer key marks them as should-stay-silent. A third (`ollama.chat(model="qwen3-coder:480b-cloud")`) uses an Ollama cloud model, which runs on Ollama's servers, and is still reported. One fix (history read from a file into a variable named `messages`) also brought back a correct finding that the old code had caught only because the word "chat" appeared in a nearby name.

**Frozen test repos.** The new CL002 reports 7 lines there, all judged correct: a time before the chat history in gpt-researcher, SuperAGI and four langchain-academy agents, and a `uuid4()` request header before a long fixed prompt and the history in ai-agent-book (a deliberate "naive" baseline in a chapter about costs). The old CL002 reported 2 lines, in pipecat's Ultravox examples: a time taken once per conversation before about 3,300 characters (~800 tokens) of shared text, under the caching minimum. They were labelled correct in round 5 under the old rule; under the new guideline both are false alarms, and the answer key now says so.

**Known false alarms left** (in the answer key): three apps put something else that changes on every request (retrieved memory, a per-turn summary, the model's last thought) *before* the time, so moving the time alone saves nothing; and the checkpointer case above.

All verdicts were made by Claude, not by people. CL002 stays *medium* confidence: 64% on a blind sample of 11 decided findings is not enough for *high*.

## 0.6.0: blind round 9 (2026-12-09)

The released 0.6.0 (installed from PyPI) scanned 20 repos it had never seen. They were picked by a rule fixed in advance: Python repos with more than 300 stars on the GitHub topics llm, ai-agent, rag, openai, langchain, llm-agent and agentic-ai, updated in the last six months, not in our earlier rounds, skipping inference engines, and importing an LLM SDK; the first 20 by stars. They include hermes-agent, gpt4free, llama_index, crawl4ai, DeepTutor, MoneyPrinterTurbo, headroom, hindsight, nanobot and two book/course repos (ai-agent-book, ai-engineering-from-scratch).

0.6.0 reported 150 findings: 149 CL003 and 1 CL002. Two repos had most of them (ai-agent-book 67, gpt4free 32), so we judged at most 5 random CL003 findings per repo (46 in all) and the CL002 finding, reading the code around each. The judge was Claude.

| Rule | Judged | Correct | False alarm | Unsure |
|---|---:|---:|---:|---:|
| CL003 | 46 | 23 | 22 | 1 |
| CL002 | 1 | 0 | 1 | 0 |

That is 51% of the decided CL003 findings (23 of 45), far below round 8's 88%. Weighting each repo by its number of findings gives about 61%. Most false alarms had no per-token bill at all:
- 9 calls to a local server or a test stub: eval and repro scripts that start a fake OpenAI server on `127.0.0.1`, and lab scripts that point `ChatOpenAI` at local Ollama, with keys such as `"local-only"` or `"ollama-local-no-key"`;
- 5 gpt4free (`g4f`) calls, which go to free providers, two of them in its unit tests;
- 3 calls whose limit travels in `extra_body=self.model_kwargs` (llama_index's ZhipuAI integration);
- 2 calls matched by name only: a PocketBase `messages.create(payload)` and a project's own `generate_content()` method;
- 3 others in hermes-agent eval probes (a stub fixture and a config that sets the limits).
The CL002 false alarm was a stored per-workspace text looked up by ID, `instructions=(self.workspace_instructions(ws_id) if x is None else x)`.

**Human check.** The project owner checked 10 of the 46 CL003 findings, picked at random (fixed seed). For 8 they read the code alone: 7 correct, 1 unsure (a text-to-speech call). For 2 they asked an AI to explain the code, then decided themselves: both false alarms (a local Ollama server and a gpt4free unit test). They and Claude agreed on 9 of 10.

**Recall check.** We sampled 33 LLM calls on which CostLint said nothing (at most 2 per repo) and read each one. 30 were rightly silent: the limit was set, forwarded from elsewhere, or the line was a docstring, an image call or a local server. 3 were misses: a request dict built in the same function and passed as `create(**params)`, and an endpoint passed to a tracing helper, `trace_sdk_call(provider, url, client.chat.completions.create, model=..., messages=...)` (MoneyPrinterTurbo, used 9 times in one file).

**Fixed after the round** (each with a regression test in `tests/test_blind9_patterns.py`):
- CL003 skips clients for a local server or a stub (a `localhost`/`127.0.0.1` `base_url`, or a placeholder key such as `"lm-studio"`, `"EMPTY"` or `"local-only"`), calls made through them or through a client that wraps them, gpt4free, and image models such as `gemini-3-pro-image-preview`.
- CL003 reads a limit in `extra_body` (`self.model_kwargs`, or a dict with `max_tokens`).
- CL003 no longer treats a bare `messages.create(payload)`, or a `generate_content()` method in a file that doesn't use Google's SDKs, as an LLM call.
- CL002 judges each branch of `a if cond else b` on its own.
- The 3 misses: CL003 now reads a request dict that is built in the same function and used only by `**params`, and counts an endpoint passed to a helper together with `model=`/`messages=`.

After the fixes, all 23 correct findings in the judged sample are still reported, 19 of the 22 false alarms are gone (the 3 hermes-agent eval probes remain), and the round's total drops from 150 to 106 findings. This was tuned on the same findings, so it isn't a fair precision measure; the next blind round will be.

On the 104 older test repos the fixes removed 1 finding (an image model, correctly) and added 9 from the new miss detection. We read all 9: 8 correct (an OpenAI cookbook script passing `**payload` without a limit, Gemini calls run through `asyncio.to_thread`) and 1 false alarm (gpt-researcher's image generator, whose image model name isn't visible in the call).

**Test-set note.** Rescanning the latest code of the older test repos showed that our saved copies of five of them (semantic-kernel, MetaGPT, awesome-llm-apps, AutoGPT, generative_agents) were missing files, most likely lost when the folder was moved on Windows. Comparisons between versions stay valid, since both versions scanned the same files, but those repos were tested only in part. Future rounds use fresh clones with recorded commits. On the fresh clones, 0.6.0 found 40 more findings in awesome-llm-apps; we judged 15 of them at random plus 4 in generative_agents: 17 correct, 2 false alarms (an LM Studio server on localhost and an image model, both fixed above).

## 0.5.0: blind round 8 (2026-12-06)

The released 0.5.0 (installed from PyPI) scanned 18 repos it had never seen: AI-Scientist, OpenManus, LightRAG, screenshot-to-code, gptme, AIOS, MindSearch, owl, suna, AGiXT, opengpts, graphiti, Upsonic, Langchain-Chatchat, openai/evals, magentic-ui, AI-Researcher and RD-Agent (about 6,000 Python files). We read the code around every finding. The judge was Claude, not an independent reviewer.

| Rule | Findings | Correct |
|---|---:|---:|
| CL003 | 25 | 22 (88%) |
| CL001 | 3 | 0 |
| CL002, CL004, CL005 | 0 | - |
| **All** | **28** | **22 (79%)** |

These are the numbers before any fix. Correct CL003 findings included a `deepseek-reasoner` branch without `max_tokens` while the other branches set it (AI-Scientist), `max_tokens` commented out (AI-Researcher), and a server whose `MAX_TOKENS` defaults to `None` (Langchain-Chatchat). Some correct findings matter little: health-check calls (RD-Agent) and duplicated copies of one file (AI-Researcher).

**The 6 false alarms, all fixed after the round (each with a regression test in `tests/test_blind8_patterns.py`):**
- CL003 ×3 (AIOS): LiteLLM calls to self-hosted runtimes, `completion(model="ollama/" + name)`, `"hosted_vllm/" + name`, and `"huggingface/" + name` with an `api_base`. You pay for the machine, not per token. CL003 now skips LiteLLM models starting with `ollama/`, `ollama_chat/`, `hosted_vllm/`, `vllm/`, `lm_studio/` or `llamafile/`, and `huggingface/` models sent to your own `api_base`.
- CL001 ×2 (AIOS): a chat loop that waits at `self.session.prompt()`, prompt_toolkit's `PromptSession`, so a person types every turn. CL001 now counts `*.session.prompt()` as waiting for the user.
- CL001 ×1 (gptme): `while True: yield next(gen)` inside `try: ... except StopIteration:` reads a stream to its end, so it is bounded. CL001 now skips loops inside a `try` that catches `StopIteration`.

After the fixes, round 8 has 22 findings, all judged correct. That is the number the fixes were tuned on, so it is not a fair precision measure; the next blind round will be.

## 0.5.0: CL005 on 590 GitHub files (2026-12-06)

CL005 had 5 findings in the 86 test repos. We searched GitHub for the browser MCP server packages (`@playwright/mcp`, `chrome-devtools-mcp`, `@modelcontextprotocol/server-puppeteer`, `@browsermcp/mcp`, `mcp-server-playwright`, `@browserbasehq/mcp`, `hyperbrowser-mcp`, `@executeautomation/playwright-mcp-server`) and downloaded 590 Python files. CL005 reported 430 of them, too many to read, so we judged random samples. The question for each finding was CL005's own claim: does this code configure or launch a browser MCP server? (The judge was Claude.)

| Sample | Findings shown by `costlint scan` | Correct |
|---|---:|---:|
| 1: 40 random findings, before the fix (9 were in test files, which `costlint scan` skips) | 31 | 26 (84%) |
| 2: 30 new random findings, after the fix | 30 | 25 (83%) |

**Fixed after sample 1:** all 5 false alarms in it were catalogs: lists of MCP packages kept by security scanners or registries, and package names used as dict keys. CL005 now skips those. A launch config names one package in its arguments, while a catalog lists several. Sample 2 was drawn after the fix, so it measures the fix rather than what it was tuned on.

**The 5 false alarms in sample 2:** a version-file name (`playwright-mcp-version`), a display label in a version report, an allowed-providers list, a self-test of an npm classifier, and a marketplace catalog where each entry is a separate dict. They aren't fixed: telling a label from a config needs more context than one string.

**Recall:** of the 160 downloaded files CL005 stayed silent on, those checked mentioned the servers only in docstrings, comments, print messages or documentation sentences, which CL005 skips on purpose. One real miss: a server launched by its binary path (`/app/node_modules/.bin/playwright-mcp`). This is fixed after 0.5.0.

**What a correct finding means.** A browser MCP server is configured, which costs many tokens per step (page snapshots). It is a cost problem only if the agent just reads pages, which CL005 can't tell. So CL005 stays *medium* confidence.

**No regression:** the 5 CL005 findings in the 86 test repos are unchanged.

## 0.5.0: CL002 on 761 GitHub files (2026-12-06)

CL002 had only 2 findings in the 86 test repos, too few to measure. So we searched GitHub for code that puts the time, a date or an ID in a system prompt (8 queries, 761 Python files downloaded) and judged every CL002 finding by reading the code around it. As before, the judge was Claude, not an independent reviewer.

| | Before the fix | After |
|---|---:|---:|
| Findings | 45 | 15 |
| Real cost problem: the prompt is rebuilt per message with a time (or user ID) near its start, so what follows can't be cached | 12 | 8 |
| Correct, but no real cost: a single short call under the provider's cache minimum (about 1,024 tokens), or an Anthropic call without `cache_control`, which isn't cached anyway | 4 | 4 |
| Can't be verified: the template is in another module, so the position was a guess | 7 | 0 |
| False alarm | 22 | 3 |
| **Precision (real problems / findings)** | **27%** | **53%** |

**The 22 false alarms, by cause:**
- a date treated as changing per request (10);
- a time far into the prompt reported as "character 0" (4: three in a list of prompt lines, one in a system message returned by a helper);
- a prompt built once per conversation and reused (7);
- a random prompt template chosen on purpose (1, Agentopia).

The first two causes are fixed, and 5 of the 7 built-once cases, each with a regression test (tests/test_cl002_positions.py). The 3 that remain: Agentopia, and two prompts that look per-call but whose caller reuses them (calbot, flowlens).

**What the fix costs.** 4 real problems are no longer reported, because the text before the time isn't visible in the file: a persona prompt or `base_system_prompt` followed by the time and then the chat history, and a time message appended before the history. CL002 now only states a position it can see. The 7 unverifiable findings are no longer reported for the same reason.

**No regression:** the 86 test repos were rescanned. The CL002 findings are the same 2 as before. One new false alarm appeared during development (a variable holding the result of a call that was *given* a timestamp, in adk-python), and was fixed before this release.

CL002 stays *medium* confidence: 53% is not good enough for *high*, and 15 findings is a small sample.

## 0.5.0: looking for real CL004 cases (2026-12-06)

CL004 had never fired on real code, so we went looking for the code it is meant to catch instead of waiting for it.

- **All 86 test repos** (the 74 earlier ones, the 10 LangChain apps below, ai-hedge-fund and AI_Tutor): a script listed every call in a function whose `model=` (or `model_name=`, `id=`, `model_id=`, `engine=`) is a flagship model written in the code. It found 1,150 such calls; all but 20 are in tests (pricing tables, mocks, fixtures). Of those 20, 5 are real LLM calls: two in the Anthropic cookbook's content-moderation pipeline (47 and 69 lines, with loops) and three in self-operating-computer's screen-reading agent (111 and 193 lines). None is a lightweight task. The other 15 are framework objects (STORM's `ClaudeModel`, Claude Agent SDK options, agno, pipecat) in long `main()`/agent functions, and executive-ai-assistant's `ChatOpenAI(model="o1")`, which rewrites a prompt from feedback, a reasoning task.
- **56 files found by GitHub code search** for flagship model names next to lightweight function names: one call names a flagship model, and it isn't an LLM call. The rest are model catalogs, price lists and regexes.

**What this means.** We found no case that CL004 misses, and no false alarm. Developers seem to put flagship models where heavy work happens, or choose the model in configuration that a single file doesn't show. CL004 stays *unverified*: it is correct on what we could find, but has almost no real-world findings to measure. The only one so far turned up later, in the 761 files downloaded for CL002 (see that section): trace-cortex's `extract_context()` runs `claude-opus-4-5` on every captured text to extract JSON. A smaller model is worth trying there, but whether it is good enough depends on the output quality, so we count it as plausible, not proven. One bug did show up: the `ultra` pattern matched `nemotron-3-ultra` (pipecat's Fireworks default) and `stable-image-ultra` (a Bedrock image model). It now matches only Gemini Ultra names. This search only sees models written in the code; models chosen in a config file or another module aren't covered.

## 0.5.0: LangChain chat models (2026-12-06)

**How the gap was found.** We used CostLint as a developer would on two apps it had never seen: an OpenAI tutoring app (one correct CL003 finding) and virattt/ai-hedge-fund, a LangChain app. The finance app got "No cost leaks detected!", yet its `max_tokens=4096` was passed only to `ChatAnthropic`: the OpenAI, DeepSeek, Gemini, xAI and Kimi models were uncapped. CostLint didn't know LangChain, which is how many applications call LLMs, and random-repo rounds hadn't shown this because most of those repos call the SDKs directly.

**Defaults checked, not assumed.** With the provider packages installed (langchain-openai 1.8.7, langchain-anthropic 1.9.0, langchain-google-genai 4.5.4, langchain-google-vertexai 3.3.0, langchain-mistralai 1.2.0, langchain-groq 1.2.1, langchain-deepseek 1.2.1, langchain-xai 1.4.1, langchain-together 0.4.0, langchain-fireworks 1.8.0, langchain-perplexity 1.5.0), every flagged class has no output limit unless one is passed (`max_tokens` / `max_output_tokens` is `None`), while `ChatAnthropic` sends `max_tokens=4096`.

**Results.** Every new LangChain finding was opened and judged. As in rounds 4 to 6, the judge was Claude (the AI that helped build CostLint), not an independent reviewer, so the new findings stay at *medium* confidence until a blind review.

| Set | LangChain findings | Correct |
|-----|-------------------:|--------:|
| 10 apps never scanned before, 9 of them using LangChain (deer-flow, chat-langchain, langchain-academy, executive-ai-assistant, RAG_Techniques, deep-searcher, local-deep-researcher, llm-examples, ask-multiple-pdfs; GenAI_Agents has no LangChain code), before the fix below | 27 | 26 |
| The 74 earlier test repos | 107 | 107 |
| virattt/ai-hedge-fund | 5 | 5 |

The one false alarm was a `ChatOpenAI` that is replaced by a `ChatAnthropic` on the next line and never used. Models replaced before use are now skipped. The 107 findings in the earlier repos are concentrated: 35 come from one pattern repeated in JARVIS, and 10 each from langgraph and agno examples.

**Not flagged on purpose, and checked in the new apps:** limits passed as `max_tokens=config[...]` or through `**kwargs` (deer-flow), `init_chat_model(..., max_tokens=...)` (chat-langchain) and `ChatOllama` (local-deep-researcher). Known misses: `init_chat_model(model=name)` whose provider isn't visible in the file, and models built in another file. After 0.5.0, subclasses defined in the same file and the Bedrock classes are covered (see the changelog); a subclass defined in another file is still missed.

**No regression:** all 74 earlier repos were rescanned, and all 313 earlier findings are unchanged.

## 0.4.0: blind rounds 4, 5 and 6 (2026-12-04/05)

Same method as below: scan repositories CostLint had never been tuned on, open every finding, and judge it. Findings were judged by Claude (the AI that helped build CostLint), not by an independent human reviewer, so treat the numbers as a careful self-assessment.

| Round | Repos | Python files | Findings | Correct | Precision |
|-------|------:|------------:|---------:|--------:|----------:|
| 4 (before its fixes) | 15 | 8,976 | 255 | 122 | **48%** |
| 5 (after round-4 fixes, before its own) | 14 | 8,789 | 93 | 90 | **97%** |
| 6 (after round-5 fixes, before its own) | 12 | 3,133 | 42 | 37 | **88%** |
| All 74 repos, final code | 74 | 37,206 | 315 | 314 | 99.7%\* |

\* Measured on repos whose false alarms were then fixed, so it's an upper bound. Rounds 5 and 6 (together 127 of 135 correct, 94%) are the honest figure for code CostLint hasn't seen. The one remaining false alarm (graphrag) is a connectivity check whose limit may be set on the model object in another file.

**Round 4 repos:** litellm, google/adk-python, instructor, skyvern, vanna, langroid, graphrag, OpenHands, Qwen-Agent, simonw/llm, marvin, storm, gpt-pilot, crewAI-examples, XAgent.
**Round 5 repos:** agentops, GoogleCloudPlatform/generative-ai, livekit/agents, pipecat, promptflow, Verba, dify, ragflow, quivr, LaVague, langfuse-python, chainlit, AgentGPT, JARVIS.
**Round 6 repos:** openai-cookbook, anthropic-cookbook, ragas, deepeval, trulens, self-operating-computer, smol-ai/developer, shell_gpt, TinyTroupe, paper-qa, codeinterpreter-api, E2B.

**Round 6 false alarms:** four calls on a test double bound by assignment (`self.api = DummyAPI()` in trulens' dummy app) and one deepeval polling loop where the class `PromptHttpResponse(...)` was taken for an LLM call because of the word "Prompt". Both fixed: receivers assigned from Dummy/Mock/Fake/Stub classes are skipped, and CapWords class instantiations never count as LLM calls by name.

**Why round 4 was low:** 103 of the 133 false alarms were inside litellm, and 24 inside Google ADK. Both are LLM libraries whose internal calls forward the caller's output limit in a parameter bundle (`optional_params=`, `data=`) or a request object (`generate_content_async(llm_request)`). CostLint only looked at the call's own arguments.

**Per rule, rounds 5 and 6 (blind):**

| Rule | Findings | Correct |
|------|---------:|--------:|
| CL003 missing output limit | 129 | 125 |
| CL002 prompt cache | 2 | 2 |
| CL001 unbounded loop | 4 | 0 |

**CL001 is the weakest rule.** Across rounds 4 to 6 it was wrong 10 times out of 10: each time a loop called something whose *name* looked like an LLM call but wasn't (`get_llm_router()`, `generate_table()`, `generate_gradient_frame()`, an IPC `client.send()`), or the loop was paced by a deadline, an input stream or a user prompt. Each case is fixed, but CL001 is now marked **low confidence**: its findings are shown but don't fail `--fail-on-high` or the GitHub Action unless `strict` is set. This follows the practice of keeping noisy checks non-blocking until their false-positive rate is shown to be low (Google's Tricorder targets under 10%).

### Two-model review (2026-12-05)

Our own judgments could be biased, since the same assistant wrote the rules and judged them. So the 135 blind findings from rounds 5 and 6 (as originally reported) were re-labeled by two independent AI reviewers. Neither saw our verdicts.
- Reviewer A was Claude, a fresh agent with no access to the code base or to our labels.
- Reviewer B was OpenAI GPT-6.1 Terra, through the Copilot SDK, with a fresh session for every five findings.

Both received the same written guidelines and the code around each finding. They labeled each finding CORRECT, FALSE_ALARM or UNSURE.

| | Claude | GPT-6.1 Terra |
|---|---:|---:|
| Correct | 121 | 122 |
| False alarm | 10 | 10 |
| Unsure | 4 | 3 |

- **Agreement:** 131 of 135 findings (97%), Cohen's kappa 0.84 ("strong").
- **Precision, strict** (only findings both reviewers called correct): **120 of 135 = 89%**.
- **Precision on decided findings** (both agree, correct or false alarm): **120 of 129 = 93%**.
- By rule: CL003 118 of 129 both-correct (91%; 95% of decided findings), CL002 2 of 2, CL001 0 of 4.

The reviewers caught one false-alarm type our own review had missed. Gemini calls that generate only images (`response_modalities=["IMAGE"]`) have no text output to limit, but our review had counted them as correct. CL003 now skips them.

The four disagreements are left for human adjudication. They are a CL001 console loop (#32), a Gemini `chats.create` (#47) and two text-plus-image calls (#62, #78). Both reviewers are AI models, so this is not a human-labeled benchmark, but two different vendors' models agreeing at kappa 0.84 makes the numbers much less dependent on one judge.

### Confidence levels

Each finding carries its rule's confidence, shown in the terminal, the PR comment, `report.json` and SARIF (`precision`):

| Rule | Confidence | Why |
|---|---|---|
| CL003 | high | 91 to 95% correct on 129 blind findings |
| CL002 | medium | Correct in review, but only 2 recent blind findings |
| CL005 | medium | Correct in review, few real-world findings |
| CL004 | unverified | Hasn't fired on real-world code yet |
| CL001 | low | 0 of 4 recent blind findings correct; doesn't block unless `strict` |

### What changed (each with a regression test)

| Pattern | Fix |
|---|---|
| Limit forwarded in `optional_params=`, `data=`, `request_params=`, ... or a request object | CL003 skips the call (flag constants such as `drop_params=True` don't count) |
| Test doubles: `mock_response=`, `mock_model.generate_content_async(...)` | CL003 skips them |
| `start_chat()` outside Gemini code, or a chat whose `send_message()` passes a config | CL003 skips it |
| **Missed:** inline `config=GenerateContentConfig(...)` or `config={...}` without `max_output_tokens` | CL003 now flags it (8 new correct findings in the old repos and round 4) |
| Getter/setup names and non-LLM nouns (`get_llm_router`, `prepare_..._llm_runtime`, `generate_table`, `..._frame`) | Not counted as LLM calls |
| Deadline checks (`timeout`, `deadline`, `expir...`) | Count as a loop bound |
| Loops reading an input stream, or prompt_toolkit's `prompt()` | Treated as paced (not runaway) |
| A bare `client.send()/run()` | Counts only with LLM arguments (`model=`, `messages=`, `agent=`) |

After the fixes, all 62 repos were rescanned. Every removed finding was one judged a false alarm, and no previously correct finding was lost.

### Recall (missed problems), a first sample

Precision only checks what CostLint reports. To estimate what it misses, we found LLM calls with a plain text search (independent of CostLint's rules) in the round-4 repos and judged a random sample of 40:

- 18 calls had no output limit: CostLint flagged all 18.
- 10 had a limit, or weren't generation calls (a mock, an HTML template, `threads.messages.create`): correctly not flagged.
- 12 forwarded `**kwargs`: whether a limit is passed can't be seen in the code, so CostLint doesn't flag them.

This sample is small, and it was taken after the round-4 fixes, so it's optimistic. Recall for CL001 and CL002 hasn't been measured.

### Robustness

- Fuzzing over the CPython standard library and installed packages (7,028 files): no crashes.
- Fixed: a UTF-8 byte-order mark (common from Windows editors) made a file silently produce no findings; pathological nesting (a 50,000-term string concatenation) crashed the scan; SyntaxWarnings about the scanned code leaked into the output.
- Speed: about 30 files/second on large repos (litellm, 3,763 files, about 2 minutes). The slowest single file, a 5.8 MB generated module, takes about 10 seconds.

---

## 0.3.0: initial run and blind rounds 1 to 3

**Date:** 2026-11-30 · **Version:** 0.3.0 (0.2.0 plus the fixes below)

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
| Initial run (0.2.0, before these fixes) | 8 | 2,104 | 35 | 15 | **43%** |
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
- Files are parsed with the grammar of the Python running CostLint. If you scan code that uses newer syntax (e.g. 3.12 f-string quoting) from Python 3.10/3.11, those files are skipped and listed under "Not checked". Run CostLint on your project's Python version or newer. On our test repos (168 repos, about 92,600 files), Python 3.10 skipped 696 files, Python 3.12 skipped 212 (186 of them use 3.14's `except A, B:` without brackets) and Python 3.15 skipped 25 (files that aren't valid Python 3).

## Reproduce

```bash
pip install costlint
git clone --depth 1 https://github.com/yoheinakajima/babyagi
costlint scan babyagi --no-ai --out ./babyagi-report
```
