"""Projects, missions and tasks."""

from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import select

from sads import services
from sads.api.deps import Ctx, ReadSession, WriteSession
from sads.api.schemas import (
    MissionDetailOut,
    MissionIn,
    MissionOut,
    PathIn,
    PlanIn,
    ProjectIn,
    ProjectInitIn,
    ProjectOut,
    ReasonIn,
    ScanOut,
    StackOut,
    TaskBudgetIn,
    TaskDetailOut,
    TaskOut,
    TemplateOut,
)
from sads.core.enums import MissionStatus, TaskState
from sads.db.models import Mission, Project
from sads.orchestrator.missions import mission_tasks
from sads.projects.registry import (
    archive_project,
    get_project,
    reload_project_config,
    set_task_budget,
)

router = APIRouter()


# --- projects --------------------------------------------------------------------------


@router.post("/projects/scan", response_model=ScanOut, tags=["projects"])
def scan_project(body: PathIn) -> ScanOut:
    report = services.scan(body.path)
    return ScanOut(
        path=str(report.path),
        is_git_repo=report.is_git_repo,
        is_repo_root=report.is_repo_root,
        current_branch=report.current_branch,
        head_commit=report.head_commit,
        remotes=report.remotes,
        dirty=report.dirty,
        file_count=report.file_count,
        truncated=report.truncated,
        extensions=report.extensions,
        stacks=[
            StackOut(**{k: v for k, v in asdict(s).items() if k != "gates"}) for s in report.stacks
        ],
        existing_config=report.existing_config.model_dump(mode="json")
        if report.existing_config
        else None,
        existing_config_error=report.existing_config_error,
        proposed_config=report.proposed_config.model_dump(mode="json"),
        warnings=report.warnings,
    )


@router.post(
    "/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED, tags=["projects"]
)
def add_project(body: ProjectIn, session: WriteSession, ctx: Ctx) -> Project:
    project = services.add_project(
        session, ctx.settings, body.path, config=body.config, write_config=body.write_config
    )
    session.commit()
    return project


@router.get("/templates", response_model=list[TemplateOut], tags=["projects"])
def list_project_templates() -> list[TemplateOut]:
    from sads.projects.templates import list_templates

    return [
        TemplateOut(name=t.name, description=t.description, files=[f.as_posix() for f in t.files()])
        for t in list_templates()
    ]


@router.post(
    "/projects/init",
    response_model=ProjectOut,
    status_code=status.HTTP_201_CREATED,
    tags=["projects"],
)
def init_project_from_template(body: ProjectInitIn, session: WriteSession, ctx: Ctx) -> Project:
    """Create a project from a template (folder, git repository, files, commit), then
    register it. Never overwrites a file."""
    from sads.projects.templates import init_project

    init_project(Path(body.path), body.template, name=body.name, description=body.description)
    project = services.add_project(
        session, ctx.settings, body.path, config=None, write_config=False
    )
    session.commit()
    return project


@router.get("/projects", response_model=list[ProjectOut], tags=["projects"])
def list_projects(session: ReadSession) -> list[Project]:
    return list(session.scalars(select(Project).order_by(Project.name)))


@router.get("/projects/{ref}", response_model=ProjectOut, tags=["projects"])
def show_project(ref: str, session: ReadSession) -> Project:
    return get_project(session, ref)


@router.post("/projects/{ref}/reload", response_model=ProjectOut, tags=["projects"])
def reload_project(ref: str, session: WriteSession) -> Project:
    project = get_project(session, ref)
    reload_project_config(session, project)
    services.reindex_knowledge(session, project.id)
    session.commit()
    return project


@router.put("/projects/{ref}/budget", response_model=ProjectOut, tags=["projects"])
def project_budget(ref: str, body: TaskBudgetIn, session: WriteSession, ctx: Ctx) -> Project:
    """Choose the per-task budget in SADS, in place of the one in .sads/project.yaml."""
    project = get_project(session, ref)
    set_task_budget(
        session,
        project,
        follow_file=body.follow_file,
        per_task_usd=body.per_task_usd,
        actor=ctx.settings.human_actor,
    )
    session.commit()
    return project


@router.post("/projects/{ref}/archive", response_model=ProjectOut, tags=["projects"])
def archive(ref: str, session: WriteSession) -> Project:
    project = get_project(session, ref)
    archive_project(session, project)
    session.commit()
    return project


# --- missions --------------------------------------------------------------------------


@router.post(
    "/projects/{ref}/missions",
    response_model=MissionOut,
    status_code=status.HTTP_201_CREATED,
    tags=["missions"],
)
def create_mission(ref: str, body: MissionIn, session: WriteSession) -> Mission:
    mission = services.create_mission(session, ref, body.goal)
    session.commit()
    return mission


@router.get("/missions", response_model=list[MissionOut], tags=["missions"])
def list_missions(
    session: ReadSession,
    project_id: str | None = None,
    mission_status: Annotated[MissionStatus | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[Mission]:
    stmt = select(Mission).order_by(Mission.created_at.desc()).limit(limit)
    if project_id:
        stmt = stmt.where(Mission.project_id == project_id)
    if mission_status:
        stmt = stmt.where(Mission.status == mission_status)
    return list(session.scalars(stmt))


@router.get("/missions/{mission_id}", response_model=MissionDetailOut, tags=["missions"])
def show_mission(mission_id: str, session: ReadSession) -> MissionDetailOut:
    mission = services.get_mission(session, mission_id)
    return MissionDetailOut(
        **MissionOut.model_validate(mission).model_dump(),
        tasks=[TaskOut.model_validate(t) for t in mission_tasks(session, mission)],
    )


@router.post("/missions/{mission_id}/plan", response_model=list[TaskOut], tags=["missions"])
def attach_plan(mission_id: str, body: PlanIn, session: WriteSession) -> list[TaskOut]:
    tasks = services.attach_plan(session, mission_id, body.plan)
    session.commit()
    return [TaskOut.model_validate(t) for t in tasks]


@router.put("/missions/{mission_id}/plan", response_model=list[TaskOut], tags=["missions"])
def edit_plan(mission_id: str, body: PlanIn, session: WriteSession, ctx: Ctx) -> list[TaskOut]:
    """Replace a proposed plan before it is approved (no task has started yet)."""
    tasks = services.replace_plan(session, ctx.settings, mission_id, body.plan)
    session.commit()
    return [TaskOut.model_validate(t) for t in tasks]


@router.post("/missions/{mission_id}/approve", response_model=MissionOut, tags=["missions"])
def approve(mission_id: str, body: ReasonIn, session: WriteSession, ctx: Ctx) -> Mission:
    mission = services.approve_plan(session, ctx.settings, mission_id, body.reason)
    session.commit()
    return mission


@router.post("/missions/{mission_id}/cancel", response_model=MissionOut, tags=["missions"])
def cancel_mission(mission_id: str, body: ReasonIn, session: WriteSession, ctx: Ctx) -> Mission:
    services.cancel_mission(session, ctx.settings, mission_id, body.reason)
    session.commit()
    return services.get_mission(session, mission_id)


# --- tasks -----------------------------------------------------------------------------


@router.get("/tasks", response_model=list[TaskOut], tags=["tasks"])
def list_tasks(
    session: ReadSession,
    project_id: str | None = None,
    mission_id: str | None = None,
    state: TaskState | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> list[TaskOut]:
    tasks = services.list_tasks(
        session, project_id=project_id, mission_id=mission_id, state=state, limit=limit
    )
    return [TaskOut.model_validate(t) for t in tasks]


@router.get("/tasks/{task_id}", response_model=TaskDetailOut, tags=["tasks"])
def show_task(task_id: str, session: ReadSession) -> TaskDetailOut:
    task = services.get_task(session, task_id)
    return TaskDetailOut(
        **TaskOut.model_validate(task).model_dump(),
        depends_on=services.task_dependencies(session, task_id),
    )


@router.post("/tasks/{task_id}/cancel", response_model=TaskOut, tags=["tasks"])
def cancel_task(task_id: str, body: ReasonIn, session: WriteSession, ctx: Ctx) -> TaskOut:
    task = services.cancel_task(session, ctx.settings, task_id, body.reason)
    session.commit()
    return TaskOut.model_validate(task)


@router.post("/tasks/{task_id}/requeue", response_model=TaskOut, tags=["tasks"])
def requeue_task(task_id: str, body: ReasonIn, session: WriteSession, ctx: Ctx) -> TaskOut:
    task = services.requeue_task(session, ctx.settings, task_id, body.reason)
    session.commit()
    return TaskOut.model_validate(task)
