from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from sads.api.app import create_app
from sads.core.enums import TaskState
from sads.core.settings import Settings
from sads.db.models import Project
from sads.db.session import create_db_engine
from sads.orchestrator.state_machine import transition
from sads.security.tokens import load_or_create_api_token
from tests.conftest import make_task

TOKEN = "t" * 43


@pytest.fixture
def client(settings: Settings, engine: Engine) -> TestClient:
    return TestClient(create_app(settings, engine=engine, token=TOKEN))


def auth(token: str = TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_livez_is_public_and_minimal(client: TestClient) -> None:
    response = client.get("/livez")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    "headers",
    [{}, auth("wrong-token"), {"Authorization": f"Basic {TOKEN}"}, {"Authorization": TOKEN}],
    ids=["none", "wrong", "basic-scheme", "no-scheme"],
)
def test_api_requires_valid_bearer_token(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get("/api/v1/health", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_health_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers=auth())
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok", body
    assert set(body["checks"]) == {"database", "schema", "disk"}


def test_health_degraded_when_schema_missing(settings: Settings) -> None:
    raw = create_db_engine(settings.effective_database_url)  # never migrated
    try:
        client = TestClient(create_app(settings, engine=raw, token=TOKEN))
        body = client.get("/api/v1/health", headers=auth()).json()
    finally:
        raw.dispose()
    assert body["status"] == "degraded"
    assert body["checks"]["schema"]["ok"] is False
    assert "sads db upgrade" in body["checks"]["schema"]["detail"]


def test_events_replay_from_cursor(client: TestClient, session: Session, project: Project) -> None:
    task = make_task(session, project, state=TaskState.READY)
    transition(session, task, TaskState.RUNNING, actor="sads")
    transition(session, task, TaskState.GATING, actor="sads")
    session.commit()

    events = client.get("/api/v1/events", headers=auth()).json()
    assert [e["payload"]["to"] for e in events] == ["running", "gating"]

    after_first = client.get(
        "/api/v1/events", params={"after": events[0]["seq"]}, headers=auth()
    ).json()
    assert [e["payload"]["to"] for e in after_first] == ["gating"]

    other = client.get("/api/v1/events", params={"project_id": "other"}, headers=auth()).json()
    assert other == []

    transition(session, task, TaskState.REVIEW, actor="sads")
    session.commit()
    last_two = client.get(
        "/api/v1/events", params={"latest": True, "limit": 2}, headers=auth()
    ).json()
    assert [e["payload"]["to"] for e in last_two] == ["gating", "review"]


def test_openapi_does_not_expose_livez(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert "/livez" not in paths
    assert "/api/v1/health" in paths


# --- token storage -------------------------------------------------------------------


def test_token_created_once_and_reused(settings: Settings) -> None:
    first = load_or_create_api_token(settings)
    second = load_or_create_api_token(settings)
    assert first == second
    assert len(first) >= 32
    assert (settings.config_dir / "api_token").read_text(encoding="utf-8") == first


def test_token_env_override(monkeypatch: pytest.MonkeyPatch, isolated_env: Path) -> None:
    monkeypatch.setenv("SADS_API_TOKEN", "x" * 40)
    assert load_or_create_api_token(Settings()) == "x" * 40


def test_short_env_token_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SADS_API_TOKEN", "short")
    with pytest.raises(ValueError, match="at least"):
        load_or_create_api_token(Settings())


def test_committed_openapi_document_matches_the_code() -> None:
    from sads.api.export import render

    committed = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"
    assert committed.read_text(encoding="utf-8") == render(), (
        "docs/api/openapi.json is stale: uv run python -m sads.api.export docs/api/openapi.json"
    )


def test_a_login_code_is_exchanged_once_for_the_token(
    client: TestClient, settings: Settings
) -> None:
    from sads.security.login_codes import create_login_code

    code = create_login_code(settings)
    first = client.post("/api/v1/auth/exchange", json={"code": code})
    assert first.status_code == 200
    assert first.json() == {"token": TOKEN}
    assert first.headers["cache-control"] == "no-store"
    again = client.post("/api/v1/auth/exchange", json={"code": code})
    assert again.status_code == 401
    assert client.post("/api/v1/auth/exchange", json={"code": "guess"}).status_code == 401
    assert client.post("/api/v1/auth/exchange", json={"code": ""}).status_code == 422
