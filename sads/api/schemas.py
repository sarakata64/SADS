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


class LoginExchangeIn(BaseModel):
    code: str = Field(min_length=1, max_length=128)


class LoginExchangeOut(BaseModel):
    token: str


class PreviewLinkOut(BaseModel):
    url: str  # relative to the API's origin; signed, works without the token until expiry
    commit: str
    entry: str  # the page the link opens ("" when no index page was found)
    expires_at: int  # Unix time


class TemplateOut(BaseModel):
    name: str
    description: str
    files: list[str]


class ProjectInitIn(BaseModel):
    path: str = Field(min_length=1)
    template: str = Field(min_length=1)
    name: str | None = None
    description: str = Field(default="", max_length=4000)


class HealthOut(BaseModel):
    status: str  # from ``checks`` only: what the API itself needs
    version: str
    checks: dict[str, Check]
    # Scheduler and providers: reported, but a stopped scheduler does not make the API
    # unhealthy.
    services: dict[str, Check] = Field(default_factory=dict)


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
    # Per-task budget chosen in SADS: None follows .sads/project.yaml, {} is no limit.
    budget_override: dict[str, Any] | None = None
    created_at: datetime


class TaskBudgetIn(BaseModel):
    """The per-task budget: the file's value again, a limit in USD, or no limit (null)."""

    follow_file: bool = False
    per_task_usd: float | None = Field(default=None, gt=0, le=1000)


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


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str | None
    mission_id: str | None
    project_id: str | None
    purpose: str
    role: str
    provider_id: str
    model: str
    runtime: str
    outcome: str
    summary: str
    error: str
    denials: list[str]
    tokens_in: int
    tokens_out: int
    cost_estimate: float
    cost_is_estimate: bool
    exit_code: int | None
    started_at: datetime
    ended_at: datetime | None


class TranscriptOut(BaseModel):
    run_id: str
    truncated: bool
    entries: list[dict[str, Any]]


class GateResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    task_id: str | None
    mission_id: str | None
    gate: str
    command: str
    status: str
    exit_code: int | None
    duration_s: float
    log_sha256: str | None
    commit_sha: str
    created_at: datetime


class AuditEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    seq: int
    ts: datetime
    project_id: str | None
    run_id: str | None
    actor: str
    action: str
    target: str
    decision: str
    reason: str
    hash: str


class CostRowOut(BaseModel):
    day: str
    provider_id: str
    model: str
    runs: int
    tokens_in: int
    tokens_out: int
    cost_usd: float
    estimated: bool


class CostsOut(BaseModel):
    since: str
    total_usd: float
    rows: list[CostRowOut]


class ApprovalPreviewOut(BaseModel):
    approval_id: str
    kind: str
    payload: dict[str, Any]
    command: str | None = None
    stat: str = ""
    diff: str = ""
    diff_truncated: bool = False


class RunStatsOut(BaseModel):
    role: str
    provider_id: str
    model: str
    runs: int
    succeeded: int
    failed: int
    success_rate: float | None
    avg_duration_s: float | None


class GateStatsOut(BaseModel):
    gate: str
    runs: int
    passed: int
    failed: int
    skipped: int
    pass_rate: float | None


class MetricsOut(BaseModel):
    since: datetime
    runs: list[RunStatsOut]
    gates: list[GateStatsOut]
    queue: dict[str, int]
    tasks_by_state: dict[str, int]


class KnowledgeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    scope: str
    project_id: str | None
    kind: str
    source: str
    path: str
    title: str
    body: str
    task_id: str | None
    promoted_from: str | None
    edited_by: str | None
    updated_at: datetime


class KnowledgeHitOut(BaseModel):
    doc: KnowledgeOut
    snippet: str


class KnowledgeEditIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    body: str = Field(max_length=100_000)


class IndexOut(BaseModel):
    added: int
    updated: int
    removed: int
    unchanged: int
