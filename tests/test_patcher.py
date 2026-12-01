"""Offline tests for the patcher (PAT-1..7) using a fake `copilot` module."""

import asyncio
import subprocess
import sys
import types
from types import SimpleNamespace

import pytest

from costlint import patcher
from costlint.models import Finding
from costlint.scanner import scan_source

BAD = '''from datetime import datetime
SYSTEM_PROMPT = f"Time {datetime.now()}. You classify tickets."

def classify(text):
    return client.chat.completions.create(model="claude-opus-5.5", messages=[])
'''
FIXED = '''SYSTEM_PROMPT = "You classify tickets."

def classify(text):
    return client.chat.completions.create(model="claude-haiku-4.5", messages=[], max_tokens=250)
'''


def run(coro):
    return asyncio.run(coro)


class FakeSession:
    def __init__(self, replies, log):
        self.replies = list(replies)
        self.log = log

    async def send_and_wait(self, prompt, **kwargs):
        self.log["prompts"].append(prompt)
        self.log["send_kwargs"].append(kwargs)
        reply = self.replies.pop(0)
        return None if reply is None else SimpleNamespace(data=SimpleNamespace(content=reply))

    async def disconnect(self):
        self.log["disconnected"] += 1


@pytest.fixture
def fake_copilot(monkeypatch):
    """Install a fake copilot module. Configure via the returned dict before calling."""
    log = {"prompts": [], "send_kwargs": [], "sessions": [], "disconnected": 0,
           "replies": [FIXED], "unavailable": set()}

    class FakeClient:
        def __init__(self, mode):
            log["mode"] = mode

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def create_session(self, **kwargs):
            log["sessions"].append(kwargs)
            if kwargs["model"] in log["unavailable"]:
                raise RuntimeError(f"Model {kwargs['model']} is not available")
            return FakeSession(log["replies"], log)

    module = types.ModuleType("copilot")
    module.CopilotClient = FakeClient
    monkeypatch.setitem(sys.modules, "copilot", module)
    return log


def findings_for(code):
    return scan_source(code, "agent.py")


# ---------------------------------------------------------------- PAT-1 prompt

def test_prompt_only_mentions_detected_rules():
    findings = [f for f in findings_for(BAD) if f.rule_id == "CL004"]
    prompt = patcher.build_prompt(BAD, findings)
    assert "CL004" in prompt and "`claude-opus-5.5`" in prompt and "claude-haiku-4.5" in prompt
    for absent in ("CL001", "CL002", "CL003", "max_turns"):
        assert absent not in prompt


def test_instructions_use_detected_model_and_location():
    code = "def classify(t):\n    return client.messages.create(model='o1', max_tokens=5)\n"
    text = patcher.build_fix_instructions(findings_for(code))
    assert "`o1`" in text and "gpt-4o-mini" in text and "line 2" in text and "`classify`" in text


# ---------------------------------------------------------------- live path

def test_live_success(fake_copilot):
    findings = findings_for(BAD)
    result = run(patcher.generate_patch("agent.py", BAD, findings, model="claude-haiku-4.5"))
    assert result.mode == "copilot_sdk"
    assert result.patched_code.strip() == FIXED.strip()
    assert result.syntax_valid
    assert fake_copilot["disconnected"] == 1  # PAT-6: disconnect is awaited
    session = fake_copilot["sessions"][0]
    assert callable(session["permissions"]["on_request"])  # PAT-5: tools denied
    assert fake_copilot["send_kwargs"][0]["timeout"] == patcher.SEND_TIMEOUT_SECONDS


def test_markdown_fenced_reply_is_unwrapped(fake_copilot):
    fake_copilot["replies"][:] = ["Here you go:\n```python\n" + FIXED + "```\n"]
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert result.mode == "copilot_sdk" and result.patched_code.strip() == FIXED.strip()


def test_syntax_repair_retry(fake_copilot):
    fake_copilot["replies"][:] = ["def broken(:\n", FIXED]
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert result.mode == "copilot_sdk" and result.syntax_valid
    assert "Repaired" in result.agent_notes
    assert "not valid Python" in fake_copilot["prompts"][1]


def test_invalid_twice_falls_back_to_dry_run(fake_copilot):  # PAT-3
    fake_copilot["replies"][:] = ["def broken(:\n", "still ( broken"]
    findings = findings_for(BAD)
    result = run(patcher.generate_patch("agent.py", BAD, findings))
    assert result.mode == "dry_run" and result.syntax_valid
    assert "not valid Python" in result.agent_notes and "after a repair request" in result.agent_notes
    assert result.patched_code.count("# TODO(CostLint") == len(findings)
    assert fake_copilot["disconnected"] == 1


def test_empty_reply_is_not_accepted(fake_copilot):
    fake_copilot["replies"][:] = [None, ""]
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert result.mode == "dry_run"


def test_unavailable_model_falls_back_to_auto(fake_copilot):
    fake_copilot["unavailable"].add("claude-haiku-4.5")
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD), model="claude-haiku-4.5"))
    assert result.mode == "copilot_sdk"
    assert [s["model"] for s in fake_copilot["sessions"]] == ["claude-haiku-4.5", "auto"]
    assert "Fallback" in result.agent_notes


def test_session_error_falls_back_to_dry_run(fake_copilot):
    fake_copilot["unavailable"].update({"x", "auto"})
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD), model="x"))
    assert result.mode == "dry_run" and "Model Not Available" in result.agent_notes


def test_env_model_used(fake_copilot, monkeypatch):
    monkeypatch.setenv("COSTLINT_MODEL", "claude-haiku-5.5")
    run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert fake_copilot["sessions"][0]["model"] == "claude-haiku-5.5"


def test_large_file_not_sent(fake_copilot):  # PAT-2
    big = BAD + "\n".join(f"x{i} = {i}" for i in range(300)) + "\n"
    result = run(patcher.generate_patch("agent.py", big, findings_for(big)))
    assert result.mode == "dry_run" and "not sent to Copilot" in result.agent_notes
    assert fake_copilot["sessions"] == []


def test_missing_sdk_falls_back(monkeypatch):
    monkeypatch.setitem(sys.modules, "copilot", None)  # makes `import copilot` raise ImportError
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert result.mode == "dry_run"
    expected = "needs Python 3.11+" if sys.version_info < (3, 11) else "not installed"
    assert expected in result.agent_notes


# ---------------------------------------------------------------- dry run

def _finding(rule_id, line):
    return Finding(rule_id=rule_id, title="t", severity="medium", file_path="a.py", line_number=line,
                   end_line_number=line, snippet="s", explanation="e", recommended_fix=f"fix {rule_id}")


def test_dry_run_keeps_all_findings_on_same_line():  # PAT-4
    code = "x = 1\ny = client.messages.create(model='o1')\n"
    result = run(patcher.generate_patch("a.py", code, [_finding("CL004", 2), _finding("CL003", 2)], dry_run=True))
    assert "TODO(CostLint CL003)" in result.patched_code and "TODO(CostLint CL004)" in result.patched_code


def _git_apply_check(tmp_path, original: str, diff: str, name: str = "a.py"):
    (tmp_path / name).write_text(original, newline="")
    (tmp_path / "p.patch").write_text(diff.replace(f"{name} (patched)", name), newline="")
    return subprocess.run(["git", "apply", "--check", "p.patch"], cwd=tmp_path, capture_output=True, text=True)


def test_live_reply_without_trailing_newline_keeps_it_and_applies(fake_copilot, tmp_path):  # PAT-9
    fake_copilot["replies"][:] = [FIXED.strip()]  # real models return stripped text
    result = run(patcher.generate_patch("a.py", BAD, findings_for(BAD)))
    assert result.mode == "copilot_sdk" and result.patched_code.endswith("\n")
    check = _git_apply_check(tmp_path, BAD, result.unified_diff)
    assert check.returncode == 0, check.stderr


@pytest.mark.parametrize("original, patched", [
    ("a = 1\nb = 2", "a = 1\nb = 3"),        # neither ends with a newline
    ("a = 1\nb = 2\n", "a = 1\nb = 3"),      # patched loses it
    ("a = 1\nb = 2", "a = 1\nb = 3\n"),      # patched gains it
])
def test_diff_marks_missing_final_newline(tmp_path, original, patched):  # PAT-9
    diff = patcher._unified_diff("a.py", original, patched)
    assert "\\ No newline at end of file" in diff
    check = _git_apply_check(tmp_path, original, diff)
    assert check.returncode == 0, check.stderr


def test_unified_diff_is_well_formed(tmp_path):  # PAT-7
    code = "def f():\n    return client.messages.create(model='o1')\n"
    result = run(patcher.generate_patch("a.py", code, [_finding("CL003", 2)], dry_run=True))
    lines = result.unified_diff.splitlines()
    assert lines[0].startswith("--- a.py") and lines[1].startswith("+++ a.py (patched)")
    assert lines[2].startswith("@@ ")
    # And it applies cleanly with git
    (tmp_path / "a.py").write_text(code)
    diff = result.unified_diff.replace("a.py (patched)", "a.py")
    (tmp_path / "p.patch").write_text(diff)
    check = subprocess.run(["git", "apply", "--check", "--unsafe-paths", "p.patch"], cwd=tmp_path, capture_output=True, text=True)
    assert check.returncode == 0, check.stderr


# ---------------------------------------------------------------- runtime safety (E2E finding)

JSON_PROMPT_BAD = '''import datetime
def build(ticket):
    system_prompt = """Reply with JSON: {"urgency": "high|low"}.
Time: {now}""".format(now=datetime.datetime.now())
    return system_prompt
'''
JSON_PROMPT_GOOD = JSON_PROMPT_BAD.replace('{"urgency": "high|low"}', '{{"urgency": "high|low"}}')


def test_format_with_unescaped_json_braces_is_a_runtime_problem():
    problems = patcher._format_call_problems(JSON_PROMPT_BAD, "x = 1\n")
    assert problems and '"urgency"' in problems[0]
    assert patcher._format_call_problems(JSON_PROMPT_GOOD, "x = 1\n") == []
    # sanity: the "bad" code really raises, the "good" one doesn't
    ns = {}
    exec(JSON_PROMPT_GOOD, ns)
    ns["build"]("t")
    exec(JSON_PROMPT_BAD, ns)
    with pytest.raises(KeyError):
        ns["build"]("t")


@pytest.mark.parametrize("code, ok", [
    ('x = "{} and {}".format(a, b)', True),
    ('x = "{0} {1}".format(a)', False),
    ('x = "{name}".format(**ctx)', True),       # can't check statically
    ('x = "{a.b} {c[0]}".format(a=a, c=c)', True),
    ('x = "{".format(a)', False),                 # invalid template
])
def test_format_call_checks(code, ok):
    assert (patcher._format_call_problems(code, "") == []) is ok


def test_format_templates_already_in_the_original_are_not_blamed_on_the_patch():
    assert patcher._format_call_problems(JSON_PROMPT_BAD, JSON_PROMPT_BAD) == []


def test_runtime_broken_fix_is_repaired(fake_copilot):
    fixed_ok = FIXED
    fake_copilot["replies"][:] = [JSON_PROMPT_BAD, fixed_ok]
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert result.mode == "copilot_sdk" and result.patched_code.strip() == FIXED.strip()
    assert "would fail at runtime" in fake_copilot["prompts"][1]


def test_runtime_broken_twice_falls_back_to_todo(fake_copilot):
    fake_copilot["replies"][:] = [JSON_PROMPT_BAD, JSON_PROMPT_BAD]
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert result.mode == "dry_run" and "would fail at runtime" in result.agent_notes


def test_notes_report_findings_left_after_the_patch(fake_copilot):
    still_leaky = FIXED.replace(", max_tokens=250", "")
    fake_copilot["replies"][:] = [still_leaky]
    result = run(patcher.generate_patch("agent.py", BAD, findings_for(BAD)))
    assert result.mode == "copilot_sdk" and "still detected" in result.agent_notes and "CL003" in result.agent_notes
