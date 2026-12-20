"""OpenAI Chat Completions protocol.

Covers OpenAI and every server exposing the same API: Azure OpenAI (via base_url),
Mistral, DeepSeek, Groq, OpenRouter, Together, Ollama (/v1), vLLM, LM Studio,
llama.cpp server, local or remote.
"""

from __future__ import annotations

import json
from typing import Any

from sads.providers.adapters.base import CompletionAdapter, parse_json_arguments
from sads.providers.types import ChatMessage, CompletionResult, ToolCall, ToolSpec, Usage


class OpenAICompatAdapter(CompletionAdapter):
    def auth_headers(self, key: str | None) -> dict[str, str]:
        return {"authorization": f"Bearer {key}"} if key else {}

    def build_request(
        self,
        model: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec] | None,
        max_tokens: int,
        temperature: float | None,
        json_output: bool,
    ) -> tuple[str, dict[str, Any]]:
        body: dict[str, Any] = {
            "model": model,
            "messages": [_message(m) for m in messages],
            self.spec.max_tokens_param: max_tokens,
        }
        if temperature is not None:
            body["temperature"] = temperature
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        if json_output:
            body["response_format"] = {"type": "json_object"}
        return "/chat/completions", body

    def parse_response(self, model: str, data: dict[str, Any]) -> CompletionResult:
        choice = data["choices"][0]
        message = choice["message"]
        calls = [
            ToolCall(
                id=str(call.get("id") or f"call_{i}"),
                name=call["function"]["name"],
                arguments=parse_json_arguments(call["function"].get("arguments")),
            )
            for i, call in enumerate(message.get("tool_calls") or [])
        ]
        usage = data.get("usage") or {}
        return CompletionResult(
            text=message.get("content") or "",
            tool_calls=calls,
            usage=Usage(int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))),
            stop_reason=str(choice.get("finish_reason") or ""),
            model=str(data.get("model") or model),
        )


def _message(m: ChatMessage) -> dict[str, Any]:
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
    out: dict[str, Any] = {"role": m.role, "content": m.content or None}
    if m.tool_calls:
        out["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
            }
            for c in m.tool_calls
        ]
    elif out["content"] is None:
        out["content"] = ""
    return out
