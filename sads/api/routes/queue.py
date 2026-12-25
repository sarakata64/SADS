"""Mission queue and roadmaps: missions that start one after another, and the list of
missions the Project Manager proposes from a specification."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from sads.api.deps import Ctx, ReadSession, WriteSession
from sads.core.enums import MissionStatus, QueueItemStatus, RoadmapStatus
from sads.db.models import Mission, Roadmap
from sads.orchestrator.queue import (
    GOAL_MAX,
    TITLE_MAX,
    add_goals,
    edit_item,
    get_item,
    queue_state,
    remove_item,
)
from sads.orchestrator.roadmap import (
    approve_roadmap,
    edit_roadmap,
    get_roadmap,
    propose_roadmap,
    reject_roadmap,
    request_roadmap,
)
from sads.projects.registry import get_project

router = APIRouter(tags=["queue"])
log = logging.getLogger(__name__)


class QueuedOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    title: str
    goal: str
    status: QueueItemStatus
    roadmap_id: str | None
    mission_id: str | None
    added_by: str
    created_at: datetime
    started_at: datetime | None


class Blocker(BaseModel):
    id: str
    goal: str
    status: MissionStatus


class QueueOut(BaseModel):
    project_id: str
    waiting: list[QueuedOut]
    started: list[QueuedOut]
    blocked_by: Blocker | None
    paused: bool
    mission_status: dict[str, MissionStatus]  # of the started items' missions


class GoalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str = Field(min_length=5, max_length=GOAL_MAX)
    title: str = Field(default="", max_length=TITLE_MAX)


class QueueAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goals: list[GoalIn] = Field(min_length=1, max_length=200)


class QueueChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    goal: str | None = Field(default=None, min_length=5, max_length=GOAL_MAX)
    title: str | None = Field(default=None, max_length=TITLE_MAX)
    index: int | None = Field(default=None, ge=0, le=1000)


class RoadmapIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spec: str = Field(min_length=1, max_length=500)
    instructions: str = Field(default="", max_length=4000)


class RoadmapOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    spec_path: str
    instructions: str
    status: RoadmapStatus
    proposal: dict[str, Any] | None
    error: str
    run_id: str | None
    decided_by: str | None
    decided_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RoadmapEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proposal: dict[str, Any]


class Decision(BaseModel):
    reason: str = Field(default="", max_length=2000)


def _queue(session: Any, project_id: str) -> QueueOut:
    state = queue_state(session, project_id)
    ids = [i.mission_id for i in state.started if i.mission_id]
    statuses = (
        {m.id: m.status for m in session.scalars(select(Mission).where(Mission.id.in_(ids)))}
        if ids
        else {}
    )
    blocker = state.blocked_by
    return QueueOut(
        project_id=project_id,
        waiting=[QueuedOut.model_validate(i) for i in state.waiting],
        started=[QueuedOut.model_validate(i) for i in state.started],
        blocked_by=(
            Blocker(id=blocker.id, goal=blocker.goal[:300], status=blocker.status)
            if blocker
            else None
        ),
        paused=state.paused,
        mission_status=statuses,
    )


@router.get("/projects/{ref}/queue", response_model=QueueOut)
def get_queue(ref: str, session: ReadSession) -> QueueOut:
    """The goals waiting their turn, those already started, and what the next one waits
    for."""
    return _queue(session, get_project(session, ref).id)


@router.post("/projects/{ref}/queue", response_model=QueueOut, status_code=201)
def add_to_queue(ref: str, body: QueueAdd, ctx: Ctx, session: WriteSession) -> QueueOut:
    """Append goals to the end of the queue, in the order given."""
    project = get_project(session, ref)
    add_goals(
        session,
        project,
        [(g.title, g.goal) for g in body.goals],
        actor=ctx.settings.human_actor,
    )
    session.commit()
    return _queue(session, project.id)


@router.patch("/queue/{item_id}", response_model=QueueOut)
def change_queued(item_id: str, body: QueueChange, ctx: Ctx, session: WriteSession) -> QueueOut:
    """Change a waiting goal, its title, or its place (``index`` 0 starts next)."""
    item = edit_item(
        session,
        item_id,
        actor=ctx.settings.human_actor,
        goal=body.goal,
        title=body.title,
        index=body.index,
    )
    session.commit()
    return _queue(session, item.project_id)


@router.delete("/queue/{item_id}", response_model=QueueOut)
def remove_queued(item_id: str, ctx: Ctx, session: WriteSession) -> QueueOut:
    project_id = get_item(session, item_id).project_id
    remove_item(session, item_id, actor=ctx.settings.human_actor)
    session.commit()
    return _queue(session, project_id)


@router.get("/projects/{ref}/roadmaps", response_model=list[RoadmapOut])
def list_roadmaps(ref: str, session: ReadSession) -> list[Roadmap]:
    project = get_project(session, ref)
    return list(
        session.scalars(
            select(Roadmap)
            .where(Roadmap.project_id == project.id)
            .order_by(Roadmap.created_at.desc())
            .limit(20)
        )
    )


@router.post(
    "/projects/{ref}/roadmaps", response_model=RoadmapOut, status_code=status.HTTP_202_ACCEPTED
)
async def new_roadmap(ref: str, body: RoadmapIn, ctx: Ctx, session: WriteSession) -> Roadmap:
    """Have the Project Manager read ``spec`` (a file of the repository) and propose the
    missions it calls for. The answer arrives as a ``roadmap.proposed`` event."""
    from sads.api.routes.agents import _agent_services

    project = get_project(session, ref)
    roadmap = request_roadmap(
        session,
        project,
        body.spec,
        actor=ctx.settings.human_actor,
        instructions=body.instructions,
    )
    session.commit()
    services = _agent_services(ctx)
    jobs: set[asyncio.Task[Any]] = ctx.services.setdefault("planning_jobs", set())
    roadmap_id = roadmap.id

    async def job() -> None:
        try:
            await propose_roadmap(services, roadmap_id)
        except Exception:  # recorded on the roadmap and as a roadmap.failed event
            log.exception("roadmap proposal failed", extra={"roadmap_id": roadmap_id})

    task = asyncio.create_task(job())
    jobs.add(task)
    task.add_done_callback(jobs.discard)
    return roadmap


@router.get("/roadmaps/{roadmap_id}", response_model=RoadmapOut)
def show_roadmap(roadmap_id: str, session: ReadSession) -> Roadmap:
    return get_roadmap(session, roadmap_id)


@router.put("/roadmaps/{roadmap_id}", response_model=RoadmapOut)
def change_roadmap(roadmap_id: str, body: RoadmapEdit, session: WriteSession) -> Roadmap:
    """Replace the proposed missions (``{"summary", "missions": [{"title", "goal",
    "phase"}]}``) before approving them."""
    roadmap = edit_roadmap(session, roadmap_id, body.proposal)
    session.commit()
    return roadmap


@router.post("/roadmaps/{roadmap_id}/approve", response_model=QueueOut)
def approve(roadmap_id: str, ctx: Ctx, session: WriteSession) -> QueueOut:
    """Put the proposed missions at the end of the project's queue."""
    items = approve_roadmap(session, roadmap_id, actor=ctx.settings.human_actor)
    session.commit()
    return _queue(session, items[0].project_id)


@router.post("/roadmaps/{roadmap_id}/reject", response_model=RoadmapOut)
def reject(roadmap_id: str, body: Decision, ctx: Ctx, session: WriteSession) -> Roadmap:
    roadmap = reject_roadmap(
        session, roadmap_id, actor=ctx.settings.human_actor, reason=body.reason
    )
    session.commit()
    return roadmap
