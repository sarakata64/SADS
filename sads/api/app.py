"""FastAPI application factory.

``/livez`` is the only unauthenticated route and reveals nothing. Everything under
``/api/v1`` requires ``Authorization: Bearer <token>``. Domain errors are mapped to
HTTP status codes in one place.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import Engine

from sads import __version__
from sads.api.deps import AppContext, require_token
from sads.api.routes import agents, approvals, system, work
from sads.core.errors import (
    ConcurrentModificationError,
    ConfigurationError,
    DirectStateMutationError,
    GuardFailedError,
    IllegalTransitionError,
    NotFoundError,
    SADSError,
)
from sads.core.settings import Settings
from sads.db.session import create_db_engine, create_session_factory
from sads.orchestrator.events import EventBus
from sads.security.tokens import load_or_create_api_token

API_PREFIX = "/api/v1"

_STATUS: list[tuple[type[Exception], int]] = [
    (NotFoundError, 404),
    (GuardFailedError, 409),
    (IllegalTransitionError, 409),
    (ConcurrentModificationError, 409),
    (DirectStateMutationError, 500),
    (ConfigurationError, 400),
    (ValidationError, 422),
    (SADSError, 400),
]


def create_app(
    settings: Settings,
    *,
    engine: Engine | None = None,
    token: str | None = None,
    extra_routers: Iterable[APIRouter] = (),
    services: dict[str, Any] | None = None,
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
        services=dict(services or {}),
    )

    app = FastAPI(title="SADS API", version=__version__)
    app.state.ctx = ctx

    @app.get("/livez", include_in_schema=False)
    def livez() -> dict[str, str]:
        return {"status": "ok"}

    protected = [Depends(require_token)]
    for router in (
        system.router,
        work.router,
        agents.router,
        approvals.router,
        *extra_routers,
    ):
        app.include_router(router, prefix=API_PREFIX, dependencies=protected)

    for exc_type, code in _STATUS:
        app.add_exception_handler(exc_type, _handler(code))
    return app


def _handler(code: int) -> Any:
    async def handle(_request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, ValidationError):
            detail: Any = exc.errors(include_url=False, include_context=False)
        else:
            detail = str(exc)
        return JSONResponse(
            status_code=code, content={"detail": detail, "error": type(exc).__name__}
        )

    return handle
