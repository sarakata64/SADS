from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from sads.core.enums import ApprovalKind, MissionStatus, TaskState
from sads.core.settings import Settings
from sads.db.models import Approval, Mission, Project, ProviderVerification, Run, SchedulerHeartbeat
from sads.ops.doctor import (
    Finding,
    Level,
    api_base_url,
    check_installation,
    check_providers,
    check_services,
    check_work,
)
from sads.orchestrator.provider_pause import pause_provider
from sads.orchestrator.state_machine import transition
from sads.providers.availability import PauseReason
from tests.conftest import make_git_repo, make_task

NOW = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)

PROVIDERS = """
providers:
  claude:
    type: claude_code
    daily_budget_usd: 1.0
    models:
      sonnet: {rank: 10}
      haiku: {rank: 20}
"""


def levels(findings: list[Finding]) -> dict[str, Level]:
    return {f.area: f.level for f in findings}


def write_providers(settings: Settings, text: str = PROVIDERS) -> None:
    (settings.config_dir / "providers.yaml").write_text(text, encoding="utf-8")


def test_no_provider_is_a_failure(settings: Settings, session: Session) -> None:
    [finding] = check_providers(settings, session)
    assert finding.level is Level.FAIL
    assert "init-claude" in finding.hint


def test_missing_cli_unverified_models_and_budget(settings: Settings, session: Session) -> None:
    write_providers(settings)
    missing = check_providers(settings, session, which=lambda _cmd: None)
    assert levels(missing) == {"provider:claude": Level.FAIL}
    assert "'claude' is not on PATH" in missing[0].message

    found = check_providers(settings, session, which=lambda c: f"/bin/{c}", now=NOW)
    assert levels(found) == {"provider:claude": Level.WARN, "budget:claude": Level.OK}
    assert "sonnet, haiku" in found[0].message

    for model in ("sonnet", "haiku"):
        session.add(ProviderVerification(provider_id="claude", model=model, ok=True, checks={}))
    session.add(
        Run(
            role="r",
            provider_id="claude",
            model="haiku",
            runtime="claude_code",
            cost_estimate=0.85,
            started_at=NOW - timedelta(hours=1),
        )
    )
    session.add(  # yesterday: does not count
        Run(
            role="r",
            provider_id="claude",
            model="haiku",
            runtime="claude_code",
            cost_estimate=5.0,
            started_at=NOW - timedelta(days=1),
        )
    )
    session.commit()
    near = check_providers(settings, session, which=lambda c: c, now=NOW)
    assert levels(near) == {"provider:claude": Level.OK, "budget:claude": Level.WARN}

    session.add(
        Run(
            role="r",
            provider_id="claude",
            model="haiku",
            runtime="claude_code",
            cost_estimate=0.2,
            started_at=NOW,
        )
    )
    session.commit()
    over = check_providers(settings, session, which=lambda c: c, now=NOW)
    assert levels(over)["budget:claude"] is Level.FAIL
    assert "$1.05 of $1.00" in over[1].message


def test_waiting_tasks_without_a_scheduler_fail(
    settings: Settings, session: Session, project: Project
) -> None:
    quiet = check_services(settings, session, api_alive=lambda _url: False, now=NOW)
    assert levels(quiet) == {"api": Level.WARN, "scheduler": Level.INFO}

    make_task(session, project)
    session.commit()
    blocked = check_services(settings, session, api_alive=lambda _url: True, now=NOW)
    assert levels(blocked) == {"api": Level.OK, "scheduler": Level.FAIL}
    assert "1 tasks are waiting" in blocked[1].message

    session.add(SchedulerHeartbeat(worker_id="w", pid=1, active=0, seen_at=NOW))
    session.commit()
    running = check_services(settings, session, api_alive=lambda _url: True, now=NOW)
    assert levels(running)["scheduler"] is Level.OK


def test_work_waiting_for_a_human(settings: Settings, session: Session, tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "repo")
    project = Project(name="site", repo_path=str(repo))
    gone = Project(name="gone", repo_path=str(tmp_path / "missing"))
    session.add_all([project, gone])
    session.flush()
    assert levels(check_work(session, now=NOW)) == {"project:gone": Level.FAIL}

    mission = Mission(
        project_id=project.id, goal="Build the site", status=MissionStatus.AWAITING_PLAN_APPROVAL
    )
    session.add(mission)
    session.flush()
    session.add(
        Approval(
            project_id=project.id,
            kind=ApprovalKind.MERGE_PROTECTED,
            requested_by="sads",
            payload={},
        )
    )
    stuck = make_task(session, project, title="Contact page")
    for state in (TaskState.READY, TaskState.RUNNING, TaskState.FAILED, TaskState.NEEDS_HUMAN):
        transition(session, stuck, state, actor="test")
    stuck.last_error = "gate 'site-check' failed\nmore detail"
    slow = make_task(session, project, title="Services page")
    transition(session, slow, TaskState.READY, actor="test")
    transition(session, slow, TaskState.RUNNING, actor="test")
    session.commit()

    findings = check_work(session, now=datetime.now(UTC) + timedelta(hours=3))
    by_area = {f.area: f for f in findings}
    assert by_area[f"mission:{mission.id[:8]}"].hint.endswith(mission.id)
    assert by_area[f"task:{stuck.id[:8]}"].level is Level.FAIL
    assert "gate 'site-check' failed" in by_area[f"task:{stuck.id[:8]}"].message
    assert "more detail" not in by_area[f"task:{stuck.id[:8]}"].message
    assert "running for 3" in by_area[f"task:{slow.id[:8]}"].message
    assert any(f.area.startswith("approval:") for f in findings)


def test_nothing_waiting(session: Session) -> None:
    assert levels(check_work(session)) == {"work": Level.OK}


def test_installation_and_url(settings: Settings) -> None:
    found = levels(check_installation(settings))
    assert found["home"] is Level.OK and found["disk"] is Level.OK
    assert api_base_url(settings) == "http://127.0.0.1:8765"
    assert api_base_url(settings.model_copy(update={"api_host": "0.0.0.0"}), 9000) == (  # noqa: S104
        "http://127.0.0.1:9000"
    )


def test_a_paused_provider_says_why_and_how_to_resume(settings: Settings, session: Session) -> None:
    write_providers(settings)
    for model in ("sonnet", "haiku"):
        session.add(ProviderVerification(provider_id="claude", model=model, ok=True, checks={}))
    pause_provider(session, "claude", PauseReason.CREDIT, 900, "credit balance is too low", now=NOW)
    session.commit()
    findings = check_providers(settings, session, which=lambda c: c, now=NOW)
    assert levels(findings)["paused:claude"] is Level.WARN
    [paused] = [f for f in findings if f.area == "paused:claude"]
    assert "no credit or quota left" in paused.message
    assert paused.hint == "top up the account, then 'sads provider resume claude'"
    # Past its end the pause is over: nothing to report.
    later = check_providers(settings, session, which=lambda c: c, now=NOW + timedelta(hours=1))
    assert "paused:claude" not in levels(later)
