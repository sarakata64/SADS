"""Provider-neutral types. Nothing here knows about a specific vendor."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from sads.core.errors import SADSError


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
        return self.kind in (ErrorKind.RATE_LIMIT, ErrorKind.UNAVAILABLE)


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
