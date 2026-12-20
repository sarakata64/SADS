"""FastAPI application factory.

``/livez`` is the only unauthenticated route and reveals nothing. Everything under
``/api/v1`` requires ``Authorization: Bearer <token>``.
"""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker

from sads import __version__
from sads.core.settings import Settings
from sads.db.migrate import current_revision, head_revision
from sads.db.models import Event
from sads.db.session import create_db_engine, create_session_factory
from sads.orchestrator.events import EventBus
from sads.security.tokens import load_or_create_api_token, tokens_match


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    bus: EventBus
    token: str


def create_app(
    settings: Settings, *, engine: Engine | None = None, token: str | None = None
) -> FastAPI:
    engine = engine or create_db_engine(settings.effective_database_url)
    factory = create_session_factory(engine)
    bus = EventBus()
    bus.install(factory)
    ctx = AppContext(
        settings=settings,
        engine=engine,
        session_factory=factory,
        bus=bus,
        token=token or load_or_create_api_token(settings),
    )

    app = FastAPI(title="SADS API", version=__version__)
    app.state.ctx = ctx

    @app.get("/livez", include_in_schema=False)
    def livez() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(_api_router())
    return app


# --- dependencies ------------------------------------------------------------------

_bearer = HTTPBearer(auto_error=False)


def get_ctx(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx


def require_token(
    ctx: Annotated[AppContext, Depends(get_ctx)],
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    if (
        creds is None
        or creds.scheme.lower() != "bearer"
        or not tokens_match(creds.credentials, ctx.token)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing or invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


def get_session(ctx: Annotated[AppContext, Depends(get_ctx)]) -> Iterator[Session]:
    with ctx.session_factory() as session:
        yield session


# --- schemas -----------------------------------------------------------------------


class Check(BaseModel):
    ok: bool
    detail: str


class HealthOut(BaseModel):
    status: str
    version: str
    checks: dict[str, Check]


class EventOut(BaseModel):
    seq: int
    ts: datetime
    topic: str
    project_id: str | None
    payload: dict[str, Any]


# --- routes ------------------------------------------------------------------------


def _api_router() -> APIRouter:
    router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])

    @router.get("/health", response_model=HealthOut)
    def health(ctx: Annotated[AppContext, Depends(get_ctx)]) -> HealthOut:
        checks = {
            "database": _check_database(ctx),
            "schema": _check_schema(ctx),
            "disk": _check_disk(ctx.settings),
        }
        overall = "ok" if all(c.ok for c in checks.values()) else "degraded"
        return HealthOut(status=overall, version=__version__, checks=checks)

    @router.get("/events", response_model=list[EventOut])
    def list_events(
        session: Annotated[Session, Depends(get_session)],
        after: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=1000)] = 100,
        project_id: str | None = None,
    ) -> list[EventOut]:
        stmt = select(Event).where(Event.seq > after).order_by(Event.seq).limit(limit)
        if project_id is not None:
            stmt = stmt.where(Event.project_id == project_id)
        return [
            EventOut(seq=e.seq, ts=e.ts, topic=e.topic, project_id=e.project_id, payload=e.payload)
            for e in session.scalars(stmt)
        ]

    return router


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
    ok = free >= settings.min_free_disk_bytes
    return Check(ok=ok, detail=f"{free // 1_000_000} MB free")
