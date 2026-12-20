from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from sads.api.app import create_app
from sads.core.settings import Settings
from tests.conftest import make_git_repo

TOKEN = "k" * 43
H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def client(settings: Settings, engine: Engine) -> TestClient:
    return TestClient(create_app(settings, engine=engine, token=TOKEN))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_git_repo(
        tmp_path / "webshop",
        {"pyproject.toml": "[tool.ruff]\n", "tests/test_x.py": "def test(): pass\n"},
    )


def _plan() -> dict[str, Any]:
    return {
        "summary": "health endpoint",
        "tasks": [
            {
                "key": "design",
                "role": "software-architect",
                "title": "Design it",
                "kind": "analysis",
            },
            {
                "key": "api",
                "role": "backend-engineer",
                "title": "Build it",
                "depends_on": ["design"],
            },
        ],
    }


def test_full_project_mission_flow(client: TestClient, repo: Path) -> None:
    scan = client.post("/api/v1/projects/scan", json={"path": str(repo)}, headers=H)
    assert scan.status_code == 200, scan.text
    proposal = scan.json()["proposed_config"]
    assert scan.json()["stacks"][0]["stack"] == "python"

    created = client.post(
        "/api/v1/projects",
        json={"path": str(repo), "config": proposal, "write_config": True},
        headers=H,
    )
    assert created.status_code == 201, created.text
    assert (repo / ".sads" / "project.yaml").is_file()
    project = created.json()

    mission = client.post(
        f"/api/v1/projects/{project['name']}/missions",
        json={"goal": "Add a health endpoint"},
        headers=H,
    ).json()
    tasks = client.post(f"/api/v1/missions/{mission['id']}/plan", json={"plan": _plan()}, headers=H)
    assert tasks.status_code == 200, tasks.text
    api_task = next(t for t in tasks.json() if t["plan_key"] == "api")
    assert api_task["required_gates"] == ["lint", "unit"]

    approved = client.post(f"/api/v1/missions/{mission['id']}/approve", json={}, headers=H)
    assert approved.json()["status"] == "running"

    detail = client.get(f"/api/v1/tasks/{api_task['id']}", headers=H).json()
    assert len(detail["depends_on"]) == 1

    listed = client.get("/api/v1/tasks", params={"mission_id": mission["id"]}, headers=H).json()
    assert {t["state"] for t in listed} == {"pending"}

    cancelled = client.post(
        f"/api/v1/tasks/{api_task['id']}/cancel", json={"reason": "no"}, headers=H
    )
    assert cancelled.json()["state"] == "cancelled"

    events = client.get("/api/v1/events", params={"project_id": project["id"]}, headers=H).json()
    topics = [e["topic"] for e in events]
    assert topics[:3] == ["project.registered", "mission.created", "mission.plan_attached"]


def test_error_mapping(client: TestClient, repo: Path) -> None:
    assert client.get("/api/v1/projects/nope", headers=H).status_code == 404
    assert client.get("/api/v1/tasks/nope", headers=H).status_code == 404

    # adding without a reviewed config and without a project file is refused
    refused = client.post("/api/v1/projects", json={"path": str(repo)}, headers=H)
    assert refused.status_code == 400
    assert "review" in refused.json()["detail"]

    bad_config = client.post(
        "/api/v1/projects", json={"path": str(repo), "config": {"name": "has space"}}, headers=H
    )
    assert bad_config.status_code == 422

    ok = client.post(
        "/api/v1/projects", json={"path": str(repo), "config": {"name": "webshop"}}, headers=H
    )
    assert ok.status_code == 201
    mission = client.post(
        "/api/v1/projects/webshop/missions", json={"goal": "Do some work"}, headers=H
    ).json()

    cyclic = {
        "tasks": [
            {
                "key": "a",
                "role": "qa-engineer",
                "title": "aaa",
                "depends_on": ["b"],
                "kind": "analysis",
            },
            {
                "key": "b",
                "role": "qa-engineer",
                "title": "bbb",
                "depends_on": ["a"],
                "kind": "analysis",
            },
        ]
    }
    assert (
        client.post(
            f"/api/v1/missions/{mission['id']}/plan", json={"plan": cyclic}, headers=H
        ).status_code
        == 422
    )

    # approving a mission without a plan is a conflict with its state
    assert (
        client.post(f"/api/v1/missions/{mission['id']}/approve", json={}, headers=H).status_code
        == 400
    )


def test_registering_sads_home_is_refused(client: TestClient, settings: Settings) -> None:
    make_git_repo(settings.home / "inner")
    response = client.post(
        "/api/v1/projects",
        json={"path": str(settings.home / "inner"), "config": {"name": "x"}},
        headers=H,
    )
    assert response.status_code == 400
    assert "protected" in response.json()["detail"]


def test_requeue_requires_needs_human_or_blocked(client: TestClient, repo: Path) -> None:
    client.post(
        "/api/v1/projects", json={"path": str(repo), "config": {"name": "webshop"}}, headers=H
    )
    mission = client.post(
        "/api/v1/projects/webshop/missions", json={"goal": "Do some work"}, headers=H
    ).json()
    plan = {"tasks": [{"key": "a", "role": "qa-engineer", "title": "aaa", "kind": "analysis"}]}
    task = client.post(
        f"/api/v1/missions/{mission['id']}/plan", json={"plan": plan}, headers=H
    ).json()[0]
    # Requeue is a human intervention: a PENDING task is not waiting for one.
    response = client.post(f"/api/v1/tasks/{task['id']}/requeue", json={}, headers=H)
    assert response.status_code == 409
    assert "can be requeued" in response.json()["detail"]
