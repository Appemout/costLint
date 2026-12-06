"""CL002 positions and dates, from a targeted search of 761 GitHub files (2026-12-06).

Each case is a false alarm found there, in minimal form, next to the real problem it must
still catch."""

import pytest

from costlint.scanner import scan_source


def cl002(code: str):
    return [f for f in scan_source(code) if f.rule_id == "CL002"]


# ---------------------------------------------------------------- dates change once a day

@pytest.mark.parametrize("value", [
    'datetime.now().strftime("%A, %B %d, %Y")',   # OccuBench, PlaygroundAi
    'datetime.now().strftime("%Y-%m-%d")',        # calibot
    'datetime.datetime.now().strftime("%d/%m/%Y")',
])
def test_a_date_held_in_a_local_name_is_not_dynamic(value):
    code = f"def f():\n    current_time = {value}\n    system_prompt = f'Date: {{current_time}}. You help.'\n"
    assert cl002(code) == []


def test_a_time_held_in_a_local_name_is_dynamic():
    code = "def f():\n    current_time = datetime.now().strftime('%H:%M')\n    system_prompt = f'Now {current_time}. You help.'\n"
    assert len(cl002(code)) == 1


def test_date_format_spec_and_year_are_not_dynamic():
    assert cl002("def f():\n    system_prompt = f'Today is {datetime.utcnow():%Y-%m-%d}. Help.'\n") == []
    assert cl002("def f():\n    now = datetime.now()\n    system_prompt = f'Year {now.year}. Help.'\n") == []
    assert len(cl002("def f():\n    system_prompt = f'Time {datetime.now():%H:%M}. Help.'\n")) == 1


def test_a_parameter_named_current_date_is_a_date():
    assert cl002("def f(current_date):\n    system_prompt = f'Date: {current_date}. Help.'\n") == []


# ---------------------------------------------------------------- position must be visible

def test_template_defined_in_the_file_gives_the_real_position():
    late = "SYSTEM_PROMPT = '" + "x" * 300 + " Time: {now}'\ndef f():\n    system_prompt = SYSTEM_PROMPT.format(now=datetime.now())\n"
    assert cl002(late) == []
    early = "SYSTEM_PROMPT = 'Time: {now}. You help.'\ndef f():\n    system_prompt = SYSTEM_PROMPT.format(now=datetime.now())\n"
    [f] = cl002(early)
    assert f.facts["Position in prompt"] == "character 6"


def test_template_from_elsewhere_makes_no_claim():
    """ii-researcher: self.config.system_prompt.format(current_date=now). Where the field sits
    in the template isn't visible, so 'character 0' would be a guess."""
    code = "def f(self):\n    system_prompt = self.config.system_prompt.format(t=datetime.now())\n"
    assert cl002(code) == []


def test_prompt_of_unknown_length_before_the_time_makes_no_claim():
    """langgraph examples: base_system_prompt + f'Today is: {now}'."""
    code = "def f(base_system_prompt):\n    system_prompt = base_system_prompt + f'Today is: {datetime.now()}'\n"
    assert cl002(code) == []


def test_list_prompt_counts_the_lines_before_the_time():
    """canvas-hyperscribe: the time is on the 9th line, about 400 characters in."""
    lines = ", ".join(repr("y" * 60) for _ in range(5))
    code = f"def f():\n    system_prompt = [{lines}, f'Now is {{datetime.now().isoformat()}}.']\n"
    assert cl002(code) == []
    assert len(cl002("def f():\n    system_prompt = [f'Now is {datetime.now()}.', 'You help.']\n")) == 1


# ---------------------------------------------------------------- message position

def test_system_message_appended_or_returned_is_not_the_prefix():
    appended = "def f(messages):\n    messages.append({'role': 'system', 'content': f'UTC {datetime.now()}'})\n"
    assert cl002(appended) == []
    returned = "def time_note():\n    return {'role': 'system', 'content': f'Time {datetime.now()}'}\n"
    assert cl002(returned) == []


def test_system_message_first_in_the_list_is_flagged():
    first = "def f(t):\n    messages = [{'role': 'system', 'content': f'Time {datetime.now()}. Help.'}, {'role': 'user', 'content': t}]\n"
    assert len(cl002(first)) == 1
    inserted = "def f(messages):\n    messages.insert(0, {'role': 'system', 'content': f'Time {datetime.now()}'})\n"
    assert len(cl002(inserted)) == 1


def test_prompt_variable_used_in_a_message_is_reported_once():
    code = (
        "def f(t):\n"
        "    system_prompt = f'Time {datetime.now()}. Help.'\n"
        "    return [{'role': 'system', 'content': system_prompt}, {'role': 'user', 'content': t}]\n"
    )
    assert len(cl002(code)) == 1


def test_a_date_before_the_time_is_measured_not_unknown():
    """MCP-client-claude: 'Current date: {current_date}, current time: {current_time}'."""
    code = (
        "def f():\n"
        "    current_date = datetime.now().strftime('%A, %B %d, %Y')\n"
        "    current_time = datetime.now().strftime('%I:%M %p')\n"
        "    system_prompt = f'Date: {current_date}. Time: {current_time}. You help.'\n"
    )
    [f] = cl002(code)
    assert f.facts["Changing value"] == "current_time"
    assert f.facts["Position in prompt"] == "character 43"  # len('Date: ') + len('Wednesday, September 30, 2026') + len('. Time: ')


# ---------------------------------------------------------------- built once per conversation

def test_prompt_built_only_when_missing_is_frozen_for_the_conversation():
    """mycomputer / calbot: the system message is added once, then the list is reused."""
    code = (
        "def chat(text, messages=None):\n"
        "    if messages is None:\n"
        "        messages = [{'role': 'system', 'content': f'Time {datetime.now()}. Help.'}]\n"
        "    messages.append({'role': 'user', 'content': text})\n"
    )
    assert cl002(code) == []
    code2 = (
        "def chat(messages):\n"
        "    if not any(m['role'] == 'system' for m in messages):\n"
        "        messages.insert(0, {'role': 'system', 'content': f'Time {datetime.now()}. Help.'})\n"
    )
    assert cl002(code2) == []


def test_prompt_built_before_the_chat_loop_is_frozen_for_the_session():
    """flowlens: the system prompt is built once, then every turn of the loop reuses it."""
    code = (
        "def chat(backend):\n"
        "    system_prompt = f'Time {datetime.now()}. Help.'\n"
        "    messages = []\n"
        "    while True:\n"
        "        messages.append(input())\n"
        "        backend.ask(system_prompt, messages)\n"
    )
    assert cl002(code) == []


def test_prompt_rebuilt_on_every_message_is_still_flagged():
    """OlegUserBot / Jarvis: the handler runs per message and rebuilds the prompt each time."""
    code = (
        "def handle(text, history):\n"
        "    system_prompt = f'Time {datetime.now()}. Help.'\n"
        "    for turn in history:\n"
        "        log(turn)\n"
        "    return ask(system_prompt, history, text)\n"
    )
    assert len(cl002(code)) == 1


def test_result_of_a_call_given_a_timestamp_is_not_a_timestamp():
    """adk-python gepa sample: results = run_gepa(output_dir=dir_with_time); the best
    instruction it returns doesn't change per request."""
    code = (
        "def main(client):\n"
        "    out = f'runs/{datetime.now()}'\n"
        "    results = run_gepa(output_dir=out)\n"
        "    client.run(instructions=results.best['system_instruction'])\n"
    )
    assert cl002(code) == []


@pytest.mark.parametrize("test, built_once", [
    ("messages is None", True),
    ("not has_system", True),
    ("not messages or not isinstance(messages[0], SystemMessage)", True),
    ("user.is_admin and not debug", False),   # an ordinary condition, checked on every call
    ("mode == 'chat'", False),
])
def test_only_missing_checks_count_as_built_once(test, built_once):
    code = (
        "def f(messages, has_system, user, debug, mode):\n"
        f"    if {test}:\n"
        "        system_prompt = f'Time {datetime.now()}. Help.'\n"
    )
    assert (cl002(code) == []) is built_once
