"""Approvals and mission delivery."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from sads import services
from sads.api.deps import Ctx, ReadSession, WriteSession
from sads.api.schemas import ApprovalOut, DeliveryOut, ReasonIn
from sads.core.enums import ApprovalStatus

router = APIRouter()


@router.get("/approvals", response_model=list[ApprovalOut], tags=["approvals"])
def list_approvals(
    session: ReadSession, status: Annotated[ApprovalStatus | None, Query()] = None
) -> list[ApprovalOut]:
    return [ApprovalOut.model_validate(a) for a in services.list_approvals(session, status)]


@router.post("/approvals/{approval_id}/approve", response_model=ApprovalOut, tags=["approvals"])
def approve(approval_id: str, body: ReasonIn, ctx: Ctx, session: WriteSession) -> ApprovalOut:
    approval = services.decide_approval(
        session, ctx.settings, approval_id, approve=True, reason=body.reason
    )
    session.commit()
    return ApprovalOut.model_validate(approval)


@router.post("/approvals/{approval_id}/reject", response_model=ApprovalOut, tags=["approvals"])
def reject(approval_id: str, body: ReasonIn, ctx: Ctx, session: WriteSession) -> ApprovalOut:
    approval = services.decide_approval(
        session, ctx.settings, approval_id, approve=False, reason=body.reason
    )
    session.commit()
    return ApprovalOut.model_validate(approval)


@router.post("/missions/{mission_id}/deliver", response_model=DeliveryOut, tags=["missions"])
def deliver(mission_id: str, ctx: Ctx, session: WriteSession) -> DeliveryOut:
    """First call: creates the approval request. After approval: delivers."""
    outcome = services.deliver_mission(session, ctx.settings, mission_id)
    session.commit()
    return DeliveryOut(
        delivered=outcome.delivered,
        commit=outcome.commit,
        approval=ApprovalOut.model_validate(outcome.approval),
    )
