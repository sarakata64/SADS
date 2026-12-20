"""Approvals and mission delivery.

Delivering a mission moves the project's default (protected) branch to the mission's
integration branch. It needs two things for the exact integration commit: passing gate
results re-run on that commit (``sads mission verify``), and a human approval naming
it. If the integration branch moves, both are needed again.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import (
    ApprovalKind,
    ApprovalStatus,
    AuditDecision,
    GateStatus,
    MissionStatus,
)
from sads.core.errors import GuardFailedError, NotFoundError, SADSError
from sads.db.models import Approval, GateResult, Mission, Project, Task
from sads.db.types import utcnow
from sads.orchestrator.events import record_event
from sads.orchestrator.state_machine import HUMAN_ACTOR_PREFIX
from sads.projects.config import GateSpec, ProjectConfig
from sads.projects.registry import project_config
from sads.quality.gates import SECRET_SCAN_GATE
from sads.security.audit import append_audit
from sads.vcs.integration import IntegrationManager, rev


class DeliveryError(SADSError):
    pass


@dataclass
class DeliveryOutcome:
    delivered: bool
    approval: Approval
    commit: str


def decide_approval(
    session: Session, approval_id: str, *, approve: bool, actor: str, reason: str = ""
) -> Approval:
    if not actor.startswith(HUMAN_ACTOR_PREFIX):
        raise GuardFailedError("only a human can decide an approval")
    approval = session.get(Approval, approval_id)
    if approval is None:
        raise NotFoundError(f"no approval '{approval_id}'")
    if approval.status is not ApprovalStatus.PENDING:
        raise GuardFailedError(f"approval is already {approval.status}")
    approval.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
    approval.decided_by = actor
    approval.decided_at = utcnow()
    approval.reason = reason
    if approve and approval.kind is ApprovalKind.KNOWLEDGE_PROMOTE:
        from sads.knowledge.store import apply_promotion

        apply_promotion(session, approval)  # raises (and nothing is decided) if stale
    append_audit(
        session,
        actor=actor,
        action=f"approval:{approval.kind.value}",
        decision=AuditDecision.ALLOW if approve else AuditDecision.DENY,
        target=str(approval.payload),
        reason=reason,
        project_id=approval.project_id,
    )
    record_event(
        session,
        "approval.decided",
        {"approval_id": approval.id, "status": approval.status.value, "actor": actor},
        project_id=approval.project_id,
    )
    session.flush()
    return approval


def mission_gates(config: ProjectConfig, tasks: list[Task]) -> dict[str, GateSpec]:
    names = set(config.mandatory_gates())
    for task in tasks:
        names.update(task.required_gates)
    return {name: config.gates[name] for name in sorted(names) if name in config.gates}


def mission_gate_status(session: Session, mission: Mission, commit: str) -> list[str]:
    """Gates that have no passing mission-level result at ``commit``."""
    project = session.get_one(Project, mission.project_id)
    tasks = list(session.scalars(select(Task).where(Task.mission_id == mission.id)))
    expected = [SECRET_SCAN_GATE, *mission_gates(project_config(project), tasks)]
    passed = set(
        session.scalars(
            select(GateResult.gate).where(
                GateResult.mission_id == mission.id,
                GateResult.commit_sha == commit,
                GateResult.status == GateStatus.PASSED,
            )
        )
    )
    return [g for g in expected if g not in passed]


def deliver_mission(
    session: Session, integration: IntegrationManager, mission_id: str, *, actor: str
) -> DeliveryOutcome:
    """Request approval for the current integration commit, or deliver it if approved."""
    mission = session.get(Mission, mission_id)
    if mission is None:
        raise NotFoundError(f"no mission '{mission_id}'")
    if mission.status is not MissionStatus.COMPLETED:
        raise DeliveryError(f"mission is {mission.status}; only completed missions are delivered")
    if mission.delivered_commit:
        raise DeliveryError(f"mission already delivered at {mission.delivered_commit}")
    if not mission.integration_branch:
        raise DeliveryError("mission has no integration branch (no task was dispatched)")
    project = session.get_one(Project, mission.project_id)
    repo = Path(project.repo_path)
    commit = rev(repo, mission.integration_branch)
    unverified = mission_gate_status(session, mission, commit)
    if unverified:
        raise DeliveryError(
            f"gates {unverified} have no passing result on the integration commit "
            f"{commit[:12]}; run 'sads mission verify {mission.id}' first"
        )
    approvals = session.scalars(
        select(Approval)
        .where(Approval.mission_id == mission.id, Approval.kind == ApprovalKind.MERGE_PROTECTED)
        .order_by(Approval.created_at.desc())
    ).all()
    matching = [a for a in approvals if a.payload.get("commit") == commit]
    approved = next((a for a in matching if a.status is ApprovalStatus.APPROVED), None)
    if approved is None:
        pending = next((a for a in matching if a.status is ApprovalStatus.PENDING), None)
        if pending is None:
            pending = Approval(
                project_id=project.id,
                mission_id=mission.id,
                kind=ApprovalKind.MERGE_PROTECTED,
                payload={
                    "mission_id": mission.id,
                    "integration_branch": mission.integration_branch,
                    "target": project.default_branch,
                    "commit": commit,
                },
                requested_by=actor,
            )
            session.add(pending)
            session.flush()
            record_event(
                session,
                "approval.requested",
                {"approval_id": pending.id, "kind": pending.kind.value, "mission_id": mission.id},
                project_id=project.id,
            )
        return DeliveryOutcome(False, pending, commit)

    delivered = integration.deliver(
        repo, project.name, mission.id, mission.integration_branch, project.default_branch
    )
    if delivered != commit:  # the branch moved between the check and the merge
        raise DeliveryError("integration branch moved during delivery; approve the new commit")
    mission.delivered_commit = delivered
    mission.delivered_at = utcnow()
    append_audit(
        session,
        actor=actor,
        action="deliver",
        decision=AuditDecision.ALLOW,
        target=f"{project.default_branch}@{delivered}",
        reason=f"approval {approved.id} by {approved.decided_by}",
        project_id=project.id,
    )
    record_event(
        session,
        "mission.delivered",
        {"mission_id": mission.id, "target": project.default_branch, "commit": delivered},
        project_id=project.id,
    )
    session.flush()
    return DeliveryOutcome(True, approved, delivered)
