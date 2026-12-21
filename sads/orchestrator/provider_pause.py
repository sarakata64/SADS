"""Provider pauses, kept in the event log so every process sees them.

A pause starts when a provider reports something that is not the task's fault (no
credit left, usage limit, rate limit, outage, network). It is a ``provider.paused``
event with the time it ends. It ends earlier when someone resumes the provider
(``provider.resumed``) or a live test of it passes (``provider.verified`` with
``ok``). Tasks that wait on a provider sit in ``RETRY_WAIT`` with their attempts
untouched; resuming wakes them at once.

A daily budget works the same way: once reached, tasks wait for the next day (UTC)
instead of failing, and ``budget.reached`` is recorded once per provider and day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import TaskState
from sads.db.models import Event, Task
from sads.db.types import utcnow
from sads.orchestrator.events import record_event
from sads.orchestrator.state_machine import transition
from sads.providers.availability import LABELS, PauseReason

WAITING_PREFIX = "waiting for provider"
_SCAN = 200  # recent events of a topic looked at; pauses are rare


@dataclass(frozen=True)
class Pause:
    provider_id: str
    reason: PauseReason
    since: datetime
    until: datetime
    detail: str

    def remaining(self, now: datetime) -> float:
        return max(0.0, (self.until - now).total_seconds())

    def describe(self) -> str:
        return f"{LABELS[self.reason]} (next try {self.until:%H:%M} UTC)"


def _latest(session: Session, topic: str, provider_id: str, *, key: str) -> Event | None:
    for event in session.scalars(
        select(Event).where(Event.topic == topic).order_by(Event.seq.desc()).limit(_SCAN)
    ):
        if event.payload.get(key) == provider_id:
            return event
    return None


def current_pause(session: Session, provider_id: str, now: datetime | None = None) -> Pause | None:
    now = now or utcnow()
    paused = _latest(session, "provider.paused", provider_id, key="provider_id")
    if paused is None:
        return None
    until = datetime.fromisoformat(str(paused.payload["until"]))
    if until <= now:
        return None
    resumed = _latest(session, "provider.resumed", provider_id, key="provider_id")
    if resumed is not None and resumed.seq > paused.seq:
        return None
    for event in session.scalars(
        select(Event)
        .where(Event.topic == "provider.verified", Event.seq > paused.seq)
        .order_by(Event.seq.desc())
        .limit(_SCAN)
    ):
        if event.payload.get("provider") == provider_id and event.payload.get("ok"):
            return None
    return Pause(
        provider_id,
        PauseReason(str(paused.payload.get("reason", PauseReason.OUTAGE))),
        paused.ts,
        until,
        str(paused.payload.get("detail", "")),
    )


def pause_provider(
    session: Session,
    provider_id: str,
    reason: PauseReason,
    seconds: float,
    detail: str,
    *,
    now: datetime | None = None,
) -> Pause:
    """Pause ``provider_id``. An existing pause for the same reason that lasts at least as
    long is kept as is, so a burst of failures records one event, not one per task."""
    now = now or utcnow()
    until = now + timedelta(seconds=seconds)
    existing = current_pause(session, provider_id, now)
    if existing is not None and existing.reason is reason and existing.until >= until:
        return existing
    if existing is not None and existing.until > until:
        until = existing.until  # a shorter pause never shortens a longer one
    record_event(
        session,
        "provider.paused",
        {
            "provider_id": provider_id,
            "reason": reason.value,
            "until": until.isoformat(),
            "detail": detail[:500],
        },
    )
    session.flush()
    return Pause(provider_id, reason, now, until, detail[:500])


def resume_provider(session: Session, provider_id: str, *, actor: str) -> int:
    """End the pause of ``provider_id`` and wake the tasks waiting on it. Returns how many."""
    record_event(session, "provider.resumed", {"provider_id": provider_id, "actor": actor})
    woken = 0
    for task in session.scalars(select(Task).where(Task.state == TaskState.RETRY_WAIT)):
        error = task.last_error or ""
        if error.startswith(WAITING_PREFIX) and provider_id in error:
            task.retry_at = None
            transition(session, task, TaskState.READY, actor=actor, reason="provider resumed")
            woken += 1
    session.flush()
    return woken


def next_budget_day(now: datetime | None = None) -> datetime:
    """When daily budgets reset: the next midnight UTC (spending is counted per UTC day)."""
    now = now or utcnow()
    return datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=UTC)


def note_budget_reached(
    session: Session, provider_id: str, detail: str, now: datetime | None = None
) -> None:
    """Record ``budget.reached`` once per provider and UTC day."""
    now = now or utcnow()
    day = now.date().isoformat()
    for event in session.scalars(
        select(Event).where(Event.topic == "budget.reached").order_by(Event.seq.desc()).limit(_SCAN)
    ):
        if event.payload.get("provider_id") == provider_id and event.payload.get("day") == day:
            return
    record_event(
        session,
        "budget.reached",
        {"provider_id": provider_id, "day": day, "detail": detail[:300]},
    )
    session.flush()


def pauses(session: Session, provider_ids: list[str]) -> dict[str, dict[str, Any]]:
    """The active pauses among ``provider_ids``, for the API and the dashboard."""
    now = utcnow()
    out: dict[str, dict[str, Any]] = {}
    for pid in provider_ids:
        pause = current_pause(session, pid, now)
        if pause is not None:
            out[pid] = {
                "reason": pause.reason.value,
                "since": pause.since.isoformat(),
                "until": pause.until.isoformat(),
                "detail": pause.detail,
                "label": LABELS[pause.reason],
            }
    return out
