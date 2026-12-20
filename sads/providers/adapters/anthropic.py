"""Anthropic Messages API protocol (``POST /v1/messages``)."""

from __future__ import annotations

from typing import Any

from sads.providers.adapters.base import CompletionAdapter
from sads.providers.types import ChatMessage, CompletionResult, ToolCall, ToolSpec, Usage

API_VERSION = "2023-06-01"


class AnthropicAdapter(CompletionAdapter):
    default_base_url = "https://api.anthropic.com"

    def auth_headers(self, key: str | None) -> dict[str, str]:
        headers = {"anthropic-version": API_VERSION}
        if key:
            headers["x-api-key"] = key
        return headers

    def build_request(
        self,
        model: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec] | None,
        max_tokens: int,
        temperature: float | None,
        json_output: bool,
    ) -> tuple[str, dict[str, Any]]:
        system = "\n\n".join(m.content for m in messages if m.role == "system")
        if json_output:
            system = (system + "\n\nRespond with a single JSON object and nothing else.").strip()
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": _messages([m for m in messages if m.role != "system"]),
        }
        if system:
            body["system"] = system
        if temperature is not None:
            body["temperature"] = temperature
        if tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in tools
            ]
        return "/v1/messages", body

    def parse_response(self, model: str, data: dict[str, Any]) -> CompletionResult:
        texts: list[str] = []
        calls: list[ToolCall] = []
        for block in data["content"]:
            if block.get("type") == "text":
                texts.append(block["text"])
            elif block.get("type") == "tool_use":
                calls.append(
                    ToolCall(
                        id=block["id"], name=block["name"], arguments=dict(block.get("input") or {})
                    )
                )
        usage = data.get("usage") or {}
        return CompletionResult(
            text="".join(texts),
            tool_calls=calls,
            usage=Usage(int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))),
            stop_reason=str(data.get("stop_reason") or ""),
            model=str(data.get("model") or model),
        )


def _messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    """Tool results become user turns with tool_result blocks; consecutive turns of
    the same role are merged, as the API requires alternation."""
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            role = "user"
            blocks: list[dict[str, Any]] = [
                {"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content}
            ]
        else:
            role = m.role
            blocks = [{"type": "text", "text": m.content}] if m.content else []
            blocks += [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                for c in m.tool_calls
            ]
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": blocks})
    return out
