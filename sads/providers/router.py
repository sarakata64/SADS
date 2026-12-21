"""Model routing: which provider/model runs a given piece of work.

Filters, in order. Every rejection is recorded with its reason.
1. Enabled and healthy (not paused by the circuit breaker).
2. Required capabilities are a subset of the provider's effective capabilities.
3. The project's ``allowed_providers`` list, if any.
4. **Data classification** (always enforced): ``local-only`` allows only ``local``;
   ``confidential`` allows ``local`` and ``self_hosted``.
5. Daily budget not exhausted.
6. ``require_verified``: only providers verified live on this installation.

The remaining candidates are ordered: explicit override (mission > role > global), then
the user's preference list, then the strategy. Fallback walks this list, so it can never
drop a capability or move confidential code to a cloud provider.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from sads.core.enums import Classification
from sads.core.errors import SADSError
from sads.providers.config import ProviderSpec
from sads.providers.registry import ProviderRegistry
from sads.providers.types import Capability, DataLocation

ALLOWED_LOCATIONS: dict[Classification, frozenset[DataLocation]] = {
    Classification.PUBLIC: frozenset(DataLocation),
    Classification.INTERNAL: frozenset(DataLocation),
    Classification.CONFIDENTIAL: frozenset({DataLocation.LOCAL, DataLocation.SELF_HOSTED}),
    Classification.LOCAL_ONLY: frozenset({DataLocation.LOCAL}),
}
LOCATION_ORDER = {DataLocation.LOCAL: 0, DataLocation.SELF_HOSTED: 1, DataLocation.CLOUD: 2}


class NoProviderError(SADSError):
    def __init__(self, message: str, rejected: dict[str, str]) -> None:
        details = "; ".join(f"{k}: {v}" for k, v in sorted(rejected.items()))
        super().__init__(f"{message}. Rejected: {details or 'no providers configured'}")
        self.rejected = rejected


@dataclass(frozen=True)
class Candidate:
    provider_id: str
    model: str
    runtime: str
    data_location: DataLocation

    @property
    def ref(self) -> str:
        return f"{self.provider_id}/{self.model}"


@dataclass
class RouteRequest:
    capabilities: Iterable[Capability]
    classification: Classification
    role: str = ""
    allowed_providers: list[str] | None = None
    override: str | None = None  # "provider" or "provider/model" (mission-level)
    need_agent: bool = True  # must be able to work in a workspace


@dataclass
class RouteDecision:
    candidates: list[Candidate]
    rejected: dict[str, str] = field(default_factory=dict)

    @property
    def best(self) -> Candidate:
        return self.candidates[0]


class Router:
    def __init__(
        self,
        registry: ProviderRegistry,
        *,
        spent_today: Callable[[str], float] = lambda _pid: 0.0,
        # Why the provider is paused (credit, usage limit, outage...), or None/False if not.
        is_paused: Callable[[str], str | bool | None] = lambda _pid: None,
        is_verified: Callable[[str, str], bool] = lambda _pid, _model: False,
    ) -> None:
        self.registry = registry
        self.spent_today = spent_today
        self.is_paused = is_paused
        self.is_verified = is_verified

    def route(self, request: RouteRequest) -> RouteDecision:
        needed = frozenset(request.capabilities)
        routing = self.registry.routing
        rejected: dict[str, str] = {}
        eligible: list[Candidate] = []

        for pid, spec in self.registry.config.providers.items():
            for model in spec.models:
                ref = f"{pid}/{model}"
                reason = self._reject_reason(pid, model, spec, needed, request)
                if reason is None and routing.require_verified and not self.is_verified(pid, model):
                    reason = "not verified live on this installation (sads provider test)"
                if reason:
                    rejected[ref] = reason
                    continue
                runtime = spec.runtime_for(model)
                if request.need_agent and runtime == "completion":
                    rejected[ref] = "cannot act as an agent (no tool calling)"
                    continue
                eligible.append(Candidate(pid, model, runtime, spec.data_location))

        if not eligible:
            raise NoProviderError("no provider satisfies this task", rejected)

        ordered = self._order(eligible, routing.strategy, routing.preferences)
        pinned = request.override or routing.role_overrides.get(request.role)
        if pinned:
            matches = [c for c in ordered if _matches(c, pinned)]
            if not matches:
                raise NoProviderError(f"pinned provider '{pinned}' is not eligible", rejected)
            ordered = matches + [c for c in ordered if c not in matches]
        return RouteDecision(ordered, rejected)

    def _reject_reason(
        self,
        pid: str,
        model: str,
        spec: ProviderSpec,
        needed: frozenset[Capability],
        request: RouteRequest,
    ) -> str | None:
        if not spec.enabled:
            return "disabled"
        missing = needed - spec.capabilities(model)
        if missing:
            return f"missing capabilities {sorted(c.value for c in missing)}"
        if request.allowed_providers is not None and pid not in request.allowed_providers:
            return "not in the project's allowed_providers"
        if spec.data_location not in ALLOWED_LOCATIONS[request.classification]:
            return (
                f"data location '{spec.data_location}' not allowed for "
                f"{request.classification} projects"
            )
        # Checked after the fixed rules, so "paused" and "daily budget" mean the provider
        # would otherwise be eligible: waiting for it makes sense.
        paused = self.is_paused(pid)
        if paused:
            return f"paused: {paused}" if isinstance(paused, str) else "paused"
        if spec.daily_budget_usd is not None and self.spent_today(pid) >= spec.daily_budget_usd:
            return f"daily budget of ${spec.daily_budget_usd:.2f} reached"
        return None

    def _order(
        self, candidates: list[Candidate], strategy: str, preferences: list[str]
    ) -> list[Candidate]:
        def pref_index(c: Candidate) -> int:
            for i, pref in enumerate(preferences):
                if _matches(c, pref):
                    return i
            return len(preferences)

        def strategy_key(c: Candidate) -> tuple[float, ...]:
            spec = self.registry.spec(c.provider_id)
            model = spec.models[c.model]
            if strategy == "cost":
                price = (
                    model.pricing.input_per_mtok + model.pricing.output_per_mtok
                    if model.pricing
                    else float("inf")
                )
                return (price, model.rank)
            if strategy == "local-first":
                return (LOCATION_ORDER[c.data_location], model.rank)
            return (model.rank, LOCATION_ORDER[c.data_location])

        return sorted(candidates, key=lambda c: (pref_index(c), *strategy_key(c), c.ref))


def _matches(candidate: Candidate, ref: str) -> bool:
    return ref == candidate.provider_id or ref == candidate.ref
