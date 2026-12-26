"""The per-task budget chosen in SADS (dashboard, API, CLI), in place of the one written
in the project's .sads/project.yaml, without touching the repository."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.api.app import create_app
from sads.cli import app as cli
from sads.core.errors import ConfigurationError
from sads.core.settings import Settings
from sads.db.models import AuditEvent, Event, Project, Run
from sads.projects.config import ProjectConfig, dump_project_config
from sads.projects.registry import (
    project_config,
    reload_project_config,
    set_task_budget,
    task_budget,
)
from sads.providers.config import Pricing
from sads.providers.registry import ProviderRegistry
from tests.conftest import make_git_repo
from tests.helpers.fake_llm import ScriptedLLM, fake_provider_file
from tests.integration.test_dispatch import run_once, services, start

TOKEN = "b" * 43
H = {"Authorization": f"Bearer {TOKEN}"}
CONFIG = ProjectConfig(name="shop", budget={"per_task_usd": 1.5, "other": 3.0})


@pytest.fixture
def shop(session: Session, tmp_path: Path) -> Project:
    files = {"README.md": "# shop\n", ".sads/project.yaml": dump_project_config(CONFIG)}
    repo = make_git_repo(tmp_path / "shop", files)
    project = Project(name="shop", repo_path=str(repo), config=CONFIG.model_dump(mode="json"))
    session.add(project)
    session.commit()
    return project


def test_the_budget_chosen_in_sads_replaces_the_file(session: Session, shop: Project) -> None:
    assert task_budget(shop) == 1.5
    set_task_budget(session, shop, follow_file=False, per_task_usd=5, actor="user:owner")
    assert task_budget(shop) == 5.0
    assert project_config(shop).budget == {"other": 3.0, "per_task_usd": 5.0}
    set_task_budget(session, shop, follow_file=False, per_task_usd=None, actor="user:owner")
    assert task_budget(shop) is None and shop.budget_override == {}
    assert project_config(shop).budget == {"other": 3.0}
    # Reloading the file does not undo a choice made in SADS.
    Path(shop.repo_path, ".sads/project.yaml").write_text(
        dump_project_config(CONFIG.model_copy(update={"budget": {"per_task_usd": 2.0}})),
        encoding="utf-8",
    )
    assert reload_project_config(session, shop)
    assert task_budget(shop) is None
    set_task_budget(session, shop, follow_file=True, per_task_usd=None, actor="user:owner")
    assert shop.budget_override is None and task_budget(shop) == 2.0
    for wrong in (0, -1, 1000.5):
        with pytest.raises(ConfigurationError):
            set_task_budget(session, shop, follow_file=False, per_task_usd=wrong, actor="x")
    session.commit()

    changes = session.scalars(select(Event).where(Event.topic == "project.budget_changed")).all()
    assert [e.payload["per_task_usd"] for e in changes] == [5.0, None, 2.0]
    audit = session.scalars(select(AuditEvent).where(AuditEvent.action == "project.budget")).all()
    assert [a.reason for a in audit] == [
        "per-task budget: 5 USD",
        "per-task budget: no limit",
        "per-task budget: from .sads/project.yaml",
    ]
    assert {a.actor for a in audit} == {"user:owner"}


async def test_an_agent_session_stops_at_the_budget_chosen_in_sads(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
) -> None:
    from tests.integration.test_dispatch import CONFIG as DEMO

    repo = make_git_repo(tmp_path / "repo", {"README.md": "# demo\n", "src/app.py": "V = 1\n"})
    demo = Project(name="demo", repo_path=str(repo), config=DEMO.model_dump(mode="json"))
    session.add(demo)
    session.commit()
    assert task_budget(demo) is None  # the file sets no limit
    set_task_budget(session, demo, follow_file=False, per_task_usd=0.01, actor="user:owner")
    session.commit()
    task = start(session, demo, "backend-engineer")

    llm = ScriptedLLM([("tools", [("finish", {"summary": "done"})])] * 4)
    svc = services(settings, session_factory, llm)
    priced = fake_provider_file()
    priced.providers["fake"].models["m1"].pricing = Pricing(
        input_per_mtok=1000.0, output_per_mtok=1000.0
    )
    svc.registry = ProviderRegistry(priced, transport=llm.transport)
    await run_once(svc)

    with session_factory() as s:
        run = s.scalars(select(Run).where(Run.task_id == task.id)).first()
        assert run is not None
        assert "budget of $0.01 exceeded" in run.error


def test_the_api_and_the_command_line_set_the_budget(
    settings: Settings, engine: Engine, session: Session, shop: Project
) -> None:
    app = create_app(settings, engine=engine, token=TOKEN)
    with TestClient(app) as client:
        url = "/api/v1/projects/shop/budget"
        out = client.put(url, headers=H, json={"per_task_usd": 4})
        assert out.status_code == 200, out.text
        assert out.json()["budget_override"] == {"per_task_usd": 4.0}
        assert client.put(url, headers=H, json={}).json()["budget_override"] == {}
        assert client.put(url, headers=H, json={"per_task_usd": 0}).status_code == 422
        assert client.put(url, headers=H, json={"per_task_usd": 5000}).status_code == 422
        back = client.put(url, headers=H, json={"follow_file": True})
        assert back.json()["budget_override"] is None
        assert client.get("/api/v1/projects/shop", headers=H).json()["budget_override"] is None
        assert client.put(url, json={}).status_code == 401
        assert client.put("/api/v1/projects/nope/budget", headers=H, json={}).status_code == 404

    runner = CliRunner()

    def run(*args: str) -> str:
        result = runner.invoke(cli, list(args))
        assert result.exit_code == 0, result.output
        return result.output

    assert "1.5 USD (set in .sads/project.yaml)" in run("project", "budget", "shop")
    assert "8 USD (set in SADS)" in run("project", "budget", "shop", "--usd", "8")
    assert "no limit (set in SADS)" in run("project", "budget", "shop", "--unlimited")
    assert "1.5 USD (set in .sads/project.yaml)" in run("project", "budget", "shop", "--from-file")
    both = runner.invoke(cli, ["project", "budget", "shop", "--usd", "2", "--unlimited"])
    assert both.exit_code != 0
    wrong = runner.invoke(cli, ["project", "budget", "shop", "--usd", "0"])
    assert wrong.exit_code == 1 and "between 0 and 1000" in wrong.output
