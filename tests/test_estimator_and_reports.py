"""Tests for the cost model (EST-1..3), --pricing, --files-from (CI-5) and report output (CLI-3, CLI-4)."""

import argparse
import json

import pytest

from costlint import cli
from costlint.estimator import estimate_costs, load_assumptions
from costlint.models import CostSummary, Finding, ScanReport

RUNS = 25_000


def finding(rule_id: str, path: str = "a.py", **kw) -> Finding:
    base = dict(
        rule_id=rule_id, title="t", severity="medium", file_path=path, line_number=1,
        end_line_number=1, snippet="s", explanation="e", recommended_fix="f",
    )
    base.update(kw)
    return Finding(**base)


# ---------------------------------------------------------------- formulas (hand-computed)

@pytest.mark.parametrize(
    "rule_id, waste, recoverable",
    [
        # 1% of runs x (30k in @ $2/M + 3k out @ $10/M) = 250 x $0.09; 70% recoverable
        ("CL001", 22.50, 15.75),
        # 3,500 tokens @ $2/M x 25k runs; 85% cache discount
        ("CL002", 175.00, 148.75),
        # (900 - 250) excess output tokens @ $10/M x 25k runs; cap removes all of it (EST-2)
        ("CL003", 162.50, 162.50),
        # flagship (1.5k @ $4 + 300 @ $20)/M = $0.012/run; lightweight $0.0003/run (EST-3: no 0.97)
        ("CL004", 300.00, 292.50),
        # 10% of runs x 85k excess input tokens @ $2/M
        ("CL005", 425.00, 425.00),
    ],
)
def test_rule_formulas(rule_id, waste, recoverable):
    [f], _ = estimate_costs([finding(rule_id)], runs_per_month=RUNS)
    assert f.estimated_monthly_waste_usd == pytest.approx(waste)
    assert f.estimated_monthly_savings_usd == pytest.approx(recoverable)


def test_summary_fields_and_deprecated_aliases():  # EST-1
    _, s = estimate_costs([finding("CL002"), finding("CL004")], runs_per_month=RUNS)
    assert s.estimated_monthly_waste_usd == pytest.approx(475.0)
    assert s.estimated_monthly_recoverable_usd == pytest.approx(441.25)
    assert s.estimated_monthly_residual_usd == pytest.approx(33.75)
    assert s.recoverable_percentage == pytest.approx(441.25 / 475 * 100)
    # Old names still readable and still present in JSON output
    assert s.estimated_current_monthly_usd == s.estimated_monthly_waste_usd
    assert s.estimated_optimized_monthly_usd == s.estimated_monthly_residual_usd
    dumped = json.loads(s.model_dump_json())
    assert dumped["estimated_monthly_savings_usd"] == pytest.approx(441.25)
    assert dumped["savings_percentage"] == pytest.approx(s.recoverable_percentage)


# ---------------------------------------------------------------- --pricing

def test_pricing_override(tmp_path):
    p = tmp_path / "pricing.json"
    p.write_text(json.dumps({
        "pricing_per_million_tokens": {"standard": {"input": 1.0, "output": 5.0}},
        "rules": {"CL003": {"capped_output_tokens": 400}},
    }))
    model = load_assumptions(p)
    [f], _ = estimate_costs([finding("CL003")], runs_per_month=RUNS, assumptions=model)
    assert f.estimated_monthly_waste_usd == pytest.approx(500 * 5.0 / 1e6 * RUNS)


def test_pricing_custom_tier(tmp_path):
    p = tmp_path / "pricing.json"
    p.write_text(json.dumps({
        "pricing_per_million_tokens": {"mine": {"input": 1.0, "output": 1.0}},
        "rules": {"CL004": {"to_tier": "mine"}},
    }))
    assert load_assumptions(p)["rules"]["CL004"]["to_tier"] == "mine"


@pytest.mark.parametrize(
    "override, message",
    [
        ({"rules": {"CL003": {"capped_output_tokenz": 1}}}, "Unknown assumption"),
        ({"rules": {"CL003": {"capped_output_tokens": -5}}}, "non-negative"),
        ({"rules": {"CL004": {"to_tier": "nope"}}}, "unknown tier"),
        ({"pricing_per_million_tokens": {"x": {"input": 1}}}, "needs 'input' and 'output'"),
    ],
)
def test_pricing_validation(tmp_path, override, message):
    p = tmp_path / "pricing.json"
    p.write_text(json.dumps(override))
    with pytest.raises(ValueError, match=message):
        load_assumptions(p)


# ---------------------------------------------------------------- CLI

LEAKY = "while True:\n    client.messages.create(model='m')\n"


def scan_args(tmp_path, targets=(), **kw):
    ns = argparse.Namespace(
        target_paths=[str(t) for t in targets], files_from=None, runs=RUNS, pricing=None,
        no_ai=True, model=None, out=str(tmp_path / "out"), fail_on_high=False,
    )
    for k, v in kw.items():
        setattr(ns, k, v)
    return ns


def test_files_from_nul_separated_with_spaces(tmp_path, monkeypatch):  # CI-5
    monkeypatch.chdir(tmp_path)
    (tmp_path / "my dir").mkdir()
    (tmp_path / "my dir" / "a b.py").write_text(LEAKY)
    (tmp_path / "c.py").write_text(LEAKY)
    listing = tmp_path / "files.txt"
    listing.write_bytes(b"my dir/a b.py\0c.py\0")

    assert cli._handle_scan(scan_args(tmp_path, files_from=str(listing))) == 0
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert report["scanned_files"] == 2
    assert sorted({f["file_path"] for f in report["findings"]}) == ["c.py", "my dir/a b.py"]


def test_parser_requires_paths_or_files_from():
    with pytest.raises(SystemExit):
        cli.main(["scan"])


def test_invalid_pricing_file_returns_error(tmp_path):
    (tmp_path / "a.py").write_text("x = 1\n")
    bad = tmp_path / "p.json"
    bad.write_text('{"rules": {"CL999": {}}}')
    assert cli._handle_scan(scan_args(tmp_path, [tmp_path / "a.py"], pricing=str(bad))) == 1


def test_scanned_file_count_matches_scanner(tmp_path):  # CLI-3
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "t.py").write_text("x = 1\n")
    (tmp_path / "test_x.py").write_text("x = 1\n")
    (tmp_path / "app.py").write_text("x = 1\n")
    cli._handle_scan(scan_args(tmp_path, [tmp_path]))
    report = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert report["scanned_files"] == 1


def test_pr_comment_shows_relative_path_and_escapes_pipes():  # CLI-4
    f1 = finding("CL003", path="pkg_a/agent.py", recommended_fix="use a | b")
    f2 = finding("CL003", path="pkg_b/agent.py")
    findings, summary = estimate_costs([f1, f2], runs_per_month=RUNS)
    report = ScanReport(scanned_files=2, findings=findings, cost_summary=summary)
    md = cli._generate_pr_comment(report)
    assert "`pkg_a/agent.py`" in md and "`pkg_b/agent.py`" in md
    assert "use a \\| b" in md
    assert "Estimated waste" in md and "Illustrative estimate" in md
    # Every table row has the same number of unescaped pipes as the header
    rows = [line for line in md.splitlines() if line.startswith("| `")]
    header = next(line for line in md.splitlines() if line.startswith("| File"))
    count = lambda s: s.replace("\\|", "").count("|")
    assert all(count(r) == count(header) for r in rows)


def test_empty_summary():
    _, s = estimate_costs([])
    assert isinstance(s, CostSummary)
    assert s.estimated_monthly_waste_usd == 0 and s.recoverable_percentage == 0
