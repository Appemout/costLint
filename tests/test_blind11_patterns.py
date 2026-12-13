"""CL003 fixes from blind round 11 (mlc-llm local engines, deepwiki-open Gemini config)."""

from costlint.scanner import scan_source


def cl003_lines(code: str) -> list[int]:
    compile(code, "<snippet>", "exec")
    return [f.line_number for f in scan_source(code) if f.rule_id == "CL003"]


# ---------------------------------------------------------------- in-process engines

def test_mlc_engine_is_local():
    code = (
        "from mlc_llm import MLCEngine\n"
        "engine = MLCEngine('HF://mlc-ai/Llama-3-8B-Instruct-q4f16_1-MLC')\n"
        "r = engine.chat.completions.create(messages=[{'role': 'user', 'content': 'hi'}], model='m')\n"
    )
    assert cl003_lines(code) == []


def test_async_mlc_engine_is_local():
    code = (
        "from mlc_llm import AsyncMLCEngine\n"
        "async def main():\n"
        "    engine = AsyncMLCEngine('m')\n"
        "    return await engine.chat.completions.create(messages=[], model='m')\n"
    )
    assert cl003_lines(code) == []


def test_openai_client_next_to_mlc_engine_still_reported():
    code = (
        "from mlc_llm import MLCEngine\n"
        "from openai import OpenAI\n"
        "engine = MLCEngine('m')\n"
        "client = OpenAI()\n"
        "r = client.chat.completions.create(messages=[], model='gpt-4o')\n"
    )
    assert cl003_lines(code) == [5]


# ---------------------------------------------------------------- legacy module-level openai config

def test_legacy_openai_api_base_localhost_is_local():
    code = (
        "import openai\n"
        "openai.api_base = 'http://127.0.0.1:8000/v1'\n"
        "c = openai.ChatCompletion.create(model='vicuna', messages=[])\n"
    )
    assert cl003_lines(code) == []


def test_openai_module_base_url_localhost_is_local():
    code = (
        "import openai\n"
        "openai.base_url = 'http://localhost:11434/v1/'\n"
        "c = openai.chat.completions.create(model='llama3', messages=[])\n"
    )
    assert cl003_lines(code) == []


def test_openai_module_placeholder_key_is_local():
    code = (
        "import openai\n"
        "openai.api_key = 'EMPTY'\n"
        "c = openai.chat.completions.create(model='m', messages=[])\n"
    )
    assert cl003_lines(code) == []


def test_openai_module_real_base_url_still_reported():
    code = (
        "import openai, os\n"
        "openai.api_key = os.environ['OPENAI_API_KEY']\n"
        "openai.base_url = 'https://api.openai.com/v1/'\n"
        "c = openai.chat.completions.create(model='gpt-4o', messages=[])\n"
    )
    assert cl003_lines(code) == [4]


def test_local_openai_module_does_not_silence_other_clients():
    code = (
        "import openai\n"
        "from openai import OpenAI\n"
        "openai.api_base = 'http://127.0.0.1:8000/v1'\n"
        "client = OpenAI()\n"
        "c = client.chat.completions.create(model='gpt-4o', messages=[])\n"
    )
    assert cl003_lines(code) == [5]


# ---------------------------------------------------------------- Gemini GenerativeModel config

GEMINI = (
    "import google.generativeai as genai\n"
    "from google.generativeai.types import GenerationConfig\n"
    "model = genai.GenerativeModel(model_name='gemini-2.5-flash', generation_config={config})\n"
    "r = model.generate_content('hi')\n"
)


def test_generative_model_config_without_limit_is_reported():
    code = GEMINI.replace("{config}", "GenerationConfig(temperature=0.2, top_p=0.9)")
    assert cl003_lines(code) == [4]


def test_generative_model_dict_config_without_limit_is_reported():
    code = GEMINI.replace("{config}", "{'temperature': 0.2}")
    assert cl003_lines(code) == [4]


def test_generative_model_config_with_limit_is_silent():
    code = GEMINI.replace("{config}", "GenerationConfig(temperature=0.2, max_output_tokens=512)")
    assert cl003_lines(code) == []


def test_generative_model_config_variable_is_silent():
    code = GEMINI.replace("{config}", "settings.generation_config")
    assert cl003_lines(code) == []


# ---------------------------------------------------------------- Gemini fix advice per SDK

def cl003_fix(code: str) -> list[str]:
    compile(code, "<snippet>", "exec")
    return [f.recommended_fix for f in scan_source(code) if f.rule_id == "CL003"]


def test_legacy_gemini_fix_uses_generation_config():
    code = (
        "import google.generativeai as genai\n"
        "model = genai.GenerativeModel(model_name='gemini-1.5-flash')\n"
        "r = model.generate_content('hi')\n"
    )
    [fix] = cl003_fix(code)
    assert "generation_config" in fix and "max_output_tokens" in fix
    assert "GenerateContentConfig" not in fix


def test_vertexai_gemini_fix_uses_generation_config():
    code = (
        "from vertexai.generative_models import GenerativeModel\n"
        "model = GenerativeModel('gemini-2.0-flash')\n"
        "r = model.generate_content('hi')\n"
    )
    [fix] = cl003_fix(code)
    assert "generation_config" in fix and "GenerateContentConfig" not in fix


def test_new_gemini_sdk_fix_uses_generate_content_config():
    code = (
        "from google import genai\n"
        "client = genai.Client()\n"
        "r = client.models.generate_content(model='gemini-2.5-flash', contents='hi')\n"
    )
    [fix] = cl003_fix(code)
    assert "types.GenerateContentConfig(max_output_tokens=...)" in fix


def test_new_gemini_sdk_async_fix_uses_generate_content_config():
    code = (
        "from google import genai\n"
        "client = genai.Client()\n"
        "async def f():\n"
        "    return await client.aio.models.generate_content(model='gemini-2.5-flash', contents='hi')\n"
    )
    [fix] = cl003_fix(code)
    assert "types.GenerateContentConfig(max_output_tokens=...)" in fix
