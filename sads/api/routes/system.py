from __future__ import annotations

import shutil
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select, text

from sads import __version__
from sads.api.deps import AppContext, Ctx, ReadSession
from sads.api.schemas import Check, EventOut, HealthOut
from sads.core.settings import Settings
from sads.db.migrate import current_revision, head_revision
from sads.db.models import Event

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthOut)
def health(ctx: Ctx) -> HealthOut:
    checks = {
        "database": _check_database(ctx),
        "schema": _check_schema(ctx),
        "disk": _check_disk(ctx.settings),
    }
    for name, probe in ctx.services.get("health_probes", {}).items():
        ok, detail = probe()
        checks[name] = Check(ok=ok, detail=detail)
    overall = "ok" if all(c.ok for c in checks.values()) else "degraded"
    return HealthOut(status=overall, version=__version__, checks=checks, services=_services(ctx))


def _services(ctx: AppContext) -> dict[str, Check]:
    from sads.monitoring.metrics import provider_status, scheduler_status
    from sads.providers.config import load_providers

    services: dict[str, Check] = {}
    try:
        with ctx.session_factory() as s:
            sched = scheduler_status(s)
            services["scheduler"] = Check(ok=sched.ok, detail=sched.detail)
            try:
                ids = list(load_providers(ctx.settings.home).providers)
            except Exception as exc:  # report a broken providers.yaml, do not fail
                services["providers"] = Check(ok=False, detail=f"{type(exc).__name__}: {exc}")
                ids = []
            for pid, check in provider_status(s, ids).items():
                services[f"provider:{pid}"] = Check(ok=check.ok, detail=check.detail)
    except Exception as exc:  # health must report, never raise
        services["scheduler"] = Check(ok=False, detail=f"{type(exc).__name__}: {exc}")
    return services


@router.get("/events", response_model=list[EventOut])
def list_events(
    session: ReadSession,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    project_id: str | None = None,
    topic: str | None = None,
    latest: Annotated[
        bool, Query(description="Return the last `limit` events (still oldest first).")
    ] = False,
) -> list[EventOut]:
    order = Event.seq.desc() if latest else Event.seq
    stmt = select(Event).where(Event.seq > after).order_by(order).limit(limit)
    if project_id is not None:
        stmt = stmt.where(Event.project_id == project_id)
    if topic is not None:
        stmt = stmt.where(Event.topic == topic)
    rows = [EventOut.model_validate(e) for e in session.scalars(stmt)]
    return rows[::-1] if latest else rows


def _check_database(ctx: AppContext) -> Check:
    try:
        with ctx.engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # health must report, never raise
        return Check(ok=False, detail=f"{type(exc).__name__}: {exc}")
    return Check(ok=True, detail="reachable")


def _check_schema(ctx: AppContext) -> Check:
    try:
        current = current_revision(ctx.engine)
        head = head_revision(ctx.settings.effective_database_url)
    except Exception as exc:
        return Check(ok=False, detail=f"{type(exc).__name__}: {exc}")
    if current != head:
        return Check(
            ok=False, detail=f"schema at {current}, expected {head}; run 'sads db upgrade'"
        )
    return Check(ok=True, detail=f"at {current}")


def _check_disk(settings: Settings) -> Check:
    try:
        free = shutil.disk_usage(settings.home).free
    except OSError as exc:
        return Check(ok=False, detail=str(exc))
    return Check(ok=free >= settings.min_free_disk_bytes, detail=f"{free // 1_000_000} MB free")


@router.get(
    "/metrics/prometheus",
    tags=["monitoring"],
    response_class=PlainTextResponse,
    responses={200: {"content": {"text/plain": {}}}},
)
def prometheus(ctx: Ctx, session: ReadSession) -> PlainTextResponse:
    """SADS's figures in the Prometheus text format (for Prometheus and Grafana). Needs
    the API token, like every route: in ``prometheus.yml``, ``authorization:
    credentials_file``."""
    from sads.monitoring.prometheus import CONTENT_TYPE, collect, render

    return PlainTextResponse(render(collect(session, ctx.settings)), media_type=CONTENT_TYPE)


@router.get("/metrics/series", tags=["monitoring"])
def series(
    session: ReadSession,
    start: Annotated[datetime | None, Query(alias="from")] = None,
    end: Annotated[datetime | None, Query(alias="to")] = None,
    step: Annotated[int | None, Query(ge=60, le=86_400)] = None,
    group: Annotated[str, Query(pattern="^(outcome|role|provider|model|project)$")] = "outcome",
    project: str | None = None,
) -> dict[str, Any]:
    """Time series for the Charts page: one value per bucket from ``from`` to ``to``
    (default: the last 24 hours). ``step`` in seconds; by default about 100 buckets."""
    from sads.db.types import utcnow
    from sads.monitoring.series import compute

    end = _aware(end) if end else utcnow()
    start = _aware(start) if start else end - timedelta(hours=24)
    return compute(session, start=start, end=end, step=step, group=group, project=project)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
