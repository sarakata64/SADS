"""Shared API dependencies: context, authentication, sessions."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from sads.core.settings import Settings
from sads.db.session import write_session
from sads.orchestrator.events import EventBus
from sads.security.tokens import tokens_match


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    session_factory: sessionmaker[Session]
    bus: EventBus
    token: str
    services: dict[str, Any] = field(default_factory=dict)  # optional subsystems (providers...)


_bearer = HTTPBearer(auto_error=False)


def get_ctx(request: Request) -> AppContext:
    ctx: AppContext = request.app.state.ctx
    return ctx


Ctx = Annotated[AppContext, Depends(get_ctx)]


def require_token(
    ctx: Ctx,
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


def read_session(ctx: Ctx) -> Iterator[Session]:
    with ctx.session_factory() as session:
        yield session


def write_tx(ctx: Ctx) -> Iterator[Session]:
    """A write transaction. Endpoints call ``session.commit()`` themselves before
    returning, so a failed commit is reported to the client. Anything uncommitted is
    rolled back when the session closes."""
    with write_session(ctx.session_factory) as session:
        yield session


ReadSession = Annotated[Session, Depends(read_session)]
WriteSession = Annotated[Session, Depends(write_tx)]
