"""Observation API used by the dashboard: runs, transcripts, gates, audit, costs,
approval previews and the live event socket."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.websockets import WebSocketDisconnect

from sads.api.app import create_app
from sads.core.enums import ApprovalKind, AuditDecision, GateStatus, RunOutcome
from sads.core.settings import Settings
from sads.db.models import Approval, GateResult, Mission, Project, Run
from sads.db.session import write_session
from sads.orchestrator.events import record_event
from sads.security.audit import append_audit
from sads.vcs.git import run_git
from tests.conftest import GIT_ID, make_git_repo

TOKEN = "t" * 43
H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(settings: Settings, engine: Engine) -> TestClient:
    return TestClient(create_app(settings, engine=engine, token=TOKEN))


def add_run(sf: sessionmaker[Session], transcript: Path | None, **kw: object) -> str:
    with write_session(sf) as s:
        run = Run(
            provider_id="fake",
            model="m1",
            runtime="sads_agent",
            role="backend-engineer",
            transcript_path=str(transcript) if transcript else None,
            **kw,
        )
        s.add(run)
        s.commit()
        return run.id


def test_every_observation_route_needs_the_token(client: TestClient) -> None:
    for path in ["/runs", "/runs/x", "/runs/x/transcript", "/gates", "/audit", "/costs"]:
        assert client.get(f"/api/v1{path}").status_code == 401, path
    assert client.get("/api/v1/approvals/x/preview").status_code == 401


def test_runs_and_transcript(
    client: TestClient, settings: Settings, session_factory: sessionmaker[Session]
) -> None:
    transcript = settings.transcripts_dir / "r.jsonl"
    transcript.write_text(
        json.dumps({"type": "assistant", "text": "hello"}) + "\nnot json\n", encoding="utf-8"
    )
    run_id = add_run(
        session_factory,
        transcript,
        cost_estimate=0.5,
        tokens_in=10,
        outcome=RunOutcome.SUCCEEDED,
    )
    runs = client.get("/api/v1/runs", headers=H).json()
    assert [r["id"] for r in runs] == [run_id] and runs[0]["outcome"] == "succeeded"
    assert client.get(f"/api/v1/runs/{run_id}", headers=H).json()["cost_estimate"] == 0.5
    entries = client.get(f"/api/v1/runs/{run_id}/transcript", headers=H).json()["entries"]
    assert entries == [{"type": "assistant", "text": "hello"}, {"type": "raw", "text": "not json"}]
    tail = client.get(f"/api/v1/runs/{run_id}/transcript?limit=20", headers=H).json()
    assert tail["truncated"] is True
    assert client.get("/api/v1/runs/nope", headers=H).status_code == 404


def test_files_outside_sads_home_are_never_served(
    client: TestClient, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    outside = tmp_path / "private.txt"
    outside.write_text("do not serve\n", encoding="utf-8")
    run_id = add_run(session_factory, outside)
    response = client.get(f"/api/v1/runs/{run_id}/transcript", headers=H)
    assert response.status_code == 404 and "do not serve" not in response.text
    no_file = add_run(session_factory, None)
    assert client.get(f"/api/v1/runs/{no_file}/transcript", headers=H).status_code == 404


def test_gates_and_logs(
    client: TestClient, settings: Settings, session_factory: sessionmaker[Session]
) -> None:
    log = settings.logs_dir / "gates" / "t" / "unit.log"
    log.parent.mkdir(parents=True)
    log.write_text("$ pytest\n3 passed\n", encoding="utf-8")
    with write_session(session_factory) as s:
        gate = GateResult(
            gate="unit",
            command="pytest",
            status=GateStatus.PASSED,
            commit_sha="c" * 40,
            log_path=str(log),
            log_sha256="0" * 64,
        )
        s.add(gate)
        s.commit()
        gate_id = gate.id
    (row,) = client.get("/api/v1/gates", headers=H).json()
    assert row["gate"] == "unit" and row["status"] == "passed" and row["log_sha256"] == "0" * 64
    text = client.get(f"/api/v1/gates/{gate_id}/log", headers=H).json()["entries"][0]["text"]
    assert "3 passed" in text


def test_audit_list_filters(client: TestClient, session_factory: sessionmaker[Session]) -> None:
    with write_session(session_factory) as s:
        append_audit(
            s,
            actor="agent:x",
            action="tool:Bash",
            decision=AuditDecision.DENY,
            target="git push",
            reason="pushing is reserved",
        )
        append_audit(
            s, actor="agent:x", action="tool:Read", decision=AuditDecision.ALLOW, target="src/a.py"
        )
        s.commit()
    rows = client.get("/api/v1/audit", headers=H).json()
    assert [r["seq"] for r in rows] == [2, 1]
    denied = client.get("/api/v1/audit", params={"decision": "deny"}, headers=H).json()
    assert [r["target"] for r in denied] == ["git push"]
    older = client.get("/api/v1/audit", params={"before": 2}, headers=H).json()
    assert [r["seq"] for r in older] == [1]


def test_costs_aggregate_by_day_and_model(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    add_run(session_factory, None, cost_estimate=0.25, tokens_in=100, tokens_out=10)
    add_run(
        session_factory, None, cost_estimate=0.5, tokens_in=50, tokens_out=5, cost_is_estimate=False
    )
    data = client.get("/api/v1/costs", headers=H).json()
    (row,) = data["rows"]
    assert row["runs"] == 2 and row["tokens_in"] == 150 and row["cost_usd"] == 0.75
    assert row["estimated"] is True  # at least one figure is an estimate
    assert data["total_usd"] == 0.75


def test_approval_previews(
    client: TestClient, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    repo = make_git_repo(tmp_path / "svc", {"a.txt": "one\n"})
    run_git(repo, "switch", "-q", "-c", "sads/integration/x")
    (repo / "a.txt").write_text("two\n", encoding="utf-8")
    run_git(repo, *GIT_ID, "commit", "-qam", "change")
    commit = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    with write_session(session_factory) as s:
        project = Project(name="svc", repo_path=str(repo))
        s.add(project)
        s.flush()
        mission = Mission(project_id=project.id, goal="g")
        s.add(mission)
        s.flush()
        merge = Approval(
            project_id=project.id,
            mission_id=mission.id,
            kind=ApprovalKind.MERGE_PROTECTED,
            requested_by="user:x",
            payload={"commit": commit, "target": "main"},
        )
        command = Approval(
            project_id=project.id,
            kind=ApprovalKind.DESTRUCTIVE_COMMAND,
            requested_by="agent:x",
            payload={"command": "git reset --hard HEAD"},
        )
        s.add_all([merge, command])
        s.commit()
        merge_id, command_id = merge.id, command.id
    preview = client.get(f"/api/v1/approvals/{merge_id}/preview", headers=H).json()
    assert "a.txt" in preview["stat"] and "-one" in preview["diff"] and "+two" in preview["diff"]
    assert preview["diff_truncated"] is False
    cmd = client.get(f"/api/v1/approvals/{command_id}/preview", headers=H).json()
    assert cmd["command"] == "git reset --hard HEAD" and cmd["diff"] == ""


def emit(sf: sessionmaker[Session], topic: str) -> None:
    with write_session(sf) as s:
        record_event(s, topic, {"n": topic})
        s.commit()


def test_socket_streams_events_from_the_database(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    emit(session_factory, "old.event")
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"token": TOKEN})
        ready = ws.receive_json()
        assert ready["type"] == "ready" and ready["after"] >= 1  # starts after existing events
        emit(session_factory, "task.state_changed")
        event = ws.receive_json()
        assert event["type"] == "event" and event["topic"] == "task.state_changed"
        last = event["seq"]
    emit(session_factory, "while.away")
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json({"token": TOKEN, "after": last})
        assert ws.receive_json()["type"] == "ready"
        assert ws.receive_json()["topic"] == "while.away"  # resumed where it left off


@pytest.mark.parametrize("hello", [{"token": "wrong"}, {"after": 0}, ["x"]])
def test_socket_rejects_bad_credentials(client: TestClient, hello: object) -> None:
    with client.websocket_connect("/api/v1/ws") as ws:
        ws.send_json(hello)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 4401
