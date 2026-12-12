"""Regression tests from blind round 9 (20 new repos: hermes-agent, headroom, gpt4free,
llama_index, DeepTutor, ai-engineering-from-scratch, ...) and the rescan of the latest code of
the older test repos. Each false alarm is reproduced here in a minimal form, next to the
nearest case that must still be flagged."""

import pytest

from costlint.scanner import scan_source


def rules(code: str) -> list[str]:
    return [f.rule_id for f in scan_source(code)]


# ---------------------------------------------------------------- local servers and stubs

@pytest.mark.parametrize(
    "setup, call",
    [
        # LM Studio (awesome-llm-apps): local URL and a placeholder key
        ('client = OpenAI(base_url="http://localhost:1234/v1", api_key="lm-studio")',
         "client.chat.completions.create(model=m, messages=msgs)"),
        # repro script (headroom): URL from argv, but the key says it's a local stub
        ('client = OpenAI(api_key="local-only", base_url=url)',
         "client.chat.completions.create(model=m, messages=msgs)"),
        # vLLM docs convention
        ('client = OpenAI(api_key="EMPTY", base_url=url)',
         "client.chat.completions.create(model=m, messages=msgs)"),
        # eval fixture (hermes-agent): the client hangs off an agent built with a stub key
        ('agent = AIAgent(base_url=url, api_key="local-not-a-secret")',
         "agent.client.chat.completions.create(model=m, messages=msgs)"),
        # f-string localhost URL
        ('self.client = OpenAI(base_url=f"http://127.0.0.1:{port}/v1", api_key=key)',
         "self.client.chat.completions.create(model=m, messages=msgs)"),
    ],
)
def test_cl003_skips_local_and_stub_clients(setup, call):
    code = f"def f(m, msgs, url, port, key):\n    {setup}\n    return {call}\n"
    assert rules(code) == []


def test_cl003_skips_local_client_in_with_block():
    code = (
        "def f(m, msgs):\n"
        '    with OpenAI(api_key="local-probe", base_url=url) as client:\n'
        "        return client.chat.completions.create(model=m, messages=msgs)\n"
    )
    assert rules(code) == []


def test_cl003_skips_client_wrapping_a_local_client():
    """headroom repro script: a wrapper client around a stub client."""
    code = (
        "def f(m, msgs, url):\n"
        '    with OpenAI(api_key="local-only", base_url=url) as original:\n'
        "        client = HeadroomClient(original_client=original)\n"
        "        return client.chat.completions.create(model=m, messages=msgs)\n"
    )
    assert rules(code) == []


def test_cl003_wrapping_a_remote_client_is_still_flagged():
    code = (
        "def f(m, msgs):\n"
        "    original = OpenAI()\n"
        "    client = HeadroomClient(original_client=original)\n"
        "    return client.chat.completions.create(model=m, messages=msgs)\n"
    )
    assert rules(code) == ["CL003"]


def test_cl003_skips_inline_local_client():
    code = 'def f(m, msgs):\n    return OpenAI(base_url="http://localhost:8000/v1").chat.completions.create(model=m, messages=msgs)\n'
    assert rules(code) == []


@pytest.mark.parametrize(
    "setup",
    [
        "client = OpenAI()",
        'client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])',
        'client = OpenAI(base_url="https://openrouter.ai/api/v1", api_key=key)',
        # a remote URL with a real-looking key is still billed
        'client = OpenAI(base_url=url, api_key="sk-proj-abc")',
    ],
)
def test_cl003_still_flags_remote_clients(setup):
    code = f"def f(m, msgs, url, key):\n    {setup}\n    return client.chat.completions.create(model=m, messages=msgs)\n"
    assert rules(code) == ["CL003"]


def test_cl003_local_client_name_does_not_leak_to_other_clients():
    code = (
        "def f(m, msgs):\n"
        '    local = OpenAI(base_url="http://localhost:1234/v1", api_key="lm-studio")\n'
        "    remote = OpenAI()\n"
        "    local.chat.completions.create(model=m, messages=msgs)\n"
        "    return remote.chat.completions.create(model=m, messages=msgs)\n"
    )
    assert rules(code) == ["CL003"]


@pytest.mark.parametrize(
    "ctor, flagged",
    [
        # ai-engineering-from-scratch labs: ChatOpenAI on a local Ollama proxy
        ('ChatOpenAI(model=m, base_url=f"http://127.0.0.1:{port}/v1", api_key="ollama-local-no-key")', False),
        ('init_chat_model("openai:stub", base_url=base, api_key="local-stub")', False),
        ('ChatOpenAI(model="gpt-4o-mini")', True),
    ],
)
def test_cl003_langchain_local_models(ctor, flagged):
    code = (
        "from langchain_openai import ChatOpenAI\n"
        "from langchain.chat_models import init_chat_model\n"
        f"def f(m, port, base):\n    return {ctor}\n"
    )
    assert (rules(code) == ["CL003"]) is flagged


# ---------------------------------------------------------------- gpt4free

def test_cl003_skips_gpt4free_client():
    """g4f sends requests to free providers: no one is billed per token."""
    code = (
        "from g4f.client import AsyncClient\n"
        "async def main():\n"
        "    client = AsyncClient()\n"
        '    return await client.chat.completions.create(model="auto", messages=[])\n'
    )
    assert rules(code) == []


# ---------------------------------------------------------------- limit in extra_body

def test_cl003_extra_body_model_kwargs_may_hold_limit():
    """llama_index zhipuai: extra_body=self.model_kwargs, whose dict includes max_tokens."""
    code = "def chat(self, msgs):\n    return self._client.chat.completions.create(model=self.model, messages=msgs, extra_body=self.model_kwargs)\n"
    assert rules(code) == []


def test_cl003_extra_body_literal_with_limit():
    code = 'def f(client, m, msgs):\n    return client.chat.completions.create(model=m, messages=msgs, extra_body={"max_tokens": 500})\n'
    assert rules(code) == []


def test_cl003_extra_body_literal_without_limit_still_flagged():
    """awesome-llm-apps: extra_body={"usage": ...} holds no limit."""
    code = 'def f(client, m, msgs):\n    return client.chat.completions.create(model=m, messages=msgs, extra_body={"usage": {"include": True}})\n'
    assert rules(code) == ["CL003"]


# ---------------------------------------------------------------- name-only matches

def test_cl003_bare_messages_create_is_a_database_call():
    """DeepTutor: PocketBase `messages = pb.collection("messages"); messages.create(payload)`."""
    code = 'def f(pb, payload):\n    messages = pb.collection("messages")\n    return messages.create(payload)\n'
    assert rules(code) == []


def test_cl003_client_messages_create_with_request_still_flagged():
    code = "def f(client, m, msgs):\n    return client.messages.create(model=m, messages=msgs)\n"
    assert rules(code) == ["CL003"]


def test_cl003_own_generate_content_method_is_not_gemini():
    """hello-agents: self.writer.generate_content(node, context, level) is the project's own method."""
    code = "class O:\n    def run(self, node, context, level):\n        return self.writer.generate_content(node, context, level)\n"
    assert rules(code) == []


def test_cl003_own_generate_content_with_google_in_a_comment():
    """Only code counts: a docstring or comment that mentions Google doesn't make it Gemini."""
    code = (
        '"""Writes sections; not Google Gemini, our own model."""\n'
        "# see google docs\n"
        "class O:\n    def run(self, node):\n        return self.writer.generate_content(node)\n"
    )
    assert rules(code) == []


def test_cl003_gemini_generate_content_still_flagged():
    code = (
        "from google import genai\n"
        "def f(client, prompt):\n"
        '    return client.models.generate_content(model="gemini-2.5-flash", contents=prompt)\n'
    )
    assert rules(code) == ["CL003"]


# ---------------------------------------------------------------- image models

@pytest.mark.parametrize("model, flagged", [
    ("gemini-3-pro-image-preview", False),
    ("imagen-4.0-generate-001", False),
    ("gemini-3-flash-preview", True),
])
def test_cl003_image_models(model, flagged):
    """awesome-llm-apps: an image model with TEXT and IMAGE modalities, used for the image."""
    code = (
        "from google import genai\n"
        "from google.genai import types\n"
        "async def f(client, prompt):\n"
        f'    return await client.aio.models.generate_content(model="{model}", contents=prompt,\n'
        '        config=types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"]))\n'
    )
    assert (rules(code) == ["CL003"]) is flagged


# ---------------------------------------------------------------- CL002

def test_cl002_conditional_lookup_is_not_dynamic():
    """DeepTutor: instructions=(self.workspace_instructions(ws_id) if x is None else x) is the
    stored per-workspace text, not a value that changes per request."""
    code = (
        "class S:\n"
        "    def ctx(self, binding, instructions=None):\n"
        "        return Ctx(instructions=(\n"
        "            self.workspace_instructions(binding.workspace_id) if instructions is None else instructions))\n"
    )
    assert rules(code) == []


def test_cl002_conditional_with_time_still_flagged():
    code = (
        "def f(client, m, x, history):\n"
        '    return client.messages.create(model=m, max_tokens=100, system=(f"Now: {datetime.now()} rules" if x else "rules"), messages=history)\n'
    )
    assert rules(code) == ["CL002"]
    assert rules(code.replace("messages=history", "messages=[]")) == []  # one question: nothing cached after it


# ---------------------------------------------------------------- misses found by the recall check

def test_cl003_visible_params_dict_without_limit():
    """ai-agent-book coding agent: params = {model, messages, tools, stream}; create(**params)."""
    code = (
        "def step(self, msgs, tools):\n"
        '    params = {"model": self.model, "messages": msgs, "tools": tools, "stream": True}\n'
        "    return self.client.chat.completions.create(**params)\n"
    )
    assert rules(code) == ["CL003"]


@pytest.mark.parametrize("extra", [
    '    params["max_tokens"] = 500\n',   # the dict is changed after it is built
    "    add_limits(params)\n",           # passed to a helper that may add the limit
])
def test_cl003_params_dict_changed_later_is_not_judged(extra):
    code = (
        "def step(self, msgs):\n"
        '    params = {"model": self.model, "messages": msgs}\n'
        + extra +
        "    return self.client.chat.completions.create(**params)\n"
    )
    assert rules(code) == []


def test_cl003_params_dict_with_forwarded_bundle_is_not_judged():
    code = (
        "def step(self, msgs):\n"
        '    params = {"model": self.model, "messages": msgs, "extra_body": self.model_kwargs}\n'
        "    return self.client.chat.completions.create(**params)\n"
    )
    assert rules(code) == []


@pytest.mark.parametrize("call, flagged", [
    # MoneyPrinterTurbo: the endpoint is passed to a tracing helper with the request arguments
    ("trace_sdk_call(provider, url, client.chat.completions.create, model=m, messages=msgs)", True),
    ("trace_sdk_call(provider, url, client.responses.create, model=m, input=prompt)", True),
    ("asyncio.to_thread(client.chat.completions.create, model=m, messages=msgs)", True),
    ("trace_sdk_call(provider, url, litellm.completion, model=m, messages=msgs, drop_params=True)", True),
    ("trace_sdk_call(provider, url, client.chat.completions.create, model=m, messages=msgs, max_tokens=500)", False),
    ("trace_sdk_call(provider, url, client.chat.completions.create, **request)", False),
    # partial(): the limit can still be passed when the partial is called
    ("functools.partial(client.chat.completions.create, model=m, messages=msgs)", False),
    # an Assistants thread message is not a generation request
    ("retry(client.beta.threads.messages.create, model=m, messages=msgs)", False),
])
def test_cl003_endpoint_passed_to_a_helper(call, flagged):
    code = f"def f(client, provider, url, m, msgs, prompt, request):\n    return {call}\n"
    assert (rules(code) == ["CL003"]) is flagged


def test_cl003_none_key_to_own_server_is_still_flagged():
    """Langchain-Chatchat: api_key="NONE" for the app's own API server, which calls a paid model."""
    code = (
        "def f(api_url, kb, msgs, m):\n"
        '    client = openai.Client(base_url=f"{api_url}/knowledge_base/local_kb/{kb}", api_key="NONE")\n'
        "    return client.chat.completions.create(messages=msgs, model=m, stream=True)\n"
    )
    assert rules(code) == ["CL003"]


# ---------------------------------------------------------------- finding text for the new detections

def _facts(code):
    [f] = [f for f in scan_source(code) if f.rule_id == "CL003"]
    return f.facts


def test_model_fact_reads_the_params_dict():
    code = (
        "def step(client, msgs):\n"
        '    params = {"model": "gpt-4o", "messages": msgs}\n'
        "    return client.chat.completions.create(**params)\n"
    )
    assert _facts(code)["Model"] == "gpt-4o"


def test_call_fact_names_the_endpoint_and_the_helper():
    code = "def f(client, msgs):\n    return trace_sdk_call('openai', None, client.chat.completions.create, model='gpt-4o', messages=msgs)\n"
    facts = _facts(code)
    assert facts["Call"] == "client.chat.completions.create() (through trace_sdk_call())"
    assert facts["Model"] == "gpt-4o"
