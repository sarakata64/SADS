"""Event recording and live fan-out.

``record_event`` adds an ``Event`` row to the caller's transaction. The ``EventBus``
broadcasts that event to live subscribers (dashboard WebSockets, scheduler) only
**after the transaction commits**. A rolled-back change therefore never reaches a
client. Persisted events can be replayed from their ``seq`` cursor.
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import event as sa_event
from sqlalchemy.orm import Session, sessionmaker

from sads.db.models import Event
from sads.db.types import utcnow

_PENDING_KEY = "sads_pending_events"


@dataclass(frozen=True)
class EventMessage:
    seq: int
    ts: datetime
    topic: str
    project_id: str | None
    payload: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": self.ts.isoformat(),
            "topic": self.topic,
            "project_id": self.project_id,
            "payload": self.payload,
        }


def record_event(
    session: Session, topic: str, payload: dict[str, Any], *, project_id: str | None = None
) -> Event:
    row = Event(ts=utcnow(), topic=topic, project_id=project_id, payload=dict(payload))
    session.add(row)
    session.info.setdefault(_PENDING_KEY, []).append(row)
    return row


@dataclass
class Subscription:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[EventMessage]
    topics: frozenset[str] | None = None
    dropped: int = field(default=0)

    def wants(self, msg: EventMessage) -> bool:
        return self.topics is None or msg.topic in self.topics

    def _offer(self, msg: EventMessage) -> None:
        if self.queue.full():  # slow consumer: drop oldest, keep newest, count it
            self.queue.get_nowait()
            self.dropped += 1
        self.queue.put_nowait(msg)


class EventBus:
    """Thread-safe fan-out. Commits may happen in worker threads; delivery always runs
    on each subscriber's own event loop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: list[Subscription] = []

    def subscribe(self, topics: set[str] | None = None, maxsize: int = 1000) -> Subscription:
        sub = Subscription(
            loop=asyncio.get_running_loop(),
            queue=asyncio.Queue(maxsize=maxsize),
            topics=frozenset(topics) if topics is not None else None,
        )
        with self._lock:
            self._subs.append(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        with self._lock:
            if sub in self._subs:
                self._subs.remove(sub)

    def publish(self, msg: EventMessage) -> None:
        with self._lock:
            subs = list(self._subs)
        for sub in subs:
            if sub.wants(msg) and not sub.loop.is_closed():
                sub.loop.call_soon_threadsafe(sub._offer, msg)

    def install(self, factory: sessionmaker[Session]) -> None:
        """Hook into every session made by ``factory``."""
        sa_event.listen(factory, "after_commit", self._after_commit)
        sa_event.listen(factory, "after_rollback", _clear_pending)

    def _after_commit(self, session: Session) -> None:
        rows: list[Event] = session.info.pop(_PENDING_KEY, [])
        for row in rows:
            self.publish(
                EventMessage(
                    seq=row.seq,
                    ts=row.ts,
                    topic=row.topic,
                    project_id=row.project_id,
                    payload=dict(row.payload),
                )
            )


def _clear_pending(session: Session) -> None:
    session.info.pop(_PENDING_KEY, None)
