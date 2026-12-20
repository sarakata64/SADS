"""Builds adapters and runtimes from ``providers.yaml`` and probes them."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from sads.core.errors import ConfigurationError, NotFoundError
from sads.providers.adapters.anthropic import AnthropicAdapter
from sads.providers.adapters.base import CompletionAdapter
from sads.providers.adapters.gemini import GeminiAdapter
from sads.providers.adapters.openai_compat import OpenAICompatAdapter
from sads.providers.config import ProvidersFile, ProviderSpec
from sads.providers.runtimes.base import AgentRuntime
from sads.providers.runtimes.claude_code import ClaudeCodeRuntime
from sads.providers.runtimes.external_cli import ExternalCliRuntime
from sads.providers.runtimes.sads_agent import SadsAgentRuntime
from sads.providers.types import ChatMessage, ProviderError, ToolSpec

ADAPTERS: dict[str, type[CompletionAdapter]] = {
    "openai_compat": OpenAICompatAdapter,
    "anthropic": AnthropicAdapter,
    "gemini": GeminiAdapter,
}


@dataclass
class ProbeResult:
    provider_id: str
    model: str
    ok: bool
    checks: dict[str, Any]
    duration_s: float


class ProviderRegistry:
    def __init__(
        self, config: ProvidersFile, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self.config = config
        self._transport = transport

    @property
    def routing(self) -> Any:
        return self.config.routing

    def spec(self, provider_id: str) -> ProviderSpec:
        spec = self.config.providers.get(provider_id)
        if spec is None:
            raise NotFoundError(f"no provider '{provider_id}' in providers.yaml")
        return spec

    def enabled(self) -> dict[str, ProviderSpec]:
        return {pid: s for pid, s in self.config.providers.items() if s.enabled}

    def adapter(self, provider_id: str) -> CompletionAdapter:
        spec = self.spec(provider_id)
        cls = ADAPTERS.get(spec.type)
        if cls is None:
            raise ConfigurationError(
                f"provider '{provider_id}' ({spec.type}) has no completion API"
            )
        return cls(provider_id, spec, transport=self._transport)

    def runtime(self, provider_id: str, model: str) -> AgentRuntime:
        spec = self.spec(provider_id)
        kind = spec.runtime_for(model)
        if kind == "claude_code":
            return ClaudeCodeRuntime(spec)
        if kind == "external_cli":
            return ExternalCliRuntime(spec)
        if kind == "sads_agent":
            return SadsAgentRuntime(self.adapter(provider_id), spec)
        raise ConfigurationError(f"{provider_id}/{model} cannot act as an agent (no tool calling)")

    async def probe(self, provider_id: str, model: str) -> ProbeResult:
        """Live verification against the real endpoint or CLI. Uses a few tokens."""
        spec = self.spec(provider_id)
        started = time.monotonic()
        checks: dict[str, Any] = {}
        ok = True
        if spec.type in ADAPTERS:
            adapter = self.adapter(provider_id)
            try:
                reply = await adapter.complete(
                    model, [ChatMessage("user", "Reply with exactly the word: pong")], max_tokens=64
                )
                checks["completion"] = "pong" in reply.text.lower()
                checks["usage_reported"] = reply.usage.input_tokens > 0
            except ProviderError as exc:
                checks["completion"] = False
                checks["error"] = str(exc)
                ok = False
            if ok and "tool_use" in [c.value for c in spec.models[model].capabilities]:
                tool = ToolSpec(
                    "get_weather",
                    "Get the weather for a city",
                    {
                        "type": "object",
                        "properties": {"city": {"type": "string"}},
                        "required": ["city"],
                    },
                )
                try:
                    reply = await adapter.complete(
                        model,
                        [ChatMessage("user", "Use the get_weather tool for Paris.")],
                        tools=[tool],
                        max_tokens=256,
                    )
                    checks["tool_use"] = any(c.name == "get_weather" for c in reply.tool_calls)
                except ProviderError as exc:
                    checks["tool_use"] = False
                    checks["tool_error"] = str(exc)
            ok = ok and all(v for k, v in checks.items() if k in ("completion", "tool_use"))
        else:
            ok, checks = await _probe_cli(spec)
        return ProbeResult(provider_id, model, ok, checks, time.monotonic() - started)


async def _probe_cli(spec: ProviderSpec) -> tuple[bool, dict[str, Any]]:
    from pathlib import Path

    from sads.execution.process import run_process

    command = spec.command or (spec.command_template or ["claude"])[0]
    try:
        result = await run_process([command, "--version"], cwd=Path.cwd(), timeout_s=60)
    except FileNotFoundError as exc:
        return False, {"installed": False, "error": str(exc)}
    return result.returncode == 0, {"installed": True, "version": result.stdout.strip()[:200]}
