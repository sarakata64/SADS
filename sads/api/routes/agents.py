"""Providers (list, live probe) and automatic mission planning."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal, get_args

from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from sads.api.deps import AppContext, Ctx, ReadSession, WriteSession
from sads.core.enums import MissionStatus
from sads.core.errors import ConfigurationError, NotFoundError, SADSError
from sads.db.models import Mission, ProviderVerification
from sads.db.session import write_session
from sads.orchestrator.dispatch import AgentServices, create_agent_services, record_probe
from sads.orchestrator.provider_pause import pauses, resume_provider
from sads.providers.config import (
    EDITABLE,
    ProvidersFile,
    ProviderSpec,
    ProviderType,
    add_provider,
    change_provider,
    change_routing,
    forget_key,
    key_name,
    load_providers,
    remove_model,
    remove_provider,
    set_model,
    store_key,
)
from sads.providers.registry import ProviderRegistry
from sads.providers.types import Capability, DataLocation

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


def _views(ctx: AppContext, session: Any, config: ProvidersFile) -> list[dict[str, Any]]:
    latest: dict[tuple[str, str], bool] = {}
    for row in session.scalars(
        select(ProviderVerification).order_by(ProviderVerification.created_at)
    ):
        latest[(row.provider_id, row.model)] = row.ok
    paused = pauses(session, list(config.providers))
    return [_view(pid, spec, latest, paused.get(pid)) for pid, spec in config.providers.items()]


def _view(
    pid: str,
    spec: ProviderSpec,
    latest: dict[tuple[str, str], bool],
    paused: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "id": pid,
        "type": spec.type,
        "enabled": spec.enabled,
        "data_location": spec.data_location.value,
        "description": spec.description,
        "has_api_key": spec.api_key is not None,
        # Where the key is (env://VAR or secret://name): a reference, never the key.
        "api_key_ref": spec.api_key,
        "base_url": spec.base_url,
        "command": spec.command,
        "command_template": spec.command_template,
        "timeout_s": spec.timeout_s,
        "daily_budget_usd": spec.daily_budget_usd,
        # Why SADS is not using it right now (no credit, usage limit...), or None.
        "paused": paused,
        "models": [
            {
                "name": model,
                "runtime": spec.runtime_for(model),
                "capabilities": sorted(c.value for c in spec.capabilities(model)),
                "declared": sorted(c.value for c in m.capabilities),
                "rank": m.rank,
                "context_window": m.context_window,
                "max_output_tokens": m.max_output_tokens,
                "pricing": m.pricing.model_dump() if m.pricing else None,
                "verification": _verification(latest.get((pid, model))),
            }
            for model, m in spec.models.items()
        ],
    }


def _use(ctx: AppContext, config: ProvidersFile) -> None:
    """The API's own registry follows the file at once (the scheduler reloads it)."""
    registry = ctx.services.get("registry")
    if isinstance(registry, ProviderRegistry):
        registry.config = config


@router.get("/providers", tags=["providers"])
def list_providers(ctx: Ctx, session: ReadSession) -> list[dict[str, Any]]:
    return _views(ctx, session, _registry(ctx).config)


@router.get("/providers/settings", tags=["providers"])
def provider_settings(ctx: Ctx) -> dict[str, Any]:
    """The routing of tasks to models, and the values the forms offer."""
    config = _registry(ctx).config
    return {
        "routing": config.routing.model_dump(),
        "types": list(get_args(ProviderType)),
        "capabilities": [c.value for c in Capability],
        "data_locations": [d.value for d in DataLocation],
        "editable": sorted(EDITABLE),
    }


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
    description: str | None = Field(default=None, max_length=500)
    base_url: str | None = Field(default=None, max_length=500)
    command: str | None = Field(default=None, max_length=500)
    timeout_s: int | None = Field(default=None, ge=5, le=86_400)
    data_location: DataLocation | None = None
    # The key itself (kept in the OS keychain), or where it is: env://VAR or
    # secret://name; api_key_ref null removes the key. Not both.
    api_key: str | None = Field(default=None, max_length=4000)
    api_key_ref: str | None = None


class ModelIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    capabilities: list[Capability] = Field(default_factory=list)
    context_window: int | None = Field(default=None, ge=1024)
    max_output_tokens: int = Field(default=8192, ge=16)
    rank: int = Field(default=100, ge=0)
    input_per_mtok: float | None = Field(default=None, ge=0)
    output_per_mtok: float | None = Field(default=None, ge=0)

    def spec(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "capabilities": [c.value for c in self.capabilities],
            "context_window": self.context_window,
            "max_output_tokens": self.max_output_tokens,
            "rank": self.rank,
        }
        if (self.input_per_mtok is None) != (self.output_per_mtok is None):
            raise ConfigurationError("give both prices (input and output) or none")
        if self.input_per_mtok is not None:
            out["pricing"] = {
                "input_per_mtok": self.input_per_mtok,
                "output_per_mtok": self.output_per_mtok,
            }
        return out


class ProviderNew(BaseModel):
    id: str
    type: ProviderType
    description: str = Field(default="", max_length=500)
    data_location: DataLocation = DataLocation.CLOUD
    base_url: str | None = Field(default=None, max_length=500)
    command: str | None = Field(default=None, max_length=500)
    command_template: list[str] | None = None
    api_key: str | None = Field(default=None, max_length=4000)
    api_key_ref: str | None = None
    daily_budget_usd: float | None = Field(default=None, ge=0)
    model: ModelIn


class RoutingChange(BaseModel):
    strategy: Literal["quality", "cost", "local-first"] | None = None
    preferences: list[str] | None = None
    require_verified: bool | None = None


def _one(ctx: AppContext, session: Any, config: ProvidersFile, pid: str) -> dict[str, Any]:
    return next(v for v in _views(ctx, session, config) if v["id"] == pid)


@router.patch("/providers/{provider_id}", tags=["providers"])
def change(
    provider_id: str, body: ProviderChange, ctx: Ctx, session: ReadSession
) -> dict[str, Any]:
    """Change the settings of a provider: switch, daily budget, description, address,
    command, timeout, where the data goes, and its key. A setting sent as ``null`` goes
    back to its default. Written to ``providers.yaml`` (the previous file is kept as
    ``providers.yaml.bak``); the scheduler picks it up on its next routing."""
    old = _registry(ctx).spec(provider_id)  # 404 first
    fields = body.model_fields_set
    changes: dict[str, Any] = {}
    for name in ("daily_budget_usd", "description", "base_url", "command", "timeout_s"):
        if name in fields:
            changes[name] = getattr(body, name)
    if "enabled" in fields and body.enabled is not None:
        changes["enabled"] = body.enabled
    if "data_location" in fields and body.data_location is not None:
        changes["data_location"] = body.data_location.value
    key_changed = "api_key" in fields or "api_key_ref" in fields
    if key_changed:
        if "api_key" in fields and body.api_key is None:
            raise ConfigurationError("api_key is the key itself; to remove it, send api_key_ref")
        if body.api_key is not None and body.api_key_ref is not None:
            raise ConfigurationError("give api_key (the key) or api_key_ref, not both")
        changes["api_key"] = body.api_key_ref
        if body.api_key is not None:  # check the rest before the key reaches the keychain
            changes["api_key"] = f"secret://{key_name(provider_id)}"
            change_provider(ctx.settings.home, provider_id, changes, dry_run=True)
            store_key(provider_id, body.api_key)
    config = change_provider(ctx.settings.home, provider_id, changes)
    if key_changed and config.providers[provider_id].api_key != old.api_key:
        forget_key(provider_id, old.api_key)  # the key SADS kept before, now unused
    _use(ctx, config)
    return _one(ctx, session, config, provider_id)


@router.post("/providers", status_code=201, tags=["providers"])
def add(body: ProviderNew, ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    """Add a provider with its first model. A key typed here goes to the OS keychain."""
    if body.id in _registry(ctx).config.providers:
        raise ConfigurationError(f"a provider named '{body.id}' already exists")
    spec: dict[str, Any] = {
        "type": body.type,
        "description": body.description or None,
        "data_location": body.data_location.value,
        "base_url": body.base_url or None,
        "command": body.command or None,
        "command_template": body.command_template,
        "daily_budget_usd": body.daily_budget_usd,
        "models": {body.model.name: body.model.spec()},
    }
    if body.api_key is not None and body.api_key_ref is not None:
        raise ConfigurationError("give api_key (the key) or api_key_ref, not both")
    spec["api_key"] = body.api_key_ref
    if body.api_key is not None:  # check everything before the key reaches the keychain
        spec["api_key"] = f"secret://{key_name(body.id)}"
        add_provider(ctx.settings.home, body.id, spec, dry_run=True)
        store_key(body.id, body.api_key)
    config = add_provider(ctx.settings.home, body.id, spec)
    _use(ctx, config)
    return _one(ctx, session, config, body.id)


@router.delete("/providers/{provider_id}", tags=["providers"])
def remove(provider_id: str, ctx: Ctx, session: ReadSession) -> list[dict[str, Any]]:
    """Remove a provider from ``providers.yaml`` (kept in ``providers.yaml.bak``) and the
    key SADS kept for it. Its past runs and costs stay."""
    config, removed = remove_provider(ctx.settings.home, provider_id)
    forget_key(provider_id, removed.api_key)
    _use(ctx, config)
    return _views(ctx, session, config)


@router.post("/providers/{provider_id}/models", tags=["providers"])
def put_model(provider_id: str, body: ModelIn, ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    """Add a model to a provider, or change one (same name)."""
    _registry(ctx).spec(provider_id)
    config = set_model(ctx.settings.home, provider_id, body.name, body.spec())
    _use(ctx, config)
    return _one(ctx, session, config, provider_id)


@router.delete("/providers/{provider_id}/models/{model:path}", tags=["providers"])
def delete_model(provider_id: str, model: str, ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    config = remove_model(ctx.settings.home, provider_id, model)
    _use(ctx, config)
    return _one(ctx, session, config, provider_id)


@router.put("/providers/routing", tags=["providers"])
def change_routing_rules(body: RoutingChange, ctx: Ctx) -> dict[str, Any]:
    """How SADS chooses a model: the strategy, the preferred providers or models (best
    first), and whether only verified models may be used."""
    changes = {k: getattr(body, k) for k in body.model_fields_set if getattr(body, k) is not None}
    config = change_routing(ctx.settings.home, changes)
    _use(ctx, config)
    return provider_settings(ctx)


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
