"""Metrics, scheduler heartbeats and service health."""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.api.app import create_app
from sads.cli import app
from sads.core.enums import GateStatus, RunOutcome, TaskState
from sads.core.settings import Settings
from sads.db.models import GateResult, Project, ProviderVerification, Run, SchedulerHeartbeat
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.monitoring.metrics import compute, provider_status, scheduler_status
from sads.orchestrator.scheduler import Scheduler
from sads.providers.config import ProvidersFile, save_providers
from tests.conftest import make_task
from tests.helpers.fake_llm import fake_provider_file

TOKEN = "m" * 43
H = {"Authorization": f"Bearer {TOKEN}"}


def seed(sf: sessionmaker[Session], project: Project) -> None:
    now = utcnow()
    with write_session(sf) as s:

        def run(outcome: RunOutcome, seconds: float | None, role: str = "backend-engineer") -> Run:
            return Run(
                project_id=project.id,
                role=role,
                provider_id="fake",
                model="m1",
                runtime="sads_agent",
                outcome=outcome,
                started_at=now - timedelta(minutes=10),
                ended_at=None
                if seconds is None
                else now - timedelta(minutes=10) + timedelta(seconds=seconds),
            )

        s.add_all(
            [
                run(RunOutcome.SUCCEEDED, 30),
                run(RunOutcome.SUCCEEDED, 90),
                run(RunOutcome.FAILED, 60),
                run(RunOutcome.RUNNING, None),
                run(RunOutcome.SUCCEEDED, 10, role="code-reviewer"),
            ]
        )
        for status in (GateStatus.PASSED, GateStatus.PASSED, GateStatus.FAILED, GateStatus.SKIPPED):
            s.add(GateResult(gate="unit", status=status, commit_sha="c" * 40))
        make_task(s, project, title="queued")
        s.commit()


def test_metrics_from_recorded_facts(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    seed(session_factory, project)
    m = compute(session, days=7)
    (engineer, reviewer) = sorted(m.runs, key=lambda r: r.role)
    assert (engineer.runs, engineer.succeeded, engineer.failed) == (4, 2, 1)
    assert engineer.success_rate == round(2 / 3, 4)  # the running one is not finished
    assert engineer.avg_duration_s is not None and abs(engineer.avg_duration_s - 60.0) < 0.5
    assert reviewer.role == "code-reviewer" and reviewer.success_rate == 1.0
    (gate,) = m.gates
    assert (gate.runs, gate.passed, gate.failed, gate.skipped, gate.pass_rate) == (4, 2, 1, 1, 0.5)
    assert m.queue == {"pending": 1, "ready": 0, "retry_wait": 0}
    assert m.tasks_by_state == {"pending": 1}
    old = compute(session, days=1, now=utcnow() + timedelta(days=3))
    assert old.runs == [] and old.gates == []


def test_scheduler_heartbeat_and_status(
    session_factory: sessionmaker[Session], session: Session
) -> None:
    assert not scheduler_status(session).ok
    scheduler = Scheduler(session_factory, {}, worker_id="host1|4242|1|abc")
    scheduler.maintenance()
    with session_factory() as s:
        beat = s.get_one(SchedulerHeartbeat, "host1|4242|1|abc")
        assert (beat.host, beat.pid, beat.active) == ("host1", 4242, 0)
        status = scheduler_status(s)
        assert status.ok and status.detail.startswith("1 running")
        stale = scheduler_status(s, now=utcnow() + timedelta(minutes=5))
        assert not stale.ok and "pid 4242" in stale.detail and "sads run" in stale.detail
    first_seen = beat.seen_at
    scheduler.maintenance()
    with session_factory() as s:
        assert s.get_one(SchedulerHeartbeat, "host1|4242|1|abc").seen_at >= first_seen


def test_provider_status(session_factory: sessionmaker[Session], project: Project) -> None:
    now = utcnow()
    with write_session(session_factory) as s:
        s.add(ProviderVerification(provider_id="bad", model="m", ok=False, checks={}))
        s.add(ProviderVerification(provider_id="good", model="m", ok=True, checks={}))
        s.add(
            Run(
                project_id=project.id,
                provider_id="flaky",
                model="m",
                runtime="sads_agent",
                outcome=RunOutcome.FAILED,
                started_at=now,
            )
        )
        s.commit()
    with session_factory() as s:
        status = provider_status(s, ["good", "bad", "flaky", "idle"])
    assert status["good"].ok and "last live test passed" in status["good"].detail
    assert not status["bad"].ok and "FAILED" in status["bad"].detail
    assert not status["flaky"].ok and "0 succeeded, 1 failed" in status["flaky"].detail
    assert status["idle"].ok and "never verified" in status["idle"].detail


def test_health_reports_services_without_degrading(
    settings: Settings, engine: Engine, session_factory: sessionmaker[Session], project: Project
) -> None:
    save_providers(settings.home, ProvidersFile(providers=fake_provider_file().providers))
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    health = client.get("/api/v1/health", headers=H).json()
    assert health["status"] == "ok"
    assert health["services"]["scheduler"]["ok"] is False
    assert "sads run" in health["services"]["scheduler"]["detail"]
    assert health["services"]["provider:fake"]["ok"] is True
    Scheduler(session_factory, {}).maintenance()
    assert client.get("/api/v1/health", headers=H).json()["services"]["scheduler"]["ok"] is True

    (settings.home / "config" / "providers.yaml").write_text("providers: [oops\n", encoding="utf-8")
    broken = client.get("/api/v1/health", headers=H).json()
    assert broken["status"] == "ok" and broken["services"]["providers"]["ok"] is False


def test_metrics_api_and_cli(
    settings: Settings, engine: Engine, session_factory: sessionmaker[Session], project: Project
) -> None:
    seed(session_factory, project)
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/metrics").status_code == 401
    data = client.get("/api/v1/metrics", params={"days": 7}, headers=H).json()
    assert data["queue"]["pending"] == 1
    assert {g["gate"]: g["pass_rate"] for g in data["gates"]} == {"unit": 0.5}
    out = CliRunner().invoke(app, ["metrics"])
    assert out.exit_code == 0, out.output
    assert "queue: pending=1, ready=0, retry_wait=0" in out.output
    assert "gate unit" in out.output and "pass=50%" in out.output


def test_task_state_counts_use_values(session: Session, project: Project) -> None:
    make_task(session, project, title="a")
    session.commit()
    assert compute(session).tasks_by_state == {TaskState.PENDING.value: 1}
