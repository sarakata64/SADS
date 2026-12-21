"""Protocol contracts of the completion adapters, against recorded wire formats."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from sads.core.errors import ConfigurationError
from sads.providers.adapters.anthropic import AnthropicAdapter
from sads.providers.adapters.base import CompletionAdapter
from sads.providers.adapters.gemini import GeminiAdapter, clean_schema
from sads.providers.adapters.openai_compat import OpenAICompatAdapter
from sads.providers.config import ModelSpec, ProviderSpec
from sads.providers.types import ChatMessage, ErrorKind, ProviderError, ToolCall, ToolSpec

TOOL = ToolSpec(
    "read_file",
    "Read a file",
    {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
        "additionalProperties": False,
    },
)
CONVERSATION = [
    ChatMessage("system", "You are careful."),
    ChatMessage("user", "Read a.py"),
    ChatMessage("assistant", "", tool_calls=[ToolCall("c1", "read_file", {"path": "a.py"})]),
    ChatMessage("tool", "print(1)", tool_call_id="c1", tool_name="read_file"),
]


class Recorder:
    def __init__(self, responses: list[httpx.Response]) -> None:
        self.responses = responses
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responses.pop(0)

    def body(self, i: int = 0) -> dict[str, Any]:
        value: dict[str, Any] = json.loads(self.requests[i].content)
        return value


async def no_sleep(_s: float) -> None:
    return None


def make(
    cls: type[CompletionAdapter],
    ptype: str,
    rec: Recorder,
    *,
    api_key: str | None = "env://TEST_KEY",
    **extra: Any,
) -> CompletionAdapter:
    spec = ProviderSpec.model_validate(
        {
            "type": ptype,
            "api_key": api_key,
            "max_retries": 2,
            "models": {"m": ModelSpec(capabilities=["tool_use"], max_output_tokens=512)},
            **extra,
        }
    )
    return cls("p", spec, transport=httpx.MockTransport(rec), sleep=no_sleep)


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_KEY", "sk-test-not-real")


async def test_openai_compat_contract() -> None:
    rec = Recorder(
        [
            httpx.Response(
                200,
                json={
                    "model": "m-2025",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "tool_calls": [
                                    {
                                        "id": "call_9",
                                        "type": "function",
                                        "function": {
                                            "name": "read_file",
                                            "arguments": '{"path": "b.py"}',
                                        },
                                    }
                                ],
                            },
                            "finish_reason": "tool_calls",
                        }
                    ],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 3},
                },
            )
        ]
    )
    adapter = make(
        OpenAICompatAdapter,
        "openai_compat",
        rec,
        base_url="http://x.test/v1",
        max_tokens_param="max_completion_tokens",
    )
    result = await adapter.complete("m", CONVERSATION, tools=[TOOL])
    request = rec.requests[0]
    assert str(request.url) == "http://x.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-test-not-real"
    body = rec.body()
    assert body["max_completion_tokens"] == 512 and "max_tokens" not in body
    assert body["tools"][0]["function"]["name"] == "read_file"
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"path": "a.py"}'
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "c1", "content": "print(1)"}
    assert result.tool_calls == [ToolCall("call_9", "read_file", {"path": "b.py"})]
    assert (result.usage.input_tokens, result.usage.output_tokens) == (12, 3)
    assert result.model == "m-2025"


async def test_anthropic_contract() -> None:
    rec = Recorder(
        [
            httpx.Response(
                200,
                json={
                    "model": "m",
                    "content": [
                        {"type": "text", "text": "Reading."},
                        {
                            "type": "tool_use",
                            "id": "toolu_1",
                            "name": "read_file",
                            "input": {"path": "c.py"},
                        },
                    ],
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 20, "output_tokens": 5},
                },
            )
        ]
    )
    adapter = make(AnthropicAdapter, "anthropic", rec)
    result = await adapter.complete("m", CONVERSATION, tools=[TOOL])
    request = rec.requests[0]
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == "sk-test-not-real"
    assert request.headers["anthropic-version"] == "2023-06-01"
    body = rec.body()
    assert body["system"] == "You are careful."
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["messages"][2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "c1",
        "content": "print(1)",
    }
    assert body["tools"][0]["input_schema"]["required"] == ["path"]
    assert result.text == "Reading."
    assert result.tool_calls == [ToolCall("toolu_1", "read_file", {"path": "c.py"})]


async def test_gemini_contract() -> None:
    rec = Recorder(
        [
            httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "role": "model",
                                "parts": [
                                    {"text": "thinking", "thought": True},
                                    {"functionCall": {"name": "read_file", "args": {"path": "d"}}},
                                ],
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2},
                },
            )
        ]
    )
    adapter = make(GeminiAdapter, "gemini", rec)
    result = await adapter.complete("m", CONVERSATION, tools=[TOOL])
    request = rec.requests[0]
    assert request.url.path == "/v1beta/models/m:generateContent"
    assert request.headers["x-goog-api-key"] == "sk-test-not-real"
    body = rec.body()
    assert body["systemInstruction"]["parts"][0]["text"] == "You are careful."
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    declaration = body["tools"][0]["functionDeclarations"][0]
    assert "additionalProperties" not in declaration["parameters"]
    assert body["contents"][2]["parts"][0]["functionResponse"]["name"] == "read_file"
    assert result.text == ""  # thoughts are not output
    assert result.tool_calls[0].name == "read_file" and result.tool_calls[0].arguments == {
        "path": "d"
    }


def test_clean_schema_is_recursive() -> None:
    schema = {"$schema": "x", "properties": {"a": {"default": 1, "type": "integer"}}}
    assert clean_schema(schema) == {"properties": {"a": {"type": "integer"}}}


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (401, ErrorKind.AUTH),
        (403, ErrorKind.AUTH),
        (400, ErrorKind.BAD_REQUEST),
        (529, ErrorKind.UNAVAILABLE),
    ],
)
async def test_error_mapping(status: int, kind: ErrorKind) -> None:
    rec = Recorder([httpx.Response(status, text="nope")] * 3)
    adapter = make(OpenAICompatAdapter, "openai_compat", rec, base_url="http://x.test")
    with pytest.raises(ProviderError) as info:
        await adapter.complete("m", [ChatMessage("user", "hi")])
    assert info.value.kind is kind


async def test_context_length_error() -> None:
    rec = Recorder([httpx.Response(400, text="This model's maximum context length is 8192")])
    adapter = make(OpenAICompatAdapter, "openai_compat", rec, base_url="http://x.test")
    with pytest.raises(ProviderError) as info:
        await adapter.complete("m", [ChatMessage("user", "hi")])
    assert info.value.kind is ErrorKind.CONTEXT_LENGTH and not info.value.transient


async def test_rate_limit_is_retried_then_succeeds() -> None:
    ok = httpx.Response(
        200, json={"choices": [{"message": {"content": "pong"}}], "usage": {"prompt_tokens": 1}}
    )
    rec = Recorder([httpx.Response(429, headers={"retry-after": "0"}, text="slow down"), ok])
    adapter = make(OpenAICompatAdapter, "openai_compat", rec, base_url="http://x.test")
    result = await adapter.complete("m", [ChatMessage("user", "ping")])
    assert result.text == "pong" and len(rec.requests) == 2


async def test_rate_limit_exhausts_retries() -> None:
    rec = Recorder([httpx.Response(429, text="slow down") for _ in range(3)])
    adapter = make(OpenAICompatAdapter, "openai_compat", rec, base_url="http://x.test")
    with pytest.raises(ProviderError) as info:
        await adapter.complete("m", [ChatMessage("user", "ping")])
    assert info.value.transient and len(rec.requests) == 3


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (402, "Payment Required"),
        (400, '{"error":{"message":"Your credit balance is too low to access the API."}}'),
        (
            429,
            '{"error":{"code":"insufficient_quota","message":"You exceeded your current quota"}}',
        ),
    ],
)
async def test_no_credit_left_is_not_retried_and_pauses_the_provider(
    status: int, body: str
) -> None:
    rec = Recorder([httpx.Response(status, text=body) for _ in range(3)])
    adapter = make(OpenAICompatAdapter, "openai_compat", rec, base_url="http://x.test")
    with pytest.raises(ProviderError) as info:
        await adapter.complete("m", [ChatMessage("user", "ping")])
    assert info.value.kind is ErrorKind.CREDIT
    assert len(rec.requests) == 1  # retrying cannot help: a person must top the account up
    pause = info.value.pause
    assert pause is not None and pause.reason.value == "credit"


async def test_protocol_errors() -> None:
    rec = Recorder([httpx.Response(200, text="<html>"), httpx.Response(200, json={"x": 1})])
    adapter = make(OpenAICompatAdapter, "openai_compat", rec, base_url="http://x.test")
    for _ in range(2):
        with pytest.raises(ProviderError) as info:
            await adapter.complete("m", [ChatMessage("user", "hi")])
        assert info.value.kind is ErrorKind.PROTOCOL


async def test_undeclared_model_and_missing_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    rec = Recorder([])
    adapter = make(OpenAICompatAdapter, "openai_compat", rec, base_url="http://x.test")
    with pytest.raises(ProviderError) as info:
        await adapter.complete("other", [ChatMessage("user", "hi")])
    assert info.value.kind is ErrorKind.CONFIG
    monkeypatch.delenv("TEST_KEY")
    with pytest.raises(ConfigurationError, match="TEST_KEY"):
        await adapter.complete("m", [ChatMessage("user", "hi")])
    assert rec.requests == []


async def test_local_server_without_key_sends_no_auth() -> None:
    rec = Recorder([httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})])
    adapter = make(
        OpenAICompatAdapter, "openai_compat", rec, api_key=None, base_url="http://127.0.0.1:1/v1"
    )
    await adapter.complete("m", [ChatMessage("user", "hi")])
    assert "authorization" not in rec.requests[0].headers
