"""Regression tests from scanning real open-source agent repos (swarm, babyagi, crewAI,
browser-use, anthropic-quickstarts, openai-agents-python, gpt-researcher, ...).

Each snippet is a minimal reduction of a pattern found in the wild, labelled with what
CostLint got wrong before the fix.
"""

import io
import sys

import pytest

from costlint import cli, patcher
from costlint.scanner import scan_source


def rules(code):
    return [f.rule_id for f in scan_source(code, "agent.py")]


# ------------------------------------------------------------------ CL001: human-paced loops

def test_repl_loop_waiting_for_input_is_not_flagged():  # was a false positive (swarm REPL)
    code = '''
while True:
    user_input = input("> ")
    messages.append({"role": "user", "content": user_input})
    response = client.run(agent=agent, messages=messages)
'''
    assert "CL001" not in rules(code)


def test_websocket_chat_loop_is_not_flagged():
    code = '''
async def chat(websocket):
    while True:
        text = await websocket.receive_text()
        reply = await client.chat.completions.create(model="m", messages=[], max_tokens=50)
        await websocket.send_text(reply)
'''
    assert "CL001" not in rules(code)


def test_autonomous_loop_without_input_is_still_flagged():
    code = '''
while True:
    response = client.run(agent=agent, messages=messages)
    messages = response.messages
'''
    assert rules(code) == ["CL001"]


# ------------------------------------------------------------------ CL001: retry-on-error loops

def test_retry_until_valid_json_is_flagged():  # was a missed leak (babyagi)
    code = '''
def check_existing_functions(user_input):
    while True:
        response = gpt_call(prompt)
        try:
            result = json.loads(response)
            if "function_found" in result:
                return result
            raise ValueError("Invalid JSON structure")
        except Exception:
            continue
'''
    found = scan_source(code, "agent.py")
    assert [f.rule_id for f in found] == ["CL001"]
    assert "retried forever" in found[0].explanation


def test_retry_on_any_error_with_continue_is_flagged():
    code = '''
while True:
    try:
        resp = client.messages.create(model="m", messages=[], max_tokens=10)
    except Exception:
        time.sleep(5)
        continue
    break
'''
    assert rules(code) == ["CL001"]


@pytest.mark.parametrize("error", ["RateLimitError", "openai.RateLimitError", "ResourceExhausted",
                                   "(RateLimitError, TooManyRequests)"])
def test_retry_only_on_rate_limits_is_not_flagged(error):  # a refused (429) request isn't billed
    code = f'''
while True:
    try:
        resp = client.messages.create(model="m", messages=[], max_tokens=10)
    except {error}:
        time.sleep(5)
        continue
    break
'''
    assert rules(code) == []


def test_retry_with_attempt_limit_is_not_flagged():
    code = '''
attempts = 0
while True:
    attempts += 1
    try:
        return client.messages.create(model="m", messages=[], max_tokens=10)
    except RateLimitError:
        if attempts >= max_retries:
            raise
        continue
'''
    assert "CL001" not in rules(code)


def test_handler_that_reraises_is_not_a_retry_loop():
    code = '''
def run():
    while True:
        resp = client.messages.create(model="m", messages=[], max_tokens=10)
        try:
            return parse(resp)
        except ValueError as e:
            raise RuntimeError("bad output") from e
'''
    assert "CL001" not in rules(code)


def test_swallowed_side_effect_error_does_not_skip_exit():
    code = '''
def run():
    while True:
        resp = client.messages.create(model="m", messages=[], max_tokens=10)
        try:
            log_metrics(resp)
        except Exception:
            pass
        if resp.done:
            return resp
'''
    assert "CL001" not in rules(code)


def test_retry_in_nested_for_loop_does_not_flag_outer_loop():
    code = '''
def run():
    while True:
        resp = client.messages.create(model="m", messages=[], max_tokens=10)
        for item in resp.items:
            try:
                handle(item)
            except Exception:
                continue
        if resp.done:
            return resp
'''
    assert "CL001" not in rules(code)


# ------------------------------------------------------------------ LLM endpoint matching

def test_mongodb_create_index_is_not_an_llm_call():  # was a false positive (openai-agents)
    code = 'await self._messages.create_index([("session_id", 1)])\n'
    assert rules(code) == []


def test_assistants_thread_message_is_not_a_completion():  # was a false positive (swarm)
    code = 'client.beta.threads.messages.create(thread_id=t, role="user", content=q)\n'
    assert rules(code) == []


@pytest.mark.parametrize("call", [
    'client.chat.completions.create(model="m", messages=[])',
    'client.beta.messages.create(model="m", messages=[])',
    'client.responses.create(model="m", input="x")',
    'client.beta.chat.completions.parse(model="m", messages=[])',
    'openai.ChatCompletion.create(model="m", messages=[])',  # openai<1.0
    'client.chat.completions.create_with_completion(model="m", messages=[])',  # instructor
    'litellm.completion(model="gpt-4o", messages=messages)',
    'completion(model="gpt-4o", messages=messages)',  # from litellm import completion
    'await acompletion(model="gpt-4o", messages=messages)',
])
def test_uncapped_completion_endpoints_are_flagged(call):  # litellm was a missed leak (babyagi)
    assert rules(f"r = {call}\n") == ["CL003"]


@pytest.mark.parametrize("call", [
    'litellm.completion(model="gpt-4o", messages=messages, max_tokens=100)',
    'model.generate_content("hi", generation_config={"max_output_tokens": 100})',
    'completion(text)',  # an unrelated local function called completion
    'self.completion(prompt)',
])
def test_capped_or_unrelated_calls_are_not_flagged(call):
    assert rules(f"r = {call}\n") == []


def test_litellm_call_in_unbounded_loop_is_flagged():
    code = '''
while True:
    r = completion(model="gpt-4o", messages=messages, max_tokens=10)
    messages.append(r)
'''
    assert rules(code) == ["CL001"]


# ------------------------------------------------------------------ CL005

@pytest.mark.parametrize("value", [
    "browser_use.mcp.client",       # Python module path (browser-use)
    "browser_use_mcp_errors",       # identifier
    "browser-use-mcp",              # device/app name
    "mcp__puppeteer__puppeteer_navigate",  # tool name
    "mcp-server-fetch",             # not a browser server
])
def test_non_server_strings_are_not_cl005(value):  # were false positives (browser-use)
    assert rules(f"X = {value!r}\n") == []


@pytest.mark.parametrize("value", [
    "@playwright/mcp",
    "@playwright/mcp@latest",
    "puppeteer-mcp-server",
    "@modelcontextprotocol/server-puppeteer",
    "chrome-devtools-mcp@latest",
    "@browsermcp/mcp",
    "@agent-infra/mcp-server-browser",
    "mcp/playwright",
])
def test_browser_mcp_server_packages_are_cl005(value):
    assert rules(f"X = {value!r}\n") == ["CL005"]


def test_cl005_reported_once_per_file():  # was 8 findings for one server (quickstarts)
    code = '''
TOOLS = ["mcp__puppeteer__puppeteer_navigate", "mcp__puppeteer__puppeteer_click"]
SERVERS = {"puppeteer": {"command": "npx", "args": ["puppeteer-mcp-server"]}}
BACKUP = {"command": "npx", "args": ["@playwright/mcp@latest"]}
'''
    found = scan_source(code, "client.py")
    assert [f.rule_id for f in found] == ["CL005"] and found[0].line_number == 3


# ------------------------------------------------------------------ auto-fix and CLI

def test_cl003_fix_is_sized_to_the_reply_not_a_fixed_250():
    findings = scan_source('r = client.chat.completions.create(model="m", messages=[])\n', "a.py")
    prompt = patcher.build_prompt("x = 1\n", findings)
    assert "max_tokens=250" not in prompt and "never truncated" in prompt
    assert "250" not in findings[0].recommended_fix


def test_cli_does_not_crash_on_unencodable_console(monkeypatch):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    cli._make_console_safe()
    print("WARNING ⚠ path …/agent.py")
    stream.flush()
    assert b"WARNING" in raw.getvalue()


def test_queue_worker_loop_is_not_flagged():  # was a false positive (openai-agents memory worker)
    code = '''
async def _worker(self):
    while True:
        item = await self._queue.get()
        try:
            if item is STOP:
                return
            await client.responses.create(model="m", input=item, max_output_tokens=100)
        except Exception as exc:
            log(exc)
'''
    assert "CL001" not in rules(code)


def test_dict_get_does_not_count_as_waiting():
    code = '''
while True:
    cfg = settings.get("x")
    client.run(agent=agent, messages=messages)
'''
    assert rules(code) == ["CL001"]


def test_loop_waiting_on_get_input_helper_is_not_flagged():  # was a false positive (aider)
    code = '''
class Coder:
    def run_one(self, msg):
        return self.client.chat.completions.create(model="m", messages=[], max_tokens=10)

    def run(self):
        while True:
            user_message = self.get_input()
            self.run_one(user_message)
'''
    assert "CL001" not in rules(code)


def test_while_not_pending_updated_by_method_call_is_bounded():  # was a false positive (open-interpreter)
    code = '''
def __next__(self):
    while not self._pending:
        events = client.run(agent=agent, messages=messages)
        self._pending.extend(events)
    return self._pending.popleft()
'''
    assert "CL001" not in rules(code)


def test_function_named_completion_is_not_an_llm_call():  # was a false positive (codex sdk)
    code = '''
def process(self, n):
    return _completion(n)

def drain(self):
    while True:
        self._cursor.process(next_item())
'''
    assert rules(code) == []


def test_other_objects_method_with_same_name_is_not_self_call():
    code = '''
class A:
    def ask(self):
        return client.messages.create(model="m", messages=[], max_tokens=5)

    def loop(self):
        while True:
            self.helper.ask()
'''
    assert rules(code) == []


@pytest.mark.parametrize("wait_line", [
    "message = await self.transport.receive(mailbox)",  # pydantic-ai sub-agent worker
    "await self._wake.wait()",                           # pydantic-ai session naming
    "text = await self._next_input()",                   # pydantic-ai session runtime
])
def test_event_paced_loops_are_not_flagged(wait_line):  # were false positives (pydantic-ai)
    code = f'''
async def loop(self):
    while True:
        {wait_line}
        await agent.run(prompt)
'''
    assert "CL001" not in rules(code)


def test_retry_counted_by_helper_is_not_flagged():  # was a false positive (pydantic-ai)
    code = '''
async def request(self):
    while True:
        try:
            return await client.messages.create(model="m", messages=[], max_tokens=10)
        except RetryModelRequest as retry:
            await self._start_next_attempt(retry)
            continue
'''
    assert "CL001" not in rules(code)


def test_wait_with_arguments_is_not_paced():
    code = '''
while True:
    asyncio.wait(tasks)
    client.run(agent=agent, messages=messages)
'''
    assert rules(code) == ["CL001"]


@pytest.mark.parametrize("call", [
    "self.client.messages.create(src=from_number, dst=to_number, text=message)",  # Plivo (camel)
    "client.messages.create(body='hi', from_='+1555', to='+1666')",              # Twilio
])
def test_sms_messages_create_is_not_an_llm_call(call):  # was a false positive (camel)
    assert rules(f"r = {call}\n") == []


def test_messages_create_with_only_kwargs_unpack_is_llm_but_maybe_capped():
    assert rules("r = client.messages.create(**params)\n") == []  # **kwargs may carry max_tokens


def test_system_prompt_object_with_timestamp_is_not_cl002():  # was a false positive (pydantic-ai)
    code = "def f(part):\n    system = SystemPromptPart(content, timestamp=part.timestamp)\n"
    assert rules(code) == []


def test_singular_instruction_variable_is_not_a_system_prompt():  # was a false positive (camel)
    code = "def f():\n    instruction = template.format(method=random.choice(methods), prompt=prompt)\n"
    assert rules(code) == []


def test_instructions_and_system_variables_still_checked():
    assert rules('def f(history):\n    instructions = f"{datetime.now()} You are a bot."\n'
                 '    return client.responses.create(instructions=instructions, input=history)\n') == ["CL002", "CL003"]
    assert rules('def f(history):\n    SYSTEM_MSG = f"{uuid4()} You are a bot."\n'
                 '    return [{"role": "system", "content": SYSTEM_MSG}, *history]\n') == ["CL002"]


def test_cl002_fix_moves_dynamic_values_instead_of_deleting():  # live run deleted the date
    findings = scan_source('def f(history):\n    SYSTEM_PROMPT = f"Now: {datetime.now()}. You are a researcher."\n'
                           '    return [{"role": "system", "content": SYSTEM_PROMPT}, *history]\n', "a.py")
    assert [f.rule_id for f in findings] == ["CL002"]
    prompt = patcher.build_prompt("x = 1\n", findings)
    assert "into the user message (preferred)" in prompt and "Never delete" in prompt


def test_bot_id_in_module_level_agent_instructions_is_not_flagged():  # agno (blind test)
    code = """
coordinator = Agent(
    instructions=["Answer questions.", f"Mention <@{researcher_user_id}>."],
)
"""
    assert rules(code) == []


def test_voice_loop_waiting_for_recording_is_not_flagged():  # mem0 (blind test)
    code = """
def run():
    while True:
        record_audio(path)
        try:
            text = transcribe(path)
            if text == "exit":
                break
            speak(client.chat.completions.create(model="m", messages=[], max_tokens=200))
        except Exception as e:
            print(e)
"""
    assert "CL001" not in rules(code)


def test_loop_calling_local_function_that_reads_input_is_not_flagged():  # khoj (blind test)
    code = """
def _create_chat_configuration():
    name = input("Model name: ")
    client.chat.completions.create(model=name, messages=[], max_tokens=5)

def setup():
    while True:
        try:
            _create_chat_configuration()
            break
        except Exception as e:
            log(e)
"""
    assert "CL001" not in rules(code)


def test_today_helper_is_date_level_not_per_request():  # open_deep_research (blind round 2)
    code = '''
def plan(topic):
    system_instructions = query_writer_instructions.format(topic=topic, today=get_today_str())
    supervisor_system_prompt = PROMPT.format(date=today)
'''
    assert rules(code) == []


def test_system_token_count_is_not_a_prompt():  # langchain (blind round 2)
    code = '''
def trim(system_message):
    system_tokens = token_counter([system_message])
'''
    assert rules(code) == []


def test_gemini_limit_set_on_model_object_is_respected():  # TaskWeaver (blind round 3)
    code = '''
class Gemini:
    def __init__(self, cfg):
        self.model = genai.GenerativeModel(cfg.model, generation_config={"max_output_tokens": 2048})

    def chat(self, messages):
        return self.model.generate_content(messages, stream=False)
'''
    assert rules(code) == []


def test_gemini_without_model_config_is_still_flagged():
    code = '''
model = genai.GenerativeModel("gemini-2.5-flash")
response = model.generate_content(prompt)
'''
    assert rules(code) == ["CL003"]


# ------------------------------------------------------------------ Gemini chat API (user report)

GEMINI_CHATBOT = '''
from google import genai

client = genai.Client(api_key=api_key)
chat = client.chats.create(model="gemini-3.5-flash-lite")

while True:
    user_input = input("You: ")
    if user_input.lower() == "exit":
        break
    response = chat.send_message(user_input)
    print("AI:", response.text)
'''


def test_gemini_chat_without_output_limit_is_flagged():  # was a missed leak (user's chatbot)
    found = scan_source(GEMINI_CHATBOT, "main.py")
    assert [(f.rule_id, f.line_number) for f in found] == [("CL003", 5)]
    assert "GenerateContentConfig(max_output_tokens" in found[0].recommended_fix


@pytest.mark.parametrize("call", [
    'client.chats.create(model="m", config=types.GenerateContentConfig(max_output_tokens=512))',
    'client.chats.create(model="m", config=cfg)',
    'client.chats.create(**chat_kwargs)',
    'slack.chats.create(name="general")',  # not Gemini: no model=
])
def test_gemini_chat_with_config_or_unrelated_is_not_flagged(call):
    assert rules(f"chat = {call}\n") == []


def test_legacy_gemini_start_chat_needs_model_level_limit():
    uncapped = 'model = genai.GenerativeModel("gemini-2.5-flash")\nchat = model.start_chat(history=[])\n'
    capped = ('model = genai.GenerativeModel("gemini-2.5-flash", generation_config={"max_output_tokens": 512})\n'
              'chat = model.start_chat(history=[])\n')
    found = scan_source(uncapped, "a.py")
    assert [f.rule_id for f in found] == ["CL003"] and "generation_config" in found[0].recommended_fix
    assert rules(capped) == []


def test_autonomous_gemini_chat_loop_is_cl001():
    code = '''
chat = client.chats.create(model="m", config=cfg)
while True:
    reply = chat.send_message(next_task)
'''
    assert rules(code) == ["CL001"]


def test_bot_send_message_is_not_an_llm_call():  # Telegram/Slack bots
    code = '''
while True:
    bot.send_message(chat_id, "ping")
'''
    assert rules(code) == []


# ---------------------------------------------------------------- CL005 catalogs (GitHub search, 2026-12-06)

@pytest.mark.parametrize("code", [
    # MCP-SENTINEL: a list of known packages to check a supply chain against
    'KNOWN = ["@modelcontextprotocol/server-github", "@modelcontextprotocol/server-puppeteer", "mcp-server-git"]\n',
    # prismor: browser servers to recognise in a hosting platform
    'BROWSER_SERVERS = ("@playwright/mcp", "playwright-mcp", "puppeteer", "@modelcontextprotocol/server-puppeteer")\n',
    # agent-discover-scanner / MCPAudit: risk database keyed by package
    'RISKS = {"microsoft/playwright-mcp": {"risk": "medium"}}\n',
    'CATALOG = {"npm:@playwright/mcp@0.0.76": "npm-playwright-mcp.json"}\n',
])
def test_cl005_catalogs_of_mcp_servers_are_not_configs(code):
    assert [f.rule_id for f in scan_source(code)] == []


@pytest.mark.parametrize("code", [
    'cfg = {"playwright": {"command": "npx", "args": ["-y", "@playwright/mcp@latest", "--headless"]}}\n',
    'subprocess.run(["npx", "@browsermcp/mcp@latest", "--execute", c])\n',
    'servers = {"fs": {"args": ["@modelcontextprotocol/server-filesystem"]}, "web": {"args": ["@playwright/mcp"]}}\n',
])
def test_cl005_launch_configs_are_still_flagged(code):
    assert [f.rule_id for f in scan_source(code)] == ["CL005"]
