# Changelog

## 0.7.1 (2026-12-18)

Fewer CL003 false alarms and three misses fixed, from the Fix 3 review (a mixed sample of flagged and silent lines judged without knowing which was which), and the GitHub Action now runs on Python 3.15. In blind round 12 (20 repos CostLint had never seen, scanned before the image fix below), **42 of 46 sampled CL003 findings (91%) were correct**, judged by Claude without being told which calls were reported; about 95% weighted by each repo's findings. The project owner's check of 15 random sites agreed with those judges on 10 of 11 decided sites.

**CL003 no longer reports**
- calls to a **fake API server in the same file**: a `BaseHTTPRequestHandler` subclass that answers POST, served by an `HTTPServer` bound to `127.0.0.1`/`localhost` (test and eval probes);
- OpenAI calls and `ChatOpenAI` models in a file that points the SDK at a **local server through `OPENAI_API_BASE` / `OPENAI_BASE_URL`** (`os.environ[...] = "http://localhost..."` or `os.environ.setdefault(...)`, or a setup comment such as `# export OPENAI_API_BASE=http://127.0.0.1:8000/v1`). Text inside strings (a printed proxy hint) and `0.0.0.0` don't count: a local proxy can forward to a paid model. A `ChatOpenAI(base_url=...)` with its own address is still judged by that address;
- **speech replies**: `chat.completions.create(..., audio={...})` without `"text"` in `modalities` (text-to-speech style calls);
- **image generation through an OpenAI-style chat call**: `modalities` containing `"image"` (`["text", "image"]`), as image providers on OpenRouter-style APIs use (blind round 12);
- Gemini `generate_content()` in **image-generation code** (a file, class or function named like `image_generator`, `ImageGenerator`, `generate_image`).

**CL003 now reports**
- a request dict with a type annotation (`request: dict[str, Any] = {...}; create(**request)`);
- a request dict that is also stored in a log record (`{"request": request}`), which adds no keys;
- `ChatOpenAI(...)` (and the other uncapped LangChain chat models) reached through a star import (`from helper_functions import *`) in a file that imports LangChain.

**CL002 no longer reports**
- a changing value whose cacheable content is cut short by a lookup made for this question: in `f"Now: {datetime.now()}. Report: {context}"` with `context = await self._retrieve_context(question)` (or a `similarity_search(...)`), everything after the retrieved context differs per question anyway, so moving the time saves almost nothing. Fixed text before the lookup still counts.

**GitHub Action**
- The default `python-version` is now `3.15` (was `3.12`). CostLint reads code with the grammar of the Python it runs on, so files using newer syntax were skipped: on the test repos, 186 files using Python 3.14's `except A, B:` without brackets. Tests now also run on Python 3.14 and 3.15.

**Answer key (benchmark)**
- Files whose repo was deleted from GitHub (404) are left out of the score and the comparison, with a note, instead of failing CI on every run (two repos were deleted: ai-proc-agent-bot and figma-flow). Other download errors still fail.
- gpt-researcher `backend/chat/chat.py:232` (CL002) relabeled from correct to false alarm, as the blind Fix 3 review judged it; the old verdict is kept in `other_judgments`.

**Docs**
- Corrected the 0.7.0 notes below: they said "the 172 frozen test repos"; it was about 170.

## 0.7.0 (2026-12-13)

Rebuilt CL001, CL002 and CL004 rules, fewer CL003 false alarms (81% correct in blind round 11, up from about half in round 9), a new `--fail-on LEVEL` option, and CL002 lowered to *medium* severity. **Upgrade note:** CL002 no longer fails `--fail-on-high` or the GitHub Action by default. Since CL001 (the only *high* rule) is off by default, the default settings now report findings without failing. Use `--fail-on medium` or the action's `fail-on: medium` to fail on CL002, CL003 and CL004 findings.

**New**
- **`--fail-on LEVEL`** (`high`, `medium` or `low`) fails the scan on findings of that severity or higher; `--fail-on-high` is the same as `--fail-on high`. The GitHub Action has a matching `fail-on` input (default `high`) and a new `blocking-findings` output. Low-confidence rules (CL001) still don't block unless `--strict`.
- **CL001 rebuilt.** Before, it was wrong on all 17 of its findings in blind rounds 4 to 10. It now looks for three shapes of loop that keep calling (and billing) an LLM:
  - **agent loops with no turn limit** (new): the model's answer or tool results are fed back and the LLM is called again until the model itself stops asking for tools (`while True` / `while resp.stop_reason == "tool_use"` / `while not done`, a `responses.create` or LangChain `invoke()` loop, OpenAI Agents `Runner.run`, Swarm `client.run`, Gemini chat sessions);
  - **retry forever**: an error handler, or a failed check of the reply (`if not valid: continue`), sends the call again with no attempt limit;
  - **no exit**: nothing ever leaves the loop.

  It only counts real LLM calls: SDK endpoints (as for CL003), functions in the same file that make one, LangChain chat models, and functions from elsewhere whose name says so (`ask_llm()`). Method names alone (`agent.run()`, `client.send()`) no longer count. It recognises many more limits: counters compared anywhere that leaves the loop (`if turns >= MAX_TURNS: break`, countdowns, `limits["maxSteps"]`, a flag such as `allow_tools = round < MAX`), deadlines, budgets that double up to a cap, lists that shrink each retry, `while self.remaining:` budgets, helpers that run out of fallbacks (`nxt = next_mode(); if nxt is None: raise`), and loops paced by a person (`input()`, also passed to `run_in_executor`; approval prompts; the Agents SDK's `while result.interruptions:`), a queue (`q = queue.Queue(); q.get()`) or a clock. Retrying only errors that aren't billed (rate limit / quota / 429, unknown model / 404, prompt too long) is not reported.

  Measured on files it wasn't built from: a new GitHub search (670 files from 648 repos with loops around LLM calls, none used while building it). Before the fixes from that round, **55 of 69 decided findings (80%) were correct**, judged by Claude against `benchmark/GUIDELINES.md`. In a random sample of 40 loops it stayed silent on, 9 hid a real problem. The false alarms and most misses from that round are fixed (on the same files: 65 correct, 2 false alarms), so these after-fix numbers are not blind. On the frozen test repos (the 104, plus the repos of blind rounds 9 and 10 and the round 9 extras, about 170) it reported 61 loops before that round's fixes: 40 correct and 21 false alarms, 18 of them in openai-agents-python examples that wait for a person through helpers from another file (`input_with_fallback()`, `prompt_yes_no()`) or `while result.interruptions:` approval loops. After the fixes it reports 40 loops there, all 40 judged correct (the old CL001 reported 9). These were judged by Claude, not people. CL001 stays experimental, off by default and *low* confidence until a fresh blind round confirms them.

- **CL002 rebuilt: it now asks what comes *after* the changing value.** A provider caches only an identical prompt start, so a time or ID in the system prompt costs money only when something cacheable follows it. Before, CL002 reported any changing value in the first 250 characters, including one-off prompts that were never cached. Now it reports one only when the chat history follows it in the request, or about 1,000 tokens (4,000 characters) or more of visible fixed text does.
  - **Two kinds of changing value.** Values that change on every request (time of day, request ID, `uuid4()`, random) are reported before either. Values that change per user or conversation (`user_id`, `session_id`, `thread_id`, or data looked up by the user's ID) are reported only before shared fixed text, since that user's own history can't be shared with others anyway. The finding says which: `Changes: on every request` or `per user or conversation`.
  - **It follows the history.** Recognised: `[system, *history]`, `[system] + messages`, `messages.insert(0, system)`, a system message stored in a variable first, `system=` with `messages=`/`input=`/`contents=` in the same call (also Gemini's `config=GenerateContentConfig(...)`), an agent given a `memory=`/`session_manager=`, a prompt variable that is later sent that way, and text appended later (`system_prompt += ...`). A time note added after the history (`history + [note]`, `messages.append(note)`) is not reported, nor are a few past questions pasted into the newest message as text (`history[:5]`).
  - **New finding facts.** `Position in prompt` and `Fixed text in prompt` are replaced by `Changes` and `Cacheable content after it` (for example `the chat history and 229 characters (about 57 tokens) of fixed text`). The fix text and the AI-fix instructions now say to move the value to the end, after the fixed text and the history.
  - Also fixed: a time after a user ID in the same prompt was hidden by the ID; keyword arguments of a template from another file (`PROMPT.format(current_time=...)`) were ignored.
  - **Local models are skipped**, as CL003 already did: a model on this machine has no per-token bill. CL002 stays silent when every LLM request in the function (or, if the function sends none itself, in the file) goes to Ollama (`ollama.chat()`, `from ollama import chat`, an `ollama.Client`), LangChain's `ChatOllama`/`OllamaLLM`, an OpenAI-style client CL003 knows is local (`base_url="http://localhost..."`, placeholder key) or a LiteLLM `"ollama/..."` model. Ollama's cloud models (`"qwen3-coder:480b-cloud"`) run on Ollama's servers and are still reported, and so is a prompt in a function that also calls a paid model.

  Measured on files it wasn't built from: a new GitHub search (868 files from 839 repos, none used while building it). Before the fixes from that round, **7 of 11 decided findings (64%) were real problems**, judged by Claude against `benchmark/GUIDELINES.md`. In a random sample of 40 system prompts with a changing value that it stayed silent on, 2 hid a real problem. After the fixes, on the same files: 12 correct, 1 false alarm (not blind); 2 of those 12 call a local Ollama model and are no longer reported since local models are skipped. On the frozen test repos the new CL002 reports 7 lines, all judged correct (gpt-researcher, SuperAGI, langchain-academy, ai-agent-book); the old CL002 reported 2 lines there, both judged false alarms under the new guideline. CL002 stays *medium* confidence.

- **CL004 rebuilt: it needs a sign in the code that the task is simple.** Before, it reported a top-tier model in any function whose name contained a hint word as a substring (`tag` in `stage`) or that was short with one LLM call, and it found no real cost problems in the test repos. Now it reports a top-tier model only when the code shows a simple task:
  - the function name has one of the words classify, categorize, route/router, triage, tag, label, sentiment, intent or moderate (whole words, also in camelCase). Not extract, summarize, parse, check or validate: in GitHub code they named hard tasks as often as simple ones;
  - the prompt asks for a one-word, label or yes/no answer ("Answer yes or no", "Reply with only the category", "a 1-2 word keyword"), in prompt text of up to 3,000 characters; or
  - the output limit (`max_tokens`, `max_output_tokens` in a config dict, ...) is 300 tokens or less.

  It stays silent when the same prompt asks for reasoning or long output ("step by step", "explain", "500 words"), the call gets images, video, audio or documents, tools, or the chat history (`messages=conversation_history`), no LLM call is made where the model is named (price tables, routers' model lists), in test functions, and in evaluation, benchmark and model-comparison code (by file path or function name), which runs the top model on purpose.
  - **Gemini Pro counts as top tier** from 1.5 on (`gemini-1.5-pro`, `gemini-2.5-pro`, `gemini-3-pro-preview`); `gemini-pro` (1.0) and image models (`gemini-3-pro-image-preview`) don't.
  - It also reads `model_name=` and `model_id=` (LangChain, Gemini), and checks scripts that call the model outside any function.
  - The finding is now titled **Top-Tier Model for a Simple Task**, and its `Function` fact is replaced by `Simple task`, which lists the signs found (for example `the function name says 'classify'; the output limit is 5 tokens`).

  Measured on files it wasn't built from: a new GitHub search (1,314 files from 1,190 repos, none used while building it; 405 top-model calls, all judged without knowing which ones CostLint reported). Before the fixes from that round, **30 of 41 decided findings (73%) were correct**, judged by Claude against `benchmark/GUIDELINES.md`. It is strict on purpose: it reported 30 of the 87 calls judged simple. The fixes from that round (no LLM call; a chat history passed in) leave 29 correct and 8 wrong on the same files (not blind). On the build search (672 files) it has 35 correct and 5 wrong. On the frozen test repos neither the old nor the new CL004 reports anything; two false alarms found there while building it (a prompt-caching demo, a long rule-writing spec) are fixed. CL004's confidence goes from *unverified* to *medium*.

- **CL005: fewer catalog false alarms, more launch commands found.** CL005 still reports a browser-automation MCP server that a file configures (informational, once per file), but:
  - **catalogs are skipped**: lists of servers a user may add, named as such (`KNOWN_SERVERS`, `MCP_MARKET`, `PRESETS`, `POPULAR_SERVERS`, `RECOMMENDED_MCP`, a `build_catalog()` function), files named `catalog`, `registry`, `marketplace` or `presets`, and server entries switched off until a user turns them on (`"enabled": False`, `"status": "disabled"`). An app's own server table (`MCP_SERVER_REGISTRY = {...}` that it starts) is still reported;
  - **a whole command line** is recognised: `MCPTools(command="npx -y @playwright/mcp@latest --headless")`, a default setting `"npx -y @browsermcp/mcp@0.1.3"`, `node .../node_modules/@playwright/mcp/cli.js`. A command with `--help` or `--version` (an install check) or inside a longer message is not;
  - **a version added in code** (`f"@playwright/mcp@{VERSION}"`, `"chrome-devtools-mcp@" + version`) and a path into the installed package (`node_modules/@playwright/mcp/cli.js`) are recognised.

  Measured on files it wasn't built from: a new GitHub search (380 files from 335 repos, none used while building it). In a random sample of 100 files it reported and 50 it stayed silent on, judged without knowing which was which, **81 of 97 decided findings (84%) were correct** and 4 of the 50 silent files configured a server (judged by Claude against `benchmark/GUIDELINES.md`). With 0.6.0's rule, a sample of the build search had 92 of 116 (79%) correct and 13 misses in 60 silent files. On the frozen test repos CL005 reports the same 6 files as before, all real configurations. CL005 stays *medium* confidence.

- **CL003 finds two kinds of calls it missed** (found by checking silent LLM calls in blind round 9):
  - a request dict built in the same function and passed only as `**params`, such as `params = {"model": ..., "messages": ..., "stream": True}; client.chat.completions.create(**params)`. Its keys are all visible, so a missing limit is reported. A dict that is changed later, passed to another function, or holds a parameter bundle is still not judged;
  - an endpoint passed to a helper together with the request, such as `trace_sdk_call(provider, url, client.chat.completions.create, model=..., messages=...)`, `asyncio.to_thread(...)` or a helper given `litellm.completion`. `functools.partial()` is left out, because the limit can be added when the partial is called.
  The finding names both: `Call: client.chat.completions.create() (through trace_sdk_call())`, and its Model line reads `model` from the `**params` dict.
- **CL003: fixes from blind round 11** (20 new repos; before these fixes 25 of 31 sampled CL003 findings, 81%, were correct, judged blind by Claude):
  - a file that sets up the legacy `openai` module for a local server (`openai.api_base = "http://127.0.0.1:8000/v1"`, `openai.base_url = "http://localhost..."`, or a placeholder `openai.api_key`) is skipped for its `openai.*` calls, and `MLCEngine`/`AsyncMLCEngine`, which run the model in the same process, are local;
  - `genai.GenerativeModel(generation_config=GenerationConfig(temperature=0))` no longer counts as setting a limit: only a config with `max_output_tokens`, or one built elsewhere, does.
- **CL003 finds 3 of the 5 calls it missed in blind round 10**:
  - a request dict that gets more constant keys later (`if api_key: params["api_key"] = api_key`) is still judged: the added keys count, so `params["max_tokens"] = 500` silences it. A constant flag such as `"drop_params": True` is no longer mistaken for a parameter bundle, and `litellm.completion(**params)` counts as an LLM call when the dict holds `model`/`messages`;
  - `**self.options` is judged when the class sets `self.options = {...}` once and then only reads it or adds constant keys. It is not judged when a parent or child class in the same file also writes it, when it is passed to another function or `.update()`d, or when `super().__init__()` runs after it is set;
  - `client.chat.completions.with_raw_response.create(...)` (and `with_streaming_response`) is an LLM call like `create(...)`.

  Still missed: a limit added only when an environment setting is on, and a dict set in a parent class (PDFMathTranslate). On the frozen test repos CL003 now reports 700 lines instead of 686: all 14 new ones are calls with a visible request dict and no limit, judged correct by Claude. In the answer key, 4 new findings: 3 correct, 1 false alarm (a free LLM service).

- **Issue forms for wrong warnings and missed problems.** "Report a wrong warning" and "Report a missed problem" ask for the rule, the version, a code snippet and why; the README links to them.

- **An answer key in the repo** (`benchmark/`): 1,271 judged lines from open-source repos (309 at first, plus 232 CL001 loops, 172 CL002 system prompts, 231 CL004 top-model calls and 323 CL005 files from the rebuilds' GitHub searches and the frozen test repos, and 4 CL003 calls newly reported after the CL003 fixes), each pinned to a commit and judged (10 rows of each of rounds 8 to 10 by a person, the rest by Claude, or by Claude and GPT together). `python benchmark/run.py` downloads just those files, scans them in about 20 seconds and prints each rule's precision on them. A new CI job fails when what CostLint reports there changes, until `benchmark/expected.tsv` is updated in the same pull request, so every gained or lost finding is visible in review. It measures regressions, not real-world accuracy: blind rounds still do that.

**Changed**
- **Scans are faster**: each file's syntax tree is walked once instead of once per check (about 15 times). On a repo of 1,852 Python files a scan took about 21 s instead of 30 to 42 s with 0.6.0; findings are unchanged.
- **CL002's severity is now *medium* (was *high*).** On new code the rebuilt CL002 was right on 7 of 11 decided findings (64%), too few to block merges by default. It no longer fails `--fail-on-high`, the pre-commit hook or the GitHub Action unless you set `--fail-on medium` / `fail-on: medium`. In SARIF its level is now `warning`.
- **CL003's confidence is now *medium* (was *high*).** *High* means at least 90% correct in blind reviews; in blind round 9, 0.6.0 was right on 23 of 45 decided CL003 findings. After the fixes below, blind round 11 measured 25 of 31 (81%), so CL003 stays *medium*. Its severity was already *medium*, so this doesn't change what blocks; in SARIF, CL003's `precision` is now `medium`.

**Fixed**

From blind round 9 (20 new repos; with 0.6.0, about half of the CL003 findings checked were false alarms; see docs/REAL_WORLD_TESTING.md):
- **CL003** no longer flags calls with no per-token bill:
  - clients for a local server or a test stub: an OpenAI-style client or LangChain model whose `base_url` starts with `localhost`/`127.0.0.1` (also in an f-string), or whose API key is a visible placeholder such as `"lm-studio"`, `"ollama"`, `"EMPTY"`, `"local-only"` or `"local-stub"`. Calls made through such a client (`client.chat.completions.create`, `agent.client...`, `with OpenAI(...) as client`, or a client that wraps it) are skipped too. A key such as `"NONE"` doesn't count: apps also use it for their own API server, which may call a paid model;
  - gpt4free (`g4f`) clients, which send requests to free providers;
  - image-generation models such as `gemini-3-pro-image-preview` and `imagen-*`, billed per image.
- **CL003** no longer flags a call whose limit travels in `extra_body=self.model_kwargs` (or another `*_kwargs`/`*_params` bundle), or in `extra_body={"max_tokens": ...}`.
- **CL003** no longer mistakes non-LLM calls for LLM calls: a bare `messages.create(payload)` (a database collection such as PocketBase), and a project's own `generate_content()` method in a file whose code doesn't use Google's SDKs (imports, names and `model="gemini-..."` count; comments and docstrings don't).

Other fixes:
- **SARIF rule descriptions match the rebuilt rules.** GitHub code scanning showed CL001 as only "no exit or a retrying error handler" (now also agent loops with no turn limit) and CL002 as a changing value "near its start" (now: before the chat history or cacheable fixed text, including per-user values). The `--fix` instructions for CL004 now say "top-tier model for a simple task".
- **CL003's fix advice for the legacy Gemini SDKs** (`google.generativeai`, `vertexai`) now says to pass `generation_config={"max_output_tokens": ...}` to `generate_content()` or set it on `GenerativeModel(...)`. It used to suggest `config=types.GenerateContentConfig(...)`, which only the new `google-genai` SDK accepts (`client.models.generate_content`).
- **CL002** judges each branch of `a if cond else b` on its own, so a stored per-workspace text looked up by ID is no longer reported as a value that changes on every call.
- **The web UI no longer calls a local run a "public demo sandbox".** Run on your own machine (`costlint ui`), it now says that scanning happens locally and that Dry-Run Mode sends nothing; the public-sandbox notice is shown only on public deployments.

**Tests**
- The web UI is tested in CI (Streamlit's AppTest): the privacy notice, the experimental CL001 checkbox, the Benefit text, and what public deployments turn off. `streamlit` is now part of the `dev` extra.

## 0.6.0

Fewer false alarms, CL001 off by default, and no more silent gaps: files CostLint can't read are listed, and long Windows paths are read. New coverage for AWS Bedrock in LangChain, chat-model subclasses and browser MCP servers started from a binary path. Each finding now says what fixing it gains. On the 104 test repos, 0.6.0 reports 11 fewer findings than 0.5.0: 6 false alarms fixed from blind round 8 and 5 CL001 findings, now off by default.

**New**
- **Each finding says what fixing it gains** (`Benefit:` in the terminal, the PR comment, the UI, SARIF and `report.json`'s `benefit`), such as "An output limit caps what each reply can cost". It names no amounts: those depend on your traffic and prices.
- **CL003 covers AWS Bedrock in LangChain.** `ChatBedrockConverse` without an output limit is flagged: langchain-aws 1.10 sends no `maxTokens`, and Bedrock then allows the model's maximum ("The default value is the maximum allowed value for the model", AWS `InferenceConfiguration`). `ChatBedrock` is flagged only for Amazon Nova models, which it sends through the Converse API with no limit; it gives Anthropic models `max_tokens=1024` by default, and the defaults for other providers' models weren't verified, so those aren't flagged. `init_chat_model(..., model_provider="bedrock_converse")` is checked too.
- **CL003 covers subclasses of LangChain chat models** defined in the same file (`class MyChat(ChatOpenAI): ...`), unless the class sets an output limit itself (a `max_tokens` class attribute, or `max_tokens=...` passed in its body). A subclass defined in another file is still missed.
- **CL005 recognises a browser MCP server started from an installed binary path**, such as `/app/node_modules/.bin/playwright-mcp` or `C:\tools\bin\playwright-mcp.cmd`. This was the one real miss in 0.5.0's CL005 search.

**Changed**
- **Findings name what the code uses.** The Model line reads `model_id=` too (Bedrock showed "not set in this call"). A finding on a local subclass names it, "SupportChat (a subclass of ChatOpenAI)", and its fix shows `SupportChat(..., max_tokens=...)`. CL005's explanation no longer says a plain HTTP fetch "uses far fewer tokens", which wasn't measured; it states what Playwright MCP documents: a page snapshot is included in its responses by default.
- **CL001 (runaway loops) is off by default.** In blind rounds 4 to 8 it was wrong in all 13 of its findings, so it is now experimental: the CLI, GitHub Action, pre-commit hook and UI don't run it unless it is turned on with `enable = ["CL001"]` in `[tool.costlint]`, `--enable CL001`, or the UI's "Experimental: CL001" checkbox. `ignore` still wins over `enable`. When enabled it is still low confidence and doesn't block without `strict`. The Python API (`scan_source`, `scan_path`) still returns every rule's findings. The bundled leaky sample now shows 3 findings instead of 4.

**Fixed**

From blind round 8 (18 new repos: 28 findings, 22 correct (79%) before these fixes; see docs/REAL_WORLD_TESTING.md):
- **CL003** no longer flags LiteLLM calls to self-hosted runtimes: models starting with `ollama/`, `ollama_chat/`, `hosted_vllm/`, `vllm/`, `lm_studio/` or `llamafile/`, and `huggingface/` models sent to your own `api_base`. They have no per-token bill.
- **CL001** counts `self.session.prompt()` (prompt_toolkit's `PromptSession`) as waiting for the user, and no longer flags a loop inside `try: ... except StopIteration:`, which reads a stream to its end.

Other fixes:
- **Files CostLint can't parse or read are reported.** Before, a file with a syntax error (for example newer syntax than the Python running CostLint), NUL bytes or a read error was skipped without a word, and a scan could say "No cost leaks detected!" without checking it. The terminal, the PR comment and `report.json` (`skipped_files`) now list such files with the reason. In the 104 test repos, 13 of about 42,500 files were affected (mostly code templates with `{{placeholders}}`).
- **Windows: files with a path of 260 or more characters are scanned.** Windows doesn't open such paths unless long paths are enabled for the whole system, which is off by default. Before, a file with a long name in a deep folder was reported as "can't be read (No such file or directory)", and a folder deeper than 260 characters was skipped without a word. Both are now read through Windows' `\\?\` long-path form. Found when 3 files in the test repos were unreadable from a deep folder.

## 0.5.0

LangChain support, and fewer false alarms in every rule except CL003. The LangChain gap was found by using CostLint the way a developer would, on two apps it had never seen (a LangChain finance agent and an OpenAI tutoring app). The rule fixes come from targeted searches of real code: 761 GitHub files for CL002, 590 for CL005, and every flagship-model call in the 86 test repos for CL004. The measured numbers, including the weak ones, are in docs/REAL_WORLD_TESTING.md.

**New**
- **LangChain support (CL003).** Chat models built without an output limit are flagged: `ChatOpenAI`, `AzureChatOpenAI`, `ChatGoogleGenerativeAI`, `ChatVertexAI`, `ChatDeepSeek`, `ChatXAI`, `ChatMistralAI`, `ChatGroq`, `ChatTogether`, `ChatFireworks`, `ChatPerplexity`, and `init_chat_model` when the provider is visible. Not flagged: `ChatAnthropic` (it sends a default limit: `max_tokens=4096` in langchain-anthropic 1.9), local models (`ChatOllama`, a `localhost` base URL), models whose limit is set through `model_kwargs`, `**kwargs`, `.bind(max_tokens=...)` or `.invoke(..., max_tokens=...)`, and models replaced before use. These findings are *medium* confidence until they've had a blind review. Before this, a LangChain app got "No cost leaks detected!" even with uncapped models.
- **Frameworks CostLint can't check are named.** When scanned files import LlamaIndex, DSPy, Haystack, Semantic Kernel, CrewAI, Pydantic AI, AutoGen, smolagents, Agno or Mirascope, the terminal, the web UI, `report.json` (`unchecked_frameworks`) and the PR comment (when the action posts or updates one) say that those calls weren't analyzed, instead of a plain "No cost leaks detected!".

**Fixed**
- **CL005** no longer reports catalogs of MCP servers as configured servers: a package name used as a dict key (risk databases, fixture catalogs), an entry in a list of three or more MCP packages (supply-chain allowlists, detection lists), or a data file such as `npm-playwright-mcp.json`. Launch configs (`"args": ["-y", "@playwright/mcp@latest"]`) are still reported. On a fresh sample of 30 findings from 590 GitHub files, 25 (83%) were real browser MCP configurations. See docs/REAL_WORLD_TESTING.md.
- **CL002 makes fewer false claims about prompt positions.** On 761 files from a GitHub search, 45 findings became 15, and precision (real cost problems) went from 27% to 53%. Details in docs/REAL_WORLD_TESTING.md. What changed:
  - Dates are no longer treated as changing on every request: a `current_date` name, `strftime("%Y-%m-%d")` held in a variable, `f"{now:%Y-%m-%d}"`, `now.year`. A date changes once a day.
  - A position is reported only when CL002 can see every character before the changing value. A template from another module (`self.config.system_prompt.format(...)`) or a prompt of unknown length before the time (`base_prompt + f"Today: {now}"`) used to be reported as "character 0". Templates defined in the same file are now read, so their real position is shown. A date before the time is measured from its format.
  - A list of prompt lines is measured line by line instead of being reported at character 0.
  - A system message that is appended to the list or returned by a helper is no longer treated as the start of the prompt.
  - A prompt built once per conversation is no longer flagged: inside `if messages is None:` or `if not has_system:`, or built before the chat loop that uses it.
- **CL001 guesses less.** A function defined outside the scanned file now counts as an LLM call by its name only when the name has a provider word (`gpt_call`, `ask_llm`, `call_openai`). Task words such as `classify`, `generate`, `prompt` or `chat` no longer count on their own: in blind reviews they named non-LLM functions more often than LLM ones. Functions defined in the scanned file still count when they call a model. A `while True` loop that sleeps on every pass (a scheduled job or monitor) is no longer reported; a retry loop that sleeps only after an error still is. On the test repos, CL001 went from 6 findings to 5: one false alarm (a blockchain monitor loop) is gone. CL001 stays *low* confidence until a blind round measures it again.
- The pre-commit hook printed nothing when it passed, so medium-severity findings such as CL003 were never seen at commit time. It now always shows its findings (`verbose: true`).
- **CL004** treated any model name containing `ultra` as a flagship, such as `nemotron-3-ultra` (a Fireworks model) and `stable-image-ultra` (a Bedrock image model). It now matches only Gemini Ultra names. A search of all 86 test repos found no real CL004 case, missed or flagged (see docs/REAL_WORLD_TESTING.md), so CL004 stays *unverified*.

## 0.4.0

**No more guessed dollar amounts.** The monthly "waste" figures were based on assumed traffic (25,000 runs/month for every finding) and assumed token counts, not on your usage. They were removed so that every number CostLint shows can be checked in the code. See [docs/COST_MODEL.md](https://github.com/Appemout/costLint/blob/main/docs/COST_MODEL.md).

**Upgrading from 0.3.x:** the CLI, the action and existing workflows keep working. Code that reads `report.json` or uses the Python API needs updating: `cost_summary`, the per-finding dollar fields and `costlint.estimator` are gone, and findings have a new `facts` dict. Detection is more accurate: see Accuracy below.

**New**
- **Facts on every finding.** Each finding lists what CostLint read in the code: the model, the call, the value that breaks the prompt cache and its position, the loop and how it can exit. Shown in the terminal, the PR comment, the web UI and `report.json` (`facts`).
- **`# costlint: ignore[CL003]`** on the reported line silences a false alarm; `# costlint: ignore` silences every rule on that line. For multi-line calls, the comment can go on the first or last line.
- **`[tool.costlint]` in `pyproject.toml`**: `exclude` (paths not to scan) and `ignore` (rules to turn off). Also `--config FILE` and `--ignore CL005,...`. The GitHub Action picks the settings up from your repository.
- Output shows how many files were excluded and how many findings were ignored.
- **Baselines** for existing projects: `--write-baseline FILE` records the current findings; `--baseline FILE` (or `baseline = "..."` in `[tool.costlint]`) then reports only new ones. Findings are matched by rule, file and the code on the line, so they survive line moves.
- **SARIF 2.1.0 output** with `--sarif FILE`, for GitHub code scanning and IDEs.
- **GitHub Action:** findings appear as annotations on the PR's changed lines (`annotations`, on by default), and `upload-sarif: true` sends them to GitHub code scanning. New output `sarif-file`.
- **pre-commit hook** (`id: costlint`): blocks commits with high-severity findings.
- **Teach CostLint new SDKs and models** without waiting for a release: `llm-calls`, `flagship-models` and `output-limit-args` in `[tool.costlint]`.
- Built-in knowledge refreshed: CL004 knows Mythos, GPT-6 Astra, `gpt-*-pro` and Gemini Ultra; output limits spelled `maxOutputTokens`, `max_new_tokens` (Hugging Face), `num_predict` (Ollama) or `max_gen_len` are recognised instead of being reported as missing.

**Accuracy (blind rounds 4 to 6, 41 new repos, see docs/REAL_WORLD_TESTING.md)**
- Round 4 measured 48% precision, mostly false alarms inside LLM libraries (litellm, Google ADK) that forward the output limit in `optional_params=`, `data=` or a request object. CL003 now skips such calls, test doubles (`mock_response=`), and `start_chat()` outside Gemini code. Rounds 5 and 6, each run before its own fixes, measured 97% (90 of 93) and 88% (37 of 42). Calls on test doubles bound by assignment (`self.api = DummyAPI()`) are skipped too.
- CL003 now catches an inline `config=GenerateContentConfig(...)` or `config={...}` without `max_output_tokens`, which it used to treat as limited.
- CL001 no longer treats getters, class instantiations and non-LLM helpers (`get_llm_router()`, `PromptHttpResponse(...)`, `generate_table()`, an IPC `client.send()`) as LLM calls, and accepts deadlines, input streams and `prompt()` as loop bounds.
- Fixed: a file starting with a UTF-8 byte-order mark was silently skipped; deeply nested code could crash the scan; SyntaxWarnings about scanned code leaked into the output.
- **Confidence levels.** Each finding shows how far its rule can be trusted (high, medium, low or unverified), measured in blind reviews. It appears in the terminal, the PR comment, `report.json` (`confidence`, `blocking`) and SARIF (`precision`).
- **CL001 is low confidence and no longer blocks.** Unbounded-loop findings are still shown, but they don't fail `--fail-on-high` or the GitHub Action unless `strict = true` (or `--strict`) is set. It was wrong in all 10 of its recent blind findings.
- **Two-model review:** Claude and OpenAI GPT independently re-labeled the 135 blind findings of rounds 5 and 6. They agreed on 97% of them (Cohen's kappa 0.84), and put precision at 89 to 93%. Image-only Gemini calls (`response_modalities=["IMAGE"]`), which both reviewers called false alarms, are no longer flagged.
- Output built from scanned code escapes control characters, and CL004's explanation no longer echoes the model string into PR comments.

**Changed**
- CL004's fix no longer names specific small models, which go out of date; it suggests the provider's small tier.
- CL003's explanation says what an uncapped reply means instead of "can exceed budget".

**Removed**
- Dollar estimates in the terminal, PR comment, web UI and `report.json` (`cost_summary`, `estimated_monthly_waste_usd`, `estimated_monthly_savings_usd`).
- `costlint.estimator` and `CostSummary` from the Python API.
- `--runs` and `--pricing` (still accepted with a warning, no effect), the web UI's "Runs / Month" input, and the action's `runs-per-month` input (ignored).

**Security**
- `SECURITY.md`: how to report a vulnerability privately, and what CostLint does with your code.
- Every third-party GitHub Action, including the two used by the CostLint action itself, is pinned to a commit SHA.
- CodeQL code scanning for the Python code and the workflows; Dependabot version updates for pip and GitHub Actions.
- Workflow checkouts that don't need git credentials no longer keep them (`persist-credentials: false`).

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
