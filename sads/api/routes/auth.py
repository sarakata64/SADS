"""Exchange a one-time login code for the API token (see ``sads.security.login_codes``).

This route is mounted without the bearer dependency: the code is the credential. A code
is 256 random bits, lives 60 seconds and works once, so guessing one is not practical.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status

from sads.api.deps import Ctx
from sads.api.schemas import LoginExchangeIn, LoginExchangeOut
from sads.security.login_codes import consume_login_code

router = APIRouter(tags=["auth"])


@router.post("/auth/exchange", response_model=LoginExchangeOut)
def exchange(body: LoginExchangeIn, ctx: Ctx, response: Response) -> LoginExchangeOut:
    if not consume_login_code(ctx.settings, body.code):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="this login link is invalid, expired or already used",
        )
    response.headers["Cache-Control"] = "no-store"
    return LoginExchangeOut(token=ctx.token)
