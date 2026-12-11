"""Regression tests for Phase 1 fixes (APP-1, CLI-1, CLI-2). Offline: the patcher is faked."""

import argparse

import pytest

from costlint import cli
from costlint.models import PatchResult

LEAKY = '''
from openai import OpenAI
client = OpenAI()

def classify(text):
    return client.chat.completions.create(model="claude-opus-5.5", messages=[])
'''


def test_patch_result_accepts_error_mode():
    """APP-1: the Streamlit error handler builds PatchResult(mode="error")."""
    result = PatchResult(
        mode="error",
        file_path="<input>",
        original_code="x = 1",
        patched_code="x = 1",
        unified_diff="",
        syntax_valid=False,
        agent_notes="boom",
    )
    assert result.mode == "error"


def _scan_args(targets, out_dir):
    return argparse.Namespace(
        target_paths=[str(t) for t in targets],
        runs=25_000,
        no_ai=False,
        fix=True,
        model=None,
        out=None if out_dir is None else str(out_dir),
        fail_on_high=False,
    )


@pytest.fixture
def fake_patcher(monkeypatch):
    calls = []

    async def fake_generate_patch(file_path, source_code, findings, model=None, dry_run=False):
        calls.append({"file_path": file_path, "source_code": source_code, "findings": findings})
        return PatchResult(
            mode="copilot_sdk",
            file_path=file_path,
            original_code=source_code,
            patched_code=source_code,
            unified_diff="",
            syntax_valid=True,
        )

    monkeypatch.setattr(cli, "generate_patch", fake_generate_patch)
    return calls


def test_live_patching_covers_every_file_from_directory_scan(tmp_path, monkeypatch, fake_patcher):
    """CLI-1 + CLI-2: scanning a directory from a different CWD patches each leaky file once,
    reading source from the real path even though findings display relative paths."""
    project = tmp_path / "project"
    (project / "pkg_a").mkdir(parents=True)
    (project / "pkg_b").mkdir()
    (project / "pkg_a" / "agent.py").write_text(LEAKY, encoding="utf-8")
    (project / "pkg_b" / "agent.py").write_text(LEAKY + "\n# second\n", encoding="utf-8")

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    exit_code = cli._handle_scan(_scan_args([project], tmp_path / "out"))

    assert exit_code == 0
    assert len(fake_patcher) == 2, "every file with findings should be patched"
    patched_sources = sorted(c["source_code"] for c in fake_patcher)
    assert patched_sources == sorted([LEAKY, LEAKY + "\n# second\n"])
    # Each call only gets the findings for its own file
    for call in fake_patcher:
        assert {f.file_path for f in call["findings"]} == {call["file_path"]}
    # Same-named files in different dirs must not overwrite each other's patch output
    assert len(list((tmp_path / "out").glob("*.patch"))) == 2


def test_no_ai_skips_patching(tmp_path, fake_patcher):
    target = tmp_path / "agent.py"
    target.write_text(LEAKY, encoding="utf-8")
    args = _scan_args([target], tmp_path / "out")
    args.no_ai = True

    assert cli._handle_scan(args) == 0
    assert fake_patcher == []


def test_package_version_matches_pyproject():
    """Releases tag vX.Y.Z from pyproject; __version__ must agree (see docs/RELEASING.md)."""
    import re
    from pathlib import Path

    import costlint

    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    version = re.search(r'^version = "([^"]+)"', pyproject, re.M).group(1)
    assert costlint.__version__ == version


# ---------------------------------------------------------------- 0.3.1 CLI behaviour

LEAKY = 'r = client.chat.completions.create(model="m", messages=[])\n'


def test_no_ai_scan_without_out_writes_no_files(tmp_path, monkeypatch, capsys):
    """Like ruff/eslint: a plain scan prints to the terminal and leaves the project untouched."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LEAKY)
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "agent.py", "--no-ai"])
    assert exc.value.code == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["agent.py"]
    out = capsys.readouterr().out
    assert "CL003" in out and "Tip: add --out DIR" in out


def test_out_writes_reports(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LEAKY)
    with pytest.raises(SystemExit):
        cli.main(["scan", "agent.py", "--no-ai", "--out", "rep"])
    assert {p.name for p in (tmp_path / "rep").iterdir()} == {"report.json", "pr_comment.md"}


def test_fail_on_high_still_writes_reports_before_failing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text("while True:\n    client.run(agent=a, messages=m)\n")
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "agent.py", "--no-ai", "--enable", "CL001", "--fail-on-high", "--strict", "--out", "rep"])
    assert exc.value.code == 1 and (tmp_path / "rep" / "pr_comment.md").exists()


def test_low_confidence_high_findings_do_not_fail_without_strict(tmp_path, monkeypatch, capsys):
    """CL001 is low-confidence: it is reported but doesn't block (Google Tricorder approach)."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text("while True:\n    client.run(agent=a, messages=m)\n")
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "agent.py", "--enable", "CL001", "--fail-on-high", "--out", "rep"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "CL001" in out and "don't fail the check" in out
    report = __import__("json").loads((tmp_path / "rep" / "report.json").read_text())
    cl001 = next(f for f in report["findings"] if f["rule_id"] == "CL001")
    assert cl001["confidence"] == "low" and cl001["blocking"] is False
    assert "low (not blocking)" in (tmp_path / "rep" / "pr_comment.md").read_text(encoding="utf-8")


def test_strict_setting_in_pyproject_makes_low_confidence_block(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[tool.costlint]\nstrict = true\nenable = ["CL001"]\n')
    (tmp_path / "agent.py").write_text("while True:\n    client.run(agent=a, messages=m)\n")
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "agent.py", "--fail-on-high"])
    assert exc.value.code == 1


def test_confidence_levels_per_rule():
    from costlint.scanner import RULE_CONFIDENCE, scan_source
    [f] = scan_source("r = client.messages.create(model='m', messages=[])\n")
    assert f.confidence == "medium" == RULE_CONFIDENCE["CL003"]
    assert RULE_CONFIDENCE["CL001"] == "low"


def test_live_mode_without_out_puts_patches_in_default_dir(tmp_path, monkeypatch, fake_patcher):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LEAKY)
    args = _scan_args([tmp_path / "agent.py"], None)
    assert cli._handle_scan(args) == 0
    assert list((tmp_path / cli.DEFAULT_PATCH_DIR).glob("*.patch"))


def test_version_flag(capsys):
    import costlint

    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert capsys.readouterr().out.strip() == f"costlint {costlint.__version__}"


def test_ui_without_streamlit_explains_how_to_install(monkeypatch, capsys):
    import sys

    monkeypatch.setitem(sys.modules, "streamlit", None)  # makes `import streamlit` fail
    with pytest.raises(SystemExit) as exc:
        cli.main(["ui"])
    assert exc.value.code == 1
    assert 'pip install "costlint[ui]"' in capsys.readouterr().err


def test_ui_runs_the_bundled_app(monkeypatch):
    import sys
    import types

    monkeypatch.setitem(sys.modules, "streamlit", types.ModuleType("streamlit"))
    calls = []
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd: calls.append(cmd) or 0)
    with pytest.raises(SystemExit) as exc:
        cli.main(["ui", "--port", "9000"])
    assert exc.value.code == 0
    cmd = calls[0]
    assert cmd[1:4] == ["-m", "streamlit", "run"] and cmd[-2:] == ["--server.port", "9000"]
    from pathlib import Path

    assert Path(cmd[4]).name == "app.py" and Path(cmd[4]).exists()


def test_bundled_demo_matches_sample():
    """The UI's pre-loaded demo (package data) must stay identical to samples/bad_support_agent.py."""
    from importlib.resources import files
    from pathlib import Path

    bundled = files("costlint").joinpath("data/demo_agent.py").read_text(encoding="utf-8")
    sample = (Path(__file__).parent.parent / "samples" / "bad_support_agent.py").read_text(encoding="utf-8")
    assert bundled == sample


# ---------------------------------------------------------------- terminal-only by default

def test_default_scan_writes_nothing_and_never_calls_ai(tmp_path, monkeypatch, fake_patcher, capsys):
    """`costlint scan .` with no flags: terminal output only, no files, no Copilot."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LEAKY)
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "."])
    assert exc.value.code == 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["agent.py"]
    assert fake_patcher == []  # the patcher was never called
    assert "CL003" in capsys.readouterr().out


def test_fix_generates_patches_into_default_dir(tmp_path, monkeypatch, fake_patcher):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "agent.py").write_text(LEAKY)
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "agent.py", "--fix"])
    assert exc.value.code == 0
    assert len(fake_patcher) == 1
    assert list((tmp_path / cli.DEFAULT_PATCH_DIR).glob("*.patch"))


def test_fix_and_no_ai_conflict(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", ".", "--fix", "--no-ai"])
    assert exc.value.code == 2
    assert "--fix and --no-ai" in capsys.readouterr().err
