"""ORM models: the persistent source of truth for SADS.

Rule: ``Task.state`` is only ever changed through ``sads.orchestrator.state_machine``.
A validator enforces it for persistent objects.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    inspect,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, validates

from sads.core.enums import (
    ApprovalKind,
    ApprovalStatus,
    AuditDecision,
    Classification,
    GateStatus,
    MissionStatus,
    ProjectStatus,
    QueueItemStatus,
    RoadmapStatus,
    RunOutcome,
    TaskKind,
    TaskState,
)
from sads.core.errors import DirectStateMutationError
from sads.db.types import UTCDateTime, utcnow


def new_id() -> str:
    return uuid.uuid4().hex


def _enum[E: StrEnum](enum_cls: type[E]) -> Enum:
    """Store enums as their string values in a VARCHAR (portable, migration-friendly)."""
    return Enum(
        enum_cls,
        native_enum=False,
        create_constraint=False,
        length=32,
        values_callable=lambda members: [m.value for m in members],
        validate_strings=True,
    )


class Base(DeclarativeBase):
    type_annotation_map = {  # noqa: RUF012 (SQLAlchemy class-level config)
        datetime: UTCDateTime(),
        dict[str, Any]: JSON(),
        list[str]: JSON(),
    }


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class Project(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    repo_path: Mapped[str] = mapped_column(Text, unique=True)
    default_branch: Mapped[str] = mapped_column(String(200), default="main")
    protected_branches: Mapped[list[str]] = mapped_column(default=lambda: ["main", "master"])
    classification: Mapped[Classification] = mapped_column(
        _enum(Classification), default=Classification.INTERNAL
    )
    allowed_providers: Mapped[list[str] | None] = mapped_column(JSON, default=None)
    budget: Mapped[dict[str, Any]] = mapped_column(default=dict)
    # Per-task budget chosen from the dashboard or the CLI; it replaces the one of
    # .sads/project.yaml. None: follow the file. {}: no limit. {"per_task_usd": 5.0}.
    budget_override: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    status: Mapped[ProjectStatus] = mapped_column(
        _enum(ProjectStatus), default=ProjectStatus.ACTIVE
    )
    # Snapshot of the validated .sads/project.yaml and its fingerprint.
    config: Mapped[dict[str, Any]] = mapped_column(default=dict)
    config_sha: Mapped[str] = mapped_column(String(64), default="")


class Mission(TimestampMixin, Base):
    __tablename__ = "missions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[MissionStatus] = mapped_column(_enum(MissionStatus), default=MissionStatus.DRAFT)
    provider_override: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    budget: Mapped[dict[str, Any]] = mapped_column(default=dict)
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    integration_branch: Mapped[str | None] = mapped_column(String(300), default=None)
    delivered_commit: Mapped[str | None] = mapped_column(String(64), default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(default=None)


class QueuedMission(TimestampMixin, Base):
    """A mission goal waiting its turn on a project (``sads.orchestrator.queue``).

    When the project has no open mission (every earlier one delivered or cancelled), the
    scheduler process turns the first waiting goal into a mission and plans it. The
    person still approves the plan and the delivery."""

    __tablename__ = "mission_queue"
    __table_args__ = (Index("ix_mission_queue_project_status", "project_id", "status"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(200), default="")
    goal: Mapped[str] = mapped_column(Text)
    status: Mapped[QueueItemStatus] = mapped_column(
        _enum(QueueItemStatus), default=QueueItemStatus.WAITING
    )
    roadmap_id: Mapped[str | None] = mapped_column(ForeignKey("roadmaps.id"), default=None)
    mission_id: Mapped[str | None] = mapped_column(ForeignKey("missions.id"), default=None)
    added_by: Mapped[str] = mapped_column(String(100), default="")
    started_at: Mapped[datetime | None] = mapped_column(default=None)


class Roadmap(TimestampMixin, Base):
    """Missions proposed by the Project Manager from a specification in the repository
    (``sads.orchestrator.roadmap``). Approved, they go into the mission queue."""

    __tablename__ = "roadmaps"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    spec_path: Mapped[str] = mapped_column(String(500))
    instructions: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[RoadmapStatus] = mapped_column(
        _enum(RoadmapStatus), default=RoadmapStatus.PLANNING
    )
    proposal: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    error: Mapped[str] = mapped_column(Text, default="")
    run_id: Mapped[str | None] = mapped_column(String(32), default=None)
    decided_by: Mapped[str | None] = mapped_column(String(100), default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("attempt >= 0", name="ck_tasks_attempt_nonneg"),
        CheckConstraint("max_attempts >= 1", name="ck_tasks_max_attempts_pos"),
        Index("ix_tasks_state_priority", "state", "priority"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    mission_id: Mapped[str | None] = mapped_column(ForeignKey("missions.id"), index=True)
    role: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300))
    spec: Mapped[str] = mapped_column(Text, default="")
    acceptance_criteria: Mapped[list[str]] = mapped_column(default=list)
    kind: Mapped[TaskKind] = mapped_column(_enum(TaskKind), default=TaskKind.CODE)
    priority: Mapped[int] = mapped_column(Integer, default=100)  # higher runs first
    state: Mapped[TaskState] = mapped_column(_enum(TaskState), default=TaskState.PENDING)
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    timeout_s: Mapped[int] = mapped_column(Integer, default=3600)
    required_capabilities: Mapped[list[str]] = mapped_column(default=list)
    required_gates: Mapped[list[str]] = mapped_column(default=list)
    branch: Mapped[str | None] = mapped_column(String(300), default=None)
    worktree_path: Mapped[str | None] = mapped_column(Text, default=None)
    head_commit: Mapped[str | None] = mapped_column(String(64), default=None)
    base_commit: Mapped[str | None] = mapped_column(String(64), default=None)
    lease_owner: Mapped[str | None] = mapped_column(String(200), default=None)
    lease_expires_at: Mapped[datetime | None] = mapped_column(default=None)
    plan_key: Mapped[str | None] = mapped_column(String(64), default=None)
    retry_at: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str] = mapped_column(Text, default="")
    handoff: Mapped[str] = mapped_column(Text, default="")  # summary left for dependents
    provider_override: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=None)
    version: Mapped[int] = mapped_column(Integer, nullable=False)

    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012

    # Set only by the state machine while it applies a transition.
    _allow_state_change = False

    @validates("state")
    def _guard_state(self, _key: str, value: TaskState) -> TaskState:
        if inspect(self).persistent and not self._allow_state_change:
            raise DirectStateMutationError(
                "Task.state must be changed through sads.orchestrator.state_machine.transition"
            )
        return value


class TaskDependency(Base):
    __tablename__ = "task_dependencies"
    __table_args__ = (CheckConstraint("task_id != depends_on_id", name="ck_taskdep_no_self"),)

    task_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True
    )
    depends_on_id: Mapped[str] = mapped_column(
        ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), index=True, default=None)
    mission_id: Mapped[str | None] = mapped_column(
        ForeignKey("missions.id"), index=True, default=None
    )
    project_id: Mapped[str | None] = mapped_column(String(32), index=True, default=None)
    # task | planning | review | roadmap
    purpose: Mapped[str] = mapped_column(String(32), default="task")
    role: Mapped[str] = mapped_column(String(64), default="")
    provider_id: Mapped[str] = mapped_column(String(100))
    model: Mapped[str] = mapped_column(String(200))
    runtime: Mapped[str] = mapped_column(String(32))
    summary: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")
    denials: Mapped[list[str]] = mapped_column(default=list)
    cost_is_estimate: Mapped[bool] = mapped_column(default=True)
    session_id: Mapped[str | None] = mapped_column(String(64), default=None)
    pid: Mapped[int | None] = mapped_column(Integer, default=None)
    pid_create_time: Mapped[float | None] = mapped_column(Float, default=None)
    heartbeat_at: Mapped[datetime | None] = mapped_column(default=None)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(default=None)
    exit_code: Mapped[int | None] = mapped_column(Integer, default=None)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    cost_estimate: Mapped[float] = mapped_column(Float, default=0.0)
    transcript_path: Mapped[str | None] = mapped_column(Text, default=None)
    outcome: Mapped[RunOutcome] = mapped_column(_enum(RunOutcome), default=RunOutcome.RUNNING)


class ProviderVerification(Base):
    """Result of a live probe (`sads provider test`) on this installation."""

    __tablename__ = "provider_verifications"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    provider_id: Mapped[str] = mapped_column(String(100), index=True)
    model: Mapped[str] = mapped_column(String(200))
    ok: Mapped[bool] = mapped_column()
    checks: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class GateResult(Base):
    __tablename__ = "gate_results"
    __table_args__ = (
        Index("ix_gate_results_task_gate_commit", "task_id", "gate", "commit_sha"),
        Index("ix_gate_results_mission_gate_commit", "mission_id", "gate", "commit_sha"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    # A task's gates, or a mission's gates re-run on its integration commit.
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), default=None)
    mission_id: Mapped[str | None] = mapped_column(ForeignKey("missions.id"), default=None)
    run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"), default=None)
    gate: Mapped[str] = mapped_column(String(64))
    command: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[GateStatus] = mapped_column(_enum(GateStatus))
    exit_code: Mapped[int | None] = mapped_column(Integer, default=None)
    duration_s: Mapped[float] = mapped_column(Float, default=0.0)
    log_path: Mapped[str | None] = mapped_column(Text, default=None)
    log_sha256: Mapped[str | None] = mapped_column(String(64), default=None)
    commit_sha: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class Approval(Base):
    __tablename__ = "approvals"
    __table_args__ = (Index("ix_approvals_status", "status"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), index=True)
    task_id: Mapped[str | None] = mapped_column(ForeignKey("tasks.id"), default=None, index=True)
    mission_id: Mapped[str | None] = mapped_column(
        ForeignKey("missions.id"), default=None, index=True
    )
    kind: Mapped[ApprovalKind] = mapped_column(_enum(ApprovalKind))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    requested_by: Mapped[str] = mapped_column(String(100))
    status: Mapped[ApprovalStatus] = mapped_column(
        _enum(ApprovalStatus), default=ApprovalStatus.PENDING
    )
    decided_by: Mapped[str | None] = mapped_column(String(100), default=None)
    decided_at: Mapped[datetime | None] = mapped_column(default=None)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=utcnow)


class AuditEvent(Base):
    """Append-only, hash-chained audit log. Deliberately has no foreign keys:
    audit history must survive any change to the rows it describes."""

    __tablename__ = "audit_events"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    project_id: Mapped[str | None] = mapped_column(String(32), default=None, index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), default=None)
    actor: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(100))
    target: Mapped[str] = mapped_column(Text, default="")
    decision: Mapped[AuditDecision] = mapped_column(_enum(AuditDecision))
    reason: Mapped[str] = mapped_column(Text, default="")
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


class Event(Base):
    """Orchestration event stream. ``seq`` is monotonic, so clients can replay from a cursor."""

    __tablename__ = "events"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(default=utcnow)
    topic: Mapped[str] = mapped_column(String(100), index=True)
    project_id: Mapped[str | None] = mapped_column(String(32), default=None, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)


class KnowledgeDoc(TimestampMixin, Base):
    """One knowledge entry. ``scope`` is ``project:<id>`` or ``global``; retrieval always
    filters on it. Full-text search uses the FTS5 table ``knowledge_fts`` (migration
    0006), kept in step by ``sads.knowledge.store``."""

    __tablename__ = "knowledge_docs"
    __table_args__ = (Index("ix_knowledge_scope_source_path", "scope", "source", "path"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    scope: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id"), default=None, index=True
    )
    kind: Mapped[str] = mapped_column(String(16), default="doc")  # doc | lesson
    source: Mapped[str] = mapped_column(String(16))  # repo | global | captured | promoted
    path: Mapped[str] = mapped_column(String(500), default="")
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    sha: Mapped[str] = mapped_column(String(64), default="")
    task_id: Mapped[str | None] = mapped_column(String(32), default=None)
    promoted_from: Mapped[str | None] = mapped_column(String(32), default=None)
    edited_by: Mapped[str | None] = mapped_column(String(100), default=None)


class SchedulerHeartbeat(Base):
    """Last sign of life of each scheduler process (written on every maintenance round)."""

    __tablename__ = "scheduler_heartbeats"

    worker_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    host: Mapped[str] = mapped_column(String(100), default="")
    pid: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    seen_at: Mapped[datetime] = mapped_column(default=utcnow)
    active: Mapped[int] = mapped_column(Integer, default=0)


class NotificationCursor(Base):
    """How far each webhook has read the event log, and how its last delivery went.

    A webhook seen for the first time starts at the newest event: it never receives the
    history. The cursor moves before anything is sent, so a notice is sent at most once."""

    __tablename__ = "notification_cursors"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)
    last_ok_at: Mapped[datetime | None] = mapped_column(default=None)
    last_error: Mapped[str | None] = mapped_column(String(500), default=None)
    last_error_at: Mapped[datetime | None] = mapped_column(default=None)


class NotificationRetry(Base):
    """A notice whose delivery failed, waiting to be sent again. The relay retries it
    with growing delays for at most a day, then gives up (``notify.failed`` with no
    ``retry_at``). Only the notice itself is kept: never the webhook's address."""

    __tablename__ = "notification_retries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    webhook: Mapped[str] = mapped_column(String(64), index=True)
    notice: Mapped[dict[str, Any]] = mapped_column(default=dict)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    first_failed_at: Mapped[datetime] = mapped_column(default=utcnow)
    next_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    last_error: Mapped[str] = mapped_column(String(500), default="")


# Tables created by raw SQL in migrations (FTS5 and its shadow tables): autogenerate
# must not try to drop them.
RAW_TABLE_PREFIXES = ("knowledge_fts",)


def include_in_autogenerate(name: str | None, type_: str, _parent: object) -> bool:
    return not (type_ == "table" and name is not None and name.startswith(RAW_TABLE_PREFIXES))
