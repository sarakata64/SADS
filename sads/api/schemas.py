"""API response and request models."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from sads.core.enums import (
    Classification,
    MissionStatus,
    ProjectStatus,
    TaskKind,
    TaskState,
)


class Check(BaseModel):
    ok: bool
    detail: str


class HealthOut(BaseModel):
    status: str
    version: str
    checks: dict[str, Check]


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    ts: datetime
    topic: str
    project_id: str | None
    payload: dict[str, Any]


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    repo_path: str
    default_branch: str
    protected_branches: list[str]
    classification: Classification
    status: ProjectStatus
    config: dict[str, Any]
    config_sha: str
    created_at: datetime


class StackOut(BaseModel):
    stack: str
    evidence: list[str]
    roles: list[str]


class ScanOut(BaseModel):
    path: str
    is_git_repo: bool
    is_repo_root: bool
    current_branch: str | None
    head_commit: str | None
    remotes: dict[str, str]
    dirty: bool
    file_count: int
    truncated: bool
    extensions: dict[str, int]
    stacks: list[StackOut]
    existing_config: dict[str, Any] | None
    existing_config_error: str | None
    proposed_config: dict[str, Any]
    warnings: list[str]


class PathIn(BaseModel):
    path: str = Field(min_length=1)


class ProjectIn(BaseModel):
    path: str = Field(min_length=1)
    config: dict[str, Any] | None = None
    write_config: bool = False


class MissionIn(BaseModel):
    goal: str = Field(min_length=5, max_length=20_000)


class PlanIn(BaseModel):
    plan: dict[str, Any]


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=2000)


class MissionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    goal: str
    status: MissionStatus
    plan: dict[str, Any] | None
    integration_branch: str | None
    delivered_commit: str | None = None
    delivered_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    mission_id: str | None
    plan_key: str | None
    role: str
    title: str
    spec: str
    acceptance_criteria: list[str]
    kind: TaskKind
    priority: int
    state: TaskState
    attempt: int
    max_attempts: int
    required_gates: list[str]
    required_capabilities: list[str]
    branch: str | None
    head_commit: str | None
    last_error: str
    handoff: str
    retry_at: datetime | None
    lease_owner: str | None
    created_at: datetime
    updated_at: datetime


class TaskDetailOut(TaskOut):
    depends_on: list[str]


class MissionDetailOut(MissionOut):
    tasks: list[TaskOut]


class ApprovalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    task_id: str | None
    mission_id: str | None
    kind: str
    payload: dict[str, Any]
    requested_by: str
    status: str
    decided_by: str | None
    decided_at: datetime | None
    reason: str
    created_at: datetime


class DeliveryOut(BaseModel):
    delivered: bool
    commit: str
    approval: ApprovalOut


class VerificationOut(BaseModel):
    mission_id: str
    commit: str
    passed: bool
    results: dict[str, str]
    report: str


class AuditVerifyOut(BaseModel):
    ok: bool
    checked: int
    first_broken_seq: int | None = None
    detail: str = ""
