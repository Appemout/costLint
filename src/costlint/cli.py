"""CLI interface for CostLint scanning and reporting."""

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path

from . import __version__
from .baseline import BaselineError, load_baseline, new_findings, write_baseline
from .config import Config, ConfigError, load_config, parse_rule_list, scan_options
from .models import ScanReport
from .patcher import generate_patch
from .sarif import write_sarif
from .scanner import iter_python_files, read_source, scan_file_source, unchecked_frameworks

# --fail-on LEVEL fails on findings of that severity or higher.
SEVERITY_LEVELS = {"low": 1, "medium": 2, "high": 3}
TABLE_WIDTH = 100
CONFIDENCE_SHORT = {"high": "high", "medium": "med", "low": "low", "unverified": "unver"}
CONFIDENCE_TEXT = {
    "high": "high (at least 90% correct in blind reviews)",
    "medium": "medium (usually right in review, but under 90% or on few findings; check before acting)",
    "low": "low (not yet confirmed in a fresh blind review; review before acting; doesn't fail checks)",
    "unverified": "unverified (too few real-world findings to measure)",
}
# Patches need somewhere to go, so live (AI) mode writes here when --out isn't given.
DEFAULT_PATCH_DIR = "costlint_out"
REMOVED_COST_FLAGS_NOTE = (
    "Warning: --runs and --pricing are ignored. CostLint 0.4.0 no longer shows dollar "
    "estimates, because they were based on assumed traffic and token counts, not your usage. "
    "See docs/COST_MODEL.md."
)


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
    # Removed in 0.4.0 (dollar estimates); still accepted so existing scripts keep working.
    scan_parser.add_argument("--runs", default=None, help=argparse.SUPPRESS)
    scan_parser.add_argument("--pricing", default=None, help=argparse.SUPPRESS)
    scan_parser.add_argument(
        "--config",
        metavar="FILE",
        help="pyproject.toml to read [tool.costlint] settings from (default: the nearest one)",
    )
    scan_parser.add_argument(
        "--ignore",
        metavar="RULES",
        help="Comma-separated rules to turn off, e.g. CL005 (added to the config's ignore list)",
    )
    scan_parser.add_argument(
        "--enable",
        metavar="RULES",
        help="Comma-separated experimental rules to turn on, e.g. CL001 (off by default; added to "
             "the config's enable list)",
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
        "--sarif",
        metavar="FILE",
        help="Also write the findings as SARIF 2.1.0 (for GitHub code scanning and IDEs)",
    )
    scan_parser.add_argument(
        "--baseline",
        metavar="FILE",
        help="Report only findings that aren't in this baseline (default: the 'baseline' setting)",
    )
    scan_parser.add_argument(
        "--write-baseline",
        metavar="FILE",
        help="Save all current findings as a baseline, to hide them in later scans",
    )
    scan_parser.add_argument(
        "--fail-on",
        choices=list(SEVERITY_LEVELS),
        metavar="LEVEL",
        help="Exit with code 1 if any finding of this severity or higher exists: high, medium or low "
             "(low-confidence rules don't block unless --strict)",
    )
    scan_parser.add_argument(
        "--fail-on-high",
        action="store_true",
        help="Same as --fail-on high",
    )
    scan_parser.add_argument(
        "--strict",
        action="store_true",
        help="Let low-confidence rules (CL001, when enabled) block too (also: strict = true in [tool.costlint])",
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

    if getattr(args, "runs", None) is not None or getattr(args, "pricing", None):
        print(REMOVED_COST_FLAGS_NOTE, file=sys.stderr)

    try:
        config = load_config(getattr(args, "config", None))
        if getattr(args, "ignore", None):
            config.ignore |= parse_rule_list(args.ignore)
        if getattr(args, "enable", None):
            config.enable |= parse_rule_list(args.enable)
    except ConfigError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1

    if len(target_paths) <= 5:
        print(f"Scanning: {', '.join(str(p) for p in target_paths)}")
    else:
        print(f"Scanning: {len(target_paths)} paths")
    if config.source:
        print(f"Settings: {config.source}")
    print()

    # Display paths are relative to the scanned directory (single dir) or the CWD.
    if len(target_paths) == 1 and target_paths[0].is_dir():
        scan_root = target_paths[0]
    else:
        scan_root = Path.cwd()

    files, excluded = _collect_files(target_paths, config)
    all_findings, ignored, frameworks, skipped = _scan_files(files, config)

    # Baselines and SARIF use paths relative to the current directory (the repository
    # root in CI), whatever was passed on the command line.
    cwd = Path.cwd().resolve()
    repo_paths = {id(f): _relative_to(f.file_path, cwd) for f in all_findings}
    repo_path = lambda f: repo_paths[id(f)]  # noqa: E731

    in_baseline = 0
    if getattr(args, "write_baseline", None):
        count = write_baseline(args.write_baseline, all_findings, repo_path)
        print(f"Baseline written: {args.write_baseline} ({count} finding(s))")
    else:
        baseline_file = getattr(args, "baseline", None) or config.baseline
        if baseline_file:
            try:
                known = load_baseline(baseline_file)
            except BaselineError as e:
                print(f"Error: {e}", file=sys.stderr)
                return 1
            all_findings, in_baseline = new_findings(all_findings, known, repo_path)

    print(f"Found {len(all_findings)} cost leak findings" + (" not in the baseline" if in_baseline else ""))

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

    findings = all_findings
    strict = getattr(args, "strict", False) or config.strict
    for finding in findings:
        finding.blocking = strict or finding.confidence != "low"

    patches = []
    fix = getattr(args, "fix", False) and not getattr(args, "no_ai", False)
    if fix and findings:
        print(f"Generating fixes with Copilot (sending {len(findings_by_source)} file(s) to the Copilot SDK)...")
        patches = asyncio.run(_generate_patches_async(findings_by_source, args.model))
        print(f"Generated {len(patches)} patches")

    report = ScanReport(
        scanned_files=len(files),
        findings=findings,
        ignored_findings=ignored,
        baseline_findings=in_baseline,
        unchecked_frameworks=frameworks,
        skipped_files={_relative_to(path, scan_root.resolve()): why for path, why in skipped.items()},
        patches=patches,
    )
    if getattr(args, "sarif", None):
        write_sarif(args.sarif, findings, repo_path)

    _print_summary_table(report, excluded=excluded)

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

    fail_on = getattr(args, "fail_on", None) or ("high" if getattr(args, "fail_on_high", False) else None)
    if fail_on:
        threshold = SEVERITY_LEVELS[fail_on]
        at_level = [f for f in findings if SEVERITY_LEVELS[f.severity] >= threshold]
        blocking = [f for f in at_level if f.blocking]
        non_blocking = len(at_level) - len(blocking)
        label = "high-severity" if fail_on == "high" else f"{fail_on}-or-higher severity"
        if non_blocking:
            print()
            print(f"Note: {non_blocking} {label} finding(s) from low-confidence rules don't fail "
                  "the check (use --strict or strict = true to change that).")
        if blocking:
            print()
            print(f"FAIL: {len(blocking)} {label} findings detected")
            return 1
    return 0


def _relative_to(path: str, root: Path) -> str:
    """Path relative to root with forward slashes, or the absolute path if outside it."""
    resolved = Path(path).resolve()
    try:
        return resolved.relative_to(root).as_posix()
    except ValueError:
        return resolved.as_posix()


def _collect_files(target_paths: list[Path], config: Config) -> tuple[list[Path], int]:
    """Python files to scan (each once) and how many the config's `exclude` skipped."""
    files: list[Path] = []
    seen: set[Path] = set()
    excluded = 0
    for target in target_paths:
        for path in iter_python_files(target):
            key = path.resolve()
            if key in seen:
                continue
            seen.add(key)
            if config.is_excluded(path):
                excluded += 1
                continue
            files.append(path)
    return files, excluded


def _scan_files(files: list[Path], config: Config) -> tuple[list, int, dict[str, int], dict[str, str]]:
    """Findings for the files, minus ignored rules; how many were ignored; the unchecked
    LLM frameworks the files import, with a file count for each; and the files that
    couldn't be checked, with the reason."""
    findings, ignored = [], 0
    frameworks: dict[str, int] = {}
    skipped: dict[str, str] = {}
    options = scan_options(config)
    for path in files:
        try:
            source = read_source(path)
        except OSError as e:
            skipped[str(path)] = f"can't be read ({e.strerror or type(e).__name__})"
            continue  # keep scanning the rest
        result = scan_file_source(source, str(path), options)
        kept, silenced = result.findings, result.ignored
        if result.skipped:
            skipped[str(path)] = result.skipped
        ignored += silenced
        for name in unchecked_frameworks(source):
            frameworks[name] = frameworks.get(name, 0) + 1
        for finding in kept:
            if config.is_off(finding.rule_id):
                continue  # experimental rule not turned on: as if it hadn't run
            if finding.rule_id in config.ignore:
                ignored += 1
            else:
                findings.append(finding)
    return findings, ignored, dict(sorted(frameworks.items())), skipped


def skipped_note(skipped: dict[str, str]) -> str:
    """One sentence saying how many files weren't checked, or ""."""
    if not skipped:
        return ""
    count = len(skipped)
    note = (f"Not checked: {count} file{'s' if count != 1 else ''} couldn't be parsed or read, "
            f"so this result doesn't cover {'it' if count == 1 else 'them'}.")
    if any(why.startswith("syntax error") for why in skipped.values()):
        note += (f" If a file is valid Python for your project, run CostLint with your project's "
                 f"Python version (this is {sys.version_info.major}.{sys.version_info.minor}).")
    return note


def unchecked_note(frameworks: dict[str, int]) -> str:
    """One sentence naming the frameworks whose LLM calls weren't checked, or ""."""
    if not frameworks:
        return ""
    names = ", ".join(f"{name} ({count} file{'s' if count != 1 else ''})" for name, count in frameworks.items())
    return (f"Not checked: LLM calls made through {names}. CostLint doesn't analyze "
            "these frameworks yet, so this result doesn't cover them.")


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


def _print_summary_table(report: ScanReport, excluded: int = 0):
    """Print the findings table and the details of each finding."""
    print("=" * TABLE_WIDTH)
    print("COSTLINT SCAN RESULTS")
    print("=" * TABLE_WIDTH)
    print()
    print(f"Scanned Files: {report.scanned_files}")
    if excluded:
        print(f"Excluded by settings: {excluded} file(s)")
    if report.skipped_files:
        print(f"Not checked (couldn't parse or read): {len(report.skipped_files)} file(s)")
    print(f"Findings: {len(report.findings)}")
    if report.ignored_findings:
        print(f"Ignored: {report.ignored_findings} (costlint: ignore comments or the ignore setting)")
    if report.baseline_findings:
        print(f"In baseline (not shown): {report.baseline_findings}")
    print()

    note = unchecked_note(report.unchecked_frameworks)
    if not report.findings:
        if note or report.skipped_files:
            print("No cost leaks detected in the LLM calls CostLint checks.")
            if note:
                print()
                print(note)
        else:
            print("No cost leaks detected!")
        print()
        _print_skipped(report.skipped_files)
        return

    file_width = min(max(max(len(f.file_path) for f in report.findings), 15), 40)
    print("COST LEAK FINDINGS:")
    print("-" * TABLE_WIDTH)
    print(f"{'Rule':<7} {'Severity':<8} {'Conf.':<6} {'Line':<6} {'File':<{file_width}} {'Title'}")
    print("-" * TABLE_WIDTH)

    badges = {"high": "[HIGH]", "medium": "[MED]", "low": "[LOW]"}
    for f in report.findings:
        file_path = f.file_path if len(f.file_path) <= file_width else "..." + f.file_path[-(file_width - 3):]
        print(
            f"{f.rule_id:<7} {badges.get(f.severity, '[?]'):<8} {CONFIDENCE_SHORT[f.confidence]:<6} {f.line_number:<6} "
            f"{file_path:<{file_width}} {f.title}"
        )

    print()
    print("=" * TABLE_WIDTH)
    print("DETAILS")
    print("=" * TABLE_WIDTH)
    for f in report.findings:
        print()
        print(f"{f.rule_id}  {f.file_path}:{f.line_number}  {f.title}")
        print(f"  Confidence: {CONFIDENCE_TEXT[f.confidence]}")
        print(f"  Why:  {f.explanation}")
        for label, value in f.facts.items():
            print(f"  {label}: {value}")
        print(f"  Fix:  {f.recommended_fix}")
        if f.benefit:
            print(f"  Benefit: {f.benefit}")
    print()
    if note:
        print(note)
        print()
    _print_skipped(report.skipped_files)
    print("Silence a false alarm with `# costlint: ignore[RULE]` on the reported line.")
    print("=" * TABLE_WIDTH)


def _print_skipped(skipped: dict[str, str], limit: int = 20) -> None:
    """List the files that weren't checked, with the reason."""
    if not skipped:
        return
    print(skipped_note(skipped))
    for path, why in list(skipped.items())[:limit]:
        print(f"  {path}: {why}")
    if len(skipped) > limit:
        print(f"  ... and {len(skipped) - limit} more (all are listed in report.json with --out)")
    print()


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


def _md_inline(text: str) -> str:
    """Make text safe inside an inline code span."""
    return str(text).replace("`", "'").replace("\r", " ").replace("\n", " ")


def _skipped_markdown(skipped: dict[str, str], limit: int = 20) -> str:
    """The PR comment's note on files that weren't checked, or ""."""
    if not skipped:
        return ""
    text = f"\n> {skipped_note(skipped)}\n"
    for path, why in list(skipped.items())[:limit]:
        text += f"> - `{_md_inline(path)}`: {_md_inline(why)}\n"
    if len(skipped) > limit:
        text += f"> - ... and {len(skipped) - limit} more\n"
    return text


def _generate_pr_comment(report: ScanReport) -> str:
    """Generate a GitHub PR comment in markdown."""
    comment = "## CostLint Analysis Results\n\n"

    note = unchecked_note(report.unchecked_frameworks)
    skipped = _skipped_markdown(report.skipped_files)
    if not report.findings:
        if note or skipped:
            comment += f"✓ No cost leaks detected in the LLM calls CostLint checks ({report.scanned_files} scanned file(s)).\n"
            if note:
                comment += f"\n> {note}\n"
            comment += skipped
        else:
            comment += f"✓ No cost leaks detected in {report.scanned_files} scanned file(s).\n"
        if report.baseline_findings:
            comment += f"\n{report.baseline_findings} finding(s) already in the baseline are not shown.\n"
        return comment

    comment += f"**Findings:** {len(report.findings)} cost leak(s) detected"
    if report.ignored_findings:
        comment += f" ({report.ignored_findings} ignored)"
    if report.baseline_findings:
        comment += f"; {report.baseline_findings} more already in the baseline"
    comment += "\n\n"

    comment += "### Detected Issues\n\n"
    comment += "| File | Rule | Severity | Confidence | Line | Title |\n"
    comment += "|------|------|----------|------------|------|-------|\n"
    severity_label = {"high": "HIGH", "medium": "MED", "low": "LOW"}
    for f in report.findings:
        comment += (
            f"| `{_md_cell(_md_inline(f.file_path))}` | {f.rule_id} | {severity_label.get(f.severity, '?')} | "
            f"{f.confidence}{'' if f.blocking else ' (not blocking)'} | {f.line_number} | {_md_cell(f.title)} |\n"
        )

    comment += "\n### Details\n\n"
    for f in report.findings:
        comment += f"- **{f.rule_id}** (`{_md_inline(f.file_path)}`, line {f.line_number}): {f.explanation}\n"
        for label, value in f.facts.items():
            comment += f"  - {label}: `{_md_inline(value)}`\n"
        comment += f"  - Fix: {f.recommended_fix}\n"
        if f.benefit:
            comment += f"  - Benefit: {f.benefit}\n"

    if note:
        comment += f"\n> {note}\n"
    comment += skipped

    comment += (
        "\n<sub>CostLint reports what it finds in the code; it doesn't estimate dollar amounts. "
        "False alarm? Add `# costlint: ignore[RULE]` to the reported line.</sub>\n"
    )

    comment += "\n---\n"
    comment += "*CostLint — Pre-merge AI token cost & loop safety linter*\n"
    return comment


if __name__ == "__main__":
    main()
