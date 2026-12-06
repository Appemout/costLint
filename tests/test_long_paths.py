r"""Files whose full path is 260 characters or more are read on Windows even when long paths
aren't enabled for the system (the default there)."""

import os
import sys
from pathlib import Path

import pytest

from costlint import cli
from costlint.scanner import read_source, scan_path

LEAKY = "from openai import OpenAI\nclient = OpenAI()\nclient.chat.completions.create(model='gpt-5.5', messages=[])\n"
LONG_PREFIX = "\\\\?\\" if os.name == "nt" else ""


def _long_file(tmp_path: Path) -> Path:
    r"""A leaky file whose full path is over 260 characters, created through the \\?\ prefix
    so this works whatever the system's long-path setting is."""
    folder = tmp_path
    while len(str(folder)) < 230:
        folder = folder / ("d" * 40)
    path = folder / ("agent_" + "x" * 40 + ".py")
    assert len(str(path)) >= 260
    os.makedirs(LONG_PREFIX + str(folder), exist_ok=True)
    with open(LONG_PREFIX + str(path), "w", encoding="utf-8") as f:
        f.write(LEAKY)
    return path


def test_read_source_reads_a_long_path(tmp_path):
    assert read_source(_long_file(tmp_path)) == LEAKY


def test_scan_reports_findings_in_a_long_path(tmp_path, capsys):
    _long_file(tmp_path)
    assert [f.rule_id for f in scan_path(str(tmp_path))] == ["CL003"]
    with pytest.raises(SystemExit):
        cli.main(["scan", str(tmp_path), "--out", str(tmp_path / "rep")])
    out = capsys.readouterr().out
    assert "Found 1 cost leak finding" in out
    assert "Not checked" not in out


def test_missing_file_still_raises(tmp_path):
    with pytest.raises(OSError):
        read_source(tmp_path / "missing.py")


@pytest.mark.skipif(sys.platform != "win32", reason=r"the \\?\ retry is Windows-only")
def test_unc_path_is_not_retried():
    with pytest.raises(OSError):
        read_source(Path(r"\\nonexistent-host-xyz\share\a.py"))
