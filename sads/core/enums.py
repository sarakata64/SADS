"""Domain enumerations, shared by the DB models and the orchestrator."""

from enum import StrEnum


class TaskState(StrEnum):
    PENDING = "pending"
    BLOCKED = "blocked"
    READY = "ready"
    RUNNING = "running"
    GATING = "gating"
    REVIEW = "review"
    AWAITING_APPROVAL = "awaiting_approval"
    INTEGRATING = "integrating"
    DONE = "done"
    INTERRUPTED = "interrupted"
    FAILED = "failed"
    RETRY_WAIT = "retry_wait"
    NEEDS_HUMAN = "needs_human"
    CANCELLED = "cancelled"


class TaskKind(StrEnum):
    CODE = "code"  # changes a repository: needs gate evidence to finish
    ANALYSIS = "analysis"  # produces a document or plan only


class Classification(StrEnum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    LOCAL_ONLY = "local-only"


class ProjectStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class MissionStatus(StrEnum):
    DRAFT = "draft"
    PLANNING = "planning"
    AWAITING_PLAN_APPROVAL = "awaiting_plan_approval"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class QueueItemStatus(StrEnum):
    WAITING = "waiting"  # in the queue, in order
    STARTED = "started"  # became a mission


class RoadmapStatus(StrEnum):
    PLANNING = "planning"  # the Project Manager is reading the specification
    PROPOSED = "proposed"  # waits for a person
    APPROVED = "approved"  # its missions went into the queue
    REJECTED = "rejected"
    FAILED = "failed"


class RunOutcome(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


class GateStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"  # tool not installed / not applicable; never counts as passed
    ERROR = "error"


class ApprovalKind(StrEnum):
    PLAN = "plan"
    MERGE_PROTECTED = "merge_protected"
    PUSH = "push"
    DEPLOY = "deploy"
    DESTRUCTIVE_COMMAND = "destructive_command"
    SECRET_ACCESS = "secret_access"  # noqa: S105 (enum label, not a secret)
    BUDGET_RAISE = "budget_raise"
    KNOWLEDGE_PROMOTE = "knowledge_promote"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"


class AuditDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"
