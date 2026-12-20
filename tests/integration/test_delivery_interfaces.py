"""Verification, approvals and delivery through the CLI and the API."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.api.app import create_app
from sads.cli import app
from sads.core.enums import MissionStatus, TaskKind
from sads.core.settings import Settings
from sads.db.models import Mission, Project, Task
from sads.db.session import write_session
from sads.vcs.git import run_git
from sads.vcs.integration import integration_branch_name
from tests.conftest import GIT_ID, make_git_repo

TOKEN = "k" * 43
H = {"Authorization": f"Bearer {TOKEN}"}
runner = CliRunner()


CHECK_GATE = {
    "command": ["python", "-c", "import pathlib; assert pathlib.Path('feature.txt').is_file()"],
    "mandatory": True,
}


def completed_mission(sf: sessionmaker[Session], repo: Path, *, content: str = "feature\n") -> str:
    """A completed mission whose integration branch is one commit ahead of main."""
    with write_session(sf) as s:
        project = Project(
            name="svc",
            repo_path=str(repo),
            config={"name": "svc", "gates": {"check": CHECK_GATE}},
        )
        s.add(project)
        s.flush()
        mission = Mission(project_id=project.id, goal="Ship it", status=MissionStatus.COMPLETED)
        s.add(mission)
        s.flush()
        branch = integration_branch_name(mission.id, mission.goal)
        mission.integration_branch = branch
        s.add(
            Task(
                project_id=project.id,
                mission_id=mission.id,
                role="x",
                title="t",
                kind=TaskKind.ANALYSIS,
            )
        )
        s.commit()
        mission_id = mission.id
    run_git(repo, "switch", "-q", "-c", branch)
    (repo / "feature.txt").write_text(content, encoding="utf-8")
    run_git(repo, "add", "feature.txt")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "feature")
    run_git(repo, "switch", "-q", "main")
    return mission_id


def test_cli_delivery_flow(session_factory: sessionmaker[Session], tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path / "svc")
    mission_id = completed_mission(session_factory, repo)

    unverified = runner.invoke(app, ["mission", "deliver", mission_id])
    assert unverified.exit_code == 1 and "sads mission verify" in unverified.output
    verified = runner.invoke(app, ["mission", "verify", mission_id])
    assert verified.exit_code == 0, verified.output
    assert "passed   check" in verified.output and "passed   secret-scan" in verified.output

    first = runner.invoke(app, ["mission", "deliver", mission_id])
    assert first.exit_code == 0, first.output
    assert "approval required" in first.output
    approval_id = first.output.split("approval required: ")[1].split()[0]
    assert approval_id in runner.invoke(app, ["approval", "list", "--pending"]).output
    assert not (repo / "feature.txt").exists()

    approved = runner.invoke(app, ["approval", "approve", approval_id, "--reason", "reviewed"])
    assert approved.exit_code == 0 and "approved" in approved.output
    twice = runner.invoke(app, ["approval", "approve", approval_id])
    assert twice.exit_code == 1 and "already approved" in twice.output

    done = runner.invoke(app, ["mission", "deliver", mission_id])
    assert done.exit_code == 0 and "delivered" in done.output, done.output
    assert (repo / "feature.txt").is_file()


def test_cli_rejection_blocks_delivery(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    repo = make_git_repo(tmp_path / "svc")
    mission_id = completed_mission(session_factory, repo)
    assert runner.invoke(app, ["mission", "verify", mission_id]).exit_code == 0
    out = runner.invoke(app, ["mission", "deliver", mission_id]).output
    approval_id = out.split("approval required: ")[1].split()[0]
    assert runner.invoke(app, ["approval", "reject", approval_id]).exit_code == 0
    again = runner.invoke(app, ["mission", "deliver", mission_id]).output
    assert "approval required" in again and approval_id not in again  # a new request
    assert not (repo / "feature.txt").exists()


def test_api_delivery_flow(
    settings: Settings, engine: Engine, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    repo = make_git_repo(tmp_path / "svc")
    mission_id = completed_mission(session_factory, repo)
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.post(f"/api/v1/missions/{mission_id}/deliver").status_code == 401
    early = client.post(f"/api/v1/missions/{mission_id}/deliver", headers=H)
    assert early.status_code == 400 and "verify" in early.json()["detail"]
    verified = client.post(f"/api/v1/missions/{mission_id}/verify", headers=H).json()
    assert verified["passed"] is True
    assert verified["results"] == {"secret-scan": "passed", "check": "passed"}
    first = client.post(f"/api/v1/missions/{mission_id}/deliver", headers=H).json()
    assert first["delivered"] is False and first["approval"]["status"] == "pending"
    pending = client.get("/api/v1/approvals", params={"status": "pending"}, headers=H).json()
    assert [a["id"] for a in pending] == [first["approval"]["id"]]
    decided = client.post(
        f"/api/v1/approvals/{first['approval']['id']}/approve", json={"reason": "ok"}, headers=H
    )
    assert decided.status_code == 200 and decided.json()["decided_by"] == settings.human_actor
    done = client.post(f"/api/v1/missions/{mission_id}/deliver", headers=H).json()
    assert done["delivered"] is True
    mission = client.get(f"/api/v1/missions/{mission_id}", headers=H).json()
    assert mission["delivered_commit"] == done["commit"]
    assert client.post("/api/v1/approvals/nope/approve", json={}, headers=H).status_code == 404


def test_verification_blocks_a_leaked_secret(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    repo = make_git_repo(tmp_path / "svc")
    leaked = "aws_key = AKIA" + "Q" * 16 + "\n"
    mission_id = completed_mission(session_factory, repo, content=leaked)
    out = runner.invoke(app, ["mission", "verify", mission_id])
    assert out.exit_code == 1
    assert "failed   secret-scan" in out.output and "feature.txt:1: AWS access key" in out.output
    assert "QQQQ" not in out.output  # the finding names the place, never the value
    blocked = runner.invoke(app, ["mission", "deliver", mission_id])
    assert blocked.exit_code == 1 and "secret-scan" in blocked.output


def test_verification_is_tied_to_the_commit(
    session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    repo = make_git_repo(tmp_path / "svc")
    mission_id = completed_mission(session_factory, repo)
    assert runner.invoke(app, ["mission", "verify", mission_id]).exit_code == 0
    with session_factory() as s:
        branch = s.get_one(Mission, mission_id).integration_branch
    assert branch is not None
    run_git(repo, "switch", "-q", branch)
    (repo / "more.txt").write_text("more\n", encoding="utf-8")
    run_git(repo, "add", "more.txt")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "more")
    run_git(repo, "switch", "-q", "main")
    moved = runner.invoke(app, ["mission", "deliver", mission_id])
    assert moved.exit_code == 1 and "sads mission verify" in moved.output


def test_audit_verify_cli_and_api(
    settings: Settings, engine: Engine, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    from sqlalchemy import update

    from sads.db.models import AuditEvent

    repo = make_git_repo(tmp_path / "svc")
    mission_id = completed_mission(session_factory, repo)
    runner.invoke(app, ["mission", "verify", mission_id])
    out = runner.invoke(app, ["mission", "deliver", mission_id]).output
    approval_id = out.split("approval required: ")[1].split()[0]
    runner.invoke(app, ["approval", "approve", approval_id])
    runner.invoke(app, ["mission", "deliver", mission_id])
    intact = runner.invoke(app, ["audit", "verify"])
    assert intact.exit_code == 0 and "audit chain intact (2 records)" in intact.output
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/audit/verify", headers=H).json()["ok"] is True

    with write_session(session_factory) as s:
        s.execute(update(AuditEvent).where(AuditEvent.seq == 1).values(reason="edited"))
        s.commit()
    broken = runner.invoke(app, ["audit", "verify"])
    assert broken.exit_code == 2 and "BROKEN at seq 1" in broken.output
    report = client.get("/api/v1/audit/verify", headers=H).json()
    assert report == {
        "ok": False,
        "checked": 0,
        "first_broken_seq": 1,
        "detail": "row content or order does not match the chain",
    }
