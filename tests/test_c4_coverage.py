"""Coverage gaps closed for 0.6.0: Bedrock chat models, same-file subclasses of LangChain chat
models, and browser MCP servers launched from an installed binary path."""

import pytest

from costlint.scanner import scan_source

AWS = "from langchain_aws import ChatBedrock, ChatBedrockConverse\n"
INIT = "from langchain.chat_models import init_chat_model\n"


def rules(source: str) -> list[str]:
    return [f.rule_id for f in scan_source(source)]


# --- Bedrock ------------------------------------------------------------------------------

@pytest.mark.parametrize("source", [
    # ChatBedrockConverse sends no maxTokens unless one is set.
    AWS + "llm = ChatBedrockConverse(model='anthropic.claude-opus-5-5')\n",
    "import langchain_aws\nllm = langchain_aws.ChatBedrockConverse(model='x')\n",
    # ChatBedrock routes Amazon Nova models through the Converse API, also uncapped.
    AWS + "llm = ChatBedrock(model_id='us.amazon.nova-pro-v1:0')\n",
    AWS + "llm = ChatBedrock(model='amazon.nova-lite-v1:0')\n",
    INIT + "llm = init_chat_model('anthropic.claude-opus-5-5', model_provider='bedrock_converse')\n",
    INIT + "llm = init_chat_model('bedrock_converse:anthropic.claude-opus-5-5')\n",
], ids=["converse", "converse-module", "bedrock-nova", "bedrock-nova-model-kw",
        "init-converse", "init-converse-prefix"])
def test_uncapped_bedrock_is_flagged(source):
    assert rules(source) == ["CL003"]


@pytest.mark.parametrize("source", [
    AWS + "llm = ChatBedrockConverse(model='x', max_tokens=500)\n",
    # ChatBedrock gives Anthropic models max_tokens=1024 by default.
    AWS + "llm = ChatBedrock(model_id='anthropic.claude-opus-5-5')\n",
    # Other providers' Bedrock defaults aren't verified, so they aren't judged.
    AWS + "llm = ChatBedrock(model_id='us.meta.llama4-maverick-17b-instruct-v1:0')\n",
    AWS + "llm = ChatBedrock(model_id='amazon.nova-pro-v1:0', model_kwargs={'max_tokens': 300})\n",
    AWS + "def make(model_id):\n    return ChatBedrock(model_id=model_id)\n",
    INIT + "llm = init_chat_model('anthropic.claude-opus-5-5', model_provider='bedrock')\n",
], ids=["converse-capped", "bedrock-anthropic", "bedrock-meta", "bedrock-nova-capped",
        "bedrock-unknown-model", "init-bedrock"])
def test_capped_or_unknown_bedrock_is_not_flagged(source):
    assert rules(source) == []


# --- Subclasses ---------------------------------------------------------------------------

OPENAI = "from langchain_openai import ChatOpenAI\n"


@pytest.mark.parametrize("source", [
    OPENAI + "class MyChat(ChatOpenAI):\n    pass\nllm = MyChat(model='gpt-5.5')\n",
    ("import langchain_openai\nclass MyChat(langchain_openai.ChatOpenAI):\n"
    "    temperature: float = 0\nllm = MyChat(model='gpt-5.5')\n"),
], ids=["name-base", "attribute-base"])
def test_subclass_without_limit_is_flagged(source):
    assert rules(source) == ["CL003"]


@pytest.mark.parametrize("source", [
    OPENAI + "class MyChat(ChatOpenAI):\n    max_tokens: int = 500\nllm = MyChat(model='gpt-5.5')\n",
    OPENAI + "class MyChat(ChatOpenAI):\n    max_completion_tokens = 500\nllm = MyChat(model='gpt-5.5')\n",
    OPENAI + "class MyChat(ChatOpenAI):\n    def __init__(self, **kw):\n"
    "        super().__init__(max_tokens=400, **kw)\nllm = MyChat(model='gpt-5.5')\n",
    OPENAI + "class MyChat(ChatOpenAI):\n    pass\nllm = MyChat(model='gpt-5.5', max_tokens=300)\n",
    # ChatAnthropic has a default limit, so its subclasses do too.
    ("from langchain_anthropic import ChatAnthropic\nclass MyChat(ChatAnthropic):\n"
    "    pass\nllm = MyChat(model='claude-opus-5-5')\n"),
    # A local class that only shares the name isn't LangChain's.
    "class ChatOpenAI:\n    pass\nclass MyChat(ChatOpenAI):\n    pass\nllm = MyChat(model='gpt-5.5')\n",
], ids=["annotated-attr", "plain-attr", "super-init", "call-site", "anthropic-base", "unrelated-base"])
def test_subclass_with_limit_or_unrelated_is_not_flagged(source):
    assert rules(source) == []


# --- Browser MCP binary paths ---------------------------------------------------------------

@pytest.mark.parametrize("source", [
    "cfg = {'mcpServers': {'b': {'command': '/app/node_modules/.bin/playwright-mcp'}}}\n",
    "cfg = {'command': '/usr/local/bin/playwright-mcp'}\n",
    (r'''cfg = {"mcpServers": {"b": {"command": r"C:\app\node_modules\.bin\playwright-mcp.cmd"}}}''' "\n"),
    (r'''cfg = {"mcpServers": {"b": {"command": "C:\\tools\\bin\\playwright-mcp.cmd"}}}''' "\n"),
], ids=["node-bin", "usr-local-bin", "windows-raw", "windows-escaped"])
def test_browser_mcp_binary_path_is_flagged(source):
    assert rules(source) == ["CL005"]


@pytest.mark.parametrize("source", [
    "p = 'docs/playwright-mcp.md'\n",
    "cfg = {'command': '/app/node_modules/.bin/mcp-server-git'}\n",
], ids=["docs-file", "other-mcp-binary"])
def test_other_paths_are_not_flagged(source):
    assert rules(source) == []


# --- What the findings say -------------------------------------------------------------------

def test_bedrock_finding_shows_model_id():
    [finding] = scan_source(AWS + "llm = ChatBedrock(model_id='us.amazon.nova-pro-v1:0')\n")
    assert finding.facts["Model"] == "us.amazon.nova-pro-v1:0"


def test_subclass_finding_names_the_class_called():
    [finding] = scan_source(OPENAI + "class MyChat(ChatOpenAI):\n    pass\nllm = MyChat(model='gpt-5.5')\n")
    assert "MyChat (a subclass of ChatOpenAI)" in finding.explanation
    assert finding.recommended_fix.startswith("Pass an output limit when creating it: `MyChat(..., max_tokens=...)`")


def test_aliased_import_is_not_called_a_subclass():
    [finding] = scan_source("from langchain_openai import ChatOpenAI as LLM\nllm = LLM(model='gpt-5.5')\n")
    assert "subclass" not in finding.explanation
    assert "`LLM(..., max_tokens=...)`" in finding.recommended_fix


def test_cl005_explanation_makes_no_size_claim():
    [finding] = scan_source("cfg = {'command': '/app/node_modules/.bin/playwright-mcp'}\n")
    assert "far fewer" not in finding.explanation
    assert "page snapshot in their responses by default" in finding.explanation
