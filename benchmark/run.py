"""Score CostLint against the answer key (benchmark/labels.jsonl).

Every label pins a GitHub repo, a commit, a file and a line, and says what CostLint should do
there: report it (correct, miss) or stay silent (false_alarm, silent_ok). This script downloads
just those files at those commits (cached), scans them with the CostLint in this checkout, and
prints each rule's precision on the labeled findings.

    python benchmark/run.py                 # score, and show changes against benchmark/expected.tsv
    python benchmark/run.py --check         # same, but exit 1 if anything changed (for CI)
    python benchmark/run.py --update        # accept the current results as the new expected.tsv

The downloaded files are only parsed, never run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from costlint.scanner import scan_file_source  # noqa: E402

LABELS = HERE / "labels.jsonl"
EXPECTED = HERE / "expected.tsv"
RULES = ("CL001", "CL002", "CL003", "CL004", "CL005")
SHOULD_REPORT = {"correct", "miss"}
SHOULD_STAY_SILENT = {"false_alarm", "silent_ok"}
VERDICTS = SHOULD_REPORT | SHOULD_STAY_SILENT | {"unsure"}


def load_labels() -> list[dict]:
    labels = []
    for n, line in enumerate(LABELS.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        label = json.loads(line)
        if label["verdict"] not in VERDICTS or label["rule"] not in RULES:
            raise SystemExit(f"labels.jsonl line {n}: bad verdict or rule: {line[:120]}")
        labels.append(label)
    return labels


GONE = "gone from GitHub (404)"
RETRIES = 4


def _retry_wait(error: urllib.error.HTTPError, attempt: int) -> float:
    """Seconds to wait before the next try: GitHub's Retry-After when it gives one, else 2, 4, 8, 16."""
    after = error.headers.get("Retry-After") if error.headers else None
    if after and after.isdigit():
        return min(float(after), 60.0)
    return 2.0 * 2**attempt


def fetch(cache: Path, repo: str, sha: str, path: str) -> str | None:
    """The file's text at that commit, from the cache or raw.githubusercontent.com.
    Returns GONE when GitHub answers 404 (the repo or commit was deleted), None on other errors."""
    # A short hashed name: repo/commit/path can exceed Windows' 260-character path limit.
    local = cache / (hashlib.sha256(f"{repo}/{sha}/{path}".encode()).hexdigest()[:32] + ".py")
    if not local.exists():
        url = f"https://raw.githubusercontent.com/{repo}/{sha}/{urllib.parse.quote(path)}"
        headers = {"User-Agent": "costlint-benchmark"}
        # In CI the workflow's read-only token raises GitHub's rate limit for these downloads.
        if os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = f"token {os.environ['GITHUB_TOKEN']}"
        request = urllib.request.Request(url, headers=headers)
        for attempt in range(RETRIES + 1):
            try:
                with urllib.request.urlopen(request, timeout=60) as response:
                    data = response.read()
                break
            except urllib.error.HTTPError as e:
                # 429 (rate limit) and 5xx are usually gone a few seconds later: wait and try again.
                if (e.code == 429 or e.code >= 500) and attempt < RETRIES:
                    time.sleep(_retry_wait(e, attempt))
                    continue
                print(f"  could not download {repo}@{sha[:7]}/{path}: {e}", file=sys.stderr)
                return GONE if e.code == 404 else None
            except (OSError, ValueError) as e:
                print(f"  could not download {repo}@{sha[:7]}/{path}: {e}", file=sys.stderr)
                return None
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(data)
    return local.read_bytes().decode("utf-8-sig", errors="replace")


def scan_all(labels: list[dict], cache: Path) -> tuple[set[tuple], dict[tuple, str]]:
    """Findings in every labeled file as (repo, path, line, rule), and files that couldn't be checked."""
    files = sorted({(l["repo"], l["sha"], l["path"]) for l in labels})
    with ThreadPoolExecutor(max_workers=4) as pool:
        sources = list(pool.map(lambda f: fetch(cache, *f), files))
    found: set[tuple] = set()
    problems: dict[tuple, str] = {}
    for (repo, _sha, path), source in zip(files, sources):
        if source is None or source is GONE:
            problems[(repo, path)] = GONE if source is GONE else "download failed"
            continue
        result = scan_file_source(source, path)
        if result.skipped:
            problems[(repo, path)] = result.skipped
        for f in result.findings:
            found.add((repo, path, f.line_number, f.rule_id))
    return found, problems


def score(labels: list[dict], found: set[tuple]) -> None:
    by_rule: dict[str, Counter] = defaultdict(Counter)
    labeled = set()
    for l in labels:
        key = (l["repo"], l["path"], l["line"], l["rule"])
        labeled.add(key)
        reported = key in found
        by_rule[l["rule"]][(l["verdict"], reported)] += 1
    unlabeled = Counter(k[3] for k in found - labeled)

    print("\nAnswer key results (labeled findings only)\n")
    print(f"{'Rule':6} {'Precision':>10} {'Correct kept':>13} {'False alarms left':>18} "
          f"{'Misses found':>13} {'Silent-OK broken':>17} {'Unlabeled':>10}")
    for rule in RULES:
        c = by_rule[rule]
        tp = c[("correct", True)] + c[("miss", True)]
        fp = c[("false_alarm", True)] + c[("silent_ok", True)]
        precision = f"{tp / (tp + fp):.0%}" if tp + fp else "-"
        print(
            f"{rule:6} {precision:>10} "
            f"{c[('correct', True)]:>6} of {c[('correct', True)] + c[('correct', False)]:<4} "
            f"{c[('false_alarm', True)]:>9} of {c[('false_alarm', True)] + c[('false_alarm', False)]:<6} "
            f"{c[('miss', True)]:>6} of {c[('miss', True)] + c[('miss', False)]:<4} "
            f"{c[('silent_ok', True)]:>8} of {c[('silent_ok', True)] + c[('silent_ok', False)]:<6} "
            f"{unlabeled[rule]:>9}"
        )
    print("\nPrecision = reported correct / (reported correct + reported false alarms), on labeled lines.")
    print("Unlabeled = findings in the same files that nobody has judged yet.")


def read_expected() -> set[tuple]:
    if not EXPECTED.exists():
        return set()
    rows = set()
    for line in EXPECTED.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            repo, path, ln, rule = line.split("\t")
            rows.add((repo, path, int(ln), rule))
    return rows


def write_expected(found: set[tuple]) -> None:
    lines = ["# Findings CostLint reports in the answer-key files. Updated with: python benchmark/run.py --update"]
    lines += ["\t".join(map(str, k)) for k in sorted(found)]
    EXPECTED.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def show_changes(labels: list[dict], found: set[tuple], expected: set[tuple]) -> bool:
    verdict = {(l["repo"], l["path"], l["line"], l["rule"]): l["verdict"] for l in labels}
    good = {"correct": "correct finding back", "miss": "miss now found", "false_alarm": "FALSE ALARM",
            "silent_ok": "SHOULD BE SILENT", "unsure": "unsure (label)"}
    gone = {"correct": "LOST a correct finding", "miss": "-", "false_alarm": "false alarm fixed",
            "silent_ok": "-", "unsure": "unsure (label)"}
    new, lost = sorted(found - expected), sorted(expected - found)
    if not new and not lost:
        print("\nNo changes against benchmark/expected.tsv.")
        return False
    print(f"\nChanges against benchmark/expected.tsv: {len(new)} new, {len(lost)} gone")
    for k in new:
        print(f"  + {k[3]} {k[0]} {k[1]}:{k[2]}  [{good.get(verdict.get(k), 'NEW, needs a label')}]")
    for k in lost:
        print(f"  - {k[3]} {k[0]} {k[1]}:{k[2]}  [{gone.get(verdict.get(k), 'unlabeled finding gone')}]")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cache", default=str(Path.home() / ".cache" / "costlint-benchmark"),
                        help="where downloaded files are kept (default: ~/.cache/costlint-benchmark)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="exit 1 if results differ from expected.tsv")
    mode.add_argument("--update", action="store_true", help="write the current results to expected.tsv")
    args = parser.parse_args()

    labels = load_labels()
    print(f"{len(labels)} labels in {len({(l['repo'], l['path']) for l in labels})} files")
    found, problems = scan_all(labels, Path(args.cache))
    for (repo, path), why in sorted(problems.items()):
        print(f"  not checked: {repo} {path}: {why}")
    # Files deleted from GitHub can't be checked any more: leave their labels and expected
    # findings out (and keep the expected rows on --update), instead of failing every run.
    gone = {k for k, why in problems.items() if why == GONE}
    if gone:
        print(f"  {len(gone)} file(s) gone from GitHub are left out of the score and the comparison "
              f"(a cached copy in --cache still checks them).")
    labels = [l for l in labels if (l["repo"], l["path"]) not in gone]
    expected = read_expected()
    kept = {k for k in expected if (k[0], k[1]) in gone}
    expected -= kept
    score(labels, found)
    if args.update:
        write_expected(found | kept)
        print(f"\nWrote {EXPECTED.name} ({len(found | kept)} findings).")
        return 0
    changed = show_changes(labels, found, expected)
    if args.check and (changed or any(why == "download failed" for why in problems.values())):
        print("\nResults changed. If the change is intended, run with --update and commit expected.tsv.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
