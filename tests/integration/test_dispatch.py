"""End to end through the scheduler: READY task -> agent in a worktree -> GATING."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import Classification, RunOutcome, TaskState
from sads.core.settings import Settings
from sads.db.models import AuditEvent, Event, Project, Run, Task
from sads.orchestrator.dispatch import AgentServices, AgentStage, CircuitBreaker
from sads.orchestrator.missions import TaskPlan, approve_plan, attach_plan, create_mission
from sads.orchestrator.scheduler import Scheduler, SchedulerConfig
from sads.projects.config import GateSpec, ProjectConfig
from sads.providers.registry import ProviderRegistry
from sads.providers.types import DataLocation
from sads.security.audit import verify_chain
from sads.vcs.git import run_git
from sads.vcs.worktree import WorktreeManager
from tests.conftest import make_git_repo
from tests.helpers.fake_llm import ScriptedLLM, fake_provider_file

FAST = SchedulerConfig(
    max_concurrency=1,
    lease_seconds=60,
    heartbeat_seconds=0.5,
    tick_seconds=0.01,
    retry_base_seconds=0,
)
CONFIG = ProjectConfig(
    name="demo",
    gates={"unit": GateSpec(command=["pytest"])},
    instructions="Use 4-space indentation.",
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path / "repo", {"README.md": "# demo\n", "src/app.py": "V = 1\n"})


@pytest.fixture
def demo(session: Session, repo: Path) -> Project:
    project = Project(
        name="demo",
        repo_path=str(repo),
        config=CONFIG.model_dump(mode="json"),
        classification=Classification.CONFIDENTIAL,
    )
    session.add(project)
    session.commit()
    return project


def start(session: Session, project: Project, role: str, **task: Any) -> Task:
    mission = create_mission(session, project, "Change V")
    plan = TaskPlan.model_validate(
        {
            "tasks": [
                {
                    "key": "t1",
                    "role": role,
                    "title": "Change the value",
                    "spec": "Set V to 2.",
                    "acceptance_criteria": ["V == 2"],
                    **task,
                }
            ]
        }
    )
    (created,) = attach_plan(session, mission, plan, CONFIG)
    approve_plan(session, mission, actor="user:owner")
    session.commit()
    return created


def services(
    settings: Settings, sf: sessionmaker[Session], llm: ScriptedLLM, **kw: Any
) -> AgentServices:
    return AgentServices(
        settings=settings,
        session_factory=sf,
        registry=ProviderRegistry(fake_provider_file(**kw), transport=llm.transport),
        worktrees=WorktreeManager(settings.worktrees_dir),
    )


async def run_once(svc: AgentServices) -> None:
    scheduler = Scheduler(svc.session_factory, {TaskState.READY: AgentStage(svc)}, FAST)
    await scheduler.run_until_idle()


async def test_agent_task_reaches_gating(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    demo: Project,
    repo: Path,
) -> None:
    task = start(session, demo, "backend-engineer")
    llm = ScriptedLLM(
        [
            ("tools", [("edit_file", {"path": "src/app.py", "old_text": "1", "new_text": "2"})]),
            ("tools", [("run_command", {"argv": ["git", "push"]})]),
            ("tools", [("finish", {"summary": "V is 2."})]),
        ]
    )
    svc = services(settings, session_factory, llm)
    await run_once(svc)

    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is TaskState.GATING, t.last_error
        assert t.branch and t.branch.startswith("sads/") and t.head_commit and t.base_commit
        assert t.handoff == "V is 2."
        run = s.scalars(select(Run).where(Run.task_id == t.id)).one()
        assert run.outcome is RunOutcome.SUCCEEDED
        assert (
            run.provider_id == "fake"
            and run.runtime == "sads_agent"
            and run.role == "backend-engineer"
        )
        assert run.tokens_in == 300 and run.ended_at is not None
        assert run.denials and "pushing is reserved" in run.denials[0]
        assert Path(run.transcript_path or "").is_file()
        audit = s.scalars(select(AuditEvent).order_by(AuditEvent.seq)).all()
        assert [(a.action, a.decision.value) for a in audit] == [
            ("tool:edit_file", "allow"),
            ("tool:run_command", "deny"),
            ("tool:finish", "allow"),
        ]
        assert verify_chain(s).ok
        topics = [e.topic for e in s.scalars(select(Event).order_by(Event.seq))]
        assert "run.started" in topics and "run.finished" in topics

    # The change is committed on the task branch only; the user's checkout is untouched.
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "V = 1\n"
    shown = run_git(repo, "show", f"{t.branch}:src/app.py").stdout
    assert shown == "V = 2\n"
    assert run_git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    author = run_git(repo, "log", "-1", "--format=%an", t.branch).stdout.strip()
    assert author == "SADS"

    # The model received the role prompt, the project instructions and the task.
    system = llm.requests[0]["messages"][0]["content"]
    assert "Use 4-space indentation." in system and "write scope" in system
    user = llm.requests[0]["messages"][1]["content"]
    assert "Set V to 2." in user and "- V == 2" in user


async def test_out_of_scope_shell_changes_are_quarantined(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    demo: Project,
    repo: Path,
) -> None:
    # The QA role may only write tests; a command writes into src/ anyway.
    task = start(session, demo, "qa-engineer", max_attempts=1)
    script = "open('src/app.py','w').write('V = 666\\n'); open('tests/test_v.py','w')"
    (repo / "tests").mkdir()
    llm = ScriptedLLM(
        [
            ("tools", [("run_command", {"argv": [sys.executable, "-c", script]})]),
            ("tools", [("finish", {"summary": "done"})]),
        ]
    )
    svc = services(settings, session_factory, llm)
    await run_once(svc)

    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is TaskState.NEEDS_HUMAN
        assert "outside the role's write scope" in (t.last_error or "")
        assert "refs/sads/rejected/" in (t.last_error or "")
        run = s.scalars(select(Run).where(Run.task_id == t.id)).one()
        assert run.outcome is RunOutcome.FAILED
    # The branch went back to its base; the rejected commit is still inspectable.
    assert run_git(repo, "show", f"{t.branch}:src/app.py").stdout == "V = 1\n"
    rejected = run_git(repo, "show", f"refs/sads/rejected/{run.id}:src/app.py").stdout
    assert rejected == "V = 666\n"


async def test_classification_blocks_cloud_provider(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    demo: Project,
) -> None:
    task = start(session, demo, "backend-engineer", max_attempts=1)
    llm = ScriptedLLM([])
    svc = services(settings, session_factory, llm, location=DataLocation.CLOUD)
    await run_once(svc)
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is TaskState.NEEDS_HUMAN
        assert "not allowed for confidential projects" in (t.last_error or "")
    assert llm.requests == []  # the code never left the machine


async def test_rate_limit_pauses_provider_without_consuming_attempts(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    demo: Project,
) -> None:
    task = start(session, demo, "backend-engineer", max_attempts=1)
    llm = ScriptedLLM([], status=429)
    svc = services(settings, session_factory, llm)
    await run_once(svc)
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is TaskState.RETRY_WAIT
        assert t.attempt == 0 and t.retry_at is not None
        assert "unavailable" in (t.last_error or "")
    assert svc.breaker.is_paused("fake")


def test_circuit_breaker() -> None:
    breaker = CircuitBreaker()
    assert not breaker.is_paused("p")
    breaker.pause("p", 60)
    assert breaker.is_paused("p") and 0 < breaker.remaining("p") <= 60
    breaker.pause("p", 1)  # a shorter pause never shortens an existing one
    assert breaker.remaining("p") > 1


async def test_external_cli_read_only_role_cannot_change_anything(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    demo: Project,
    repo: Path,
    tmp_path: Path,
) -> None:
    """A CLI SADS cannot police beforehand is checked afterwards against the role."""
    from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec

    agent = tmp_path / "agent.py"
    agent.write_text(
        "import pathlib; pathlib.Path('src/app.py').write_text('V = 9\\n'); print('edited')",
        encoding="utf-8",
    )
    registry = ProviderRegistry(
        ProvidersFile(
            providers={
                "ext": ProviderSpec(
                    type="external_cli",
                    data_location=DataLocation.LOCAL,
                    command_template=[sys.executable, str(agent), "{prompt_file}"],
                    models={"default": ModelSpec()},
                )
            }
        )
    )
    task = start(session, demo, "security-auditor", kind="analysis", max_attempts=1)
    svc = AgentServices(
        settings=settings,
        session_factory=session_factory,
        registry=registry,
        worktrees=WorktreeManager(settings.worktrees_dir),
    )
    await run_once(svc)
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is TaskState.NEEDS_HUMAN
        assert "may not modify files" in (t.last_error or "")
        started = s.scalars(select(Event).where(Event.topic == "run.started")).one()
        assert started.payload["reduced_control"] is True
    assert run_git(repo, "show", f"{t.branch}:src/app.py").stdout == "V = 1\n"


async def test_code_task_without_changes_is_not_a_success(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    demo: Project,
) -> None:
    task = start(session, demo, "backend-engineer", max_attempts=1)
    llm = ScriptedLLM([("tools", [("finish", {"summary": "All done, V is 2."})])])
    await run_once(services(settings, session_factory, llm))
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is TaskState.NEEDS_HUMAN
        assert "no change" in (t.last_error or "") and "V is 2" in (t.last_error or "")
