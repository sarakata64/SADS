"""The scheduler, steered from the dashboard: its state, pause and resume, how many tasks
run at once, and starting one when none is running."""

from __future__ import annotations

import subprocess
import sys
from datetime import timedelta
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import select

from sads.api.deps import Ctx, ReadSession, WriteSession
from sads.core.errors import GuardFailedError
from sads.db.models import SchedulerHeartbeat
from sads.db.types import utcnow
from sads.monitoring.metrics import SCHEDULER_STALE_AFTER, scheduler_status
from sads.orchestrator.control import (
    MAX_CONCURRENCY,
    scheduling_wish,
    set_concurrency,
    set_paused,
)

router = APIRouter(tags=["scheduler"])
STARTED_KEY = "started_scheduler"


class ConcurrencyIn(BaseModel):
    value: int | None = Field(default=None, ge=1, le=MAX_CONCURRENCY)


def _state(ctx: Ctx, session: Any) -> dict[str, Any]:
    now = utcnow()
    status = scheduler_status(session, now=now)
    wish = scheduling_wish(session)
    recent = session.scalars(
        select(SchedulerHeartbeat)
        .where(SchedulerHeartbeat.seen_at >= now - timedelta(days=1))
        .order_by(SchedulerHeartbeat.seen_at.desc())
    ).all()
    started = ctx.services.get(STARTED_KEY)
    return {
        "running": status.ok,
        "detail": status.detail,
        "paused": wish.paused,
        "paused_by": wish.paused_by,
        "paused_since": wish.paused_since.isoformat() if wish.paused_since else None,
        "concurrency": wish.concurrency,
        "default_concurrency": ctx.settings.max_concurrency,
        "max_concurrency": MAX_CONCURRENCY,
        "workers": [
            {
                "worker_id": b.worker_id,
                "host": b.host,
                "pid": b.pid,
                "started_at": b.started_at.isoformat(),
                "seen_at": b.seen_at.isoformat(),
                "active": b.active,
                "alive": b.seen_at >= now - SCHEDULER_STALE_AFTER,
            }
            for b in recent
        ],
        "started_from_dashboard": isinstance(started, subprocess.Popen) and started.poll() is None,
    }


@router.get("/scheduler")
def get_scheduler(ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    return _state(ctx, session)


@router.post("/scheduler/pause")
def pause(ctx: Ctx, session: WriteSession) -> dict[str, Any]:
    """Start no new task; work in progress finishes its current step."""
    set_paused(session, True, actor=ctx.settings.human_actor)
    session.commit()
    return _state(ctx, session)


@router.post("/scheduler/resume")
def resume(ctx: Ctx, session: WriteSession) -> dict[str, Any]:
    set_paused(session, False, actor=ctx.settings.human_actor)
    session.commit()
    return _state(ctx, session)


@router.put("/scheduler/concurrency")
def concurrency(body: ConcurrencyIn, ctx: Ctx, session: WriteSession) -> dict[str, Any]:
    """How many tasks run at once (``null``: the scheduler's own default)."""
    set_concurrency(session, body.value, actor=ctx.settings.human_actor)
    session.commit()
    return _state(ctx, session)


@router.post("/scheduler/start")
def start(ctx: Ctx, session: WriteSession) -> dict[str, Any]:
    """Start a scheduler next to this API when none is running (for example after
    ``sads up --no-scheduler`` or ``sads serve``). Scheduling is resumed as well."""
    if scheduler_status(session).ok:
        raise GuardFailedError("a scheduler is already running")
    set_paused(session, False, actor=ctx.settings.human_actor)
    session.commit()
    ctx.settings.logs_dir.mkdir(parents=True, exist_ok=True)
    log = (ctx.settings.logs_dir / "scheduler.log").open("a", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # Windows: no console window
    ctx.services[STARTED_KEY] = subprocess.Popen(
        [sys.executable, "-m", "sads.cli", "run"],
        stdout=log,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
    )
    log.close()  # the child has its own handle
    return _state(ctx, session)
