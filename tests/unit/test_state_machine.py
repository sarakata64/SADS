from __future__ import annotations

import itertools
from collections import deque

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import (
    ApprovalKind,
    ApprovalStatus,
    GateStatus,
    TaskKind,
    TaskState,
)
from sads.core.errors import (
    ConcurrentModificationError,
    GuardFailedError,
    IllegalTransitionError,
)
from sads.db.models import Approval, Event, GateResult, Project, Task, TaskDependency
from sads.db.types import utcnow
from sads.orchestrator.state_machine import (
    ALLOWED,
    TERMINAL,
    missing_gate_evidence,
    transition,
)
from tests.conftest import make_task

S = TaskState
HUMAN = "user:tester"


def _satisfied_task(session: Session, project: Project, state: TaskState) -> Task:
    """A task in ``state`` whose every guard is satisfied."""
    task = make_task(
        session, project, state=state, required_gates=["unit"], head_commit="c0ffee", attempt=0
    )
    session.add(
        GateResult(task_id=task.id, gate="unit", status=GateStatus.PASSED, commit_sha="c0ffee")
    )
    session.add(
        Approval(
            project_id=project.id,
            task_id=task.id,
            kind=ApprovalKind.MERGE_PROTECTED,
            status=ApprovalStatus.APPROVED,
            requested_by="sads",
        )
    )
    session.flush()
    return task


@pytest.mark.parametrize(("frm", "to"), list(itertools.product(S, S)), ids=lambda s: s.value)
def test_transition_table_is_exhaustively_enforced(
    session: Session, project: Project, frm: TaskState, to: TaskState
) -> None:
    task = _satisfied_task(session, project, frm)
    if to in ALLOWED[frm]:
        transition(session, task, to, actor=HUMAN)
        assert task.state is to
    else:
        with pytest.raises(IllegalTransitionError):
            transition(session, task, to, actor=HUMAN)
        assert task.state is frm


def test_terminal_states() -> None:
    assert frozenset({S.DONE, S.CANCELLED}) == TERMINAL


def _reachable(start: TaskState) -> set[TaskState]:
    seen, queue = {start}, deque([start])
    while queue:
        for nxt in ALLOWED[queue.popleft()]:
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)
    return seen


def test_every_state_reachable_from_pending() -> None:
    assert _reachable(S.PENDING) == set(S)


@pytest.mark.parametrize("state", [s for s in S if s not in {S.DONE, S.CANCELLED}])
def test_no_dead_ends(state: TaskState) -> None:
    assert _reachable(state) & TERMINAL, f"{state} cannot reach a terminal state"
    assert S.CANCELLED in ALLOWED[state], f"{state} cannot be cancelled"


# --- guards -------------------------------------------------------------------------


def test_ready_requires_dependencies_done(session: Session, project: Project) -> None:
    dep = make_task(session, project, kind=TaskKind.ANALYSIS)
    task = make_task(session, project)
    session.add(TaskDependency(task_id=task.id, depends_on_id=dep.id))
    session.flush()

    with pytest.raises(GuardFailedError, match="unfinished dependencies"):
        transition(session, task, S.READY, actor="sads")

    for step in (S.READY, S.RUNNING, S.GATING, S.REVIEW, S.INTEGRATING, S.DONE):
        transition(session, dep, step, actor="sads")
    transition(session, task, S.READY, actor="sads")
    assert task.state is S.READY


def test_retry_limited_by_max_attempts(session: Session, project: Project) -> None:
    task = make_task(session, project, state=S.FAILED, attempt=3, max_attempts=3)
    with pytest.raises(GuardFailedError, match="attempts"):
        transition(session, task, S.RETRY_WAIT, actor="sads")
    transition(session, task, S.NEEDS_HUMAN, actor="sads")


def test_only_humans_requeue_needs_human(session: Session, project: Project) -> None:
    task = make_task(session, project, state=S.NEEDS_HUMAN, attempt=3)
    with pytest.raises(GuardFailedError, match="human"):
        transition(session, task, S.READY, actor="sads")
    transition(session, task, S.READY, actor=HUMAN)
    assert task.attempt == 0


def test_integration_after_approval_requires_approved_approval(
    session: Session, project: Project
) -> None:
    task = make_task(session, project, state=S.AWAITING_APPROVAL)
    approval = Approval(
        project_id=project.id,
        task_id=task.id,
        kind=ApprovalKind.MERGE_PROTECTED,
        requested_by="sads",
    )
    session.add(approval)
    session.flush()
    with pytest.raises(GuardFailedError, match="approval"):
        transition(session, task, S.INTEGRATING, actor="sads")
    approval.status = ApprovalStatus.REJECTED
    session.flush()
    with pytest.raises(GuardFailedError):
        transition(session, task, S.INTEGRATING, actor="sads")
    approval.status = ApprovalStatus.APPROVED
    session.flush()
    transition(session, task, S.INTEGRATING, actor="sads")


class TestDoneRequiresEvidence:
    def test_code_task_without_gates(self, session: Session, project: Project) -> None:
        task = make_task(session, project, state=S.INTEGRATING, head_commit="abc")
        with pytest.raises(GuardFailedError, match="no mandatory gates"):
            transition(session, task, S.DONE, actor="sads")

    def test_without_head_commit(self, session: Session, project: Project) -> None:
        task = make_task(session, project, state=S.INTEGRATING, required_gates=["unit"])
        with pytest.raises(GuardFailedError, match="head commit"):
            transition(session, task, S.DONE, actor="sads")

    @pytest.mark.parametrize("status", [GateStatus.SKIPPED, GateStatus.FAILED, GateStatus.ERROR])
    def test_non_passing_results_do_not_count(
        self, session: Session, project: Project, status: GateStatus
    ) -> None:
        task = make_task(
            session, project, state=S.INTEGRATING, required_gates=["unit"], head_commit="abc"
        )
        session.add(GateResult(task_id=task.id, gate="unit", status=status, commit_sha="abc"))
        session.flush()
        with pytest.raises(GuardFailedError, match="unit"):
            transition(session, task, S.DONE, actor="sads")

    def test_pass_at_another_commit_does_not_count(
        self, session: Session, project: Project
    ) -> None:
        task = make_task(
            session, project, state=S.INTEGRATING, required_gates=["unit"], head_commit="new"
        )
        session.add(
            GateResult(task_id=task.id, gate="unit", status=GateStatus.PASSED, commit_sha="old")
        )
        session.flush()
        with pytest.raises(GuardFailedError):
            transition(session, task, S.DONE, actor="sads")

    def test_every_mandatory_gate_needed(self, session: Session, project: Project) -> None:
        task = make_task(
            session,
            project,
            state=S.INTEGRATING,
            required_gates=["build", "unit", "review"],
            head_commit="abc",
        )
        for gate in ("build", "unit"):
            session.add(
                GateResult(task_id=task.id, gate=gate, status=GateStatus.PASSED, commit_sha="abc")
            )
        session.flush()
        assert missing_gate_evidence(session, task) == [
            "gate 'review' has no passing result at abc"
        ]
        session.add(
            GateResult(task_id=task.id, gate="review", status=GateStatus.PASSED, commit_sha="abc")
        )
        session.flush()
        transition(session, task, S.DONE, actor="sads")
        assert task.state is S.DONE

    def test_analysis_task_needs_no_gates(self, session: Session, project: Project) -> None:
        task = make_task(session, project, state=S.INTEGRATING, kind=TaskKind.ANALYSIS)
        transition(session, task, S.DONE, actor="sads")


# --- side effects -------------------------------------------------------------------


def test_attempt_counting(session: Session, project: Project) -> None:
    task = make_task(session, project, state=S.READY)
    transition(session, task, S.RUNNING, actor="sads")
    assert task.attempt == 1
    transition(session, task, S.INTERRUPTED, actor="sads")
    transition(session, task, S.RUNNING, actor="sads")  # resume: same attempt
    assert task.attempt == 1
    transition(session, task, S.FAILED, actor="sads")
    transition(session, task, S.RETRY_WAIT, actor="sads")
    transition(session, task, S.READY, actor="sads")
    transition(session, task, S.RUNNING, actor="sads")
    assert task.attempt == 2


def test_transition_records_event(session: Session, project: Project) -> None:
    task = make_task(session, project, state=S.READY)
    transition(session, task, S.RUNNING, actor="sads", reason="dispatched")
    session.commit()
    event = session.scalars(select(Event).where(Event.topic == "task.state_changed")).one()
    assert event.project_id == project.id
    assert event.payload == {
        "task_id": task.id,
        "from": "ready",
        "to": "running",
        "actor": "sads",
        "reason": "dispatched",
        "attempt": 1,
    }


def test_illegal_transition_records_nothing(session: Session, project: Project) -> None:
    task = make_task(session, project)
    with pytest.raises(IllegalTransitionError):
        transition(session, task, S.DONE, actor="sads")
    assert session.scalars(select(Event)).all() == []


def test_terminal_state_releases_lease(session: Session, project: Project) -> None:
    task = make_task(session, project, state=S.RUNNING, lease_owner="w1", lease_expires_at=utcnow())
    transition(session, task, S.CANCELLED, actor=HUMAN)
    assert task.lease_owner is None
    assert task.lease_expires_at is None


def test_unflushed_task_cannot_move(project: Project) -> None:
    task = Task(project_id=project.id, role="backend", title="x")
    with pytest.raises(IllegalTransitionError, match="flushed"):
        transition(None, task, S.READY, actor="sads")  # type: ignore[arg-type]


@pytest.mark.parametrize("end_read_txn", [True, False], ids=["stale-version", "stale-snapshot"])
def test_concurrent_modification_detected(
    session_factory: sessionmaker[Session], project: Project, end_read_txn: bool
) -> None:
    with session_factory() as setup:
        task_id = make_task(setup, project, state=S.READY).id
        setup.commit()

    first, second = session_factory(), session_factory()
    try:
        a = first.get_one(Task, task_id)
        b = second.get_one(Task, task_id)
        if end_read_txn:
            second.commit()  # b keeps its stale version number; detected by version check
        transition(first, a, S.RUNNING, actor="worker-a")
        first.commit()
        with pytest.raises(ConcurrentModificationError):
            transition(second, b, S.RUNNING, actor="worker-b")
    finally:
        first.close()
        second.close()
