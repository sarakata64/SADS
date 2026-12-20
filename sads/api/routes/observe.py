"""Read-only observation endpoints for the dashboard: runs and transcripts, gate
evidence and logs, the audit log, costs, approval previews, and a live event stream.

Files are served only from inside ``SADS_HOME`` (transcripts and logs), whatever path a
row holds, so a tampered row cannot make the API read arbitrary files.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select

from sads.api.deps import AppContext, Ctx, ReadSession
from sads.api.schemas import (
    ApprovalPreviewOut,
    AuditEventOut,
    CostRowOut,
    CostsOut,
    EventOut,
    GateResultOut,
    RunOut,
    TranscriptOut,
)
from sads.core.enums import ApprovalKind, AuditDecision
from sads.core.errors import NotFoundError
from sads.db.models import Approval, AuditEvent, Event, GateResult, Mission, Project, Run
from sads.db.types import utcnow
from sads.security.tokens import tokens_match
from sads.vcs.git import run_git

router = APIRouter()
ws_router = APIRouter()  # mounted without the bearer dependency: it authenticates itself

MAX_TEXT = 200_000
MAX_DIFF = 300_000
WS_AUTH_TIMEOUT_S = 5.0
WS_POLL_S = 0.5


def _inside_home(ctx: AppContext, raw: str | None) -> Path:
    if not raw:
        raise NotFoundError("no file recorded")
    path = Path(raw).resolve()
    if not path.is_relative_to(ctx.settings.home.resolve()) or not path.is_file():
        raise NotFoundError("file not available")
    return path


def _tail(path: Path, limit: int) -> tuple[str, bool]:
    size = path.stat().st_size
    with path.open("rb") as fh:
        if size > limit:
            fh.seek(size - limit)
        data = fh.read()
    return data.decode("utf-8", errors="replace"), size > limit


# --- runs ---------------------------------------------------------------------------


@router.get("/runs", response_model=list[RunOut], tags=["runs"])
def list_runs(
    session: ReadSession,
    task_id: str | None = None,
    mission_id: str | None = None,
    project_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[RunOut]:
    stmt = select(Run).order_by(Run.started_at.desc()).limit(limit)
    if task_id:
        stmt = stmt.where(Run.task_id == task_id)
    if mission_id:
        stmt = stmt.where(Run.mission_id == mission_id)
    if project_id:
        stmt = stmt.where(Run.project_id == project_id)
    return [RunOut.model_validate(r) for r in session.scalars(stmt)]


@router.get("/runs/{run_id}", response_model=RunOut, tags=["runs"])
def show_run(run_id: str, session: ReadSession) -> RunOut:
    run = session.get(Run, run_id)
    if run is None:
        raise NotFoundError(f"no run '{run_id}'")
    return RunOut.model_validate(run)


@router.get("/runs/{run_id}/transcript", response_model=TranscriptOut, tags=["runs"])
def run_transcript(
    run_id: str,
    ctx: Ctx,
    session: ReadSession,
    limit: Annotated[int, Query(ge=1, le=MAX_TEXT)] = 100_000,
) -> TranscriptOut:
    run = session.get(Run, run_id)
    if run is None:
        raise NotFoundError(f"no run '{run_id}'")
    path = _inside_home(ctx, run.transcript_path)
    text, truncated = _tail(path, limit)
    lines = text.splitlines()
    if truncated and lines:
        lines = lines[1:]  # the first line is probably cut
    entries: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            value = {"type": "raw", "text": line[:2000]}
        entries.append(value if isinstance(value, dict) else {"type": "raw", "value": value})
    return TranscriptOut(run_id=run_id, truncated=truncated, entries=entries)


# --- gates --------------------------------------------------------------------------


@router.get("/gates", response_model=list[GateResultOut], tags=["quality"])
def list_gates(
    session: ReadSession,
    task_id: str | None = None,
    mission_id: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[GateResultOut]:
    stmt = select(GateResult).order_by(GateResult.created_at.desc()).limit(limit)
    if task_id:
        stmt = stmt.where(GateResult.task_id == task_id)
    if mission_id:
        stmt = stmt.where(GateResult.mission_id == mission_id)
    return [GateResultOut.model_validate(g) for g in session.scalars(stmt)]


@router.get("/gates/{gate_id}/log", response_model=TranscriptOut, tags=["quality"])
def gate_log(gate_id: str, ctx: Ctx, session: ReadSession) -> TranscriptOut:
    gate = session.get(GateResult, gate_id)
    if gate is None:
        raise NotFoundError(f"no gate result '{gate_id}'")
    text, truncated = _tail(_inside_home(ctx, gate.log_path), MAX_TEXT)
    return TranscriptOut(run_id=gate_id, truncated=truncated, entries=[{"text": text}])


# --- audit --------------------------------------------------------------------------


@router.get("/audit", response_model=list[AuditEventOut], tags=["audit"])
def list_audit(
    session: ReadSession,
    decision: AuditDecision | None = None,
    project_id: str | None = None,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[AuditEventOut]:
    stmt = select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(limit)
    if decision is not None:
        stmt = stmt.where(AuditEvent.decision == decision)
    if project_id:
        stmt = stmt.where(AuditEvent.project_id == project_id)
    if before is not None:
        stmt = stmt.where(AuditEvent.seq < before)
    return [AuditEventOut.model_validate(a) for a in session.scalars(stmt)]


# --- costs --------------------------------------------------------------------------


@router.get("/costs", response_model=CostsOut, tags=["costs"])
def costs(session: ReadSession, days: Annotated[int, Query(ge=1, le=365)] = 30) -> CostsOut:
    since = utcnow() - timedelta(days=days)
    day = func.date(Run.started_at)
    stmt = (
        select(
            day.label("day"),
            Run.provider_id,
            Run.model,
            func.count(Run.id),
            func.coalesce(func.sum(Run.tokens_in), 0),
            func.coalesce(func.sum(Run.tokens_out), 0),
            func.coalesce(func.sum(Run.cost_estimate), 0.0),
            func.max(Run.cost_is_estimate),
        )
        .where(Run.started_at >= since)
        .group_by(day, Run.provider_id, Run.model)
        .order_by(day)
    )
    rows = [
        CostRowOut(
            day=str(d),
            provider_id=p,
            model=m,
            runs=int(n),
            tokens_in=int(ti),
            tokens_out=int(to),
            cost_usd=round(float(c), 6),
            estimated=bool(e),
        )
        for d, p, m, n, ti, to, c, e in session.execute(stmt)
    ]
    return CostsOut(
        since=since.astimezone(UTC).date().isoformat(),
        total_usd=round(sum(r.cost_usd for r in rows), 6),
        rows=rows,
    )


# --- approval preview ---------------------------------------------------------------


@router.get(
    "/approvals/{approval_id}/preview", response_model=ApprovalPreviewOut, tags=["approvals"]
)
def approval_preview(approval_id: str, session: ReadSession) -> ApprovalPreviewOut:
    """What approving would do: the diff a delivery would apply, or the exact command."""
    approval = session.get(Approval, approval_id)
    if approval is None:
        raise NotFoundError(f"no approval '{approval_id}'")
    if approval.kind is not ApprovalKind.MERGE_PROTECTED or not approval.mission_id:
        command = approval.payload.get("command")
        return ApprovalPreviewOut(
            approval_id=approval.id,
            kind=approval.kind.value,
            command=command,
            payload=approval.payload,
        )
    mission = session.get_one(Mission, approval.mission_id)
    project = session.get_one(Project, mission.project_id)
    repo = Path(project.repo_path)
    commit = str(approval.payload.get("commit", ""))
    target = str(approval.payload.get("target", project.default_branch))
    base = run_git(repo, "merge-base", target, commit, check=False).stdout.strip() or target
    stat = run_git(repo, "diff", "--stat", f"{base}..{commit}", check=False).stdout
    diff = run_git(repo, "diff", f"{base}..{commit}", check=False).stdout
    return ApprovalPreviewOut(
        approval_id=approval.id,
        kind=approval.kind.value,
        payload=approval.payload,
        stat=stat[:20_000],
        diff=diff[:MAX_DIFF],
        diff_truncated=len(diff) > MAX_DIFF,
    )


# --- live events --------------------------------------------------------------------


@ws_router.websocket("/ws")
async def events_socket(websocket: WebSocket) -> None:
    """Live events. The client's first message must be ``{"token": "...", "after": seq}``.

    The token travels in a message, never in the URL, so it does not end up in access
    logs. Events are read from the database, so commits made by other processes (the
    scheduler runs separately) are streamed too, and a reconnecting client resumes from
    the last ``seq`` it saw.
    """
    ctx: AppContext = websocket.app.state.ctx
    await websocket.accept()
    try:
        hello = await asyncio.wait_for(websocket.receive_json(), WS_AUTH_TIMEOUT_S)
    except (TimeoutError, WebSocketDisconnect, ValueError):
        with contextlib.suppress(RuntimeError):
            await websocket.close(code=4401)
        return
    token = hello.get("token") if isinstance(hello, dict) else None
    if not isinstance(token, str) or not tokens_match(token, ctx.token):
        await websocket.close(code=4401)
        return
    after = hello.get("after")
    last = after if isinstance(after, int) and after >= 0 else _latest_seq(ctx)
    await websocket.send_json({"type": "ready", "after": last})

    async def pump() -> None:
        nonlocal last
        while True:
            rows = await asyncio.to_thread(_events_after, ctx, last)
            for row in rows:
                await websocket.send_json({"type": "event", **row})
                last = int(row["seq"])
            if not rows:
                await asyncio.sleep(WS_POLL_S)

    async def drain() -> None:
        while True:  # the client sends nothing else; this notices the disconnect
            await websocket.receive_text()

    tasks = [asyncio.create_task(pump()), asyncio.create_task(drain())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _latest_seq(ctx: AppContext) -> int:
    with ctx.session_factory() as s:
        return int(s.scalar(select(func.coalesce(func.max(Event.seq), 0))) or 0)


def _events_after(ctx: AppContext, after: int) -> list[dict[str, Any]]:
    with ctx.session_factory() as s:
        rows = s.scalars(select(Event).where(Event.seq > after).order_by(Event.seq).limit(200))
        return [EventOut.model_validate(r).model_dump(mode="json") for r in rows]
