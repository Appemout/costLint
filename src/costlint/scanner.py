"""Deterministic Python AST scanner for detecting cost leaks."""

import ast
import io
import os
import re
import string
import sys
import threading
import tokenize
import warnings
from collections.abc import Iterator
from datetime import datetime as _datetime
from dataclasses import dataclass, field
from pathlib import Path

from .models import Finding

# Prompt caches key on the leading part of the prompt; dynamic content after this many
# characters is assumed not to break the cacheable prefix (CL002).
PREFIX_WINDOW = 250

SKIP_DIRS = {
    ".venv", "venv", "env", "__pycache__", ".git", "node_modules", "tests", "test",
    ".tox", ".nox", ".mypy_cache", ".pytest_cache", "build", "dist", "site-packages", ".eggs",
}

# --- LLM call detection (CL001, CL004) -------------------------------------------------

# LLM completion endpoints (also used by CL003), matched on whole attribute segments:
# <object>.<method> at the end of the chain, e.g. client.chat.completions.create,
# client.messages.create, openai.ChatCompletion.create, client.responses.parse.
COMPLETION_OBJECTS = {"completions", "completion", "chatcompletion", "messages", "responses"}
COMPLETION_METHODS = {
    "create", "acreate", "parse", "stream",
    "create_with_completion", "create_partial", "create_iterable",  # instructor
}
# Chains whose <object>.<method> looks like an endpoint but generates nothing,
# e.g. client.beta.threads.messages.create (adds a message to an Assistants thread).
NON_COMPLETION_PARENTS = {"threads"}
# Methods that always generate (Gemini).
COMPLETION_FUNCS = {"generate_content", "generate_content_async"}
# Gemini chat sessions take their output limit when the chat is created:
#   new SDK: client.chats.create(model=..., config=GenerateContentConfig(max_output_tokens=...))
#   old SDK: genai.GenerativeModel(..., generation_config=...).start_chat()
GEMINI_CHAT_FACTORIES = {"start_chat"}
# Function-style APIs, e.g. litellm.completion(model=..., messages=...) or a bare
# `completion(...)` imported from litellm; only counted with a model=/messages= argument.
COMPLETION_FUNCTIONS = {"completion", "acompletion", "text_completion", "atext_completion"}
# Arguments that identify a generation request. `client.messages.create(to=..., body=...)`
# without any of them is an SMS API (Twilio, Plivo), not an LLM call.
LLM_REQUEST_KWARGS = {"model", "messages", "input", "prompt", "contents", "system", "instructions"}
# Methods that are LLM/agent calls regardless of the object they're called on.
ALWAYS_LLM_METHODS = {"send_and_wait", "generate_content", "call_tool", "run_tool", "execute_tool"}
# Methods that are LLM calls only when the object chain looks LLM-related.
GENERIC_LLM_METHODS = {
    "create", "acreate", "invoke", "ainvoke", "send", "generate", "run", "arun", "stream",
    "complete", "chat", "ask", "execute", "kickoff", "predict",
    "send_message", "send_message_stream",  # Gemini chat.send_message (chat.* only, not bot.*)
}
LLM_OBJECT_TOKENS = {
    "client", "agent", "agents", "runner", "llm", "llms", "chat", "chain", "openai",
    "anthropic", "copilot", "mcp", "genai", "gemini", "claude", "gpt", "completions",
    "messages", "responses", "assistant", "crew",
}
NON_LLM_TOKENS = {
    "http", "httpx", "requests", "redis", "db", "sql", "sqlite", "s3", "boto", "boto3", "sqs",
    "kafka", "socket", "smtp", "ftp", "queue", "cursor", "subprocess", "process", "pool",
    "executor", "thread",
}
# Whole-word tokens in the name of a function *not defined in the scanned file* that say it
# calls an LLM: gpt_call(), ask_llm(), call_openai(). Task words (classify, generate, prompt,
# chat, ...) aren't enough on their own: in blind reviews they named non-LLM functions far more
# often than LLM ones (generate_table, generate_gradient_frame, _text_mode's prompt). A function
# defined in the file counts when it makes an LLM call itself (local_llm_functions).
LLM_NAME_TOKENS = {
    "llm", "llms", "gpt", "claude", "openai", "anthropic", "gemini", "copilot",
}
UTILITY_FUNCS = {
    "max", "min", "sum", "len", "abs", "round", "divmod", "str", "format", "type", "isinstance",
    "hasattr", "getattr", "setattr", "id", "enumerate", "zip", "map", "filter", "sorted",
    "reversed", "range", "list", "dict", "set", "tuple", "print", "open",
}
TURN_GUARD_HINTS = (
    "max_turn", "max_step", "max_retri", "max_attempt", "max_iter", "iteration",
    # Time-based bounds: `if now >= deadline: break`
    "timeout", "deadline", "expir", "time_limit", "end_time", "max_time", "max_wait", "max_dur",
)
# Clock reads that bound a loop when compared: `if time.time() > deadline: break`.
CLOCK_CALLS = {
    "time.time", "time.monotonic", "time.perf_counter", "monotonic", "perf_counter",
    "datetime.now", "datetime.datetime.now", "datetime.utcnow", "datetime.datetime.utcnow",
    "loop.time", "asyncio.get_event_loop().time",
}
# Methods that run a LangChain chat model: llm.invoke(messages).
LANGCHAIN_CALL_METHODS = {"invoke", "ainvoke", "stream", "astream", "batch", "abatch"}
# Errors that mean "rate limited / over quota": the request was refused and isn't billed, so a
# loop that retries only these waits rather than spends (HTTP 429).
# `while self.remaining:` / `while steps_left:`: a loop condition that is a running-down budget.
BUDGET_TOKENS = {"remaining", "budget", "left"}
RATE_LIMIT_ERRORS = {
    "RateLimitError", "ResourceExhausted", "TooManyRequests", "TooManyRequestsError",
    "RateLimitExceeded", "RateLimitException", "QuotaExceeded", "QuotaExceededError",
    # also refused before the model runs, so not billed: unknown model (404), prompt too long
    "NotFoundError", "ContextWindowExceededError",
}
# Bare function names that contain an LLM word but name a getter/setup step or a non-LLM
# object, e.g. get_llm_router(), prepare_org_llm_runtime(), generate_table().
NON_LLM_NAME_PREFIXES = {
    "get", "set", "prepare", "load", "init", "setup", "create", "build", "make", "is", "has",
    "register", "configure", "resolve", "reset", "close", "update",
    "record", "log", "track", "emit", "report", "count", "save", "store", "print", "format",
}
NON_LLM_NAME_TOKENS = {
    "router", "runtime", "config", "settings", "client", "table", "panel", "layout", "db",
    "database", "cache", "key", "path", "url", "schema", "dir", "id", "frame", "token",
}
# Methods that a bare `client` object may have without being an LLM client (IPC, HTTP,
# websocket). `client.send()` only counts when the chain also names an LLM.
AMBIGUOUS_CLIENT_METHODS = {"send", "run", "arun", "execute", "ask", "stream", "kickoff"}
# Keyword arguments that forward a bundle of request parameters (which may include the
# output limit), e.g. litellm's handler.completion(..., optional_params=optional_params).
FORWARDED_PARAM_NAMES = {
    "data", "payload", "body", "request", "request_body", "options", "params", "kwargs", "settings",
}
FORWARDED_PARAM_SUFFIXES = ("_params", "_kwargs", "_options", "_config", "_settings")
# Positional arguments that are a whole request object, e.g. ADK's
# llm.generate_content_async(llm_request): the limit is in the request's config.
REQUEST_ARG_TOKENS = {"request", "req"}
# Test doubles: no real request is made.
MOCK_TOKENS = {"mock", "fake", "dummy", "stub"}

# --- LangChain chat models (CL003) -----------------------------------------------------

# LangChain chat model classes whose output limit is unset (None) unless max_tokens /
# max_output_tokens is passed: every invoke(), stream() or agent step is then uncapped.
# Not listed on purpose: ChatAnthropic (it sends a default max_tokens: 4096 in langchain-anthropic
# 1.9), ChatOllama and other local runtimes (no per-token bill).
# ChatBedrockConverse (langchain-aws 1.10) sends no maxTokens unless one is set, and Bedrock then
# allows "the maximum allowed value for the model" (AWS InferenceConfiguration docs).
LANGCHAIN_UNCAPPED_CHAT_MODELS = {
    "ChatOpenAI", "AzureChatOpenAI", "ChatGoogleGenerativeAI", "ChatVertexAI", "ChatDeepSeek",
    "ChatXAI", "ChatMistralAI", "ChatGroq", "ChatTogether", "ChatFireworks", "ChatPerplexity",
    "ChatBedrockConverse",
}
# ChatBedrock depends on the model: Anthropic models get max_tokens=1024 by default, Amazon Nova
# models go through the Converse API with no limit, and other providers get their own Bedrock
# defaults. Only the Nova case is flagged.
LANGCHAIN_BEDROCK = "ChatBedrock"
BEDROCK_CONVERSE_MODEL_MARKERS = ("amazon.nova",)
LANGCHAIN_GOOGLE_CHAT_MODELS = {"ChatGoogleGenerativeAI", "ChatVertexAI"}
# langchain.chat_models.init_chat_model("openai:gpt-5.5", ...) builds one of the above.
LANGCHAIN_INIT_CHAT_MODEL = "init_chat_model"
# Providers whose LangChain models are capped by default or run locally.
LANGCHAIN_EXEMPT_PROVIDERS = ("anthropic", "claude", "bedrock", "ollama", "huggingface", "llamacpp")
# ...except bedrock_converse, which builds ChatBedrockConverse (no default limit).
LANGCHAIN_UNCAPPED_PROVIDERS = ("bedrock_converse",)
# Runnable methods that can attach an output limit after the model is built:
# llm.bind(max_tokens=200), llm.invoke(messages, max_tokens=200).
LANGCHAIN_LIMIT_METHODS = {"bind", "invoke", "ainvoke", "stream", "astream", "batch", "abatch"}
# LiteLLM model prefixes that route to a runtime you host yourself (no per-token bill).
LANGCHAIN_TRACKED_CLASSES = LANGCHAIN_UNCAPPED_CHAT_MODELS | {LANGCHAIN_BEDROCK, LANGCHAIN_INIT_CHAT_MODEL}
LITELLM_LOCAL_PREFIXES = ("ollama/", "ollama_chat/", "hosted_vllm/", "vllm/", "lm_studio/", "llamafile/")
LOCAL_HOST_MARKERS = ("localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal")
# API keys that mark a client as one for a local server or a test stub (no per-token bill):
# OpenAI(base_url=..., api_key="lm-studio"), api_key="ollama", "EMPTY" (vLLM docs), "local-stub".
# Not "NONE" or "not-needed": apps also use those for their own API server, which may call a
# paid model (Langchain-Chatchat's knowledge-base chat).
PLACEHOLDER_KEY_MARKERS = (
    "local", "ollama", "lm-studio", "lmstudio", "stub", "fake", "dummy", "mock", "not-a-secret",
)
PLACEHOLDER_KEYS = {"empty"}
CLIENT_KEY_ARGS = ("api_key", "openai_api_key")
CLIENT_URL_ARGS = ("base_url", "api_base", "openai_api_base", "azure_endpoint")
# gpt4free (`g4f`) sends requests to free providers: no one is billed per token.
G4F_IMPORT = re.compile(r"^\s*(?:from|import)\s+g4f\b", re.MULTILINE)
# Gemini's generate_content() only counts in files whose code (imports and names, not comments
# or strings) refers to Google's SDKs; elsewhere a method with that name is the project's own
# (writer.generate_content(node, context)).
GOOGLE_SDK_HINT = re.compile(r"google|genai|gemini|vertex|GenerateContent(?:Config|Response)|GenerativeModel", re.IGNORECASE)
# Image-generation models: output is billed per image, not capped by an output-token limit.
IMAGE_MODEL_MARKERS = ("-image", "imagen")

# Frameworks whose LLM calls CostLint doesn't check yet. A file importing one is reported
# so that "no findings" isn't read as "no problems" (display name -> import prefixes).
UNCHECKED_FRAMEWORKS = {
    "LlamaIndex": ("llama_index",),
    "DSPy": ("dspy",),
    "Haystack": ("haystack",),
    "Semantic Kernel": ("semantic_kernel",),
    "CrewAI": ("crewai",),
    "Pydantic AI": ("pydantic_ai",),
    "AutoGen": ("autogen", "autogen_agentchat", "autogen_ext"),
    "smolagents": ("smolagents",),
    "Agno": ("agno",),
    "Mirascope": ("mirascope",),
}
_UNCHECKED_IMPORT = re.compile(
    r"^[ \t]*(?:from|import)[ \t]+("
    + "|".join(re.escape(p) for prefixes in UNCHECKED_FRAMEWORKS.values() for p in prefixes)
    + r")(?:[.\s,]|$)",
    re.MULTILINE,
)


def unchecked_frameworks(source_code: str) -> set[str]:
    """Display names of the LLM frameworks imported by this source that CostLint can't check."""
    found = set()
    for match in _UNCHECKED_IMPORT.finditer(source_code):
        module = match.group(1)
        for name, prefixes in UNCHECKED_FRAMEWORKS.items():
            if module in prefixes:
                found.add(name)
    return found

# --- Dynamic content detection (CL002) -------------------------------------------------

# A name is dynamic if its tokens contain every token of one of these hints.
DYNAMIC_NAME_HINTS = [
    # Not "today" or "current date": a date changes once a day, not per request.
    {"timestamp"}, {"now"}, {"uuid"},
    {"user", "id"}, {"session", "id"}, {"request", "id"}, {"trace", "id"},
    {"conversation", "id"}, {"thread", "id"}, {"current", "time"},
]
# strftime() fields that show the time of day.
_TIME_OF_DAY_FIELDS = re.compile(r"%-?[HIMSfXcTprsRk]")
# Used to measure how long a strftime() result is: a long month and weekday name.
_SAMPLE_DATE = _datetime(2026, 9, 30, 12, 0, 0)
DYNAMIC_CALL_TOKENS = {
    "now", "utcnow", "time", "uuid", "random", "randint", "choice", "urandom",
    "token", "perf", "monotonic",
}
SYSTEM_KWARGS = {"system", "system_instruction", "system_prompt", "instructions"}

# --- Flagship models (CL004) -----------------------------------------------------------

FLAGSHIP_MODEL_PATTERNS = [
    re.compile(p)
    for p in (
        r"opus",
        r"fable",
        r"mythos",
        r"astra",                                    # GPT-6 Astra
        r"gpt-\d+(\.\d+)*-pro",                       # gpt-5-pro, gpt-5.5-pro
        r"gpt-4\.5",
        r"(?<![a-z0-9])o[13](?![a-z0-9])(?!-mini)",  # o1 / o3 / o1-preview, not o1-mini / gpt-4o
        r"gemini[\w.-]*-ultra",                      # gemini-ultra, gemini-1.0-ultra; not nemotron-3-ultra
                                                     # (Fireworks) or stable-image-ultra (Bedrock)
    )
]
# Argument names that set an output limit, compared without "_" and case:
# max_tokens, max_output_tokens, maxOutputTokens, max_completion_tokens, max_new_tokens
# (Hugging Face), num_predict (Ollama), max_gen_len (Llama).
OUTPUT_LIMIT_ARG_MARKERS = (
    "maxtoken", "maxoutput", "maxcompletion", "maxnewtoken", "numpredict", "maxgen",
    "tokenlimit", "outputlimit",
)


# How far each rule's findings can be trusted, from blind reviews on code CostLint wasn't
# tuned on (docs/REAL_WORLD_TESTING.md):
#   high        at least 90% correct, on 50+ reviewed findings
#   medium      usually right in review, but under 90% or on few findings
#               (0.5.0: CL002 53% real problems on 15 findings, CL005 83% on 30;
#               0.6.0: CL003 51% on 45 decided in blind round 9, 88% in round 8)
#   low         under half correct in recent blind rounds: shown, but doesn't block by default
#   unverified  too few real-world findings to measure (CL004: one so far)
# What fixing a finding gains. Stated without amounts, which depend on how often the code
# runs and what you pay, neither of which is in the code (docs/COST_MODEL.md).
RULE_BENEFIT = {
    "CL001": "A turn limit caps how many paid LLM calls one run can make, so a stuck loop stops "
             "instead of billing until someone notices.",
    "CL002": "A fixed prompt start can be served from the provider's prompt cache, where repeated "
             "input tokens are billed at a discounted rate and can be processed faster. This applies only "
             "when the fixed part is longer than the provider's minimum for caching (a few hundred "
             "to a few thousand tokens, depending on the provider and model; Anthropic also needs "
             "cache_control).",
    "CL003": "An output limit caps what each reply can cost: a long-winded or stuck generation stops "
             "at the limit instead of running to the model's maximum output, which can be tens of "
             "thousands of tokens.",
    "CL004": "Small-tier models are priced several times lower per token than flagship models "
             "(for example Anthropic's Haiku tier against Opus). For simple tasks such as classifying "
             "or extracting, one may be good enough; check the output quality before switching.",
    "CL005": "A plain HTTP fetch returns the page text without running a browser. Browser MCP servers "
             "such as Playwright MCP include a page snapshot in their responses by default, and the "
             "model is billed for those snapshots as input tokens at each browser step.",
}

RULE_CONFIDENCE = {
    "CL001": "low",
    "CL002": "medium",
    # medium until a new blind round confirms the round 9 fixes: 0.6.0 had 51% in round 9
    "CL003": "medium",
    "CL004": "unverified",
    "CL005": "medium",
}


@dataclass
class ScanOptions:
    """Project-specific additions to CostLint's built-in knowledge ([tool.costlint])."""

    # Extra LLM calls: a method name ("think") or a dotted suffix ("client.think").
    llm_calls: list[str] = field(default_factory=list)
    # Extra flagship-model name fragments for CL004, matched case-insensitively.
    flagship_models: list[str] = field(default_factory=list)
    # Extra argument names that set an output limit, e.g. "output_budget".
    output_limit_args: list[str] = field(default_factory=list)

    def is_extra_llm_call(self, full_name: str) -> bool:
        name = full_name.lower()
        for entry in self.llm_calls:
            entry = entry.lower()
            if name == entry or name.endswith("." + entry):
                return True
        return False


DEFAULT_OPTIONS = ScanOptions()


def _is_output_limit_arg(name: str, options: ScanOptions = DEFAULT_OPTIONS) -> bool:
    normalized = name.replace("_", "").replace("-", "").lower()
    if any(marker in normalized for marker in OUTPUT_LIMIT_ARG_MARKERS):
        return True
    return name.lower() in {a.lower() for a in options.output_limit_args}
LIGHTWEIGHT_NAME_HINTS = (
    "classify", "route", "tag", "triage", "extract", "summarize", "parse", "check", "validate",
)
LIGHTWEIGHT_MAX_LINES = 15

# --- Browser MCP (CL005) ---------------------------------------------------------------

# Browser-automation engines that identify a browser MCP server package/command, e.g.
# "@playwright/mcp", "puppeteer-mcp-server", "chrome-devtools-mcp", "@browsermcp/mcp".
BROWSER_MCP_TOKENS = (
    "playwright", "puppeteer", "chrome-devtools", "selenium", "browserbase", "browsermcp", "hyperbrowser",
)
# File names that hold data about a server (fixtures, docs), never the server itself.
_DATA_FILE_SUFFIXES = (".json", ".md", ".yaml", ".yml", ".txt", ".log", ".csv", ".html", ".png")
# A package/command-shaped string: optional @scope/, name, optional @version.
_PACKAGE_LIKE = re.compile(r"^(@[a-z0-9][\w.-]*/)?[a-z0-9][\w./-]*(@[\w.^~-]+)?$")

# --- Human-paced loops (CL001) ---------------------------------------------------------

# A loop that blocks on user input runs at human speed, not as a runaway agent loop.
USER_INPUT_CALLS = {
    "input", "raw_input", "getpass", "getpass.getpass", "sys.stdin.readline",
    "prompt", "prompt_toolkit.prompt", "session.prompt", "questionary.text",
    "click.prompt", "typer.prompt", "ainput", "aioconsole.ainput",
}
USER_INPUT_METHODS = {"receive_text", "receive_json", "receive_bytes", "chat_input", "input"}
# Helper names that read user input, e.g. self.get_input(), prompt_user(), ask_user().
USER_INPUT_NAME_HINTS = [
    {"get", "input"}, {"read", "input"}, {"wait", "input"}, {"prompt", "user"}, {"ask", "user"},
    {"wait", "user"}, {"get", "user", "message"}, {"read", "user", "message"}, {"next", "input"},
    {"async", "input"}, {"user", "input"}, {"approval"},
    {"input", "fallback"}, {"confirm", "fallback"}, {"prompt", "yes"}, {"ask", "question"},
    {"record", "audio"}, {"listen"},
]
# Worker loops that block on a queue/socket are paced by incoming work, e.g.
# `item = await self._queue.get()` or `msg = await ws.recv()`.
PACED_METHODS = {"get", "poll"}
PACED_SOURCE_TOKENS = {
    "queue", "inbox", "mailbox", "websocket", "ws", "socket", "channel", "consumer", "subscription",
    "stream",
}
# Methods that block until a message/event arrives, on any object (`await transport.receive(box)`).
BLOCKING_RECEIVE_METHODS = {"recv", "receive", "receive_message", "receive_messages", "recv_json"}
# Calls in an except-handler that suggest the retry count is tracked elsewhere
# (e.g. `self._start_next_attempt(...)`, `self._increment_retry()`).
DELEGATED_RETRY_TOKENS = {"attempt", "attempts", "retry", "retries"}


# `# costlint: ignore` silences every rule on that line; `# costlint: ignore[CL003, CL001]`
# silences only the listed rules.
_IGNORE_COMMENT = re.compile(r"#\s*costlint:\s*ignore(?:\[([^\]]*)\])?", re.IGNORECASE)
ALL_RULES = "*"


def _ignore_comments(source_code: str) -> dict[int, set[str]]:
    """Map line number -> rule ids silenced by a `# costlint: ignore` comment on that line."""
    ignores: dict[int, set[str]] = {}
    if "costlint" not in source_code.lower():
        return ignores  # no ignore comments possible; skip tokenizing (slow on huge files)
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(source_code).readline))
    except (tokenize.TokenError, SyntaxError):
        return ignores
    for tok in tokens:
        if tok.type != tokenize.COMMENT:
            continue
        match = _IGNORE_COMMENT.search(tok.string)
        if not match:
            continue
        rules = {r.strip().upper() for r in (match.group(1) or "").split(",") if r.strip()}
        ignores.setdefault(tok.start[0], set()).update(rules or {ALL_RULES})
    return ignores


def _is_ignored(finding: Finding, ignores: dict[int, set[str]]) -> bool:
    """A finding is silenced by a comment on its first line, or on its last line for
    multi-line calls and statements (not loops: a comment inside a loop body shouldn't
    silence the loop)."""
    lines = {finding.line_number}
    if finding.rule_id != "CL001":
        lines.add(finding.end_line_number)
    for line in lines:
        rules = ignores.get(line, set())
        if ALL_RULES in rules or finding.rule_id in rules:
            return True
    return False


def _short(node: ast.AST, limit: int = 80) -> str:
    """Source text of a node, shortened for display."""
    try:
        text = " ".join(ast.unparse(node).split())
    except Exception:  # pragma: no cover - ast.unparse handles every parsed node
        return "?"
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _printable(text: str) -> str:
    """Escape control and other non-printable characters, e.g. an ANSI escape becomes the
    four visible characters backslash, x, 1, b."""
    if text.isprintable():
        return text
    return "".join(c if c.isprintable() else c.encode("unicode_escape").decode("ascii") for c in text)


def _approx_tokens(chars: int) -> str:
    """Characters with a rough token count (about 4 characters per token in English)."""
    return f"{chars:,} characters (about {max(1, round(chars / 4)):,} tokens)"


def _tokens(name: str) -> set[str]:
    """Split a dotted/snake_case/camelCase identifier into lowercase word tokens."""
    out: set[str] = set()
    for part in re.split(r"[._\-]+", name):
        for tok in re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", part):
            out.add(tok.lower())
    return out


def _name_suggests_llm_call(name: str) -> bool:
    """classify_ticket() or ask_llm() suggest an LLM call; get_llm_router(),
    prepare_llm_runtime() or generate_table() don't."""
    if name[:1].isupper():
        return False  # PromptHttpResponse(...), ChatMessage(...): building an object
    words = [w.lower() for w in re.split(r"[._\-]+", name) if w]
    toks = _tokens(name)
    if not toks & LLM_NAME_TOKENS:
        return False
    if words and words[0] in NON_LLM_NAME_PREFIXES:
        return False
    return not toks & NON_LLM_NAME_TOKENS


def _leading_text(node: ast.expr) -> str:
    """The literal text a string expression starts with: "ollama/" in "ollama/" + name."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _leading_text(node.left)
    if isinstance(node, ast.JoinedStr) and node.values and isinstance(node.values[0], ast.Constant):
        return str(node.values[0].value)
    return ""


def _code_names(nodes: list[ast.AST]):
    """Imported modules, the names and attributes used in the code, and model= strings:
    no comments, docstrings or other strings."""
    for n in nodes:
        if isinstance(n, ast.Import):
            yield from (a.name for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            yield n.module or ""
            yield from (a.name for a in n.names)
        elif isinstance(n, ast.Name):
            yield n.id
        elif isinstance(n, ast.Attribute):
            yield n.attr
        elif isinstance(n, ast.keyword) and n.arg == "model" and isinstance(n.value, ast.Constant) \
                and isinstance(n.value.value, str):
            yield n.value.value  # model="gemini-2.5-flash"


def _is_local_client_call(call: ast.Call) -> bool:
    """A client or chat model built for a local server or a test stub, which has no per-token
    bill: OpenAI(base_url="http://localhost:1234/v1", api_key="lm-studio"),
    ChatOpenAI(base_url=f"http://127.0.0.1:{port}/v1", ...), or any client whose API key is a
    visible placeholder such as "local-only" or "ollama-local-no-key"."""
    key = next((k.value for k in call.keywords if k.arg in CLIENT_KEY_ARGS), None)
    url = next((k.value for k in call.keywords if k.arg in CLIENT_URL_ARGS), None)
    key_text = key.value.strip().lower() if isinstance(key, ast.Constant) and isinstance(key.value, str) else None
    if key_text is not None and (key_text in PLACEHOLDER_KEYS or any(m in key_text for m in PLACEHOLDER_KEY_MARKERS)):
        return True
    return url is not None and any(m in _leading_text(url) for m in LOCAL_HOST_MARKERS)


def _class_body_sets_limit(node: ast.ClassDef, options: "ScanOptions") -> bool:
    """A subclass that sets an output limit itself: `max_tokens: int = 500`, or passes
    max_tokens=... to super().__init__ or anything else in its body."""
    for n in ast.walk(node):
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            if any(_is_output_limit_arg(_full_name(t).rsplit(".", 1)[-1], options) for t in targets if _full_name(t)):
                return True
        elif isinstance(n, ast.keyword) and n.arg and _is_output_limit_arg(n.arg, options):
            return True
    return False


def _is_mcp_package(value: object) -> bool:
    """A string shaped like an MCP server package: @playwright/mcp, mcp-server-git, ..."""
    if not isinstance(value, str) or len(value) > 120 or not _PACKAGE_LIKE.match(value.lower()):
        return False
    v = value.lower()
    return "mcp" in set(re.split(r"[@/._:-]+", v)) or "modelcontextprotocol" in v


def _bin_executable_name(value: str) -> str | None:
    """The command name of an installed executable's path: /app/node_modules/.bin/playwright-mcp
    or C:\\tools\\bin\\playwright-mcp.cmd -> playwright-mcp. None for other paths."""
    path = value.replace("\\", "/")
    head, sep, name = path.rpartition("/")
    if not sep or not re.search(r"(^|/)(node_modules/\.bin|\.bin|bin)$", head):
        return None
    return re.sub(r"\.(cmd|exe|js|mjs|cjs|ps1|sh)$", "", name) or None


def _is_browser_mcp_server(value: str) -> bool:
    """True for strings that name a browser-automation MCP server package or command.

    Python module paths (browser_use.mcp.client), identifiers (browser_use_mcp_errors) and
    tool names (mcp__puppeteer__navigate) are not server references.
    """
    v = value.lower()
    executable = _bin_executable_name(v)
    if executable:
        v = executable  # /app/node_modules/.bin/playwright-mcp -> playwright-mcp
    if len(v) > 120 or "__" in v or not any(c in v for c in "-/@") or not _PACKAGE_LIKE.match(v):
        return False
    if v.endswith(_DATA_FILE_SUFFIXES):
        return False  # npm-playwright-mcp.json: a data file about the server, not the server
    words = set(re.split(r"[@/._-]+", v))
    if "mcp" not in words and "modelcontextprotocol" not in v and "browsermcp" not in v:
        return False
    if any(tok in v for tok in BROWSER_MCP_TOKENS):
        return True
    # A generic "browser" only counts in an explicit server package: @x/...browser, mcp-server-browser.
    return "browser" in words and (v.startswith("@") or "server" in words)


def _is_completion_endpoint(node: ast.Call) -> bool:
    """True if the call is an LLM text-generation endpoint (see COMPLETION_* above)."""
    func = node.func
    kwargs = {k.arg for k in node.keywords if k.arg}
    if isinstance(func, ast.Name):
        return func.id in COMPLETION_FUNCTIONS and bool(kwargs & {"model", "messages"})
    if not isinstance(func, ast.Attribute):
        return False
    parts = _full_name(func).split(".")
    method = parts[-1]
    if method in COMPLETION_FUNCS or method in GEMINI_CHAT_FACTORIES:
        return True
    if len(parts) >= 2 and parts[-2].lower() == "chats" and method in ("create", "acreate"):
        # google-genai client.chats.create(model=...); other "chats" APIs have no model=.
        return "model" in kwargs or any(k.arg is None for k in node.keywords)
    if method in COMPLETION_FUNCTIONS:
        return bool(kwargs & {"model", "messages"})
    if len(parts) < 2 or parts[-2].lower() not in COMPLETION_OBJECTS or method not in COMPLETION_METHODS:
        return False
    if len(parts) >= 3 and parts[-3].lower() in NON_COMPLETION_PARENTS:
        return False
    unpacks_kwargs = any(k.arg is None for k in node.keywords)
    # Positional-only calls need a client in the chain (client.messages.create(req)): a bare
    # `messages.create(payload)` is usually a database collection, not an LLM API.
    return bool(kwargs & LLM_REQUEST_KWARGS) or unpacks_kwargs or (not kwargs and bool(node.args) and len(parts) >= 3)


def _image_only(value: ast.expr) -> bool:
    """config=...(response_modalities=["IMAGE"]): the call generates images, not text."""
    entries = []
    if isinstance(value, ast.Call):
        entries = [k.value for k in value.keywords if k.arg == "response_modalities"]
    elif isinstance(value, ast.Dict):
        entries = [v for k, v in zip(value.keys, value.values)
                   if isinstance(k, ast.Constant) and k.value == "response_modalities"]
    for entry in entries:
        if isinstance(entry, (ast.List, ast.Tuple)) and entry.elts and all(
            isinstance(e, ast.Constant) and isinstance(e.value, str) for e in entry.elts
        ):
            return not any(e.value.upper() == "TEXT" for e in entry.elts)
    return False


def _config_may_set_limit(value: ast.expr) -> bool:
    """For config=/generation_config=: False only for an inline config that visibly has no
    output limit, e.g. GenerateContentConfig(temperature=0) or {"temperature": 0}.
    Image-only configs count as limited: there is no text output to cap."""
    if _image_only(value):
        return True
    if isinstance(value, ast.Call) and _full_name(value.func).rsplit(".", 1)[-1].endswith("Config"):
        return any(k.arg is None or _is_output_limit_arg(k.arg) for k in value.keywords) or bool(value.args)
    if isinstance(value, ast.Dict):
        for key in value.keys:
            if key is None or not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                return True  # **spread or computed key
            if _is_output_limit_arg(key.value):
                return True
        return False
    return True  # a variable or helper call: can't see inside


def _full_name(node: ast.expr) -> str:
    """Reconstruct an attribute chain: client.chat.completions.create."""
    if isinstance(node, ast.Attribute):
        base = _full_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Call):
        return _full_name(node.func)
    return ""


def _base_name(node: ast.expr) -> str:
    while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
        node = node.func if isinstance(node, ast.Call) else node.value
    return node.id if isinstance(node, ast.Name) else ""


def _walk_shallow(node: ast.AST) -> Iterator[ast.AST]:
    """Like ast.walk, but doesn't descend into nested functions, classes or lambdas."""
    stack = list(ast.iter_child_nodes(node))
    while stack:
        child = stack.pop()
        yield child
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            stack.extend(ast.iter_child_nodes(child))


def iter_python_files(target_path: str | Path) -> Iterator[Path]:
    """Yield the Python files CostLint scans for a path.

    An explicitly passed file is always yielded. Directories are walked in sorted order,
    skipping SKIP_DIRS and test files (test_*.py, *_test.py).
    """
    target = Path(target_path)
    if target.is_file():
        if target.suffix == ".py":
            yield target
        return
    if not target.is_dir():
        return
    # On Windows, walk the \\?\ form so folders deeper than 260 characters aren't silently
    # skipped, and give back paths in the form the caller passed.
    long_root = _windows_long_path(target)
    for root, dirs, files in os.walk(long_root or target):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        if long_root:
            rel = os.path.relpath(root, long_root)
            base = target if rel == "." else target / rel
        else:
            base = Path(root)
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            if name.startswith("test_") or name.endswith("_test.py"):
                continue
            yield base / name


# Python 3.10/3.11 build the AST recursively in C with no depth check, so a pathological
# expression (e.g. a 50,000-term string concatenation) overflows the C stack and kills the
# process, which no `except` can catch. Parsing in a thread with a large stack avoids it
# (tested to 1,000,000 terms); 3.12+ raise RecursionError instead, which we catch.
PARSE_STACK_BYTES = 64 * 1024 * 1024
# Below this size a file can't nest deeply enough to overflow the default stack.
PARSE_IN_THREAD_ABOVE = 50_000


def _parse(source_code: str) -> ast.Module:
    def parse() -> ast.Module:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # SyntaxWarnings about the scanned code
            return ast.parse(source_code)

    if len(source_code) < PARSE_IN_THREAD_ABOVE:
        return parse()
    result: dict = {}

    def run() -> None:
        try:
            result["tree"] = parse()
        except Exception as e:  # re-raised in the caller's thread (RecursionError and MemoryError are Exceptions)
            result["error"] = e

    try:
        previous = threading.stack_size(PARSE_STACK_BYTES)
    except (ValueError, RuntimeError):  # platform refuses the size: parse inline
        return parse()
    try:
        worker = threading.Thread(target=run, name="costlint-parse", daemon=True)
        worker.start()
    finally:
        threading.stack_size(previous)
    worker.join()
    if "error" in result:
        raise result["error"]
    return result["tree"]


def scan_source(
    source_code: str, file_path: str = "<input>", options: ScanOptions | None = None
) -> list[Finding]:
    """Scan Python source code for cost leaks. Returns [] for code that doesn't parse.

    Findings silenced with a `# costlint: ignore` comment are left out.
    """
    return scan_source_counted(source_code, file_path, options)[0]


def scan_source_counted(
    source_code: str, file_path: str = "<input>", options: ScanOptions | None = None
) -> tuple[list[Finding], int]:
    """Like scan_source, but also returns how many findings `# costlint: ignore` silenced."""
    result = scan_file_source(source_code, file_path, options)
    return result.findings, result.ignored


@dataclass
class FileScan:
    """The result of scanning one file's source."""

    findings: list[Finding]
    ignored: int = 0  # findings silenced by `# costlint: ignore`
    skipped: str = ""  # why the file couldn't be checked; "" when it was


NUL_BYTES_REASON = "contains NUL bytes, so it isn't Python source"


def _syntax_error_text(error: SyntaxError) -> str:
    where = f"line {error.lineno}: " if error.lineno else ""
    return f"syntax error ({where}{error.msg})"


def scan_file_source(
    source_code: str, file_path: str = "<input>", options: ScanOptions | None = None
) -> FileScan:
    """Scan source code, and say why when it can't be checked (`skipped`), so that a
    file CostLint couldn't parse isn't mistaken for one without findings."""
    # A UTF-8 byte-order mark (added by some Windows editors) is not valid Python source
    # text once decoded; without this, such files would silently produce no findings.
    source_code = source_code.removeprefix("\ufeff")
    try:
        tree = _parse(source_code)
    except SyntaxError as e:
        if "null bytes" in str(e.msg):  # Python 3.12+; older versions raise ValueError
            return FileScan([], skipped=NUL_BYTES_REASON)
        return FileScan([], skipped=_syntax_error_text(e))
    except ValueError:
        return FileScan([], skipped=NUL_BYTES_REASON)
    except (RecursionError, MemoryError):
        return FileScan([], skipped="nested too deeply to parse")

    try:
        scanner = _CostLeakScanner(source_code, file_path, tree, options or DEFAULT_OPTIONS)
        scanner.visit(tree)
    except RecursionError:
        # Nesting too deep for the rule helpers: skip the file rather than crash.
        return FileScan([], skipped="nested too deeply to analyze")
    findings = sorted(scanner.findings, key=lambda f: (f.line_number, f.rule_id))
    ignores = _ignore_comments(source_code)
    kept = [f for f in findings if not _is_ignored(f, ignores)]
    return FileScan(kept, ignored=len(findings) - len(kept))


def _windows_long_path(path: str | Path) -> str | None:
    r"""The \\?\ form of a local path on Windows, which opens paths of 260 or more characters
    even when long paths aren't enabled for the system (the default). None elsewhere, and for
    UNC or already-prefixed paths."""
    if os.name != "nt":
        return None
    full = os.path.abspath(path)
    if full.startswith("\\\\"):
        return None
    return "\\\\?\\" + full


def read_source(path: Path) -> str:
    """A Python file's text, also for a long path on Windows (see _windows_long_path)."""
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        long_path = _windows_long_path(path)
        if long_path is None:
            raise
        try:
            return Path(long_path).read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            pass
        raise


def scan_path(target_path: str, options: ScanOptions | None = None) -> list[Finding]:
    """Scan a file or directory tree (see iter_python_files for what is included)."""
    findings: list[Finding] = []
    for file_path in iter_python_files(target_path):
        try:
            source_code = read_source(file_path)
        except OSError:
            continue  # unreadable file; keep scanning the rest
        findings.extend(scan_source(source_code, str(file_path), options))
    return findings


def _catches(handler: ast.ExceptHandler, name: str) -> bool:
    """True if `except` names the exception, alone or in a tuple."""
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(t is not None and _full_name(t).rsplit(".", 1)[-1] == name for t in types)


def _is_absence_check(test: ast.expr) -> bool:
    """`x is None`, `not x`, `not any(...)`, `not a or not b`: true only until something is
    set up. Not `user.is_admin and not debug`, where `not` is one condition among others."""
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
        return True
    if (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Is)
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value is None):
        return True
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return all(_is_absence_check(v) for v in test.values)
    return False


def _built_once_nodes(nodes: list[ast.AST]) -> set[int]:
    """Ids of nodes that build a prompt once per conversation rather than on every call:
    - inside `if messages is None:` / `if not has_system:` (set up only when missing);
    - a statement assigning a name that a later loop in the same function uses
      (`system_prompt = f"..."; while True: ... ask(system_prompt, ...)`)."""
    found: set[int] = set()
    for node in nodes:
        if isinstance(node, ast.If) and _is_absence_check(node.test):
            for stmt in node.body:
                found.update(id(n) for n in ast.walk(stmt))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            for i, stmt in enumerate(body):
                if not (isinstance(stmt, (ast.Assign, ast.AnnAssign))):
                    continue
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
                names = {t.id for t in targets if isinstance(t, ast.Name)}
                for later in body[i + 1:]:
                    if isinstance(later, (ast.For, ast.AsyncFor, ast.While)) and any(
                        isinstance(n, ast.Name) and n.id in names and isinstance(n.ctx, ast.Load)
                        for n in ast.walk(later)
                    ):
                        found.update(id(n) for n in ast.walk(stmt))
                        break
    return found


class _CostLeakScanner(ast.NodeVisitor):
    """AST visitor implementing the 5 cost leak detection rules."""

    def __init__(self, source_code: str, file_path: str, tree: ast.Module, options: ScanOptions = DEFAULT_OPTIONS):
        self.options = options
        self.flagship_patterns = FLAGSHIP_MODEL_PATTERNS + [
            re.compile(re.escape(m.lower())) for m in options.flagship_models if m.strip()
        ]
        self.file_path = file_path
        self.findings: list[Finding] = []
        self.lines = source_code.splitlines()
        self.current_function: str | None = None
        self._cl005_reported = False
        # Every node of the file, walked once and reused by the passes below (same order as
        # ast.walk). Walking the tree once per pass made large repos noticeably slower.
        nodes = list(ast.walk(tree))
        self._nodes = nodes
        self._strict_llm_funcs: set[str] | None = None
        self._lc_vars: set[str] | None = None
        self._chat_vars: set[str] | None = None
        self._queue_vars: set[str] | None = None
        self._defined_functions = {n.name for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        # String constants assigned in the function being visited (model = "gpt-5.5").
        self._local_strings: dict[str, str] = {}
        self._local_exprs: dict[str, ast.expr] = {}  # name -> value, for names assigned once
        self._splat_dicts: dict[str, ast.Dict] = {}  # see _visit_function
        self._resolving: set[str] = set()
        # Message dicts that visibly don't start the prompt: appended to a list, inserted at a
        # later index, a later element of a list literal, or returned by a helper to be placed
        # by its caller.
        self._built_once = _built_once_nodes(nodes)
        self._late_messages: set[int] = set()
        for n in nodes:
            if isinstance(n, ast.List):
                self._late_messages.update(id(e) for e in n.elts[1:] if isinstance(e, ast.Dict))
            elif isinstance(n, ast.Return) and isinstance(n.value, ast.Dict):
                self._late_messages.add(id(n.value))
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.args:
                if n.func.attr == "append" and isinstance(n.args[0], ast.Dict):
                    self._late_messages.add(id(n.args[0]))
                elif (n.func.attr == "insert" and len(n.args) == 2 and isinstance(n.args[1], ast.Dict)
                      and not (isinstance(n.args[0], ast.Constant) and n.args[0].value == 0)):
                    self._late_messages.add(id(n.args[1]))

        # Module-level string constants, used to resolve model names and prompt lengths.
        self.variable_values: dict[str, str] = {}
        for stmt in tree.body:
            if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Constant) \
                    and isinstance(stmt.value.value, str):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        self.variable_values[target.id] = stmt.value.value

        # String statements (docstrings, string "comments") are ignored by CL005.
        self._docstring_ids = {
            id(n.value) for n in nodes
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)
            and isinstance(n.value.value, str)
        }
        # Catalogs of MCP servers (security scanners, registries) name browser servers without
        # running them: a dict key, or one entry in a list of several MCP packages. A launch
        # config names one package in its args: ["-y", "@playwright/mcp@latest", "--headless"].
        self._catalog_ids: set[int] = set()
        # Loops inside `try: ... except StopIteration:`: they read an iterator to its end.
        self._ends_at_stop_iteration: set[int] = set()
        for n in nodes:
            if isinstance(n, ast.Try) and any(_catches(h, "StopIteration") for h in n.handlers):
                for stmt in n.body:
                    self._ends_at_stop_iteration.update(
                        id(x) for x in ast.walk(stmt) if isinstance(x, (ast.While, ast.For, ast.AsyncFor))
                    )
        #   while True:
        #       try: chunk = next(iterator)
        #       except StopIteration: break
        for n in nodes:
            if isinstance(n, (ast.While, ast.For, ast.AsyncFor)):
                for stmt in n.body:
                    if isinstance(stmt, ast.Try) and any(
                        _catches(h, "StopIteration") and self._has_exit(h.body) for h in stmt.handlers
                    ):
                        self._ends_at_stop_iteration.add(id(n))
        for n in nodes:
            if isinstance(n, ast.Dict):
                self._catalog_ids.update(id(k) for k in n.keys if isinstance(k, ast.Constant))
            elif isinstance(n, (ast.List, ast.Tuple, ast.Set)):
                packages = [e for e in n.elts if isinstance(e, ast.Constant) and _is_mcp_package(e.value)]
                if len(packages) >= 3:
                    self._catalog_ids.update(id(e) for e in packages)

        # Names bound to test doubles: `self.api = DummyAPI()`, `client = MockClient()`.
        self.mock_names: set[str] = set()
        # Names bound to clients for a local server or a stub: `client = OpenAI(base_url=
        # "http://localhost:1234/v1", api_key="lm-studio")`, `with OpenAI(...) as client:`.
        self.local_clients: set[str] = set()
        for n in nodes:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                targets = [t for t in n.targets if isinstance(t, (ast.Name, ast.Attribute))]
                if _tokens(_full_name(n.value.func).rsplit(".", 1)[-1]) & MOCK_TOKENS:
                    self.mock_names.update(_full_name(t) for t in targets)
                if _is_local_client_call(n.value):
                    self.local_clients.update(_full_name(t) for t in targets)
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for item in n.items:
                    if isinstance(item.context_expr, ast.Call) and _is_local_client_call(item.context_expr) \
                            and isinstance(item.optional_vars, (ast.Name, ast.Attribute)):
                        self.local_clients.add(_full_name(item.optional_vars))
        # A client that wraps a local one is local too: HeadroomClient(original_client=original).
        wrappers = [n for n in nodes if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)]
        changed = bool(self.local_clients)
        while changed:
            changed = False
            for n in wrappers:
                args = [*n.value.args, *(k.value for k in n.value.keywords)]
                if any(isinstance(a, (ast.Name, ast.Attribute)) and _full_name(a) in self.local_clients for a in args):
                    for t in n.targets:
                        if isinstance(t, (ast.Name, ast.Attribute)) and _full_name(t) not in self.local_clients:
                            self.local_clients.add(_full_name(t))
                            changed = True
        self.uses_g4f = bool(G4F_IMPORT.search(source_code))
        self.uses_google_sdk = any(GOOGLE_SDK_HINT.search(name) for name in _code_names(nodes))

        # Functions in this module that (transitively) make an LLM call, so that a loop
        # calling e.g. `classify_ticket()` is recognised as an LLM loop.
        self.local_llm_functions: set[str] = set()
        funcs = [n for n in nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        # Calls made directly in each function, computed once (the fixpoints below re-check
        # functions several times; generated files can have thousands of them).
        func_calls = {id(f): [n for n in _walk_shallow(f) if isinstance(n, ast.Call)] for f in funcs}
        changed = True
        while changed:
            changed = False
            for func in funcs:
                if func.name not in self.local_llm_functions and any(
                    self._is_llm_call(n) for n in func_calls[id(func)]
                ):
                    self.local_llm_functions.add(func.name)
                    changed = True

        # start_chat() is only a Gemini chat factory in files that use Gemini/Vertex, and its
        # limit can also be passed per message: chat.send_message(..., generation_config=...).
        self.uses_gemini_sdk = bool(re.search(r"generativeai|vertexai|GenerativeModel", source_code))
        self.send_message_configured = any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr.startswith("send_message")
            and any(k.arg in ("generation_config", "config") or k.arg is None for k in n.keywords)
            for n in nodes
        )

        # Gemini's legacy SDK sets the output limit on the model object:
        # genai.GenerativeModel(name, generation_config={"max_output_tokens": ...}).
        self.model_level_output_limit = any(
            isinstance(n, ast.Call) and _full_name(n.func).endswith("GenerativeModel")
            and any(k.arg in ("generation_config", "config") or k.arg is None for k in n.keywords)
            for n in nodes
        )

        # LangChain chat model classes imported in this file: local name -> class name, and
        # module aliases (`import langchain_openai as lo` -> lo.ChatOpenAI(...)).
        self.langchain_names: dict[str, str] = {}
        self.langchain_subclasses: set[str] = set()
        self.langchain_modules: set[str] = set()
        for n in nodes:
            if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("langchain"):
                for alias in n.names:
                    if alias.name in LANGCHAIN_TRACKED_CLASSES:
                        self.langchain_names[alias.asname or alias.name] = alias.name
            elif isinstance(n, ast.Import):
                for alias in n.names:
                    if alias.name.startswith("langchain"):
                        self.langchain_modules.add(alias.asname or alias.name)
        # Subclasses defined in this file (`class MyChat(ChatOpenAI): ...`) build the same model,
        # unless the class body sets an output limit itself.
        for n in nodes:
            if isinstance(n, ast.ClassDef) and not _class_body_sets_limit(n, options):
                for base in n.bases:
                    parent = self._langchain_base(base)
                    if parent and parent != LANGCHAIN_INIT_CHAT_MODEL:
                        if self.langchain_names.setdefault(n.name, parent) == parent:
                            self.langchain_subclasses.add(n.name)
        # An output limit attached after construction: llm.bind(max_tokens=...) or
        # llm.invoke(..., max_tokens=...). Rare, but then the model isn't uncapped.
        self.langchain_limit_elsewhere = bool(self.langchain_names or self.langchain_modules) and any(
            isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr in LANGCHAIN_LIMIT_METHODS
            and any((k.arg is None and n.func.attr == "bind") or (k.arg and _is_output_limit_arg(k.arg, options))
                    for k in n.keywords)
            for n in nodes
        )

        # Models built and then replaced before use, e.g. a provider switch left in place:
        #   model = ChatOpenAI(model="gpt-4o")
        #   model = ChatAnthropic(model="claude-sonnet-5")
        self.overwritten_calls: set[int] = set()
        if self.langchain_names or self.langchain_modules:
            for n in nodes:
                body = getattr(n, "body", None)
                if not isinstance(body, list):
                    continue
                for stmt, nxt in zip(body, body[1:]):
                    if isinstance(stmt, ast.Assign) and isinstance(stmt.value, ast.Call) \
                            and len(stmt.targets) == 1 and isinstance(nxt, ast.Assign) and len(nxt.targets) == 1:
                        name = _full_name(stmt.targets[0])
                        if name and name == _full_name(nxt.targets[0]) and not any(
                            _full_name(x) == name for x in ast.walk(nxt.value)
                            if isinstance(x, (ast.Name, ast.Attribute))
                        ):
                            self.overwritten_calls.add(id(stmt.value))

        # Functions that (transitively) block on user input, e.g. a setup wizard calling input().
        self.local_input_functions: set[str] = set()
        changed = True
        while changed:
            changed = False
            for func in funcs:
                if func.name not in self.local_input_functions and any(
                    self._waits_for_input(n) for n in func_calls[id(func)]
                ):
                    self.local_input_functions.add(func.name)
                    changed = True

    # ------------------------------------------------------------------ visitors

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        old_func, old_strings = self.current_function, self._local_strings
        self.current_function = node.name
        self._local_strings = {
            target.id: n.value.value
            for n in _walk_shallow(node)
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
            for target in n.targets if isinstance(target, ast.Name)
        }
        old_exprs = self._local_exprs
        assigned: dict[str, list[ast.expr]] = {}
        for n in _walk_shallow(node):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                assigned.setdefault(n.targets[0].id, []).append(n.value)
        # Only names assigned once: a reassigned name could hold either value.
        self._local_exprs = {name: values[0] for name, values in assigned.items() if len(values) == 1}
        # Request dicts built here and used only once, by `**name`: their keys are all visible.
        old_dicts = self._splat_dicts
        candidates = {
            name: value for name, value in self._local_exprs.items()
            if isinstance(value, ast.Dict) and None not in value.keys
            and all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in value.keys)
        }
        if candidates:  # most functions build no dict: skip the walk
            loads: dict[str, int] = {}
            for n in ast.walk(node):
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id in candidates:
                    loads[n.id] = loads.get(n.id, 0) + 1
            candidates = {name: value for name, value in candidates.items() if loads.get(name) == 1}
        self._splat_dicts = candidates
        self._check_flagship_model_in_function(node)
        self.generic_visit(node)
        self.current_function, self._local_strings = old_func, old_strings
        self._local_exprs, self._splat_dicts = old_exprs, old_dicts

    def _model_fact(self, node: ast.Call) -> str:
        """The model a call uses, as far as this file shows it, including a model= key in a
        request dict passed as **params (see _splat_dicts)."""
        pairs = []
        for keyword in node.keywords:
            if keyword.arg is not None:
                pairs.append((keyword.arg, keyword.value))
            elif isinstance(keyword.value, ast.Name) and keyword.value.id in self._splat_dicts:
                splat = self._splat_dicts[keyword.value.id]
                pairs.extend((k.value, v) for k, v in zip(splat.keys, splat.values))
        for arg, value in pairs:
            if arg not in ("model", "model_name", "model_id"):
                continue
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
            if isinstance(value, ast.Name):
                known = self._local_strings.get(value.id) or self.variable_values.get(value.id)
                if known:
                    return known
            return f"set by `{_short(value, 50)}` (value not in this file)"
        return "not set in this call"

    def visit_While(self, node: ast.While) -> None:
        self._check_unbounded_loop(node)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        self._check_unbounded_loop(node)
        self.generic_visit(node)

    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
        self._check_unbounded_loop(node)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if keyword.arg in SYSTEM_KWARGS:
                self._check_prompt_prefix(
                    keyword.value, node,
                    f"System prompt ({keyword.arg}= argument) has dynamic content in its first "
                    f"{PREFIX_WINDOW} characters, so the prompt cache prefix changes on every call.",
                )

        if self._is_llm_completion_call(node) and not self._has_max_tokens_kwarg(node) \
                and not self._capped_by_model_config(node) and not self._limit_may_come_from_elsewhere(node):
            self._add(
                "CL003", "Missing Output Token Limit", "medium", node,
                explanation=(
                    "LLM call has no output token limit, so the length (and cost) of every reply "
                    "is decided by the model, up to its maximum."
                ),
                fix=self._output_limit_fix(node),
                facts={
                    "Call": self._call_fact(node),
                    "Model": self._model_fact(node),
                    "Output limit": "none",
                },
            )
        else:
            chat_model = self._uncapped_langchain_model(node)
            if chat_model:
                called = _full_name(node.func).rsplit(".", 1)[-1] or chat_model
                label = (f"{called} (a subclass of {chat_model})" if called in self.langchain_subclasses
                         else chat_model)
                self._add(
                    "CL003", "Missing Output Token Limit", "medium", node,
                    explanation=(
                        f"LangChain chat model {label} is created without an output limit, so every "
                        "reply it generates (invoke, stream, chains, agents) is as long as the model decides."
                    ),
                    fix=(
                        f"Pass an output limit when creating it: `{called}(..., "
                        + ("max_output_tokens" if chat_model in LANGCHAIN_GOOGLE_CHAT_MODELS else "max_tokens")
                        + "=...)`."
                    ),
                    facts={
                        "Call": f"{_full_name(node.func)}() (LangChain)",
                        "Model": self._langchain_model_fact(node),
                        "Output limit": "none",
                    },
                    # New detection: not yet measured in a blind review.
                    confidence="medium",
                )
        self.generic_visit(node)

    def _langchain_class(self, node: ast.Call) -> str | None:
        """The LangChain class (or init_chat_model) this call constructs, if any."""
        return self._langchain_base(node.func)

    def _langchain_base(self, func: ast.expr) -> str | None:
        """The tracked LangChain class (or init_chat_model) a name or attribute refers to."""
        if isinstance(func, ast.Name):
            return self.langchain_names.get(func.id)
        if isinstance(func, ast.Attribute) and _base_name(func) in self.langchain_modules:
            if func.attr in LANGCHAIN_TRACKED_CLASSES:
                return func.attr
        return None

    def _uncapped_langchain_model(self, node: ast.Call) -> str | None:
        """Class name of a LangChain chat model built here with no output limit, else None."""
        cls = self._langchain_class(node)
        if cls is None or self.langchain_limit_elsewhere or id(node) in self.overwritten_calls:
            return None
        for keyword in node.keywords:
            if keyword.arg is None:
                return None  # **kwargs may carry the limit
            if _is_output_limit_arg(keyword.arg, self.options):
                return None
            if keyword.arg in ("model_kwargs", "generation_config", "config") and _config_may_set_limit(keyword.value):
                return None
        if _is_local_client_call(node):
            return None  # a local server (vLLM, LM Studio, Ollama's OpenAI API) or a stub: no token bill
        if cls == LANGCHAIN_BEDROCK:
            # Only Amazon Nova models, which ChatBedrock sends through the Converse API uncapped.
            model = next((k.value for k in node.keywords if k.arg in ("model_id", "model")), None)
            if not (isinstance(model, ast.Constant) and isinstance(model.value, str)
                    and any(m in model.value.lower() for m in BEDROCK_CONVERSE_MODEL_MARKERS)):
                return None
        if cls == LANGCHAIN_INIT_CHAT_MODEL:
            # Only judged when the provider is visible and isn't capped by default.
            provider = self._init_chat_model_provider(node)
            if provider is None or (any(p in provider for p in LANGCHAIN_EXEMPT_PROVIDERS)
                                    and not any(p in provider for p in LANGCHAIN_UNCAPPED_PROVIDERS)):
                return None
            if any(k.arg == "configurable_fields" for k in node.keywords):
                return None
        return cls

    def _init_chat_model_provider(self, node: ast.Call) -> str | None:
        """'openai:gpt-5.5' or model_provider="openai" -> the provider/model text, lowercased."""
        texts = []
        model = node.args[0] if node.args else next((k.value for k in node.keywords if k.arg == "model"), None)
        provider = next((k.value for k in node.keywords if k.arg == "model_provider"), None)
        for value in (provider, model):
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                texts.append(value.value.lower())
            elif isinstance(value, ast.Name):
                known = self._local_strings.get(value.id) or self.variable_values.get(value.id)
                if known:
                    texts.append(known.lower())
        if provider is not None and not texts:
            return None  # provider set by a variable we can't read
        if not texts:
            return None
        text = " ".join(texts)
        # Without an explicit provider, LangChain infers it from the model name.
        known_prefixes = ("gpt", "o1", "o3", "o4", "openai", "gemini", "google", "mistral", "deepseek",
                          "grok", "xai", "groq", "together", "fireworks", "perplexity", "azure", "vertex",
                          *LANGCHAIN_EXEMPT_PROVIDERS)
        return text if any(p in text for p in known_prefixes) else None

    def _langchain_model_fact(self, node: ast.Call) -> str:
        fact = self._model_fact(node)
        if fact == "not set in this call" and node.args:
            value = node.args[0]
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return value.value
        return fact

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._check_system_assignment(target.id, node.value, node)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name) and node.value is not None:
            self._check_system_assignment(node.target.id, node.value, node)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        entries = {
            k.value: v for k, v in zip(node.keys, node.values)
            if isinstance(k, ast.Constant) and isinstance(k.value, str)
        }
        role = entries.get("role")
        content = entries.get("content")
        # A system message appended later or returned by a helper may come after the cached part.
        if (isinstance(role, ast.Constant) and role.value in ("system", "developer") and content is not None
                and id(node) not in self._late_messages):
            self._check_prompt_prefix(
                content, node,
                f"System message has dynamic content in its first {PREFIX_WINDOW} characters, "
                "so the prompt cache prefix changes on every call.",
            )
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> None:
        """CL005: browser-automation MCP server referenced in config/launch code."""
        value = node.value
        if not isinstance(value, str) or id(node) in self._docstring_ids or id(node) in self._catalog_ids:
            return
        # One finding per file: a server is usually referenced in several places.
        if not self._cl005_reported and _is_browser_mcp_server(value):
            self._cl005_reported = True
            self._add(
                "CL005", "Stateful Browser MCP Server", "low", node,
                facts={"Server": value},
                explanation=(
                    f"Browser-automation MCP server '{value}' is configured. Browser MCP servers "
                    "such as Playwright MCP include a page snapshot in their responses by default, "
                    "billed as input tokens at each step; if the agent only reads pages, a plain "
                    "HTTP fetch returns the page text without a browser."
                ),
                fix="If pages are only read (no clicks/forms/JS), use an HTTP fetch tool (httpx/urllib) instead.",
            )

    # ------------------------------------------------------------------ CL001

    def _check_unbounded_loop(self, node: ast.While | ast.For | ast.AsyncFor) -> None:
        if self._has_turn_guard(node) or self._has_counter_guard(node):
            return  # a turn, attempt or time limit
        if isinstance(node, ast.While) and any(
            isinstance(n, (ast.Name, ast.Attribute)) and _tokens(_full_name(n).rsplit(".", 1)[-1]) & BUDGET_TOKENS
            for n in ast.walk(node.test)
        ):
            return  # while self.remaining: / while budget_left: a budget that runs down
        if id(node) in self._ends_at_stop_iteration:
            return  # reads an iterator until StopIteration ends it: bounded by the stream
        if not isinstance(node, ast.While) and not self._loop_runs_forever(node):
            return  # for x in items / range(n): bounded
        calls = [n for n in _walk_shallow(node) if isinstance(n, ast.Call)]
        llm_calls = [n for n in calls if self._is_loop_llm_call(n)]
        if not llm_calls:
            return
        if self._helper_runs_out(node, llm_calls):
            return  # `nxt = next_mode(mode)` ... `if nxt is None: break`: a helper decides when to stop
        if any(self._waits_for_input(n) for n in calls):
            return  # paced by a human or a work queue, not a runaway agent loop
        if isinstance(node, ast.While) and any(
            isinstance(n, (ast.Name, ast.Attribute)) and "interruptions" in _tokens(_full_name(n).rsplit(".", 1)[-1])
            for n in ast.walk(node.test)
        ):
            return  # while result.interruptions: each pass waits for a person to approve a tool call
        runs_forever = self._loop_runs_forever(node)
        retry_loop = runs_forever and self._retries_until_success(node.body)
        if not retry_loop and self._sleeps_every_pass(node.body):
            return  # a scheduled job or monitor (work, then sleep), paced by the clock
        if runs_forever and not self._has_exit(node.body):
            explanation = (
                "Loop that calls an LLM has no exit and no turn limit, so it can run (and bill) "
                "indefinitely."
            )
            exit_fact = "none"
        elif runs_forever and self._retries_on_error(node.body):
            explanation = (
                "Loop retries the LLM call on errors with no attempt limit: if the call keeps "
                "failing (invalid output, timeouts, outages) it is retried forever, billing every attempt."
            )
            exit_fact = "only when the call succeeds; errors go round the loop again"
        elif runs_forever and self._retries_on_bad_reply(node, llm_calls):
            explanation = (
                "Loop calls the LLM again whenever its reply fails a check, with no attempt limit: a "
                "model that keeps giving an invalid answer is called forever, billing every attempt."
            )
            exit_fact = "only when the reply passes the check"
        elif self._feeds_back(node, llm_calls, self._names_read_by_local_llm_functions(llm_calls)):
            explanation = (
                "Agent loop with no turn limit: the model's answer (or tool results) is fed back and "
                "the LLM is called again until the model itself decides to stop. A model that keeps "
                "asking for tools keeps the loop going, and every turn re-sends the growing "
                "conversation, so each turn costs more than the last."
            )
            exit_fact = "only when the model stops asking for more (its own decision)"
        else:
            return
        llm_call = llm_calls[0]
        if isinstance(node, ast.While):
            header = f"while {_short(node.test, 60)}"
        else:
            header = f"for {_short(node.target, 30)} in {_short(node.iter, 50)}"
        self._add(
            "CL001", "Unbounded Agent / Tool Retry Loop", "high", node,
            explanation=explanation,
            fix="Add a turn limit: count the turns (e.g. `for turn in range(MAX_TURNS):`) and stop, "
                "or raise, when the limit is reached.",
            facts={
                "Loop": header,
                "LLM call in loop": f"{_full_name(llm_call.func)}() at line {llm_call.lineno}",
                "Exit": exit_fact,
                "Turn/retry limit": "none",
            },
        )

    def _is_loop_llm_call(self, node: ast.Call) -> bool:
        """An LLM call for CL001: a real SDK endpoint (as for CL003), a function in this file that
        makes one, a LangChain chat model's invoke(), or a function from elsewhere whose name says
        it calls an LLM (ask_llm(), gpt_call()). Method names alone (x.run(), x.generate()) don't
        count: in blind reviews they named non-LLM calls more often than LLM ones."""
        if self._is_llm_completion_call(node) or self._is_extra_llm_call(node):
            return True
        func = node.func
        local = self._local_strict_llm_functions()
        if isinstance(func, ast.Name):
            if func.id in local:
                return True
            return func.id not in self._defined_functions and func.id.lower() not in UTILITY_FUNCS \
                and _name_suggests_llm_call(func.id)
        if isinstance(func, ast.Attribute):
            if isinstance(func.value, ast.Name) and func.value.id in ("self", "cls") and func.attr in local:
                return True
            kwargs = {k.arg for k in node.keywords if k.arg}
            if func.attr in ("run", "run_sync", "run_streamed") and (
                "agent" in kwargs and kwargs & {"messages", "input"}  # OpenAI Swarm: client.run(agent=, messages=)
                or _full_name(func.value).rsplit(".", 1)[-1] == "Runner"  # OpenAI Agents SDK: Runner.run(agent, input)
            ):
                return True
            if func.attr.startswith("send_message") and _full_name(func.value) in self._chat_session_vars():
                return True  # chat = client.chats.create(...) / model.start_chat(); chat.send_message(...)
            if func.attr in LANGCHAIN_CALL_METHODS:
                owner = _full_name(func.value)
                return owner in self._langchain_model_vars() or bool(_tokens(owner.rsplit(".", 1)[-1]) & {"llm", "llms"})
        return False

    def _names_read_by_local_llm_functions(self, llm_calls: list[ast.Call]) -> set[str]:
        """Module-level or self.* names read inside the local functions these calls go to, e.g.
        `single_chat_completion()` sending the global `conversation_history`."""
        local = self._local_strict_llm_functions()
        called = set()
        for c in llm_calls:
            f = c.func
            if isinstance(f, ast.Name) and f.id in local:
                called.add(f.id)
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
                    and f.value.id in ("self", "cls") and f.attr in local:
                called.add(f.attr)
        names: set[str] = set()
        for n in self._nodes:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in called:
                params = {a.arg for a in [*n.args.posonlyargs, *n.args.args, *n.args.kwonlyargs]}
                assigned = {_full_name(t) for x in ast.walk(n) if isinstance(x, ast.Assign) for t in x.targets}
                for x in ast.walk(n):
                    if isinstance(x, ast.Attribute) and isinstance(x.value, ast.Name) and x.value.id == "self":
                        names.add(_full_name(x))
                    elif isinstance(x, ast.Name) and x.id not in params and x.id not in assigned:
                        names.add(x.id)
        return names

    def _is_extra_llm_call(self, node: ast.Call) -> bool:
        return bool(self.options.llm_calls) and self.options.is_extra_llm_call(_full_name(node.func))

    def _local_strict_llm_functions(self) -> set[str]:
        """Functions in this file that (transitively) make a real SDK LLM call."""
        if self._strict_llm_funcs is None:
            funcs = [n for n in self._nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            calls = {id(f): [n for n in _walk_shallow(f) if isinstance(n, ast.Call)] for f in funcs}
            names: set[str] = set()
            changed = True
            while changed:
                changed = False
                for f in funcs:
                    if f.name in names:
                        continue
                    for c in calls[id(f)]:
                        func = c.func
                        local = (isinstance(func, ast.Name) and func.id in names) or (
                            isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                            and func.value.id in ("self", "cls") and func.attr in names)
                        if local or self._is_llm_completion_call(c) or self._is_extra_llm_call(c):
                            names.add(f.name)
                            changed = True
                            break
            self._strict_llm_funcs = names
        return self._strict_llm_funcs

    def _chat_session_vars(self) -> set[str]:
        """Names bound to a Gemini chat session: `chat = client.chats.create(...)`, `model.start_chat()`."""
        if self._chat_vars is None:
            self._chat_vars = set()
            for n in self._nodes:
                if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call):
                    name = _full_name(n.value.func)
                    if name.endswith(("chats.create", "start_chat")):
                        self._chat_vars.update(_full_name(t) for t in n.targets if _full_name(t))
        return self._chat_vars

    def _langchain_model_vars(self) -> set[str]:
        """Names bound to a LangChain chat model in this file: `llm = ChatOpenAI(...)`."""
        if self._lc_vars is None:
            self._lc_vars = set()
            if self.langchain_names or self.langchain_modules:
                for n in self._nodes:
                    if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Call):
                        name = _full_name(n.value.func).rsplit(".", 1)[-1]
                        if name.startswith("Chat") or name == LANGCHAIN_INIT_CHAT_MODEL:
                            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                            self._lc_vars.update(_full_name(t) for t in targets if _full_name(t))
        return self._lc_vars

    @staticmethod
    def _has_counter_guard(node: ast.While | ast.For | ast.AsyncFor) -> bool:
        """A counter changed in the loop and compared in it (`n_try += 1` ... `if n_try == max_try`,
        `while turns < limit`, a countdown), or a clock compared in it (`time.time() > deadline`)."""
        body_nodes = [n for stmt in node.body for n in ast.walk(stmt)]
        counters = set()
        for n in body_nodes:
            if isinstance(n, ast.AugAssign) and isinstance(n.op, (ast.Add, ast.Sub, ast.Mult)):
                counters.add(_full_name(n.target))  # n += 1, budget *= 2
            elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                    and n.func.attr in ("pop", "remove", "popleft"):
                counters.add(_full_name(n.func.value))  # a list the loop shrinks: len(items) > 1
            elif isinstance(n, ast.Delete):
                for t in n.targets:
                    if isinstance(t, ast.Subscript):
                        counters.add(_full_name(t.value))
            elif isinstance(n, ast.Assign):
                # n = n + 1, start = max(end, start + 1): the name itself, stepped by + or -
                stepped = {_full_name(x) for b in ast.walk(n.value)
                           if isinstance(b, ast.BinOp) and isinstance(b.op, (ast.Add, ast.Sub))
                           for x in (b.left, b.right)}
                for t in n.targets:
                    if _full_name(t) and _full_name(t) in stepped:
                        counters.add(_full_name(t))
        counters.discard("")

        def compares_counter(expr: ast.AST) -> bool:
            for cmp in ast.walk(expr):
                if not isinstance(cmp, ast.Compare):
                    continue
                for part in ast.walk(cmp):
                    if isinstance(part, (ast.Name, ast.Attribute)) and _full_name(part) in counters:
                        return True
                    if isinstance(part, ast.Call) and _full_name(part.func) in CLOCK_CALLS:
                        return True
            return False

        # One step back: `allow_tools = turn < MAX` ... `if not allow_tools: return`.
        flags = {_full_name(t) for n in body_nodes if isinstance(n, ast.Assign) and compares_counter(n.value)
                 for t in n.targets if isinstance(t, ast.Name)}
        # Only comparisons that can end the loop: in its condition, or in an `if` that leaves it.
        tests = [node.test] if isinstance(node, ast.While) else []
        tests += [n.test for n in body_nodes if isinstance(n, ast.If) and _CostLeakScanner._has_exit(n.body)]
        if any(isinstance(x, ast.Name) and x.id in flags for t in tests for x in ast.walk(t)):
            return True
        compares = [c for t in tests for c in ast.walk(t) if isinstance(c, ast.Compare)]
        for cmp in compares:
            for part in ast.walk(cmp):
                if isinstance(part, (ast.Name, ast.Attribute)) and _full_name(part) in counters:
                    return True
                if isinstance(part, ast.Call) and _full_name(part.func) in CLOCK_CALLS:
                    return True
        return False

    @staticmethod
    def _feeds_back(node: ast.While | ast.For | ast.AsyncFor, llm_calls: list[ast.Call],
                    extra_read: set[str] | frozenset[str] = frozenset()) -> bool:
        """True if the loop can go round again with new input for the LLM: something the LLM call
        reads (messages, input, contents...) is appended to, extended or reassigned in the loop,
        and the loop doesn't always leave after one pass."""
        if any(_CostLeakScanner._always_exits(stmt) for stmt in node.body) and not any(
            isinstance(n, ast.Continue) for n in _CostLeakScanner._loop_level_nodes(node.body)
        ):
            return False  # every pass ends the loop: it runs once
        read: set[str] = set()
        for call in llm_calls:
            for arg in [*call.args, *(k.value for k in call.keywords)]:
                for n in ast.walk(arg):
                    if isinstance(n, (ast.Name, ast.Attribute)):
                        read.add(_full_name(n))
        read.update(extra_read)
        read.discard("")
        # One step back: `kwargs = dict(model=m, messages=msgs)` ... `create(**kwargs)` reads msgs too.
        for stmt in node.body:
            for n in ast.walk(stmt):
                if isinstance(n, ast.Assign) and any(_full_name(t) in read for t in n.targets):
                    read.update(_full_name(x) for x in ast.walk(n.value) if isinstance(x, (ast.Name, ast.Attribute)))
        read.discard("")
        # Names that hold the model's output in this loop (resp = client...create(...)), and names
        # computed from them (calls = handle_tool_calls(resp)): only these feed the model back.
        outputs = _CostLeakScanner._llm_output_names(node, llm_calls)
        for stmt in node.body:
            for n in ast.walk(stmt):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                        and n.func.attr in ("append", "extend", "insert", "update", "add", "add_message", "add_messages") \
                        and _full_name(n.func.value) in read:
                    return True
                if isinstance(n, ast.AugAssign) and _full_name(n.target) in read:
                    return True
                targets = [x for t in getattr(n, "targets", []) for x in ast.walk(t)
                           if isinstance(x, (ast.Name, ast.Attribute))]
                if isinstance(n, ast.Assign) and any(_full_name(t) in read for t in targets) and any(
                    isinstance(x, (ast.Name, ast.Attribute)) and _full_name(x) in outputs for x in ast.walk(n.value)
                ):
                    if not any(isinstance(x, ast.Call) and any(x is c for c in llm_calls) for x in ast.walk(n.value)):
                        return True
        return False

    @staticmethod
    def _always_exits(stmt: ast.stmt) -> bool:
        """True if every path through this statement leaves the loop (break/return/raise)."""
        if isinstance(stmt, (ast.Break, ast.Return, ast.Raise)):
            return True
        def ends(body: list[ast.stmt]) -> bool:
            return any(_CostLeakScanner._always_exits(s) for s in body)

        if isinstance(stmt, ast.If):
            return ends(stmt.body) and ends(stmt.orelse)
        if isinstance(stmt, ast.Try):
            if ends(stmt.finalbody):
                return True
            return (ends(stmt.body) or ends(stmt.orelse)) and all(ends(h.body) for h in stmt.handlers)
        return False

    def _waits_for_input(self, node: ast.Call) -> bool:
        if any(isinstance(a, ast.Name) and a.id == "input" for a in node.args):
            return True  # loop.run_in_executor(None, input) / asyncio.to_thread(input, prompt)
        if isinstance(node.func, ast.BoolOp) and any(
            isinstance(v, ast.Name) and v.id == "input" for v in node.func.values
        ):
            return True  # (self.reader or input)(prompt)
        name = _full_name(node.func)
        if name in USER_INPUT_CALLS or name.endswith("Prompt.ask"):
            return True
        if name.endswith((".session.prompt", ".session.prompt_async")):
            return True  # self.session = PromptSession(); self.session.prompt(...)
        local = getattr(self, "local_input_functions", set())
        if isinstance(node.func, ast.Name) and node.func.id in local:
            return True
        if isinstance(node.func, ast.Attribute) and node.func.attr in local:
            return True  # self.ask_user() / CONSOLE.ask(): a method in this file that waits for input
        last = name.rsplit(".", 1)[-1]
        if any(hint <= _tokens(last) for hint in USER_INPUT_NAME_HINTS):
            return True
        if not isinstance(node.func, ast.Attribute):
            return False
        if node.func.attr in USER_INPUT_METHODS or node.func.attr in BLOCKING_RECEIVE_METHODS:
            return True
        if node.func.attr == "wait" and not node.args and not node.keywords:
            return True  # await event.wait()
        owner = _full_name(node.func.value)
        if node.func.attr in PACED_METHODS and owner in self._queue_names():
            return True  # audio_q = queue.Queue() ... audio_q.get(timeout=3)
        return node.func.attr in PACED_METHODS and bool(_tokens(owner) & PACED_SOURCE_TOKENS)

    def _queue_names(self) -> set[str]:
        """Names bound to a queue in this file: `q = queue.Queue()`, `self.jobs = asyncio.Queue()`."""
        if self._queue_vars is None:
            self._queue_vars = set()
            for n in self._nodes:
                if isinstance(n, (ast.Assign, ast.AnnAssign)) and isinstance(n.value, ast.Call):
                    if _full_name(n.value.func).rsplit(".", 1)[-1].endswith("Queue"):
                        targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                        self._queue_vars.update(_full_name(t) for t in targets if _full_name(t))
        return self._queue_vars

    @classmethod
    def _retries_on_error(cls, body: list[ast.stmt]) -> bool:
        """True if an exception handler swallows an error and lets the loop go round again,
        skipping the loop's exit: `try: ...; return x` / `except: continue` (or pass)."""
        for node in cls._loop_level_nodes(body):
            if not isinstance(node, ast.Try):
                continue
            body_exits = cls._has_exit(node.body)
            for handler in node.handlers:
                if any(cls._always_exits(s) for s in handler.body) or cls._delegates_retry_count(handler.body):
                    continue
                if cls._catches_only_rate_limits(handler):
                    continue  # a refused (429) request isn't billed: the loop waits, it doesn't spend
                retries = any(isinstance(n, ast.Continue) for n in cls._loop_level_nodes(handler.body))
                if retries or body_exits:
                    return True
        return False

    @classmethod
    def _retries_until_success(cls, body: list[ast.stmt]) -> bool:
        """`try: ...; return x` with a handler that goes round again: a retry loop, whose sleep is
        a backoff."""
        for node in cls._loop_level_nodes(body):
            if isinstance(node, ast.Try) and cls._has_exit(node.body + node.orelse):
                for handler in node.handlers:
                    if not any(cls._always_exits(s) for s in handler.body) \
                            and not cls._delegates_retry_count(handler.body) \
                            and not cls._catches_only_rate_limits(handler):
                        return True
        return False

    @classmethod
    def _retries_on_bad_reply(cls, node: ast.While | ast.For | ast.AsyncFor, llm_calls: list[ast.Call]) -> bool:
        """`reply = llm(...)` ... `if not valid(reply): continue` ... `return reply`: the loop asks
        again until the reply passes a check."""
        if not cls._has_exit(node.body):
            return False
        outputs = cls._llm_output_names(node, llm_calls)
        for n in cls._loop_level_nodes(node.body):
            if isinstance(n, ast.If) and any(isinstance(x, ast.Continue) for x in n.body) and any(
                isinstance(x, (ast.Name, ast.Attribute)) and _full_name(x) in outputs for x in ast.walk(n.test)
            ):
                shrinks = any(isinstance(x, ast.Delete) or (
                    isinstance(x, ast.Call) and isinstance(x.func, ast.Attribute)
                    and x.func.attr in ("pop", "remove", "popleft", "discard"))
                    for stmt in n.body for x in ast.walk(stmt))
                if not shrinks:  # `del params["max_tokens"]; continue` runs out of things to drop
                    return True
        return False

    @classmethod
    def _helper_runs_out(cls, node: ast.While | ast.For | ast.AsyncFor, llm_calls: list[ast.Call]) -> bool:
        """The loop leaves when a value from a (non-LLM) helper call is None:
        `step = self._next(history)` / `if step is None: raise`."""
        llm_ids = {id(c) for c in llm_calls}
        outputs = cls._llm_output_names(node, llm_calls)
        from_helper: set[str] = set()
        for stmt in node.body:
            for n in ast.walk(stmt):
                if isinstance(n, ast.Assign) and isinstance(n.value, (ast.Call, ast.Await)):
                    call = n.value.value if isinstance(n.value, ast.Await) else n.value
                    if not isinstance(call, ast.Call) or id(call) in llm_ids:
                        continue
                    if any(isinstance(x, (ast.Name, ast.Attribute)) and _full_name(x) in outputs
                           for a in [*call.args, *(k.value for k in call.keywords)] for x in ast.walk(a)):
                        continue  # computed from the model's reply: that's the model's own signal
                    for t in n.targets:
                        for x in ast.walk(t):
                            if isinstance(x, ast.Name):
                                from_helper.add(x.id)
        from_helper -= outputs
        from_helper -= {_full_name(n.func.value) for stmt in node.body for n in ast.walk(stmt)
                        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                        and n.func.attr in ("append", "extend", "insert")}
        for stmt in node.body:
            for n in ast.walk(stmt):
                if isinstance(n, ast.If) and cls._has_exit(n.body) and isinstance(n.test, ast.Compare) \
                        and len(n.test.ops) == 1 and isinstance(n.test.ops[0], ast.Is) \
                        and isinstance(n.test.comparators[0], ast.Constant) and n.test.comparators[0].value is None \
                        and isinstance(n.test.left, ast.Name) and n.test.left.id in from_helper:
                    return True
        return False

    @staticmethod
    def _llm_output_names(node: ast.While | ast.For | ast.AsyncFor, llm_calls: list[ast.Call]) -> set[str]:
        """Names holding the model's output in this loop, and names computed from them."""
        llm_ids = {id(c) for c in llm_calls}
        outputs: set[str] = set()
        for _ in range(3):
            for stmt in node.body:
                for n in ast.walk(stmt):
                    if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                        uses = any(id(x) in llm_ids or (isinstance(x, (ast.Name, ast.Attribute))
                                   and _full_name(x) in outputs) for x in ast.walk(n.value))
                        if uses:
                            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                            outputs.update(_full_name(x) for t in targets for x in ast.walk(t)
                                           if isinstance(x, (ast.Name, ast.Attribute)))
        outputs.discard("")
        return outputs

    @staticmethod
    def _catches_only_rate_limits(handler: ast.ExceptHandler) -> bool:
        if handler.type is None:
            return False
        types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        return all(_full_name(t).rsplit(".", 1)[-1] in RATE_LIMIT_ERRORS for t in types)

    @classmethod
    def _sleeps_every_pass(cls, body: list[ast.stmt]) -> bool:
        """True if the loop sleeps outside its error handlers, e.g. `work(); time.sleep(60)`.
        A sleep only in an `except` block is a retry backoff, not a schedule."""
        stack: list[ast.AST] = list(body)
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.ExceptHandler, ast.While, ast.FunctionDef,
                                 ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda, ast.If)):
                continue  # not every pass: handlers, while loops, conditional branches
            # (a `for` over the day's schedule that sleeps between items paces the outer loop too)
            if isinstance(node, ast.Call) and _full_name(node.func).rsplit(".", 1)[-1] == "sleep":
                return True
            stack.extend(ast.iter_child_nodes(node))
        return False

    @staticmethod
    def _delegates_retry_count(body: list[ast.stmt]) -> bool:
        for stmt in body:
            for n in ast.walk(stmt):
                if isinstance(n, ast.Call):
                    last = _full_name(n.func).rsplit(".", 1)[-1]
                    if _tokens(last) & DELEGATED_RETRY_TOKENS:
                        return True
        return False

    @staticmethod
    def _loop_level_nodes(body: list[ast.stmt]) -> Iterator[ast.AST]:
        """Nodes in a loop body, excluding nested loops, functions and classes."""
        stack: list[ast.AST] = list(body)
        while stack:
            node = stack.pop()
            yield node
            if not isinstance(node, (ast.For, ast.AsyncFor, ast.While, ast.FunctionDef,
                                     ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                stack.extend(ast.iter_child_nodes(node))

    def _loop_runs_forever(self, node: ast.While | ast.For | ast.AsyncFor) -> bool:
        """True if the loop's own condition never ends it: while True, `while not done` with
        `done` never updated, for x in itertools.count(), ..."""
        if isinstance(node, ast.While):
            test = node.test
            if isinstance(test, ast.Constant):
                if not test.value:
                    return False  # while False / while 0: never runs
            elif any(isinstance(n, ast.Compare) for n in ast.walk(test)):
                return False  # while attempts < max_turns: bounded by its condition
            elif any(isinstance(n, (ast.Call, ast.NamedExpr, ast.Await)) for n in ast.walk(test)):
                return False  # while queue.get(): / while (chunk := read()): the test can change
            else:
                # while not done: / while self.running: is bounded if the body updates the flag
                test_names = {_full_name(n) for n in ast.walk(test) if isinstance(n, (ast.Name, ast.Attribute))}
                if test_names & (self._assigned_names(node.body) | self._mutated_names(node.body)):
                    return False
                if any(name.startswith("self.") and name[5:] in self._property_names() for name in test_names):
                    return False  # while self.remaining: a property, computed again on every pass
        else:
            if not self._is_infinite_iterator(node.iter):
                return False  # for x in items / range(n): bounded
        return True

    def _property_names(self) -> set[str]:
        """Methods in this file decorated with @property (not @cached_property)."""
        return {n.name for n in self._nodes if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                and any(_full_name(d) == "property" for d in n.decorator_list)}

    @staticmethod
    def _is_infinite_iterator(node: ast.expr) -> bool:
        if not isinstance(node, ast.Call):
            return False
        name = _full_name(node.func)
        if name in ("count", "itertools.count", "cycle", "itertools.cycle", "repeat", "itertools.repeat"):
            return not (name.endswith("repeat") and len(node.args) >= 2)  # repeat(x, n) is bounded
        return name == "iter" and len(node.args) == 2  # iter(callable, sentinel)

    @staticmethod
    def _assigned_names(body: list[ast.stmt]) -> set[str]:
        names: set[str] = set()
        for stmt in body:
            for n in ast.walk(stmt):
                targets: list[ast.expr] = []
                if isinstance(n, ast.Assign):
                    targets = n.targets
                elif isinstance(n, (ast.AugAssign, ast.AnnAssign)):
                    targets = [n.target]
                elif isinstance(n, ast.NamedExpr):
                    targets = [n.target]
                for t in targets:
                    for sub in ast.walk(t):
                        if isinstance(sub, (ast.Name, ast.Attribute)):
                            names.add(_full_name(sub))
        return names

    @staticmethod
    def _mutated_names(body: list[ast.stmt]) -> set[str]:
        """Objects a method is called on in the body (`pending.extend(x)` may change `while not pending`)."""
        return {
            _full_name(n.func.value)
            for stmt in body for n in ast.walk(stmt)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, (ast.Name, ast.Attribute))
        }

    @staticmethod
    def _has_exit(body: list[ast.stmt]) -> bool:
        """True if the loop body can leave the loop: break, return, raise, or sys.exit()."""
        stack: list[tuple[ast.AST, bool]] = [(stmt, False) for stmt in body]
        while stack:
            node, in_nested_loop = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            if isinstance(node, ast.Break) and not in_nested_loop:
                return True
            if isinstance(node, (ast.Return, ast.Raise)):
                return True
            if isinstance(node, ast.Call) and _full_name(node.func) in ("sys.exit", "exit", "quit", "os._exit"):
                return True
            nested = in_nested_loop or isinstance(node, (ast.For, ast.AsyncFor, ast.While))
            stack.extend((child, nested) for child in ast.iter_child_nodes(node))
        return False

    @staticmethod
    def _has_turn_guard(node: ast.AST) -> bool:
        """A comparison against a max_turns-style name on either side, including a settings key
        (`steps > limits["maxSteps"]`)."""
        for child in ast.walk(node):
            if isinstance(child, ast.Compare):
                for operand in [child.left, *child.comparators]:
                    for part in ast.walk(operand):
                        if isinstance(part, (ast.Name, ast.Attribute)):
                            name = _full_name(part)
                        elif isinstance(part, ast.Constant) and isinstance(part.value, str):
                            name = part.value
                        else:
                            continue
                        name = name.lower().replace("_", "")
                        if any(h.replace("_", "") in name for h in TURN_GUARD_HINTS):
                            return True
        return False

    def _is_llm_call(self, node: ast.Call) -> bool:
        func = node.func
        if self.options.llm_calls and self.options.is_extra_llm_call(_full_name(func)):
            return True
        if isinstance(func, ast.Attribute):
            full = _full_name(func)
            if _is_completion_endpoint(node):
                return True
            if func.attr in ALWAYS_LLM_METHODS:
                return True
            if isinstance(func.value, ast.Name) and func.value.id in ("self", "cls")                     and func.attr in self.local_llm_functions:
                return True
            if func.attr.lower() in GENERIC_LLM_METHODS:
                chain_tokens = _tokens(full.rsplit(".", 1)[0]) if "." in full else set()
                if chain_tokens & NON_LLM_TOKENS:
                    return False
                llm_tokens = chain_tokens & LLM_OBJECT_TOKENS
                if llm_tokens == {"client"} and func.attr.lower() in AMBIGUOUS_CLIENT_METHODS:
                    # self._client.send(request) is IPC/HTTP; client.run(agent=..., messages=...)
                    # (OpenAI Swarm) is a model call.
                    kwargs = {k.arg for k in node.keywords if k.arg}
                    return bool(kwargs & (LLM_REQUEST_KWARGS | {"agent"}))
                return bool(llm_tokens)
            return False
        if isinstance(func, ast.Name):
            if _is_completion_endpoint(node) or func.id in self.local_llm_functions:
                return True
            if func.id.lower() in UTILITY_FUNCS:
                return False
            return _name_suggests_llm_call(func.id)
        return False

    # ------------------------------------------------------------------ CL002

    def _check_system_assignment(self, name: str, value: ast.expr, node: ast.AST) -> None:
        toks = _tokens(name)
        # "instruction" alone is usually a user task instruction, not the system prompt.
        if not ("system" in toks or "instructions" in toks):
            return
        # Only string-building values are prompts; `system_tokens = count(...)` is not.
        is_text = isinstance(value, (ast.JoinedStr, ast.BinOp, ast.List, ast.Constant)) or (
            isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and value.func.attr in ("format", "join")
        )
        if is_text:
            self._check_prompt_prefix(
                value, node,
                f"System prompt has dynamic content in its first {PREFIX_WINDOW} characters, "
                "invalidating the prompt cache prefix on every call.",
            )

    def _check_prompt_prefix(self, value: ast.expr, node: ast.AST, explanation: str) -> None:
        if self.current_function is None:
            # Module/class-level code runs once at import, so even datetime.now() or uuid4()
            # there gives every request the same prompt; only per-call construction breaks caching.
            return
        if id(node) in self._built_once:
            return  # built once per conversation, then reused: the time in it doesn't change
        found = self._dynamic_offset(value)
        if found is not None and found[0] < PREFIX_WINDOW:
            offset, dynamic = found
            facts = {
                "Changing value": _short(dynamic, 60),
                "Position in prompt": f"character {offset}",
            }
            static_chars = self._static_len(value)
            if static_chars:
                facts["Fixed text in prompt (visible in this file)"] = _approx_tokens(static_chars)
            self._add(
                "CL002", "Broken Prompt Cache Prefix", "high", node,
                explanation=explanation,
                fix="Move dynamic content (times, IDs) to the end of the prompt or into the user message; keep the prefix static.",
                facts=facts,
            )

    def _first_dynamic(self, nodes: list[ast.expr]) -> ast.expr | None:
        return next((n for n in nodes if self._is_dynamic_expr(n)), None)

    def _dynamic_offset(self, node: ast.expr) -> tuple[int, ast.expr] | None:
        """(character offset, expression) of the first dynamic content in a string
        expression, or None. None also when the text before it isn't visible in this file
        (a template or prompt from elsewhere): its position can't be known, so no claim is made."""
        if isinstance(node, ast.Constant):
            return None
        if isinstance(node, ast.JoinedStr):
            return self._parts_offset(node.values, 0)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self._dynamic_offset(node.left)
            if left is not None:
                return left
            right = self._dynamic_offset(node.right)
            left_len = self._known_len(node.left)
            return None if right is None or left_len is None else (left_len + right[0], right[1])
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            if not self._is_dynamic_expr(node.right):
                return None
            text = self._visible_text(node.left)
            if text is None:
                return None
            parts = node.right.elts if isinstance(node.right, ast.Tuple) else [node.right]
            return max(text.find("%"), 0), self._first_dynamic(parts) or node.right
        if isinstance(node, (ast.List, ast.Tuple)):
            return self._parts_offset(node.elts, 1)  # lines of a prompt, joined later
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "format":
                return self._format_dynamic_offset(node)
            if node.func.attr == "join":
                sep = self._visible_text(node.func.value)
                if sep is not None and len(node.args) == 1 and isinstance(node.args[0], (ast.List, ast.Tuple)):
                    return self._parts_offset(node.args[0].elts, len(sep))
                return None
        if isinstance(node, ast.IfExp):
            # a if cond else b: the prompt is one branch or the other, so judge each branch
            # on its own (a call in a branch gets the same rules as a call on its own).
            return self._dynamic_offset(node.body) or self._dynamic_offset(node.orelse)
        if isinstance(node, ast.Name):
            # A prompt held in a variable is checked where that variable is built.
            return (0, node) if self._name_is_dynamic(node.id) else None
        if isinstance(node, ast.Call):
            if _full_name(node.func).rsplit(".", 1)[-1][:1].isupper():
                return None  # SystemPromptPart(text, timestamp=...): an object, not a prompt string
            if not self._call_itself_dynamic(node):
                return None  # build_prompt(now): the call's result, not visibly starting with `now`
        return (0, node) if self._is_dynamic_expr(node) else None

    def _parts_offset(self, parts: list[ast.expr], separator: int) -> tuple[int, ast.expr] | None:
        """First dynamic part of a sequence of string pieces, or None when a piece before it
        has a length this file doesn't show."""
        offset: int | None = 0
        for i, part in enumerate(parts):
            if offset is not None and i and separator:
                offset += separator
            if isinstance(part, ast.FormattedValue):
                if self._formatted_is_dynamic(part):
                    return None if offset is None else (offset, part.value)
                length = self._known_len(part.value)
            elif isinstance(part, ast.Constant):
                length = len(str(part.value))
            else:
                found = self._dynamic_offset(part)
                if found is not None:
                    return None if offset is None else (offset + found[0], found[1])
                length = self._known_len(part)
            offset = None if offset is None or length is None else offset + length
        return None

    def _format_dynamic_offset(self, node: ast.Call) -> tuple[int, ast.expr] | None:
        """Offset and argument of the first str.format() field that receives a dynamic argument.
        The template must be visible: a literal or a string constant defined in this file."""
        args = [*node.args, *(k.value for k in node.keywords)]
        if self._first_dynamic(args) is None:
            return None
        text = self._visible_text(node.func.value)
        if text is None or any(k.arg is None for k in node.keywords):
            return None
        try:
            parsed = list(string.Formatter().parse(text))
        except ValueError:
            return None
        keywords = {k.arg: k.value for k in node.keywords}
        offset: int | None = 0
        auto = 0
        for literal, field, _, _ in parsed:
            offset = None if offset is None else offset + len(literal)
            if field is None:
                continue
            name = re.split(r"[.\[]", field, maxsplit=1)[0]
            if name == "":
                arg = node.args[auto] if auto < len(node.args) else None
                auto += 1
            elif name.isdigit():
                arg = node.args[int(name)] if int(name) < len(node.args) else None
            else:
                arg = keywords.get(name)
            if arg is not None and self._is_dynamic_expr(arg):
                return None if offset is None else (offset, arg)
            length = self._known_len(arg) if arg is not None else None
            offset = None if offset is None or length is None else offset + length
        return None

    def _visible_text(self, node: ast.expr) -> str | None:
        """The text of a string literal or of a string constant assigned in this file."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in self._local_strings:
                return self._local_strings[node.id]
            return self.variable_values.get(node.id)
        return None

    def _known_len(self, node: ast.expr) -> int | None:
        """Length of a string expression when this file shows all of it, else None."""
        if isinstance(node, ast.Constant):
            return len(str(node.value))
        if isinstance(node, ast.Name):
            text = self._visible_text(node)
            if text is not None:
                return len(text)
            value = self._local_exprs.get(node.id)
            if value is None or node.id in self._resolving:
                return None
            self._resolving.add(node.id)
            try:
                return self._known_len(value)  # current_date = now.strftime("%Y-%m-%d")
            finally:
                self._resolving.discard(node.id)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "strftime"
                and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            # A formatted date has about the same length every day; measure it on a sample date.
            try:
                return len(_SAMPLE_DATE.strftime(node.args[0].value))
            except ValueError:
                return None
        if isinstance(node, ast.JoinedStr):
            total = 0
            for part in node.values:
                length = len(str(part.value)) if isinstance(part, ast.Constant) else (
                    self._known_len(part.value) if isinstance(part, ast.FormattedValue) else None)
                if length is None:
                    return None
                total += length
            return total
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self._known_len(node.left), self._known_len(node.right)
            return None if left is None or right is None else left + right
        return None

    def _call_itself_dynamic(self, node: ast.Call) -> bool:
        """now(), uuid4(), datetime.now().isoformat(): the call's own value changes. Unlike
        build_prompt(now), which only receives a changing argument."""
        if self._is_date_granularity(node):
            return False
        if _full_name(node.func) in ("datetime.today", "datetime.datetime.today"):
            return True
        if _full_name(node.func) in ("str", "repr") and len(node.args) == 1:
            return self._is_dynamic_expr(node.args[0])  # str(uuid4())
        func_name = node.func.attr if isinstance(node.func, ast.Attribute) else _full_name(node.func)
        if _tokens(func_name) & DYNAMIC_CALL_TOKENS:
            return True
        return isinstance(node.func, ast.Attribute) and self._is_dynamic_expr(node.func.value)

    def _formatted_is_dynamic(self, part: ast.FormattedValue) -> bool:
        """f"{now:%Y-%m-%d}" shows only the date, so it changes once a day."""
        spec = part.format_spec
        if isinstance(spec, ast.JoinedStr) and all(isinstance(p, ast.Constant) for p in spec.values):
            text = "".join(str(p.value) for p in spec.values)
            if "%" in text and not _TIME_OF_DAY_FIELDS.search(text):
                return False
        return self._is_dynamic_expr(part.value)

    def _static_len(self, node: ast.expr) -> int:
        """Length of a static string expression when known (unknown counts as 0)."""
        if isinstance(node, ast.Constant):
            return len(str(node.value))
        if isinstance(node, ast.Name):
            return len(self.variable_values.get(node.id, ""))
        if isinstance(node, ast.JoinedStr):
            return sum(
                len(str(p.value)) if isinstance(p, ast.Constant) else self._static_len(p.value)
                for p in node.values
                if isinstance(p, (ast.Constant, ast.FormattedValue))
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self._static_len(node.left) + self._static_len(node.right)
        return 0

    @staticmethod
    def _name_is_dynamic(name: str) -> bool:
        if name.isupper():
            return False  # ALL_CAPS module constant
        toks = _tokens(name)
        return any(hint <= toks for hint in DYNAMIC_NAME_HINTS)

    @staticmethod
    def _is_date_granularity(node: ast.Call) -> bool:
        """date.today(), x.date(), or strftime() with a format that has no time-of-day fields."""
        name = _full_name(node.func)
        if name in ("date.today", "datetime.date.today") or (
            isinstance(node.func, ast.Attribute) and node.func.attr == "date" and not node.args
        ):
            return True
        if isinstance(node.func, ast.Attribute) and node.func.attr == "strftime" and node.args:
            fmt = node.args[0]
            if isinstance(fmt, ast.Constant) and isinstance(fmt.value, str):
                return not _TIME_OF_DAY_FIELDS.search(fmt.value)
        return False

    def _is_day_value(self, node: ast.expr) -> bool:
        """A date, not a time: date.today(), now.strftime("%Y-%m-%d"), now.year, f"{now:%Y-%m-%d}"."""
        if isinstance(node, ast.Call):
            return self._is_date_granularity(node)
        if isinstance(node, ast.Attribute):
            return node.attr in ("year", "month", "day")
        if isinstance(node, ast.JoinedStr):
            formatted = [p for p in node.values if isinstance(p, ast.FormattedValue)]
            return bool(formatted) and not any(self._formatted_is_dynamic(p) for p in formatted)
        return False

    def _is_dynamic_expr(self, node: ast.AST | None) -> bool:
        """True if the expression's value changes per request (times, IDs, randomness)."""
        if node is None or isinstance(node, ast.Constant):
            return False
        if isinstance(node, ast.Name):
            value = self._local_exprs.get(node.id)
            if value is not None and node.id not in self._resolving:
                self._resolving.add(node.id)
                try:
                    if self._is_day_value(value):
                        return False  # current_time = now.strftime("%Y-%m-%d"): a date
                    # results = run(output_dir=stamp): the result of a call that was given a
                    # changing value doesn't itself change; only now(), uuid4(), ... do.
                    passes_through = isinstance(value, ast.Call) and not self._call_itself_dynamic(value)
                    if not passes_through and self._is_dynamic_expr(value):
                        return True
                finally:
                    self._resolving.discard(node.id)
            return self._name_is_dynamic(node.id)
        if isinstance(node, ast.Attribute):
            if _base_name(node).isupper():
                return False  # CONFIG.value
            if node.attr in ("year", "month", "day"):
                return False  # now.year: changes once a day at most
            return self._name_is_dynamic(node.attr) or self._is_dynamic_expr(node.value)
        if isinstance(node, ast.Call):
            if self._is_date_granularity(node):
                return False  # changes once a day: one cache miss per day, not per request
            if _full_name(node.func) in ("datetime.today", "datetime.datetime.today"):
                return True  # a datetime, including the time of day
            func_name = node.func.attr if isinstance(node.func, ast.Attribute) else _full_name(node.func)
            if _tokens(func_name) & DYNAMIC_CALL_TOKENS:
                return True
            if isinstance(node.func, ast.Attribute) and self._is_dynamic_expr(node.func.value):
                return True  # datetime.now().isoformat()
            return any(self._is_dynamic_expr(a) for a in [*node.args, *(k.value for k in node.keywords)])
        if isinstance(node, ast.Subscript):
            key = node.slice
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and self._name_is_dynamic(key.value):
                return True
            return self._is_dynamic_expr(node.value)
        if isinstance(node, ast.JoinedStr):
            return any(self._formatted_is_dynamic(p) for p in node.values if isinstance(p, ast.FormattedValue))
        if isinstance(node, ast.FormattedValue):
            return self._formatted_is_dynamic(node)
        if isinstance(node, ast.BinOp):
            return self._is_dynamic_expr(node.left) or self._is_dynamic_expr(node.right)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return any(self._is_dynamic_expr(e) for e in node.elts)
        if isinstance(node, ast.Dict):
            return any(self._is_dynamic_expr(v) for v in node.values)
        if isinstance(node, ast.IfExp):
            return self._is_dynamic_expr(node.body) or self._is_dynamic_expr(node.orelse)
        return False

    # ------------------------------------------------------------------ CL003

    def _is_llm_completion_call(self, node: ast.Call) -> bool:
        if self._passes_endpoint(node):
            return True
        if _is_completion_endpoint(node):
            if isinstance(node.func, ast.Attribute) and node.func.attr in COMPLETION_FUNCS \
                    and not self.uses_google_sdk:
                return False  # the project's own generate_content(), not Gemini's
            return True
        return bool(self.options.llm_calls) and self.options.is_extra_llm_call(_full_name(node.func))

    def _limit_may_come_from_elsewhere(self, node: ast.Call) -> bool:
        """True if the call can't be judged from its own arguments: it forwards a bundle of
        request parameters or a request object, it's a test double, or it's a start_chat()
        that isn't a Gemini chat or whose messages carry the limit. Also True for calls that
        have no per-token bill to cap: a local server or stub client, gpt4free, image models."""
        if self.uses_g4f or self._uses_local_client(node) or self._image_model(node):
            return True
        for keyword in node.keywords:
            if keyword.arg is None:
                continue
            arg = keyword.arg.lower()
            if arg == "extra_body" and isinstance(keyword.value, (ast.Name, ast.Attribute)) and \
                    _full_name(keyword.value).rsplit(".", 1)[-1].lower().endswith(FORWARDED_PARAM_SUFFIXES):
                # extra_body=self.model_kwargs: the request parameters, which may hold max_tokens
                # (a plain extra_body=extra_body usually holds provider flags, not the limit).
                return True
            # drop_params=True is a flag, not a bundle of parameters
            forwards = not isinstance(keyword.value, ast.Constant)
            if forwards and (arg in FORWARDED_PARAM_NAMES or arg.endswith(FORWARDED_PARAM_SUFFIXES)):
                return True
            if arg == "mock_response":
                return True
            if arg == "model" and _leading_text(keyword.value).startswith(LITELLM_LOCAL_PREFIXES):
                return True  # completion(model="ollama/" + name): a local runtime, no token bill
            if arg == "model" and _leading_text(keyword.value).startswith("huggingface/") and any(
                k.arg in ("api_base", "base_url") for k in node.keywords
            ):
                return True  # a Hugging Face model on your own endpoint (TGI): billed by the hour
        for arg in node.args:
            if isinstance(arg, (ast.Name, ast.Attribute)) and \
                    _tokens(_full_name(arg).rsplit(".", 1)[-1]) & REQUEST_ARG_TOKENS:
                return True
        if isinstance(node.func, ast.Attribute):
            receiver = _full_name(node.func.value)
            if _tokens(receiver) & MOCK_TOKENS or receiver in self.mock_names:
                return True
            if node.func.attr in GEMINI_CHAT_FACTORIES and (
                not self.uses_gemini_sdk or self.send_message_configured
            ):
                return True
        return False

    def _capped_by_model_config(self, node: ast.Call) -> bool:
        return (
            self.model_level_output_limit and isinstance(node.func, ast.Attribute)
            and (node.func.attr in COMPLETION_FUNCS or node.func.attr in GEMINI_CHAT_FACTORIES)
        )

    @staticmethod
    def _output_limit_fix(node: ast.Call) -> str:
        """SDK-specific wording: Gemini sets the limit through a config object."""
        if isinstance(node.func, ast.Attribute):
            parts = _full_name(node.func).split(".")
            if parts[-1] in GEMINI_CHAT_FACTORIES:
                return ("Set the output limit on the model: "
                        "`GenerativeModel(..., generation_config={\"max_output_tokens\": ...})`.")
            if parts[-1] in COMPLETION_FUNCS or (len(parts) >= 2 and parts[-2].lower() == "chats"):
                return ("Add an output limit sized to the expected reply: "
                        "`config=types.GenerateContentConfig(max_output_tokens=...)`.")
        return "Add an output limit sized to the expected reply (e.g. `max_tokens=...`)."

    def _has_max_tokens_kwarg(self, node: ast.Call) -> bool:
        """True if an output limit is (or may be) supplied.

        Covers max_tokens / max_output_tokens / max_completion_tokens, a config= object
        (e.g. Google GenerateContentConfig), and **kwargs unpacking.
        """
        for keyword in node.keywords:
            if keyword.arg is None:
                splat = self._splat_dicts.get(keyword.value.id) if isinstance(keyword.value, ast.Name) else None
                if splat is None:
                    return True  # **kwargs may carry the limit
                # params = {"model": ..., "messages": ...}; create(**params): the keys are visible
                if any(_is_output_limit_arg(k.value, self.options) or k.value.lower() in FORWARDED_PARAM_NAMES
                       or k.value.lower().endswith(FORWARDED_PARAM_SUFFIXES)
                       or k.value in ("config", "generation_config", "extra_body")
                       for k in splat.keys):
                    return True
                continue
            arg = keyword.arg.lower()
            if _is_output_limit_arg(keyword.arg, self.options):
                return True
            if arg in ("config", "generation_config") and _config_may_set_limit(keyword.value):
                return True
            if arg == "extra_body" and isinstance(keyword.value, ast.Dict) and any(
                isinstance(k, ast.Constant) and isinstance(k.value, str) and _is_output_limit_arg(k.value, self.options)
                for k in keyword.value.keys
            ):
                return True  # extra_body={"max_tokens": 500}
        return False

    def _call_fact(self, node: ast.Call) -> str:
        """client.chat.completions.create(), or for a helper that makes the call:
        client.chat.completions.create() (through trace_sdk_call())."""
        helper = f"{_full_name(node.func)}()"
        endpoint = self._passed_endpoint(node)
        return f"{_full_name(endpoint)}() (through {helper})" if endpoint is not None else helper

    def _passes_endpoint(self, node: ast.Call) -> bool:
        return self._passed_endpoint(node) is not None

    def _passed_endpoint(self, node: ast.Call) -> ast.Attribute | None:
        """The endpoint handed to a helper that makes the call for you, e.g.
        client.chat.completions.create in trace_sdk_call(provider, url,
        client.chat.completions.create, model=..., messages=...) or asyncio.to_thread(...).
        functools.partial() is left out: the limit can be added when the partial is called."""
        if not node.args or _full_name(node.func).rsplit(".", 1)[-1] == "partial":
            return None
        if not {k.arg for k in node.keywords if k.arg} & {"model", "messages", "contents", "input"}:
            return None
        for arg in node.args:
            if not isinstance(arg, ast.Attribute):
                continue
            parts = _full_name(arg).split(".")
            if (len(parts) >= 3 and parts[-2].lower() in COMPLETION_OBJECTS and parts[-1] in COMPLETION_METHODS
                    and parts[-3].lower() not in NON_COMPLETION_PARENTS):
                return arg
            if parts[-1] in COMPLETION_FUNCS and self.uses_google_sdk:
                return arg
            if len(parts) == 2 and parts[0] == "litellm" and parts[-1] in COMPLETION_FUNCTIONS:
                return arg  # trace(litellm.completion, model=..., messages=...)
        return None

    def _uses_local_client(self, node: ast.Call) -> bool:
        """The call is made on a client for a local server or a stub (see _is_local_client_call):
        client.chat.completions.create(...) after `client = OpenAI(base_url="http://localhost...")`,
        agent.client.chat... after `agent = Agent(api_key="local-stub")`, or inline."""
        if not isinstance(node.func, ast.Attribute):
            return False
        receiver = node.func.value
        while isinstance(receiver, ast.Attribute):
            if _full_name(receiver) in self.local_clients:
                return True
            receiver = receiver.value
        if isinstance(receiver, ast.Name):
            return receiver.id in self.local_clients
        return isinstance(receiver, ast.Call) and _is_local_client_call(receiver)

    def _image_model(self, node: ast.Call) -> bool:
        """model="gemini-3-pro-image-preview" or "imagen-4": billed per image, not per token."""
        for keyword in node.keywords:
            if keyword.arg != "model":
                continue
            value = keyword.value
            text = None
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                text = value.value
            elif isinstance(value, ast.Name):
                text = self._local_strings.get(value.id) or self.variable_values.get(value.id)
            return bool(text) and any(m in text.lower() for m in IMAGE_MODEL_MARKERS)
        return False

    # ------------------------------------------------------------------ CL004

    def _check_flagship_model_in_function(self, func: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        body_nodes = list(_walk_shallow(func))
        llm_calls = sum(1 for n in body_nodes if isinstance(n, ast.Call) and self._is_llm_call(n))
        has_loop = any(isinstance(n, (ast.For, ast.AsyncFor, ast.While)) for n in body_nodes)
        length = (func.end_lineno or func.lineno) - func.lineno
        name_hint = any(hint in func.name.lower() for hint in LIGHTWEIGHT_NAME_HINTS)
        if not (name_hint or (length <= LIGHTWEIGHT_MAX_LINES and llm_calls == 1 and not has_loop)):
            return

        local_vars = dict(self.variable_values)
        for n in body_nodes:
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
                for target in n.targets:
                    if isinstance(target, ast.Name):
                        local_vars[target.id] = n.value.value

        for n in body_nodes:
            if not isinstance(n, ast.Call):
                continue
            for keyword in n.keywords:
                if keyword.arg is None or keyword.arg.lower() != "model":
                    continue
                value = keyword.value
                model = None
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    model = value.value
                elif isinstance(value, ast.Name):
                    model = local_vars.get(value.id)
                if model and any(p.search(model.lower()) for p in self.flagship_patterns):
                    self._add(
                        "CL004", "Over-Provisioned Flagship Model in Lightweight Function", "medium", value,
                        function_name=func.name,
                        explanation=f"Function '{func.name}' is lightweight but uses a flagship (most expensive) model.",
                        fix=(
                            "If the task works on a smaller model, switch to the provider's small tier "
                            "(a Haiku-, mini- or Flash-class model) and check the output quality."
                        ),
                        facts={
                            "Model": model,
                            "Function": (
                                f"{func.name}(): {length + 1} lines, {llm_calls} LLM call(s)"
                                + (", name suggests a simple task" if name_hint else "")
                            ),
                        },
                        metadata={"model": model},
                    )

    # ------------------------------------------------------------------ helpers

    def _add(
        self,
        rule_id: str,
        title: str,
        severity: str,
        node: ast.AST,
        *,
        explanation: str,
        fix: str,
        function_name: str | None = None,
        facts: dict[str, str] | None = None,
        metadata: dict[str, str] | None = None,
        confidence: str | None = None,
    ) -> None:
        self.findings.append(
            Finding(
                rule_id=rule_id,
                title=title,
                severity=severity,
                file_path=self.file_path,
                line_number=node.lineno,
                end_line_number=node.end_lineno or node.lineno,
                function_name=function_name or self.current_function,
                snippet=self._get_snippet(node),
                explanation=explanation,
                recommended_fix=fix,
                benefit=RULE_BENEFIT.get(rule_id, ""),
                confidence=confidence or RULE_CONFIDENCE.get(rule_id, "medium"),
                facts={label: _printable(value) for label, value in (facts or {}).items()},
                metadata=metadata or {},
            )
        )

    def _get_snippet(self, node: ast.AST) -> str:
        start = max(0, node.lineno - 1)
        end = min(len(self.lines), node.end_lineno or node.lineno)
        snippet = "\n".join(self.lines[start:end])
        return snippet[:200]
