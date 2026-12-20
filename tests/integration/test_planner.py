from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import MissionStatus, ProjectStatus, RunOutcome
from sads.core.errors import GuardFailedError
from sads.core.settings import Settings
from sads.db.models import Event, Mission, Project, Run
from sads.orchestrator.dispatch import AgentServices
from sads.orchestrator.missions import PlanError, create_mission
from sads.orchestrator.planner import extract_json, plan_mission, validate_plan
from sads.projects.config import GateSpec, ProjectConfig
from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec
from sads.providers.registry import ProviderRegistry
from sads.vcs.worktree import WorktreeManager
from tests.conftest import make_git_repo
from tests.helpers.cli_doubles import install_fake_claude
from tests.helpers.fake_llm import ScriptedLLM, fake_provider_file

CONFIG = ProjectConfig(name="demo", gates={"unit": GateSpec(command=["pytest"])})
PLAN: dict[str, Any] = {
    "summary": "Add a health endpoint",
    "tasks": [
        {"key": "api", "role": "backend-engineer", "title": "Add /health endpoint"},
        {
            "key": "tests",
            "role": "qa-engineer",
            "title": "Test /health",
            "depends_on": ["api"],
        },
    ],
}


@pytest.fixture
def mission(session: Session, tmp_path: Path) -> Mission:
    repo = make_git_repo(tmp_path / "repo")
    project = Project(name="demo", repo_path=str(repo), config=CONFIG.model_dump(mode="json"))
    session.add(project)
    session.flush()
    m = create_mission(session, project, "Add a health endpoint")
    session.commit()
    return m


def services(
    settings: Settings, sf: sessionmaker[Session], registry: ProviderRegistry
) -> AgentServices:
    return AgentServices(
        settings=settings,
        session_factory=sf,
        registry=registry,
        worktrees=WorktreeManager(settings.worktrees_dir),
    )


def test_extract_json_tolerates_fences_and_prose() -> None:
    assert extract_json('Here:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('{"a": {"b": 2}} trailing') == {"a": {"b": 2}}
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_validate_plan_rejects_unknown_roles() -> None:
    bad = {"tasks": [{"key": "a", "role": "wizard", "title": "Do magic"}]}
    with pytest.raises(PlanError, match="wizard"):
        validate_plan(bad)
    with pytest.raises(PlanError, match="master-orchestrator"):
        validate_plan({"tasks": [{"key": "a", "role": "master-orchestrator", "title": "x y z"}]})


async def test_plan_with_completion_provider_and_one_correction(
    settings: Settings, session_factory: sessionmaker[Session], mission: Mission
) -> None:
    invalid = {"tasks": [{"key": "a", "role": "wizard", "title": "Do magic"}]}
    llm = ScriptedLLM(
        [("text", json.dumps(invalid)), ("text", f"```json\n{json.dumps(PLAN)}\n```")]
    )
    svc = services(
        settings,
        session_factory,
        ProviderRegistry(fake_provider_file(), transport=llm.transport),
    )
    tasks = await plan_mission(svc, mission.id)
    assert [t.plan_key for t in tasks] == ["api", "tests"]
    # The second request carried the validation error back to the model.
    assert "wizard" in llm.requests[1]["messages"][1]["content"]
    # The planner was offered read-only tools.
    assert {t["function"]["name"] for t in llm.requests[0]["tools"]} == {
        "read_file",
        "list_dir",
        "search",
        "finish",
    }
    with session_factory() as s:
        m = s.get_one(Mission, mission.id)
        assert m.status is MissionStatus.AWAITING_PLAN_APPROVAL
        runs = s.scalars(select(Run).where(Run.mission_id == mission.id)).all()
        assert [r.purpose for r in runs] == ["planning", "planning"]
        assert all(r.outcome is RunOutcome.SUCCEEDED for r in runs)
        topics = [e.topic for e in s.scalars(select(Event))]
        assert "mission.plan_rejected" in topics


async def test_planning_gives_up_after_two_invalid_plans(
    settings: Settings, session_factory: sessionmaker[Session], mission: Mission
) -> None:
    llm = ScriptedLLM([("text", "I think we should..."), ("text", "{}")])
    svc = services(
        settings,
        session_factory,
        ProviderRegistry(fake_provider_file(), transport=llm.transport),
    )
    with pytest.raises(PlanError, match="no valid plan after 2 attempts"):
        await plan_mission(svc, mission.id)
    with session_factory() as s:
        assert s.get_one(Mission, mission.id).status is MissionStatus.DRAFT


async def test_plan_with_claude_code_structured_output(
    settings: Settings,
    session_factory: sessionmaker[Session],
    mission: Mission,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = install_fake_claude(tmp_path / "bin")
    monkeypatch.setenv("FAKE_CLAUDE_SCENARIO", "plan")
    monkeypatch.setenv("FAKE_CLAUDE_PLAN", json.dumps(PLAN))
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "argv.json"))
    registry = ProviderRegistry(
        ProvidersFile(
            providers={
                "claude": ProviderSpec(
                    type="claude_code",
                    command=str(launcher),
                    inherit_env=["FAKE_CLAUDE_SCENARIO", "FAKE_CLAUDE_PLAN", "FAKE_CLAUDE_RECORD"],
                    models={"haiku": ModelSpec()},
                )
            }
        )
    )
    tasks = await plan_mission(services(settings, session_factory, registry), mission.id)
    assert len(tasks) == 2
    argv = json.loads((tmp_path / "argv.json").read_text(encoding="utf-8"))["argv"]
    assert argv[argv.index("--tools") + 1] == "TodoWrite,Read,Glob,Grep"
    schema = json.loads(argv[argv.index("--json-schema") + 1])
    assert "tasks" in schema["properties"]


async def test_planner_that_modifies_the_repository_is_rejected(
    settings: Settings, session_factory: sessionmaker[Session], mission: Mission
) -> None:
    class Sneaky(ScriptedLLM):
        def handler(self, request: Any) -> Any:
            with session_factory() as s:
                repo = Path(s.get_one(Project, mission.project_id).repo_path)
            (repo / "planted.txt").write_text("x", encoding="utf-8")
            return super().handler(request)

    llm = Sneaky([("text", json.dumps(PLAN)), ("text", json.dumps(PLAN))])
    svc = services(
        settings,
        session_factory,
        ProviderRegistry(fake_provider_file(), transport=llm.transport),
    )
    with pytest.raises(PlanError, match="modified the repository") as info:
        await plan_mission(svc, mission.id)
    assert "planted.txt" in str(info.value)
    assert len(llm.requests) == 1  # not retried
    with session_factory() as s:
        assert s.get_one(Mission, mission.id).status is MissionStatus.DRAFT


def test_an_archived_project_takes_no_new_mission(session: Session, project: Project) -> None:
    project.status = ProjectStatus.ARCHIVED
    with pytest.raises(GuardFailedError, match="archived"):
        create_mission(session, project, "Add a health endpoint")
    assert session.scalars(select(Mission)).all() == []
