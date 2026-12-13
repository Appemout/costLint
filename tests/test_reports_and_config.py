"""Tests for facts, `# costlint: ignore`, [tool.costlint] settings, --files-from (CI-5)
and report output (CLI-3, CLI-4). Dollar estimates were removed in 0.4.0."""

import argparse
import json

import pytest

from costlint import cli
from costlint.config import ConfigError, load_config
from costlint.models import Finding, ScanReport
from costlint.scanner import scan_source, scan_source_counted


def finding(rule_id: str, path: str = "a.py", **kw) -> Finding:
    base = dict(
        rule_id=rule_id, title="t", severity="medium", file_path=path, line_number=1,
        end_line_number=1, snippet="s", explanation="e", recommended_fix="f",
    )
    base.update(kw)
    return Finding(**base)


# ---------------------------------------------------------------- facts

def test_cl003_facts_name_the_call_and_model():
    code = 'MODEL = "gpt-5.5"\nr = client.chat.completions.create(model=MODEL, messages=[])\n'
    [f] = scan_source(code)
    assert f.facts == {
        "Call": "client.chat.completions.create()",
        "Model": "gpt-5.5",
        "Output limit": "none",
    }


def test_cl003_model_from_function_local_and_unknown():
    code = (
        "def a():\n    m = 'claude-opus-5.5'\n    return client.messages.create(model=m, messages=[])\n"
        "def b(cfg):\n    return client.messages.create(model=cfg.model, messages=[])\n"
        "def c():\n    return client.messages.create(messages=[])\n"
    )
    models = [f.facts["Model"] for f in scan_source(code) if f.rule_id == "CL003"]
    assert models == [
        "claude-opus-5.5",
        "set by `cfg.model` (value not in this file)",
        "not set in this call",
    ]


def test_cl002_facts_show_the_changing_value_and_what_follows():
    code = (
        "from datetime import datetime\n"
        "def build(user_id, history):\n"
        "    system_prompt = f'You are support. Request {user_id} at {datetime.now()}.' + ' Be brief.'\n"
        "    return client.chat(messages=[{'role': 'system', 'content': system_prompt}, *history])\n"
    )
    [f] = scan_source(code)
    assert f.rule_id == "CL002"
    # user_id comes first, but only that user's own history follows it; the time breaks the cache
    assert f.facts == {
        "Changing value": "datetime.now()",
        "Changes": "on every request",
        "Cacheable content after it": "the chat history and 11 characters (about 3 tokens) of fixed text",
    }
    assert "the chat history and 11 characters (about 3 tokens) of fixed text come after it" in f.explanation


def test_cl002_per_user_value_before_shared_rules():
    rules = "x" * 4000
    code = f"def build(user_id):\n    system_prompt = f'User {{user_id}}. {rules}'\n"
    [f] = scan_source(code)
    assert f.facts["Changing value"] == "user_id"
    assert f.facts["Changes"] == "per user or conversation"
    assert f.facts["Cacheable content after it"] == "4,002 characters (about 1,000 tokens) of fixed text"


@pytest.mark.parametrize(
    "expr, changing",
    [
        ('"Now: %s" % datetime.now()', "datetime.now()"),
        ('"At {} for {}".format("Acme", uuid.uuid4())', "uuid.uuid4()"),
        ('", ".join([str(uuid.uuid4())])', "str(uuid.uuid4())"),
    ],
)
def test_cl002_changing_value_for_other_string_builders(expr, changing):
    code = (f"import uuid\nfrom datetime import datetime\ndef f(name, history):\n    system_prompt = {expr}\n"
            "    return client.chat(system=system_prompt, messages=history)\n")
    [f] = scan_source(code)
    assert f.facts["Changing value"] == changing


def test_cl001_facts():
    code = "def run():\n    while True:\n        client.messages.create(model='m', max_tokens=5, messages=[])\n"
    [f] = scan_source(code)
    assert f.facts == {
        "Loop": "while True",
        "LLM call in loop": "client.messages.create() at line 3",
        "Exit": "none",
        "Turn/retry limit": "none",
    }


def test_cl001_retry_fact():
    code = (
        "def run():\n    while True:\n        try:\n"
        "            return client.messages.create(model='m', max_tokens=5, messages=[])\n"
        "        except Exception:\n            continue\n"
    )
    [f] = scan_source(code)
    assert f.facts["Exit"].startswith("only when the call succeeds")


def test_cl004_and_cl005_facts():
    code = (
        "def classify(t):\n    return client.messages.create(model='claude-opus-5.5', max_tokens=5, messages=[])\n"
        "SERVERS = ['@playwright/mcp']\n"
    )
    cl004, cl005 = sorted(scan_source(code), key=lambda f: f.rule_id)[-2:]
    assert cl004.facts["Model"] == "claude-opus-5.5"
    assert cl004.facts["Simple task"] == "the function name says 'classify'; the output limit is 5 tokens"
    assert "claude-haiku-4.5" not in cl004.recommended_fix  # no model names that go out of date
    assert cl005.facts == {"Server": "@playwright/mcp"}


def test_findings_have_no_dollar_fields():
    [f] = scan_source("r = client.messages.create(model='m', messages=[])\n")
    dumped = f.model_dump()
    assert not any("usd" in k or "waste" in k or "savings" in k for k in dumped)


# ---------------------------------------------------------------- # costlint: ignore

LINE = "r = client.messages.create(model='m', messages=[])"


@pytest.mark.parametrize(
    "comment, silenced",
    [
        ("# costlint: ignore", True),
        ("# costlint: ignore[CL003]", True),
        ("# costlint: ignore[cl001, cl003]", True),
        ("#costlint:ignore[CL003]", True),
        ("# costlint: ignore[CL001]", False),
        ("# noqa", False),
    ],
)
def test_ignore_comment(comment, silenced):
    findings, ignored = scan_source_counted(f"{LINE}  {comment}\n")
    assert (findings == []) is silenced
    assert ignored == (1 if silenced else 0)


def test_ignore_comment_on_last_line_of_multiline_call():
    code = "r = client.messages.create(\n    model='m',\n    messages=[],\n)  # costlint: ignore[CL003]\n"
    assert scan_source(code) == []


def test_ignore_inside_loop_body_does_not_silence_the_loop():
    code = (
        "def run():\n    while True:\n"
        "        client.run(agent=a, messages=m)\n"
        "        x = 1  # costlint: ignore\n"
    )
    assert [f.rule_id for f in scan_source(code)] == ["CL001"]
    silenced = code.replace("while True:", "while True:  # costlint: ignore[CL001]")
    assert scan_source(silenced) == []


def test_ignore_text_inside_a_string_is_not_a_comment():
    code = f'{LINE[:-1]}, system="# costlint: ignore")\n'
    assert len(scan_source(code)) == 1


# ---------------------------------------------------------------- [tool.costlint]

def write_pyproject(folder, body):
    (folder / "pyproject.toml").write_text(f"[project]\nname = 'x'\n\n[tool.costlint]\n{body}\n")


def test_config_found_from_subdirectory(tmp_path):
    write_pyproject(tmp_path, 'exclude = ["examples"]\nignore = ["cl005"]')
    sub = tmp_path / "src" / "pkg"
    sub.mkdir(parents=True)
    config = load_config(start=sub)
    assert config.source == tmp_path / "pyproject.toml"
    assert config.ignore == {"CL005"}
    assert config.is_excluded(tmp_path / "examples" / "demo.py")
    assert config.is_excluded(tmp_path / "src" / "examples" / "x.py")  # any component
    assert not config.is_excluded(tmp_path / "src" / "pkg" / "agent.py")


def test_pyproject_without_costlint_table_is_skipped(tmp_path):
    write_pyproject(tmp_path, 'ignore = ["CL003"]')
    inner = tmp_path / "inner"
    inner.mkdir()
    (inner / "pyproject.toml").write_text("[project]\nname = 'inner'\n")
    assert load_config(start=inner).ignore == {"CL003"}


def test_no_config_means_defaults(tmp_path):
    config = load_config(start=tmp_path)
    assert config.source is None and config.ignore == set() and config.exclude == []


@pytest.mark.parametrize(
    "pattern, path, excluded",
    [
        ("scripts/*.py", "scripts/run.py", True),
        ("scripts/*.py", "src/scripts/run.py", False),  # patterns with "/" anchor at the root
        ("src/legacy", "src/legacy/old/agent.py", True),
        ("*_demo.py", "pkg/agent_demo.py", True),
        ("examples/", "examples/a.py", True),
    ],
)
def test_exclude_patterns(tmp_path, pattern, path, excluded):
    write_pyproject(tmp_path, f'exclude = ["{pattern}"]')
    assert load_config(start=tmp_path).is_excluded(tmp_path / path) is excluded


@pytest.mark.parametrize(
    "body, message",
    [
        ('ignore = ["CL999"]', "unknown rule"),
        ('exclude = "examples"', "must be a list of strings"),
        ('runs = 5', "unknown [tool.costlint] setting"),
        ('ignore = [', "can't read"),
    ],
)
def test_invalid_config(tmp_path, body, message):
    write_pyproject(tmp_path, body)
    with pytest.raises(ConfigError, match=message.replace("[", r"\[")):
        load_config(start=tmp_path)


# ---------------------------------------------------------------- CLI

LEAKY = "while True:\n    client.messages.create(model='m')\n"


def scan_args(tmp_path, targets=(), **kw):
    ns = argparse.Namespace(
        target_paths=[str(t) for t in targets], files_from=None, runs=None, pricing=None,
        no_ai=True, model=None, out=str(tmp_path / "out"), fail_on_high=False,
        config=None, ignore=None,
    )
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


def read_report(tmp_path):
    return json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))


def test_files_from_nul_separated_with_spaces(tmp_path, monkeypatch):  # CI-5
    monkeypatch.chdir(tmp_path)
    (tmp_path / "my dir").mkdir()
    (tmp_path / "my dir" / "a b.py").write_text(LEAKY)
    (tmp_path / "c.py").write_text(LEAKY)
    listing = tmp_path / "files.txt"
    listing.write_bytes(b"my dir/a b.py\0c.py\0")

    assert cli._handle_scan(scan_args(tmp_path, files_from=str(listing))) == 0
    report = read_report(tmp_path)
    assert report["scanned_files"] == 2
    assert sorted({f["file_path"] for f in report["findings"]}) == ["c.py", "my dir/a b.py"]


def test_parser_requires_paths_or_files_from():
    with pytest.raises(SystemExit):
        cli.main(["scan"])


def test_removed_cost_flags_warn_but_still_scan(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(LEAKY)
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "a.py", "--runs", "50000", "--pricing", "missing.json"])
    assert exc.value.code == 0
    captured = capsys.readouterr()
    assert "--runs and --pricing are ignored" in captured.err
    assert "$" not in captured.out


def test_scan_output_has_facts_and_no_dollars(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("r = client.messages.create(model='gpt-5.5', messages=[])\n")
    with pytest.raises(SystemExit):
        cli.main(["scan", "a.py"])
    out = capsys.readouterr().out
    assert "Model: gpt-5.5" in out and "Output limit: none" in out
    assert "$" not in out and "Waste" not in out


def test_config_ignore_and_exclude_apply_to_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    # ignore wins over enable: an enabled rule can still be ignored.
    write_pyproject(tmp_path, 'exclude = ["generated"]\nignore = ["CL001"]\nenable = ["CL001"]')
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "g.py").write_text(LEAKY)
    (tmp_path / "a.py").write_text(LEAKY)  # CL001 (ignored) + CL003
    assert cli._handle_scan(scan_args(tmp_path, [tmp_path])) == 0
    report = read_report(tmp_path)
    assert report["scanned_files"] == 1
    assert [f["rule_id"] for f in report["findings"]] == ["CL003"]
    assert report["ignored_findings"] == 1
    out = capsys.readouterr().out
    assert "Excluded by settings: 1 file(s)" in out and "Ignored: 1" in out


def test_exclude_applies_to_explicit_files_too(tmp_path, monkeypatch):
    """The GitHub Action and pre-commit pass files one by one; exclude must still apply."""
    monkeypatch.chdir(tmp_path)
    write_pyproject(tmp_path, 'exclude = ["generated"]')
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "g.py").write_text(LEAKY)
    cli._handle_scan(scan_args(tmp_path, [tmp_path / "generated" / "g.py"]))
    assert read_report(tmp_path)["findings"] == []


def test_ignore_flag_adds_rules(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(LEAKY)
    cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py"], ignore="cl001,CL003"))
    assert read_report(tmp_path)["findings"] == []


@pytest.mark.parametrize("kw", [{"ignore": "CL999"}, {"config": "nope.toml"}])
def test_bad_rule_or_config_path_is_an_error(tmp_path, monkeypatch, kw):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(LEAKY)
    assert cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py"], **kw)) == 1


def test_broken_pyproject_is_an_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[tool.costlint\n")
    (tmp_path / "a.py").write_text(LEAKY)
    assert cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py"])) == 1


def test_scanned_file_count_matches_scanner(tmp_path):  # CLI-3
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text("x = 1\n")
    (tmp_path / "test_x.py").write_text("x = 1\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    cli._handle_scan(scan_args(tmp_path, [tmp_path]))
    assert read_report(tmp_path)["scanned_files"] == 1


def test_same_file_given_twice_is_scanned_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(LEAKY)
    cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py", tmp_path], enable="CL001"))
    report = read_report(tmp_path)
    assert report["scanned_files"] == 1 and len(report["findings"]) == 2


def test_pr_comment_shows_relative_path_facts_and_escapes_pipes():  # CLI-4
    f1 = finding("CL003", path="pkg_a/agent.py", title="a | b", facts={"Model": "gpt`5"})
    f2 = finding("CL003", path="pkg_b/agent.py")
    report = ScanReport(scanned_files=2, findings=[f1, f2], ignored_findings=3)
    md = cli._generate_pr_comment(report)
    assert "`pkg_a/agent.py`" in md and "`pkg_b/agent.py`" in md
    assert "a \\| b" in md
    assert "  - Model: `gpt'5`" in md
    assert "(3 ignored)" in md
    assert "$" not in md
    # Every table row has the same number of unescaped pipes as the header
    rows = [line for line in md.splitlines() if line.startswith("| `")]
    header = next(line for line in md.splitlines() if line.startswith("| File"))
    count = lambda s: s.replace("\\|", "").count("|")
    assert all(count(r) == count(header) for r in rows)


def test_report_json_has_no_cost_summary(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(LEAKY)
    cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py"]))
    report = read_report(tmp_path)
    assert "cost_summary" not in report
    assert report["findings"][0]["facts"]


# ---------------------------------------------------------------- --fail-on LEVEL (0.7.0)

def _run_cli(*argv):
    import subprocess, sys
    return subprocess.run([sys.executable, "-m", "costlint", "scan", *argv], capture_output=True, text=True)


CL002_ONLY = (
    "from datetime import datetime\n"
    "def reply(client, history):\n"
    "    system = f'Time: {datetime.now()}. ' + 'You are a support agent. ' * 200\n"
    "    return client.messages.create(model='m', max_tokens=100, system=system, messages=history)\n"
)
CL003_ONLY = (
    "def reply(client, msgs):\n"
    "    return client.chat.completions.create(model='gpt-4o', messages=msgs)\n"
)


def test_cl002_is_medium_and_does_not_fail_on_high(tmp_path):
    f = tmp_path / "agent.py"
    f.write_text(CL002_ONLY, encoding="utf-8")
    from costlint.scanner import scan_source
    assert [x.severity for x in scan_source(CL002_ONLY) if x.rule_id == "CL002"] == ["medium"]
    assert _run_cli(str(f), "--fail-on-high").returncode == 0
    assert _run_cli(str(f), "--fail-on", "high").returncode == 0


def test_fail_on_medium_fails_on_cl002_and_cl003(tmp_path):
    for i, code in enumerate((CL002_ONLY, CL003_ONLY)):
        f = tmp_path / f"agent{i}.py"
        f.write_text(code, encoding="utf-8")
        r = _run_cli(str(f), "--fail-on", "medium")
        assert r.returncode == 1, r.stdout
        assert "medium-or-higher severity findings detected" in r.stdout


def test_fail_on_low_includes_low_severity(tmp_path):
    f = tmp_path / "mcp.py"
    f.write_text('SERVERS = {"browser": {"command": "npx", "args": ["@playwright/mcp@latest"]}}\n', encoding="utf-8")
    assert _run_cli(str(f), "--fail-on", "medium").returncode == 0
    assert _run_cli(str(f), "--fail-on", "low").returncode == 1


def test_fail_on_rejects_unknown_level(tmp_path):
    f = tmp_path / "a.py"
    f.write_text("x = 1\n", encoding="utf-8")
    assert _run_cli(str(f), "--fail-on", "critical").returncode == 2


def test_low_confidence_cl001_does_not_fail_on_medium_without_strict(tmp_path):
    f = tmp_path / "loop.py"
    f.write_text(
        "def run(client, msgs):\n"
        "    while True:\n"
        "        r = client.chat.completions.create(model='m', messages=msgs, max_tokens=50)\n"
        "        msgs.append(r)\n",
        encoding="utf-8",
    )
    r = _run_cli(str(f), "--enable", "CL001", "--fail-on", "medium")
    assert r.returncode == 0, r.stdout
    assert _run_cli(str(f), "--enable", "CL001", "--fail-on", "medium", "--strict").returncode == 1
