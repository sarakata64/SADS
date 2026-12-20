from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import GateStatus, MissionStatus, TaskKind, TaskState
from sads.db.models import GateResult, Mission, Project, Task
from sads.db.session import write_session
from sads.orchestrator.missions import TaskPlan, approve_plan, attach_plan, create_mission
from sads.orchestrator.scheduler import (
    Lease,
    Scheduler,
    SchedulerConfig,
    StageHandler,
    StageOutcome,
)
from sads.orchestrator.state_machine import transition
from sads.projects.config import GateSpec, ProjectConfig
from tests.conftest import make_task

S = TaskState
CONFIG = ProjectConfig(name="demo", gates={"unit": GateSpec(command=["pytest"])})
FAST = SchedulerConfig(
    max_concurrency=2,
    lease_seconds=30,
    heartbeat_seconds=0.05,
    tick_seconds=0.01,
    retry_base_seconds=0,
)


def analysis(key: str, **kw: Any) -> dict[str, Any]:
    return {
        "key": key,
        "role": "software-architect",
        "title": f"task {key}",
        "kind": "analysis",
        **kw,
    }


def start_mission(session: Session, project: Project, *tasks: dict[str, Any]) -> dict[str, Task]:
    mission = create_mission(session, project, "A mission for the scheduler")
    created = attach_plan(session, mission, TaskPlan.model_validate({"tasks": list(tasks)}), CONFIG)
    approve_plan(session, mission, actor="user:owner")
    session.commit()
    return {t.plan_key or "": t for t in created}


def passthrough(next_state: TaskState) -> StageHandler:
    async def handler(lease: Lease) -> StageOutcome:
        return StageOutcome.ok(next_state)

    return handler


def pipeline(agent: Callable[[Lease], Awaitable[StageOutcome]]) -> dict[TaskState, StageHandler]:
    return {
        S.READY: agent,
        S.GATING: passthrough(S.REVIEW),
        S.REVIEW: passthrough(S.INTEGRATING),
        S.INTEGRATING: passthrough(S.DONE),
    }


def reload(sf: sessionmaker[Session], task_id: str) -> Task:
    with sf() as s:
        return s.get_one(Task, task_id)


async def test_dependencies_respected_and_mission_completes(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    tasks = start_mission(
        session,
        project,
        analysis("c", depends_on=["b"]),
        analysis("a"),
        analysis("b", depends_on=["a"]),
    )
    order: list[str] = []

    async def agent(lease: Lease) -> StageOutcome:
        order.append(lease.task_id)
        return StageOutcome.ok(S.GATING)

    await Scheduler(session_factory, pipeline(agent), FAST).run_until_idle()

    assert order == [tasks["a"].id, tasks["b"].id, tasks["c"].id]
    for task in tasks.values():
        assert reload(session_factory, task.id).state is S.DONE
    with session_factory() as s:
        assert s.scalars(select(Mission)).one().status is MissionStatus.COMPLETED


async def test_nothing_runs_before_plan_approval(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    mission = create_mission(session, project, "Waiting for a human")
    attach_plan(session, mission, TaskPlan.model_validate({"tasks": [analysis("a")]}), CONFIG)
    session.commit()
    calls: list[str] = []

    async def agent(lease: Lease) -> StageOutcome:
        calls.append(lease.task_id)
        return StageOutcome.ok(S.GATING)

    await Scheduler(session_factory, pipeline(agent), FAST).run_until_idle()
    assert calls == []


async def test_global_and_per_project_concurrency(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    second = Project(name="second", repo_path="/repos/second", config={"max_parallel_tasks": 2})
    session.add(second)
    session.flush()
    ids = [make_task(session, project, state=S.READY, kind=TaskKind.ANALYSIS).id for _ in range(3)]
    ids += [make_task(session, second, state=S.READY, kind=TaskKind.ANALYSIS).id for _ in range(3)]
    session.commit()

    current: dict[str, int] = {}
    peak_total = 0
    peak_per_project: dict[str, int] = {}

    async def agent(lease: Lease) -> StageOutcome:
        nonlocal peak_total
        current[lease.project_id] = current.get(lease.project_id, 0) + 1
        peak_total = max(peak_total, sum(current.values()))
        peak_per_project[lease.project_id] = max(
            peak_per_project.get(lease.project_id, 0), current[lease.project_id]
        )
        await asyncio.sleep(0.05)
        current[lease.project_id] -= 1
        return StageOutcome.ok(S.GATING)

    # Two independent schedulers sharing one database: limits are enforced in the DB.
    config = SchedulerConfig(**{**FAST.__dict__, "max_concurrency": 3})
    a = Scheduler(session_factory, {S.READY: agent}, config, worker_id="a")
    b = Scheduler(session_factory, {S.READY: agent}, config, worker_id="b")
    await asyncio.gather(a.run_until_idle(), b.run_until_idle())

    assert peak_total <= 3
    assert peak_per_project[project.id] == 1
    assert peak_per_project[second.id] <= 2
    assert all(reload(session_factory, i).state is S.GATING for i in ids)


async def test_failure_is_retried_then_succeeds(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    tasks = start_mission(session, project, analysis("a"))
    attempts: list[int] = []

    async def agent(lease: Lease) -> StageOutcome:
        attempts.append(reload(session_factory, lease.task_id).attempt)
        if len(attempts) == 1:
            return StageOutcome.fail("compilation error in api.py")
        return StageOutcome.ok(S.GATING)

    await Scheduler(session_factory, pipeline(agent), FAST).run_until_idle()
    task = reload(session_factory, tasks["a"].id)
    assert attempts == [1, 2]
    assert task.state is S.DONE
    assert task.last_error == "compilation error in api.py"


async def test_exhausted_attempts_need_a_human_and_block_dependents(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    tasks = start_mission(
        session, project, analysis("a", max_attempts=2), analysis("b", depends_on=["a"])
    )

    async def agent(lease: Lease) -> StageOutcome:
        raise RuntimeError("model unavailable")

    scheduler = Scheduler(session_factory, pipeline(agent), FAST)
    await scheduler.run_until_idle()
    a, b = reload(session_factory, tasks["a"].id), reload(session_factory, tasks["b"].id)
    assert a.state is S.NEEDS_HUMAN
    assert a.attempt == 2
    assert "RuntimeError: model unavailable" in a.last_error
    assert b.state is S.BLOCKED
    with session_factory() as s:
        assert s.scalars(select(Mission)).one().status is MissionStatus.RUNNING

    # A human re-queues the task with a working agent: everything finishes.
    with session_factory() as s:
        transition(s, s.get_one(Task, a.id), S.READY, actor="user:owner", reason="fixed the key")
        s.commit()
    await Scheduler(session_factory, pipeline(passthrough(S.GATING)), FAST).run_until_idle()
    assert reload(session_factory, a.id).state is S.DONE
    assert reload(session_factory, b.id).state is S.DONE


async def test_retry_backoff_delays_next_attempt(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    tasks = start_mission(session, project, analysis("a"))

    async def agent(lease: Lease) -> StageOutcome:
        return StageOutcome.fail("flaky")

    config = SchedulerConfig(**{**FAST.__dict__, "retry_base_seconds": 3600})
    await Scheduler(session_factory, pipeline(agent), config).run_until_idle()
    task = reload(session_factory, tasks["a"].id)
    assert task.state is S.RETRY_WAIT
    assert task.attempt == 1
    assert task.retry_at is not None


async def test_timeout_fails_the_attempt(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    task_id = make_task(
        session, project, state=S.READY, kind=TaskKind.ANALYSIS, timeout_s=1, max_attempts=1
    ).id
    session.commit()

    async def agent(lease: Lease) -> StageOutcome:
        await asyncio.sleep(30)
        return StageOutcome.ok(S.GATING)

    await Scheduler(session_factory, {S.READY: agent}, FAST).run_until_idle()
    task = reload(session_factory, task_id)
    assert task.state is S.NEEDS_HUMAN
    assert "timed out after 1s" in task.last_error


async def test_cancellation_by_human_stops_running_work(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    task_id = make_task(session, project, state=S.READY, kind=TaskKind.ANALYSIS).id
    session.commit()
    started = asyncio.Event()
    was_cancelled = asyncio.Event()

    async def agent(lease: Lease) -> StageOutcome:
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            was_cancelled.set()
            raise
        return StageOutcome.ok(S.GATING)

    scheduler = Scheduler(session_factory, {S.READY: agent}, FAST)
    await scheduler.tick()
    await asyncio.wait_for(started.wait(), 5)

    def cancel() -> None:
        with session_factory() as s:
            transition(s, s.get_one(Task, task_id), S.CANCELLED, actor="user:owner")
            s.commit()

    await asyncio.to_thread(cancel)
    await asyncio.wait_for(was_cancelled.wait(), 5)
    await scheduler.drain(timeout=5)
    task = reload(session_factory, task_id)
    assert task.state is S.CANCELLED
    assert task.lease_owner is None


async def test_code_task_reaches_done_only_with_gate_evidence(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    task_id = make_task(session, project, state=S.READY, required_gates=["unit"], max_attempts=1).id
    session.commit()

    async def gating_without_evidence(lease: Lease) -> StageOutcome:
        return StageOutcome.ok(S.REVIEW)

    handlers = pipeline(passthrough(S.GATING))
    handlers[S.GATING] = gating_without_evidence
    await Scheduler(session_factory, handlers, FAST).run_until_idle()
    task = reload(session_factory, task_id)
    assert task.state is S.NEEDS_HUMAN  # INTEGRATING -> DONE was refused by the guard
    assert "cannot be DONE" in task.last_error

    # Same flow, but the gating stage records real evidence at the head commit.
    with session_factory() as s:
        transition(s, s.get_one(Task, task_id), S.READY, actor="user:owner")
        s.commit()

    async def gating_with_evidence(lease: Lease) -> StageOutcome:
        def record() -> None:
            # Read-then-write must hold the write lock from the start (see CLAUDE.md).
            with write_session(session_factory) as s:
                t = s.get_one(Task, lease.task_id)
                t.head_commit = "abc123"
                s.add(
                    GateResult(
                        task_id=t.id, gate="unit", status=GateStatus.PASSED, commit_sha="abc123"
                    )
                )
                s.commit()

        await asyncio.to_thread(record)
        return StageOutcome.ok(S.REVIEW)

    handlers[S.GATING] = gating_with_evidence
    await Scheduler(session_factory, handlers, FAST).run_until_idle()
    final = reload(session_factory, task_id)
    assert final.state is S.DONE, final.last_error


def test_handlers_for_non_leasable_states_rejected(session_factory: sessionmaker[Session]) -> None:
    with pytest.raises(ValueError, match="non-leasable"):
        Scheduler(session_factory, {S.DONE: passthrough(S.DONE)})
