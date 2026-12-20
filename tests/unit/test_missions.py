from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import ApprovalKind, MissionStatus, TaskKind, TaskState
from sads.core.errors import GuardFailedError
from sads.db.models import Approval, Project, TaskDependency
from sads.orchestrator.missions import (
    PlanError,
    TaskPlan,
    approve_plan,
    attach_plan,
    cancel_mission,
    create_mission,
    mission_tasks,
)
from sads.projects.config import GateSpec, ProjectConfig

CONFIG = ProjectConfig(
    name="demo",
    gates={
        "build": GateSpec(command=["make"]),
        "unit": GateSpec(command=["make", "test"]),
        "e2e": GateSpec(command=["make", "e2e"], mandatory=False),
    },
)


def plan(*tasks: dict[str, Any]) -> TaskPlan:
    return TaskPlan.model_validate({"tasks": list(tasks)})


def t(key: str, **kw: Any) -> dict[str, Any]:
    return {"key": key, "role": "backend-engineer", "title": f"task {key}", **kw}


@pytest.mark.parametrize(
    ("tasks", "message"),
    [
        ([t("a"), t("a")], "duplicate"),
        ([t("a", depends_on=["zz"])], "unknown"),
        ([t("a", depends_on=["a"])], "itself"),
        ([t("a", depends_on=["b"]), t("b", depends_on=["a"])], "cycle"),
        ([{"key": "a", "role": "Bad Role", "title": "xxx"}], "role"),
    ],
)
def test_invalid_plans(tasks: list[dict[str, Any]], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        plan(*tasks)


def test_empty_plan_rejected() -> None:
    with pytest.raises(ValidationError):
        TaskPlan(tasks=[])


def test_attach_plan_creates_tasks_and_waits_for_approval(
    session: Session, project: Project
) -> None:
    mission = create_mission(session, project, "Add a health endpoint")
    created = attach_plan(
        session,
        mission,
        plan(
            t("api", depends_on=["design"]),
            t("design", role="software-architect", kind="analysis"),
            t("e2e", depends_on=["api"], required_gates=["e2e"], role="qa-engineer"),
        ),
        CONFIG,
    )
    assert [task.plan_key for task in created] == ["design", "api", "e2e"]
    by_key = {task.plan_key: task for task in created}
    assert by_key["design"].required_gates == []  # analysis tasks need no gates
    assert by_key["api"].required_gates == ["build", "unit"]  # project mandatory gates
    assert by_key["e2e"].required_gates == ["e2e"]
    deps = session.scalars(select(TaskDependency)).all()
    assert {(d.task_id, d.depends_on_id) for d in deps} == {
        (by_key["api"].id, by_key["design"].id),
        (by_key["e2e"].id, by_key["api"].id),
    }
    assert mission.status is MissionStatus.AWAITING_PLAN_APPROVAL
    assert all(task.state is TaskState.PENDING for task in created)


def test_plan_with_undeclared_gate_rejected(session: Session, project: Project) -> None:
    mission = create_mission(session, project, "Do something useful")
    with pytest.raises(PlanError, match="undeclared"):
        attach_plan(session, mission, plan(t("a", required_gates=["nope"])), CONFIG)


def test_code_task_needs_some_gate(session: Session, project: Project) -> None:
    mission = create_mission(session, project, "Do something useful")
    with pytest.raises(PlanError, match="no mandatory gate"):
        attach_plan(session, mission, plan(t("a")), ProjectConfig(name="demo"))
    attach_plan(
        session, mission, plan(t("a", kind=TaskKind.ANALYSIS.value)), ProjectConfig(name="demo")
    )


def test_only_humans_approve_and_approval_is_recorded(session: Session, project: Project) -> None:
    mission = create_mission(session, project, "Do something useful")
    attach_plan(session, mission, plan(t("a")), CONFIG)
    with pytest.raises(GuardFailedError):
        approve_plan(session, mission, actor="sads")
    approve_plan(session, mission, actor="user:owner", reason="looks good")
    assert mission.status is MissionStatus.RUNNING
    approval = session.scalars(select(Approval)).one()
    assert approval.kind is ApprovalKind.PLAN
    assert approval.decided_by == "user:owner"
    with pytest.raises(PlanError):
        attach_plan(session, mission, plan(t("b")), CONFIG)


def test_cancel_mission_cancels_open_tasks(session: Session, project: Project) -> None:
    mission = create_mission(session, project, "Do something useful")
    attach_plan(session, mission, plan(t("a"), t("b", depends_on=["a"])), CONFIG)
    assert cancel_mission(session, mission, actor="user:owner") == 2
    assert {task.state for task in mission_tasks(session, mission)} == {TaskState.CANCELLED}
    assert mission.status is MissionStatus.CANCELLED


def test_short_goal_rejected(session: Session, project: Project) -> None:
    with pytest.raises(PlanError):
        create_mission(session, project, "  x ")
