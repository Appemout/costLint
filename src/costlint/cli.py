"""CLI interface for CostLint scanning and reporting."""

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path

from . import __version__
from .estimator import DEFAULT_ASSUMPTIONS, estimate_costs, load_assumptions
from .models import ScanReport
from .patcher import generate_patch
from .scanner import iter_python_files, scan_path

ILLUSTRATIVE_NOTE = "Illustrative estimate based on generic token prices; see docs/COST_MODEL.md."
TABLE_WIDTH = 100
# Patches need somewhere to go, so live (AI) mode writes here when --out isn't given.
DEFAULT_PATCH_DIR = "costlint_out"


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="costlint",
        description="CostLint - Pre-merge AI token cost & loop safety linter",
    )
    parser.add_argument("--version", action="version", version=f"costlint {__version__}")
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    scan_parser = subparsers.add_parser("scan", help="Scan Python files for cost leaks")
    scan_parser.add_argument(
        "target_paths",
        nargs="*",
        help="Python file(s) or directory/directories to scan",
    )
    scan_parser.add_argument(
        "--files-from",
        metavar="FILE",
        help="Read paths to scan from FILE (NUL- or newline-separated; '-' for stdin)",
    )
    scan_parser.add_argument(
        "--runs",
        type=_positive_int,
        default=25_000,
        help="Estimated runs per month (default: 25000)",
    )
    scan_parser.add_argument(
        "--pricing",
        metavar="JSON",
        help="JSON file overriding cost-model assumptions (see docs/COST_MODEL.md)",
    )
    scan_parser.add_argument(
        "--fix",
        action="store_true",
        help=(
            "Generate fixes with the Copilot SDK (sends each affected file to Copilot) and "
            f"write patches to --out or ./{DEFAULT_PATCH_DIR}. Without it, nothing leaves "
            "your machine and no files are written"
        ),
    )
    scan_parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Scan only, no AI (the default; kept for compatibility)",
    )
    scan_parser.add_argument(
        "--model",
        type=str,
        help="Copilot model for --fix (default: claude-haiku-4.5 or $COSTLINT_MODEL)",
    )
    scan_parser.add_argument(
        "--out",
        type=str,
        default=None,
        help=(
            "Save report.json and pr_comment.md (and --fix patches) to this directory. "
            "Without it, results are only printed to the terminal"
        ),
    )
    scan_parser.add_argument(
        "--fail-on-high",
        action="store_true",
        help="Exit with code 1 if any high-severity findings exist",
    )

    ui_parser = subparsers.add_parser("ui", help='Open the web UI in your browser (needs "costlint[ui]")')
    ui_parser.add_argument("--port", type=int, default=8501, help="Port to serve the UI on (default: 8501)")
    return parser


def _make_console_safe() -> None:
    """Never crash on characters the console can't encode (e.g. cp1252 on Windows)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass  # not a TextIOWrapper (e.g. captured in tests)


def main(argv: list[str] | None = None):
    """Main CLI entry point."""
    _make_console_safe()
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        parser.print_help()
        sys.exit(0)

    if args.command == "scan":
        if not args.target_paths and not args.files_from:
            parser.error("scan: give at least one path or --files-from")
        if args.fix and args.no_ai:
            parser.error("scan: --fix and --no-ai can't be used together")
        sys.exit(_handle_scan(args))
    if args.command == "ui":
        sys.exit(_handle_ui(args))


def _handle_ui(args) -> int:
    """Run the bundled Streamlit app."""
    try:
        import streamlit  # noqa: F401
    except ImportError:
        print('Error: the UI needs Streamlit. Install it with: pip install "costlint[ui]"', file=sys.stderr)
        return 1
    app = Path(__file__).with_name("app.py")
    cmd = [sys.executable, "-m", "streamlit", "run", str(app), "--server.port", str(args.port)]
    print(f"Starting CostLint UI on http://localhost:{args.port} (Ctrl+C to stop)")
    try:
        return subprocess.call(cmd)
    except KeyboardInterrupt:
        return 0


def _read_files_from(source: str) -> list[str]:
    data = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    separator = "\0" if "\0" in data else "\n"
    return [p.strip("\r\n") for p in data.split(separator) if p.strip()]


def _handle_scan(args) -> int:
    """Handle the scan command."""
    raw_paths = list(args.target_paths or [])
    if getattr(args, "files_from", None):
        try:
            raw_paths += _read_files_from(args.files_from)
        except OSError as e:
            print(f"Error: cannot read --files-from: {e}", file=sys.stderr)
            return 1
    if not raw_paths:
        print("No paths to scan.")
    target_paths = [Path(p) for p in raw_paths]

    for target_path in target_paths:
        if not target_path.exists():
            print(f"Error: Path does not exist: {target_path}", file=sys.stderr)
            return 1

    assumptions = DEFAULT_ASSUMPTIONS
    if getattr(args, "pricing", None):
        try:
            assumptions = load_assumptions(args.pricing)
        except (OSError, ValueError) as e:
            print(f"Error: invalid --pricing file: {e}", file=sys.stderr)
            return 1

    if len(target_paths) <= 5:
        print(f"Scanning: {', '.join(str(p) for p in target_paths)}")
    else:
        print(f"Scanning: {len(target_paths)} paths")
    print(f"Estimated runs/month: {args.runs:,}")
    print()

    # Display paths are relative to the scanned directory (single dir) or the CWD.
    if len(target_paths) == 1 and target_paths[0].is_dir():
        scan_root = target_paths[0]
    else:
        scan_root = Path.cwd()

    all_findings = []
    for target_path in target_paths:
        all_findings.extend(scan_path(str(target_path)))

    print(f"Found {len(all_findings)} cost leak findings")

    # Group by the real on-disk path *before* file_path is rewritten for display,
    # so the patcher can still open the source file (CLI-2).
    findings_by_source: dict[str, list] = {}
    for finding in all_findings:
        findings_by_source.setdefault(finding.file_path, []).append(finding)

    for finding in all_findings:
        try:
            finding.file_path = Path(finding.file_path).resolve().relative_to(scan_root.resolve()).as_posix()
        except ValueError:
            pass  # outside scan_root: keep as given

    findings, cost_summary = estimate_costs(all_findings, runs_per_month=args.runs, assumptions=assumptions)

    patches = []
    fix = getattr(args, "fix", False) and not getattr(args, "no_ai", False)
    if fix and findings:
        print(f"Generating fixes with Copilot (sending {len(findings_by_source)} file(s) to the Copilot SDK)...")
        patches = asyncio.run(_generate_patches_async(findings_by_source, args.model))
        print(f"Generated {len(patches)} patches")

    scanned_files = len({p.resolve() for t in target_paths for p in iter_python_files(t)})
    report = ScanReport(
        scanned_files=scanned_files,
        findings=findings,
        cost_summary=cost_summary,
        patches=patches,
    )

    _print_summary_table(report)

    # Like other linters, only write files when asked: --out, or --fix (whose patches
    # need somewhere to go).
    out = getattr(args, "out", None) or (DEFAULT_PATCH_DIR if patches else None)
    if out:
        out_dir = Path(out)
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_report_files(report, out_dir)
        print()
        print(f"Reports written to: {out_dir}")
    elif findings:
        print()
        print("Tip: add --out DIR to save report.json and pr_comment.md, or --fix to generate fixes with Copilot.")

    if args.fail_on_high:
        high_findings = [f for f in findings if f.severity == "high"]
        if high_findings:
            print()
            print(f"FAIL: {len(high_findings)} high-severity findings detected")
            return 1
    return 0


async def _generate_patches_async(findings_by_source: dict[str, list], model: str | None):
    """Generate one patch per file (CLI-1).

    Args:
        findings_by_source: maps the real on-disk path to that file's findings. The
            findings' own ``file_path`` is the display path used in reports.
    """
    patches = []
    for source_path, file_findings in findings_by_source.items():
        display_path = file_findings[0].file_path
        try:
            with open(source_path, "r", encoding="utf-8") as file:
                source_code = file.read()

            patch = await generate_patch(
                display_path,
                source_code,
                file_findings,
                model=model,
                dry_run=False,  # Live mode
            )
            patches.append(patch)
        except Exception as e:
            print(f"WARNING: Error generating patch for {display_path}: {e}", file=sys.stderr)

    return patches


def _patch_output_stem(display_path: str) -> str:
    """Turn a display path into a unique flat file stem: pkg/a/agent.py -> pkg__a__agent."""
    path = Path(display_path)
    parts = [p for p in path.with_suffix("").parts if p not in ("", ".", "..", path.anchor)]
    return "__".join(parts) or "patch"


def _print_summary_table(report: ScanReport):
    """Print a readable summary table to console."""
    print("=" * TABLE_WIDTH)
    print("COSTLINT SCAN RESULTS")
    print("=" * TABLE_WIDTH)
    print()
    print(f"Scanned Files: {report.scanned_files}")
    print(f"Findings: {len(report.findings)}")
    print()

    if not report.findings:
        print("No cost leaks detected!")
        print()
        return

    file_width = min(max(max(len(f.file_path) for f in report.findings), 15), 40)
    print("COST LEAK FINDINGS:")
    print("-" * TABLE_WIDTH)
    print(f"{'Rule':<7} {'Severity':<8} {'Line':<6} {'File':<{file_width}} {'Title':<28} {'Waste/mo':>10}")
    print("-" * TABLE_WIDTH)

    badges = {"high": "[HIGH]", "medium": "[MED]", "low": "[LOW]"}
    for f in report.findings:
        file_path = f.file_path if len(f.file_path) <= file_width else "..." + f.file_path[-(file_width - 3):]
        print(
            f"{f.rule_id:<7} {badges.get(f.severity, '[?]'):<8} {f.line_number:<6} "
            f"{file_path:<{file_width}} {f.title[:28]:<28} ${f.estimated_monthly_waste_usd:>9.2f}"
        )

    s = report.cost_summary
    print()
    print("=" * TABLE_WIDTH)
    print("ESTIMATED COST OF DETECTED LEAKS (per month)")
    print("=" * TABLE_WIDTH)
    print(f"Estimated waste:           ${s.estimated_monthly_waste_usd:>10.2f}")
    print(f"Recoverable with fixes:    ${s.estimated_monthly_recoverable_usd:>10.2f}  ({s.recoverable_percentage:.1f}%)")
    print(f"Remaining after fixes:     ${s.estimated_monthly_residual_usd:>10.2f}")
    print(ILLUSTRATIVE_NOTE)
    print("=" * TABLE_WIDTH)


def _write_report_files(report: ScanReport, out_dir: Path, target_paths: list | None = None):
    """Write report files (JSON, markdown, patches)."""
    with open(out_dir / "report.json", "w", encoding="utf-8") as f:
        f.write(report.model_dump_json(indent=2))

    with open(out_dir / "pr_comment.md", "w", encoding="utf-8") as f:
        f.write(_generate_pr_comment(report))

    for patch in report.patches:
        stem = _patch_output_stem(patch.file_path)
        with open(out_dir / (stem + ".patch"), "w", encoding="utf-8") as f:
            f.write(patch.unified_diff)
        with open(out_dir / (stem + "_patched.py"), "w", encoding="utf-8") as f:
            f.write(patch.patched_code)


def _md_cell(text: str) -> str:
    """Make text safe for a Markdown table cell."""
    return str(text).replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _generate_pr_comment(report: ScanReport) -> str:
    """Generate a GitHub PR comment in markdown."""
    comment = "## CostLint Analysis Results\n\n"

    if not report.findings:
        comment += f"✓ No cost leaks detected in {report.scanned_files} scanned file(s).\n"
        return comment

    s = report.cost_summary
    comment += f"**Findings:** {len(report.findings)} cost leak(s) detected\n\n"

    comment += "### Estimated Cost of Detected Leaks\n\n"
    comment += "| Metric | Per month |\n"
    comment += "|--------|-----------|\n"
    comment += f"| Estimated waste | ${s.estimated_monthly_waste_usd:,.2f} |\n"
    comment += f"| Recoverable with fixes | ${s.estimated_monthly_recoverable_usd:,.2f} ({s.recoverable_percentage:.1f}%) |\n"
    comment += f"| Remaining after fixes | ${s.estimated_monthly_residual_usd:,.2f} |\n"
    comment += f"\n<sub>{ILLUSTRATIVE_NOTE} Assumes {s.runs_per_month:,} runs/month.</sub>\n\n"

    comment += "### Detected Issues\n\n"
    comment += "| File | Rule | Severity | Line | Title | Waste/mo | Fix |\n"
    comment += "|------|------|----------|------|-------|----------|-----|\n"
    severity_label = {"high": "HIGH", "medium": "MED", "low": "LOW"}
    for f in report.findings:
        comment += (
            f"| `{_md_cell(f.file_path)}` | {f.rule_id} | {severity_label.get(f.severity, '?')} | "
            f"{f.line_number} | {_md_cell(f.title)} | ${f.estimated_monthly_waste_usd:,.2f} | "
            f"{_md_cell(f.recommended_fix)} |\n"
        )

    comment += "\n### Recommendations\n\n"
    for f in report.findings:
        comment += f"- **{f.rule_id}** (`{f.file_path}`, line {f.line_number}): {f.explanation}\n"
        comment += f"  - Fix: {f.recommended_fix}\n"

    comment += "\n---\n"
    comment += "*CostLint — Pre-merge AI token cost & loop safety linter*\n"
    return comment


if __name__ == "__main__":
    main()
