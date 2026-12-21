"""Kill a real scheduler process mid-task and verify SADS recovers the work."""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import psutil
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import RunOutcome, TaskKind, TaskState
from sads.core.settings import Settings
from sads.db.models import Event, Project, Run, Task
from sads.db.types import utcnow
from sads.orchestrator.recovery import FREE_INTERRUPTIONS, recover
from sads.orchestrator.scheduler import Lease, Scheduler, SchedulerConfig, StageOutcome
from sads.orchestrator.workers import current_worker_id, is_known_dead
from tests.conftest import make_task

S = TaskState
HELPER = Path(__file__).resolve().parents[1] / "helpers" / "crash_worker.py"
REPO_ROOT = Path(__file__).resolve().parents[2]


async def test_killed_worker_task_is_recovered_and_completed(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    project: Project,
    tmp_path: Path,
) -> None:
    task_id = make_task(session, project, state=S.READY, kind=TaskKind.ANALYSIS).id
    session.commit()
    marker = tmp_path / "leased.txt"

    proc = subprocess.Popen(
        [sys.executable, str(HELPER), settings.effective_database_url, str(marker)],
        cwd=REPO_ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 60
        while not marker.exists():
            assert proc.poll() is None, proc.stderr.read().decode() if proc.stderr else ""
            assert time.monotonic() < deadline, "worker never started the task"
            time.sleep(0.1)

        with session_factory() as s:
            leased = s.get_one(Task, task_id)
            assert leased.state is S.RUNNING
            assert leased.lease_owner == marker.read_text(encoding="utf-8")
            # On Windows a venv python.exe is a launcher; the worker may be its child.
            parent = psutil.Process(proc.pid)
            tree = [parent, *parent.children(recursive=True)]
            owner_pid = int(leased.lease_owner.split("|")[1])
            assert owner_pid in {p.pid for p in tree}
            s.add(Run(task_id=task_id, provider_id="p", model="m", runtime="test"))
            s.commit()

        for p in reversed(tree):  # hard kill of the whole tree: no cleanup code runs
            p.kill()
        psutil.wait_procs(tree, timeout=30)
        proc.wait(timeout=30)
        assert not psutil.pid_exists(owner_pid) or is_known_dead(leased.lease_owner)
    finally:
        if proc.poll() is None:
            proc.kill()
        if proc.stderr:
            proc.stderr.close()

    # The lease has 1 hour left, but its owner provably no longer exists.
    with session_factory() as s:
        report = recover(s)
        s.commit()
    assert report.interrupted == [task_id]
    assert len(report.runs_closed) == 1

    with session_factory() as s:
        task = s.get_one(Task, task_id)
        assert task.state is S.RETRY_WAIT
        assert task.lease_owner is None
        assert "lease owner process is gone" in task.last_error
        assert s.scalars(select(Run)).one().outcome is RunOutcome.INTERRUPTED
        reasons = [
            e.payload["to"]
            for e in s.scalars(select(Event).where(Event.topic == "task.state_changed"))
        ]
        assert reasons[-2:] == ["interrupted", "retry_wait"]

    async def agent(lease: Lease) -> StageOutcome:
        return StageOutcome.ok(S.GATING)

    fast = SchedulerConfig(tick_seconds=0.01, retry_base_seconds=0)
    await Scheduler(session_factory, {S.READY: agent}, fast).run_until_idle()
    with session_factory() as s:
        task = s.get_one(Task, task_id)
        assert task.state is S.GATING
        # The crash gave its attempt back: only the run that finished counts.
        assert task.attempt == 1


def test_live_owner_is_not_reclaimed(session: Session, project: Project) -> None:
    me = str(current_worker_id())
    task = make_task(
        session,
        project,
        state=S.RUNNING,
        lease_owner=me,
        lease_expires_at=utcnow() + timedelta(minutes=5),
    )
    assert not is_known_dead(me)
    assert not recover(session).changed
    assert task.state is S.RUNNING


def test_foreign_host_waits_for_expiry(session: Session, project: Project) -> None:
    owner = "another-host|4242|1700000000000|abcd"
    assert not is_known_dead(owner)  # cannot prove it is dead from here
    task = make_task(
        session,
        project,
        state=S.RUNNING,
        lease_owner=owner,
        lease_expires_at=utcnow() + timedelta(seconds=30),
    )
    assert not recover(session).changed
    assert recover(session, now=utcnow() + timedelta(minutes=1)).interrupted == [task.id]


def test_idempotent_stage_keeps_state_when_reclaimed(session: Session, project: Project) -> None:
    task = make_task(
        session,
        project,
        state=S.GATING,
        lease_owner="h|1|1|x",
        lease_expires_at=utcnow() - timedelta(seconds=1),
    )
    report = recover(session)
    assert report.released == [task.id]
    assert task.state is S.GATING
    assert task.lease_owner is None


def test_an_interruption_on_the_last_attempt_gives_it_back(
    session: Session, project: Project
) -> None:
    task = make_task(
        session,
        project,
        state=S.RUNNING,
        attempt=3,
        max_attempts=3,
        lease_owner="h|1|1|x",
        lease_expires_at=utcnow() - timedelta(seconds=1),
    )
    recover(session)
    assert task.state is S.RETRY_WAIT
    assert task.attempt == 2


def test_a_task_interrupted_again_and_again_goes_to_a_human(
    session: Session, project: Project
) -> None:
    task = make_task(
        session,
        project,
        state=S.RUNNING,
        attempt=3,
        max_attempts=3,
        lease_owner="h|1|1|x",
        lease_expires_at=utcnow() - timedelta(seconds=1),
    )
    for _ in range(FREE_INTERRUPTIONS):  # it already brought its scheduler down this often
        session.add(
            Run(
                task_id=task.id,
                provider_id="p",
                model="m",
                runtime="test",
                outcome=RunOutcome.INTERRUPTED,
            )
        )
    session.flush()
    recover(session)
    assert task.state is S.NEEDS_HUMAN
    assert task.attempt == 3


def test_work_this_process_is_still_doing_survives_an_expired_lease(
    session: Session, project: Project
) -> None:
    # The machine slept for longer than the lease: the lease looks expired, but the
    # agent is still running in this very process and its heartbeat will renew it.
    me = str(current_worker_id())
    task = make_task(
        session,
        project,
        state=S.RUNNING,
        attempt=1,
        lease_owner=me,
        lease_expires_at=utcnow() - timedelta(minutes=30),
    )
    report = recover(session, still_working=lambda t: t.id == task.id)
    assert report.interrupted == []
    assert task.state is S.RUNNING and task.lease_owner == me
    # Without that knowledge, an expired lease is reclaimed as before.
    report = recover(session)
    assert report.interrupted == [task.id]
