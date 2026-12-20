"""Missions and task plans.

A mission is a goal on one project. A plan (produced by the Project Manager role in
phase 4, or supplied by a human) is validated, then stored as tasks and dependencies.
Nothing runs until a human approves the plan.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import (
    ApprovalKind,
    ApprovalStatus,
    MissionStatus,
    ProjectStatus,
    TaskKind,
    TaskState,
)
from sads.core.errors import GuardFailedError, SADSError
from sads.db.models import Approval, Mission, Project, Task, TaskDependency
from sads.db.types import utcnow
from sads.orchestrator.dependencies import find_cycle, topological_order
from sads.orchestrator.events import record_event
from sads.orchestrator.state_machine import HUMAN_ACTOR_PREFIX, TERMINAL, transition
from sads.projects.config import ProjectConfig

ROLE_PATTERN = r"^[a-z][a-z0-9-]{1,63}$"


class PlanError(SADSError):
    """The plan is structurally invalid."""


class PlannedTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    role: str = Field(pattern=ROLE_PATTERN)
    title: str = Field(min_length=3, max_length=300)
    spec: str = ""
    acceptance_criteria: list[str] = Field(default_factory=list)
    kind: TaskKind = TaskKind.CODE
    priority: int = Field(default=100, ge=0, le=1000)
    depends_on: list[str] = Field(default_factory=list)
    required_capabilities: list[str] = Field(default_factory=list)
    required_gates: list[str] | None = None
    max_attempts: int = Field(default=3, ge=1, le=10)
    timeout_s: int = Field(default=3600, ge=60, le=86_400)


class TaskPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = ""
    tasks: list[PlannedTask] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _structure(self) -> TaskPlan:
        keys = [t.key for t in self.tasks]
        duplicates = sorted({k for k in keys if keys.count(k) > 1})
        if duplicates:
            raise ValueError(f"duplicate task keys: {duplicates}")
        known = set(keys)
        for task in self.tasks:
            unknown = [d for d in task.depends_on if d not in known]
            if unknown:
                raise ValueError(f"task '{task.key}' depends on unknown tasks {unknown}")
            if task.key in task.depends_on:
                raise ValueError(f"task '{task.key}' depends on itself")
        cycle = find_cycle({t.key: t.depends_on for t in self.tasks})
        if cycle:
            raise ValueError(f"dependency cycle: {' -> '.join(cycle)}")
        return self


def create_mission(session: Session, project: Project, goal: str) -> Mission:
    if project.status is not ProjectStatus.ACTIVE:
        # The scheduler never runs tasks of an archived project: refuse rather than
        # create a mission that would wait forever.
        raise GuardFailedError(f"project '{project.name}' is archived; it takes no new missions")
    goal = goal.strip()
    if len(goal) < 5:
        raise PlanError("a mission goal needs at least a short sentence")
    mission = Mission(project_id=project.id, goal=goal)
    session.add(mission)
    session.flush()
    record_event(session, "mission.created", {"mission_id": mission.id}, project_id=project.id)
    return mission


def attach_plan(
    session: Session, mission: Mission, plan: TaskPlan, config: ProjectConfig
) -> list[Task]:
    """Store ``plan`` as tasks. The mission then waits for human approval."""
    if mission.status not in (MissionStatus.DRAFT, MissionStatus.PLANNING):
        raise PlanError(f"mission is {mission.status}; a plan can only be attached before approval")

    from sads.agents.roles import dispatchable_roles

    allowed_roles = set(dispatchable_roles())
    unknown_roles = sorted({t.role for t in plan.tasks if t.role not in allowed_roles})
    if unknown_roles:
        raise PlanError(
            f"unknown or non-dispatchable roles {unknown_roles}; allowed: {sorted(allowed_roles)}"
        )

    from sads.providers.types import Capability

    known_caps = {c.value for c in Capability}
    for planned in plan.tasks:
        bad = sorted(set(planned.required_capabilities) - known_caps)
        if bad:
            raise PlanError(
                f"task '{planned.key}' requires unknown capabilities {bad}; "
                f"known: {sorted(known_caps)}"
            )

    mandatory = config.mandatory_gates()
    for planned in plan.tasks:
        if planned.required_gates is not None:
            unknown = [g for g in planned.required_gates if g not in config.gates]
            if unknown:
                raise PlanError(f"task '{planned.key}' requires undeclared gates {unknown}")
        if planned.kind is TaskKind.CODE and not (planned.required_gates or mandatory):
            raise PlanError(
                f"task '{planned.key}' changes code but the project declares no mandatory gate; "
                "add gates to .sads/project.yaml first"
            )

    by_key: dict[str, Task] = {}
    order = topological_order({t.key: t.depends_on for t in plan.tasks})
    planned_by_key = {t.key: t for t in plan.tasks}
    for key in order:
        planned = planned_by_key[key]
        gates = planned.required_gates if planned.required_gates is not None else mandatory
        task = Task(
            project_id=mission.project_id,
            mission_id=mission.id,
            plan_key=planned.key,
            role=planned.role,
            title=planned.title,
            spec=planned.spec,
            acceptance_criteria=list(planned.acceptance_criteria),
            kind=planned.kind,
            priority=planned.priority,
            required_capabilities=list(planned.required_capabilities),
            required_gates=list(gates) if planned.kind is TaskKind.CODE else [],
            max_attempts=planned.max_attempts,
            timeout_s=planned.timeout_s,
        )
        session.add(task)
        by_key[key] = task
    session.flush()
    for planned in plan.tasks:
        for dep in planned.depends_on:
            session.add(
                TaskDependency(task_id=by_key[planned.key].id, depends_on_id=by_key[dep].id)
            )

    mission.plan = plan.model_dump(mode="json")
    mission.status = MissionStatus.AWAITING_PLAN_APPROVAL
    session.flush()
    record_event(
        session,
        "mission.plan_attached",
        {"mission_id": mission.id, "tasks": len(plan.tasks)},
        project_id=mission.project_id,
    )
    return [by_key[key] for key in order]


def replace_plan(
    session: Session, mission: Mission, plan: TaskPlan, config: ProjectConfig, *, actor: str
) -> list[Task]:
    """A human edits a proposed plan before approving it: the plan's tasks are replaced.

    Allowed only while the plan waits for approval, so no task has started: none has
    left ``pending``, and no run, gate result or approval refers to one. The new plan
    goes through the same checks as any plan (``attach_plan``). Raises before changing
    anything when the plan is invalid."""
    from sqlalchemy import delete, exists

    from sads.core.enums import AuditDecision
    from sads.db.models import GateResult, Run
    from sads.security.audit import append_audit

    if not actor.startswith(HUMAN_ACTOR_PREFIX):
        raise GuardFailedError("only a human can edit a mission plan")
    if mission.status is not MissionStatus.AWAITING_PLAN_APPROVAL:
        raise PlanError(
            f"mission is {mission.status}; a plan can only be edited while it awaits approval"
        )
    old = mission_tasks(session, mission)
    ids = [t.id for t in old]
    started = [t.plan_key or t.id for t in old if t.state is not TaskState.PENDING]
    referenced = ids and any(
        session.scalar(select(exists().where(model.task_id.in_(ids))))
        for model in (Run, GateResult, Approval)
    )
    if started or referenced:
        raise PlanError("some tasks of this plan already have activity; cancel the mission instead")

    old_plan = mission.plan
    session.execute(delete(TaskDependency).where(TaskDependency.task_id.in_(ids)))
    session.execute(delete(Task).where(Task.id.in_(ids)))
    session.expire_all()
    mission.status = MissionStatus.PLANNING
    session.flush()
    tasks = attach_plan(session, mission, plan, config)
    append_audit(
        session,
        actor=actor,
        action="mission:edit_plan",
        decision=AuditDecision.ALLOW,
        target=mission.id,
        reason=f"{len(ids)} planned tasks replaced by {len(tasks)}",
        project_id=mission.project_id,
    )
    record_event(
        session,
        "mission.plan_edited",
        {
            "mission_id": mission.id,
            "before": len((old_plan or {}).get("tasks", [])),
            "after": len(tasks),
            "actor": actor,
        },
        project_id=mission.project_id,
    )
    return tasks


def approve_plan(session: Session, mission: Mission, *, actor: str, reason: str = "") -> None:
    if not actor.startswith(HUMAN_ACTOR_PREFIX):
        raise GuardFailedError("only a human can approve a mission plan")
    if mission.status is not MissionStatus.AWAITING_PLAN_APPROVAL:
        raise PlanError(f"mission is {mission.status}, not awaiting plan approval")
    session.add(
        Approval(
            project_id=mission.project_id,
            kind=ApprovalKind.PLAN,
            payload={"mission_id": mission.id},
            requested_by="sads",
            status=ApprovalStatus.APPROVED,
            decided_by=actor,
            decided_at=utcnow(),
            reason=reason,
        )
    )
    mission.status = MissionStatus.RUNNING
    record_event(
        session,
        "mission.approved",
        {"mission_id": mission.id, "actor": actor},
        project_id=mission.project_id,
    )
    session.flush()


def cancel_mission(session: Session, mission: Mission, *, actor: str, reason: str = "") -> int:
    cancelled = 0
    for task in mission_tasks(session, mission):
        if task.state not in TERMINAL:
            transition(
                session,
                task,
                TaskState.CANCELLED,
                actor=actor,
                reason=reason or "mission cancelled",
            )
            cancelled += 1
    mission.status = MissionStatus.CANCELLED
    record_event(
        session, "mission.cancelled", {"mission_id": mission.id}, project_id=mission.project_id
    )
    session.flush()
    return cancelled


def mission_tasks(session: Session, mission: Mission) -> list[Task]:
    return list(
        session.scalars(select(Task).where(Task.mission_id == mission.id).order_by(Task.created_at))
    )


def refresh_mission_status(session: Session, mission: Mission) -> MissionStatus:
    """Roll task states up into the mission status (only while it is running)."""
    if mission.status is not MissionStatus.RUNNING:
        return mission.status
    states = [t.state for t in mission_tasks(session, mission)]
    if states and all(s is TaskState.DONE for s in states):
        mission.status = MissionStatus.COMPLETED
    elif states and all(s in TERMINAL for s in states):
        mission.status = MissionStatus.FAILED
    if mission.status is not MissionStatus.RUNNING:
        record_event(
            session,
            "mission.finished",
            {"mission_id": mission.id, "status": mission.status.value},
            project_id=mission.project_id,
        )
    return mission.status


def summarize(session: Session, mission: Mission) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for task in mission_tasks(session, mission):
        counts[task.state.value] = counts.get(task.state.value, 0) + 1
    return {"mission_id": mission.id, "status": mission.status.value, "tasks": counts}


def slug(text: str, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit] or "task"
