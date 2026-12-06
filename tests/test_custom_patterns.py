"""New SDKs, models and parameter names: built-in coverage plus [tool.costlint] extensions
(llm-calls, flagship-models, output-limit-args), so teams don't wait for a release."""

import argparse
import json

import pytest

from costlint import cli
from costlint.config import ConfigError, load_config
from costlint.scanner import ScanOptions, scan_source


def rules(code, **options):
    return [f.rule_id for f in scan_source(code, "x.py", ScanOptions(**options) if options else None)]


# ---------------------------------------------------------------- built-in coverage

@pytest.mark.parametrize(
    "arg",
    ["max_tokens=5", "max_output_tokens=5", "maxOutputTokens=5", "max_completion_tokens=5",
     "max_new_tokens=5", "num_predict=5", "max_gen_len=5", "token_limit=5"],
)
def test_known_output_limit_spellings_are_limits(arg):
    assert rules(f"r = client.chat.completions.create(model='m', messages=[], {arg})\n") == []


@pytest.mark.parametrize(
    "model", ["claude-opus-5.5", "claude-fable-5-2", "claude-mythos-5.1", "gpt-6-astra",
              "gpt-5.5-pro", "o3-pro", "gemini-ultra", "gemini-1.0-ultra"],
)
def test_current_flagship_models(model):
    code = f"def classify(t):\n    return client.messages.create(model='{model}', max_tokens=5, messages=[])\n"
    assert rules(code) == ["CL004"]


@pytest.mark.parametrize("model", ["claude-haiku-5.5", "gpt-6-luna", "o4-mini", "gpt-4o", "gemini-3-flash",
                                   # pipecat's Fireworks default; a Bedrock image model
                                   "accounts/fireworks/models/nemotron-3-ultra-nvfp4", "stability.stable-image-ultra"])
def test_small_models_are_not_flagship(model):
    code = f"def classify(t):\n    return client.messages.create(model='{model}', max_tokens=5, messages=[])\n"
    assert rules(code) == []


# ---------------------------------------------------------------- llm-calls

NEW_SDK = "r = client.think(model='m', prompt='p')\n"


def test_unknown_sdk_method_is_not_flagged_by_default():
    assert rules(NEW_SDK) == []


@pytest.mark.parametrize("entry", ["think", "client.think", "THINK"])
def test_llm_calls_teaches_a_new_method(entry):
    assert rules(NEW_SDK, llm_calls=[entry]) == ["CL003"]


def test_llm_calls_suffix_must_match_whole_segments():
    assert rules("r = myclient.think(prompt='p')\n", llm_calls=["client.think"]) == []
    assert rules("r = app.client.think(prompt='p')\n", llm_calls=["client.think"]) == ["CL003"]


def test_llm_calls_count_for_loops_too():
    code = "def run(agent):\n    while True:\n        agent.deliberate(goal)\n"
    assert rules(code) == []
    # It is also an uncapped generation call, so CL003 reports it as well.
    assert rules(code, llm_calls=["deliberate"]) == ["CL001", "CL003"]


# ---------------------------------------------------------------- flagship-models

def test_flagship_models_adds_names():
    code = "def classify(t):\n    return client.messages.create(model='acme-titan-9', max_tokens=5, messages=[])\n"
    assert rules(code) == []
    assert rules(code, flagship_models=["Titan"]) == ["CL004"]


def test_flagship_models_are_literal_not_regex():
    code = "def classify(t):\n    return client.messages.create(model='a.b', max_tokens=5, messages=[])\n"
    assert rules(code, flagship_models=["x.y"]) == []  # "." is not a wildcard


# ---------------------------------------------------------------- output-limit-args

def test_output_limit_args_removes_a_false_alarm():
    code = "r = client.chat.completions.create(model='m', messages=[], output_budget=200)\n"
    assert rules(code) == ["CL003"]
    assert rules(code, output_limit_args=["output_budget"]) == []


# ---------------------------------------------------------------- config + CLI

def test_settings_from_pyproject_reach_the_scan(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        "[tool.costlint]\n"
        'llm-calls = ["think"]\n'
        'flagship-models = ["titan"]\n'
        'output-limit-args = ["output_budget"]\n'
    )
    (tmp_path / "a.py").write_text(
        NEW_SDK
        + "def classify(t):\n    return client.messages.create(model='titan', max_tokens=5, messages=[])\n"
        + "x = client.chat.completions.create(model='m', messages=[], output_budget=9)\n"
    )
    monkeypatch.chdir(tmp_path)
    args = argparse.Namespace(
        target_paths=[str(tmp_path / "a.py")], files_from=None, runs=None, pricing=None,
        no_ai=True, model=None, out=str(tmp_path / "out"), fail_on_high=False,
        config=None, ignore=None, sarif=None, baseline=None, write_baseline=None,
    )
    assert cli._handle_scan(args) == 0
    found = sorted(f["rule_id"] for f in json.loads((tmp_path / "out" / "report.json").read_text())["findings"])
    assert found == ["CL003", "CL004"]


@pytest.mark.parametrize("key", ["llm-calls", "flagship-models", "output-limit-args"])
def test_settings_must_be_string_lists(tmp_path, key):
    (tmp_path / "pyproject.toml").write_text(f"[tool.costlint]\n{key} = \"think\"\n")
    with pytest.raises(ConfigError, match="must be a list of strings"):
        load_config(start=tmp_path)
