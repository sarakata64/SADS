"""Knowledge base: committed-only indexing, strict scoping (no cross-project leaks),
lessons, human edits and approved promotion."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.api.app import create_app
from sads.cli import app
from sads.core.enums import ApprovalKind, ApprovalStatus, TaskState
from sads.core.errors import GuardFailedError
from sads.core.settings import Settings
from sads.db.models import Approval, KnowledgeDoc, Project, Task
from sads.db.session import write_session
from sads.knowledge.store import (
    GLOBAL,
    capture_lesson,
    edit,
    fts_query,
    index_global,
    index_project,
    knowledge_for_prompt,
    project_scope,
    request_promotion,
    search,
)
from sads.orchestrator.delivery import decide_approval
from sads.orchestrator.dispatch import AgentServices, AgentStage
from sads.orchestrator.missions import TaskPlan, approve_plan, attach_plan, create_mission
from sads.orchestrator.scheduler import Scheduler, SchedulerConfig
from sads.projects.config import GateSpec, ProjectConfig
from sads.providers.registry import ProviderRegistry
from sads.vcs.git import run_git
from sads.vcs.worktree import WorktreeManager
from tests.conftest import GIT_ID, make_git_repo
from tests.helpers.fake_llm import ConversationLLM, Turn, fake_provider_file

TOKEN = "q" * 43
H = {"Authorization": f"Bearer {TOKEN}"}
CONFIG = ProjectConfig(name="x", gates={"unit": GateSpec(command=["python", "-c", "pass"])})


def repo_with_knowledge(path: Path, docs: dict[str, str]) -> Path:
    return make_git_repo(
        path, {"README.md": "# r\n", **{f".sads/knowledge/{k}": v for k, v in docs.items()}}
    )


def add_project(session: Session, name: str, repo: Path) -> Project:
    project = Project(
        name=name, repo_path=str(repo), config={**CONFIG.model_dump(mode="json"), "name": name}
    )
    session.add(project)
    session.flush()
    index_project(session, project)
    session.commit()
    return project


@pytest.fixture
def two_projects(session: Session, tmp_path: Path) -> tuple[Project, Project]:
    alpha = repo_with_knowledge(
        tmp_path / "alpha",
        {"payments.md": "# Alpha payments\n\nAlpha refunds use the zebracorn ledger.\n"},
    )
    beta = repo_with_knowledge(
        tmp_path / "beta",
        {"secret-plan.md": "# Beta roadmap\n\nBeta zebracorn launch is confidential.\n"},
    )
    return add_project(session, "alpha", alpha), add_project(session, "beta", beta)


def test_only_committed_files_on_the_default_branch_are_indexed(
    session: Session, tmp_path: Path
) -> None:
    repo = repo_with_knowledge(tmp_path / "r", {"a.md": "# A\n\nfirst\n"})
    knowledge = repo / ".sads" / "knowledge"
    run_git(repo, "switch", "-q", "-c", "feature")
    (knowledge / "b.md").write_text("# B\n", encoding="utf-8")
    run_git(repo, "add", ".sads/knowledge/b.md")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "on another branch")
    run_git(repo, "switch", "-q", "main")
    (knowledge / "draft.md").write_text("# Draft\n\nnot committed\n", encoding="utf-8")
    project = add_project(session, "r", repo)

    def titles() -> list[str]:
        stmt = select(KnowledgeDoc.title).where(KnowledgeDoc.project_id == project.id)
        return sorted(session.scalars(stmt))

    assert titles() == ["A"]  # not the other branch's file, not the uncommitted draft

    (knowledge / "a.md").write_text("# A v2\n\nsecond\n", encoding="utf-8")
    (knowledge / "c.md").write_text("# C\n\nthird\n", encoding="utf-8")
    run_git(repo, "add", ".sads/knowledge/a.md", ".sads/knowledge/c.md")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "update")
    report = index_project(session, project)
    assert (report.added, report.updated, report.removed) == (1, 1, 0)
    assert titles() == ["A v2", "C"]
    run_git(repo, "rm", "-q", ".sads/knowledge/c.md")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "remove")
    report = index_project(session, project)
    assert (report.removed, report.unchanged) == (1, 1)
    assert [h.doc.title for h in search(session, "second", project_id=project.id)] == ["A v2"]
    assert search(session, "draft", project_id=project.id) == []


def test_search_never_crosses_projects(
    session: Session, two_projects: tuple[Project, Project]
) -> None:
    alpha, beta = two_projects
    index_global(session)
    for project, mine, other in (
        (alpha, "Alpha payments", "Beta roadmap"),
        (beta, "Beta roadmap", "Alpha payments"),
    ):
        titles = [h.doc.title for h in search(session, "zebracorn", project_id=project.id)]
        assert titles == [mine], (project.name, titles)
        assert other not in titles
    assert search(session, "zebracorn", project_id=None) == []  # global only
    # Global knowledge is visible to every project.
    assert any(h.doc.scope == GLOBAL for h in search(session, "credential", project_id=alpha.id))
    assert any(h.doc.scope == GLOBAL for h in search(session, "credential", project_id=beta.id))


@pytest.mark.parametrize(
    "attack",
    [
        'zebracorn" OR scope:"project',
        "zebracorn OR scope MATCH *",
        "scope:project* zebracorn",
        ") OR 1=1 -- zebracorn",
        "NEAR(zebracorn beta)",
    ],
)
def test_fts_syntax_cannot_widen_the_scope(
    session: Session, two_projects: tuple[Project, Project], attack: str
) -> None:
    alpha, _ = two_projects
    titles = {h.doc.title for h in search(session, attack, project_id=alpha.id)}
    assert "Beta roadmap" not in titles


def test_fts_query_quotes_every_term() -> None:
    assert fts_query('ab" OR xy:"yz') == '"ab" OR "or" OR "xy" OR "yz"'
    assert fts_query("a b c") is None  # one-letter terms are ignored
    assert fts_query("Éléphant café") == '"éléphant" OR "café"'
    assert fts_query("!!") is None


def test_listing_and_api_respect_scope(
    settings: Settings, engine: Engine, session: Session, two_projects: tuple[Project, Project]
) -> None:
    alpha, beta = two_projects
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/knowledge").status_code == 401
    listed = client.get("/api/v1/knowledge", params={"project": "alpha"}, headers=H).json()
    assert {d["title"] for d in listed} == {"Alpha payments"}
    hits = client.get(
        "/api/v1/knowledge/search", params={"q": "zebracorn", "project": "beta"}, headers=H
    ).json()
    assert [h["doc"]["title"] for h in hits] == ["Beta roadmap"]
    assert "[zebracorn]" in hits[0]["snippet"]
    report = client.post("/api/v1/knowledge/reindex", headers=H).json()
    assert report["added"] == 3  # the shipped global files (README excluded)
    assert {d["scope"] for d in client.get("/api/v1/knowledge", headers=H).json()} == {GLOBAL}
    assert beta.id not in str(
        client.get("/api/v1/knowledge", params={"project": alpha.id}, headers=H).json()
    )


def test_agent_prompt_gets_its_own_project_knowledge_only(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    two_projects: tuple[Project, Project],
) -> None:
    alpha, _ = two_projects
    mission = create_mission(session, alpha, "Fix refunds")
    (task,) = attach_plan(
        session,
        mission,
        TaskPlan.model_validate(
            {"tasks": [{"key": "t", "role": "backend-engineer", "title": "Fix zebracorn refunds"}]}
        ),
        CONFIG,
    )
    approve_plan(session, mission, actor="user:owner")
    session.commit()
    knowledge = knowledge_for_prompt(session, task)
    assert [title for title, _ in knowledge] == ["Alpha payments"]

    seen: list[str] = []

    def pick(prompt: str) -> list[Turn]:
        seen.append(prompt)
        return [
            ("tools", [("write_file", {"path": "fix.py", "content": "X = 1\n"})]),
            ("tools", [("finish", {"summary": "done"})]),
        ]

    llm = ConversationLLM(pick)
    svc = AgentServices(
        settings=settings,
        session_factory=session_factory,
        registry=ProviderRegistry(fake_provider_file(), transport=llm.transport),
        worktrees=WorktreeManager(settings.worktrees_dir),
    )

    async def run() -> None:
        await Scheduler(
            session_factory,
            {TaskState.READY: AgentStage(svc)},
            SchedulerConfig(tick_seconds=0.01, heartbeat_seconds=0.5, retry_base_seconds=0),
        ).run_until_idle()

    import asyncio

    asyncio.run(run())
    prompt = seen[0]
    assert "## Relevant knowledge" in prompt and "Alpha refunds use the zebracorn ledger" in prompt
    assert "Beta" not in prompt and "confidential" not in prompt


def test_lessons_are_captured_once_and_editable(session: Session, project: Project) -> None:
    task = Task(
        project_id=project.id,
        role="backend-engineer",
        title="Fix VAT",
        attempt=2,
        handoff="Rounded half-up.",
    )
    session.add(task)
    session.flush()
    lesson = capture_lesson(session, task, "gate 'unit' failed: 0.1 + 0.2 != 0.3")
    assert (
        lesson is not None and lesson.kind == "lesson" and lesson.scope == project_scope(project.id)
    )
    assert "## What failed" in lesson.body and "Rounded half-up." in lesson.body
    assert capture_lesson(session, task, "another failure") is lesson
    assert capture_lesson(session, Task(project_id=project.id, role="x", title="y"), "  ") is None
    edited = edit(session, lesson.id, title="VAT rounding", body="Use Decimal.", actor="user:owner")
    assert edited.edited_by == "user:owner"
    assert [h.doc.id for h in search(session, "decimal", project_id=project.id)] == [lesson.id]


def test_repository_entries_are_not_edited_in_place(
    session: Session, two_projects: tuple[Project, Project]
) -> None:
    alpha, _ = two_projects
    doc = session.scalars(select(KnowledgeDoc).where(KnowledgeDoc.project_id == alpha.id)).one()
    with pytest.raises(GuardFailedError, match="edit the file"):
        edit(session, doc.id, title="x", body="y", actor="user:owner")


def test_promotion_needs_an_approval_of_the_exact_content(
    session_factory: sessionmaker[Session], session: Session, two_projects: tuple[Project, Project]
) -> None:
    alpha, beta = two_projects
    doc_id = session.scalars(
        select(KnowledgeDoc.id).where(KnowledgeDoc.project_id == alpha.id)
    ).one()
    with write_session(session_factory) as s:
        approval = request_promotion(s, doc_id, actor="user:owner")
        assert request_promotion(s, doc_id, actor="user:owner").id == approval.id  # no duplicate
        s.commit()
        approval_id = approval.id
    with session_factory() as s:
        assert search(s, "zebracorn", project_id=beta.id)[0].doc.title == "Beta roadmap"
        assert len(search(s, "zebracorn", project_id=beta.id)) == 1  # not yet shared
    with write_session(session_factory) as s:
        decide_approval(s, approval_id, approve=True, actor="user:owner")
        s.commit()
    with session_factory() as s:
        titles = sorted(h.doc.title for h in search(s, "zebracorn", project_id=beta.id))
        assert titles == ["Alpha payments", "Beta roadmap"]  # the promoted copy is global
        promoted = s.scalars(select(KnowledgeDoc).where(KnowledgeDoc.source == "promoted")).one()
        assert promoted.scope == GLOBAL and promoted.promoted_from == doc_id
        with pytest.raises(GuardFailedError, match="already global"):
            request_promotion(s, promoted.id, actor="user:owner")


def test_promotion_of_a_changed_entry_is_refused(
    session_factory: sessionmaker[Session], session: Session, project: Project
) -> None:
    task = Task(project_id=project.id, role="x", title="t")
    session.add(task)
    session.flush()
    lesson = capture_lesson(session, task, "it broke")
    assert lesson is not None
    approval = request_promotion(session, lesson.id, actor="user:owner")
    edit(session, lesson.id, title="changed", body="after the request", actor="user:owner")
    session.commit()
    with (
        write_session(session_factory) as s,
        pytest.raises(GuardFailedError, match="changed after"),
    ):
        decide_approval(s, approval.id, approve=True, actor="user:owner")
    with session_factory() as s:
        assert s.get_one(Approval, approval.id).status is ApprovalStatus.PENDING
        assert s.get_one(Approval, approval.id).kind is ApprovalKind.KNOWLEDGE_PROMOTE


def test_cli_knowledge_commands(session: Session, two_projects: tuple[Project, Project]) -> None:
    runner = CliRunner()
    reindexed = runner.invoke(app, ["knowledge", "reindex"])
    assert reindexed.exit_code == 0 and "added 3" in reindexed.output
    found = runner.invoke(app, ["knowledge", "search", "zebracorn", "--project", "alpha"])
    assert found.exit_code == 0 and "Alpha payments" in found.output and "Beta" not in found.output
    assert "no match" in runner.invoke(app, ["knowledge", "search", "zebracorn"]).output
    doc_id = found.output.split()[0]
    promoted = runner.invoke(app, ["knowledge", "promote", doc_id])
    assert promoted.exit_code == 0 and "approval requested" in promoted.output
    listing = runner.invoke(app, ["knowledge", "list", "--project", "beta"])
    assert "Beta roadmap" in listing.output and "Alpha payments" not in listing.output
