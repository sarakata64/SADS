"""Use cases shared by the API and the CLI, so both apply the same rules.

Every function takes an open session (callers own the transaction) and the settings.
Mutating functions expect a ``write_session``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import ApprovalStatus, MissionStatus, TaskState
from sads.core.errors import ConfigurationError, GuardFailedError, NotFoundError
from sads.core.settings import Settings
from sads.db.models import Approval, Mission, Project, Task, TaskDependency
from sads.orchestrator import missions as mission_ops
from sads.orchestrator.state_machine import transition
from sads.projects.config import ProjectConfig, load_project_config, write_project_config
from sads.projects.registry import get_project, project_config, register_project
from sads.projects.scanner import ScanReport, scan_repository

REQUEUEABLE = frozenset({TaskState.NEEDS_HUMAN, TaskState.BLOCKED})


def scan(path: str) -> ScanReport:
    return scan_repository(Path(path))


def add_project(
    session: Session,
    settings: Settings,
    path: str,
    *,
    config: dict[str, Any] | None,
    write_config: bool,
) -> Project:
    """Register a repository.

    * ``config`` given: it was reviewed by a human. With ``write_config`` it is also
      written to ``.sads/project.yaml`` (refuses to overwrite an existing file).
    * ``config`` omitted: the repository must already contain a valid project file.
    """
    repo = Path(path).expanduser().resolve()
    if config is None:
        existing = load_project_config(repo)
        if existing is None:
            raise ConfigurationError(
                "no .sads/project.yaml in the repository: scan it, review the proposed "
                "configuration, then add it with that configuration"
            )
        parsed = existing
    else:
        parsed = ProjectConfig.model_validate(config)
    project = register_project(session, repo, parsed, forbidden_roots=settings.protected_roots)
    if config is not None and write_config:
        write_project_config(repo, parsed)
    from sads.knowledge.store import index_project

    index_project(session, project)  # committed .sads/knowledge, if any
    return project


def get_mission(session: Session, mission_id: str) -> Mission:
    mission = session.get(Mission, mission_id)
    if mission is None:
        raise NotFoundError(f"no mission '{mission_id}'")
    return mission


def get_task(session: Session, task_id: str) -> Task:
    task = session.get(Task, task_id)
    if task is None:
        raise NotFoundError(f"no task '{task_id}'")
    return task


def create_mission(session: Session, project_ref: str, goal: str) -> Mission:
    return mission_ops.create_mission(session, get_project(session, project_ref), goal)


def attach_plan(session: Session, mission_id: str, plan: dict[str, Any]) -> list[Task]:
    mission = get_mission(session, mission_id)
    project = session.get_one(Project, mission.project_id)
    return mission_ops.attach_plan(
        session, mission, mission_ops.TaskPlan.model_validate(plan), project_config(project)
    )


def replace_plan(
    session: Session, settings: Settings, mission_id: str, plan: dict[str, Any]
) -> list[Task]:
    mission = get_mission(session, mission_id)
    project = session.get_one(Project, mission.project_id)
    return mission_ops.replace_plan(
        session,
        mission,
        mission_ops.TaskPlan.model_validate(plan),
        project_config(project),
        actor=settings.human_actor,
    )


def approve_plan(
    session: Session, settings: Settings, mission_id: str, reason: str = ""
) -> Mission:
    mission = get_mission(session, mission_id)
    mission_ops.approve_plan(session, mission, actor=settings.human_actor, reason=reason)
    return mission


def cancel_mission(session: Session, settings: Settings, mission_id: str, reason: str = "") -> int:
    mission = get_mission(session, mission_id)
    if mission.status in (MissionStatus.COMPLETED, MissionStatus.CANCELLED):
        raise ConfigurationError(f"mission is already {mission.status}")
    return mission_ops.cancel_mission(session, mission, actor=settings.human_actor, reason=reason)


def cancel_task(session: Session, settings: Settings, task_id: str, reason: str = "") -> Task:
    task = get_task(session, task_id)
    transition(session, task, TaskState.CANCELLED, actor=settings.human_actor, reason=reason)
    return task


def requeue_task(session: Session, settings: Settings, task_id: str, reason: str = "") -> Task:
    """A human sends a task needing attention (NEEDS_HUMAN or BLOCKED) back to the queue."""
    task = get_task(session, task_id)
    if task.state not in REQUEUEABLE:
        raise GuardFailedError(
            f"only tasks in {sorted(s.value for s in REQUEUEABLE)} can be requeued; "
            f"this one is {task.state.value}"
        )
    transition(session, task, TaskState.READY, actor=settings.human_actor, reason=reason)
    return task


def list_tasks(
    session: Session,
    *,
    project_id: str | None = None,
    mission_id: str | None = None,
    state: TaskState | None = None,
    limit: int = 200,
) -> list[Task]:
    stmt = select(Task).order_by(Task.created_at.desc()).limit(limit)
    if project_id:
        stmt = stmt.where(Task.project_id == project_id)
    if mission_id:
        stmt = stmt.where(Task.mission_id == mission_id)
    if state:
        stmt = stmt.where(Task.state == state)
    return list(session.scalars(stmt))


def task_dependencies(session: Session, task_id: str) -> list[str]:
    return list(
        session.scalars(
            select(TaskDependency.depends_on_id).where(TaskDependency.task_id == task_id)
        )
    )


# --- approvals and delivery -----------------------------------------------------------


def integration_manager(settings: Settings) -> Any:
    from sads.vcs.integration import IntegrationManager
    from sads.vcs.worktree import WorktreeManager

    return IntegrationManager(WorktreeManager(settings.worktrees_dir), settings.home / "locks")


def list_approvals(session: Session, status: ApprovalStatus | None = None) -> list[Approval]:
    stmt = select(Approval).order_by(Approval.created_at.desc())
    if status is not None:
        stmt = stmt.where(Approval.status == status)
    return list(session.scalars(stmt.limit(500)))


def decide_approval(
    session: Session, settings: Settings, approval_id: str, *, approve: bool, reason: str = ""
) -> Approval:
    from sads.orchestrator.delivery import decide_approval as decide

    return decide(session, approval_id, approve=approve, actor=settings.human_actor, reason=reason)


def deliver_mission(session: Session, settings: Settings, mission_id: str) -> Any:
    from sads.orchestrator.delivery import deliver_mission as deliver

    return deliver(session, integration_manager(settings), mission_id, actor=settings.human_actor)


async def verify_mission(settings: Settings, session_factory: Any, mission_id: str) -> Any:
    """Re-run the gates on the mission's integration commit (evidence for delivery)."""
    from sads.orchestrator.quality import verify_mission as verify

    with session_factory() as s:
        if s.get(Mission, mission_id) is None:
            raise NotFoundError(f"no mission '{mission_id}'")
    return await verify(settings, session_factory, integration_manager(settings), mission_id)


def verify_audit(session: Session) -> Any:
    from sads.security.audit import verify_chain

    return verify_chain(session)


# --- knowledge -------------------------------------------------------------------------


def reindex_knowledge(session: Session, project_ref: str | None) -> Any:
    """Re-index one project's committed knowledge, or SADS's shipped global knowledge."""
    from sads.knowledge.store import index_global, index_project

    if project_ref is None:
        return index_global(session)
    return index_project(session, get_project(session, project_ref))


def search_knowledge(
    session: Session, query: str, project_ref: str | None, limit: int = 10
) -> list[Any]:
    from sads.knowledge.store import search

    project_id = get_project(session, project_ref).id if project_ref else None
    return search(session, query, project_id=project_id, limit=limit)


def list_knowledge(session: Session, project_ref: str | None) -> list[Any]:
    """Global entries, plus one project's entries when given. Never another project's."""
    from sads.db.models import KnowledgeDoc
    from sads.knowledge.store import GLOBAL, project_scope

    scopes = [GLOBAL]
    if project_ref:
        scopes.append(project_scope(get_project(session, project_ref).id))
    stmt = (
        select(KnowledgeDoc)
        .where(KnowledgeDoc.scope.in_(scopes))
        .order_by(KnowledgeDoc.scope, KnowledgeDoc.kind, KnowledgeDoc.title)
        .limit(500)
    )
    return list(session.scalars(stmt))


def get_knowledge(session: Session, doc_id: str) -> Any:
    from sads.db.models import KnowledgeDoc

    doc = session.get(KnowledgeDoc, doc_id)
    if doc is None:
        raise NotFoundError(f"no knowledge entry '{doc_id}'")
    return doc


def edit_knowledge(session: Session, settings: Settings, doc_id: str, title: str, body: str) -> Any:
    from sads.knowledge.store import edit

    return edit(session, doc_id, title=title, body=body, actor=settings.human_actor)


def promote_knowledge(session: Session, settings: Settings, doc_id: str) -> Approval:
    from sads.knowledge.store import request_promotion

    return request_promotion(session, doc_id, actor=settings.human_actor)


def metrics(session: Session, days: int = 7) -> Any:
    from sads.monitoring.metrics import compute

    return compute(session, days=days)
