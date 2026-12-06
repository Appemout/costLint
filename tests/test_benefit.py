"""Each finding says what fixing it gains, without guessed amounts (dollars, percentages)."""

import json
import re

import pytest

from costlint import cli
from costlint.config import RULE_IDS
from costlint.scanner import RULE_BENEFIT, scan_source

LEAKY = "from openai import OpenAI\nclient = OpenAI()\nclient.chat.completions.create(model='gpt-5.5', messages=[])\n"


def test_every_rule_has_a_benefit():
    assert set(RULE_BENEFIT) == set(RULE_IDS)


@pytest.mark.parametrize("rule_id", RULE_IDS)
def test_benefit_has_no_guessed_amounts(rule_id):
    text = RULE_BENEFIT[rule_id]
    assert "$" not in text and "%" not in text
    assert not re.search(r"\d+\s*x\b", text)  # no "10x cheaper"


def test_finding_carries_its_rule_benefit():
    [finding] = scan_source(LEAKY)
    assert finding.rule_id == "CL003"
    assert finding.benefit == RULE_BENEFIT["CL003"]


def test_benefit_in_terminal_pr_comment_report_and_sarif(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LEAKY)
    with pytest.raises(SystemExit):
        cli.main(["scan", "agent.py", "--out", "rep", "--sarif", "out.sarif"])
    out = capsys.readouterr().out
    assert f"  Benefit: {RULE_BENEFIT['CL003']}" in out

    comment = (tmp_path / "rep" / "pr_comment.md").read_text(encoding="utf-8")
    assert f"  - Benefit: {RULE_BENEFIT['CL003']}" in comment

    report = json.loads((tmp_path / "rep" / "report.json").read_text(encoding="utf-8"))
    assert report["findings"][0]["benefit"] == RULE_BENEFIT["CL003"]

    sarif = json.loads((tmp_path / "out.sarif").read_text(encoding="utf-8"))
    message = sarif["runs"][0]["results"][0]["message"]["text"]
    assert message.endswith(f"\nBenefit: {RULE_BENEFIT['CL003']}")
