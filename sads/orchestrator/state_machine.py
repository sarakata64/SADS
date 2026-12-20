"""Task state machine: the only legal way to change ``Task.state``.

Each transition is validated against ``ALLOWED`` and its guards. It is applied to the
caller's session together with an ``Event``, and flushed with optimistic locking. The
caller owns the transaction and commits.
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy import exists, func, inspect, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from sads.core.enums import ApprovalKind, ApprovalStatus, GateStatus, TaskKind, TaskState
from sads.core.errors import ConcurrentModificationError, GuardFailedError, IllegalTransitionError
from sads.db.models import Approval, GateResult, Task, TaskDependency
from sads.orchestrator.events import record_event

S = TaskState

ALLOWED: Mapping[TaskState, frozenset[TaskState]] = {
    S.PENDING: frozenset({S.READY, S.BLOCKED, S.CANCELLED}),
    S.BLOCKED: frozenset({S.PENDING, S.READY, S.CANCELLED}),
    S.READY: frozenset({S.RUNNING, S.BLOCKED, S.CANCELLED}),
    S.RUNNING: frozenset({S.GATING, S.FAILED, S.INTERRUPTED, S.CANCELLED}),
    S.GATING: frozenset({S.REVIEW, S.FAILED, S.INTERRUPTED, S.CANCELLED}),
    S.REVIEW: frozenset({S.INTEGRATING, S.AWAITING_APPROVAL, S.FAILED, S.CANCELLED}),
    S.AWAITING_APPROVAL: frozenset({S.INTEGRATING, S.REVIEW, S.FAILED, S.NEEDS_HUMAN, S.CANCELLED}),
    S.INTEGRATING: frozenset({S.DONE, S.AWAITING_APPROVAL, S.FAILED, S.INTERRUPTED, S.CANCELLED}),
    S.INTERRUPTED: frozenset({S.RUNNING, S.RETRY_WAIT, S.NEEDS_HUMAN, S.CANCELLED}),
    S.FAILED: frozenset({S.RETRY_WAIT, S.NEEDS_HUMAN, S.CANCELLED}),
    S.RETRY_WAIT: frozenset({S.READY, S.CANCELLED}),
    S.NEEDS_HUMAN: frozenset({S.READY, S.CANCELLED}),
    S.DONE: frozenset(),
    S.CANCELLED: frozenset(),
}

TERMINAL: frozenset[TaskState] = frozenset(s for s, targets in ALLOWED.items() if not targets)

HUMAN_ACTOR_PREFIX = "user:"


def can_transition(frm: TaskState, to: TaskState) -> bool:
    return to in ALLOWED[frm]


def transition(
    session: Session, task: Task, to: TaskState, *, actor: str, reason: str = ""
) -> None:
    """Move ``task`` to ``to``. Raises before changing anything if the move is not legal."""
    if not inspect(task).persistent:
        raise IllegalTransitionError("a task must be flushed to the database before it moves")
    task_id = task.id  # read now: after a failed flush the session can no longer load it
    frm = task.state
    if not can_transition(frm, to):
        raise IllegalTransitionError(f"task {task.id}: {frm} -> {to} is not allowed")
    _check_guards(session, task, frm, to, actor)

    if frm is S.READY and to is S.RUNNING:
        task.attempt += 1
    elif frm is S.NEEDS_HUMAN and to is S.READY:
        task.attempt = 0  # a human explicitly grants a fresh set of attempts
    if to in TERMINAL:
        task.lease_owner = None
        task.lease_expires_at = None

    task._allow_state_change = True
    try:
        task.state = to
    finally:
        task._allow_state_change = False

    record_event(
        session,
        "task.state_changed",
        {
            "task_id": task.id,
            "from": frm.value,
            "to": to.value,
            "actor": actor,
            "reason": reason,
            "attempt": task.attempt,
        },
        project_id=task.project_id,
    )
    try:
        session.flush()
    except StaleDataError as exc:
        # The session is now unusable until the caller rolls it back.
        raise ConcurrentModificationError(
            f"task {task_id} was modified concurrently; roll back, reload and retry"
        ) from exc
    except OperationalError as exc:
        # SQLite: a read transaction whose snapshot predates another writer's commit cannot
        # be upgraded to a write (SQLITE_BUSY_SNAPSHOT surfaces as "database is locked").
        if "locked" not in str(exc.orig).lower():
            raise
        raise ConcurrentModificationError(
            f"task {task_id}: database busy or snapshot stale; roll back, reload and retry"
        ) from exc


# --- guards -------------------------------------------------------------------------


def _check_guards(session: Session, task: Task, frm: TaskState, to: TaskState, actor: str) -> None:
    if to is S.READY and frm in (S.PENDING, S.BLOCKED):
        open_deps = unfinished_dependencies(session, task.id)
        if open_deps:
            raise GuardFailedError(f"task {task.id} has unfinished dependencies: {open_deps}")

    if frm is S.FAILED and to is S.RETRY_WAIT and task.attempt >= task.max_attempts:
        raise GuardFailedError(
            f"task {task.id} used {task.attempt}/{task.max_attempts} attempts; "
            "only a human can grant more (via NEEDS_HUMAN)"
        )

    if frm is S.NEEDS_HUMAN and to is S.READY and not actor.startswith(HUMAN_ACTOR_PREFIX):
        raise GuardFailedError("only a human actor ('user:<name>') may re-queue a NEEDS_HUMAN task")

    if frm is S.AWAITING_APPROVAL and to is S.INTEGRATING and not _has_approval(session, task):
        raise GuardFailedError(f"task {task.id} has no approved merge approval")

    if to is S.DONE:
        missing = missing_gate_evidence(session, task)
        if missing:
            raise GuardFailedError(f"task {task.id} cannot be DONE: {missing}")


def unfinished_dependencies(session: Session, task_id: str) -> list[str]:
    stmt = (
        select(TaskDependency.depends_on_id)
        .join(Task, Task.id == TaskDependency.depends_on_id)
        .where(TaskDependency.task_id == task_id, Task.state != S.DONE)
        .order_by(TaskDependency.depends_on_id)
    )
    return list(session.scalars(stmt))


def missing_gate_evidence(session: Session, task: Task) -> list[str]:
    """Reasons why ``task`` lacks the verifiable evidence needed to finish.

    Code tasks need at least one mandatory gate. Each mandatory gate needs a *passed*
    result recorded at the task's exact head commit. Skipped gates never count.
    """
    if task.kind is TaskKind.ANALYSIS:
        return []
    if not task.required_gates:
        return ["code task declares no mandatory gates"]
    if not task.head_commit:
        return ["no head commit recorded"]
    passed = set(
        session.scalars(
            select(GateResult.gate)
            .where(
                GateResult.task_id == task.id,
                GateResult.commit_sha == task.head_commit,
                GateResult.status == GateStatus.PASSED,
            )
            .group_by(GateResult.gate)
            .having(func.count() > 0)
        )
    )
    return [
        f"gate '{gate}' has no passing result at {task.head_commit}"
        for gate in task.required_gates
        if gate not in passed
    ]


def _has_approval(session: Session, task: Task) -> bool:
    stmt = select(
        exists().where(
            Approval.task_id == task.id,
            Approval.kind == ApprovalKind.MERGE_PROTECTED,
            Approval.status == ApprovalStatus.APPROVED,
        )
    )
    return bool(session.scalar(stmt))
