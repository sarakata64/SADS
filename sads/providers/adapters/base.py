"""Shared HTTP plumbing for completion adapters: auth headers, retries, error mapping."""

from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from typing import Any

import httpx

from sads.providers.availability import PauseReason, classify
from sads.providers.config import ProviderSpec, resolve_secret
from sads.providers.types import (
    ChatMessage,
    CompletionResult,
    ErrorKind,
    ProviderError,
    ToolSpec,
)

MAX_RETRY_WAIT_S = 60.0


class CompletionAdapter(ABC):
    """Speaks one vendor protocol. Subclasses only translate requests and responses."""

    default_base_url: str = ""

    def __init__(
        self,
        provider_id: str,
        spec: ProviderSpec,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self.provider_id = provider_id
        self.spec = spec
        self.base_url = (spec.base_url or self.default_base_url).rstrip("/")
        self._transport = transport
        self._sleep = sleep

    # --- protocol translation (vendor specific) --------------------------------------

    @abstractmethod
    def build_request(
        self,
        model: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec] | None,
        max_tokens: int,
        temperature: float | None,
        json_output: bool,
    ) -> tuple[str, dict[str, Any]]:
        """Return (path, json body)."""

    @abstractmethod
    def parse_response(self, model: str, data: dict[str, Any]) -> CompletionResult: ...

    @abstractmethod
    def auth_headers(self, key: str | None) -> dict[str, str]: ...

    # --- common behaviour -------------------------------------------------------------

    async def complete(
        self,
        model: str,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_output: bool = False,
    ) -> CompletionResult:
        if model not in self.spec.models:
            raise ProviderError(
                ErrorKind.CONFIG, f"model '{model}' is not declared for {self.provider_id}"
            )
        limit = max_tokens or self.spec.models[model].max_output_tokens
        path, body = self.build_request(model, messages, tools, limit, temperature, json_output)
        headers = {"content-type": "application/json", **self.spec.headers}
        headers.update(self.auth_headers(resolve_secret(self.spec.api_key)))
        attempt = 0
        async with httpx.AsyncClient(
            base_url=self.base_url, timeout=self.spec.timeout_s, transport=self._transport
        ) as client:
            while True:
                try:
                    response = await client.post(path, json=body, headers=headers)
                    return self._handle(model, response)
                except ProviderError as exc:
                    if not exc.transient or attempt >= self.spec.max_retries:
                        raise
                    wait = exc.retry_after if exc.retry_after is not None else 2.0 * 2**attempt
                    await self._sleep(min(wait, MAX_RETRY_WAIT_S))
                    attempt += 1
                except httpx.TimeoutException as exc:
                    if attempt >= self.spec.max_retries:
                        raise ProviderError(ErrorKind.UNAVAILABLE, f"timeout: {exc}") from exc
                    attempt += 1
                except httpx.TransportError as exc:
                    if attempt >= self.spec.max_retries:
                        raise ProviderError(
                            ErrorKind.UNAVAILABLE, f"connection failed: {exc}"
                        ) from exc
                    await self._sleep(min(2.0 * 2**attempt, MAX_RETRY_WAIT_S))
                    attempt += 1

    def _handle(self, model: str, response: httpx.Response) -> CompletionResult:
        status = response.status_code
        if status >= 400:
            text = response.text[:2000]
            retry_after = _retry_after(response)
            found = classify(text)
            if status == 402 or (found is not None and found.reason is PauseReason.CREDIT):
                raise ProviderError(ErrorKind.CREDIT, f"HTTP {status}: {text}")
            if status in (401, 403):
                raise ProviderError(ErrorKind.AUTH, f"HTTP {status}: {text}")
            if status == 429:
                raise ProviderError(
                    ErrorKind.RATE_LIMIT, f"HTTP 429: {text}", retry_after=retry_after
                )
            if status >= 500 or status == 408 or status == 529:
                raise ProviderError(
                    ErrorKind.UNAVAILABLE, f"HTTP {status}: {text}", retry_after=retry_after
                )
            if "context" in text.lower() and (
                "length" in text.lower() or "window" in text.lower() or "too long" in text.lower()
            ):
                raise ProviderError(ErrorKind.CONTEXT_LENGTH, f"HTTP {status}: {text}")
            raise ProviderError(ErrorKind.BAD_REQUEST, f"HTTP {status}: {text}")
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            raise ProviderError(ErrorKind.PROTOCOL, "response is not JSON") from exc
        try:
            return self.parse_response(model, data)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError(ErrorKind.PROTOCOL, f"unexpected response shape: {exc!r}") from exc


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def parse_json_arguments(raw: Any) -> dict[str, Any]:
    """Tool-call arguments arrive as a JSON string (OpenAI) or an object (others)."""
    if isinstance(raw, dict):
        return raw
    if raw in (None, ""):
        return {}
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("tool arguments must be a JSON object")
    return value
