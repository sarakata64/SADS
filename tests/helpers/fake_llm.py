"""Test double: an OpenAI-compatible chat endpoint that replays scripted turns.

Each turn is either ``("text", "...")`` or ``("tools", [(name, args), ...])``. Requests
are recorded so tests can assert what SADS sent.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import httpx

from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec
from sads.providers.types import Capability, DataLocation

Turn = tuple[str, Any]


class ScriptedLLM:
    def __init__(
        self, turns: list[Turn], *, status: int = 200, message: str = "scripted failure"
    ) -> None:
        self.turns = list(turns)
        self.requests: list[dict[str, Any]] = []
        self.status = status
        self.message = message

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {"message": self.message}})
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
    *,
    location: DataLocation = DataLocation.LOCAL,
    provider_id: str = "fake",
    daily_budget_usd: float | None = None,
) -> ProvidersFile:
    return ProvidersFile(
        providers={
            provider_id: ProviderSpec(
                type="openai_compat",
                base_url="http://llm.test/v1",
                data_location=location,
                max_retries=0,
                daily_budget_usd=daily_budget_usd,
                models={
                    "m1": ModelSpec(
                        capabilities=[Capability.TOOL_USE, Capability.STRUCTURED_OUTPUT],
                        rank=10,
                    )
                },
            )
        }
    )


def _response(model: str, kind: str, value: Any, n: int) -> httpx.Response:
    if kind == "text":
        message: dict[str, Any] = {"role": "assistant", "content": value}
    else:
        message = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call_{n}_{i}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)},
                }
                for i, (name, args) in enumerate(value)
            ],
        }
    return httpx.Response(
        200,
        json={
            "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        },
    )


class ConversationLLM:
    """Answers each conversation from its own script, chosen by ``pick(task_prompt)``.

    The turn index is the number of assistant messages already in the conversation, so
    concurrent agents never consume each other's turns. ``delay_s`` keeps requests in
    flight long enough to observe concurrency.
    """

    def __init__(self, pick: Callable[[str], list[Turn]], *, delay_s: float = 0.0) -> None:
        self.pick = pick
        self.delay_s = delay_s
        self.requests: list[dict[str, Any]] = []
        self.active = 0
        self.peak = 0

    async def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            messages = body["messages"]
            prompt = next(m["content"] for m in messages if m["role"] == "user")
            turn = sum(1 for m in messages if m["role"] == "assistant")
            script = self.pick(prompt)
            if turn >= len(script):
                return httpx.Response(500, json={"error": "script exhausted"})
            kind, value = script[turn]
            return _response(body["model"], kind, value, len(self.requests))
        finally:
            self.active -= 1

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)
