"""Provider-neutral types. Nothing here knows about a specific vendor."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from sads.core.errors import SADSError
from sads.providers.availability import DEFAULT_WAIT_S, PauseReason, Unavailable, classify


class Capability(StrEnum):
    EDIT_FILES = "edit_files"
    RUN_SHELL = "run_shell"
    TOOL_USE = "tool_use"
    WEB_ACCESS = "web_access"
    LONG_CONTEXT = "long_context"
    VISION = "vision"
    STRUCTURED_OUTPUT = "structured_output"
    RESUMABLE_SESSION = "resumable_session"
    SUBAGENTS = "subagents"


class DataLocation(StrEnum):
    CLOUD = "cloud"  # a third party processes the code
    SELF_HOSTED = "self_hosted"  # infrastructure controlled by the user or their organisation
    LOCAL = "local"  # this machine


class ErrorKind(StrEnum):
    AUTH = "auth"
    RATE_LIMIT = "rate_limit"
    CREDIT = "credit"  # no credit or quota left on the account: a person must top it up
    UNAVAILABLE = "unavailable"
    BAD_REQUEST = "bad_request"
    CONTEXT_LENGTH = "context_length"
    PROTOCOL = "protocol"  # response did not match the expected format
    CONFIG = "config"


class ProviderError(SADSError):
    def __init__(self, kind: ErrorKind, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(f"[{kind}] {message}")
        self.kind = kind
        self.retry_after = retry_after

    @property
    def transient(self) -> bool:
        """Worth retrying within the same call (rate limit, outage)."""
        return self.kind in (ErrorKind.RATE_LIMIT, ErrorKind.UNAVAILABLE)

    @property
    def pause(self) -> Unavailable | None:
        """Why the provider should be paused, if this error is not the task's fault."""
        if self.kind is ErrorKind.CREDIT:
            return Unavailable(PauseReason.CREDIT, DEFAULT_WAIT_S[PauseReason.CREDIT])
        if self.kind is ErrorKind.RATE_LIMIT:
            wait = self.retry_after or DEFAULT_WAIT_S[PauseReason.RATE_LIMIT]
            return Unavailable(PauseReason.RATE_LIMIT, wait)
        if self.kind is ErrorKind.UNAVAILABLE:
            found = classify(str(self))
            reason = found.reason if found else PauseReason.OUTAGE
            if reason not in (PauseReason.NETWORK, PauseReason.OUTAGE):
                reason = PauseReason.OUTAGE
            return Unavailable(reason, self.retry_after or DEFAULT_WAIT_S[reason])
        return None


Role = Literal["system", "user", "assistant", "tool"]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatMessage:
    role: Role
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None  # for role == "tool"
    tool_name: str | None = None  # for role == "tool" (Gemini needs the name)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema (object)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens


@dataclass
class CompletionResult:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    stop_reason: str
    model: str
