"""CLI interface for CostLint scanning and reporting."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from .scanner import scan_path
from .estimator import estimate_costs
from .patcher import generate_patch
from .models import ScanReport


def main():
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="costlint",
        description="CostLint — Pre-merge AI token cost & loop safety linter",
    )

    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # Scan subcommand
    scan_parser = subparsers.add_parser(
        "scan", help="Scan Python files for cost leaks"
    )
    scan_parser.add_argument(
        "target_paths",
        nargs="+",
        help="Python file(s) or directory/directories to scan",
    )
    scan_parser.add_argument(
        "--runs",
        type=int,
        default=25_000,
        help="Estimated runs per month (default: 25000)",
    )
    scan_parser.add_argument(
        "--no-ai",
        action="store_true",
        help="Scan only, no AI refactoring (0 credits, dry-run mode)",
    )
    scan_parser.add_argument(
        "--model",
        type=str,
        help="Copilot model to use for patching (default: lightweight tier)",
    )
    scan_parser.add_argument(
        "--out",
        type=str,
        default="./costlint_out",
        help="Output directory for reports and patches (default: ./costlint_out)",
    )
    scan_parser.add_argument(
        "--fail-on-high",
        action="store_true",
        help="Exit with code 1 if any high-severity findings exist",
    )

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(0)

    if args.command == "scan":
        sys.exit(_handle_scan(args))


def _handle_scan(args) -> int:
    """Handle the scan command."""
    target_paths = [Path(p) for p in args.target_paths]

    # Verify all paths exist
    for target_path in target_paths:
        if not target_path.exists():
            print(f"Error: Path does not exist: {target_path}", file=sys.stderr)
            return 1

    # Create output directory
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"Scanning: {', '.join(str(p) for p in target_paths)}")
    print(f"Estimated runs/month: {args.runs:,}")
    print()

    # Determine scan root for relative path calculation
    # If scanning a single directory, use that; otherwise use current directory
    if len(target_paths) == 1 and target_paths[0].is_dir():
        scan_root = target_paths[0]
    else:
        scan_root = Path.cwd()

    # Scan all paths and aggregate findings
    all_findings = []
    for target_path in target_paths:
        findings = scan_path(str(target_path))
        all_findings.extend(findings)
    
    print(f"Found {len(all_findings)} cost leak findings")

    # Group by the real on-disk path *before* file_path is rewritten for display,
    # so the patcher can still open the source file (CLI-2).
    findings_by_source: dict[str, list] = {}
    for finding in all_findings:
        findings_by_source.setdefault(finding.file_path, []).append(finding)

    # Compute relative file paths for findings
    for finding in all_findings:
        try:
            rel_path = Path(finding.file_path).relative_to(scan_root)
            finding.file_path = str(rel_path)
        except ValueError:
            # Path not relative to scan_root, use as-is
            pass

    # Estimate costs
    findings, cost_summary = estimate_costs(all_findings, runs_per_month=args.runs)

    # Generate patches if requested
    patches = []
    if not args.no_ai and findings:
        print("Generating AI refactored patches...")
        patches = asyncio.run(_generate_patches_async(findings_by_source, args.model))
        print(f"Generated {len(patches)} patches")

    # Build report
    scanned_files = sum(
        1 if p.is_file() else _count_py_files(p)
        for p in target_paths
    )
    report = ScanReport(
        scanned_files=scanned_files,
        findings=findings,
        cost_summary=cost_summary,
        patches=patches,
    )

    # Print summary table
    _print_summary_table(report)

    # Write report files
    _write_report_files(report, out_dir, target_paths)

    # Check fail-on-high
    if args.fail_on_high:
        high_findings = [f for f in findings if f.severity == "high"]
        if high_findings:
            print()
            print(f"FAIL: {len(high_findings)} high-severity findings detected")
            return 1

    print()
    print(f"Reports written to: {out_dir}")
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
            print(f"⚠ Error generating patch for {display_path}: {e}", file=sys.stderr)

    return patches


def _patch_output_stem(display_path: str) -> str:
    """Turn a display path into a unique flat file stem: pkg/a/agent.py -> pkg__a__agent."""
    path = Path(display_path)
    parts = [p for p in path.with_suffix("").parts if p not in ("", ".", "..", path.anchor)]
    return "__".join(parts) or "patch"


def _count_py_files(target_path: Path) -> int:
    """Count Python files in directory tree (excluding common exclusions)."""
    skip_dirs = {".venv", "venv", "__pycache__", ".git", "node_modules"}
    count = 0
    for root, dirs, files in os.walk(str(target_path)):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        count += sum(1 for f in files if f.endswith(".py"))
    return count


def _print_summary_table(report: ScanReport):
    """Print a readable summary table to console."""
    print("=" * 80)
    print("COSTLINT SCAN RESULTS")
    print("=" * 80)
    print()
    print(f"Scanned Files: {report.scanned_files}")
    print(f"Findings: {len(report.findings)}")
    print()

    if not report.findings:
        print("No cost leaks detected!")
        print()
        return

    print("COST LEAK FINDINGS:")
    print("-" * 120)
    # Determine max file column width based on relative paths
    max_file_width = max(
        (len(f.file_path) for f in report.findings),
        default=10
    )
    max_file_width = min(max(max_file_width, 15), 40)  # Between 15 and 40 chars
    
    file_header = "File"
    print(f"{'Rule':<8} {'Severity':<10} {'Line':<6} {file_header:<{max_file_width}} {'Title':<25} {'Waste':<10}")
    print("-" * 120)

    for f in report.findings:
        severity_badge = {
            "high": "[HIGH]",
            "medium": "[MED]",
            "low": "[LOW]",
        }.get(f.severity, "[?]")
        # Use the relative file path directly
        file_path = f.file_path
        print(
            f"{f.rule_id:<8} {severity_badge:<8} {f.line_number:<6} "
            f"{file_path:<{max_file_width}} {f.title[:25]:<25} ${f.estimated_monthly_waste_usd:>8.2f}"
        )

    print()
    print("=" * 120)
    print("COST SUMMARY")
    print("=" * 120)
    print(f"Current Monthly Spend:    ${report.cost_summary.estimated_current_monthly_usd:>10.2f}")
    print(f"Optimized Monthly Spend:  ${report.cost_summary.estimated_optimized_monthly_usd:>10.2f}")
    print(f"Monthly Savings Potential:${report.cost_summary.estimated_monthly_savings_usd:>10.2f}")
    print(f"Savings Percentage:        {report.cost_summary.savings_percentage:>9.1f}%")
    print("=" * 80)


def _write_report_files(report: ScanReport, out_dir: Path, target_paths: list):
    """Write report files (JSON, markdown, patches)."""
    # Write JSON report
    json_path = out_dir / "report.json"
    with open(json_path, "w", encoding="utf-8") as f:
        f.write(report.model_dump_json(indent=2))

    # Write PR comment markdown
    pr_comment_path = out_dir / "pr_comment.md"
    with open(pr_comment_path, "w", encoding="utf-8") as f:
        f.write(_generate_pr_comment(report))

    # Write patches
    for patch in report.patches:
        stem = _patch_output_stem(patch.file_path)
        patch_path = out_dir / (stem + ".patch")
        with open(patch_path, "w", encoding="utf-8") as f:
            f.write(patch.unified_diff)

        patched_path = out_dir / (stem + "_patched.py")
        with open(patched_path, "w", encoding="utf-8") as f:
            f.write(patch.patched_code)


def _generate_pr_comment(report: ScanReport) -> str:
    """Generate a GitHub PR comment in markdown."""
    comment = "## CostLint Analysis Results\n\n"

    if not report.findings:
        comment += "✓ No cost leaks detected!\n"
        return comment

    comment += f"**Findings:** {len(report.findings)} cost leak(s) detected\n\n"

    # Cost summary
    comment += "### Cost Impact Summary\n\n"
    comment += "| Metric | Amount |\n"
    comment += "|--------|--------|\n"
    comment += f"| Current Monthly Spend | ${report.cost_summary.estimated_current_monthly_usd:.2f} |\n"
    comment += f"| Optimized Spend | ${report.cost_summary.estimated_optimized_monthly_usd:.2f} |\n"
    comment += f"| Monthly Savings | ${report.cost_summary.estimated_monthly_savings_usd:.2f} ({report.cost_summary.savings_percentage:.1f}%) |\n"
    comment += "\n"

    # Findings table
    comment += "### Detected Issues\n\n"
    comment += "| File | Rule | Severity | Line | Title | Monthly Waste | Fix |\n"
    comment += "|------|------|----------|------|-------|---------------|-----|\n"

    for f in report.findings:
        severity_icon = {"high": "HIGH", "medium": "MED", "low": "LOW"}.get(f.severity, "?")
        # Use relative path for file display
        file_display = Path(f.file_path).name if f.file_path else "unknown"
        comment += f"| {file_display} | {f.rule_id} | {severity_icon} | {f.line_number} | {f.title} | ${f.estimated_monthly_waste_usd:.2f} | {f.recommended_fix} |\n"

    comment += "\n"

    # Recommendations
    comment += "### Recommendations\n\n"
    for f in report.findings:
        file_display = Path(f.file_path).name if f.file_path else "unknown"
        comment += f"- **{f.rule_id}** ({file_display}, Line {f.line_number}): {f.explanation}\n"
        comment += f"  - Fix: {f.recommended_fix}\n"

    comment += "\n---\n"
    comment += "*CostLint — Pre-merge AI token cost & loop safety linter*\n"

    return comment


if __name__ == "__main__":
    main()
