"""Regression tests for scanner accuracy fixes (SCN-1 .. SCN-8, CLI-3)."""

import re

import pytest

from costlint.scanner import iter_python_files, scan_source


def rules(code: str, rule_id: str):
    return [f for f in scan_source(code) if f.rule_id == rule_id]


# ---------------------------------------------------------------- CL002 (SCN-2, SCN-3, SCN-8)

def in_func(code: str) -> str:
    """Wrap a snippet in a function: CL002 only applies to prompts built per call."""
    return "def handle(request):\n" + "".join("    " + line + "\n" for line in code.splitlines())


def cl002(code: str, history: bool = True):
    """With history=True the prompt assigned on the last line is sent with the chat history
    after it, so a changing value anywhere in it breaks the cache for that history."""
    if history:
        name = re.match(r"\s*(\w+)\s*=", code.splitlines()[-1]).group(1)
        code += f"\nclient.chat(system={name}, messages=request.history)"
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

    def test_time_at_the_end_with_nothing_after_is_not_flagged(self):
        code = 'SYSTEM_PROMPT = f"""' + "x" * 400 + '{datetime.now()}"""'
        assert cl002(code, history=False) == []  # the fixed start still caches
        assert len(cl002(code)) == 1  # the chat history after it doesn't

    def test_long_fixed_text_after_the_time_is_flagged_without_history(self):
        code = 'SYSTEM_PROMPT = f"""Now {datetime.now()}. ' + "x" * 4000 + '"""'
        assert len(cl002(code, history=False)) == 1
        short = 'SYSTEM_PROMPT = f"""Now {datetime.now()}. ' + "x" * 3000 + '"""'
        assert cl002(short, history=False) == []  # under ~1,000 tokens: too short to cache

    def test_text_from_a_constant_before_the_time_does_not_hide_it(self):
        prompt = 'SYSTEM_PROMPT = BASE + f"Now: {datetime.now()}"\nclient.chat(system=SYSTEM_PROMPT, messages=request.history)'
        assert len(rules(f'BASE = "{"y" * 300}"\n' + in_func(prompt), "CL002")) == 1

    def test_dict_with_content_before_role(self):  # SCN-8
        code = 'msgs = [{"content": f"{uuid.uuid4()} hi", "role": "system"}, *request.history]\n'
        assert len(cl002(code, history=False)) == 1

    def test_name_hint_requires_whole_tokens(self):
        # "known" contains "now" as a substring but isn't a time value
        code = 'SYSTEM_PROMPT = f"Known issues: {known_issues}"\n'
        assert cl002(code) == []

    def test_session_id_before_shared_rules_is_flagged(self):
        rules_text = "x" * 4000
        code = f'def f(session_id):\n    system_prompt = f"Session {{session_id}}. {rules_text}"\n'
        [f] = rules(code, "CL002")
        assert f.facts["Changes"] == "per user or conversation"

    def test_session_id_before_only_that_users_history_is_not_flagged(self):
        """The history is that user's own, so a per-user value before it costs nothing extra."""
        code = 'system_prompt = f"Session {session_id}. You are helpful."'
        assert cl002(code) == []

    def test_instructions_kwarg_is_checked(self):
        code = 'client.responses.create(model="m", instructions=f"{datetime.now()} be nice", input=request.history)\n'
        assert len(cl002(code, history=False)) == 1

    def test_module_level_prompt_is_built_once_so_not_flagged(self):  # real-world testing
        code = 'SYSTEM_PROMPT = f"Time {datetime.now()} - id {uuid.uuid4()}. You are helpful."'
        sent = code + "\nclient.chat(system=SYSTEM_PROMPT, messages=history)\n"
        assert rules(sent, "CL002") == [] and len(cl002(code)) == 1

    @pytest.mark.parametrize("expr", [
        "today.strftime('%Y-%m-%d')", "datetime.now().strftime('%B %d, %Y')", "date.today()",
        "datetime.now().date()", "now.strftime('%A, %B %-d, %Y')",
    ])
    def test_date_only_values_are_not_per_request(self, expr):  # khoj, gpt-researcher
        assert cl002(f'system_prompt = f"Today is {{{expr}}}. You are helpful."') == []  # even with history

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
    def test_short_function_without_simple_task_signs_not_flagged(self):
        # 0.6.0 flagged every short one-call function; length alone says nothing about the task.
        code = "def helper(q):\n    return client.messages.create(model='claude-opus-5.5', max_tokens=4096, messages=q)\n"
        assert rules(code, "CL004") == []

    def test_small_output_limit_is_a_sign(self):
        code = "def helper(q):\n    return client.messages.create(model='claude-opus-5.5', max_tokens=5)\n"
        found = rules(code, "CL004")
        assert len(found) == 1
        assert found[0].metadata == {"model": "claude-opus-5.5"}
        assert found[0].facts["Simple task"] == "the output limit is 5 tokens"

    @pytest.mark.parametrize("limit", [300, 1])
    def test_limit_boundary_flagged(self, limit):
        code = f"def helper(q):\n    return client.messages.create(model='o3', max_completion_tokens={limit}, messages=q)\n"
        assert len(rules(code, "CL004")) == 1

    @pytest.mark.parametrize("limit", ["301", "0", "N", "5.0"])
    def test_limit_not_small_or_unknown_not_flagged(self, limit):
        code = f"def helper(q):\n    return client.messages.create(model='o3', max_completion_tokens={limit}, messages=q)\n"
        assert rules(code, "CL004") == []

    def test_limit_in_config_dict(self):
        code = (
            "def helper(q):\n    m = genai.GenerativeModel(model_name='gemini-2.5-pro')\n"
            "    return m.generate_content(q, generation_config={'max_output_tokens': 20})\n"
        )
        assert len(rules(code, "CL004")) == 1

    @pytest.mark.parametrize("name", ["classify_ticket", "routeQuery", "get_sentiment", "triage", "tag_post"])
    def test_name_words_are_signs(self, name):
        code = f"def {name}(q):\n    return client.messages.create(model='claude-opus-5.5', messages=q)\n"
        assert len(rules(code, "CL004")) == 1

    @pytest.mark.parametrize("name", ["stage_post", "extract_hints", "summarize", "check", "routes_planner_x"])
    def test_other_names_are_not_signs(self, name):
        # "tag" inside "stage" isn't the word tag; extract/summarize/check name hard tasks too.
        code = f"def {name}(q):\n    return client.messages.create(model='claude-opus-5.5', messages=q)\n"
        assert rules(code, "CL004") == []

    @pytest.mark.parametrize("prompt", [
        "Is this spam? Answer yes or no.",
        "Reply with only the category name.",
        "Respond with a single word: positive, negative or neutral.",
        "Give a 1-2 word search keyword.",
        "Return only the label.",
    ])
    def test_short_answer_prompt_is_a_sign(self, prompt):
        code = (
            f"PROMPT = {prompt!r}\n"
            "def ask(q):\n"
            "    return client.messages.create(model='claude-opus-5.5', system=PROMPT, messages=q)\n"
        )
        found = rules(code, "CL004")
        assert len(found) == 1
        assert found[0].facts["Simple task"] == "the prompt asks for a one-word, label or yes/no answer"

    @pytest.mark.parametrize("extra", [
        "Think step by step.", "Explain your answer.", "Write a detailed report.", "Use 500 words.",
    ])
    def test_prompt_asking_for_reasoning_or_long_output_not_flagged(self, extra):
        code = (
            f"PROMPT = 'Answer yes or no. ' + {extra!r}\n"
            "def classify(q):\n"
            f"    p = 'Answer yes or no. {extra}'\n"
            "    return client.messages.create(model='claude-opus-5.5', max_tokens=5, system=p, messages=q)\n"
        )
        assert rules(code, "CL004") == []

    def test_short_answer_words_in_a_long_spec_not_flagged(self):
        # anthropic-cookbook content_moderation: "yes/no" describes one field of a rule-writing task.
        spec = "Write the rules as JSON. " * 130 + 'Each field has "judge": a precise yes/no instruction.'
        code = (
            f"SPEC = {spec!r}\n"
            "def compile_rule(q):\n"
            "    return client.messages.create(model='claude-opus-5.5', max_tokens=8000, system=SPEC, messages=q)\n"
        )
        assert len(spec) > 3000
        assert rules(code, "CL004") == []
        # The same call with a short prompt is still reported.
        assert len(rules("SPEC = 'Answer yes/no.'\n" + code.split("\n", 1)[1], "CL004")) == 1

    def test_media_input_not_flagged(self):
        code = (
            "def classify(image_b64):\n"
            "    return client.messages.create(model='claude-opus-5.5', max_tokens=5, messages=image_b64)\n"
        )
        assert rules(code, "CL004") == []

    def test_chat_history_not_flagged(self):
        # A phone agent replying in a conversation: a short limit, but an open task.
        code = (
            "def get_ai_response(conversation_history):\n"
            "    return client.messages.create(model='claude-opus-5.5', max_tokens=200,\n"
            "                                  messages=conversation_history)\n"
        )
        assert rules(code, "CL004") == []
        assert len(rules(code.replace("conversation_history", "msgs"), "CL004")) == 1

    def test_model_name_without_llm_call_not_flagged(self):
        # A router's price table: it names o1 but calls no model.
        code = (
            "def route_task(q):\n"
            "    return registry.calculate_cost(model='o1', output_tokens=100)\n"
        )
        assert rules(code, "CL004") == []

    def test_agent_with_tools_not_flagged(self):
        code = "def route(q):\n    return client.messages.create(model='claude-opus-5.5', tools=TOOLS, messages=q)\n"
        assert rules(code, "CL004") == []

    @pytest.mark.parametrize("name", ["test_classify", "evaluate_router", "classify_baseline", "judge_label"])
    def test_test_and_eval_functions_not_flagged(self, name):
        code = f"def {name}(q):\n    return client.messages.create(model='claude-opus-5.5', max_tokens=5, messages=q)\n"
        assert rules(code, "CL004") == []

    @pytest.mark.parametrize("path", ["evals/router.py", "benchmark/run.py", "src/bench_models.py"])
    def test_eval_paths_not_flagged(self, path):
        code = "def classify(q):\n    return client.messages.create(model='claude-opus-5.5', max_tokens=5, messages=q)\n"
        assert [f for f in scan_source(code, path) if f.rule_id == "CL004"] == []

    def test_module_level_script_flagged(self):
        code = (
            "import anthropic\nclient = anthropic.Anthropic()\n"
            "r = client.messages.create(model='claude-opus-5.5', max_tokens=10,\n"
            "    messages=[{'role': 'user', 'content': 'Is this positive? Answer yes or no.'}])\n"
        )
        found = rules(code, "CL004")
        assert len(found) == 1 and found[0].line_number == 3
        assert "This code uses a top-tier model" in found[0].explanation

    @pytest.mark.parametrize("arg", ["model_name", "model_id"])
    def test_other_model_argument_names(self, arg):
        code = f"def classify(q):\n    llm = ChatAnthropic({arg}='claude-opus-5.5')\n    return llm.invoke(q)\n"
        assert len(rules(code, "CL004")) == 1

    def test_image_generation_model_not_flagged(self):
        code = "def classify(q):\n    return client.models.generate_content(model='gemini-3-pro-image-preview', contents=q)\n"
        assert rules(code, "CL004") == []

    @pytest.mark.parametrize("model", ["gemini-2.5-pro", "gemini-1.5-pro-latest", "models/gemini-3-pro-preview",
                                       "gemini-3.1-pro-preview", "o3-pro", "gpt-5-pro"])
    def test_new_top_tier_models(self, model):
        code = f"def classify(q):\n    return client.models.generate_content(model='{model}', contents=q)\n"
        assert len(rules(code, "CL004")) == 1

    @pytest.mark.parametrize("model", ["gemini-pro", "gemini-1.0-pro", "gemini-2.5-flash", "claude-sonnet-5",
                                       "gpt-5", "o3-mini", "mistral-large-pro"])
    def test_mid_and_small_tiers_not_flagged(self, model):
        code = f"def classify(q):\n    return client.models.generate_content(model='{model}', contents=q)\n"
        assert rules(code, "CL004") == []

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

    @pytest.mark.parametrize("command", [
        "npx -y @playwright/mcp@latest --headless",       # agno MCPTools(command=...)
        "npx -y @browsermcp/mcp@0.1.3",                   # a default setting
        "npx.cmd @playwright/mcp",
        "/usr/local/bin/node node_modules/@playwright/mcp/cli.js",
    ])
    def test_whole_command_line(self, command):
        found = rules(f"tools = MCPTools(command={command!r})\n", "CL005")
        assert len(found) == 1
        assert found[0].facts == {"Server": command}

    @pytest.mark.parametrize("text", [
        "npx @playwright/mcp@latest --help",               # checks that it's installed
        "npx @playwright/mcp --version",
        "   npx @playwright/mcp --port 8931",               # part of a printed message
        "Run npx @playwright/mcp to start the browser",     # a sentence
        "pip install @playwright/mcp",                      # not a launcher
    ])
    def test_command_like_text_not_flagged(self, text):
        assert rules(f"x = {text!r}\n", "CL005") == []

    @pytest.mark.parametrize("code", [
        'args = ["-y", f"@playwright/mcp@{MCP_VERSION}"]\n',
        "args = ['-y', 'chrome-devtools-mcp@' + version]\n",
        "cli = cache / 'node_modules/@playwright/mcp/cli.js'\n",
        "found = glob('*/node_modules/@playwright/mcp/cli.js')\n",
    ])
    def test_version_added_in_code_or_installed_path(self, code):
        assert len(rules(code, "CL005")) == 1

    def test_installed_path_to_other_files_not_flagged(self):
        assert rules("doc = 'node_modules/@playwright/mcp/README.md'\n", "CL005") == []

    @pytest.mark.parametrize("code", [
        'KNOWN_SERVERS = [{"name": "browser", "command": "npx", "args": ["@playwright/mcp"]}]\n',
        'MCP_MARKET = {"browser": {"args": ["@playwright/mcp"]}}\n',
        'PRESETS = [{"args": ["chrome-devtools-mcp@latest"]}]\n',
        'POPULAR_SERVERS = {"browser": {"args": ["-y", "@playwright/mcp"]}}\n',
        'RECOMMENDED_MCP = [{"command": "npx -y @playwright/mcp@latest"}]\n',
        'def build_catalog():\n    return [{"args": ["@playwright/mcp"]}]\n',
        'SEED = [{"name": "puppeteer", "args": ["@modelcontextprotocol/server-puppeteer"], "enabled": False}]\n',
        'TOOL = {"command": "npx chrome-devtools-mcp@latest", "status": "disabled"}\n',
    ])
    def test_catalogs_and_switched_off_entries_not_flagged(self, code):
        assert rules(code, "CL005") == []

    @pytest.mark.parametrize("code", [
        # An app's own server table, started at run time: not a catalog.
        'MCP_SERVER_REGISTRY = {"browser": {"args": ["@playwright/mcp"]}}\n',
        'MCP_SERVER_CATALOG = {"browser": {"args": ["puppeteer-mcp-server"]}}\n',
        'class Catalog:\n    ARGS = ["@playwright/mcp"]\n',
        'SERVER = {"args": ["@playwright/mcp"], "enabled": True}\n',
    ])
    def test_server_tables_still_flagged(self, code):
        assert len(rules(code, "CL005")) == 1

    @pytest.mark.parametrize("path", ["src/mcp_catalog.py", "app/registry/servers.py", "marketplace.py",
                                      "webui/mcp_presets_api.py"])
    def test_catalog_modules_not_flagged(self, path):
        code = 'SERVERS = {"browser": {"args": ["@playwright/mcp"]}}\n'
        assert [f for f in scan_source(code, path) if f.rule_id == "CL005"] == []
        assert len([f for f in scan_source(code, "app/agent.py") if f.rule_id == "CL005"]) == 1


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
        assert cl002(code, history=False) == []
        [f] = cl002(code)
        assert f.facts["Changing value"] == "datetime.now()"

    def test_dynamic_field_late_in_template_is_not_flagged(self):
        code = f'system_prompt = "{"y" * 300} id={{sid}}".format(sid=uuid4())'
        assert cl002(code, history=False) == []

    def test_dynamic_field_early_is_flagged(self):
        assert len(cl002('system_prompt = "Time {now}. You help.".format(now=datetime.now())')) == 1
        long = "x" * 4000
        assert len(cl002(f'system_prompt = "Time {{now}}. {long}".format(now=datetime.now())', history=False)) == 1

    def test_static_field_before_dynamic_one(self):
        code = 'system_prompt = "{company} at {now}".format(company="Acme", now=datetime.now())'
        assert len(cl002(code)) == 1

    def test_positional_fields(self):
        assert len(cl002('system_prompt = "{} {}".format("Bot", uuid4())')) == 1

    def test_field_of_unknown_length_before_dynamic_one(self):
        """COMPANY is defined elsewhere: what comes before the time doesn't matter, only what
        comes after it."""
        code = 'system_prompt = "{company} at {now}".format(company=COMPANY, now=datetime.now())'
        assert cl002(code, history=False) == []
        assert len(cl002(code)) == 1
