"""SARIF 2.1.0 output, the format GitHub code scanning and many IDEs read.

`costlint scan . --sarif costlint.sarif` writes one; upload it with
github/codeql-action/upload-sarif to see findings in the Security tab and on PR lines.
"""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from . import __version__
from .baseline import finding_key
from .models import Finding
from .scanner import RULE_CONFIDENCE

SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
INFO_URI = "https://github.com/Appemout/costLint"

# Short and full descriptions for each rule (shown by code scanning).
RULES = {
    "CL001": (
        "Unbounded Agent / Tool Retry Loop",
        "A loop keeps calling (and billing) an LLM with no turn, attempt, time or budget limit: an "
        "agent loop that feeds the model's answer or tool results back until the model itself stops, "
        "a retry on errors or on a failed check of the reply, or a loop with no exit.",
    ),
    "CL002": (
        "Broken Prompt Cache Prefix",
        "A system prompt built per call has a changing value (time, request ID, random, or a per-user "
        "value) before content the provider could cache (the chat history, or about 1,000 tokens of "
        "fixed text), so everything after it is billed at the full input price on every call.",
    ),
    "CL003": (
        "Missing Output Token Limit",
        "An LLM completion call has no output token limit, so the model decides how long (and how "
        "costly) each reply is, up to its maximum.",
    ),
    "CL004": (
        "Top-Tier Model for a Simple Task",
        "A provider's most expensive model is used where the code shows a simple task (a "
        "classify/route name, a prompt asking for one label or yes/no, or a small output limit), "
        "so a small model may do.",
    ),
    "CL005": (
        "Stateful Browser MCP Server",
        "A browser-automation MCP server is configured. Browser MCP servers such as Playwright MCP "
        "include a page snapshot in their responses by default; if pages are only read, a plain "
        "HTTP fetch returns the page text without a browser.",
    ),
}
LEVELS = {"high": "error", "medium": "warning", "low": "note"}
# SARIF's rule "precision" property: very-high, high, medium, low.
SARIF_PRECISION = {"high": "high", "medium": "medium", "low": "low", "unverified": "low"}
SEVERITY_OF_RULE = {"CL001": "high", "CL002": "medium", "CL003": "medium", "CL004": "medium", "CL005": "low"}


def to_sarif(findings: list[Finding], repo_path: Callable[[Finding], str]) -> dict:
    """A SARIF log for the findings. `repo_path` gives each finding's path relative to the
    repository root (forward slashes)."""
    rule_ids = list(RULES)
    rules = [
        {
            "id": rule_id,
            "name": RULES[rule_id][0].replace(" / ", "Or").replace(" ", "").replace("-", ""),
            "shortDescription": {"text": RULES[rule_id][0]},
            "fullDescription": {"text": RULES[rule_id][1]},
            "helpUri": f"{INFO_URI}#detection-rules",
            "defaultConfiguration": {"level": LEVELS[SEVERITY_OF_RULE[rule_id]]},
            "properties": {"tags": ["cost", "llm"], "precision": SARIF_PRECISION[RULE_CONFIDENCE[rule_id]]},
        }
        for rule_id in rule_ids
    ]

    results = []
    seen: dict[str, int] = {}
    for f in findings:
        path = repo_path(f)
        facts = "".join(f"\n{label}: {value}" for label, value in f.facts.items())
        # Stable across line moves: same key as the baseline, numbered for duplicates.
        digest = hashlib.sha256("\x1f".join(finding_key(f, path)).encode("utf-8")).hexdigest()[:32]
        seen[digest] = seen.get(digest, 0) + 1
        results.append(
            {
                "ruleId": f.rule_id,
                "ruleIndex": rule_ids.index(f.rule_id),
                "level": LEVELS[f.severity] if f.blocking else "warning",
                "message": {"text": f"{f.title}: {f.explanation}{facts}\nFix: {f.recommended_fix}"
                                    + (f"\nBenefit: {f.benefit}" if f.benefit else "")},
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": path, "uriBaseId": "%SRCROOT%"},
                            "region": {"startLine": f.line_number, "endLine": f.end_line_number},
                        }
                    }
                ],
                "partialFingerprints": {"costlintFinding/v1": f"{digest}:{seen[digest]}"},
            }
        )

    return {
        "$schema": SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "CostLint",
                        "version": __version__,
                        "informationUri": INFO_URI,
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }


def write_sarif(path: str | Path, findings: list[Finding], repo_path: Callable[[Finding], str]) -> None:
    target = Path(path)
    if target.parent != Path("."):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(to_sarif(findings, repo_path), indent=2) + "\n", encoding="utf-8")
