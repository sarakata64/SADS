"""FastAPI application factory.

``/livez`` reveals nothing and needs no token. ``/api/v1/auth/exchange`` takes a
one-time login code instead of the token, and ``/preview/...`` takes a signed, expiring
mission capability. Everything else under ``/api/v1`` requires
``Authorization: Bearer <token>``. Domain errors are mapped to HTTP status codes in one
place.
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
from sads.api.routes import (
    agents,
    approvals,
    auth,
    control,
    knowledge,
    notify,
    observe,
    preview,
    queue,
    system,
    work,
)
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
        control.router,
        notify.router,
        approvals.router,
        observe.router,
        knowledge.router,
        preview.router,
        queue.router,
        *extra_routers,
    ):
        app.include_router(router, prefix=API_PREFIX, dependencies=protected)
    app.include_router(observe.ws_router, prefix=API_PREFIX)  # authenticates in-band
    app.include_router(auth.router, prefix=API_PREFIX)  # the one-time code is the credential
    app.include_router(preview.public_router)  # the signed, expiring link is the credential

    for exc_type, code in _STATUS:
        app.add_exception_handler(exc_type, _handler(code))
    _mount_dashboard(app, settings)
    return app


# The dashboard needs nothing from other origins. ``connect-src 'self'`` covers the API
# and the WebSocket on the same host and port.
DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


def _mount_dashboard(app: FastAPI, settings: Settings) -> None:
    """Serve the built dashboard at ``/`` when it exists. It is a static app that talks
    to the API with the bearer token the user pastes; the files themselves are public."""
    dist = settings.effective_dashboard_dir
    if not (dist / "index.html").is_file():
        return
    from starlette.staticfiles import StaticFiles

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        if not request.url.path.startswith(API_PREFIX):
            response.headers.setdefault("Content-Security-Policy", DASHBOARD_CSP)
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", "no-referrer")
        return response

    app.mount("/", StaticFiles(directory=dist, html=True), name="dashboard")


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
