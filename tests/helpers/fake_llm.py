"""Test double: an OpenAI-compatible chat endpoint that replays scripted turns.

Each turn is either ``("text", "...")`` or ``("tools", [(name, args), ...])``. Requests
are recorded so tests can assert what SADS sent.
"""

from __future__ import annotations

import json
from typing import Any

import httpx

from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec
from sads.providers.types import Capability, DataLocation

Turn = tuple[str, Any]


class ScriptedLLM:
    def __init__(self, turns: list[Turn], *, status: int = 200) -> None:
        self.turns = list(turns)
        self.requests: list[dict[str, Any]] = []
        self.status = status

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": "scripted failure"}})
        if not self.turns:
            return httpx.Response(500, json={"error": "script exhausted"})
        kind, value = self.turns.pop(0)
        if kind == "text":
            message: dict[str, Any] = {"role": "assistant", "content": value}
        else:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"call_{len(self.requests)}_{i}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                    for i, (name, args) in enumerate(value)
                ],
            }
        return httpx.Response(
            200,
            json={
                "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20},
            },
        )

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


def fake_provider_file(
    *, location: DataLocation = DataLocation.LOCAL, provider_id: str = "fake"
) -> ProvidersFile:
    return ProvidersFile(
        providers={
            provider_id: ProviderSpec(
                type="openai_compat",
                base_url="http://llm.test/v1",
                data_location=location,
                max_retries=0,
                models={
                    "m1": ModelSpec(
                        capabilities=[Capability.TOOL_USE, Capability.STRUCTURED_OUTPUT],
                        rank=10,
                    )
                },
            )
        }
    )
