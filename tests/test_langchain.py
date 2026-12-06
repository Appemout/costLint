"""LangChain chat models (CL003) and the 'unchecked framework' note.

Found by using CostLint on a real app (virattt/ai-hedge-fund): max_tokens was passed to
ChatAnthropic only, so the OpenAI, DeepSeek, Gemini, xAI and Kimi models were uncapped,
and CostLint, which didn't know LangChain, reported no findings."""

import pytest

from costlint.cli import _generate_pr_comment, unchecked_note
from costlint.models import ScanReport
from costlint.scanner import scan_source, unchecked_frameworks


def findings(code: str):
    return [f for f in scan_source(code) if f.rule_id == "CL003"]


HEDGE_FUND = '''
def make_llm(provider, model, api_key, timeout, max_tokens=4096):
    if provider == "Anthropic":
        from langchain_anthropic import ChatAnthropic
        chat = ChatAnthropic(model=model, api_key=api_key, max_tokens=max_tokens)
    elif provider == "OpenAI":
        from langchain_openai import ChatOpenAI
        chat = ChatOpenAI(model=model, api_key=api_key, timeout=timeout)
    elif provider == "Google":
        from langchain_google_genai import ChatGoogleGenerativeAI
        chat = ChatGoogleGenerativeAI(model=model, api_key=api_key)
    return chat
'''


def test_uncapped_langchain_models_are_flagged_and_capped_ones_are_not():
    found = findings(HEDGE_FUND)
    assert [f.facts["Call"] for f in found] == ["ChatOpenAI() (LangChain)", "ChatGoogleGenerativeAI() (LangChain)"]
    assert "max_output_tokens" in found[1].recommended_fix  # Gemini's argument name
    assert "max_tokens" in found[0].recommended_fix
    assert all(f.confidence == "medium" for f in found)  # new detection, not yet measured


@pytest.mark.parametrize("args", [
    "model='gpt-5.5', max_tokens=500",
    "model='gpt-5.5', max_completion_tokens=500",
    "model='gpt-5.5', **settings",
    "model='gpt-5.5', model_kwargs={'max_tokens': 500}",
    "model='gpt-5.5', model_kwargs=extra",
    "model='qwen', base_url='http://localhost:8000/v1'",
])
def test_limit_given_or_possible_or_local_server(args):
    code = f"from langchain_openai import ChatOpenAI\nsettings = extra = {{}}\nllm = ChatOpenAI({args})\n"
    assert findings(code) == []


def test_model_fact_and_aliases():
    code = "from langchain_openai import ChatOpenAI as LLM\nllm = LLM(model='gpt-5.5-mini', temperature=0)\n"
    [f] = findings(code)
    assert f.facts["Model"] == "gpt-5.5-mini"
    assert f.facts["Output limit"] == "none"


def test_module_import_style():
    code = "import langchain_openai\nllm = langchain_openai.ChatOpenAI(model='gpt-5.5')\n"
    assert len(findings(code)) == 1


def test_limit_bound_later_is_respected():
    code = (
        "from langchain_openai import ChatOpenAI\n"
        "llm = ChatOpenAI(model='gpt-5.5')\n"
        "short = llm.bind(max_tokens=200)\n"
    )
    assert findings(code) == []


def test_model_replaced_before_use_is_not_flagged():
    """executive-ai-assistant: a ChatOpenAI left in place, replaced on the next line."""
    code = (
        "from langchain_openai import ChatOpenAI\n"
        "from langchain_anthropic import ChatAnthropic\n"
        "async def f():\n"
        "    reflection_model = ChatOpenAI(model='gpt-4o')\n"
        "    reflection_model = ChatAnthropic(model='claude-sonnet-5')\n"
        "    return reflection_model\n"
    )
    assert findings(code) == []
    wrapped = "from langchain_openai import ChatOpenAI\nllm = ChatOpenAI(model='gpt-4o')\nllm = wrap(llm)\n"
    assert len(findings(wrapped)) == 1  # the model is still used


def test_same_class_name_from_another_library_is_not_langchain():
    code = "from mylib.models import ChatOpenAI\nllm = ChatOpenAI(model='gpt-5.5')\n"
    assert findings(code) == []


@pytest.mark.parametrize("call, flagged", [
    ("init_chat_model('openai:gpt-5.5')", True),
    ("init_chat_model('gpt-5.5', model_provider='openai')", True),
    ("init_chat_model('gemini-2.5-flash', model_provider='google_genai')", True),
    ("init_chat_model('openai:gpt-5.5', max_tokens=300)", False),
    ("init_chat_model('anthropic:claude-sonnet-5')", False),   # ChatAnthropic has a default limit
    ("init_chat_model('claude-sonnet-5')", False),
    ("init_chat_model('ollama:llama3')", False),                # local, no token bill
    ("init_chat_model(model_name)", False),                     # provider unknown
    ("init_chat_model('openai:gpt-5.5', configurable_fields='any')", False),
])
def test_init_chat_model(call, flagged):
    code = f"from langchain.chat_models import init_chat_model\ndef f(model_name):\n    return {call}\n"
    assert bool(findings(code)) is flagged


def test_anthropic_and_ollama_models_are_not_flagged():
    code = (
        "from langchain_anthropic import ChatAnthropic\n"
        "from langchain_ollama import ChatOllama\n"
        "a = ChatAnthropic(model='claude-sonnet-5')\n"
        "b = ChatOllama(model='llama3')\n"
    )
    assert findings(code) == []


# ---------------------------------------------------------------- unchecked frameworks

@pytest.mark.parametrize("source, expected", [
    ("from llama_index.llms.openai import OpenAI\n", {"LlamaIndex"}),
    ("import dspy\n", {"DSPy"}),
    ("from autogen_ext.models.openai import OpenAIChatCompletionClient\n", {"AutoGen"}),
    ("from pydantic_ai import Agent\nfrom crewai import LLM\n", {"Pydantic AI", "CrewAI"}),
    ("from openai import OpenAI\nimport dspyx\n# import dspy\n", set()),
])
def test_unchecked_framework_detection(source, expected):
    assert unchecked_frameworks(source) == expected


def test_clean_result_says_what_was_not_checked():
    note = unchecked_note({"DSPy": 1, "LlamaIndex": 3})
    assert "DSPy (1 file), LlamaIndex (3 files)" in note
    assert "doesn't analyze" in note
    comment = _generate_pr_comment(ScanReport(scanned_files=4, unchecked_frameworks={"DSPy": 1}))
    assert "in the LLM calls CostLint checks" in comment and "DSPy (1 file)" in comment
    assert unchecked_note({}) == ""
    plain = _generate_pr_comment(ScanReport(scanned_files=4))
    assert "No cost leaks detected in 4 scanned file(s)" in plain
