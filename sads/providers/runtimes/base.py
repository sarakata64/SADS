"""The contract every agent runtime fulfils."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from sads.providers.availability import Unavailable
from sads.providers.types import Usage
from sads.security.policy import RunPolicy

EventCallback = Callable[[dict[str, Any]], None]


@dataclass
class AgentRunRequest:
    run_id: str
    provider_id: str
    model: str
    workspace: Path
    system_prompt: str
    task_prompt: str
    policy: RunPolicy
    policy_path: Path
    transcript_path: Path
    timeout_s: int = 3600
    idle_timeout_s: int | None = 900
    max_turns: int = 60
    budget_usd: float | None = None
    session_id: str | None = None
    resume: bool = False
    json_schema: dict[str, Any] | None = None
    on_event: EventCallback | None = None
    on_start: Callable[[int, float], None] | None = None


@dataclass
class AgentRunResult:
    ok: bool
    summary: str
    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0
    cost_is_estimate: bool = True
    session_id: str | None = None
    exit_code: int | None = None
    error: str = ""
    transient: bool = False  # rate limit / quota / outage: pause the provider, keep attempts
    pause: Unavailable | None = None  # why and how long, when transient
    denials: list[str] = field(default_factory=list)
    turns: int = 0
    structured: dict[str, Any] | None = None


class AgentRuntime(Protocol):
    async def run(self, request: AgentRunRequest) -> AgentRunResult: ...


def emit(request: AgentRunRequest, event: dict[str, Any]) -> None:
    if request.on_event is not None:
        with contextlib.suppress(Exception):  # an observer must never break a run
            request.on_event(event)
