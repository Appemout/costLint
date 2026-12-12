"""CostLint Streamlit Web UI - Interactive Cost Leak Scanner & Auto-Patcher."""

import ast
import asyncio
import json
import os
import sys
import threading
from pathlib import Path
from datetime import datetime

import streamlit as st

from costlint.config import DEFAULT_OFF_RULES
from costlint.scanner import scan_source, scan_path, unchecked_frameworks
from costlint.patcher import generate_patch
from costlint.models import Finding, PatchResult


# Largest paste accepted by the text box (about 2,500 lines); keeps the public demo responsive.
MAX_INPUT_CHARS = 100_000


def _is_cloud_environment() -> bool:
    """
    Detect if running in a cloud/public environment (Streamlit Community Cloud, etc.).
    
    Returns True if any of these indicators are present:
    - COSTLINT_CLOUD_MODE environment variable is set to "1", "true", or "yes"
    - STREAMLIT_SHARING_MODE environment variable is set
    - /mount/src path exists (Streamlit Community Cloud's repo mount point)
    
    When True, folder scanning is disabled for security.
    """
    # Check explicit cloud mode flag
    cloud_mode = os.environ.get("COSTLINT_CLOUD_MODE", "").lower()
    if cloud_mode in ("1", "true", "yes"):
        return True
    
    # Check Streamlit sharing mode
    if os.environ.get("STREAMLIT_SHARING_MODE"):
        return True
    
    # Check Streamlit Community Cloud repo mount path
    if os.path.exists("/mount/src"):
        return True
    
    return False


def load_demo_code() -> str:
    """The bundled copy of samples/bad_support_agent.py (works from a pip install too)."""
    try:
        from importlib.resources import files

        return files("costlint").joinpath("data/demo_agent.py").read_text(encoding="utf-8")
    except (OSError, ModuleNotFoundError):
        return ""


def init_session_state():
    """Initialize Streamlit session state."""
    if "code_input" not in st.session_state:
        # Pre-load the leaky demo agent (shipped in the package) for an instant demo
        st.session_state.code_input = load_demo_code()
    
    if "scan_results" not in st.session_state:
        st.session_state.scan_results = None
    
    if "patch_result" not in st.session_state:
        st.session_state.patch_result = None
    
    if "findings" not in st.session_state:
        st.session_state.findings = None


def run_async_in_thread(coro):
    """
    Run an async coroutine in a separate thread with its own event loop.
    
    On Windows, uses ProactorEventLoop to avoid conflicts with Streamlit's main event loop.
    This prevents "Event loop is closed" and other asyncio conflicts.
    
    Args:
        coro: Coroutine to run
    
    Returns:
        Result from the coroutine
    
    Raises:
        Any exception raised by the coroutine
    """
    result_container = {}
    exception_container = {}
    
    def thread_target():
        try:
            # Create a new event loop for this thread
            if sys.platform == "win32":
                loop = asyncio.ProactorEventLoop()
            else:
                loop = asyncio.new_event_loop()
            
            asyncio.set_event_loop(loop)
            try:
                result = loop.run_until_complete(coro)
                result_container["result"] = result
            finally:
                loop.close()
        except Exception as e:
            exception_container["error"] = e
    
    thread = threading.Thread(target=thread_target, daemon=True)
    thread.start()
    thread.join()
    
    if "error" in exception_container:
        raise exception_container["error"]
    
    return result_container.get("result")


def _rules_on(findings: list[Finding], include_experimental: bool) -> list[Finding]:
    """Leave out experimental rules (CL001) unless the user turned them on."""
    if include_experimental:
        return findings
    return [f for f in findings if f.rule_id not in DEFAULT_OFF_RULES]


def format_severity_badge(severity: str) -> str:
    """Format severity as color badge."""
    badges = {
        "high": "🔴 HIGH",
        "medium": "🟡 MEDIUM",
        "low": "🟢 LOW",
    }
    return badges.get(severity, severity.upper())


def render_metrics_cards(findings: list[Finding]):
    """Render top metric cards: findings by severity."""
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Leaks Found", len(findings))
    col2.metric("High", sum(f.severity == "high" for f in findings))
    col3.metric("Medium", sum(f.severity == "medium" for f in findings))
    col4.metric("Low", sum(f.severity == "low" for f in findings))
    st.caption(
        "CostLint reports what it finds in the code. It doesn't estimate dollar amounts: "
        "those depend on your traffic and prices, which the code doesn't show."
    )


def render_findings_list(findings: list[Finding], unchecked: list[str] | None = None):
    """Render detailed findings list with expandable details."""
    if unchecked:
        st.warning(
            f"Not checked: LLM calls made through {', '.join(unchecked)}. CostLint doesn't analyze "
            "these frameworks yet, so this result doesn't cover them."
        )
    if not findings:
        st.info("✅ No cost leaks detected in the LLM calls CostLint checks." if unchecked
                else "✅ No cost leaks detected!")
        return
    
    st.subheader(f"🔍 Detected Issues ({len(findings)})")
    
    for idx, finding in enumerate(findings, 1):
        with st.expander(
            f"{finding.rule_id} — {finding.title} @ Line {finding.line_number}",
            expanded=(idx == 1)
        ):
            col1, col2 = st.columns(2)

            with col1:
                st.write(f"**Severity:** {format_severity_badge(finding.severity)}")
                st.write(f"**Rule:** {finding.rule_id}")
                st.write(f"**Confidence:** {finding.confidence}")

            with col2:
                st.write(f"**Location:** Line {finding.line_number}")
                if finding.function_name:
                    st.write(f"**Function:** `{finding.function_name}`")

            st.write("**Explanation:**")
            st.write(finding.explanation)

            if finding.facts:
                st.write("**Found in the code:**")
                st.table({"Fact": list(finding.facts), "Value": list(finding.facts.values())})
            
            st.write("**Recommended Fix:**")
            st.write(finding.recommended_fix)
            if finding.benefit:
                st.write("**Benefit of fixing:**")
                st.write(finding.benefit)
            
            with st.expander("View Code Snippet"):
                st.code(finding.snippet, language="python")


def render_patch_viewer(patch_result):
    """Render refactored code and diff viewer."""
    if not patch_result:
        return
    
    st.subheader("📝 Refactored Code & Patch")
    
    # Display any agent notes or errors first
    if patch_result.agent_notes:
        if "error" in patch_result.agent_notes.lower() or "failed" in patch_result.agent_notes.lower():
            st.warning(f"⚠️ {patch_result.agent_notes}")
        else:
            st.info(f"ℹ️ {patch_result.agent_notes}")
    
    # Validity badge
    if patch_result.syntax_valid:
        st.success("✅ AST Validated - Syntax is correct")
    else:
        st.error("⚠️ Syntax validation failed")
    
    # Tabs for diff and full code
    tab_diff, tab_code, tab_patch = st.tabs(["Unified Diff", "Full Patched File", "Patch File"])
    
    with tab_diff:
        if patch_result.unified_diff:
            st.code(patch_result.unified_diff, language="diff")
        else:
            st.info("No changes needed (all issues fixed via dry-run comments)")
    
    with tab_code:
        st.code(patch_result.patched_code, language="python")
    
    with tab_patch:
        st.code(patch_result.unified_diff, language="diff")
    
    # Download buttons
    col1, col2, col3 = st.columns(3)
    
    with col1:
        st.download_button(
            label="⬇️ Patched .py",
            data=patch_result.patched_code,
            file_name="patched_code.py",
            mime="text/plain"
        )
    
    with col2:
        st.download_button(
            label="⬇️ Unified .patch",
            data=patch_result.unified_diff,
            file_name="changes.patch",
            mime="text/plain"
        )
    
    with col3:
        # Generate report JSON for download
        report_json = json.dumps({
            "mode": patch_result.mode,
            "file_path": patch_result.file_path,
            "syntax_valid": patch_result.syntax_valid,
            "timestamp": datetime.now().isoformat(),
        }, indent=2)
        st.download_button(
            label="⬇️ Report JSON",
            data=report_json,
            file_name="report.json",
            mime="application/json"
        )


def main():
    """Main Streamlit app."""
    st.set_page_config(
        page_title="CostLint",
        page_icon="💰",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    
    init_session_state()

    # Detect cloud environment (public deployment)
    is_cloud = _is_cloud_environment()

    # Sidebar configuration
    with st.sidebar:
        st.markdown("## ⚙️ CostLint Configuration")
        
        available_models = ["claude-haiku-4.5", "claude-haiku-5.5", "gpt-6-luna", "auto"]
        if is_cloud:
            # Public deployment: never spend the host's AI credits on visitors' requests.
            dry_run_mode = True
            copilot_model = available_models[0]
            st.caption(
                "🔒 Dry-run only on the public demo (live AI patching is disabled). "
                "Run CostLint locally for Copilot auto-fixes."
            )
        else:
            # Dry-run mode (default: enabled to avoid AI credits)
            dry_run_mode = st.checkbox(
                "🔒 Dry-Run Mode (0 AI Credits)",
                value=True,
                help="When enabled, generates TODO comments instead of live Copilot SDK refactoring"
            )

            # Model selection with available Copilot models
            copilot_model = st.selectbox(
                "Copilot Model",
                options=available_models,
                index=0,
                help="Select lightweight model to conserve credits"
            )
        
        include_cl001 = st.checkbox(
            "🧪 Experimental: CL001 runaway loops",
            value=False,
            help="Off by default: CL001 was rebuilt and is not yet confirmed by a fresh blind review",
        )

        st.markdown("---")
        st.markdown(
            """
            ## 💰 CostLint
            *Catch AI Token Leaks Before Merge*
            
            **Features:**
            - 🔍 Detect 5 concrete cost leak patterns
            - 📋 Show the facts behind every finding
            - 🤖 Auto-patch via Copilot SDK
            - ☑️ Offline testing (dry-run mode)
            
            **Learn More:** [GitHub](https://github.com/Appemout/costLint)
            """
        )
    
    # Main header
    st.title("💰 CostLint — AI Token Cost & Loop Safety Linter")
    st.markdown(
        """
        Scan Python code for preventable AI API cost leaks and runaway agent loops.
        **Dry-Run Mode (enabled by default) = 0 AI credits!**
        """
    )
    
    # Privacy banner: the public deployment and a local run handle code differently.
    if is_cloud:
        st.info(
            "🔒 **Privacy Notice:** This is a public demo sandbox. For proprietary company code, run "
            "`costlint scan .` locally on your machine (100% offline, no data sent, no files written)."
        )
    else:
        st.info(
            "🔒 **Running locally:** scanning happens on this machine. Dry-Run Mode (on by default) "
            "sends nothing anywhere; turning it off sends the code to GitHub Copilot to write fixes."
        )
    
    # Main content: cloud environment shows only Paste Code, local shows both tabs
    if is_cloud:
        # Cloud environment: single Paste Code interface
        st.markdown("**Paste Python Code**")
        st.markdown("*Pre-loaded with `bad_support_agent.py` demo — click **Scan** to see CostLint in action!*")
        st.markdown("ℹ️ Folder scanning is disabled in the public web sandbox for security. To scan entire local repositories offline, run: `pip install costlint && costlint scan .`")
        
        code_input = st.text_area(
            "Python Code",
            value=st.session_state.code_input,
            height=400,
            max_chars=MAX_INPUT_CHARS,
            key="code_input_area"
        )
        
        col1, col2 = st.columns(2)
        with col1:
            scan_button = st.button("🔍 Scan & Optimize", key="scan_code", use_container_width=True)
        with col2:
            clear_button = st.button("🗑️ Clear", key="clear_code", use_container_width=True)
        
        if clear_button:
            st.session_state.code_input = ""
            st.session_state.scan_results = None
            st.session_state.patch_result = None
            st.rerun()
    else:
        # Local environment: both tabs
        tab1, tab2 = st.tabs(["📄 Paste Code", "📁 Scan Folder"])
        
        with tab1:
            st.subheader("Paste Python Code")
            st.markdown("*Pre-loaded with `bad_support_agent.py` demo — click **Scan** to see CostLint in action!*")
            
            code_input = st.text_area(
                "Python Code",
                value=st.session_state.code_input,
                height=400,
                max_chars=MAX_INPUT_CHARS,
                key="code_input_area"
            )
            
            col1, col2 = st.columns(2)
            with col1:
                scan_button = st.button("🔍 Scan & Optimize", key="scan_code", use_container_width=True)
            with col2:
                clear_button = st.button("🗑️ Clear", key="clear_code", use_container_width=True)
            
            if clear_button:
                st.session_state.code_input = ""
                st.session_state.scan_results = None
                st.session_state.patch_result = None
                st.rerun()
        
        with tab2:
            st.subheader("Scan Local Directory or File")
            
            target_path = st.text_input(
                "Path to Python file or directory",
                value="./samples",
                help="Relative path (from project root) or absolute path"
            )
            
            col1, col2 = st.columns(2)
            with col1:
                scan_folder_button = st.button("🔍 Scan Folder", key="scan_folder", use_container_width=True)
            with col2:
                clear_folder_button = st.button("🗑️ Clear", key="clear_folder", use_container_width=True)
            
            if clear_folder_button:
                st.session_state.scan_results = None
                st.session_state.patch_result = None
                st.rerun()
            
            if scan_folder_button and target_path.strip():
                with st.spinner(f"🔍 Scanning {target_path}..."):
                    # Results are rendered once by the shared block at the end of main() (APP-2).
                    # Clear any earlier paste-scan patch so it isn't shown against these results.
                    st.session_state.patch_result = None
                    if not Path(target_path).exists():
                        st.session_state.scan_results = None
                        st.error(f"❌ Path not found: {target_path}")
                    else:
                        try:
                            st.session_state.scan_results = _rules_on(scan_path(target_path), include_cl001)
                        except Exception as e:
                            st.session_state.scan_results = None
                            st.error(f"❌ Error scanning path: {e}")
    
    # Handle Paste Code scan (works in both cloud and local modes)
    if scan_button:
        if not code_input.strip():
            st.warning("Please paste Python code before scanning.")
        else:
            # Validate Python syntax before scanning
            try:
                ast.parse(code_input)
            except SyntaxError as e:
                st.error(f"**SyntaxError** on line {e.lineno}: {e.msg}. Fix syntax errors before scanning.")
            else:
                with st.spinner("🔍 Scanning code for cost leaks..."):
                    # Scan
                    enriched_findings = _rules_on(scan_source(code_input, file_path="<input>"), include_cl001)

                    # Store in session state for persistence
                    st.session_state.findings = enriched_findings
                    st.session_state.scan_results = enriched_findings
                    st.session_state.unchecked = sorted(unchecked_frameworks(code_input))

                    # Generate patch in BOTH dry-run and live modes when findings exist
                    if enriched_findings:
                        with st.spinner(f"📝 Generating {'dry-run' if dry_run_mode else 'live Copilot SDK'} patch..."):
                            try:
                                # Use thread-safe async helper for Windows + Streamlit compatibility
                                patch = run_async_in_thread(
                                    generate_patch(
                                        file_path="<input>",
                                        source_code=code_input,
                                        findings=enriched_findings,
                                        model=copilot_model if copilot_model else None,
                                        dry_run=dry_run_mode
                                    )
                                )
                                st.session_state.patch_result = patch
                            except Exception as e:
                                # Store error in session state so it persists on rerun
                                error_patch = PatchResult(
                                    mode="error",
                                    file_path="<input>",
                                    original_code=code_input,
                                    patched_code=code_input,
                                    unified_diff="",
                                    syntax_valid=False,
                                    agent_notes=f"❌ Patch generation failed: {type(e).__name__}: {str(e)}",
                                )
                                st.session_state.patch_result = error_patch
                                st.error(f"Patch generation failed: {type(e).__name__}: {str(e)}")
                    else:
                        st.session_state.patch_result = None
    
    # Display results if available (always, even after reruns)
    if st.session_state.scan_results is not None:
        findings = st.session_state.scan_results

        st.markdown("---")
        render_metrics_cards(findings)
        
        st.markdown("---")
        render_findings_list(findings, st.session_state.get("unchecked"))
        
        # Always render patch viewer if patch result exists
        if st.session_state.patch_result:
            st.markdown("---")
            render_patch_viewer(st.session_state.patch_result)


if __name__ == "__main__":
    main()
