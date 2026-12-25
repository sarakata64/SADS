"""The mission queue: goals that become missions one after another, on their own.

A project's queue is an ordered list of goals. The scheduler process starts the first
waiting goal when the project has no open mission, that is when every earlier mission
was delivered or cancelled. It creates the mission and has the Project Manager plan it.
Nothing else changes: the plan waits for a person's approval, and so does the
delivery. Missions therefore always start from the result of the one before.

A mission that fails, or that a person leaves undelivered, holds the queue: nothing
moves until a person delivers or cancels it. The queue also waits while scheduling is
paused.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sads.core.enums import MissionStatus, ProjectStatus, QueueItemStatus
from sads.core.errors import GuardFailedError, NotFoundError, SADSError
from sads.core.logging import get_logger
from sads.db.models import Mission, Project, QueuedMission
from sads.db.session import write_session
from sads.db.types import utcnow
from sads.orchestrator.control import scheduling_wish
from sads.orchestrator.events import record_event
from sads.orchestrator.missions import create_mission

log = get_logger("application")

QUEUE_ACTOR = "sads:queue"
MAX_WAITING = 200
GOAL_MIN, GOAL_MAX, TITLE_MAX = 5, 20_000, 200
STEP = 10  # positions leave room between items


class QueueError(SADSError):
    """The queue cannot take this change."""


@dataclass(frozen=True)
class QueueState:
    waiting: list[QueuedMission]
    started: list[QueuedMission]  # most recent first
    blocked_by: Mission | None  # the open mission the next goal waits for
    paused: bool  # scheduling paused by a person


def blocking_mission(session: Session, project_id: str) -> Mission | None:
    """The project's oldest mission that is neither delivered nor cancelled."""
    return session.scalars(
        select(Mission)
        .where(
            Mission.project_id == project_id,
            Mission.status != MissionStatus.CANCELLED,
            Mission.delivered_at.is_(None),
        )
        .order_by(Mission.created_at)
        .limit(1)
    ).first()


def waiting(session: Session, project_id: str) -> list[QueuedMission]:
    return list(
        session.scalars(
            select(QueuedMission)
            .where(
                QueuedMission.project_id == project_id,
                QueuedMission.status == QueueItemStatus.WAITING,
            )
            .order_by(QueuedMission.position, QueuedMission.created_at)
        )
    )


def queue_state(session: Session, project_id: str, *, history: int = 20) -> QueueState:
    started = list(
        session.scalars(
            select(QueuedMission)
            .where(
                QueuedMission.project_id == project_id,
                QueuedMission.status == QueueItemStatus.STARTED,
            )
            .order_by(QueuedMission.started_at.desc())
            .limit(history)
        )
    )
    return QueueState(
        waiting=waiting(session, project_id),
        started=started,
        blocked_by=blocking_mission(session, project_id),
        paused=scheduling_wish(session).paused,
    )


def _clean(goal: str, title: str) -> tuple[str, str]:
    goal, title = goal.strip(), " ".join(title.split())
    if len(goal) < GOAL_MIN:
        raise QueueError("a mission goal needs at least a short sentence")
    if len(goal) > GOAL_MAX:
        raise QueueError(f"a mission goal is at most {GOAL_MAX} characters")
    return goal, title[:TITLE_MAX]


def add_goals(
    session: Session,
    project: Project,
    goals: list[tuple[str, str]],
    *,
    actor: str,
    roadmap_id: str | None = None,
) -> list[QueuedMission]:
    """Append ``(title, goal)`` pairs to the end of the project's queue, in order."""
    if project.status is not ProjectStatus.ACTIVE:
        raise GuardFailedError(f"project '{project.name}' is archived; it takes no new missions")
    if not goals:
        raise QueueError("nothing to add")
    cleaned = [_clean(goal, title) for title, goal in goals]
    count = len(waiting(session, project.id))
    if count + len(cleaned) > MAX_WAITING:
        raise QueueError(f"a queue holds at most {MAX_WAITING} waiting missions")
    last = session.scalar(
        select(func.max(QueuedMission.position)).where(QueuedMission.project_id == project.id)
    )
    position = (last or 0) + STEP
    items = []
    for goal, title in cleaned:
        item = QueuedMission(
            project_id=project.id,
            position=position,
            title=title,
            goal=goal,
            roadmap_id=roadmap_id,
            added_by=actor,
        )
        session.add(item)
        items.append(item)
        position += STEP
    session.flush()
    record_event(
        session,
        "queue.changed",
        {"added": len(items), "by": actor, "roadmap_id": roadmap_id},
        project_id=project.id,
    )
    return items


def get_item(session: Session, item_id: str) -> QueuedMission:
    item = session.get(QueuedMission, item_id)
    if item is None:
        raise NotFoundError(f"no queued mission '{item_id}'")
    return item


def _waiting_item(session: Session, item_id: str) -> QueuedMission:
    item = get_item(session, item_id)
    if item.status is not QueueItemStatus.WAITING:
        raise QueueError("this mission has already started; change it on its mission page")
    return item


def edit_item(
    session: Session,
    item_id: str,
    *,
    actor: str,
    goal: str | None = None,
    title: str | None = None,
    index: int | None = None,
) -> QueuedMission:
    """Change a waiting goal, its title, or its place (``index`` 0 = next to start)."""
    item = _waiting_item(session, item_id)
    if goal is not None or title is not None:
        item.goal, item.title = _clean(
            goal if goal is not None else item.goal, title if title is not None else item.title
        )
    if index is not None:
        order = [i for i in waiting(session, item.project_id) if i.id != item.id]
        order.insert(max(0, min(index, len(order))), item)
        for n, each in enumerate(order, start=1):
            each.position = n * STEP
    session.flush()
    record_event(
        session, "queue.changed", {"edited": item.id, "by": actor}, project_id=item.project_id
    )
    return item


def remove_item(session: Session, item_id: str, *, actor: str) -> None:
    item = _waiting_item(session, item_id)
    project_id = item.project_id
    session.delete(item)
    session.flush()
    record_event(session, "queue.changed", {"removed": item_id, "by": actor}, project_id=project_id)


def start_next(session: Session, project: Project) -> Mission | None:
    """Turn the first waiting goal into a mission when nothing else is open. Call it in
    a write session (``BEGIN IMMEDIATE``): two schedulers cannot both start one."""
    if project.status is not ProjectStatus.ACTIVE:
        return None
    if blocking_mission(session, project.id) is not None:
        return None
    items = waiting(session, project.id)
    if not items:
        return None
    item = items[0]
    mission = create_mission(session, project, item.goal)
    item.status = QueueItemStatus.STARTED
    item.mission_id = mission.id
    item.started_at = utcnow()
    session.flush()
    record_event(
        session,
        "queue.started",
        {"mission_id": mission.id, "item_id": item.id, "left": len(items) - 1},
        project_id=project.id,
    )
    return mission


def start_due(session: Session) -> list[str]:
    """Start the next mission of every project whose queue can move. Returns their ids."""
    if scheduling_wish(session).paused:
        return []
    project_ids = session.scalars(
        select(QueuedMission.project_id)
        .where(QueuedMission.status == QueueItemStatus.WAITING)
        .distinct()
    ).all()
    started = []
    for project_id in project_ids:
        project = session.get(Project, project_id)
        if project is None:
            continue
        mission = start_next(session, project)
        if mission is not None:
            started.append(mission.id)
    return started


Planner = Callable[[Any, str], Awaitable[Any]]


class QueueRunner:
    """Runs next to the scheduler: starts queued missions and has them planned."""

    def __init__(self, services: Any, *, interval_s: float = 10.0, plan: Planner | None = None):
        self.services = services
        self.interval_s = interval_s
        if plan is None:
            from sads.orchestrator.planner import plan_mission

            plan = plan_mission
        self.plan = plan

    async def round(self) -> list[str]:
        """Start what can start, then plan it. Returns the missions started."""

        def start() -> list[str]:
            with write_session(self.services.session_factory) as s:
                ids = start_due(s)
                s.commit()
                return ids

        started = await asyncio.to_thread(start)
        for mission_id in started:
            try:
                await self.plan(self.services, mission_id)
            except asyncio.CancelledError:  # the scheduler is stopping
                await asyncio.to_thread(self._back_to_draft, mission_id)
                raise
            except Exception:  # recorded as mission.planning_failed; the mission stays a draft
                log.exception("planning a queued mission failed", extra={"mission_id": mission_id})
        return started

    def _back_to_draft(self, mission_id: str) -> None:
        """A planning cut short leaves a draft that a person can plan again."""
        with write_session(self.services.session_factory) as s:
            mission = s.get(Mission, mission_id)
            if mission is not None and mission.status is MissionStatus.PLANNING:
                mission.status = MissionStatus.DRAFT
                record_event(
                    s,
                    "mission.planning_failed",
                    {"mission_id": mission_id, "error": "interrupted: SADS was stopping"},
                    project_id=mission.project_id,
                )
                s.commit()

    async def run_forever(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            try:
                await self.round()
            except Exception:
                log.exception("mission queue round failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), timeout=self.interval_s)
