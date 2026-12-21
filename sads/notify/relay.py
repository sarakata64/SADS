"""The relay: reads new events, turns them into notices, posts them to the webhooks.

It runs next to the scheduler (``sads run``). Each webhook has its own cursor in the
database. A round takes the events after the cursor and moves the cursor in one write
transaction, then sends, so several scheduler processes never send the same notice twice.
The price is "at most once": a notice whose sending failed after its retries is not sent
again. The failure is kept on the cursor (shown by the dashboard and ``sads notify list``)
and recorded as a ``notify.failed`` event.

A webhook seen for the first time starts at the newest event. Events older than
``MAX_AGE`` are skipped (for example after the machine was off for a day), and one round
sends at most ``MAX_PER_ROUND`` notices per webhook, then a single "N more" notice.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.errors import ConfigurationError, SADSError
from sads.core.settings import Settings
from sads.db.models import Event, NotificationCursor
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.notify.config import NotificationsFile, Webhook, load_notifications
from sads.notify.messages import Notice, notice_for, simple_notice
from sads.notify.send import DeliveryError, deliver, webhook_address
from sads.orchestrator.events import record_event

log = logging.getLogger("sads.notify")

INTERVAL_S = 10.0
BATCH = 500
MAX_PER_ROUND = 20
MAX_AGE = timedelta(hours=24)


@dataclass(frozen=True)
class Delivery:
    webhook: str
    sent: int
    failed: int
    error: str | None = None


def dashboard_url(settings: Settings, config: NotificationsFile) -> str:
    return config.dashboard_url or f"http://{settings.api_host}:{settings.api_port}"


def _record_failure(session: Session, hook: str, error: str, now: datetime) -> None:
    cursor = session.get(NotificationCursor, hook)
    if cursor is not None:
        cursor.last_error = error[:500]
        cursor.last_error_at = now


class Relay:
    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self.settings = settings
        self.sf = session_factory
        self._owns_client = client is None
        self.client = client or httpx.Client(follow_redirects=False)
        self.sleep = sleep
        self.clock = clock

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    async def run_forever(self, stop: asyncio.Event) -> None:
        try:
            while not stop.is_set():
                try:
                    await asyncio.to_thread(self.round)
                except Exception:  # never stop the scheduler for a notification
                    log.exception("notification round failed")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=INTERVAL_S)
        finally:
            self.close()

    def round(self) -> list[Delivery]:
        try:
            config = load_notifications(self.settings.home)
        except ConfigurationError as exc:
            log.warning("notifications.yaml is not valid: %s", exc)
            return []
        return [self.serve(config, hook) for hook in config.webhooks if hook.enabled]

    def serve(self, config: NotificationsFile, hook: Webhook) -> Delivery:
        now = self.clock()
        try:
            webhook_address(hook)  # a missing secret: leave the events for later
        except ConfigurationError as exc:
            with write_session(self.sf) as session:
                self._cursor(session, hook.name, now)
                _record_failure(session, hook.name, str(exc), now)
                session.commit()
            return Delivery(hook.name, 0, 0, str(exc))
        notices = self._claim(config, hook, now)
        sent, errors = 0, []
        for notice in notices:
            try:
                deliver(hook, notice, client=self.client, sleep=self.sleep)
                sent += 1
            except (DeliveryError, SADSError) as exc:
                errors.append((notice, str(exc)))
        if notices:
            self._report(hook.name, sent, errors)
        error = errors[-1][1] if errors else None
        return Delivery(hook.name, sent, len(errors), error)

    def _cursor(self, session: Session, name: str, now: datetime) -> NotificationCursor:
        cursor = session.get(NotificationCursor, name)
        if cursor is None:
            newest = session.scalar(select(func.max(Event.seq))) or 0
            cursor = NotificationCursor(name=name, seq=newest, updated_at=now)
            session.add(cursor)
            session.flush()
        return cursor

    def _claim(self, config: NotificationsFile, hook: Webhook, now: datetime) -> list[Notice]:
        base = dashboard_url(self.settings, config)
        with write_session(self.sf) as session:
            cursor = self._cursor(session, hook.name, now)
            events = session.scalars(
                select(Event).where(Event.seq > cursor.seq).order_by(Event.seq).limit(BATCH)
            ).all()
            notices: list[Notice] = []
            for event in events:
                if event.ts < now - MAX_AGE:
                    continue
                notice = notice_for(session, event, dashboard_url=base, language=config.language)
                if notice is None or not hook.wants(notice.kind):
                    continue
                if hook.projects and not ({notice.project_id, notice.project} & set(hook.projects)):
                    continue
                notices.append(notice)
            if events:
                cursor.seq = events[-1].seq
                cursor.updated_at = now
            session.commit()
        if len(notices) > MAX_PER_ROUND:
            rest = len(notices) - (MAX_PER_ROUND - 1)
            notices = [
                *notices[: MAX_PER_ROUND - 1],
                simple_notice("more", dashboard_url=base, language=config.language, n=rest),
            ]
        return notices

    def _report(self, name: str, sent: int, errors: list[tuple[Notice, str]]) -> None:
        now = self.clock()
        with write_session(self.sf) as session:
            cursor = self._cursor(session, name, now)
            if sent:
                cursor.last_ok_at = now
            for notice, error in errors:
                log.warning("notification not delivered: %s", error)
                _record_failure(session, name, error, now)
                record_event(
                    session,
                    "notify.failed",
                    {"webhook": name, "kind": notice.kind, "seq": notice.seq, "error": error},
                    project_id=notice.project_id,
                )
            session.commit()

    def test(self, config: NotificationsFile, hook: Webhook) -> None:
        """Send a test notice now; raise on failure. The outcome is kept on the cursor."""
        notice = simple_notice(
            "test", dashboard_url=dashboard_url(self.settings, config), language=config.language
        )
        now = self.clock()
        try:
            deliver(hook, notice, client=self.client, sleep=self.sleep)
        except (DeliveryError, SADSError) as exc:
            with write_session(self.sf) as session:
                self._cursor(session, hook.name, now)
                _record_failure(session, hook.name, str(exc), now)
                session.commit()
            raise
        with write_session(self.sf) as session:
            cursor = self._cursor(session, hook.name, now)
            cursor.last_ok_at = now
            cursor.last_error = None
            cursor.last_error_at = None
            session.commit()


def webhook_status(session: Session, names: list[str]) -> dict[str, dict[str, str | None]]:
    rows = {
        c.name: c
        for c in session.scalars(
            select(NotificationCursor).where(NotificationCursor.name.in_(names))
        )
    }
    out: dict[str, dict[str, str | None]] = {}
    for name in names:
        c = rows.get(name)
        failing = (
            c is not None
            and c.last_error_at is not None
            and (c.last_ok_at is None or c.last_error_at > c.last_ok_at)
        )
        out[name] = {
            "last_ok_at": c.last_ok_at.isoformat() if c and c.last_ok_at else None,
            "last_error": c.last_error if failing and c else None,
            "last_error_at": c.last_error_at.isoformat()
            if failing and c and c.last_error_at
            else None,
        }
    return out
