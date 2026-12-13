"""CL003 misses from blind round 10: request dicts passed as **kwargs and with_raw_response."""

from costlint.scanner import scan_source


def cl003_lines(code: str) -> list[int]:
    compile(code, "<snippet>", "exec")
    return [f.line_number for f in scan_source(code) if f.rule_id == "CL003"]


# ---------------------------------------------------------------- with_raw_response

def test_with_raw_response_is_a_completion_call():
    code = (
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "response = client.chat.completions.with_raw_response.create(\n"
        "    model='gpt-4o', messages=[{'role': 'user', 'content': 'hi'}])\n"
    )
    assert cl003_lines(code) == [3]


def test_with_raw_response_with_limit_is_silent():
    code = (
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "r = client.chat.completions.with_raw_response.create(model='gpt-4o', messages=[], max_tokens=50)\n"
    )
    assert cl003_lines(code) == []


def test_with_streaming_response_anthropic():
    code = (
        "import anthropic\n"
        "client = anthropic.Anthropic()\n"
        "with client.messages.with_streaming_response.create(model='claude-x', messages=[]) as r:\n"
        "    pass\n"
    )
    assert cl003_lines(code) == [3]


# ---------------------------------------------------------------- local dict + constant keys

LITELLM_KWARGS = (
    "import litellm, os\n"
    "def call(history):\n"
    "    api_key = os.getenv('KEY')\n"
    "    call_kwargs = {'model': 'gpt-4o', 'messages': history, 'drop_params': True}\n"
    "    if api_key:\n"
    "        call_kwargs['api_key'] = api_key\n"
    "{extra}"
    "    return litellm.completion(**call_kwargs)\n"
)


def test_local_dict_with_added_keys_and_no_limit():
    assert cl003_lines(LITELLM_KWARGS.replace("{extra}", "")) == [7]


def test_local_dict_with_added_limit_is_silent():
    extra = "    call_kwargs['max_tokens'] = 500\n"
    assert cl003_lines(LITELLM_KWARGS.replace("{extra}", extra)) == []


def test_local_dict_updated_is_silent():
    extra = "    call_kwargs.update(settings)\n"
    assert cl003_lines(LITELLM_KWARGS.replace("{extra}", extra)) == []


def test_local_dict_with_variable_key_is_silent():
    extra = "    call_kwargs[name] = value\n"
    assert cl003_lines(LITELLM_KWARGS.replace("{extra}", extra)) == []


def test_forwarded_params_key_still_counts():
    code = (
        "import litellm\n"
        "def call(history, params):\n"
        "    kw = {'model': 'gpt-4o', 'messages': history, 'extra_params': params}\n"
        "    return litellm.completion(**kw)\n"
    )
    assert cl003_lines(code) == []


# ---------------------------------------------------------------- **self.options

TRANSLATOR = (
    "import openai\n"
    "{base}"
    "class Translator({parent}):\n"
    "    def __init__(self, model):\n"
    "{before}"
    "        self.options = {{'temperature': 0}}\n"
    "{after}"
    "        self.client = openai.OpenAI()\n"
    "        self.model = model\n"
    "        self.cache_key = self.options['temperature']\n"
    "    def translate(self, text):\n"
    "        return self.client.chat.completions.create(\n"
    "            model=self.model, **self.options, messages=[{{'role': 'user', 'content': text}}])\n"
    "{child}"
)


def translator(base="", parent="object", before="", after="", child=""):
    return TRANSLATOR.format(base=base, parent=parent, before=before, after=after, child=child)


def call_line(code: str) -> int:
    return next(i for i, line in enumerate(code.splitlines(), 1) if "completions.create(" in line)


def test_self_options_without_limit():
    code = translator()
    assert cl003_lines(code) == [call_line(code)]


def test_self_options_with_added_limit_is_silent():
    code = translator(after="        self.options['max_tokens'] = 800\n")
    assert cl003_lines(code) == []


def test_self_options_with_conditional_constant_key_still_reported():
    code = translator(after="        if model:\n            self.options['stop'] = ['\\n']\n")
    assert cl003_lines(code) == [call_line(code)]


def test_self_options_passed_elsewhere_is_silent():
    code = translator(after="        configure(self.options)\n")
    assert cl003_lines(code) == []


def test_self_options_assigned_twice_is_silent():
    code = translator(after="        self.options = load_options()\n")
    assert cl003_lines(code) == []


def test_self_options_overwritten_by_later_super_init_is_silent():
    code = translator(parent="Base", after="        super().__init__(model)\n")
    assert cl003_lines(code) == []


def test_self_options_super_init_before_is_still_reported():
    base = "class Base:\n    def __init__(self, model):\n        self.name = model\n"
    code = translator(base=base, parent="Base", before="        super().__init__(model)\n")
    assert cl003_lines(code) == [call_line(code)]


def test_self_options_parent_sets_it_too_is_silent():
    base = "class Base:\n    def setup(self):\n        self.options = {'max_tokens': 100}\n"
    code = translator(base=base, parent="Base")
    assert cl003_lines(code) == []


def test_self_options_child_adds_limit_is_silent():
    child = (
        "class Child(Translator):\n"
        "    def __init__(self, model):\n"
        "        super().__init__(model)\n"
        "        self.options['max_tokens'] = 100\n"
    )
    code = translator(child=child)
    assert cl003_lines(code) == []


def test_self_options_unknown_external_parent():
    code = "from abc import ABC\n" + translator(parent="ABC")
    assert cl003_lines(code) == [call_line(code)]


def test_self_options_outside_a_class_is_silent():
    code = (
        "import openai\n"
        "def translate(self, text):\n"
        "    return openai.OpenAI().chat.completions.create(model='m', messages=[], **self.options)\n"
    )
    assert cl003_lines(code) == []
