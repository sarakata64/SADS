"""Knowledge base and metrics."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from sads import services
from sads.api.deps import Ctx, ReadSession, WriteSession
from sads.api.schemas import (
    ApprovalOut,
    GateStatsOut,
    IndexOut,
    KnowledgeEditIn,
    KnowledgeHitOut,
    KnowledgeOut,
    MetricsOut,
    RunStatsOut,
)

router = APIRouter()


@router.get("/knowledge", response_model=list[KnowledgeOut], tags=["knowledge"])
def list_knowledge(
    session: ReadSession, project: Annotated[str | None, Query()] = None
) -> list[KnowledgeOut]:
    """Global entries, plus the given project's. Another project's entries never appear."""
    return [KnowledgeOut.model_validate(d) for d in services.list_knowledge(session, project)]


@router.get("/knowledge/search", response_model=list[KnowledgeHitOut], tags=["knowledge"])
def search_knowledge(
    session: ReadSession,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    project: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[KnowledgeHitOut]:
    return [
        KnowledgeHitOut(doc=KnowledgeOut.model_validate(h.doc), snippet=h.snippet)
        for h in services.search_knowledge(session, q, project, limit)
    ]


@router.get("/knowledge/{doc_id}", response_model=KnowledgeOut, tags=["knowledge"])
def show_knowledge(doc_id: str, session: ReadSession) -> KnowledgeOut:
    return KnowledgeOut.model_validate(services.get_knowledge(session, doc_id))


@router.put("/knowledge/{doc_id}", response_model=KnowledgeOut, tags=["knowledge"])
def edit_knowledge(
    doc_id: str, body: KnowledgeEditIn, ctx: Ctx, session: WriteSession
) -> KnowledgeOut:
    doc = services.edit_knowledge(session, ctx.settings, doc_id, body.title, body.body)
    session.commit()
    return KnowledgeOut.model_validate(doc)


@router.post("/knowledge/{doc_id}/promote", response_model=ApprovalOut, tags=["knowledge"])
def promote_knowledge(doc_id: str, ctx: Ctx, session: WriteSession) -> ApprovalOut:
    """Request promotion to global knowledge; it happens when a human approves."""
    approval = services.promote_knowledge(session, ctx.settings, doc_id)
    session.commit()
    return ApprovalOut.model_validate(approval)


@router.post("/knowledge/reindex", response_model=IndexOut, tags=["knowledge"])
def reindex(session: WriteSession, project: Annotated[str | None, Query()] = None) -> IndexOut:
    """Re-index a project's committed ``.sads/knowledge`` or, without a project, the
    global knowledge shipped with SADS."""
    report = services.reindex_knowledge(session, project)
    session.commit()
    return IndexOut(**vars(report))


@router.get("/metrics", response_model=MetricsOut, tags=["monitoring"])
def metrics(session: ReadSession, days: Annotated[int, Query(ge=1, le=365)] = 7) -> MetricsOut:
    m = services.metrics(session, days)
    return MetricsOut(
        since=m.since,
        runs=[
            RunStatsOut(
                role=r.role,
                provider_id=r.provider_id,
                model=r.model,
                runs=r.runs,
                succeeded=r.succeeded,
                failed=r.failed,
                success_rate=r.success_rate,
                avg_duration_s=r.avg_duration_s,
            )
            for r in m.runs
        ],
        gates=[
            GateStatsOut(
                gate=g.gate,
                runs=g.runs,
                passed=g.passed,
                failed=g.failed,
                skipped=g.skipped,
                pass_rate=g.pass_rate,
            )
            for g in m.gates
        ],
        queue=m.queue,
        tasks_by_state=m.tasks_by_state,
    )
