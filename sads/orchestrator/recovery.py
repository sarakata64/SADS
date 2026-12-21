"""Crash recovery: reclaim work whose owner died or whose lease expired.

Rules:
* A ``RUNNING`` task (an agent was working) becomes ``INTERRUPTED``, then is retried.
  An interruption (a restart, a crash, the machine asleep) is not the task's fault, so
  it gives the attempt back, up to ``FREE_INTERRUPTIONS`` times per task; past that the
  attempt counts, so a task that brings its scheduler down cannot loop forever. The
  next dispatch resumes the interrupted session when the runtime supports it.
* Work this very process is still doing is never reclaimed, even when its lease
  expired while the machine was asleep: its heartbeat renews the lease on wake-up.
* An agent process that outlived its scheduler is stopped, but only if its pid *and*
  start time match the ones SADS recorded when it started it.
* A task leased in an idempotent stage (``GATING``, ``REVIEW``, ``INTEGRATING``) keeps
  its state; only the lease is released so the stage runs again.
* ``Run`` rows still marked running for reclaimed tasks are closed as interrupted.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import psutil
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sads.core.enums import RunOutcome, TaskState
from sads.db.models import Run, Task
from sads.db.types import utcnow
from sads.execution.process import kill_tree
from sads.orchestrator.events import record_event
from sads.orchestrator.state_machine import transition
from sads.orchestrator.workers import is_known_dead

RECOVERY_ACTOR = "sads:recovery"
FREE_INTERRUPTIONS = 3


@dataclass
class RecoveryReport:
    interrupted: list[str] = field(default_factory=list)
    released: list[str] = field(default_factory=list)
    runs_closed: list[str] = field(default_factory=list)
    orphans_stopped: list[int] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.interrupted or self.released or self.runs_closed)


def recover(
    session: Session,
    *,
    now: datetime | None = None,
    owner_is_dead: Callable[[str], bool] = is_known_dead,
    still_working: Callable[[Task], bool] = lambda _task: False,
) -> RecoveryReport:
    now = now or utcnow()
    report = RecoveryReport()
    leased = session.scalars(select(Task).where(Task.lease_owner.is_not(None))).all()
    for task in leased:
        owner = task.lease_owner or ""
        expired = task.lease_expires_at is not None and task.lease_expires_at <= now
        dead = owner_is_dead(owner)
        if not (expired or dead) or (not dead and still_working(task)):
            continue
        why = "lease owner process is gone" if dead else "lease expired"
        task.lease_owner = None
        task.lease_expires_at = None
        if task.state is TaskState.RUNNING:
            transition(session, task, TaskState.INTERRUPTED, actor=RECOVERY_ACTOR, reason=why)
            task.last_error = f"interrupted: {why}"
            earlier = session.scalar(
                select(func.count())
                .select_from(Run)
                .where(Run.task_id == task.id, Run.outcome == RunOutcome.INTERRUPTED)
            )
            if (earlier or 0) < FREE_INTERRUPTIONS:
                task.attempt = max(task.attempt - 1, 0)  # not the task's fault
            if task.attempt < task.max_attempts:
                task.retry_at = now
                transition(session, task, TaskState.RETRY_WAIT, actor=RECOVERY_ACTOR, reason=why)
            else:
                transition(session, task, TaskState.NEEDS_HUMAN, actor=RECOVERY_ACTOR, reason=why)
            report.interrupted.append(task.id)
        else:
            report.released.append(task.id)
            record_event(
                session,
                "task.lease_released",
                {"task_id": task.id, "state": task.state.value, "reason": why},
                project_id=task.project_id,
            )
        for run in session.scalars(
            select(Run).where(Run.task_id == task.id, Run.outcome == RunOutcome.RUNNING)
        ):
            run.outcome = RunOutcome.INTERRUPTED
            run.ended_at = now
            report.runs_closed.append(run.id)
            if run.pid and run.pid_create_time and stop_orphan(run.pid, run.pid_create_time):
                report.orphans_stopped.append(run.pid)
    session.flush()
    return report


def stop_orphan(pid: int, create_time: float) -> bool:
    """Kill the process tree of an agent SADS started, if it is still running.

    The start time must match what was recorded at launch: a reused pid belongs to an
    unrelated process and is never touched.
    """
    try:
        proc = psutil.Process(pid)
        if abs(proc.create_time() - create_time) > 1.0:
            return False
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False
    kill_tree(pid)
    return True
