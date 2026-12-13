# How to judge a CostLint finding

Every label in the answer key, whether a person or an AI judged it, follows these rules. Judge
whether the claim is **true for the code**, using the code and your engineering knowledge. Don't
judge whether the cost matters to that project: example and script code counts too.

## Verdicts

- **correct**: the code really has the problem the rule describes.
- **false_alarm**: it doesn't. For example, the call isn't really an LLM generation call, a limit
  or bound exists that CostLint missed, or it's a test double or mock.
- **unsure**: the code isn't enough to decide (for example, the limit might be set in another
  module). Use this rather than guessing.

For calls CostLint stayed silent on (recall checks): **miss** if the rule's problem is there,
**silent_ok** if it isn't.

## What each rule claims

**CL001: Runaway agent or retry loop.** A loop calls an LLM and can repeat, billing each time,
with no turn, attempt, time or budget limit. Three shapes count:
- **agent loop**: the model's answer is fed back and the LLM is called again, and the only way
  out is the model's own signal (no more tool calls, `stop_reason != "tool_use"`, a final answer,
  `finish_reason != "length"`);
- **retry forever**: an error handler (or a check of the reply) sends the call again with no
  attempt limit;
- **no exit**: nothing ever leaves the loop.

Not a problem when:
- a counter, deadline or budget limits the loop (`if turns >= MAX_TURNS: break`,
  `while n < max_try`, `for _ in range(max_steps)`), even when the limit is large;
- the loop is paced by a person (it waits for user input each turn), by incoming work (it blocks
  on a queue, socket or stream) or by a clock (a scheduler or service that sleeps each pass);
- the handler retries only errors the provider refuses before the model runs, so they aren't
  billed: rate-limit or quota errors (`RateLimitError`, `ResourceExhausted`, HTTP 429), an unknown
  model (`NotFoundError`, 404) or a prompt too long for the context window
  (`ContextWindowExceededError`). Retrying on timeouts, server errors or invalid output counts;
- a helper it calls stops it (for example, by raising when a list runs out);
- what it calls isn't an LLM call.

An outer chat loop that waits for the user is judged on its own; an agent loop inside it (or in a
function it calls) is a separate finding.

**CL002: Broken prompt-cache prefix.** A system prompt (or system message) is built per call
or per conversation, and a value that changes appears before fixed text that could otherwise be
cached. Providers cache the longest identical start of a request, so everything after the
changing value (the rest of the system prompt, and the chat history after it) is billed at the
full price again. Two kinds of value count:
- **changes on every request**: the time of day (`datetime.now()`, `time.time()`, a timestamp
  with hours or minutes), a request or trace ID, a fresh `uuid4()`, a random choice;
- **changes per user or per conversation**: a user, session, conversation or thread ID, the
  user's name, or the time taken once when a conversation starts. The cache still works inside
  one conversation, but the shared prompt after it can't be reused across users, and each
  conversation pays full price for its first message.

Not a problem when:
- the value changes at most once a day (a date such as `"%Y-%m-%d"` or `date.today()`);
- the prompt is built once for everyone (at import, or in the `__init__` of a long-lived
  service object) and reused for all users and requests;
- nothing cacheable comes after the changing value: it is at the end of the system prompt and
  no chat history follows, or it is in the newest user message. (A value that changes on every
  request breaks the cache for everything after it, including chat history. A value that only
  changes per user or per conversation matters only before fixed text shared by all users: that
  conversation's own history is not shared anyway.)
- the message with the value is added *after* the history (`history + [time_note]`, or appended
  to the end of a stored conversation): everything before it still caches, and later turns keep
  it unchanged;
- something earlier in the prompt already changes on every request (memory retrieved for the
  new question, a summary rebuilt each turn, the newest question itself): what comes after it
  can't be cached anyway, so moving the value alone saves nothing;
- the call is a single question with no chat history and the fixed text you can see is short
  (well under about 1,000 tokens, roughly 4,000 characters), so nothing was cached anyway;
- the text isn't a system prompt sent to an LLM (a log line, a file name, a title);
- the prompt goes only to a model on this machine (Ollama, LM Studio, a `localhost` server), which
  has no per-token bill. Ollama's cloud models (`...-cloud`) run on Ollama's servers and still
  count.

If the fixed text or how the prompt is reused is in another file, use **unsure**.

**CL003: Missing output-token limit.** A real LLM text-generation call has no output limit: no
`max_tokens` / `max_output_tokens` / `max_completion_tokens` (or equivalent), no config object or
model object carrying one in the code, and no forwarded parameters that likely carry one. Not a
problem if the call isn't a generation request, is a mock or fake, goes to a local model server
(Ollama, localhost, vLLM, LM Studio) or a free service, or generates only images or audio.

**CL004: Top-tier model for a simple task.** A provider's most expensive tier is used for a
simple task where its small tier (Haiku, a `-mini`/`-nano` model, Gemini Flash / Flash-Lite) would
likely do just as well, at several times lower price per token.
- **Top-tier models**: Claude Opus (also Fable / Mythos), OpenAI o1 / o3 (not `-mini`), `o1-pro` /
  `o3-pro`, `gpt-4.5`, `gpt-*-pro`, Gemini Pro from 1.5 on (`gemini-1.5-pro`, `gemini-2.5-pro`,
  `gemini-3-pro`...) and Gemini Ultra. Mid tiers (Claude Sonnet, GPT-4o, plain GPT-4.1 / GPT-5)
  don't count.
- **Simple task**: the call produces something short and checkable from text it is given: a label
  or category, a yes/no, a score, routing to one of a few options, a few fields extracted into a
  fixed format, tags or keywords, a title, a one-line or short summary of a short text, a short
  rewrite or translation of a short text, or a format conversion.
- **Not simple** (the top model is a reasonable choice): writing or fixing code, multi-step
  reasoning or math, planning, an agent that uses tools, long or open-ended writing (reports,
  stories, long answers), reading long documents or images with judgment, research, the
  conversation of a chatbot whose questions can be anything, or a call whose task can't be seen.
- A call is **correct** for CL004 only if the model it uses is a top-tier model you can see in the
  code (or a value set in the same file) *and* the task is simple. If the model comes from a
  variable you can't trace, or the task depends on input you can't see, use **unsure**.
- Not a problem: test code, mocks, price tables and model lists (no call is made), evaluation code
  that runs the top model on purpose to compare models or as the judge of a benchmark, and code
  whose comments or settings say the top model was chosen after small ones were not good enough.

**CL005: Browser-automation MCP server.** The code configures or starts a browser-automation MCP
server (Playwright MCP, Puppeteer MCP, Chrome DevTools MCP, Browserbase, Hyperbrowser, ...) for an
agent or app to use. The finding is informational: it is **correct** when such a server is really
set up there, even if the agent also clicks and fills forms (CL005 doesn't claim the browser is
unneeded).
- Counts: a server command or package in launch arguments (`npx @playwright/mcp`,
  `StdioServerParameters(command="npx", args=["@playwright/mcp@latest"])`), an `mcpServers`
  entry, a URL of a hosted browser MCP server given to an MCP client, a binary path
  (`node_modules/.bin/playwright-mcp`), or a function that installs or starts the server for the
  app. Default settings an app offers its users (a default server list that is used when the user
  doesn't change it) count too.
- Not a configuration (**false alarm**): a catalog, registry or marketplace listing of servers;
  an allowed- or blocked-list; a version label, file name or display text; a log, print or error
  message; documentation or help text; a test of a classifier or parser that receives the name as
  input; Playwright or Puppeteer used directly as a Python library (no MCP server).
- If the string is passed on but you can't see whether a server is started from it, use
  **unsure**.
- One finding per file: judge the line CL005 points to, and if that line is not a configuration
  but another line in the same file is, it is still **correct** (the file sets one up).
