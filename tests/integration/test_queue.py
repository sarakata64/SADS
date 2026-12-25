"""Mission queue and roadmaps: missions that start one after another, and the missions
the Project Manager proposes from a specification."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.api.app import create_app
from sads.cli import app as cli
from sads.core.enums import MissionStatus, ProjectStatus, QueueItemStatus, RoadmapStatus
from sads.core.errors import GuardFailedError
from sads.core.settings import Settings
from sads.db.models import AuditEvent, Event, Mission, Project, QueuedMission, Roadmap, Run
from sads.db.types import utcnow
from sads.notify.messages import notice_for
from sads.orchestrator.control import set_paused
from sads.orchestrator.dispatch import AgentServices
from sads.orchestrator.missions import cancel_mission
from sads.orchestrator.queue import (
    QueueError,
    QueueRunner,
    add_goals,
    edit_item,
    queue_state,
    remove_item,
    start_due,
)
from sads.orchestrator.roadmap import (
    RoadmapError,
    approve_roadmap,
    check_spec_path,
    edit_roadmap,
    propose_roadmap,
    reject_roadmap,
    request_roadmap,
)
from sads.projects.config import GateSpec, ProjectConfig
from sads.providers.registry import ProviderRegistry
from sads.vcs.worktree import WorktreeManager
from tests.conftest import make_git_repo
from tests.helpers.fake_llm import ScriptedLLM, fake_provider_file

TOKEN = "q" * 43
H = {"Authorization": f"Bearer {TOKEN}"}
ME = "user:owner"
CONFIG = ProjectConfig(name="shop", gates={"unit": GateSpec(command=["pytest"])})
SPEC = "# Shop\n\n## Phase 1\nDesign documents.\n\n## Phase 2\nThe catalogue API.\n"
PLAN: dict[str, Any] = {
    "tasks": [{"key": "doc", "role": "documentation-agent", "title": "Write the design document"}]
}
ROADMAP: dict[str, Any] = {
    "summary": "Two phases, as the specification asks.",
    "missions": [
        {
            "title": "Design documents",
            "goal": "Write ARCHITECTURE.md as docs/SPEC.md section 'Phase 1' asks.",
            "phase": "Phase 1",
        },
        {
            "title": "Catalogue API",
            "goal": "Build the catalogue API described in docs/SPEC.md 'Phase 2', with tests.",
            "phase": "Phase 2",
        },
    ],
}


@pytest.fixture
def shop(session: Session, tmp_path: Path) -> Project:
    repo = make_git_repo(tmp_path / "shop", {"README.md": "# shop\n", "docs/SPEC.md": SPEC})
    project = Project(name="shop", repo_path=str(repo), config=CONFIG.model_dump(mode="json"))
    session.add(project)
    session.commit()
    return project


def agent_services(
    settings: Settings, sf: sessionmaker[Session], llm: ScriptedLLM
) -> AgentServices:
    return AgentServices(
        settings=settings,
        session_factory=sf,
        registry=ProviderRegistry(fake_provider_file(), transport=llm.transport),
        worktrees=WorktreeManager(settings.worktrees_dir),
    )


def deliver(session: Session, mission_id: str) -> None:
    """What a delivery records (the git side is covered by the delivery tests)."""
    mission = session.get_one(Mission, mission_id)
    mission.status = MissionStatus.COMPLETED
    mission.delivered_commit, mission.delivered_at = "c" * 40, utcnow()
    session.commit()


# --- the queue -------------------------------------------------------------------------


def test_the_queue_starts_one_mission_at_a_time(session: Session, shop: Project) -> None:
    items = add_goals(
        session,
        shop,
        [("Docs", "Write the design documents"), ("", "Build the catalogue API")],
        actor=ME,
    )
    session.commit()
    assert [i.position for i in items] == [10, 20]

    first = start_due(session)
    session.commit()
    assert len(first) == 1
    mission = session.get_one(Mission, first[0])
    assert mission.goal == "Write the design documents" and mission.status is MissionStatus.DRAFT
    started = session.get_one(QueuedMission, items[0].id)
    assert started.status is QueueItemStatus.STARTED and started.mission_id == mission.id

    # The draft holds the queue, whatever state it reaches, until delivered or cancelled.
    assert start_due(session) == []
    state = queue_state(session, shop.id)
    assert state.blocked_by is not None and state.blocked_by.id == mission.id
    assert [i.goal for i in state.waiting] == ["Build the catalogue API"]

    deliver(session, mission.id)
    set_paused(session, True, actor=ME)
    session.commit()
    assert start_due(session) == []  # a person paused scheduling: nothing starts
    set_paused(session, False, actor=ME)
    second = start_due(session)
    session.commit()
    assert session.get_one(Mission, second[0]).goal == "Build the catalogue API"
    cancel_mission(session, session.get_one(Mission, second[0]), actor=ME)
    session.commit()
    assert start_due(session) == []  # nothing left
    topics = [e.topic for e in session.scalars(select(Event))]
    assert topics.count("queue.started") == 2


def test_an_older_open_mission_holds_the_queue(session: Session, shop: Project) -> None:
    from sads.orchestrator.missions import create_mission

    older = create_mission(session, shop, "Something started by hand")
    add_goals(session, shop, [("", "Then this one")], actor=ME)
    session.commit()
    assert start_due(session) == []
    assert queue_state(session, shop.id).blocked_by is older
    cancel_mission(session, older, actor=ME)
    assert len(start_due(session)) == 1


def test_waiting_goals_can_be_moved_changed_and_removed(session: Session, shop: Project) -> None:
    a, b, c = add_goals(
        session, shop, [("", "First goal"), ("", "Second goal"), ("", "Third goal")], actor=ME
    )
    edit_item(session, c.id, actor=ME, index=0)
    edit_item(session, a.id, actor=ME, goal="First goal, reworded", title="  The   first ")
    remove_item(session, b.id, actor=ME)
    waiting = queue_state(session, shop.id).waiting
    assert [(i.title, i.goal) for i in waiting] == [
        ("", "Third goal"),
        ("The first", "First goal, reworded"),
    ]
    with pytest.raises(QueueError, match="short sentence"):
        edit_item(session, a.id, actor=ME, goal="no")
    with pytest.raises(QueueError, match="nothing to add"):
        add_goals(session, shop, [], actor=ME)
    start_due(session)
    with pytest.raises(QueueError, match="already started"):
        remove_item(session, c.id, actor=ME)
    shop.status = ProjectStatus.ARCHIVED
    with pytest.raises(GuardFailedError):
        add_goals(session, shop, [("", "Too late now")], actor=ME)


async def test_the_runner_plans_each_mission_once_the_one_before_is_delivered(
    settings: Settings, session_factory: sessionmaker[Session], shop: Project
) -> None:
    llm = ScriptedLLM([("text", json.dumps(PLAN)), ("text", "no plan"), ("text", "{}")])
    runner = QueueRunner(agent_services(settings, session_factory, llm))
    with session_factory() as s:
        add_goals(
            s,
            s.get_one(Project, shop.id),
            [("", "Write the design documents"), ("", "Build the catalogue API")],
            actor=ME,
        )
        s.commit()

    first = await runner.round()
    with session_factory() as s:
        mission = s.get_one(Mission, first[0])
        assert mission.status is MissionStatus.AWAITING_PLAN_APPROVAL
        assert "Write the design documents" in llm.requests[0]["messages"][1]["content"]
    assert await runner.round() == []  # its plan waits for a person: the queue waits too

    with session_factory() as s:
        deliver(s, first[0])
    second = await runner.round()  # the planner fails twice: the mission stays a draft
    with session_factory() as s:
        assert s.get_one(Mission, second[0]).status is MissionStatus.DRAFT
        topics = [e.topic for e in s.scalars(select(Event))]
        assert "mission.planning_failed" in topics
    assert await runner.round() == []  # and holds the queue until a person acts


async def test_a_planning_cut_short_leaves_a_draft(
    settings: Settings, session_factory: sessionmaker[Session], shop: Project
) -> None:
    began = asyncio.Event()

    async def slow_plan(services: Any, mission_id: str) -> None:
        with session_factory() as s:
            s.get_one(Mission, mission_id).status = MissionStatus.PLANNING
            s.commit()
        began.set()
        await asyncio.sleep(3600)

    runner = QueueRunner(agent_services(settings, session_factory, ScriptedLLM([])), plan=slow_plan)
    with session_factory() as s:
        add_goals(s, s.get_one(Project, shop.id), [("", "Write the documents")], actor=ME)
        s.commit()
    job = asyncio.create_task(runner.round())
    await began.wait()
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    with session_factory() as s:
        mission = s.scalars(select(Mission)).one()
        assert mission.status is MissionStatus.DRAFT


# --- roadmaps --------------------------------------------------------------------------


def test_the_specification_must_be_a_file_of_the_repository(shop: Project, tmp_path: Path) -> None:
    assert check_spec_path(shop, "docs\\SPEC.md") == "docs/SPEC.md"
    (tmp_path / "outside.md").write_text("x", encoding="utf-8")
    for bad, why in [
        ("../outside.md", "path inside the repository"),
        (str(tmp_path / "outside.md"), "path inside the repository"),
        ("C:/Windows/win.ini", "path inside the repository"),
        ("docs/NOPE.md", "no file"),
        ("docs", "no file"),
        (".git/config", "inside the repository"),
        ("", "path inside the repository"),
    ]:
        with pytest.raises(RoadmapError, match=why):
            check_spec_path(shop, bad)


async def test_a_roadmap_is_proposed_from_the_specification_then_queued(
    settings: Settings, session_factory: sessionmaker[Session], shop: Project
) -> None:
    llm = ScriptedLLM([("text", "Here is my idea"), ("text", json.dumps(ROADMAP))])
    services = agent_services(settings, session_factory, llm)
    with session_factory() as s:
        roadmap = request_roadmap(
            s, s.get_one(Project, shop.id), "docs/SPEC.md", actor=ME, instructions="Phase 1-2"
        )
        s.commit()
        with pytest.raises(RoadmapError, match="already being prepared"):
            request_roadmap(s, s.get_one(Project, shop.id), "docs/SPEC.md", actor=ME)

    proposed = await propose_roadmap(services, roadmap.id)
    assert proposed.status is RoadmapStatus.PROPOSED
    prompt = llm.requests[0]["messages"][1]["content"]
    assert "docs/SPEC.md" in prompt and "Phase 1-2" in prompt
    assert "rejected" in llm.requests[1]["messages"][1]["content"]  # feedback on round 2
    assert {t["function"]["name"] for t in llm.requests[0]["tools"]} == {
        "read_file",
        "list_dir",
        "search",
        "finish",
    }

    with session_factory() as s:
        runs = s.scalars(select(Run).where(Run.purpose == "roadmap")).all()
        assert len(runs) == 2 and all(r.mission_id is None for r in runs)
        event = s.scalars(select(Event).where(Event.topic == "roadmap.proposed")).one()
        notice = notice_for(s, event, dashboard_url="http://127.0.0.1:8765")
        assert notice is not None
        assert notice.title == "Missions proposed from docs/SPEC.md"
        assert notice.link == f"http://127.0.0.1:8765/#/queue/{shop.id}"
        assert notice.project == "shop"

        edited = dict(ROADMAP, missions=[*ROADMAP["missions"][:1]])
        edited["missions"][0] = dict(edited["missions"][0], title="Design documents first")
        edit_roadmap(s, roadmap.id, edited)
        with pytest.raises(RoadmapError):
            edit_roadmap(s, roadmap.id, {"missions": []})
        items = approve_roadmap(s, roadmap.id, actor=ME)
        s.commit()
        assert [(i.title, i.roadmap_id) for i in items] == [("Design documents first", roadmap.id)]
        assert s.get_one(Roadmap, roadmap.id).decided_by == ME
        audit = s.scalars(select(AuditEvent).where(AuditEvent.action == "roadmap.approve")).one()
        assert audit.target == "docs/SPEC.md"
        with pytest.raises(RoadmapError, match="only a proposed roadmap"):
            reject_roadmap(s, roadmap.id, actor=ME)


async def test_a_roadmap_that_cannot_be_proposed_is_marked_failed(
    settings: Settings, session_factory: sessionmaker[Session], shop: Project
) -> None:
    llm = ScriptedLLM([("text", "{}"), ("text", json.dumps({"missions": []}))])
    services = agent_services(settings, session_factory, llm)
    with session_factory() as s:
        roadmap = request_roadmap(s, s.get_one(Project, shop.id), "docs/SPEC.md", actor=ME)
        s.commit()
    with pytest.raises(RoadmapError, match="no valid proposal after 2 attempts"):
        await propose_roadmap(services, roadmap.id)
    with session_factory() as s:
        failed = s.get_one(Roadmap, roadmap.id)
        assert failed.status is RoadmapStatus.FAILED and failed.error
        event = s.scalars(select(Event).where(Event.topic == "roadmap.failed")).one()
        notice = notice_for(s, event, dashboard_url="http://x", language="fr")
        assert (
            notice is not None
            and notice.title == "Aucune mission proposée à partir de docs/SPEC.md"
        )
        # Another request may follow at once.
        request_roadmap(s, s.get_one(Project, shop.id), "docs/SPEC.md", actor=ME)
        # A request left behind by a process that died is set aside after two hours.
        stale = s.scalars(select(Roadmap).where(Roadmap.status == RoadmapStatus.PLANNING)).one()
        stale.updated_at = utcnow().replace(year=2000)
        s.flush()
        fresh = request_roadmap(s, s.get_one(Project, shop.id), "docs/SPEC.md", actor=ME)
        assert fresh.status is RoadmapStatus.PLANNING
        assert s.get_one(Roadmap, stale.id).status is RoadmapStatus.FAILED


# --- API and command line ---------------------------------------------------------------


def test_the_api_runs_a_roadmap_and_the_queue(
    settings: Settings, engine: Engine, tmp_path: Path
) -> None:
    llm = ScriptedLLM([("text", json.dumps(ROADMAP))])
    registry = ProviderRegistry(fake_provider_file(), transport=llm.transport)
    app = create_app(settings, engine=engine, token=TOKEN, services={"registry": registry})
    repo = make_git_repo(tmp_path / "svc", {"README.md": "# svc\n", "docs/SPEC.md": SPEC})
    with TestClient(app) as client:
        project = client.post(
            "/api/v1/projects",
            headers=H,
            json={"path": str(repo), "config": {"name": "svc", "gates": {}}},
        ).json()
        base = f"/api/v1/projects/{project['id']}"
        assert client.post(f"{base}/roadmaps", headers=H, json={"spec": "../x"}).status_code == 400
        accepted = client.post(f"{base}/roadmaps", headers=H, json={"spec": "docs/SPEC.md"})
        assert accepted.status_code == 202, accepted.text
        roadmap_id = accepted.json()["id"]
        deadline = time.monotonic() + 30
        shown: dict[str, Any] = {}
        while time.monotonic() < deadline:
            shown = client.get(f"/api/v1/roadmaps/{roadmap_id}", headers=H).json()
            if shown["status"] != "planning":
                break
            client.portal.call(asyncio.sleep, 0.1)  # type: ignore[union-attr]
        assert shown["status"] == "proposed", shown
        assert [m["title"] for m in shown["proposal"]["missions"]] == [
            "Design documents",
            "Catalogue API",
        ]
        assert client.get(f"{base}/roadmaps", headers=H).json()[0]["id"] == roadmap_id
        bad = client.put(f"/api/v1/roadmaps/{roadmap_id}", headers=H, json={"proposal": {}})
        assert bad.status_code == 400
        approved = client.post(f"/api/v1/roadmaps/{roadmap_id}/approve", headers=H)
        assert approved.status_code == 200, approved.text
        queue = approved.json()
        assert [i["title"] for i in queue["waiting"]] == ["Design documents", "Catalogue API"]

        added = client.post(
            f"{base}/queue", headers=H, json={"goals": [{"goal": "Then deploy it to staging"}]}
        )
        assert added.status_code == 201
        last = added.json()["waiting"][-1]
        moved = client.patch(f"/api/v1/queue/{last['id']}", headers=H, json={"index": 0})
        assert moved.json()["waiting"][0]["goal"] == "Then deploy it to staging"
        short = client.patch(f"/api/v1/queue/{last['id']}", headers=H, json={"goal": "no"})
        assert short.status_code == 422
        removed = client.delete(f"/api/v1/queue/{last['id']}", headers=H)
        assert removed.json()["waiting"][0]["title"] == "Design documents"
        assert client.delete(f"/api/v1/queue/{last['id']}", headers=H).status_code == 404
        listed = client.get(f"{base}/queue", headers=H).json()
        assert listed["blocked_by"] is None and listed["paused"] is False
        assert client.get("/api/v1/projects/nope/queue", headers=H).status_code == 404
        assert client.get(f"{base}/queue").status_code == 401


def test_the_command_line_manages_the_queue_and_a_roadmap(
    session: Session, shop: Project, tmp_path: Path
) -> None:
    runner = CliRunner()

    def run(*args: str) -> str:
        result = runner.invoke(cli, list(args))
        assert result.exit_code == 0, result.output
        return result.output

    goals = tmp_path / "goals.txt"
    goals.write_text("Write the design documents\n\nBuild the catalogue API\n", encoding="utf-8")
    out = run("queue", "add", "shop", "Deploy to staging", "--file", str(goals))
    assert "3 added" in out and "Build the catalogue API" in out
    ids = [i.id for i in queue_state(session, shop.id).waiting]
    assert "  1. " in run("queue", "move", ids[2], "1")
    session.rollback()  # end the read snapshot taken before the command ran
    assert queue_state(session, shop.id).waiting[0].id == ids[2]
    assert "removed" in run("queue", "remove", ids[0])
    assert "Deploy to staging" not in run("queue", "list", "shop")
    failed = runner.invoke(cli, ["queue", "add", "shop"])
    assert failed.exit_code == 1 and "give goals" in failed.output

    session.rollback()  # a fresh transaction: the commands above committed
    roadmap = Roadmap(
        project_id=shop.id,
        spec_path="docs/SPEC.md",
        status=RoadmapStatus.PROPOSED,
        proposal=ROADMAP,
    )
    session.add(roadmap)
    session.commit()
    assert "Catalogue API" in run("roadmap", "show", roadmap.id)
    exported = tmp_path / "roadmap.json"
    run("roadmap", "export", roadmap.id, str(exported))
    data = json.loads(exported.read_text(encoding="utf-8"))
    data["missions"] = data["missions"][1:]
    exported.write_text(json.dumps(data), encoding="utf-8")
    assert "Design documents" not in run("roadmap", "edit", roadmap.id, str(exported))
    assert "Catalogue API" in run("roadmap", "approve", roadmap.id)
    again = runner.invoke(cli, ["roadmap", "approve", roadmap.id])
    assert again.exit_code == 1 and "only a proposed roadmap" in again.output


async def test_without_a_provider_the_failures_are_recorded(
    settings: Settings, session_factory: sessionmaker[Session], shop: Project
) -> None:
    services = agent_services(settings, session_factory, ScriptedLLM([]))
    with session_factory() as s:
        project = s.get_one(Project, shop.id)
        project.allowed_providers = ["nobody"]  # no provider may read this project
        roadmap = request_roadmap(s, project, "docs/SPEC.md", actor=ME)
        add_goals(s, project, [("", "Write the design documents")], actor=ME)
        s.commit()
    with pytest.raises(RoadmapError, match="could not run"):
        await propose_roadmap(services, roadmap.id)
    started = await QueueRunner(services).round()
    with session_factory() as s:
        assert s.get_one(Roadmap, roadmap.id).status is RoadmapStatus.FAILED
        mission = s.get_one(Mission, started[0])
        assert mission.status is MissionStatus.DRAFT
        failed = s.scalars(select(Event).where(Event.topic == "mission.planning_failed")).one()
        assert failed.payload["error"]
