"""Providers (list, live probe) and automatic mission planning."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from sads.api.deps import AppContext, Ctx, ReadSession, WriteSession
from sads.core.enums import MissionStatus
from sads.core.errors import NotFoundError, SADSError
from sads.db.models import Mission, ProviderVerification
from sads.db.session import write_session
from sads.orchestrator.dispatch import AgentServices, create_agent_services, record_probe
from sads.orchestrator.provider_pause import pauses, resume_provider
from sads.providers.config import load_providers, update_provider
from sads.providers.registry import ProviderRegistry

router = APIRouter()
log = logging.getLogger(__name__)


def _registry(ctx: AppContext) -> ProviderRegistry:
    registry = ctx.services.get("registry")
    if isinstance(registry, ProviderRegistry):
        return registry
    return ProviderRegistry(load_providers(ctx.settings.home))


def _agent_services(ctx: AppContext) -> AgentServices:
    existing = ctx.services.get("agents")
    if isinstance(existing, AgentServices):
        return existing
    services = create_agent_services(
        ctx.settings, ctx.session_factory, registry=_registry(ctx), bus=ctx.bus
    )
    ctx.services["agents"] = services
    return services


def _verification(ok: bool | None) -> str:
    if ok is None:
        return "unverified"
    return "live-verified" if ok else "failed"


@router.get("/providers", tags=["providers"])
def list_providers(ctx: Ctx, session: ReadSession) -> list[dict[str, Any]]:
    registry = _registry(ctx)
    latest: dict[tuple[str, str], bool] = {}
    for row in session.scalars(
        select(ProviderVerification).order_by(ProviderVerification.created_at)
    ):
        latest[(row.provider_id, row.model)] = row.ok
    paused = pauses(session, list(registry.config.providers))
    out = []
    for pid, spec in registry.config.providers.items():
        out.append(
            {
                "id": pid,
                "type": spec.type,
                "enabled": spec.enabled,
                "data_location": spec.data_location.value,
                "description": spec.description,
                "has_api_key": spec.api_key is not None,  # the reference itself is not exposed
                "daily_budget_usd": spec.daily_budget_usd,
                # Why SADS is not using it right now (no credit, usage limit...), or None.
                "paused": paused.get(pid),
                "models": [
                    {
                        "name": model,
                        "runtime": spec.runtime_for(model),
                        "capabilities": sorted(c.value for c in spec.capabilities(model)),
                        "rank": m.rank,
                        "verification": _verification(latest.get((pid, model))),
                    }
                    for model, m in spec.models.items()
                ],
            }
        )
    return out


@router.post("/providers/{provider_id}/models/{model}/test", tags=["providers"])
async def test_provider(provider_id: str, model: str, ctx: Ctx) -> dict[str, Any]:
    registry = _registry(ctx)
    spec = registry.spec(provider_id)
    if model not in spec.models:
        raise NotFoundError(f"provider '{provider_id}' has no model '{model}'")
    result = await registry.probe(provider_id, model)

    def store() -> None:
        with write_session(ctx.session_factory) as s:
            record_probe(s, provider_id, model, result.ok, result.checks)
            s.commit()

    await asyncio.to_thread(store)
    return {"ok": result.ok, "checks": result.checks, "duration_s": round(result.duration_s, 2)}


class ProviderChange(BaseModel):
    enabled: bool | None = None
    daily_budget_usd: float | None = Field(default=None, ge=0)


@router.patch("/providers/{provider_id}", tags=["providers"])
def change_provider(provider_id: str, body: ProviderChange, ctx: Ctx) -> dict[str, Any]:
    """Switch a provider on or off, or change its daily budget (``null`` removes it).
    Written to ``providers.yaml``; the scheduler picks it up on its next routing."""
    kwargs: dict[str, Any] = {}
    if "enabled" in body.model_fields_set and body.enabled is not None:
        kwargs["enabled"] = body.enabled
    if "daily_budget_usd" in body.model_fields_set:
        kwargs["daily_budget_usd"] = body.daily_budget_usd
    config = update_provider(ctx.settings.home, provider_id, **kwargs)
    registry = ctx.services.get("registry")
    if isinstance(registry, ProviderRegistry):
        registry.config = config
    spec = config.providers[provider_id]
    return {"id": provider_id, "enabled": spec.enabled, "daily_budget_usd": spec.daily_budget_usd}


@router.post("/providers/{provider_id}/resume", tags=["providers"])
def resume(provider_id: str, ctx: Ctx, session: WriteSession) -> dict[str, int]:
    """End a provider's pause now (for example once its account is topped up) and wake
    the tasks that were waiting for it."""
    _registry(ctx).spec(provider_id)  # 404 for an unknown provider
    woken = resume_provider(session, provider_id, actor=ctx.settings.human_actor)
    session.commit()
    return {"woken": woken}


@router.post(
    "/missions/{mission_id}/plan-auto", status_code=status.HTTP_202_ACCEPTED, tags=["missions"]
)
async def plan_auto(mission_id: str, ctx: Ctx, session: ReadSession) -> dict[str, str]:
    from sads.orchestrator.planner import plan_mission

    mission = session.get(Mission, mission_id)
    if mission is None:
        raise NotFoundError(f"no mission '{mission_id}'")
    if mission.status is not MissionStatus.DRAFT:
        raise SADSError(f"mission is {mission.status}; only draft missions can be planned")
    services = _agent_services(ctx)
    jobs: set[asyncio.Task[Any]] = ctx.services.setdefault("planning_jobs", set())

    async def job() -> None:
        try:
            await plan_mission(services, mission_id)
        except Exception:  # the failure is recorded as a mission event by the planner
            log.exception("automatic planning failed", extra={"mission_id": mission_id})

    task = asyncio.create_task(job())
    jobs.add(task)
    task.add_done_callback(jobs.discard)
    return {"status": "planning", "mission_id": mission_id}


@router.get("/roles", tags=["agents"])
def list_roles() -> list[dict[str, Any]]:
    """The roles a plan can use (dispatchable ones), for the plan editor."""
    from sads.agents.roles import load_roles

    return [
        {
            "name": role.name,
            "title": role.title,
            "description": role.description,
            "read_only": "write" not in role.tools,
        }
        for role in sorted(load_roles().values(), key=lambda r: r.name)
        if role.dispatchable
    ]
