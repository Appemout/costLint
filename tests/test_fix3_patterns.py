"""CL003 false alarms and misses found in the Fix 3 review (December 2026).

False alarms: calls to a fake API server in the same file, OpenAI clients pointed at a local
server through OPENAI_API_BASE / OPENAI_BASE_URL, speech (TTS) replies, and Gemini image
generation. Misses: a request dict with a type annotation, a request dict also kept for a log,
and ChatOpenAI reached through a star import.
"""

from costlint.scanner import scan_source


def cl003_lines(code: str, path: str = "app.py") -> list[int]:
    compile(code, "<snippet>", "exec")
    return [f.line_number for f in scan_source(code, path) if f.rule_id == "CL003"]


# ---------------------------------------------------------------- fake local API server

FAKE_SERVER = (
    "from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n"
    "from openai import OpenAI\n"
    "class Handler(BaseHTTPRequestHandler):\n"
    "    def do_POST(self):\n"
    "        self.send_response(200)\n"
    "server = ThreadingHTTPServer(({host!r}, 0), Handler)\n"
    "def probe(client):\n"
    "    return client.chat.completions.create(model='m', messages=[])\n"
)


def test_call_to_fake_server_in_same_file_is_silent():
    assert cl003_lines(FAKE_SERVER.format(host="127.0.0.1")) == []


def test_fake_server_on_public_address_still_flags():
    assert cl003_lines(FAKE_SERVER.format(host="0.0.0.0")) == [8]


def test_handler_without_post_still_flags():
    code = FAKE_SERVER.format(host="127.0.0.1").replace("do_POST", "do_GET")
    assert cl003_lines(code) == [8]


# ---------------------------------------------------------------- OPENAI_API_BASE -> local

def test_comment_sets_local_openai_base_for_chatopenai():
    code = (
        "from langchain.chat_models import ChatOpenAI\n"
        "# export OPENAI_API_BASE=http://127.0.0.1:8000/v1\n"
        "llm = ChatOpenAI(streaming=True)\n"
    )
    assert cl003_lines(code) == []


def test_environ_sets_local_base_url_for_client():
    code = (
        "import os\n"
        "from openai import OpenAI\n"
        "os.environ['OPENAI_BASE_URL'] = 'http://localhost:1234/v1'\n"
        "client = OpenAI()\n"
        "client.chat.completions.create(model='m', messages=[])\n"
    )
    assert cl003_lines(code) == []


def test_remote_openai_base_still_flags():
    code = (
        "from langchain.chat_models import ChatOpenAI\n"
        "# export OPENAI_API_BASE=https://api.example.com/v1\n"
        "llm = ChatOpenAI(streaming=True)\n"
    )
    assert cl003_lines(code) == [3]


def test_local_env_does_not_hide_chatopenai_with_remote_base_url():
    code = (
        "from langchain_openai import ChatOpenAI\n"
        "# export OPENAI_API_BASE=http://127.0.0.1:8000/v1\n"
        "llm = ChatOpenAI(base_url='https://api.openai.com/v1')\n"
    )
    assert cl003_lines(code) == [3]


# ---------------------------------------------------------------- speech replies

def test_audio_reply_without_text_is_silent():
    code = (
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "client.chat.completions.create(model='tts', messages=[], audio={'format': 'wav', 'voice': 'v'})\n"
    )
    assert cl003_lines(code) == []


def test_audio_reply_with_text_modality_still_flags():
    code = (
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "client.chat.completions.create(model='gpt-4o-audio-preview', messages=[],\n"
        "    modalities=['text', 'audio'], audio={'format': 'wav', 'voice': 'alloy'})\n"
    )
    assert cl003_lines(code) == [3]


# ---------------------------------------------------------------- Gemini image generation

GEMINI = (
    "from google import genai\n"
    "class {cls}:\n"
    "    def run(self, prompt):\n"
    "        return self.client.models.generate_content(model=self.model, contents=prompt)\n"
)


def test_generate_content_in_image_generator_class_is_silent():
    assert cl003_lines(GEMINI.format(cls="ImageGenerator")) == []


def test_generate_content_in_image_generator_file_is_silent():
    assert cl003_lines(GEMINI.format(cls="Worker"), "pkg/image_generator.py") == []


def test_generate_content_elsewhere_still_flags():
    assert cl003_lines(GEMINI.format(cls="Summarizer"), "pkg/summary.py") == [4]


def test_image_captioning_still_flags():
    assert cl003_lines(GEMINI.format(cls="ImageCaptioner"), "pkg/caption.py") == [4]


# ---------------------------------------------------------------- misses

def test_annotated_request_dict_without_limit_flags():
    code = (
        "from typing import Any\n"
        "def ask(client, msgs):\n"
        "    request: dict[str, Any] = {'model': 'gpt-4o', 'messages': msgs, 'temperature': 0}\n"
        "    return client.chat.completions.create(**request)\n"
    )
    assert cl003_lines(code) == [4]


def test_request_dict_kept_for_log_still_flags():
    code = (
        "def ask(client, msgs, log):\n"
        "    request = {'model': 'gpt-4o', 'messages': msgs}\n"
        "    response = client.chat.completions.create(**request)\n"
        "    log.append({'request': request, 'response': response})\n"
    )
    assert cl003_lines(code) == [3]


def test_request_dict_passed_to_a_function_stays_silent():
    code = (
        "def ask(client, msgs):\n"
        "    request = {'model': 'gpt-4o', 'messages': msgs}\n"
        "    add_defaults(request)\n"
        "    return client.chat.completions.create(**request)\n"
    )
    assert cl003_lines(code) == []


def test_chatopenai_from_star_import_in_langchain_file_flags():
    code = (
        "from langchain_core.prompts import PromptTemplate\n"
        "from helper_functions import *\n"
        "llm = ChatOpenAI(temperature=0, model_name='gpt-4o-mini')\n"
    )
    assert cl003_lines(code) == [3]


def test_star_import_without_langchain_stays_silent():
    code = (
        "from helper_functions import *\n"
        "llm = ChatOpenAI(temperature=0)\n"
    )
    assert cl003_lines(code) == []


def test_locally_defined_chatopenai_stays_silent():
    code = (
        "from langchain_core.prompts import PromptTemplate\n"
        "from helper_functions import *\n"
        "def ChatOpenAI(**kw):\n"
        "    return kw\n"
        "llm = ChatOpenAI(temperature=0)\n"
    )
    assert cl003_lines(code) == []


# ---------------------------------------------------------------- CL002: lookup for this question

def cl002_lines(code: str) -> list[int]:
    compile(code, "<snippet>", "exec")
    return [f.line_number for f in scan_source(code) if f.rule_id == "CL002"]


CHAT = (
    "from datetime import datetime\n"
    "from openai import OpenAI\n"
    "client = OpenAI()\n"
    "async def chat(self, messages, question):\n"
    "    context = {lookup}\n"
    "    system = f'You are a helpful research agent. Now: {{datetime.now()}}. Report: {{context}}'\n"
    "    return client.chat.completions.create(model='gpt-4o', max_tokens=500,\n"
    "        messages=[{{'role': 'system', 'content': system}}, *messages])\n"
)


def test_time_before_retrieved_context_is_silent():
    assert cl002_lines(CHAT.format(lookup="await self._retrieve_context(question)")) == []


def test_time_before_similarity_search_is_silent():
    assert cl002_lines(CHAT.format(lookup="self.store.similarity_search(question)")) == []


def test_time_before_fixed_report_still_flags():
    assert cl002_lines(CHAT.format(lookup="self.load_report()")) == [6]


def test_printed_proxy_hint_does_not_hide_paid_call():
    # cwhy: a printed setup hint for a LiteLLM proxy that forwards to paid Bedrock
    code = (
        "import openai\n"
        "def run(args, conversation):\n"
        "    print('export OPENAI_BASE_URL=http://0.0.0.0:4000')\n"
        "    print('export OPENAI_BASE_URL=http://localhost:4000')\n"
        "    client = openai.OpenAI()\n"
        "    return client.responses.create(model=args.llm, input=conversation)\n"
    )
    assert cl003_lines(code) == [6]


def test_environ_setdefault_local_base_url_is_silent():
    code = (
        "import os\n"
        "from openai import OpenAI\n"
        "os.environ.setdefault('OPENAI_API_BASE', 'http://127.0.0.1:8000/v1')\n"
        "OpenAI().chat.completions.create(model='m', messages=[])\n"
    )
    assert cl003_lines(code) == []
