"""Scheduler: leases work from the database and runs stage handlers.

A *stage handler* is registered for the state a task waits in:

* ``READY``: agent execution. On lease the task moves to ``RUNNING``.
* ``GATING``, ``REVIEW``, ``INTEGRATING``: idempotent stages. The task keeps its
  state while leased.

A handler returns a ``StageOutcome``: either the next state, or a failure. Failures
go through ``FAILED`` and then ``RETRY_WAIT`` (with exponential backoff) or
``NEEDS_HUMAN``.

The database is the only source of truth. Leases are renewed by a heartbeat. A lost
lease cancels the local handler. A dead owner's lease is reclaimed by ``recovery``.
Global and per-project concurrency limits are checked inside a ``BEGIN IMMEDIATE``
transaction, so several scheduler processes cannot oversubscribe.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import MissionStatus, ProjectStatus, TaskState
from sads.core.errors import (
    ConcurrentModificationError,
    GuardFailedError,
    IllegalTransitionError,
)
from sads.core.logging import get_logger
from sads.db.models import Mission, Project, SchedulerHeartbeat, Task, TaskDependency
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.knowledge.store import capture_lesson
from sads.orchestrator.control import scheduling_wish
from sads.orchestrator.missions import refresh_mission_status
from sads.orchestrator.recovery import recover
from sads.orchestrator.state_machine import TERMINAL, transition
from sads.orchestrator.workers import current_worker_id

S = TaskState
log = get_logger("application")


@dataclass(frozen=True)
class Lease:
    task_id: str
    owner: str
    stage: TaskState  # the waiting state the handler was registered for
    project_id: str
    timeout_s: int


@dataclass(frozen=True)
class StageOutcome:
    next_state: TaskState | None
    detail: str = ""
    # Provider outage or quota: retry later without consuming one of the task's attempts.
    retry_after_s: float | None = None

    @classmethod
    def ok(cls, next_state: TaskState, detail: str = "") -> StageOutcome:
        return cls(next_state, detail)

    @classmethod
    def fail(cls, detail: str) -> StageOutcome:
        return cls(None, detail)

    @classmethod
    def transient(cls, detail: str, retry_after_s: float) -> StageOutcome:
        return cls(None, detail, retry_after_s)


StageHandler = Callable[[Lease], Coroutine[Any, Any, StageOutcome]]
LEASABLE_STAGES = frozenset({S.READY, S.GATING, S.REVIEW, S.INTEGRATING})


@dataclass
class SchedulerConfig:
    max_concurrency: int = 2
    lease_seconds: float = 60.0
    heartbeat_seconds: float = 20.0
    tick_seconds: float = 1.0
    retry_base_seconds: float = 30.0
    retry_max_seconds: float = 1800.0


class Scheduler:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        handlers: Mapping[TaskState, StageHandler],
        config: SchedulerConfig | None = None,
        *,
        worker_id: str | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        unknown = set(handlers) - LEASABLE_STAGES
        if unknown:
            raise ValueError(f"handlers registered for non-leasable states: {unknown}")
        self.sf = session_factory
        self.handlers = dict(handlers)
        self.config = config or SchedulerConfig()
        self.worker_id = worker_id or str(current_worker_id())
        self.clock = clock
        self._running: dict[str, asyncio.Task[None]] = {}
        # What a person asked for (sads.orchestrator.control), read on every tick.
        self.paused = False
        self.limit = self.config.max_concurrency

    # --- public API ------------------------------------------------------------------

    @property
    def active(self) -> int:
        return len(self._running)

    async def run_forever(self, stop: asyncio.Event) -> None:
        log.info("scheduler started", extra={"worker": self.worker_id})
        while not stop.is_set():
            try:
                await self.tick()
            except Exception:  # keep scheduling; the error is logged with context
                log.exception("scheduler tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self.config.tick_seconds)
        log.info("scheduler stopping", extra={"active": self.active})

    async def tick(self) -> int:
        """One scheduling round. Returns the number of handlers started."""
        await asyncio.to_thread(self.maintenance)
        started = 0
        while not self.paused and self.active < self.limit:
            lease = await asyncio.to_thread(self.acquire)
            if lease is None:
                break
            self._running[lease.task_id] = asyncio.create_task(
                self._run(lease), name=f"sads-task-{lease.task_id}"
            )
            started += 1
        return started

    async def drain(self, timeout: float | None = None) -> None:
        """Wait for handlers already running (used by tests and graceful shutdown)."""
        if self._running:
            await asyncio.wait(list(self._running.values()), timeout=timeout)

    async def run_until_idle(self, max_rounds: int = 1000) -> None:
        """Tick until nothing is running and nothing can be started."""
        for _ in range(max_rounds):
            started = await self.tick()
            if self._running:
                await asyncio.wait(
                    list(self._running.values()), return_when=asyncio.FIRST_COMPLETED
                )
            elif not started:
                return
        raise RuntimeError("scheduler did not become idle")

    # --- database steps (run in worker threads) --------------------------------------

    def maintenance(self) -> None:
        with write_session(self.sf) as session:
            now = self.clock()
            wish = scheduling_wish(session)
            self.paused = wish.paused  # running work goes on; nothing new starts
            self.limit = wish.concurrency or self.config.max_concurrency
            self._beat(session, now)
            # Never reclaim what this process is still doing: after the machine slept, the
            # lease looks expired, but the heartbeat renews it on the next beat.
            recover(
                session,
                now=now,
                still_working=lambda t: t.lease_owner == self.worker_id and t.id in self._running,
            )
            self._wake_retries(session, now)
            self._promote(session)
            for mission in session.scalars(
                select(Mission).where(Mission.status == MissionStatus.RUNNING)
            ):
                refresh_mission_status(session, mission)
            session.commit()

    def _beat(self, session: Session, now: datetime) -> None:
        """Record that this scheduler is alive (read by ``/health``)."""
        beat = session.get(SchedulerHeartbeat, self.worker_id)
        if beat is None:
            parts = self.worker_id.split("|")  # host|pid|start|nonce
            host, pid = parts[0], parts[1] if len(parts) > 1 else ""
            beat = SchedulerHeartbeat(
                worker_id=self.worker_id,
                host=host[:100],
                pid=int(pid) if pid.isdigit() else 0,
                started_at=now,
            )
            session.add(beat)
        beat.seen_at = now
        beat.active = self.active

    def acquire(self) -> Lease | None:
        with write_session(self.sf) as session:
            now = self.clock()
            active = session.scalar(
                select(func.count())
                .select_from(Task)
                .where(Task.lease_owner.is_not(None), Task.lease_expires_at > now)
            )
            if self.paused or (active or 0) >= self.limit:
                return None
            per_project = dict(
                session.execute(
                    select(Task.project_id, func.count())
                    .where(Task.lease_owner.is_not(None), Task.lease_expires_at > now)
                    .group_by(Task.project_id)
                ).all()
            )
            stages = [s for s in self.handlers if s in LEASABLE_STAGES]
            candidates = session.scalars(
                select(Task)
                .join(Project, Project.id == Task.project_id)
                .outerjoin(Mission, Mission.id == Task.mission_id)
                .where(
                    Task.state.in_(stages),
                    Task.lease_owner.is_(None),
                    Project.status == ProjectStatus.ACTIVE,
                    (Task.mission_id.is_(None)) | (Mission.status == MissionStatus.RUNNING),
                )
                .order_by(Task.priority.desc(), Task.created_at, Task.id)
                .limit(100)
            ).all()
            limits: dict[str, int] = {}
            for task in candidates:
                if task.project_id not in limits:
                    project = session.get_one(Project, task.project_id)
                    limits[task.project_id] = int(project.config.get("max_parallel_tasks", 1))
                if per_project.get(task.project_id, 0) >= limits[task.project_id]:
                    continue
                stage = task.state
                task.lease_owner = self.worker_id
                task.lease_expires_at = now + timedelta(seconds=self.config.lease_seconds)
                if stage is S.READY:
                    transition(session, task, S.RUNNING, actor=self.worker_id, reason="leased")
                session.commit()
                return Lease(task.id, self.worker_id, stage, task.project_id, task.timeout_s)
            return None

    def renew(self, lease: Lease) -> bool:
        """Extend the lease. False if it was lost (cancelled, reclaimed, or taken over)."""
        with write_session(self.sf) as session:
            expires = self.clock() + timedelta(seconds=self.config.lease_seconds)
            result = session.execute(
                update(Task)
                .where(Task.id == lease.task_id, Task.lease_owner == lease.owner)
                .values(lease_expires_at=expires)
                .execution_options(synchronize_session=False)
            )
            session.commit()
            return bool(getattr(result, "rowcount", 0))

    def complete(self, lease: Lease, outcome: StageOutcome) -> None:
        with write_session(self.sf) as session:
            task = session.get(Task, lease.task_id)
            if task is None or task.lease_owner != lease.owner:
                log.warning("lease lost before completion", extra={"task_id": lease.task_id})
                return
            expected = S.RUNNING if lease.stage is S.READY else lease.stage
            task.lease_owner = None
            task.lease_expires_at = None
            if task.state is not expected:
                session.commit()  # someone else moved it (e.g. cancelled); drop our lease only
                return
            if outcome.next_state is None:
                self._fail(
                    session,
                    task,
                    outcome.detail,
                    actor=lease.owner,
                    retry_after_s=outcome.retry_after_s,
                )
            else:
                try:
                    transition(
                        session, task, outcome.next_state, actor=lease.owner, reason=outcome.detail
                    )
                    if (
                        task.state is S.DONE
                        and task.last_error
                        and not task.last_error.startswith("interrupted")
                    ):
                        # Succeeded after a real failure: keep what was learned.
                        capture_lesson(session, task, task.last_error)
                except (GuardFailedError, IllegalTransitionError) as exc:
                    # Guards run before any change, so the session is still clean.
                    self._fail(session, task, f"stage result refused: {exc}", actor=lease.owner)
            if task.mission_id:
                mission = session.get_one(Mission, task.mission_id)
                refresh_mission_status(session, mission)
            session.commit()

    # --- internals ------------------------------------------------------------------

    async def _run(self, lease: Lease) -> None:
        handler = self.handlers[lease.stage]
        work = asyncio.create_task(handler(lease))
        heartbeat = asyncio.create_task(self._heartbeat(lease, work))
        try:
            try:
                outcome = await asyncio.wait_for(asyncio.shield(work), timeout=lease.timeout_s)
            except TimeoutError:
                work.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await work
                outcome = StageOutcome.fail(f"timed out after {lease.timeout_s}s")
            except asyncio.CancelledError:
                if not work.cancelled():
                    # The scheduler itself is shutting down: stop the work, keep the lease.
                    # Recovery reclaims it (owner gone) at next start.
                    work.cancel()
                    raise
                outcome = StageOutcome.fail("lease lost; work abandoned")
            except Exception as exc:
                outcome = StageOutcome.fail(f"{type(exc).__name__}: {exc}")
            await asyncio.to_thread(self._complete_safely, lease, outcome)
        finally:
            heartbeat.cancel()
            self._running.pop(lease.task_id, None)

    def _complete_safely(self, lease: Lease, outcome: StageOutcome) -> None:
        for _ in range(3):
            try:
                self.complete(lease, outcome)
                return
            except ConcurrentModificationError:
                continue
            except Exception:
                log.exception("recording outcome failed", extra={"task_id": lease.task_id})
                return
        log.error(
            "could not record outcome; recovery will reclaim", extra={"task_id": lease.task_id}
        )

    async def _heartbeat(self, lease: Lease, work: asyncio.Task[StageOutcome]) -> None:
        while not work.done():
            await asyncio.sleep(self.config.heartbeat_seconds)
            if work.done():
                return
            if not await asyncio.to_thread(self.renew, lease):
                log.warning("lease lost; cancelling work", extra={"task_id": lease.task_id})
                work.cancel()
                return

    def _fail(
        self,
        session: Session,
        task: Task,
        detail: str,
        *,
        actor: str,
        retry_after_s: float | None = None,
    ) -> None:
        task.last_error = detail[:10_000]
        transition(session, task, S.FAILED, actor=actor, reason=detail[:500])
        if retry_after_s is not None:
            # Not the task's fault: give the attempt back and wait for the provider.
            task.attempt = max(task.attempt - 1, 0)
            task.retry_at = self.clock() + timedelta(seconds=retry_after_s)
            transition(
                session,
                task,
                S.RETRY_WAIT,
                actor=actor,
                reason=f"provider unavailable; retry in {retry_after_s:.0f}s",
            )
            return
        if task.attempt < task.max_attempts:
            delay = min(
                self.config.retry_base_seconds * 2 ** max(task.attempt - 1, 0),
                self.config.retry_max_seconds,
            )
            task.retry_at = self.clock() + timedelta(seconds=delay)
            transition(session, task, S.RETRY_WAIT, actor=actor, reason=f"retry in {delay:.0f}s")
        else:
            transition(session, task, S.NEEDS_HUMAN, actor=actor, reason="attempts exhausted")

    def _wake_retries(self, session: Session, now: datetime) -> None:
        for task in session.scalars(
            select(Task).where(Task.state == S.RETRY_WAIT, Task.retry_at <= now)
        ):
            task.retry_at = None
            transition(session, task, S.READY, actor=self.worker_id, reason="retry due")

    def _promote(self, session: Session) -> None:
        """PENDING/BLOCKED -> READY once dependencies are done; BLOCKED if one cannot finish."""
        waiting = session.scalars(
            select(Task)
            .outerjoin(Mission, Mission.id == Task.mission_id)
            .where(
                Task.state.in_([S.PENDING, S.BLOCKED]),
                (Task.mission_id.is_(None)) | (Mission.status == MissionStatus.RUNNING),
            )
        ).all()
        for task in waiting:
            dep_states = list(
                session.scalars(
                    select(Task.state)
                    .join(TaskDependency, TaskDependency.depends_on_id == Task.id)
                    .where(TaskDependency.task_id == task.id)
                )
            )
            if all(s is S.DONE for s in dep_states):
                try:
                    transition(
                        session, task, S.READY, actor=self.worker_id, reason="dependencies done"
                    )
                except GuardFailedError:
                    continue
            elif task.state is S.PENDING and any(
                s in TERMINAL or s is S.NEEDS_HUMAN for s in dep_states if s is not S.DONE
            ):
                transition(
                    session,
                    task,
                    S.BLOCKED,
                    actor=self.worker_id,
                    reason="a dependency cannot finish",
                )
