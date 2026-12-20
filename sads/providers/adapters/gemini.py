"""Google Gemini API protocol (``POST /v1beta/models/{model}:generateContent``)."""

from __future__ import annotations

from typing import Any

from sads.providers.adapters.base import CompletionAdapter
from sads.providers.types import ChatMessage, CompletionResult, ToolCall, ToolSpec, Usage

# JSON Schema keywords the Gemini function-declaration schema does not accept.
_UNSUPPORTED_SCHEMA_KEYS = {
    "$schema",
    "additionalProperties",
    "$id",
    "$defs",
    "definitions",
    "examples",
    "default",
}


class GeminiAdapter(CompletionAdapter):
    default_base_url = "https://generativelanguage.googleapis.com"

    def auth_headers(self, key: str | None) -> dict[str, str]:
        return {"x-goog-api-key": key} if key else {}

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
        config: dict[str, Any] = {"maxOutputTokens": max_tokens}
        if temperature is not None:
            config["temperature"] = temperature
        if json_output and not tools:
            config["responseMimeType"] = "application/json"
        body: dict[str, Any] = {
            "contents": _contents([m for m in messages if m.role != "system"]),
            "generationConfig": config,
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "parameters": clean_schema(t.parameters),
                        }
                        for t in tools
                    ]
                }
            ]
        return f"/v1beta/models/{model}:generateContent", body

    def parse_response(self, model: str, data: dict[str, Any]) -> CompletionResult:
        candidate = data["candidates"][0]
        texts: list[str] = []
        calls: list[ToolCall] = []
        for i, part in enumerate(candidate.get("content", {}).get("parts", [])):
            if "text" in part and not part.get("thought"):
                texts.append(part["text"])
            elif "functionCall" in part:
                call = part["functionCall"]
                calls.append(
                    ToolCall(
                        id=str(call.get("id") or f"gemini_call_{i}"),
                        name=call["name"],
                        arguments=dict(call.get("args") or {}),
                    )
                )
        usage = data.get("usageMetadata") or {}
        return CompletionResult(
            text="".join(texts),
            tool_calls=calls,
            usage=Usage(
                int(usage.get("promptTokenCount", 0)), int(usage.get("candidatesTokenCount", 0))
            ),
            stop_reason=str(candidate.get("finishReason") or ""),
            model=str(data.get("modelVersion") or model),
        )


def clean_schema(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {k: clean_schema(v) for k, v in schema.items() if k not in _UNSUPPORTED_SCHEMA_KEYS}
    if isinstance(schema, list):
        return [clean_schema(v) for v in schema]
    return schema


def _contents(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            role = "user"
            parts: list[dict[str, Any]] = [
                {
                    "functionResponse": {
                        "name": m.tool_name or "tool",
                        "response": {"content": m.content},
                    }
                }
            ]
        else:
            role = "model" if m.role == "assistant" else "user"
            parts = [{"text": m.content}] if m.content else []
            parts += [{"functionCall": {"name": c.name, "args": c.arguments}} for c in m.tool_calls]
        if out and out[-1]["role"] == role:
            out[-1]["parts"].extend(parts)
        else:
            out.append({"role": role, "parts": parts})
    return out
