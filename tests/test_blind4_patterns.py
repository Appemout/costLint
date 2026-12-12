"""Regression tests from blind round 4 (15 new repos: litellm, google/adk-python, instructor,
skyvern, langroid, vanna, graphrag, ...). Each false alarm or miss found there is
reproduced here in a minimal form."""

import pytest

from costlint.scanner import scan_source


def rules(code: str) -> list[str]:
    return [f.rule_id for f in scan_source(code)]


# ---------------------------------------------------------------- CL003 false alarms

@pytest.mark.parametrize(
    "call",
    [
        # litellm internals: the limit travels in a forwarded parameter bundle
        "handler.completion(model=model, messages=messages, optional_params=optional_params)",
        "self.acompletion(model=model, data=data, api_key=key)",
        "router.acompletion(model=m, messages=msgs, **kwargs)",
        "client.chat.completions.create(model=m, messages=msgs, request_params=params)",
        # ADK: a request object carries the generation config
        "self._llm.generate_content_async(llm_request, stream=False)",
        "llm.generate_content_async(request)",
        # Test doubles never reach a model
        "litellm.completion(model=m, messages=msgs, mock_response='hi')",
        "mock_model.generate_content_async(req, stream)",
        "fake_client.chat.completions.create(model=m, messages=msgs)",
    ],
)
def test_cl003_skips_calls_whose_limit_is_elsewhere(call):
    assert rules(f"def f(model, messages, m, msgs, key, data, params, llm_request, request, req, stream, kwargs):\n    return {call}\n") == []


def test_cl003_flag_constants_are_not_parameter_bundles():
    """drop_params=True is a flag: the call still has no limit (litellm policy endpoints)."""
    code = "async def f(router, m, msgs):\n    return await router.acompletion(model=m, messages=msgs, drop_params=True)\n"
    assert rules(code) == ["CL003"]


def test_cl003_extra_body_is_not_a_limit():
    """AutoGPT passes extra_body={usage flags}; it doesn't hold the output limit."""
    code = "async def f(client, m, msgs, extra_body):\n    return await client.chat.completions.create(model=m, messages=msgs, extra_body=extra_body)\n"
    assert rules(code) == ["CL003"]


def test_start_chat_outside_gemini_is_not_a_gemini_chat():
    """langroid's ChatAgent.start_chat(question) is not Gemini's chat factory."""
    assert rules("agent = ChatAgent(cfg)\nagent.start_chat('question')\n") == []


def test_start_chat_with_configured_messages_is_capped():
    """litellm/vertex: the limit is passed on each send_message(**optional_params)."""
    code = (
        "import vertexai\n"
        "def f(llm_model, prompt, optional_params):\n"
        "    chat = llm_model.start_chat()\n"
        "    return chat.send_message(prompt, **optional_params)\n"
    )
    assert rules(code) == []


def test_legacy_gemini_start_chat_without_limit_is_still_flagged():
    code = (
        "import google.generativeai as genai\n"
        "model = genai.GenerativeModel('gemini-2.0-flash')\n"
        "chat = model.start_chat()\n"
        "reply = chat.send_message('hi')\n"
    )
    assert rules(code) == ["CL003"]


# ---------------------------------------------------------------- CL003 misses (recall)

@pytest.mark.parametrize(
    "config",
    [
        "types.GenerateContentConfig(response_mime_type='application/json')",
        "types.GenerateContentConfig(candidate_count=1, thinking_config=tc)",
        "{'tools': tools}",
    ],
)
def test_inline_config_without_output_limit_is_flagged(config):
    code = f"def f(client, tools, tc):\n    return client.models.generate_content(model='gemini-2.5-flash', contents='x', config={config})\n"
    assert rules(code) == ["CL003"]


@pytest.mark.parametrize(
    "config",
    [
        "types.GenerateContentConfig(max_output_tokens=200)",
        "types.GenerateContentConfig(**settings)",
        "{'max_output_tokens': 200}",
        "{**base, 'temperature': 0}",
        "cfg",
        "build_config()",
    ],
)
def test_config_with_or_possibly_with_limit_is_not_flagged(config):
    code = f"def f(client, settings, base, cfg, build_config):\n    return client.models.generate_content(model='m', contents='x', config={config})\n"
    assert rules(code) == []


# ---------------------------------------------------------------- CL001 false alarms

@pytest.mark.parametrize(
    "call",
    [
        "await run_pass(get_llm_router())",      # litellm: a getter, not a call to the model
        "prepare_org_llm_runtime(org)",         # skyvern: setup step
        "live.update(generate_table())",        # instructor CLI: renders a table
    ],
)
def test_cl001_name_heuristic_skips_getters_and_non_llm_nouns(call):
    code = f"async def watch(org, live, run_pass):\n    while True:\n        {call}\n        await asyncio.sleep(5)\n"
    assert rules(code) == []


def test_cl001_name_heuristic_still_counts_llm_helpers():
    """Provider words in an imported helper's name count: babyagi's gpt_call(prompt)."""
    for helper in ("gpt_call(t)", "ask_llm(t)", "call_openai(t)", "claude_complete(t)"):
        code = f"def run(t):\n    while True:\n        {helper}\n"
        assert rules(code) == ["CL001"], helper


def test_cl001_task_words_alone_dont_make_an_llm_call():
    """classify_ticket() defined elsewhere may or may not call a model: not counted by name.
    Defined in the same file and calling a model, it is (call graph)."""
    unknown = "def run(t):\n    while True:\n        classify_ticket(t)\n"
    assert rules(unknown) == []
    local = (
        "def classify_ticket(t):\n"
        "    return client.messages.create(model='m', max_tokens=5, messages=[t])\n"
        "def run(t):\n    while True:\n        classify_ticket(t)\n"
    )
    assert rules(local) == ["CL001"]


def test_cl001_scheduled_monitor_loop_is_not_runaway():
    """swarms eth monitor: analyse new transactions, then sleep; meant to run forever."""
    code = (
        "async def monitor(self):\n"
        "    while True:\n"
        "        try:\n"
        "            for tx in self.w3.eth.get_block('latest').transactions:\n"
        "                print(self.agent.run(str(tx)))\n"
        "            await asyncio.sleep(1)\n"
        "        except Exception:\n"
        "            await asyncio.sleep(1)\n"
    )
    assert rules(code) == []


def test_cl001_retry_loop_with_backoff_is_still_flagged():
    """babyagi: retry the model until its output parses, forever. A sleep doesn't bound it."""
    code = (
        "def check(prompt):\n"
        "    while True:\n"
        "        response = gpt_call(prompt)\n"
        "        try:\n"
        "            return json.loads(response)\n"
        "        except Exception:\n"
        "            time.sleep(1)\n"
        "            continue\n"
    )
    assert rules(code) == ["CL001"]
    no_exit = "def chat(llm, h):\n    while True:\n        h.append(llm.invoke(h))\n        if h:\n            time.sleep(1)\n"
    assert rules(no_exit) == ["CL001"]  # a sleep inside an if doesn't pace every pass


def test_cl001_deadline_bounds_a_retry_loop():
    """skyvern poll_otp_value: retries on errors, but gives up at a deadline."""
    code = (
        "async def poll(client, timeout_datetime):\n"
        "    while True:\n"
        "        if datetime.utcnow() >= timeout_datetime:\n"
        "            return None\n"
        "        try:\n"
        "            return await client.messages.create(model='m', max_tokens=5, messages=[])\n"
        "        except Exception:\n"
        "            continue\n"
    )
    assert rules(code) == []


def test_cl001_loop_paced_by_an_input_stream():
    """ADK live sample: the loop processes frames as they arrive on the stream."""
    code = (
        "async def monitor(client, input_stream):\n"
        "    while True:\n"
        "        req = await input_stream.get()\n"
        "        client.models.generate_content(model='m', contents=req, config=cfg)\n"
    )
    assert rules(code) == []


# ---------------------------------------------------------------- blind round 5 (CL001)

def test_cl001_ipc_client_send_is_not_an_llm_call():
    """livekit: a token-renewal loop sends IPC requests through self._client.send()."""
    code = (
        "class Tokens:\n"
        "    async def create_token(self, c):\n"
        "        await self._client.send(Request(c))\n"
        "    async def keep_current(self, delay):\n"
        "        while True:\n"
        "            await asyncio.sleep(delay)\n"
        "            await self.create_token('x')\n"
    )
    assert rules(code) == []


def test_cl001_method_names_alone_are_not_llm_calls():
    # CL001 counts real SDK calls, not method names: in blind reviews x.send()/x.run() named
    # non-LLM calls (IPC, HTTP, routers) more often than LLM ones.
    code = "def run(llm_client):\n    while True:\n        llm_client.send(messages)\n"
    assert rules(code) == []


def test_cl001_console_loop_waiting_on_prompt_toolkit_is_human_paced():
    """livekit console: each turn waits for the user to type at a prompt() call."""
    code = (
        "from prompt_toolkit import prompt\n"
        "def _text_mode(c):\n"
        "    text = prompt('User input: ')\n"
        "    c.agent.run(text)\n"
        "def console(c):\n"
        "    while True:\n"
        "        _text_mode(c)\n"
    )
    assert rules(code) == []


def test_cl001_frame_generator_is_not_an_llm_call():
    """pipecat: a video loop renders frames with generate_gradient_frame()."""
    code = "async def loop(track):\n    while True:\n        track.push(generate_gradient_frame())\n"
    assert rules(code) == []


# ---------------------------------------------------------------- two-model review

@pytest.mark.parametrize("modalities, flagged", [('["IMAGE"]', False), ('["TEXT", "IMAGE"]', True), ('("IMAGE",)', False)])
def test_image_only_generation_needs_no_token_limit(modalities, flagged):
    """Both reviewers (Claude and GPT) marked image-only Gemini calls as false alarms."""
    code = f"def f(client):\n    return client.models.generate_content(model='m', contents='x', config=types.GenerateContentConfig(response_modalities={modalities}))\n"
    assert (rules(code) == ["CL003"]) is flagged
    dict_code = f"from google import genai\ndef f(client):\n    return client.models.generate_content(model='m', contents='x', config={{'response_modalities': {modalities}}})\n"
    assert (rules(dict_code) == ["CL003"]) is flagged


# ---------------------------------------------------------------- blind round 6

def test_receiver_bound_to_a_test_double_is_not_a_real_call():
    """trulens dummy app: self.api = DummyAPI(); self.api.completion(...) never reaches a model."""
    code = (
        "class DummyLLM:\n"
        "    def __init__(self):\n"
        "        self.api = DummyAPI()\n"
        "    def generate(self, prompt):\n"
        "        return self.api.completion(model='m', temperature=0, prompt=prompt)\n"
    )
    assert rules(code) == []


def test_class_instantiation_is_not_an_llm_call_by_name():
    """deepeval: a polling loop builds PromptHttpResponse(...) objects; no model is called."""
    code = (
        "def poll(http):\n"
        "    while True:\n"
        "        data = http.get('/prompts')\n"
        "        resp = PromptHttpResponse(**data)\n"
    )
    assert rules(code) == []


def test_cl001_completion_callback_is_not_an_llm_call():
    """pipecat mock server: an audio loop awaits futures made by completion_callback()."""
    code = (
        "async def drain(self):\n"
        "    while True:\n"
        "        fut = loop.create_future()\n"
        "        self.src.write_frames(b'', completion=completion_callback(fut))\n"
        "        await fut\n"
    )
    assert rules(code) == []
