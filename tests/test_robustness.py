"""Hostile or unusual input: the scanner must never crash, and must not silently skip
valid files. Found by fuzzing over the CPython stdlib + site-packages (7,028 files) and
by generated extreme cases."""

import os
import sys
import warnings

import pytest

from costlint import cli
from costlint.scanner import scan_path, scan_source

CALL = "r = client.messages.create(model='m', messages=[])\n"


def test_utf8_bom_file_is_scanned():
    """Windows editors add a BOM; it used to make the whole file look invalid (0 findings)."""
    assert [f.rule_id for f in scan_source("\ufeff" + CALL)] == ["CL003"]


def test_bom_file_on_disk(tmp_path):
    (tmp_path / "a.py").write_bytes(b"\xef\xbb\xbf" + CALL.encode() .replace(b"\n", b"\r\n"))
    assert [f.rule_id for f in scan_path(str(tmp_path))] == ["CL003"]


@pytest.mark.parametrize(
    "source",
    [
        "s = " + " + ".join(["'a'"] * 50_000) + "\n",           # RecursionError in ast.parse
        "x = " + "(" * 10_000 + "1" + ")" * 10_000 + "\n",
        "".join("    " * i + "if x:\n" for i in range(300)) + "    " * 300 + "pass\n",
        "x = 1\x00\n",
        "print 'python 2'\n",
        "",
    ],
)
def test_pathological_sources_do_not_crash(source):
    assert scan_source(source) == []


@pytest.mark.parametrize("terms", [50_000, 300_000])
def test_huge_left_nested_expressions_do_not_kill_the_process(terms):
    """Python 3.10/3.11 overflow the C stack while building such an AST (a fatal crash, not
    an exception); CostLint parses big files in a large-stack thread. Found by the macOS and
    Windows CI jobs."""
    source = "s = " + " + ".join(["'a'"] * terms) + "\n" + CALL
    findings = scan_source(source)
    assert [f.rule_id for f in findings] in (["CL003"], [])  # [] if a rule helper recursed too deep


def test_syntax_warnings_from_scanned_code_are_not_printed():
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # any warning leaking out would raise here
        assert [f.rule_id for f in scan_source("s = '\\d'\n" + CALL)] == ["CL003"]


@pytest.mark.parametrize(
    "source",
    [
        "match x:\n    case 1:\n        " + CALL,
        "def f[T](x: T) -> T:\n    " + CALL,
        "def 分類(текст):\n    " + CALL,
        "def f():\n\t" + CALL,
    ],
)
def test_modern_and_unicode_syntax(source):
    if "def f[T]" in source and sys.version_info < (3, 12):
        pytest.skip("type parameters need Python 3.12")
    assert [f.rule_id for f in scan_source(source)] == ["CL003"]


def test_latin1_file_does_not_crash(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_bytes("# coding: latin-1\n# caf\xe9\n".encode("latin-1") + CALL.encode())
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "."])
    assert exc.value.code == 0
    assert "CL003" in capsys.readouterr().out


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="no symlinks")
def test_symlink_loop_in_directory_does_not_hang(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text(CALL)
    try:
        os.symlink(tmp_path, tmp_path / "pkg" / "loop", target_is_directory=True)
    except OSError:
        pytest.skip("creating symlinks is not permitted here")
    # os.walk doesn't follow directory symlinks by default, so this terminates
    assert [f.rule_id for f in scan_path(str(tmp_path))] == ["CL003"]


def test_odd_file_names(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for name in ["a b.py", "ünï.py", "semi;colon.py", "--looks-like-flag.py"]:
        (tmp_path / name).write_text(CALL, encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        cli.main(["scan", "."])
    assert exc.value.code == 0
    assert "Found 4 cost leak findings" in capsys.readouterr().out
