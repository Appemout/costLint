"""Regression tests for scanner accuracy fixes (SCN-1 .. SCN-8, CLI-3)."""

import pytest

from costlint.scanner import iter_python_files, scan_source


def rules(code: str, rule_id: str):
    return [f for f in scan_source(code) if f.rule_id == rule_id]


# ---------------------------------------------------------------- CL002 (SCN-2, SCN-3, SCN-8)

def in_func(code: str) -> str:
    """Wrap a snippet in a function: CL002 only applies to prompts built per call."""
    return "def handle(request):\n" + "".join("    " + line + "\n" for line in code.splitlines())


def cl002(code: str):
    wrapped = in_func(code)
    compile(wrapped, "<snippet>", "exec")  # a snippet that doesn't parse would pass vacuously
    return rules(wrapped, "CL002")


class TestCL002:
    def test_constant_concatenation_is_not_dynamic(self):  # SCN-2
        code = 'BASE = "a"\nEXTRA = "b"\nSYSTEM_PROMPT = BASE + EXTRA\n'
        assert cl002(code) == []

    def test_format_with_static_args_is_not_dynamic(self):  # SCN-2
        code = 'SYSTEM_PROMPT = "You are {}".format(COMPANY_NAME)\n'
        assert cl002(code) == []

    def test_join_of_constants_is_not_dynamic(self):  # SCN-2
        code = 'SYSTEM_PROMPT = "\\n".join([PART_A, PART_B])\n'
        assert cl002(code) == []

    def test_concatenation_with_dynamic_prefix_is_flagged(self):
        code = 'import uuid\nSYSTEM_PROMPT = "ID " + str(uuid.uuid4()) + " You are helpful."\n'
        assert len(cl002(code)) == 1

    def test_format_with_dynamic_arg_is_flagged(self):
        code = 'SYSTEM_PROMPT = "Time {} - you are helpful".format(datetime.now())\n'
        assert len(cl002(code)) == 1

    def test_dynamic_after_prefix_window_is_not_flagged(self):  # SCN-3
        code = 'SYSTEM_PROMPT = f"""' + "x" * 400 + '{datetime.now()}"""\n'
        assert cl002(code) == []

    def test_dynamic_inside_prefix_window_is_flagged(self):  # SCN-3
        code = 'SYSTEM_PROMPT = f"""' + "x" * 100 + '{datetime.now()}"""\n'
        assert len(cl002(code)) == 1

    def test_long_static_constant_pushes_dynamic_past_window(self):  # SCN-3
        prompt = 'SYSTEM_PROMPT = BASE + f"Now: {datetime.now()}"'
        assert rules(f'BASE = "{"y" * 300}"\n' + in_func(prompt), "CL002") == []
        assert len(rules('BASE = "short"\n' + in_func(prompt), "CL002")) == 1

    def test_dict_with_content_before_role(self):  # SCN-8
        code = 'msg = {"content": f"{uuid.uuid4()} hi", "role": "system"}\n'
        assert len(cl002(code)) == 1

    def test_name_hint_requires_whole_tokens(self):
        # "known" contains "now" as a substring but isn't a time value
        code = 'SYSTEM_PROMPT = f"Known issues: {known_issues}"\n'
        assert cl002(code) == []

    def test_session_id_variable_is_flagged(self):
        code = 'def f(session_id):\n    system_prompt = f"Session {session_id}. You are helpful."\n'
        assert len(rules(code, "CL002")) == 1

    def test_instructions_kwarg_is_checked(self):
        code = 'client.responses.create(model="m", instructions=f"{datetime.now()} be nice", max_output_tokens=5)\n'
        assert len(cl002(code)) == 1

    def test_module_level_prompt_is_built_once_so_not_flagged(self):  # real-world testing
        code = 'SYSTEM_PROMPT = f"Time {datetime.now()} - id {uuid.uuid4()}. You are helpful."\n'
        assert rules(code, "CL002") == [] and len(cl002(code)) == 1

    @pytest.mark.parametrize("expr", [
        "today.strftime('%Y-%m-%d')", "datetime.now().strftime('%B %d, %Y')", "date.today()",
        "datetime.now().date()", "now.strftime('%A, %B %-d, %Y')",
    ])
    def test_date_only_values_are_not_per_request(self, expr):  # khoj, gpt-researcher
        assert cl002(f'system_prompt = f"Today is {{{expr}}}. You are helpful."') == []

    @pytest.mark.parametrize("expr", ["datetime.now().strftime('%Y-%m-%d %H:%M')", "datetime.now()", "datetime.today()"])
    def test_time_of_day_values_are_flagged(self, expr):
        assert len(cl002(f'system_prompt = f"Now is {{{expr}}}. You are helpful."')) == 1


# ---------------------------------------------------------------- CL001 (SCN-4, SCN-5, SCN-6)

class TestCL001:
    def test_while_not_flag_never_updated(self):  # SCN-4
        code = "def f():\n  while not done:\n    client.messages.create(model='m', max_tokens=5)\n"
        assert len(rules(code, "CL001")) == 1

    def test_while_not_flag_updated_in_body_is_bounded(self):
        code = (
            "def f():\n  done = False\n  while not done:\n"
            "    r = client.messages.create(model='m', max_tokens=5)\n    done = bool(r)\n"
        )
        assert rules(code, "CL001") == []

    def test_while_one(self):  # SCN-4
        code = "while 1:\n    client.messages.create(model='m', max_tokens=5)\n"
        assert len(rules(code, "CL001")) == 1

    def test_for_itertools_count(self):  # SCN-4
        code = "import itertools\nfor i in itertools.count():\n    client.chat.completions.create(model='m', messages=[])\n"
        assert len(rules(code, "CL001")) == 1

    def test_for_range_is_bounded(self):
        code = "for i in range(3):\n    agent.run('x')\n"
        assert rules(code, "CL001") == []

    def test_return_counts_as_exit(self):  # SCN-6
        code = (
            "def f():\n  while True:\n    r = client.messages.create(model='m', max_tokens=5)\n"
            "    if r:\n      return r\n"
        )
        assert rules(code, "CL001") == []

    def test_raise_counts_as_exit(self):  # SCN-6
        code = (
            "def f():\n  attempts = 0\n  while True:\n    try:\n"
            "      return client.messages.create(model='m', max_tokens=5)\n"
            "    except Exception:\n      attempts += 1\n      if attempts > 3:\n        raise\n"
        )
        assert rules(code, "CL001") == []

    def test_break_in_nested_loop_does_not_count(self):
        code = (
            "while True:\n    client.messages.create(model='m', max_tokens=5)\n"
            "    for x in items:\n        break\n"
        )
        assert len(rules(code, "CL001")) == 1

    def test_guard_name_on_left_side(self):  # SCN-6
        code = "while max_turns > attempts:\n    client.messages.create(model='m', max_tokens=5)\n"
        assert rules(code, "CL001") == []

    def test_local_function_that_calls_llm(self):
        code = (
            "def do_work(t):\n    return client.messages.create(model='m', max_tokens=5)\n"
            "while True:\n    do_work('x')\n"
        )
        assert len(rules(code, "CL001")) == 1

    @pytest.mark.parametrize("call", ["process_csv(row)", "rerun_cleanup()", "task_list()", "fetch_rows()"])
    def test_non_llm_name_calls_are_ignored(self, call):  # SCN-5
        code = f"while True:\n    {call}\n"
        assert rules(code, "CL001") == []

    @pytest.mark.parametrize("call", ["http_client.send(req)", "redis_client.execute()", "session.get(url)"])
    def test_non_llm_client_methods_are_ignored(self, call):  # SCN-5
        code = f"while True:\n    {call}\n"
        assert rules(code, "CL001") == []


# ---------------------------------------------------------------- CL004 (SCN-7)

class TestCL004:
    def test_short_reasoning_function_with_loop_not_flagged(self):  # SCN-7
        code = (
            "def deep_research(q):\n    model = 'claude-opus-5.5'\n"
            "    for step in range(3):\n        client.messages.create(model=model, max_tokens=5)\n"
        )
        assert rules(code, "CL004") == []

    def test_short_single_call_function_flagged(self):
        code = "def helper(q):\n    return client.messages.create(model='claude-opus-5.5', max_tokens=5)\n"
        found = rules(code, "CL004")
        assert len(found) == 1
        assert found[0].metadata == {"model": "claude-opus-5.5"}

    @pytest.mark.parametrize("model", ["gpt-4o", "o1-mini", "gpt-4o-mini", "claude-haiku-4.5", "gpt-4o-2024-08-06"])
    def test_non_flagship_models(self, model):  # SCN-7
        code = f"def classify(q):\n    return client.messages.create(model='{model}', max_tokens=5)\n"
        assert rules(code, "CL004") == []

    @pytest.mark.parametrize("model", ["o1", "o3", "o1-preview", "claude-opus-5.5", "gpt-4.5-preview"])
    def test_flagship_models(self, model):
        code = f"def classify(q):\n    return client.messages.create(model='{model}', max_tokens=5)\n"
        assert len(rules(code, "CL004")) == 1

    def test_module_level_model_constant_resolved(self):
        code = "MODEL = 'claude-opus-5.5'\ndef classify(q):\n    return client.messages.create(model=MODEL, max_tokens=5)\n"
        assert len(rules(code, "CL004")) == 1


# ---------------------------------------------------------------- CL005 (SCN-1)

class TestCL005:
    def test_playwright_mcp_stdio_params(self):
        code = 'params = StdioServerParameters(command="npx", args=["@playwright/mcp@latest"])\n'
        found = rules(code, "CL005")
        assert len(found) == 1
        assert found[0].severity == "low"

    def test_mcp_servers_config_dict(self):
        code = 'cfg = {"mcpServers": {"browser": {"command": "npx", "args": ["chrome-devtools-mcp"]}}}\n'
        assert len(rules(code, "CL005")) == 1

    def test_docstring_mention_ignored(self):
        code = 'def f():\n    """Uses @playwright/mcp under the hood."""\n    return 1\n'
        assert rules(code, "CL005") == []

    def test_prose_string_ignored(self):
        code = 'print("Enable the browser MCP server in settings")\n'
        assert rules(code, "CL005") == []

    def test_http_mcp_not_flagged(self):
        code = 'args = ["@modelcontextprotocol/server-fetch"]\n'
        assert rules(code, "CL005") == []


# ---------------------------------------------------------------- shared file iteration (CLI-3)

def test_iter_python_files_skips_tests(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "conftest.py").write_text("")
    (tmp_path / "test_app.py").write_text("")
    (tmp_path / "app.py").write_text("")
    (tmp_path / "notes.txt").write_text("")
    assert [p.name for p in iter_python_files(tmp_path)] == ["app.py"]
    # An explicitly passed test file is still scanned
    assert list(iter_python_files(tmp_path / "test_app.py")) == [tmp_path / "test_app.py"]


def test_findings_sorted_by_line():
    code = (
        "def classify(t):\n    return client.messages.create(model='claude-opus-5.5')\n"
        "SYSTEM_PROMPT = f'{datetime.now()}'\n"
    )
    lines = [f.line_number for f in scan_source(code)]
    assert lines == sorted(lines)


class TestCL002FormatOffsets:  # E2E: live fix moved values to the end of a .format() template
    def test_escaped_json_braces_do_not_count_as_dynamic_fields(self):
        static = "x" * 300
        code = f'system_prompt = """Reply as JSON {{{{"a": 1}}}}. {static} Time: {{now}}""".format(now=datetime.now())'
        assert cl002(code) == []

    def test_dynamic_field_late_in_template_is_not_flagged(self):
        code = f'system_prompt = "{"y" * 300} id={{sid}}".format(sid=uuid4())'
        assert cl002(code) == []

    def test_dynamic_field_early_is_flagged(self):
        code = 'system_prompt = "Time {now}. " + "".format() if False else "Time {now}. You help.".format(now=datetime.now())'
        assert len(cl002('system_prompt = "Time {now}. You help.".format(now=datetime.now())')) == 1

    def test_static_field_before_dynamic_one(self):
        code = 'system_prompt = "{company} at {now}".format(company="Acme", now=datetime.now())'
        assert len(cl002(code)) == 1

    def test_positional_fields(self):
        assert len(cl002('system_prompt = "{} {}".format("Bot", uuid4())')) == 1

    def test_field_of_unknown_length_before_dynamic_one_makes_no_claim(self):
        """COMPANY is defined elsewhere: it could be 5 or 5,000 characters, so the position of
        the time after it is unknown."""
        code = 'system_prompt = "{company} at {now}".format(company=COMPANY, now=datetime.now())'
        assert cl002(code) == []
