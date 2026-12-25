"""Steering SADS while it runs: pause and size the scheduler, start one, change a
provider's settings, models, key and the routing. Through the scheduler itself, the API
and the CLI."""

from __future__ import annotations

import subprocess
from typing import Any

import keyring
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.api.app import create_app
from sads.api.routes import control as control_routes
from sads.cli import app as cli
from sads.core.enums import TaskState
from sads.core.errors import ConfigurationError, NotFoundError
from sads.core.settings import Settings
from sads.db.models import Project, SchedulerHeartbeat, Task
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.orchestrator.control import scheduling_wish, set_concurrency, set_paused
from sads.orchestrator.dispatch import AgentServices
from sads.orchestrator.scheduler import Lease, Scheduler, SchedulerConfig, StageOutcome
from sads.providers.config import providers_path, save_providers, update_provider
from sads.providers.registry import ProviderRegistry
from sads.vcs.worktree import WorktreeManager
from tests.helpers.fake_llm import fake_provider_file

TOKEN = "k" * 43
H = {"Authorization": f"Bearer {TOKEN}"}
FAST = SchedulerConfig(max_concurrency=4, tick_seconds=0.01, retry_base_seconds=0)


def ready_tasks(session: Session, n: int) -> list[str]:
    project = Project(name="demo", repo_path="/repos/demo", config={"max_parallel_tasks": 8})
    session.add(project)
    session.flush()
    tasks = [
        Task(project_id=project.id, role="backend", title=f"t{i}", state=TaskState.READY)
        for i in range(n)
    ]
    session.add_all(tasks)
    session.commit()
    return [t.id for t in tasks]


async def test_a_paused_scheduler_starts_nothing_until_resumed(
    session_factory: sessionmaker[Session], session: Session
) -> None:
    ids = ready_tasks(session, 2)
    started: list[str] = []

    async def agent(lease: Lease) -> StageOutcome:
        started.append(lease.task_id)
        return StageOutcome.ok(TaskState.GATING)

    with write_session(session_factory) as s:
        set_paused(s, True, actor="user:owner")
        s.commit()
    scheduler = Scheduler(session_factory, {TaskState.READY: agent}, FAST)
    await scheduler.run_until_idle()
    assert started == [] and scheduler.paused

    with write_session(session_factory) as s:
        set_paused(s, False, actor="user:owner")
        s.commit()
    await scheduler.run_until_idle()
    assert sorted(started) == sorted(ids)


async def test_the_wished_concurrency_caps_every_scheduler(
    session_factory: sessionmaker[Session], session: Session
) -> None:
    ready_tasks(session, 4)
    with write_session(session_factory) as s:
        set_concurrency(s, 1, actor="user:owner")
        s.commit()
    scheduler = Scheduler(session_factory, {}, FAST)
    scheduler.handlers[TaskState.READY] = lambda _lease: _never()  # type: ignore[assignment]
    started = await scheduler.tick()
    assert started == 1 and scheduler.limit == 1
    for task in scheduler._running.values():
        task.cancel()
    with write_session(session_factory) as s:
        with pytest.raises(ConfigurationError):
            set_concurrency(s, 0, actor="user:owner")
        set_concurrency(s, None, actor="user:owner")  # back to the scheduler's own setting
        s.commit()
        assert scheduling_wish(s).concurrency is None


async def _never() -> StageOutcome:
    import asyncio

    await asyncio.sleep(3600)
    return StageOutcome.ok(TaskState.GATING)


def test_the_api_pauses_sizes_and_starts_the_scheduler(
    settings: Settings,
    engine: Engine,
    session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spawned: list[list[str]] = []

    class Recorder:
        def __init__(self, argv: list[str], **_kw: Any) -> None:
            spawned.append(argv)

        def poll(self) -> int | None:
            return None

    monkeypatch.setattr(control_routes.subprocess, "Popen", Recorder)
    monkeypatch.setattr(subprocess, "Popen", Recorder)
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/scheduler").status_code == 401

    state = client.get("/api/v1/scheduler", headers=H).json()
    assert state["running"] is False and state["paused"] is False
    assert state["default_concurrency"] == settings.max_concurrency

    paused = client.post("/api/v1/scheduler/pause", headers=H).json()
    assert paused["paused"] is True and paused["paused_by"] == settings.human_actor
    sized = client.put("/api/v1/scheduler/concurrency", headers=H, json={"value": 3}).json()
    assert sized["concurrency"] == 3
    too_many = client.put("/api/v1/scheduler/concurrency", headers=H, json={"value": 99})
    assert too_many.status_code == 422

    started = client.post("/api/v1/scheduler/start", headers=H)
    assert started.status_code == 200, started.text
    assert spawned and spawned[0][-1] == "run"
    assert started.json()["paused"] is False  # starting also resumes
    assert started.json()["started_from_dashboard"] is True

    with session_factory() as s:  # a scheduler now beats: a second start is refused
        s.add(SchedulerHeartbeat(worker_id="h|1|1|x", host="h", pid=1, seen_at=utcnow()))
        s.commit()
    assert client.post("/api/v1/scheduler/start", headers=H).status_code == 409
    assert len(spawned) == 1


PROVIDERS = """# my providers
version: 1
providers:
  fake:
    type: openai_compat
    base_url: http://llm.test/v1
    data_location: local
    max_retries: 0
    models:
      m1: {capabilities: [tool_use, structured_output], rank: 10}
"""


def test_a_provider_switch_and_budget_change_in_place(settings: Settings) -> None:
    path = providers_path(settings.home)
    path.write_text(PROVIDERS, encoding="utf-8")
    config = update_provider(settings.home, "fake", daily_budget_usd=2.5)
    assert config.providers["fake"].daily_budget_usd == 2.5
    written = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert written["providers"]["fake"]["base_url"] == "http://llm.test/v1"  # the rest is kept
    assert (path.parent / "providers.yaml.bak").read_text(encoding="utf-8") == PROVIDERS

    config = update_provider(settings.home, "fake", enabled=False, daily_budget_usd=None)
    assert config.providers["fake"].enabled is False
    assert config.providers["fake"].daily_budget_usd is None
    with pytest.raises(NotFoundError):
        update_provider(settings.home, "nope", enabled=True)
    before = path.read_text(encoding="utf-8")
    with pytest.raises(ConfigurationError):
        update_provider(settings.home, "fake", daily_budget_usd=-1)
    assert path.read_text(encoding="utf-8") == before  # an invalid change writes nothing


def test_a_running_scheduler_picks_up_a_changed_provider(
    settings: Settings, session_factory: sessionmaker[Session]
) -> None:
    save_providers(settings.home, fake_provider_file())
    services = AgentServices(
        settings=settings,
        session_factory=session_factory,
        registry=ProviderRegistry(fake_provider_file()),
        worktrees=WorktreeManager(settings.worktrees_dir),
    )
    assert services.router().registry.spec("fake").daily_budget_usd is None
    import os
    import time

    update_provider(settings.home, "fake", daily_budget_usd=0.0)
    path = providers_path(settings.home)
    stamp = time.time() + 5  # a coarse file clock must still see a change
    os.utime(path, (stamp, stamp))
    assert services.router().registry.spec("fake").daily_budget_usd == 0.0

    path.write_text("providers: [not, valid]\n", encoding="utf-8")
    os.utime(path, (stamp + 5, stamp + 5))
    assert services.router().registry.spec("fake").daily_budget_usd == 0.0  # last good one


def test_the_api_changes_a_provider(settings: Settings, engine: Engine) -> None:
    providers_path(settings.home).write_text(PROVIDERS, encoding="utf-8")
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    changed = client.patch("/api/v1/providers/fake", headers=H, json={"daily_budget_usd": 1.5})
    assert {k: changed.json()[k] for k in ("id", "enabled", "daily_budget_usd")} == {
        "id": "fake",
        "enabled": True,
        "daily_budget_usd": 1.5,
    }
    off = client.patch("/api/v1/providers/fake", headers=H, json={"enabled": False})
    assert off.json()["enabled"] is False and off.json()["daily_budget_usd"] == 1.5
    cleared = client.patch("/api/v1/providers/fake", headers=H, json={"daily_budget_usd": None})
    assert cleared.json()["daily_budget_usd"] is None
    assert client.patch("/api/v1/providers/nope", headers=H, json={}).status_code == 404
    listing = client.get("/api/v1/providers", headers=H).json()
    assert listing[0]["enabled"] is False


def test_the_cli_pauses_and_sizes_the_scheduler(engine: Engine, settings: Settings) -> None:
    runner = CliRunner()
    paused = runner.invoke(cli, ["scheduler", "pause"])
    assert paused.exit_code == 0, paused.output
    assert "PAUSED by" in paused.output and "not running" in paused.output
    sized = runner.invoke(cli, ["scheduler", "concurrency", "3"])
    assert "concurrency: 3" in sized.output
    resumed = runner.invoke(cli, ["scheduler", "resume"])
    assert "scheduling:  on" in resumed.output
    assert "concurrency: 3" in resumed.output

    providers_path(settings.home).write_text(PROVIDERS, encoding="utf-8")
    budget = runner.invoke(cli, ["provider", "set", "fake", "--budget", "2"])
    assert budget.exit_code == 0 and "daily budget $2.00" in budget.output
    nothing = runner.invoke(cli, ["provider", "set", "fake"])
    assert nothing.exit_code == 1 and "nothing to change" in nothing.output


@pytest.fixture
def keychain(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    """An in-memory keychain: tests never write to the real one."""
    store: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: store.__setitem__((s, n), v))
    monkeypatch.setattr(keyring, "get_password", lambda s, n: store.get((s, n)))

    def delete(s: str, n: str) -> None:
        store.pop((s, n))

    monkeypatch.setattr(keyring, "delete_password", delete)
    return store


def test_the_dashboard_edits_a_provider_its_key_models_and_the_routing(
    settings: Settings, engine: Engine, keychain: dict[tuple[str, str], str]
) -> None:
    path = providers_path(settings.home)
    path.write_text(PROVIDERS, encoding="utf-8")
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    url = "/api/v1/providers/fake"

    # Address, timeout and the key itself: the key goes to the keychain, never the file.
    secret = "sk-test-" + "x" * 24
    changed = client.patch(
        url, headers=H, json={"base_url": "http://llm2.test/v1", "timeout_s": 90, "api_key": secret}
    )
    assert changed.status_code == 200, changed.text
    view = changed.json()
    assert view["base_url"] == "http://llm2.test/v1" and view["timeout_s"] == 90
    assert view["api_key_ref"] == "secret://provider-fake" and secret not in changed.text
    assert keychain == {("sads", "provider-fake"): secret}
    assert secret not in path.read_text(encoding="utf-8")
    assert "base_url: http://llm.test/v1" in (path.parent / "providers.yaml.bak").read_text(
        encoding="utf-8"
    )

    # An invalid change writes nothing and stores no key.
    before = path.read_text(encoding="utf-8")
    bad = client.patch(url, headers=H, json={"base_url": None, "api_key": "sk-other"})
    assert bad.status_code == 400 and "base_url" in bad.json()["detail"]
    assert path.read_text(encoding="utf-8") == before
    assert keychain == {("sads", "provider-fake"): secret}
    literal = client.patch(url, headers=H, json={"api_key_ref": "sk-literal"})
    assert literal.status_code == 400 and "reference" in literal.json()["detail"]
    both = client.patch(url, headers=H, json={"api_key": "a", "api_key_ref": "env://X"})
    assert both.status_code == 400

    # To an environment variable: the key SADS kept is forgotten; null removes the key.
    moved = client.patch(url, headers=H, json={"api_key_ref": "env://FAKE_KEY"}).json()
    assert moved["api_key_ref"] == "env://FAKE_KEY" and keychain == {}
    none = client.patch(url, headers=H, json={"api_key_ref": None}).json()
    assert none["api_key_ref"] is None and none["has_api_key"] is False

    # Models: add one with prices, change it, remove it; the last one stays.
    added = client.post(
        f"{url}/models",
        headers=H,
        json={
            "name": "org/m2",
            "capabilities": ["tool_use"],
            "rank": 5,
            "input_per_mtok": 1,
            "output_per_mtok": 4,
        },
    )
    assert added.status_code == 200, added.text
    m2 = next(m for m in added.json()["models"] if m["name"] == "org/m2")
    assert m2["pricing"] == {"input_per_mtok": 1.0, "output_per_mtok": 4.0}
    assert m2["runtime"] == "sads_agent" and m2["declared"] == ["tool_use"]
    half = client.post(f"{url}/models", headers=H, json={"name": "m3", "input_per_mtok": 1})
    assert half.status_code == 400
    again = client.post(f"{url}/models", headers=H, json={"name": "org/m2", "rank": 1}).json()
    assert next(m for m in again["models"] if m["name"] == "org/m2")["pricing"] is None
    gone = client.delete(f"{url}/models/org/m2", headers=H).json()
    assert [m["name"] for m in gone["models"]] == ["m1"]
    last = client.delete(f"{url}/models/m1", headers=H)
    assert last.status_code == 400 and "at least one model" in last.json()["detail"]
    assert client.delete(f"{url}/models/nope", headers=H).status_code == 404

    # Routing.
    routing = client.put(
        "/api/v1/providers/routing",
        headers=H,
        json={"strategy": "cost", "preferences": ["fake/m1"], "require_verified": True},
    ).json()
    assert routing["routing"]["strategy"] == "cost"
    assert routing["routing"]["preferences"] == ["fake/m1"]
    assert "tool_use" in routing["capabilities"] and "openai_compat" in routing["types"]
    wrong = client.put("/api/v1/providers/routing", headers=H, json={"strategy": "fastest"})
    assert wrong.status_code == 422

    # A new provider with its first model and a typed key; then removed with its key.
    new = client.post(
        "/api/v1/providers",
        headers=H,
        json={
            "id": "local",
            "type": "openai_compat",
            "base_url": "http://127.0.0.1:11434/v1",
            "data_location": "local",
            "api_key": "ollama-key",
            "model": {"name": "qwen", "capabilities": ["tool_use"]},
        },
    )
    assert new.status_code == 201, new.text
    assert new.json()["api_key_ref"] == "secret://provider-local"
    assert keychain == {("sads", "provider-local"): "ollama-key"}
    dup = client.post(
        "/api/v1/providers",
        headers=H,
        json={"id": "local", "type": "anthropic", "model": {"name": "x"}},
    )
    assert dup.status_code == 400
    invalid = client.post(
        "/api/v1/providers",
        headers=H,
        json={"id": "remote", "type": "openai_compat", "api_key": "k", "model": {"name": "x"}},
    )
    assert invalid.status_code == 400 and keychain == {("sads", "provider-local"): "ollama-key"}
    client.put("/api/v1/providers/routing", headers=H, json={"preferences": ["local", "fake"]})
    listing = client.delete("/api/v1/providers/local", headers=H).json()
    assert [p["id"] for p in listing] == ["fake"] and keychain == {}
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["routing"]["preferences"] == ["fake"]
    assert client.delete("/api/v1/providers/local", headers=H).status_code == 404


def test_the_cli_changes_a_provider_address_and_key(
    settings: Settings, engine: Engine, keychain: dict[tuple[str, str], str]
) -> None:
    providers_path(settings.home).write_text(PROVIDERS, encoding="utf-8")
    runner = CliRunner()
    out = runner.invoke(
        cli,
        [
            "provider",
            "set",
            "fake",
            "--base-url",
            "http://llm3.test/v1",
            "--timeout",
            "60",
            "--key",
        ],
        input="sk-typed\n",
    )
    assert out.exit_code == 0, out.output
    assert "sk-typed" not in out.output and "secret://provider-fake" in out.output
    assert keychain == {("sads", "provider-fake"): "sk-typed"}
    spec = yaml.safe_load(providers_path(settings.home).read_text(encoding="utf-8"))
    assert spec["providers"]["fake"]["base_url"] == "http://llm3.test/v1"
    back = runner.invoke(cli, ["provider", "set", "fake", "--key-ref", "env://FAKE_KEY"])
    assert back.exit_code == 0 and keychain == {}
    bad = runner.invoke(cli, ["provider", "set", "fake", "--base-url", ""])
    assert bad.exit_code == 1 and "base_url" in bad.output
