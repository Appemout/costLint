"""Files CostLint can't parse or read are reported, not silently treated as clean (U1)."""

import argparse
import json
import sys

from costlint import cli
from costlint.scanner import scan_file_source, scan_source_counted

LEAKY = "from openai import OpenAI\nclient = OpenAI()\nclient.chat.completions.create(model='gpt-5.5', messages=[])\n"
BROKEN = "def f(:\n    pass\n"


def scan(tmp_path, *targets, **kw):
    ns = argparse.Namespace(
        target_paths=[str(t) for t in targets], files_from=None, runs=None, pricing=None,
        no_ai=True, model=None, out=str(tmp_path / "out"), fail_on_high=False,
        config=None, ignore=None,
    )
    for k, v in kw.items():
        setattr(ns, k, v)
    return cli._handle_scan(ns)


def report(tmp_path):
    return json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))


def test_scanner_gives_the_reason_a_file_is_skipped():
    result = scan_file_source(BROKEN, "broken.py")
    assert result.findings == []
    assert result.skipped.startswith("syntax error (line 1:")
    assert scan_file_source("x = '\0'", "nul.py").skipped.startswith("contains NUL bytes")


def test_parsed_file_is_not_skipped():
    result = scan_file_source(LEAKY, "ok.py")
    assert result.skipped == ""
    assert [f.rule_id for f in result.findings] == ["CL003"]


def test_scan_source_counted_is_unchanged_for_callers():
    assert scan_source_counted(BROKEN) == ([], 0)
    findings, ignored = scan_source_counted(LEAKY)
    assert [f.rule_id for f in findings] == ["CL003"] and ignored == 0


def test_cli_lists_skipped_files_and_does_not_say_all_clear(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    proj = tmp_path / "proj"
    (proj / "pkg").mkdir(parents=True)
    (proj / "pkg" / "broken.py").write_text(BROKEN)
    (proj / "clean.py").write_text("x = 1\n")

    assert scan(tmp_path, proj) == 0
    out = capsys.readouterr().out
    assert "No cost leaks detected!" not in out
    assert "No cost leaks detected in the LLM calls CostLint checks." in out
    assert "Not checked (couldn't parse or read): 1 file(s)" in out
    assert "pkg/broken.py: syntax error (line 1:" in out
    assert f"this is {sys.version_info.major}.{sys.version_info.minor}" in out

    data = report(tmp_path)
    assert data["scanned_files"] == 2
    assert list(data["skipped_files"]) == ["pkg/broken.py"]
    assert data["skipped_files"]["pkg/broken.py"].startswith("syntax error")


def test_skipped_files_shown_next_to_findings(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "leaky.py").write_text(LEAKY)
    (tmp_path / "broken.py").write_text(BROKEN)

    assert scan(tmp_path, tmp_path / "leaky.py", tmp_path / "broken.py") == 0
    out = capsys.readouterr().out
    assert "CL003" in out
    assert "broken.py: syntax error" in out
    comment = (tmp_path / "out" / "pr_comment.md").read_text(encoding="utf-8")
    assert "Not checked: 1 file couldn't be parsed or read" in comment
    assert "`broken.py`: syntax error" in comment


def test_pr_comment_without_findings_mentions_skipped_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "broken.py").write_text(BROKEN)
    assert scan(tmp_path, tmp_path / "broken.py") == 0
    comment = (tmp_path / "out" / "pr_comment.md").read_text(encoding="utf-8")
    assert "No cost leaks detected in the LLM calls CostLint checks" in comment
    assert "`broken.py`: syntax error" in comment


def test_clean_scan_output_is_unchanged(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "clean.py").write_text("x = 1\n")
    assert scan(tmp_path, tmp_path / "clean.py") == 0
    out = capsys.readouterr().out
    assert "No cost leaks detected!" in out
    assert "Not checked" not in out
    assert report(tmp_path)["skipped_files"] == {}


def test_long_skip_list_is_cut_in_the_terminal(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for i in range(25):
        (tmp_path / f"b{i:02}.py").write_text(BROKEN)
    assert scan(tmp_path, tmp_path) == 0
    out = capsys.readouterr().out
    assert "... and 5 more (all are listed in report.json with --out)" in out
    assert len(report(tmp_path)["skipped_files"]) == 25
