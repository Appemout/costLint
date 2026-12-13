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

**CL004: Flagship model for a lightweight task.** An expensive top-tier model (Opus, o1/o3, GPT
pro tiers, Gemini Ultra, ...) is used for a simple task (classification, routing, short
extraction) where a small model would likely do.

**CL005: Browser-automation MCP server.** The code configures a browser-automation MCP server
(Playwright, Puppeteer, Browserbase, ...). Correct if such a server is really configured there; a
list or catalog of package names is not a configuration.
