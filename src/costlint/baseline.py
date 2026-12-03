"""Baselines: record the findings a project already has, then report only new ones.

    costlint scan . --write-baseline .costlint-baseline.json   # once, commit the file
    costlint scan . --baseline .costlint-baseline.json         # later: only new findings

A finding is matched by rule, file (relative to the current directory) and the code on
its reported line, not by line number, so edits elsewhere in the file don't make old
findings look new. If the same line appears more than once (two identical `while True:`
loops), each baseline entry covers one finding.
"""

import json
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from . import __version__
from .models import Finding

BASELINE_VERSION = 1


class BaselineError(ValueError):
    """Missing or invalid baseline file."""


def finding_key(finding: Finding, path: str) -> tuple[str, str, str]:
    """(rule, path, code on the reported line), with whitespace normalised."""
    first_line = finding.snippet.split("\n", 1)[0]
    return finding.rule_id, path, " ".join(first_line.split())


def write_baseline(path: str | Path, findings: list[Finding], repo_path: Callable[[Finding], str]) -> int:
    """Write the findings as a baseline; returns how many entries were written."""
    entries = sorted(finding_key(f, repo_path(f)) for f in findings)
    data = {
        "costlint_baseline": BASELINE_VERSION,
        "created_by": f"costlint {__version__}",
        "findings": [{"rule_id": r, "path": p, "code": c} for r, p, c in entries],
    }
    target = Path(path)
    if target.parent != Path("."):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return len(entries)


def load_baseline(path: str | Path) -> Counter:
    """The baseline's finding keys, counted."""
    source = Path(path)
    if not source.is_file():
        raise BaselineError(f"baseline file not found: {source} (create it with --write-baseline)")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("costlint_baseline") != BASELINE_VERSION:
            raise BaselineError(f"{source} is not a CostLint baseline (version {BASELINE_VERSION})")
        return Counter((e["rule_id"], e["path"], e["code"]) for e in data["findings"])
    except (ValueError, KeyError, TypeError) as e:
        if isinstance(e, BaselineError):
            raise
        raise BaselineError(f"invalid baseline file {source}: {e}") from e


def new_findings(
    findings: list[Finding], baseline: Counter, repo_path: Callable[[Finding], str]
) -> tuple[list[Finding], int]:
    """Findings not covered by the baseline, and how many were covered."""
    remaining = Counter(baseline)
    new: list[Finding] = []
    for finding in findings:
        key = finding_key(finding, repo_path(finding))
        if remaining[key] > 0:
            remaining[key] -= 1
        else:
            new.append(finding)
    return new, len(findings) - len(new)
