from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from sads.api.app import create_app
from sads.core.settings import Settings
from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec, save_providers
from sads.providers.registry import ProviderRegistry
from tests.conftest import make_git_repo
from tests.helpers.cli_doubles import install_fake_claude
from tests.helpers.fake_llm import ScriptedLLM, fake_provider_file

TOKEN = "k" * 43
H = {"Authorization": f"Bearer {TOKEN}"}


def test_list_and_probe_providers(
    settings: Settings, engine: Engine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher = install_fake_claude(tmp_path / "bin")
    save_providers(
        settings.home,
        ProvidersFile(
            providers={
                "claude": ProviderSpec(
                    type="claude_code", command=str(launcher), models={"haiku": ModelSpec()}
                ),
                "api": ProviderSpec(
                    type="anthropic", api_key="env://NOT_SET_ANYWHERE", models={"m": ModelSpec()}
                ),
            }
        ),
    )
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/providers").status_code == 401
    listing = client.get("/api/v1/providers", headers=H).json()
    by_id = {p["id"]: p for p in listing}
    assert by_id["claude"]["models"][0]["verification"] == "unverified"
    assert by_id["api"]["has_api_key"] is True
    # Where the key is (a reference) is shown, so the page can say it; the key never is.
    assert by_id["api"]["api_key_ref"] == "env://NOT_SET_ANYWHERE"
    monkeypatch.setenv("NOT_SET_ANYWHERE", "sk-real-key-value")
    again = client.get("/api/v1/providers", headers=H).text
    assert "sk-real-key-value" not in again

    probe = client.post("/api/v1/providers/claude/models/haiku/test", headers=H)
    assert probe.status_code == 200 and probe.json()["ok"] is True
    listing = client.get("/api/v1/providers", headers=H).json()
    assert {p["id"]: p for p in listing}["claude"]["models"][0]["verification"] == "live-verified"
    assert client.post("/api/v1/providers/claude/models/x/test", headers=H).status_code == 404
    assert client.post("/api/v1/providers/nope/models/x/test", headers=H).status_code == 404


def test_plan_auto_runs_in_background(settings: Settings, engine: Engine, tmp_path: Path) -> None:
    plan = {"tasks": [{"key": "api", "role": "backend-engineer", "title": "Add /health"}]}
    llm = ScriptedLLM([("text", json.dumps(plan))])
    registry = ProviderRegistry(fake_provider_file(), transport=llm.transport)
    app = create_app(settings, engine=engine, token=TOKEN, services={"registry": registry})
    repo = make_git_repo(tmp_path / "svc", {"README.md": "# svc\n"})
    config = {"name": "svc", "gates": {"unit": {"command": ["pytest"]}}}
    with TestClient(app) as client:
        project = client.post(
            "/api/v1/projects", headers=H, json={"path": str(repo), "config": config}
        )
        assert project.status_code == 201, project.text
        mission = client.post(
            f"/api/v1/projects/{project.json()['id']}/missions",
            headers=H,
            json={"goal": "Add a health endpoint"},
        )
        assert mission.status_code == 201, mission.text
        mission = mission.json()
        accepted = client.post(f"/api/v1/missions/{mission['id']}/plan-auto", headers=H)
        assert accepted.status_code == 202
        deadline = time.monotonic() + 30
        status = ""
        while time.monotonic() < deadline:
            status = client.get(f"/api/v1/missions/{mission['id']}", headers=H).json()["status"]
            if status == "awaiting_plan_approval":
                break
            client.portal.call(asyncio.sleep, 0.1)  # type: ignore[union-attr]
        assert status == "awaiting_plan_approval"
        again = client.post(f"/api/v1/missions/{mission['id']}/plan-auto", headers=H)
        assert again.status_code == 400


def test_a_paused_provider_is_shown_and_can_be_resumed(
    settings: Settings, engine: Engine, tmp_path: Path
) -> None:
    from sqlalchemy.orm import sessionmaker

    from sads.core.enums import TaskState
    from sads.db.models import Project, Task
    from sads.orchestrator.provider_pause import pause_provider
    from sads.providers.availability import PauseReason

    save_providers(settings.home, fake_provider_file())
    factory = sessionmaker(engine, expire_on_commit=False)
    with factory() as s:
        project = Project(name="demo", repo_path=str(tmp_path))
        s.add(project)
        s.flush()
        waiting = Task(
            project_id=project.id,
            role="backend-engineer",
            title="t",
            spec="",
            state=TaskState.RETRY_WAIT,
            last_error="waiting for provider fake: no credit or quota left on the account",
        )
        s.add(waiting)
        pause_provider(s, "fake", PauseReason.CREDIT, 900, "credit balance is too low")
        s.commit()

    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    [fake] = client.get("/api/v1/providers", headers=H).json()
    assert fake["paused"]["reason"] == "credit"
    assert fake["paused"]["label"] == "no credit or quota left on the account"

    assert client.post("/api/v1/providers/nope/resume", headers=H).status_code == 404
    resumed = client.post("/api/v1/providers/fake/resume", headers=H)
    assert resumed.status_code == 200 and resumed.json() == {"woken": 1}
    assert client.get("/api/v1/providers", headers=H).json()[0]["paused"] is None
    with factory() as s:
        assert s.get_one(Task, waiting.id).state is TaskState.READY
