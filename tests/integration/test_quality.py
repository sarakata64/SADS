"""Phase 6 end to end: real gates and an independent reviewer drive retries, and refused
commands become human approvals. Agents are scripted LLMs on the real sads_agent loop."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from sads.core.enums import ApprovalKind, ApprovalStatus, GateStatus, RunOutcome, TaskState
from sads.core.settings import Settings
from sads.db.models import Approval, Event, GateResult, KnowledgeDoc, Project, Run, Task
from sads.db.session import write_session
from sads.orchestrator.delivery import decide_approval
from sads.orchestrator.dispatch import AgentServices, AgentStage, approved_commands
from sads.orchestrator.integrate import IntegrationStage
from sads.orchestrator.missions import TaskPlan, approve_plan, attach_plan, create_mission
from sads.orchestrator.quality import GatingStage, Review, ReviewStage, pick_reviewer
from sads.orchestrator.scheduler import Scheduler, SchedulerConfig
from sads.projects.config import GateSpec, ProjectConfig
from sads.providers.config import ProvidersFile
from sads.providers.registry import ProviderRegistry
from sads.providers.router import Candidate
from sads.providers.types import DataLocation
from sads.security.policy import PolicyEngine, RunPolicy
from sads.vcs.git import run_git
from sads.vcs.worktree import WorktreeManager
from tests.conftest import make_git_repo
from tests.helpers.fake_llm import ConversationLLM, Turn, fake_provider_file

S = TaskState
# The gate passes only when the agent really wrote the expected value.
CHECK = (
    "import pathlib, sys; sys.exit(0 if 'V = 2' in pathlib.Path('src/app.py').read_text() else 1)"
)
CONFIG = ProjectConfig(name="demo", gates={"unit": GateSpec(command=["python", "-c", CHECK])})
FAST = SchedulerConfig(
    max_concurrency=2,
    lease_seconds=60,
    heartbeat_seconds=0.5,
    tick_seconds=0.01,
    retry_base_seconds=0,
)
REVIEW_HEADER = "# Review a change"
APPROVE = {"verdict": "approve", "summary": "Correct and tested.", "findings": []}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path / "demo", {"README.md": "# demo\n", "src/app.py": "V = 1\n"})


@pytest.fixture
def demo(session: Session, repo: Path) -> Project:
    project = Project(name="demo", repo_path=str(repo), config=CONFIG.model_dump(mode="json"))
    session.add(project)
    session.commit()
    return project


def start(session: Session, project: Project, **task: Any) -> Task:
    mission = create_mission(session, project, "Change V")
    spec = {"key": "t1", "role": "backend-engineer", "title": "Set V to 2", "spec": "V = 2"}
    (created,) = attach_plan(
        session, mission, TaskPlan.model_validate({"tasks": [{**spec, **task}]}), CONFIG
    )
    approve_plan(session, mission, actor="user:owner")
    session.commit()
    return created


def write(content: str, summary: str = "done") -> list[Turn]:
    return [
        ("tools", [("write_file", {"path": "src/app.py", "content": content})]),
        ("tools", [("finish", {"summary": summary})]),
    ]


def review(data: dict[str, Any]) -> list[Turn]:
    return [("text", json.dumps(data))]


def make_services(
    settings: Settings, sf: sessionmaker[Session], llm: ConversationLLM, providers: ProvidersFile
) -> AgentServices:
    return AgentServices(
        settings=settings,
        session_factory=sf,
        registry=ProviderRegistry(providers, transport=llm.transport),
        worktrees=WorktreeManager(settings.worktrees_dir),
    )


def two_providers() -> ProvidersFile:
    a, b = fake_provider_file(provider_id="alpha"), fake_provider_file(provider_id="beta")
    return ProvidersFile(providers={**a.providers, **b.providers})


async def run_pipeline(svc: AgentServices) -> None:
    await Scheduler(
        svc.session_factory,
        {
            S.READY: AgentStage(svc),
            S.GATING: GatingStage(svc),
            S.REVIEW: ReviewStage(svc),
            S.INTEGRATING: IntegrationStage(svc),
        },
        FAST,
    ).run_until_idle()


class Prompts:
    """Records every first user prompt, per kind (author or reviewer)."""

    def __init__(
        self, author: Callable[[str, int], list[Turn]], reviewer: Callable[[int], list[Turn]]
    ):
        self.author_prompts: list[str] = []
        self.review_prompts: list[str] = []
        self._author, self._reviewer = author, reviewer
        self._seen: dict[str, list[Turn]] = {}

    def pick(self, prompt: str) -> list[Turn]:
        # ConversationLLM calls pick on every request of a conversation: memoise per prompt.
        if prompt not in self._seen:
            if prompt.startswith(REVIEW_HEADER):
                self.review_prompts.append(prompt)
                self._seen[prompt] = self._reviewer(len(self.review_prompts))
            else:
                self.author_prompts.append(prompt)
                self._seen[prompt] = self._author(prompt, len(self.author_prompts))
        return self._seen[prompt]


def events(sf: sessionmaker[Session], topic: str) -> list[dict[str, Any]]:
    with sf() as s:
        return [e.payload for e in s.scalars(select(Event).where(Event.topic == topic))]


async def test_failing_gate_feeds_the_retry_then_review_approves(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo)
    prompts = Prompts(
        author=lambda _p, n: write("V = 3\n" if n == 1 else "V = 2\n"),
        reviewer=lambda _n: review(APPROVE),
    )
    llm = ConversationLLM(prompts.pick)
    svc = make_services(settings, session_factory, llm, two_providers())
    await run_pipeline(svc)

    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is S.DONE, t.last_error
        assert t.attempt == 2
        results = s.scalars(select(GateResult).where(GateResult.task_id == t.id)).all()
        by_commit = {(g.gate, g.status) for g in results if g.commit_sha == t.head_commit}
        assert by_commit == {("secret-scan", GateStatus.PASSED), ("unit", GateStatus.PASSED)}
        assert any(g.gate == "unit" and g.status is GateStatus.FAILED for g in results)
        for g in results:
            assert Path(g.log_path or "").is_file() and len(g.log_sha256 or "") == 64
        reviews = s.scalars(select(Run).where(Run.task_id == t.id, Run.purpose == "review")).all()
        assert len(reviews) == 1 and reviews[0].outcome is RunOutcome.SUCCEEDED
        assert Review.model_validate_json(reviews[0].summary or "").approved
    # The gate failure was the feedback of the second attempt.
    assert len(prompts.author_prompts) == 2
    assert "Previous attempt failed" in prompts.author_prompts[1]
    assert "gate 'unit' failed (exit code 1)" in prompts.author_prompts[1]
    # The reviewer saw the gate results of the exact commit it reviewed.
    assert "- unit: passed" in prompts.review_prompts[0]
    # Succeeding after a real failure leaves a lesson in the project's knowledge.
    with session_factory() as s:
        (lesson,) = s.scalars(select(KnowledgeDoc).where(KnowledgeDoc.task_id == task.id)).all()
        assert lesson.kind == "lesson" and lesson.scope == f"project:{demo.id}"
        assert "gate 'unit' failed (exit code 1)" in lesson.body


async def test_blocking_review_finding_fails_the_attempt(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo)
    changes = {
        "verdict": "request_changes",
        "summary": "Missing a test.",
        "findings": [
            {"severity": "blocking", "file": "src/app.py", "line": 1, "message": "add a test"},
            {"severity": "advisory", "message": "consider a docstring"},
        ],
    }
    prompts = Prompts(
        author=lambda _p, _n: write("V = 2\n"),
        reviewer=lambda n: review(changes if n == 1 else APPROVE),
    )
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await run_pipeline(svc)

    with session_factory() as s:
        assert s.get_one(Task, task.id).state is S.DONE
    retry = prompts.author_prompts[1]
    assert "Independent review: request_changes. Missing a test." in retry
    assert "- [blocking] src/app.py:1: add a test" in retry
    assert "- [advisory] general: consider a docstring" in retry
    verdicts = [(e["verdict"], e["approved"]) for e in events(session_factory, "task.reviewed")]
    assert verdicts == [("request_changes", False), ("approve", True)]


async def test_reviewer_is_a_different_model_when_possible(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    start(session, demo)
    prompts = Prompts(author=lambda _p, _n: write("V = 2\n"), reviewer=lambda _n: review(APPROVE))
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await run_pipeline(svc)
    (started,) = events(session_factory, "review.started")
    assert started["independent_model"] is True
    assert started["reviewer"] not in started["authors"]


async def test_single_model_review_is_marked_not_independent(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo)
    prompts = Prompts(author=lambda _p, _n: write("V = 2\n"), reviewer=lambda _n: review(APPROVE))
    svc = make_services(
        settings, session_factory, ConversationLLM(prompts.pick), fake_provider_file()
    )
    await run_pipeline(svc)
    (started,) = events(session_factory, "review.started")
    assert started["independent_model"] is False
    with session_factory() as s:
        assert s.get_one(Task, task.id).state is S.DONE
        assert s.scalars(select(KnowledgeDoc)).all() == []  # first-try success: no lesson


def test_pick_reviewer() -> None:
    a = Candidate("a", "m", "sads_agent", DataLocation.LOCAL)
    b = Candidate("b", "m", "sads_agent", DataLocation.LOCAL)
    assert pick_reviewer([a, b], {"a/m"}) == (b, True)
    assert pick_reviewer([a, b], {"a/m", "b/m"}) == (a, False)


async def test_reviewer_that_modifies_files_is_discarded(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo, max_attempts=1)
    tamper = [
        (
            "tools",
            [
                (
                    "run_command",
                    {"argv": ["python", "-c", "open('src/app.py','w').write('V = 9\\n')"]},
                )
            ],
        ),
        ("text", json.dumps(APPROVE)),
    ]
    prompts = Prompts(author=lambda _p, _n: write("V = 2\n"), reviewer=lambda _n: tamper)
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await run_pipeline(svc)
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is S.NEEDS_HUMAN
        assert "reviewer modified tracked files ['src/app.py']" in t.last_error
        wt = Path(t.worktree_path or "")
        assert (wt / "src" / "app.py").read_text(encoding="utf-8") == "V = 2\n"  # restored
        assert run_git(wt, "status", "--porcelain").stdout == ""


async def test_invalid_review_answer_fails(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo, max_attempts=1)
    prompts = Prompts(
        author=lambda _p, _n: write("V = 2\n"),
        reviewer=lambda _n: [("text", json.dumps({"verdict": "maybe", "summary": "?"}))],
    )
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await run_pipeline(svc)
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is S.NEEDS_HUMAN and "not a valid review" in t.last_error


async def test_secret_in_the_change_fails_gating(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo, max_attempts=1)
    leak = "V = 2\nKEY = '" + "AKIA" + "R2D2" * 4 + "'\n"
    prompts = Prompts(author=lambda _p, _n: write(leak), reviewer=lambda _n: review(APPROVE))
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await run_pipeline(svc)
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is S.NEEDS_HUMAN
        assert "gate 'secret-scan' failed (1 possible secrets)" in t.last_error
        assert "src/app.py:2: AWS access key" in t.last_error
        assert "R2D2R2D2" not in t.last_error
    assert prompts.review_prompts == []  # never reached review


async def test_analysis_task_skips_gates_and_review(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo, role="security-auditor", kind="analysis")
    finish: list[Turn] = [("tools", [("finish", {"summary": "No issue found."})])]
    prompts = Prompts(author=lambda _p, _n: finish, reviewer=lambda _n: review(APPROVE))
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await run_pipeline(svc)
    with session_factory() as s:
        assert s.get_one(Task, task.id).state is S.DONE
        assert s.scalars(select(GateResult)).all() == []
    assert prompts.review_prompts == []


async def test_gating_refuses_a_moved_worktree(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo, max_attempts=1)
    prompts = Prompts(author=lambda _p, _n: write("V = 2\n"), reviewer=lambda _n: review(APPROVE))
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await Scheduler(session_factory, {S.READY: AgentStage(svc)}, FAST).run_until_idle()
    with session_factory() as s:
        wt = Path(s.get_one(Task, task.id).worktree_path or "")
    (wt / "extra.txt").write_text("x\n", encoding="utf-8")
    svc.worktrees.commit_all(wt, "sneaky commit")
    await Scheduler(session_factory, {S.GATING: GatingStage(svc)}, FAST).run_until_idle()
    with session_factory() as s:
        t = s.get_one(Task, task.id)
        assert t.state is S.NEEDS_HUMAN and "differs from the recorded head" in t.last_error


async def test_refused_destructive_command_becomes_an_approval(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, demo: Project
) -> None:
    task = start(session, demo)
    script: list[Turn] = [
        ("tools", [("run_command", {"argv": ["git", "reset", "--hard", "HEAD"]})]),
        ("tools", [("run_command", {"argv": ["git", "push"]})]),
        ("tools", [("run_command", {"argv": ["git", "reset", "--hard", "HEAD"]})]),
        *write("V = 2\n"),
    ]
    svc = make_services(
        settings, session_factory, ConversationLLM(lambda _p: script), fake_provider_file()
    )
    await Scheduler(session_factory, {S.READY: AgentStage(svc)}, FAST).run_until_idle()

    with session_factory() as s:
        (approval,) = s.scalars(select(Approval).where(Approval.task_id == task.id)).all()
        assert approval.kind is ApprovalKind.DESTRUCTIVE_COMMAND
        assert approval.status is ApprovalStatus.PENDING
        assert approval.payload["command"] == "git reset --hard HEAD"
        assert approval.requested_by == "agent:backend-engineer"
        assert approved_commands(s, task.id) == []
    (finished,) = events(session_factory, "run.finished")
    assert finished["approvals_requested"] == [approval.id]

    with write_session(session_factory) as s:
        decide_approval(s, approval.id, approve=True, actor="user:owner", reason="ok")
        s.commit()
    with session_factory() as s:
        allowed = approved_commands(s, task.id)
    assert allowed == ["git reset --hard HEAD"]
    policy = RunPolicy(
        run_id="r",
        project_id="p",
        role="x",
        workspace=str(settings.home),
        tools=["shell"],
        approved_commands=allowed,
    )
    engine = PolicyEngine(policy)
    assert engine.check_command("git reset --hard HEAD").allowed
    assert not engine.check_command("git reset --hard HEAD~3").allowed  # exact match only
    assert not engine.check_command("git push").allowed


async def test_gate_and_cache_by_products_never_reach_review_or_commit(
    settings: Settings, session_factory: sessionmaker[Session], session: Session, repo: Path
) -> None:
    # The gate rewrites a tracked file and leaves files behind, as test runners, builds
    # and formatters do; the agent leaves a bytecode cache next to its change.
    messy = (
        "import pathlib; pathlib.Path('README.md').write_text('rewritten'); "
        "pathlib.Path('out').mkdir(exist_ok=True); pathlib.Path('out/report.txt').write_text('x')"
    )
    config = ProjectConfig(name="messy", gates={"unit": GateSpec(command=["python", "-c", messy])})
    project = Project(name="messy", repo_path=str(repo), config=config.model_dump(mode="json"))
    session.add(project)
    session.commit()
    mission = create_mission(session, project, "Change V")
    (task,) = attach_plan(
        session,
        mission,
        TaskPlan.model_validate(
            {"tasks": [{"key": "t1", "role": "backend-engineer", "title": "Set V to 2"}]}
        ),
        config,
    )
    approve_plan(session, mission, actor="user:owner")
    session.commit()
    author: list[Turn] = [
        (
            "tools",
            [
                ("write_file", {"path": "src/app.py", "content": "V = 2\n"}),
                ("write_file", {"path": "src/__pycache__/app.cpython-312.pyc", "content": "b"}),
            ],
        ),
        ("tools", [("finish", {"summary": "done"})]),
    ]
    prompts = Prompts(author=lambda _p, _n: author, reviewer=lambda _n: review(APPROVE))
    svc = make_services(settings, session_factory, ConversationLLM(prompts.pick), two_providers())
    await run_pipeline(svc)

    with session_factory() as s:
        done = s.get_one(Task, task.id)
        assert done.state is S.DONE, done.last_error
        base, head = done.base_commit or "", done.head_commit or ""
    assert len(prompts.review_prompts) == 1  # the review was not discarded
    changed = run_git(repo, "diff", "--name-only", f"{base}..{head}").stdout.split()
    assert changed == ["src/app.py"]
