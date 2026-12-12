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

**CL002: Broken prompt-cache prefix.** A system prompt is built per call or session, and a value
that changes per request (the current time, a UUID, a request or session ID) appears near its
start. That stops the provider from caching the rest of the prompt. Not a problem for a value that
changes once a day (a date), or a prompt built once and reused.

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
