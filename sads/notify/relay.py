"""The relay: reads new events, turns them into notices, posts them to the webhooks.

It runs next to the scheduler (``sads run``). Each webhook has its own cursor in the
database. A round takes the events after the cursor and moves the cursor in one write
transaction, then sends, so several scheduler processes never claim the same event twice.

A notice whose sending failed (after the quick retries of ``deliver``) is kept in
``notification_retries`` and sent again later: after 1 min, 5 min, 15 min, 1 h, 3 h and
6 h, for at most ``MAX_AGE``. Each failure is kept on the cursor (shown by the dashboard
and ``sads notify list``) and recorded as a ``notify.failed`` event, whose ``retry_at`` is
``null`` once SADS gives up. A retry being sent is leased for ``LEASE``, so two processes
do not send it together. A receiver that answered too late may get a notice twice.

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
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.errors import ConfigurationError, SADSError
from sads.core.settings import Settings
from sads.db.models import Event, NotificationCursor, NotificationRetry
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
BACKOFF: tuple[timedelta, ...] = tuple(
    timedelta(seconds=s) for s in (60, 300, 900, 3600, 3 * 3600, 6 * 3600)
)
LEASE = timedelta(minutes=5)


@dataclass(frozen=True)
class Delivery:
    webhook: str
    sent: int
    failed: int
    error: str | None = None


def dashboard_url(settings: Settings, config: NotificationsFile) -> str:
    return config.dashboard_url or f"http://{settings.api_host}:{settings.api_port}"


def _dump(notice: Notice) -> dict[str, Any]:
    data = asdict(notice)
    data["ts"] = notice.ts.isoformat() if notice.ts else None
    return data


def _load(data: dict[str, Any]) -> Notice:
    values = dict(data)
    values["ts"] = datetime.fromisoformat(values["ts"]) if values.get("ts") else None
    return Notice(**values)


def next_try(attempts: int, first_failed_at: datetime, now: datetime) -> datetime | None:
    """When to send a notice again after ``attempts`` failures, or ``None``: give up."""
    if attempts > len(BACKOFF):
        return None
    at = now + BACKOFF[attempts - 1]
    return at if at <= first_failed_at + MAX_AGE else None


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
        self._forget_removed([hook.name for hook in config.webhooks])
        return [self.serve(config, hook) for hook in config.webhooks if hook.enabled]

    def _forget_removed(self, names: list[str]) -> None:
        """Drop the retries of webhooks that are no longer in the file."""
        with self.sf() as session:
            stale = session.scalar(
                select(func.count())
                .select_from(NotificationRetry)
                .where(NotificationRetry.webhook.not_in(names))
            )
        if stale:
            with write_session(self.sf) as session:
                session.execute(
                    delete(NotificationRetry).where(NotificationRetry.webhook.not_in(names))
                )
                session.commit()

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
        work: list[tuple[int | None, Notice]] = [
            *self._due(hook.name, now),
            *((None, n) for n in self._claim(config, hook, now)),
        ]
        outcomes: list[tuple[int | None, Notice, str | None]] = []
        for retry_id, notice in work:
            try:
                deliver(hook, notice, client=self.client, sleep=self.sleep)
                outcomes.append((retry_id, notice, None))
            except (DeliveryError, SADSError) as exc:
                outcomes.append((retry_id, notice, str(exc)))
        if outcomes:
            self._report(hook.name, outcomes)
        errors = [error for _, _, error in outcomes if error]
        return Delivery(
            hook.name, len(outcomes) - len(errors), len(errors), errors[-1] if errors else None
        )

    def _due(self, name: str, now: datetime) -> list[tuple[int, Notice]]:
        """The retries of ``name`` whose time has come, leased to this process. Those
        too old are given up."""
        with write_session(self.sf) as session:
            rows = session.scalars(
                select(NotificationRetry)
                .where(NotificationRetry.webhook == name, NotificationRetry.next_at <= now)
                .order_by(NotificationRetry.id)
                .limit(MAX_PER_ROUND)
            ).all()
            due: list[tuple[int, Notice]] = []
            for row in rows:
                if row.first_failed_at < now - MAX_AGE:  # for example a webhook switched off
                    notice = _load(row.notice)
                    record_event(
                        session,
                        "notify.failed",
                        {
                            "webhook": name,
                            "kind": notice.kind,
                            "seq": notice.seq,
                            "error": "given up: older than a day",
                            "attempt": row.attempts,
                            "retry_at": None,
                        },
                        project_id=notice.project_id,
                    )
                    session.delete(row)
                    continue
                row.next_at = now + LEASE
                due.append((row.id, _load(row.notice)))
            session.commit()
        return due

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

    def _report(self, name: str, outcomes: list[tuple[int | None, Notice, str | None]]) -> None:
        now = self.clock()
        with write_session(self.sf) as session:
            cursor = self._cursor(session, name, now)
            if any(error is None for _, _, error in outcomes):
                cursor.last_ok_at = now
            for retry_id, notice, error in outcomes:
                row = session.get(NotificationRetry, retry_id) if retry_id is not None else None
                if error is None:
                    if row is not None:
                        session.delete(row)
                    continue
                log.warning("notification not delivered: %s", error)
                _record_failure(session, name, error, now)
                if row is None:
                    row = NotificationRetry(
                        webhook=name, notice=_dump(notice), attempts=0, first_failed_at=now
                    )
                    session.add(row)
                row.attempts += 1
                row.last_error = error[:500]
                retry_at = next_try(row.attempts, row.first_failed_at, now)
                if retry_at is None:
                    session.delete(row)
                else:
                    row.next_at = retry_at
                record_event(
                    session,
                    "notify.failed",
                    {
                        "webhook": name,
                        "kind": notice.kind,
                        "seq": notice.seq,
                        "error": error,
                        "attempt": row.attempts,
                        "retry_at": retry_at.isoformat() if retry_at else None,
                    },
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


def webhook_status(session: Session, names: list[str]) -> dict[str, dict[str, Any]]:
    """Per webhook: the last delivery, the last error while it is failing, and how many
    notices wait to be sent again (``waiting``)."""
    waiting = dict(
        session.execute(
            select(NotificationRetry.webhook, func.count())
            .where(NotificationRetry.webhook.in_(names))
            .group_by(NotificationRetry.webhook)
        ).all()
    )
    rows = {
        c.name: c
        for c in session.scalars(
            select(NotificationCursor).where(NotificationCursor.name.in_(names))
        )
    }
    out: dict[str, dict[str, Any]] = {}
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
            "waiting": int(waiting.get(name, 0)),
        }
    return out
