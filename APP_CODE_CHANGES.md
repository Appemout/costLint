# App.py Code Changes - Live Copilot SDK Integration Fixes

## Change 1: Added Windows-Safe Async Thread Helper

**Location:** Lines 35-77 (after `init_session_state()`)

**Code Added:**
```python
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
```

**Why:** Prevents "Event loop is closed" errors when Copilot SDK runs on Windows by giving it a dedicated event loop in a background thread.

---

## Change 2: Enhanced Session State Initialization

**Location:** Lines 18-35 in `init_session_state()`

**Before:**
```python
def init_session_state():
    """Initialize Streamlit session state."""
    if "code_input" not in st.session_state:
        # Pre-load bad_support_agent.py for instant demo
        bad_agent_path = Path("samples/bad_support_agent.py")
        if bad_agent_path.exists():
            with open(bad_agent_path) as f:
                st.session_state.code_input = f.read()
        else:
            st.session_state.code_input = ""
    
    if "scan_results" not in st.session_state:
        st.session_state.scan_results = None
    
    if "patch_result" not in st.session_state:
        st.session_state.patch_result = None
```

**After:**
```python
def init_session_state():
    """Initialize Streamlit session state."""
    if "code_input" not in st.session_state:
        # Pre-load bad_support_agent.py for instant demo
        bad_agent_path = Path("samples/bad_support_agent.py")
        if bad_agent_path.exists():
            with open(bad_agent_path) as f:
                st.session_state.code_input = f.read()
        else:
            st.session_state.code_input = ""
    
    if "scan_results" not in st.session_state:
        st.session_state.scan_results = None
    
    if "cost_summary" not in st.session_state:
        st.session_state.cost_summary = None
    
    if "patch_result" not in st.session_state:
        st.session_state.patch_result = None
    
    if "findings" not in st.session_state:
        st.session_state.findings = None
```

**Changes:**
- Added `cost_summary` to persist cost estimates
- Added `findings` to persist detected issues
- Added `patch_result` (previously omitted sometimes)

**Why:** Ensures all results persist when switching tabs or refreshing the page.

---

## Change 3: Fixed Imports

**Location:** Line 14

**Before:**
```python
from src.models import Finding, CostSummary
```

**After:**
```python
from src.models import Finding, CostSummary, PatchResult
```

**Why:** `PatchResult` needed to create error patch objects when generation fails.

---

## Change 4: Fixed Patch Generation Flow

**Location:** Lines 353-389 in tab1 scan button handler

**Before:**
```python
        if scan_button and code_input.strip():
            with st.spinner("🔍 Scanning code for cost leaks..."):
                # Scan
                findings = scan_source(code_input, file_path="<input>")
                
                # Estimate costs
                enriched_findings, cost_summary = estimate_costs(findings, runs_per_month)
                
                st.session_state.scan_results = (enriched_findings, cost_summary)
                
                # Generate patch if requested
                if not dry_run_mode:
                    st.info("🤖 Live Copilot SDK mode: would generate refactored code (feature not fully enabled yet)")
                else:
                    async def generate_dry_run_patch():
                        return await generate_patch(
                            file_path="<input>",
                            source_code=code_input,
                            findings=enriched_findings,
                            model=copilot_model if copilot_model else None,
                            dry_run=True
                        )
                    
                    try:
                        patch = asyncio.run(generate_dry_run_patch())
                        st.session_state.patch_result = patch
                    except Exception as e:
                        st.error(f"Error generating patch: {e}")
        
        # Display results if available
        if st.session_state.scan_results:
            findings, cost_summary = st.session_state.scan_results
            
            st.markdown("---")
            render_metrics_cards(findings, cost_summary)
            
            st.markdown("---")
            render_findings_list(findings)
            
            if st.session_state.patch_result:
                st.markdown("---")
                render_patch_viewer(st.session_state.patch_result)
```

**After:**
```python
        if scan_button and code_input.strip():
            with st.spinner("🔍 Scanning code for cost leaks..."):
                # Scan
                findings = scan_source(code_input, file_path="<input>")
                
                # Estimate costs
                enriched_findings, cost_summary = estimate_costs(findings, runs_per_month)
                
                # Store in session state for persistence
                st.session_state.findings = enriched_findings
                st.session_state.cost_summary = cost_summary
                st.session_state.scan_results = (enriched_findings, cost_summary)
                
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
        if st.session_state.scan_results:
            findings, cost_summary = st.session_state.scan_results
            
            st.markdown("---")
            render_metrics_cards(findings, cost_summary)
            
            st.markdown("---")
            render_findings_list(findings)
            
            # Always render patch viewer if patch result exists
            if st.session_state.patch_result:
                st.markdown("---")
                render_patch_viewer(st.session_state.patch_result)
```

**Key Changes:**
1. **Store all results in session_state:** `findings`, `cost_summary` now persisted
2. **Call generate_patch in BOTH modes:** Removed the `if not dry_run_mode` check that skipped patching
3. **Use run_async_in_thread():** Windows-safe async execution
4. **Better error handling:** Create error PatchResult that persists and displays clearly
5. **Always display patch viewer:** Render if `patch_result` exists (including errors)

**Why:** 
- Live mode now actually generates patches (was completely skipped before)
- Errors persist and display clearly in the UI
- Thread-safe on Windows
- Results persist across tab switches and page refreshes

---

## Change 5: Improved render_patch_viewer() Error Display

**Location:** Lines 148-180 in `render_patch_viewer()`

**Before:**
```python
def render_patch_viewer(patch_result):
    """Render refactored code and diff viewer."""
    if not patch_result:
        return
    
    st.subheader("📝 Refactored Code & Patch")
    
    # Validity badge
    if patch_result.syntax_valid:
        st.success("✅ AST Validated - Syntax is correct")
    else:
        st.error("⚠️ Syntax validation failed")
    
    # Tabs for diff and full code
    # ... rest of function
```

**After:**
```python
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
    # ... rest of function
```

**Changes:**
- Added display of `agent_notes` before validation badge
- Errors/failures shown with `st.warning()` (yellow)
- Info messages shown with `st.info()` (blue)

**Why:** Users immediately see errors like "Patch generation failed: JsonRpcError: Reached maxToolTurns" in the patch viewer section.

---

## Change 6: Added Required Imports

**Location:** Lines 1-6 (imports section)

**Before:**
```python
import asyncio
import json
from pathlib import Path
from datetime import datetime

import streamlit as st
```

**After:**
```python
import asyncio
import json
import sys
import threading
from pathlib import Path
from datetime import datetime

import streamlit as st
```

**Why:** 
- `sys` needed for `sys.platform == "win32"` check
- `threading` needed for `run_async_in_thread()` helper

---

## Summary

| Change | Purpose | Impact |
|--------|---------|--------|
| Added `run_async_in_thread()` | Windows-safe async | Prevents event loop conflicts |
| Enhanced `init_session_state()` | Persist all results | Tabs/refreshes don't lose data |
| Added `PatchResult` import | Create error patches | Errors persist and display |
| Fixed patch generation flow | Call in BOTH modes | Live mode actually works |
| Improved error display | Show in patch viewer | Users see exact error messages |
| Added sys/threading imports | Support helper function | Windows compatibility |

**Total Lines Added:** ~85
**Total Lines Modified:** ~25
**Breaking Changes:** None (all backward compatible)

