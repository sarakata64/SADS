"""End to end: parallel agents, real gates, integration branch, conflict resolution by
the agent, crash resume, verification of the integration commit and delivery after
approval. Review is a pass-through here; ``test_quality`` covers the real one."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import ApprovalStatus, GateStatus, MissionStatus, RunOutcome, TaskState
from sads.core.settings import Settings
from sads.db.models import Event, GateResult, Mission, Project, Run, Task
from sads.db.session import write_session
from sads.orchestrator.delivery import DeliveryError, decide_approval, deliver_mission
from sads.orchestrator.dispatch import AgentServices, AgentStage
from sads.orchestrator.integrate import IntegrationStage
from sads.orchestrator.missions import TaskPlan, approve_plan, attach_plan, create_mission
from sads.orchestrator.quality import GatingStage, verify_mission
from sads.orchestrator.recovery import recover, stop_orphan
from sads.orchestrator.scheduler import Lease, Scheduler, SchedulerConfig, StageOutcome
from sads.projects.config import GateSpec, ProjectConfig
from sads.providers.config import ModelSpec, ProvidersFile, ProviderSpec
from sads.providers.registry import ProviderRegistry
from sads.security.audit import verify_chain
from sads.vcs.git import run_git
from sads.vcs.worktree import WorktreeManager
from tests.conftest import make_git_repo
from tests.helpers.cli_doubles import install_fake_claude
from tests.helpers.fake_llm import ConversationLLM, Turn, fake_provider_file

S = TaskState
CONFIG = ProjectConfig(
    name="shop",
    gates={"unit": GateSpec(command=["python", "-c", "print('unit ok')"])},
    max_parallel_tasks=2,
)
FAST = SchedulerConfig(
    max_concurrency=4,
    lease_seconds=60,
    heartbeat_seconds=0.5,
    tick_seconds=0.01,
    retry_base_seconds=0,
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_git_repo(
        tmp_path / "shop", {"README.md": "# shop\n", "src/config.py": "PORT = 80\n"}
    )


@pytest.fixture
def shop(session: Session, repo: Path) -> Project:
    project = Project(name="shop", repo_path=str(repo), config=CONFIG.model_dump(mode="json"))
    session.add(project)
    session.commit()
    return project


def start(session: Session, project: Project, tasks: list[dict[str, Any]]) -> dict[str, Task]:
    mission = create_mission(session, project, "Build the shop")
    created = attach_plan(session, mission, TaskPlan.model_validate({"tasks": tasks}), CONFIG)
    approve_plan(session, mission, actor="user:owner")
    session.commit()
    return {t.plan_key or "": t for t in created}


def make_services(
    settings: Settings, sf: sessionmaker[Session], registry: ProviderRegistry
) -> AgentServices:
    return AgentServices(
        settings=settings,
        session_factory=sf,
        registry=registry,
        worktrees=WorktreeManager(settings.worktrees_dir),
    )


def pipeline(svc: AgentServices) -> Scheduler:
    sf = svc.session_factory

    async def review(lease: Lease) -> StageOutcome:
        return StageOutcome.ok(S.INTEGRATING)

    return Scheduler(
        sf,
        {
            S.READY: AgentStage(svc),
            S.GATING: GatingStage(svc),
            S.REVIEW: review,
            S.INTEGRATING: IntegrationStage(svc),
        },
        FAST,
    )


def write_and_finish(path: str, content: str) -> list[Turn]:
    return [
        ("tools", [("write_file", {"path": path, "content": content})]),
        ("tools", [("finish", {"summary": f"wrote {path}"})]),
    ]


async def test_parallel_tasks_conflict_resolution_and_delivery(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    shop: Project,
    repo: Path,
) -> None:
    tasks = start(
        session,
        shop,
        [
            {"key": "cart", "role": "backend-engineer", "title": "Cart module"},
            # Same priority above the others: both port tasks start together from the
            # same base, so the second one to integrate must hit a real conflict.
            {"key": "port", "role": "backend-engineer", "title": "Port to 8080", "priority": 500},
            {"key": "port2", "role": "devops-engineer", "title": "Port to 9090", "priority": 500},
            {
                "key": "docs",
                "role": "documentation-agent",
                "title": "Document the cart",
                "depends_on": ["cart"],
            },
        ],
    )

    def pick(prompt: str) -> list[Turn]:
        if "Document the cart" in prompt:  # first: its prompt quotes "Cart module"
            assert "wrote src/cart.py" in prompt  # handoff of the prerequisite task
            return write_and_finish("docs/cart.md", "# Cart\n")
        if "Cart module" in prompt:
            return write_and_finish("src/cart.py", "ITEMS = []\n")
        if "Port to 8080" in prompt:
            return write_and_finish("src/config.py", "PORT = 8080\n")
        if "Port to 9090" in prompt:
            if "Merge conflicts to resolve first" in prompt:
                return write_and_finish("src/config.py", "PORT = 9090  # supersedes 8080\n")
            return write_and_finish("src/config.py", "PORT = 9090\n")
        raise AssertionError(prompt[:200])

    llm = ConversationLLM(pick, delay_s=0.3)
    # The DevOps role's default scope does not include src/: widen it for this project.
    with write_session(session_factory) as s:
        project = s.get_one(Project, shop.id)
        project.config = {**project.config, "write_scopes": {"devops-engineer": ["src/**"]}}
        s.commit()
    svc = make_services(
        settings, session_factory, ProviderRegistry(fake_provider_file(), transport=llm.transport)
    )
    await pipeline(svc).run_until_idle()

    with session_factory() as s:
        states = {k: s.get_one(Task, t.id).state for k, t in tasks.items()}
        assert all(state is S.DONE for state in states.values()), {
            k: (s.get_one(Task, t.id).state, s.get_one(Task, t.id).last_error)
            for k, t in tasks.items()
        }
        mission = s.get_one(Mission, tasks["cart"].mission_id)
        assert mission.status is MissionStatus.COMPLETED
        integration = mission.integration_branch or ""
        # Exactly one of the two port tasks had to resolve a conflict on its retry.
        conflicted = [
            e.payload
            for e in s.scalars(select(Event).where(Event.topic == "run.started"))
            if e.payload.get("conflicts")
        ]
        assert len(conflicted) == 1 and conflicted[0]["conflicts"] == ["src/config.py"]
        for t in tasks.values():
            assert not Path(s.get_one(Task, t.id).worktree_path or "x").exists()

    assert llm.peak >= 2  # agents really ran in parallel
    tree = set(run_git(repo, "ls-tree", "-r", "--name-only", integration).stdout.split())
    assert {"src/cart.py", "docs/cart.md", "src/config.py"} <= tree
    config_py = run_git(repo, "show", f"{integration}:src/config.py").stdout
    assert "<<<<<<<" not in config_py and "PORT = " in config_py
    assert run_git(repo, "show", "main:src/config.py").stdout == "PORT = 80\n"  # not yet

    # Delivery needs the gates re-run on the integration commit...
    with write_session(session_factory) as s, pytest.raises(DeliveryError, match="verify"):
        deliver_mission(s, svc.integration, mission.id, actor="user:owner")
    verified = await verify_mission(settings, session_factory, svc.integration, mission.id)
    assert verified.passed and verified.results == {"secret-scan": "passed", "unit": "passed"}
    assert verified.commit == run_git(repo, "rev-parse", integration).stdout.strip()
    with session_factory() as s:
        task_gates = s.scalars(select(GateResult).where(GateResult.task_id.is_not(None))).all()
        assert {g.gate for g in task_gates} == {"secret-scan", "unit"}
        assert all(g.status is GateStatus.PASSED and g.log_sha256 for g in task_gates)
    # ...and a human approval naming the exact commit.
    with write_session(session_factory) as s:
        first = deliver_mission(s, svc.integration, mission.id, actor="user:owner")
        s.commit()
    assert not first.delivered and first.approval.status is ApprovalStatus.PENDING
    with write_session(session_factory) as s, pytest.raises(Exception, match="only a human"):
        decide_approval(s, first.approval.id, approve=True, actor="sads:agent")
    with write_session(session_factory) as s:
        decide_approval(s, first.approval.id, approve=True, actor="user:owner")
        s.commit()
    with write_session(session_factory) as s:
        done = deliver_mission(s, svc.integration, mission.id, actor="user:owner")
        s.commit()
    assert done.delivered and done.commit == run_git(repo, "rev-parse", "main").stdout.strip()
    assert (repo / "src" / "cart.py").is_file()  # the clean checkout was fast-forwarded
    with session_factory() as s:
        assert s.get_one(Mission, mission.id).delivered_commit == done.commit
        assert verify_chain(s).ok
    with write_session(session_factory) as s, pytest.raises(DeliveryError, match="already"):
        deliver_mission(s, svc.integration, mission.id, actor="user:owner")


async def test_delivery_approval_is_bound_to_the_commit(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    shop: Project,
    repo: Path,
) -> None:
    tasks = start(session, shop, [{"key": "a", "role": "backend-engineer", "title": "Cart module"}])
    llm = ConversationLLM(lambda _p: write_and_finish("src/cart.py", "ITEMS = []\n"))
    svc = make_services(
        settings, session_factory, ProviderRegistry(fake_provider_file(), transport=llm.transport)
    )
    await pipeline(svc).run_until_idle()
    mission_id = tasks["a"].mission_id or ""
    await verify_mission(settings, session_factory, svc.integration, mission_id)
    with write_session(session_factory) as s:
        request = deliver_mission(s, svc.integration, mission_id, actor="user:owner")
        decide_approval(s, request.approval.id, approve=True, actor="user:owner")
        s.commit()
        branch = s.get_one(Mission, mission_id).integration_branch or ""
    # Someone adds a commit to the integration branch after the approval.
    wt = svc.integration.worktree_path("shop", mission_id)
    (wt / "late.txt").write_text("late\n", encoding="utf-8")
    svc.worktrees.commit_all(wt, "late change")
    with write_session(session_factory) as s, pytest.raises(DeliveryError, match="verify"):
        deliver_mission(s, svc.integration, mission_id, actor="user:owner")
    await verify_mission(settings, session_factory, svc.integration, mission_id)
    with write_session(session_factory) as s:
        again = deliver_mission(s, svc.integration, mission_id, actor="user:owner")
        s.commit()
    assert not again.delivered and again.approval.id != request.approval.id
    assert (
        run_git(repo, "rev-parse", "main").stdout.strip()
        != run_git(repo, "rev-parse", branch).stdout.strip()
    )


async def test_interrupted_claude_session_is_resumed(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    shop: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    launcher = install_fake_claude(tmp_path / "bin")
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "argv.json"))
    registry = ProviderRegistry(
        ProvidersFile(
            providers={
                "claude": ProviderSpec(
                    type="claude_code",
                    command=str(launcher),
                    inherit_env=["FAKE_CLAUDE_RECORD"],
                    models={"haiku": ModelSpec()},
                )
            }
        )
    )
    tasks = start(session, shop, [{"key": "a", "role": "backend-engineer", "title": "Feature"}])
    with write_session(session_factory) as s:
        task = s.get_one(Task, tasks["a"].id)
        s.add(
            Run(
                task_id=task.id,
                project_id=shop.id,
                provider_id="claude",
                model="haiku",
                runtime="claude_code",
                session_id="sess-before-crash",
                outcome=RunOutcome.INTERRUPTED,
            )
        )
        s.commit()
    svc = make_services(settings, session_factory, registry)
    scheduler = Scheduler(session_factory, {S.READY: AgentStage(svc)}, FAST)
    await scheduler.run_until_idle()
    argv = json.loads((tmp_path / "argv.json").read_text(encoding="utf-8"))["argv"]
    assert argv[argv.index("--resume") + 1] == "sess-before-crash"
    with session_factory() as s:
        started = s.scalars(select(Event).where(Event.topic == "run.started")).one()
        assert started.payload["resumed_run"] is not None
        assert s.get_one(Task, tasks["a"].id).state is S.GATING


async def test_interrupted_sads_agent_resumes_from_transcript(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    shop: Project,
) -> None:
    tasks = start(session, shop, [{"key": "a", "role": "backend-engineer", "title": "Feature"}])
    transcript = settings.transcripts_dir / "previous.jsonl"
    transcript.write_text(
        "\n".join(
            json.dumps(e)
            for e in [
                {"type": "task", "prompt": "# Task: Feature"},
                {
                    "type": "assistant",
                    "turn": 1,
                    "text": "",
                    "tool_calls": [{"id": "c1", "name": "list_dir", "arguments": {"path": "."}}],
                },
                {"type": "tool_result", "id": "c1", "name": "list_dir", "output": "src/"},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    with write_session(session_factory) as s:
        s.add(
            Run(
                task_id=tasks["a"].id,
                project_id=shop.id,
                provider_id="fake",
                model="m1",
                runtime="sads_agent",
                transcript_path=str(transcript),
                outcome=RunOutcome.INTERRUPTED,
            )
        )
        s.commit()
    llm = ConversationLLM(lambda _p: [("tools", [("finish", {"summary": "resumed"})])] * 3)
    svc = make_services(
        settings, session_factory, ProviderRegistry(fake_provider_file(), transport=llm.transport)
    )
    await Scheduler(session_factory, {S.READY: AgentStage(svc)}, FAST).run_until_idle()
    roles = [m["role"] for m in llm.requests[0]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "user"]
    with session_factory() as s:
        assert s.get_one(Task, tasks["a"].id).handoff == "resumed"


def test_recovery_stops_only_the_recorded_orphan(
    session_factory: sessionmaker[Session], session: Session, shop: Project
) -> None:
    import psutil

    orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
    try:
        created = psutil.Process(orphan.pid).create_time()
        # A wrong start time means "pid reused by someone else": never touched.
        assert not stop_orphan(bystander.pid, created - 1000)
        assert bystander.poll() is None

        tasks = start(session, shop, [{"key": "a", "role": "backend-engineer", "title": "Feature"}])
        with write_session(session_factory) as s:
            task = s.get_one(Task, tasks["a"].id)
            task.lease_owner = "host-of-dead-scheduler|1|1|x"
            from datetime import timedelta

            from sads.db.types import utcnow

            task.lease_expires_at = utcnow() - timedelta(seconds=1)
            from sads.orchestrator.state_machine import transition

            transition(s, task, S.READY, actor="test")
            transition(s, task, S.RUNNING, actor="test")
            s.add(
                Run(
                    task_id=task.id,
                    project_id=shop.id,
                    provider_id="fake",
                    model="m1",
                    runtime="sads_agent",
                    pid=orphan.pid,
                    pid_create_time=created,
                )
            )
            s.commit()
        with write_session(session_factory) as s:
            report = recover(s)
            s.commit()
        assert report.orphans_stopped == [orphan.pid]
        orphan.wait(timeout=10)
        assert bystander.poll() is None
    finally:
        for proc in (orphan, bystander):
            if proc.poll() is None:
                proc.kill()
                proc.wait()
