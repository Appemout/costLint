"""CL001 is experimental and off unless turned on with `enable` / --enable.

In blind rounds 4 to 8 it was wrong in all 13 of its findings, so by default the CLI,
GitHub Action, pre-commit hook and UI don't show it."""

import json

import pytest

from costlint import cli
from costlint.config import DEFAULT_OFF_RULES, ConfigError, Config, load_config
from costlint.scanner import scan_source

LOOP = (
    "from openai import OpenAI\n"
    "client = OpenAI()\n"
    "def run(q):\n"
    "    while True:\n"
    "        client.chat.completions.create(model='gpt-5.5', messages=[q])\n"
)  # CL001 (runaway loop) + CL003 (no output limit)


def run_scan(tmp_path, monkeypatch, *extra):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LOOP)
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "agent.py", "--out", "rep", *extra])
    report = json.loads((tmp_path / "rep" / "report.json").read_text(encoding="utf-8"))
    return exc.value.code, report


def rules(report):
    return sorted(f["rule_id"] for f in report["findings"])


def test_cl001_is_the_only_default_off_rule():
    assert DEFAULT_OFF_RULES == {"CL001"}
    config = Config()
    assert config.is_off("CL001") and not config.is_off("CL003")
    assert not Config(enable={"CL001"}).is_off("CL001")


def test_cl001_not_shown_by_default(tmp_path, monkeypatch, capsys):
    code, report = run_scan(tmp_path, monkeypatch)
    assert code == 0
    assert rules(report) == ["CL003"]
    assert report["ignored_findings"] == 0  # off is not "ignored": the rule didn't run
    out = capsys.readouterr().out
    assert "CL001" not in out and "Ignored" not in out


def test_enable_flag_turns_cl001_on(tmp_path, monkeypatch):
    _, report = run_scan(tmp_path, monkeypatch, "--enable", "cl001")
    assert rules(report) == ["CL001", "CL003"]


def test_enable_setting_turns_cl001_on(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[tool.costlint]\nenable = ["CL001"]\n')
    _, report = run_scan(tmp_path, monkeypatch)
    assert rules(report) == ["CL001", "CL003"]


def test_strict_alone_does_not_turn_cl001_on(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[tool.costlint]\nstrict = true\n")
    code, report = run_scan(tmp_path, monkeypatch, "--fail-on-high")
    assert rules(report) == ["CL003"] and code == 0


def test_enabled_cl001_still_does_not_block_without_strict(tmp_path, monkeypatch):
    code, report = run_scan(tmp_path, monkeypatch, "--enable", "CL001", "--fail-on-high")
    assert code == 0
    cl001 = next(f for f in report["findings"] if f["rule_id"] == "CL001")
    assert cl001["blocking"] is False


def test_unknown_rule_in_enable_is_an_error(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[tool.costlint]\nenable = ["CL009"]\n')
    with pytest.raises(ConfigError, match="unknown rule"):
        load_config(tmp_path / "pyproject.toml")


def test_unknown_rule_in_enable_flag_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LOOP)
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "agent.py", "--enable", "CL009"])
    assert exc.value.code == 1
    assert "unknown rule" in capsys.readouterr().err


def test_python_api_still_returns_every_rule():
    """scan_source is the low-level API: settings such as ignore/enable are a CLI concern."""
    assert sorted(f.rule_id for f in scan_source(LOOP)) == ["CL001", "CL003"]
