"""Tests for --sarif, baselines (--write-baseline / --baseline / [tool.costlint] baseline)
and the pre-commit hook definition."""

import argparse
import json
from pathlib import Path

import pytest

from costlint import __version__, cli
from costlint.baseline import BaselineError, load_baseline, new_findings
from costlint.config import ConfigError, load_config
from costlint.scanner import scan_source

LEAKY = (
    "def run():\n"
    "    while True:\n"
    "        client.messages.create(model='m', messages=[])\n"
)
REPO_ROOT = Path(__file__).parent.parent


def scan_args(tmp_path, targets=(), **kw):
    ns = argparse.Namespace(
        target_paths=[str(t) for t in targets], files_from=None, runs=None, pricing=None,
        no_ai=True, model=None, out=None, fail_on_high=False, config=None, ignore=None,
        sarif=None, baseline=None, write_baseline=None,
        enable="CL001",  # the tests use CL001 + CL003 findings
    )
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


# ---------------------------------------------------------------- SARIF

def test_sarif_structure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "agent.py").write_text(LEAKY)
    # Scanning a sub-directory: SARIF paths must still be relative to the repo root (CWD).
    assert cli._handle_scan(scan_args(tmp_path, [tmp_path / "src"], sarif="out/costlint.sarif")) == 0

    log = read_json(tmp_path / "out" / "costlint.sarif")
    assert log["version"] == "2.1.0"
    run = log["runs"][0]
    driver = run["tool"]["driver"]
    assert driver["name"] == "CostLint" and driver["version"] == __version__
    assert [r["id"] for r in driver["rules"]] == ["CL001", "CL002", "CL003", "CL004", "CL005"]

    by_rule = {r["ruleId"]: r for r in run["results"]}
    assert set(by_rule) == {"CL001", "CL003"}
    cl001 = by_rule["CL001"]
    # CL001 is low-confidence and non-blocking, so it is a warning, not an error
    assert cl001["level"] == "warning" and by_rule["CL003"]["level"] == "warning"
    assert driver["rules"][0]["properties"]["precision"] == "low"  # CL001
    assert driver["rules"][2]["properties"]["precision"] == "medium"  # CL003
    assert driver["rules"][cl001["ruleIndex"]]["id"] == "CL001"
    loc = cl001["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"] == {"uri": "src/agent.py", "uriBaseId": "%SRCROOT%"}
    assert loc["region"] == {"startLine": 2, "endLine": 3}
    assert "Loop: while True" in cl001["message"]["text"]
    assert "Fix:" in cl001["message"]["text"]
    assert cl001["partialFingerprints"]["costlintFinding/v1"].endswith(":1")


def test_sarif_fingerprint_survives_line_moves(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def fingerprints(code):
        (tmp_path / "a.py").write_text(code)
        cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py"], sarif="a.sarif"))
        return [r["partialFingerprints"]["costlintFinding/v1"] for r in read_json("a.sarif")["runs"][0]["results"]]

    before = fingerprints(LEAKY)
    after = fingerprints("import os\n\n\n" + LEAKY)
    assert before == after and len(set(before)) == len(before)


def test_sarif_without_findings_is_still_valid(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("x = 1\n")
    cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py"], sarif="a.sarif"))
    assert read_json("a.sarif")["runs"][0]["results"] == []


# ---------------------------------------------------------------- baseline

def test_baseline_hides_known_findings_and_shows_new_ones(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(LEAKY)
    assert cli._handle_scan(scan_args(tmp_path, [tmp_path], write_baseline="base.json")) == 0
    data = read_json("base.json")
    assert data["costlint_baseline"] == 1 and len(data["findings"]) == 2
    assert {e["path"] for e in data["findings"]} == {"a.py"}

    # Old code moves down, a new leak is added
    (tmp_path / "a.py").write_text(
        "import os\n" + LEAKY + "def ask():\n    return client.messages.create(model='m', messages=[1])\n"
    )
    capsys.readouterr()
    code = cli._handle_scan(scan_args(tmp_path, [tmp_path], baseline="base.json", out="out", fail_on_high=True))
    assert code == 0  # the high-severity CL001 is in the baseline
    report = read_json(tmp_path / "out" / "report.json")
    assert [(f["rule_id"], f["line_number"]) for f in report["findings"]] == [("CL003", 6)]
    assert report["baseline_findings"] == 2
    out = capsys.readouterr().out
    assert "Found 1 cost leak findings not in the baseline" in out
    assert "In baseline (not shown): 2" in out
    assert "more already in the baseline" in (tmp_path / "out" / "pr_comment.md").read_text(encoding="utf-8")


def test_baseline_counts_duplicate_lines(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    two = "r = client.messages.create(model='m', messages=[])\n" * 2
    (tmp_path / "a.py").write_text(two)
    cli._handle_scan(scan_args(tmp_path, [tmp_path], write_baseline="base.json"))
    (tmp_path / "a.py").write_text(two * 2)  # two more identical calls: two new findings
    cli._handle_scan(scan_args(tmp_path, [tmp_path], baseline="base.json", out="out"))
    assert len(read_json(tmp_path / "out" / "report.json")["findings"]) == 2


def test_baseline_from_config_is_relative_to_pyproject(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text('[tool.costlint]\nbaseline = ".costlint-baseline.json"\n')
    (tmp_path / "a.py").write_text(LEAKY)
    monkeypatch.chdir(tmp_path)
    cli._handle_scan(scan_args(tmp_path, [tmp_path], write_baseline=".costlint-baseline.json"))

    config = load_config(start=tmp_path / "a")  # a start below the project still finds it
    assert config.baseline == tmp_path.resolve() / ".costlint-baseline.json"
    cli._handle_scan(scan_args(tmp_path, [tmp_path], out="out"))
    report = read_json(tmp_path / "out" / "report.json")
    assert report["findings"] == [] and report["baseline_findings"] == 2


def test_write_baseline_ignores_an_existing_baseline(tmp_path, monkeypatch):
    """Rewriting the baseline must record every current finding, not only new ones."""
    (tmp_path / "pyproject.toml").write_text('[tool.costlint]\nbaseline = "base.json"\n')
    (tmp_path / "a.py").write_text(LEAKY)
    monkeypatch.chdir(tmp_path)
    cli._handle_scan(scan_args(tmp_path, [tmp_path], write_baseline="base.json"))
    cli._handle_scan(scan_args(tmp_path, [tmp_path], write_baseline="base.json"))
    assert len(read_json("base.json")["findings"]) == 2


@pytest.mark.parametrize("content, message", [
    (None, "not found"),
    ("not json", "invalid baseline"),
    ('{"findings": []}', "not a CostLint baseline"),
    ('{"costlint_baseline": 1, "findings": [{"rule_id": "CL003"}]}', "invalid baseline"),
])
def test_bad_baseline(tmp_path, content, message):
    path = tmp_path / "base.json"
    if content is not None:
        path.write_text(content)
    with pytest.raises(BaselineError, match=message):
        load_baseline(path)


def test_bad_baseline_is_a_cli_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(LEAKY)
    assert cli._handle_scan(scan_args(tmp_path, [tmp_path], baseline="missing.json")) == 1


def test_baseline_setting_must_be_a_path(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[tool.costlint]\nbaseline = 3\n")
    with pytest.raises(ConfigError, match="baseline must be a file path"):
        load_config(start=tmp_path)


def test_new_findings_matches_on_code_not_line_number():
    old = scan_source(LEAKY)
    from collections import Counter
    from costlint.baseline import finding_key

    baseline = Counter(finding_key(f, "a.py") for f in old)
    moved = scan_source("\n\n" + LEAKY.replace("    while True:", "    while   True:"))
    new, known = new_findings(moved, baseline, lambda f: "a.py")
    assert new == [] and known == 2


# ---------------------------------------------------------------- pre-commit

def test_pre_commit_hook_definition():
    yaml = pytest.importorskip("yaml")
    [hook] = yaml.safe_load((REPO_ROOT / ".pre-commit-hooks.yaml").read_text(encoding="utf-8"))
    assert hook["id"] == "costlint"
    assert hook["entry"] == "costlint scan" and hook["args"] == ["--fail-on-high"]
    assert hook["language"] == "python" and hook["types"] == ["python"]


def test_action_passes_sarif_and_has_annotation_step():
    text = (REPO_ROOT / "action.yml").read_text(encoding="utf-8")
    assert '--sarif "$report_dir/costlint.sarif"' in text
    assert "name: Annotate findings" in text and "upload-sarif@" in text
