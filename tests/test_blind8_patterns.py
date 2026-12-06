"""Regression tests from blind round 8 (18 new repos, CostLint 0.5.0 from PyPI, 2026-12-06).
Each false alarm found there is reproduced in minimal form, next to the real problem the
rule must still catch."""

import pytest

from costlint.scanner import scan_source


def rules(code: str) -> list[str]:
    return [f.rule_id for f in scan_source(code)]


# ---------------------------------------------------------------- CL003: self-hosted runtimes (AIOS)

@pytest.mark.parametrize("model", ['"ollama/" + name', '"hosted_vllm/" + name', 'f"ollama_chat/{name}"', '"lm_studio/qwen"'])
def test_litellm_call_to_a_local_runtime_is_not_billed_per_token(model):
    code = f"from litellm import completion\ndef f(name, msgs, host):\n    return completion(model={model}, messages=msgs, api_base=host)\n"
    assert rules(code) == []


def test_hugging_face_model_on_your_own_endpoint_is_not_billed_per_token():
    own = "from litellm import completion\ndef f(name, msgs, host):\n    return completion(model='huggingface/' + name, messages=msgs, api_base=host)\n"
    assert rules(own) == []


@pytest.mark.parametrize("model", ['"gpt-5.5"', '"openai/" + name', '"huggingface/" + name'])
def test_hosted_providers_are_still_flagged(model):
    code = f"from litellm import completion\ndef f(name, msgs):\n    return completion(model={model}, messages=msgs)\n"
    assert rules(code) == ["CL003"]


# ---------------------------------------------------------------- CL001: human-paced and stream loops

def test_prompt_session_method_waits_for_the_user():
    """AIOS terminal: self.session = PromptSession(); each turn waits at self.session.prompt()."""
    code = (
        "from prompt_toolkit import PromptSession\n"
        "class T:\n"
        "    def run(self, llm):\n"
        "        while True:\n"
        "            command = self.session.prompt('> ')\n"
        "            llm.invoke(command)\n"
    )
    assert rules(code) == []


def test_loop_that_drains_an_iterator_until_stop_iteration_is_bounded():
    """gptme: `while True: yield next(gen)` inside `try/except StopIteration`."""
    code = (
        "class Stream:\n"
        "    def __iter__(self, llm):\n"
        "        try:\n"
        "            while True:\n"
        "                yield llm.invoke(next(self.gen))\n"
        "        except StopIteration:\n"
        "            pass\n"
    )
    assert rules(code) == []


def test_stop_iteration_handler_elsewhere_does_not_hide_a_runaway_loop():
    code = (
        "def run(llm, gen):\n"
        "    try:\n"
        "        first = next(gen)\n"
        "    except StopIteration:\n"
        "        return\n"
        "    while True:\n"
        "        llm.invoke(first)\n"
    )
    assert rules(code) == ["CL001"]
