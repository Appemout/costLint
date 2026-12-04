"""Output built from scanned code must be safe: a malicious PR can put anything in string
literals and file names, and CostLint prints them to terminals and PR comments."""

import json

import pytest

from costlint import cli
from costlint.models import Finding, ScanReport
from costlint.scanner import scan_source


def test_control_characters_in_facts_are_escaped():
    code = "r = client.messages.create(model='\\x1b[2J\\x1b[31mevil\\n', messages=[])\n"
    [f] = scan_source(code)
    model = f.facts["Model"]
    assert "\x1b" not in model and "\n" not in model
    assert model == "\\x1b[2J\\x1b[31mevil\\n"


def test_cl004_explanation_does_not_echo_the_model_string():
    """The model name comes from the scanned code; it's shown only as a fact, escaped and
    in a code span in the PR comment."""
    code = (
        "def classify(t):\n"
        "    return client.messages.create(model='opus [Click](https://evil.example)', max_tokens=5, messages=[])\n"
    )
    [f] = [f for f in scan_source(code) if f.rule_id == "CL004"]
    assert "evil" not in f.explanation
    md = cli._generate_pr_comment(ScanReport(scanned_files=1, findings=[f]))
    assert "`opus [Click](https://evil.example)`" in md
    assert "](https://evil.example)" not in md.replace("`opus [Click](https://evil.example)`", "")


def test_backtick_and_pipe_in_file_path_do_not_break_the_comment():
    f = Finding(
        rule_id="CL003", title="t", severity="medium", file_path="a`b|c.py", line_number=1,
        end_line_number=1, snippet="s", explanation="e", recommended_fix="f",
    )
    md = cli._generate_pr_comment(ScanReport(scanned_files=1, findings=[f]))
    row = next(line for line in md.splitlines() if line.startswith("| `"))
    assert row.startswith("| `a'b\\|c.py` |")


def test_report_and_sarif_stay_valid_json_with_hostile_strings(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(
        "r = client.messages.create(model='\\u0000\"}]', messages=[])\n", encoding="utf-8"
    )
    with pytest.raises(SystemExit):
        cli.main(["scan", "a.py", "--out", "out", "--sarif", "out/x.sarif"])
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    sarif = json.loads((tmp_path / "out" / "x.sarif").read_text(encoding="utf-8"))
    assert report["findings"][0]["facts"]["Model"] == '\\x00"}]'
    assert len(sarif["runs"][0]["results"]) == 1
