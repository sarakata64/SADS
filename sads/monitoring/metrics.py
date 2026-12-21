"""Operational metrics, computed from the database on request (no separate store).

Every figure is derived from recorded facts: runs, gate results, tasks and scheduler
heartbeats. Durations count finished runs only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from sads.core.enums import GateStatus, RunOutcome, TaskState
from sads.db.models import GateResult, ProviderVerification, Run, SchedulerHeartbeat, Task
from sads.db.types import utcnow
from sads.orchestrator.control import scheduling_wish
from sads.orchestrator.provider_pause import current_pause

# A scheduler writes a heartbeat on every maintenance round (about once a second).
SCHEDULER_STALE_AFTER = timedelta(seconds=60)
QUEUED_STATES = (TaskState.PENDING, TaskState.READY, TaskState.RETRY_WAIT)


@dataclass
class RunStats:
    role: str
    provider_id: str
    model: str
    runs: int
    succeeded: int
    failed: int
    avg_duration_s: float | None

    @property
    def success_rate(self) -> float | None:
        finished = self.succeeded + self.failed
        return round(self.succeeded / finished, 4) if finished else None


@dataclass
class GateStats:
    gate: str
    runs: int
    passed: int
    failed: int
    skipped: int

    @property
    def pass_rate(self) -> float | None:
        return round(self.passed / self.runs, 4) if self.runs else None


@dataclass
class Metrics:
    since: datetime
    runs: list[RunStats] = field(default_factory=list)
    gates: list[GateStats] = field(default_factory=list)
    queue: dict[str, int] = field(default_factory=dict)
    tasks_by_state: dict[str, int] = field(default_factory=dict)


def compute(session: Session, *, days: int = 7, now: datetime | None = None) -> Metrics:
    now = now or utcnow()
    since = now - timedelta(days=days)
    finished = Run.ended_at.is_not(None)
    duration = (func.julianday(Run.ended_at) - func.julianday(Run.started_at)) * 86_400.0
    run_rows = session.execute(
        select(
            Run.role,
            Run.provider_id,
            Run.model,
            func.count(Run.id),
            func.sum(case((Run.outcome == RunOutcome.SUCCEEDED, 1), else_=0)),
            func.sum(
                case((Run.outcome.in_([RunOutcome.FAILED, RunOutcome.TIMED_OUT]), 1), else_=0)
            ),
            func.avg(case((finished, duration), else_=None)),
        )
        .where(Run.started_at >= since)
        .group_by(Run.role, Run.provider_id, Run.model)
        .order_by(Run.role, Run.provider_id, Run.model)
    ).all()
    gate_rows = session.execute(
        select(
            GateResult.gate,
            func.count(GateResult.id),
            func.sum(case((GateResult.status == GateStatus.PASSED, 1), else_=0)),
            func.sum(case((GateResult.status == GateStatus.FAILED, 1), else_=0)),
            func.sum(case((GateResult.status == GateStatus.SKIPPED, 1), else_=0)),
        )
        .where(GateResult.created_at >= since)
        .group_by(GateResult.gate)
        .order_by(GateResult.gate)
    ).all()
    by_state = {
        str(state.value if isinstance(state, TaskState) else state): int(n)
        for state, n in session.execute(
            select(Task.state, func.count(Task.id)).group_by(Task.state)
        )
    }
    return Metrics(
        since=since,
        runs=[
            RunStats(
                role,
                provider,
                model,
                int(n),
                int(ok or 0),
                int(bad or 0),
                round(float(avg), 3) if avg is not None else None,
            )
            for role, provider, model, n, ok, bad, avg in run_rows
        ],
        gates=[
            GateStats(gate, int(n), int(p or 0), int(f or 0), int(s or 0))
            for gate, n, p, f, s in gate_rows
        ],
        queue={s.value: by_state.get(s.value, 0) for s in QUEUED_STATES},
        tasks_by_state=by_state,
    )


@dataclass
class ServiceCheck:
    ok: bool
    detail: str


def scheduler_status(session: Session, *, now: datetime | None = None) -> ServiceCheck:
    now = now or utcnow()
    latest = session.scalar(
        select(SchedulerHeartbeat).order_by(SchedulerHeartbeat.seen_at.desc()).limit(1)
    )
    if latest is None:
        return ServiceCheck(False, "no scheduler has run yet; start one with 'sads run'")
    age = (now - latest.seen_at).total_seconds()
    if age > SCHEDULER_STALE_AFTER.total_seconds():
        return ServiceCheck(
            False, f"no scheduler seen for {int(age)} s (last: pid {latest.pid}); run 'sads run'"
        )
    alive = session.scalar(
        select(func.count()).where(SchedulerHeartbeat.seen_at >= now - SCHEDULER_STALE_AFTER)
    )
    detail = f"{alive} running; {latest.active} tasks in progress on the latest"
    wish = scheduling_wish(session)
    if wish.paused:
        detail = f"PAUSED by {wish.paused_by}: no new task starts; {detail}"
    return ServiceCheck(True, detail)


def provider_status(
    session: Session, provider_ids: list[str], *, now: datetime | None = None
) -> dict[str, ServiceCheck]:
    """Per provider: its latest live verification, and its runs over the last hour."""
    now = now or utcnow()
    out: dict[str, ServiceCheck] = {}
    for pid in provider_ids:
        verification = session.scalar(
            select(ProviderVerification)
            .where(ProviderVerification.provider_id == pid)
            .order_by(ProviderVerification.created_at.desc())
            .limit(1)
        )
        recent = session.execute(
            select(Run.outcome, func.count(Run.id))
            .where(Run.provider_id == pid, Run.started_at >= now - timedelta(hours=1))
            .group_by(Run.outcome)
        ).all()
        counts = {str(o.value if isinstance(o, RunOutcome) else o): int(n) for o, n in recent}
        failed = counts.get("failed", 0) + counts.get("timed_out", 0)
        succeeded = counts.get("succeeded", 0)
        verified = (
            "never verified"
            if verification is None
            else ("last live test passed" if verification.ok else "last live test FAILED")
        )
        ok = (verification is None or verification.ok) and not (failed and not succeeded)
        detail = f"{verified}; last hour: {succeeded} succeeded, {failed} failed runs"
        pause = current_pause(session, pid, now)
        if pause is not None:
            ok = False
            detail = (
                f"paused: {pause.describe()}; tasks wait for it; "
                f"'sads provider resume {pid}' ends the pause now; {detail}"
            )
        out[pid] = ServiceCheck(ok, detail)
    return out
