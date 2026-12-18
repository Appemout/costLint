"""CL003 false alarm from blind round 12: image generation through an OpenAI-style chat call."""

from costlint.scanner import scan_source


def cl003_lines(code: str) -> list[int]:
    compile(code, "<snippet>", "exec")
    return [f.line_number for f in scan_source(code) if f.rule_id == "CL003"]


def test_image_modality_is_silent():
    code = (
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "client.chat.completions.create(model='gemini-3-pro-image-preview', messages=[],\n"
        "    modalities=['text', 'image'], stream=False)\n"
    )
    assert cl003_lines(code) == []


def test_text_only_modality_still_flags():
    code = (
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "client.chat.completions.create(model='gpt-4o', messages=[], modalities=['text'])\n"
    )
    assert cl003_lines(code) == [3]


def test_modalities_from_variable_still_flags():
    code = (
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "def run(mods):\n"
        "    return client.chat.completions.create(model='gpt-4o', messages=[], modalities=mods)\n"
    )
    assert cl003_lines(code) == [4]
