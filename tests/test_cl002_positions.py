"""CL002 positions and dates, from a targeted search of 761 GitHub files (2026-12-06).

Each case is a false alarm found there, in minimal form, next to the real problem it must
still catch."""

import pytest

from costlint.scanner import scan_source


def cl002(code: str):
    return [f for f in scan_source(code) if f.rule_id == "CL002"]


# Sends system_prompt with the chat history after it, so a changing value in it matters.
SEND = "    return client.chat(messages=[{'role': 'system', 'content': system_prompt}, *history])\n"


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
    code = "def f(history):\n    current_time = datetime.now().strftime('%H:%M')\n    system_prompt = f'Now {current_time}. You help.'\n" + SEND
    assert len(cl002(code)) == 1


def test_date_format_spec_and_year_are_not_dynamic():
    assert cl002("def f():\n    system_prompt = f'Today is {datetime.utcnow():%Y-%m-%d}. Help.'\n") == []
    assert cl002("def f():\n    now = datetime.now()\n    system_prompt = f'Year {now.year}. Help.'\n") == []
    assert len(cl002("def f(history):\n    system_prompt = f'Time {datetime.now():%H:%M}. Help.'\n" + SEND)) == 1


def test_a_parameter_named_current_date_is_a_date():
    assert cl002("def f(current_date):\n    system_prompt = f'Date: {current_date}. Help.'\n") == []


# ---------------------------------------------------------------- what comes after the value

def test_template_defined_in_the_file_measures_the_text_after_the_field():
    rules = "x" * 4000
    early = f"SYSTEM_PROMPT = 'Time: {{now}}. {rules}'\ndef f():\n    system_prompt = SYSTEM_PROMPT.format(now=datetime.now())\n"
    [f] = cl002(early)
    assert f.facts["Cacheable content after it"] == "4,002 characters (about 1,000 tokens) of fixed text"
    late = f"SYSTEM_PROMPT = '{rules} Time: {{now}}'\ndef f():\n    system_prompt = SYSTEM_PROMPT.format(now=datetime.now())\n"
    assert cl002(late) == []  # nothing after the time, no history: the fixed start still caches


def test_short_prompt_for_one_question_is_silent():
    """moonlight94-t: [SystemMessage(time + 600 characters), HumanMessage(question)] sent once."""
    code = (
        "def f(llm, q, profile):\n"
        "    now = datetime.now().strftime('%H:%M')\n"
        "    note = f\"Earlier: {profile['query_history'][:5]}\"\n"
        "    messages = [SystemMessage(content=f'Time {now}. Help.'), HumanMessage(content=q + note)]\n"
        "    return llm.invoke(messages)\n"
    )
    assert cl002(code) == []
    # the same with the conversation sent as messages after it
    assert len(cl002(code.replace("HumanMessage(content=q + note)", "*history, HumanMessage(content=q)")
                     .replace("def f(llm, q, profile)", "def f(llm, q, profile, history)"))) == 1


def test_a_few_past_questions_pasted_in_text_are_not_history():
    def code(cut):
        return (
            "def f(llm, q, past):\n"
            "    system_prompt = f'Time {datetime.now()}. Help.'\n"
            f"    return llm.chat(messages=[{{'role': 'system', 'content': system_prompt}}, {{'role': 'user', 'content': f'{{q}} {{past_history{cut}}}'}}])\n"
        )
    assert cl002(code("[:5]")) == []
    assert cl002(code("[-3:]")) == []
    assert len(cl002(code(""))) == 1      # the whole conversation as text grows turn by turn
    assert len(cl002(code("[1:]"))) == 1  # nearly all of it


def test_template_from_elsewhere_makes_no_claim():
    """ii-researcher: self.config.system_prompt.format(current_date=now). Where the field sits
    in the template isn't visible, so 'character 0' would be a guess."""
    code = "def f(self):\n    system_prompt = self.config.system_prompt.format(t=datetime.now())\n"
    assert cl002(code) == []


def test_prompt_of_unknown_length_before_the_time_makes_no_claim():
    """langgraph examples: base_system_prompt + f'Today is: {now}'."""
    code = "def f(base_system_prompt):\n    system_prompt = base_system_prompt + f'Today is: {datetime.now()}'\n"
    assert cl002(code) == []


def test_list_prompt_counts_the_lines_after_the_time():
    """canvas-hyperscribe: the time is the last of 9 lines, so nothing fixed follows it."""
    lines = ", ".join(repr("y" * 900) for _ in range(5))
    late = f"def f():\n    system_prompt = '\\n'.join([{lines}, f'Now is {{datetime.now().isoformat()}}.'])\n"
    assert cl002(late) == []
    early = f"def f():\n    system_prompt = '\\n'.join([f'Now is {{datetime.now().isoformat()}}.', {lines}])\n"
    assert len(cl002(early)) == 1


# ---------------------------------------------------------------- message position

def test_system_message_appended_or_returned_is_not_the_prefix():
    appended = "def f(messages):\n    messages.append({'role': 'system', 'content': f'UTC {datetime.now()}'})\n"
    assert cl002(appended) == []  # goes after the history, and stays fixed once in it
    returned = "def time_note():\n    return {'role': 'system', 'content': f'Time {datetime.now()}'}\n"
    assert cl002(returned) == []


def test_system_message_first_in_the_list_is_flagged():
    first = "def f(t, history):\n    messages = [{'role': 'system', 'content': f'Time {datetime.now()}. Help.'}, *history, {'role': 'user', 'content': t}]\n"
    assert len(cl002(first)) == 1
    alone = "def f(t):\n    messages = [{'role': 'system', 'content': f'Time {datetime.now()}. Help.'}, {'role': 'user', 'content': t}]\n"
    assert cl002(alone) == []  # one question, short prompt: nothing cacheable after the time
    inserted = "def f(messages):\n    messages.insert(0, {'role': 'system', 'content': f'Time {datetime.now()}'})\n"
    assert len(cl002(inserted)) == 1


def test_prompt_variable_used_in_a_message_is_reported_once():
    code = (
        "def f(t, history):\n"
        "    system_prompt = f'Time {datetime.now()}. Help.'\n"
        "    return [{'role': 'system', 'content': system_prompt}, *history, {'role': 'user', 'content': t}]\n"
    )
    assert len(cl002(code)) == 1


def test_a_date_before_the_time_is_not_the_changing_value():
    """MCP-client-claude: 'Current date: {current_date}, current time: {current_time}'."""
    code = (
        "def f(history):\n"
        "    current_date = datetime.now().strftime('%A, %B %d, %Y')\n"
        "    current_time = datetime.now().strftime('%I:%M %p')\n"
        "    system_prompt = f'Date: {current_date}. Time: {current_time}. You help.'\n"
    ) + SEND
    [f] = cl002(code)
    assert f.facts["Changing value"] == "current_time"
    assert f.facts["Changes"] == "on every request"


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
        "    return client.chat(messages=[{'role': 'system', 'content': system_prompt}, *history, text])\n"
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
        "def f(messages, has_system, user, debug, mode, history):\n"
        f"    if {test}:\n"
        "        system_prompt = f'Time {datetime.now()}. Help.'\n"
        + SEND
    )
    assert (cl002(code) == []) is built_once


# ---------------------------------------------------------------- CL002 rebuild (2026-12-12)

def test_system_message_stored_first_then_put_before_the_history():
    code = (
        "def f(history, q):\n"
        "    message = {'role': 'system', 'content': f'Time {datetime.now()}. Help.'}\n"
        "    TAIL\n"
    )
    assert len(cl002(code.replace("TAIL", "return [message, *history]"))) == 1
    assert len(cl002(code.replace("TAIL", "return client.chat(messages=[message] + history)"))) == 1
    assert cl002(code.replace("TAIL", "return client.chat(messages=[message, {'role': 'user', 'content': q}])")) == []


def test_system_message_inserted_before_existing_history_is_flagged():
    code = "def f(history):\n    history.insert(0, {'role': 'system', 'content': f'Time {datetime.now()}. Help.'})\n"
    assert len(cl002(code)) == 1


def test_a_time_after_a_user_id_is_still_found():
    """The user ID is that user's own; the time after it still breaks the cache for the history."""
    code = (
        "def f(user_id, history):\n"
        "    system_prompt = f'User {user_id}. Time {datetime.now()}. Help.'\n"
    ) + SEND
    [f] = cl002(code)
    assert f.facts["Changing value"] == "datetime.now()"


def test_text_appended_to_the_prompt_later_counts_as_fixed_text_after_it():
    rules = "x" * 4000
    code = (
        "def f():\n"
        "    system_prompt = f'Time {datetime.now()}.'\n"
        f"    system_prompt += '{rules}'\n"
    )
    assert len(cl002(code)) == 1
    assert cl002(code.replace(rules, "short")) == []


def test_gemini_config_with_contents_history():
    code = (
        "def f(client, history):\n"
        "    return client.models.generate_content(model='m', contents=history,\n"
        "        config=types.GenerateContentConfig(system_instruction=f'Time {datetime.now()}. Help.'))\n"
    )
    assert len(cl002(code)) == 1
    assert cl002(code.replace("contents=history", "contents='hi'")) == []


# ---------------------------------------------------------------- from the blind check (2026-12-12)

def test_user_data_looked_up_by_the_user_id_is_per_user():
    """Stylo: the user's saved preferences, read by their ID, are the same on every request of
    that user, and only that user's own history follows them."""
    code = (
        "def f(req, messages, db):\n"
        "    prefs = db.document(req.userId).get().to_dict()\n"
        "    system_prompt = {'role': 'system', 'content': f'You are Stylo. Prefs: {json.dumps(prefs)}. Be nice.'}\n"
        "    messages = [system_prompt] + messages\n"
    )
    assert cl002(code) == []
    timed = code.replace("Prefs: {json.dumps(prefs)}", "Prefs: {json.dumps(prefs)} at {datetime.now()}")
    [f] = cl002(timed)
    assert f.facts["Changing value"] == "datetime.now()"


def test_a_time_note_added_after_the_history_is_not_flagged():
    """Fern_Insta: [system] + history[:-1] + [newest] + [time_note]."""
    code = (
        "def f(self, history):\n"
        "    note = {'role': 'system', 'content': f'Time {datetime.now()}'}\n"
        "    messages = EXPR\n"
        "    return client.chat(messages=messages)\n"
    )
    assert cl002(code.replace("EXPR", "[{'role': 'system', 'content': 'hi'}] + history[:-1] + [history[-1]] + [note]")) == []
    assert cl002(code.replace("EXPR", "history + [note]")) == []
    assert len(cl002(code.replace("EXPR", "[note] + history"))) == 1
    assert len(cl002(code.replace("EXPR", "SYSTEM + [note] + history"))) == 1  # jay3425/ChatBot


def test_agent_with_a_memory_object_sends_the_history():
    """taiconnect: Agent(system_prompt=..., session_manager=...) with a template from another
    file; the time is a keyword argument of .format()."""
    code = (
        "async def on_message(message, user_id, sm):\n"
        "    current_time = datetime.now().isoformat()\n"
        "    system_prompt = AGENT_PROMPT.format(user_id=user_id, current_time=current_time)\n"
        "    agent = Agent(system_prompt=system_prompt, session_manager=sm)\n"
        "    await agent.invoke(message.content)\n"
    )
    [f] = cl002(code)
    assert f.facts["Changing value"] == "current_time"
    assert cl002(code.replace("session_manager=sm", "session_manager=None")) == []
    assert cl002(code.replace(", current_time=current_time", "")) == []


def test_history_loaded_from_a_file_under_a_history_name():
    """jay3425/ChatBot: messages = load(f), then [system] + [time] + messages."""
    code = (
        "def chat(q):\n"
        "    with open('log.json') as f:\n"
        "        messages = load(f)\n"
        "    return client.chat.completions.create(model='m', max_tokens=9,\n"
        "        messages=[{'role': 'system', 'content': f'Time {datetime.now()}'}] + messages)\n"
    )
    assert len(cl002(code)) == 1
    assert cl002(code.replace("messages = load(f)", "rows = load(f)").replace("+ messages)", "+ rows)")) == []


# ---------------------------------------------------------------- local models have no token bill

LOCAL_BODY = (
    "def chat(history, q):\n"
    "    system_prompt = f'Time {datetime.now()}. Help.'\n"
    "    msgs = [{'role': 'system', 'content': system_prompt}, *history, {'role': 'user', 'content': q}]\n"
    "    return CALL\n"
)


@pytest.mark.parametrize("head, call", [
    ("import ollama\n", "ollama.chat(model='llama3', messages=msgs)"),  # tysonchamp/Small-AI-Agent
    ("from ollama import chat\n", "chat(model='llama3', messages=msgs)"),
    ("import ollama\nclient = ollama.Client(host='http://localhost:11434')\n", "client.chat(model='llama3', messages=msgs)"),
    ("from langchain_ollama import ChatOllama\nllm = ChatOllama(model='llama3')\n", "llm.invoke(msgs)"),
    ("from openai import OpenAI\nclient = OpenAI(base_url='http://localhost:11434/v1', api_key='ollama')\n",
     "client.chat.completions.create(model='llama3', messages=msgs, max_tokens=9)"),
    ("import litellm\n", "litellm.completion(model='ollama/llama3', messages=msgs, max_tokens=9)"),
])
def test_local_models_are_not_flagged(head, call):
    assert cl002(head + LOCAL_BODY.replace("CALL", call)) == []


@pytest.mark.parametrize("head, call", [
    ("from openai import OpenAI\nclient = OpenAI()\n",
     "client.chat.completions.create(model='gpt-4o', messages=msgs, max_tokens=9)"),
    ("import ollama\nfrom openai import OpenAI\nclient = OpenAI()\n",  # one paid request is enough
     "client.chat.completions.create(model='gpt-4o', messages=msgs, max_tokens=9) or ollama.chat(model='x', messages=msgs)"),
    ("from anthropic import Client\nclient = Client()\n",  # a Client that isn't Ollama's
     "client.messages.create(model='claude', system=system_prompt, messages=history, max_tokens=9)"),
])
def test_paid_models_next_to_local_ones_are_still_flagged(head, call):
    assert len(cl002(head + LOCAL_BODY.replace("CALL", call))) == 1


def test_prompt_sent_from_another_function_uses_the_files_requests():
    code = (
        "import ollama\n"
        "def build(history):\n"
        "    return [{'role': 'system', 'content': f'Time {datetime.now()}'}, *history]\n"
        "def run(history):\n"
        "    return ollama.chat(model='llama3', messages=build(history))\n"
    )
    assert cl002(code) == []
    paid = code.replace("import ollama\n", "from openai import OpenAI\nclient = OpenAI()\n") \
        .replace("ollama.chat(model='llama3', messages=build(history))",
                 "client.chat.completions.create(model='gpt-4o', messages=build(history), max_tokens=9)")
    assert len(cl002(paid)) == 1


def test_ollama_cloud_models_are_still_flagged():
    """optimusio/ultron_agent: ollama.chat(model='qwen3-coder:480b-cloud') runs on Ollama's servers."""
    code = "import ollama\n" + LOCAL_BODY.replace("CALL", "ollama.chat(model='qwen3-coder:480b-cloud', messages=msgs)")
    assert len(cl002(code)) == 1
    assert cl002(code.replace("480b-cloud", "480b")) == []


def test_a_name_used_for_both_a_local_and_a_paid_client_is_not_local():
    """rapmd73/Companion: clientAI = ollama.Client() in one function, = openai.OpenAI() in another."""
    code = (
        "import ollama, openai\n"
        "def get_ollama(messages):\n"
        "    clientAI = ollama.Client(timeout=9)\n"
        "    return clientAI.chat(model='llama3', messages=messages)\n"
        "def get_openai(history, key):\n"
        "    clientAI = openai.OpenAI(api_key=key)\n"
        "    system_prompt = f'Time {datetime.now()}. Help.'\n"
        "    return clientAI.chat.completions.create(model='gpt-4o',\n"
        "        messages=[{'role': 'system', 'content': system_prompt}, *history])\n"
    )
    found = [f.rule_id for f in scan_source(code)]
    assert found.count("CL002") == 1
    assert found.count("CL003") == 1  # the paid call still has no output limit


def test_a_name_shared_with_a_paid_client_that_has_a_chat_method():
    """Same name for ollama.Client() and a paid client called the same way (Cohere v2: client.chat)."""
    code = (
        "import ollama, cohere\n"
        "def get_ollama(messages):\n"
        "    clientAI = ollama.Client(timeout=9)\n"
        "    return clientAI.chat(model='llama3', messages=messages)\n"
        "def get_cohere(history, key):\n"
        "    clientAI = cohere.ClientV2(api_key=key)\n"
        "    system_prompt = f'Time {datetime.now()}. Help.'\n"
        "    return clientAI.chat(model='command-r',\n"
        "        messages=[{'role': 'system', 'content': system_prompt}, *history])\n"
    )
    assert [f.rule_id for f in scan_source(code)].count("CL002") == 1
    alone = code.replace("    clientAI = cohere.ClientV2(api_key=key)\n", "    pass\n")
    assert [f.rule_id for f in scan_source(alone)].count("CL002") == 0  # then it is the Ollama client
