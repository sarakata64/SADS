"""What a person asks of the scheduler from the dashboard or the CLI: pause, resume, and
how many tasks run at once.

The wish is stored as events (``scheduler.paused``, ``scheduler.resumed``,
``scheduler.concurrency``), so every scheduler process reads the same answer on its next
tick, a restart keeps it, and the audit trail says who asked. Pausing never stops work
in progress: running tasks finish their current step, nothing new starts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.errors import ConfigurationError
from sads.db.models import Event
from sads.orchestrator.events import record_event

PAUSE_TOPICS = ("scheduler.paused", "scheduler.resumed")
CONCURRENCY_TOPIC = "scheduler.concurrency"
MAX_CONCURRENCY = 16


@dataclass(frozen=True)
class SchedulingWish:
    paused: bool
    paused_by: str | None
    paused_since: datetime | None
    concurrency: int | None  # None: the scheduler's own setting


def scheduling_wish(session: Session) -> SchedulingWish:
    toggle = session.scalar(
        select(Event).where(Event.topic.in_(PAUSE_TOPICS)).order_by(Event.seq.desc()).limit(1)
    )
    paused = toggle is not None and toggle.topic == "scheduler.paused"
    size = session.scalar(
        select(Event).where(Event.topic == CONCURRENCY_TOPIC).order_by(Event.seq.desc()).limit(1)
    )
    value = size.payload.get("value") if size is not None else None
    return SchedulingWish(
        paused=paused,
        paused_by=str(toggle.payload.get("actor")) if paused and toggle else None,
        paused_since=toggle.ts if paused and toggle else None,
        concurrency=int(value) if isinstance(value, int) and value > 0 else None,
    )


def set_paused(session: Session, paused: bool, *, actor: str) -> SchedulingWish:
    if scheduling_wish(session).paused != paused:
        record_event(
            session, "scheduler.paused" if paused else "scheduler.resumed", {"actor": actor}
        )
        session.flush()
    return scheduling_wish(session)


def set_concurrency(session: Session, value: int | None, *, actor: str) -> SchedulingWish:
    """``None`` goes back to the scheduler's own setting (``SADS_MAX_CONCURRENCY``)."""
    if value is not None and not 1 <= value <= MAX_CONCURRENCY:
        raise ConfigurationError(f"concurrency must be between 1 and {MAX_CONCURRENCY}")
    record_event(session, CONCURRENCY_TOPIC, {"value": value, "actor": actor})
    session.flush()
    return scheduling_wish(session)
