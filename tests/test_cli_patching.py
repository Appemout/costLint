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
        model=None,
        out=str(out_dir),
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
