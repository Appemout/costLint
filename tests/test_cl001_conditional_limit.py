"""CL001: a turn limit that only works together with an unrelated condition is no limit (issue #58)."""

import pytest

from costlint.scanner import scan_source

LOOP = """\
import anthropic
client = anthropic.Anthropic()

def run(messages, tools, debug=False, max_turns=None, deadline=0):
    turns = 0
    while {while_test}:
{guard}        turns += 1
        resp = client.messages.create(model="m", max_tokens=1024, tools=tools, messages=messages)
        if resp.stop_reason != "tool_use":
            break
        messages.append({{"role": "assistant", "content": resp.content}})
        messages.append({{"role": "user", "content": run_tools(resp)}})
"""


def cl001_lines(guard: str = "", while_test: str = "True") -> list[int]:
    if guard:
        guard = f"        if {guard}:\n            break\n"
    code = LOOP.format(guard=guard, while_test=while_test)
    compile(code, "<snippet>", "exec")
    return [f.line_number for f in scan_source(code) if f.rule_id == "CL001"]


@pytest.mark.parametrize("guard", [
    "turns >= 3 and debug",               # the issue: the cap only works in debug mode
    "debug and turns >= 3",
    "turns >= max_turns and debug",       # a max_turns-style name, same problem
    "not (turns < 3 or not debug)",       # the same test written with not / or
])
def test_limit_that_needs_an_unrelated_condition_is_reported(guard):
    assert cl001_lines(guard) == [6]


@pytest.mark.parametrize("guard", [
    "turns >= 3",
    "turns >= 3 or debug",                # always stops after 3 turns
    "max_turns and turns >= max_turns",   # only checks the limit's own setting
    "turns >= 3 and time.time() > deadline",  # both parts are limits
])
def test_real_limits_stay_silent(guard):
    assert cl001_lines(guard) == []


@pytest.mark.parametrize("while_test", [
    "turns < 3 and not debug",            # stops as soon as either part is false
    "turns < 3",
])
def test_while_condition_limits_stay_silent(while_test):
    assert cl001_lines(while_test=while_test) == []


def test_while_condition_with_or_is_reported():
    # `or debug` keeps the loop going past 3 turns whenever debug is true.
    assert cl001_lines(while_test="turns < 3 or debug") == [6]
