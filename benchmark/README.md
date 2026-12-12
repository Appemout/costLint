# The answer key

`labels.jsonl` is a list of real findings from open-source repos, each judged by a person or an
AI reviewer. `run.py` scans those exact files and shows how CostLint does on them. It runs in CI
on every pull request.

## What it is for

- **Catching regressions.** If a change makes CostLint lose a correct finding, or bring back a
  false alarm that was fixed, the CI job fails and shows which one.
- **Showing progress.** Each rule's precision on the labeled findings is printed, so a fix shows
  as a number.
- **Making every change visible.** `expected.tsv` lists what CostLint reports in the labeled files
  today. Any difference fails CI until `expected.tsv` is updated in the same pull request, so a
  reviewer sees exactly which findings appeared or disappeared.

## What it is not

It is **not** CostLint's real-world accuracy. Most false alarms in the key have already been fixed,
because the key is built from findings we reviewed. Real accuracy comes from blind rounds on repos
CostLint has never seen (docs/REAL_WORLD_TESTING.md). Each blind round's judged findings are then
added here, so the key grows.

## Running it

```bash
python benchmark/run.py            # score, and list changes against expected.tsv
python benchmark/run.py --check    # exit 1 if anything changed (what CI runs)
python benchmark/run.py --update   # accept the current results; commit expected.tsv
```

The first run downloads about 200 files from raw.githubusercontent.com into
`~/.cache/costlint-benchmark` (`--cache` to change). The files are only parsed, never run.

## Label format

One JSON object per line:

```json
{"repo": "owner/name", "sha": "<full commit>", "path": "dir/file.py", "line": 42, "rule": "CL003",
 "verdict": "correct", "reason": "chat.completions.create with no max_tokens", "judge": "human",
 "source": "blind round 10 human check"}
```

| verdict | Meaning | CostLint should |
|---|---|---|
| `correct` | The finding is right | report it |
| `false_alarm` | The finding is wrong | stay silent |
| `miss` | A real problem CostLint didn't report | report it |
| `silent_ok` | An LLM call where staying silent is right (limit set, not a generation call, ...) | stay silent |
| `unsure` | The code shown isn't enough to decide | not scored |

`judge` is `human`, `claude`, `claude+gpt` (both AI reviewers agreed), or `owner+claude` (a tie-break between the two AI reviewers, from the project owner's fact answers as checked by Claude against the code). When a finding was judged
more than once, the other verdicts are kept in `other_judgments`, and a human's verdict is the main
one. Line numbers are the line CostLint reports: the call for CL003, the loop for CL001.

## When an answer must change

The pinned commit means the code never changes. An answer changes only when we change what a rule
means, or the outside world changes (for example, an SDK starts sending a default `max_tokens`).
Then edit the label's `verdict` and `reason` in the same pull request as the rule change, and say
why in the pull request. What each rule claims is in [GUIDELINES.md](GUIDELINES.md).
