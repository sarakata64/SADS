"""Crash recovery: reclaim work whose owner died or whose lease expired.

Rules:
* A ``RUNNING`` task (an agent was working) becomes ``INTERRUPTED``, then is retried
  if attempts remain or handed to a human otherwise. Phase 5 adds session resume.
* A task leased in an idempotent stage (``GATING``, ``REVIEW``, ``INTEGRATING``) keeps
  its state; only the lease is released so the stage runs again.
* ``Run`` rows still marked running for reclaimed tasks are closed as interrupted.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import RunOutcome, TaskState
from sads.db.models import Run, Task
from sads.db.types import utcnow
from sads.orchestrator.events import record_event
from sads.orchestrator.state_machine import transition
from sads.orchestrator.workers import is_known_dead

RECOVERY_ACTOR = "sads:recovery"


@dataclass
class RecoveryReport:
    interrupted: list[str] = field(default_factory=list)
    released: list[str] = field(default_factory=list)
    runs_closed: list[str] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return bool(self.interrupted or self.released or self.runs_closed)


def recover(
    session: Session,
    *,
    now: datetime | None = None,
    owner_is_dead: Callable[[str], bool] = is_known_dead,
) -> RecoveryReport:
    now = now or utcnow()
    report = RecoveryReport()
    leased = session.scalars(select(Task).where(Task.lease_owner.is_not(None))).all()
    for task in leased:
        owner = task.lease_owner or ""
        expired = task.lease_expires_at is not None and task.lease_expires_at <= now
        dead = owner_is_dead(owner)
        if not (expired or dead):
            continue
        why = "lease owner process is gone" if dead else "lease expired"
        task.lease_owner = None
        task.lease_expires_at = None
        if task.state is TaskState.RUNNING:
            transition(session, task, TaskState.INTERRUPTED, actor=RECOVERY_ACTOR, reason=why)
            task.last_error = f"interrupted: {why}"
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
    session.flush()
    return report
