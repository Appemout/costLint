# Why CostLint shows facts, not dollar estimates

Since 0.4.0, CostLint does not put a dollar amount on findings. This page explains why, and what it shows instead.

## What changed

Up to 0.3.1, every finding came with a monthly "waste" figure, for example `$162.50/mo` for a missing output limit. That number was:

```
assumed runs per month × assumed wasted tokens per run × generic price per token
```

Only the last part came from real data. The prices were close to real list prices, but the rest was assumed for every project:
- 25,000 runs per month, applied to every finding, whether that code runs ten times a month or ten million;
- 900 output tokens per uncapped reply, 3,500 tokens per system prompt, 30,000 tokens per runaway loop, 110,000 tokens per browser page;
- how often loops run away (1% of runs) or the browser is used (10% of runs).

There is no public data that would make these assumptions correct for a given codebase. Overriding them with `--pricing` changed the inputs but not the problem: the token counts and traffic were still guesses. A team that acts on a guessed number can pick the wrong thing to fix, and a tool that shows guessed numbers loses trust.

So 0.4.0 removed them. `--runs` and `--pricing` are still accepted, with a warning, so existing scripts don't break; they have no effect.

## What CostLint shows instead

Each finding lists **facts read from the code**, which anyone can check by opening the file:

| Rule | Facts |
|---|---|
| CL001 | the loop header (`while True`), the LLM call inside it and its line, how the loop can exit, the turn/retry limit (none) |
| CL002 | the changing value (`datetime.now()`, `user_id`), whether it changes on every request or per user or conversation, and the cacheable content after it (the chat history, and how much fixed text the file shows) |
| CL003 | the call (`client.chat.completions.create()`), the model if the file shows it, the output limit (none) |
| CL004 | the model, and the signs in the code that the task is simple (a function name such as `classify`, a prompt asking for one word or yes/no, an output limit of 300 tokens or less) |
| CL005 | the browser MCP server package |

Token counts are approximate: characters ÷ 4, a common rule of thumb for English text. They are labelled as such.

If the file doesn't show a value, CostLint says so ("set by `cfg.model` (value not in this file)") instead of guessing.

## Working out the real cost

The real cost of a finding needs data CostLint doesn't have: how often that code runs, how many tokens it uses, and what you pay. To get it:

1. Find the call in your provider's usage data or your tracing tool (for example by model, or by a request tag you add at that call site).
2. Check its token counts and request volume.
3. Multiply by your actual price per token, including any discounts.

Reading provider usage exports and tracing call sites to attach real costs to findings may come in a later version.
