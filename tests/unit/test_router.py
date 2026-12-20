from __future__ import annotations

from typing import Any

import pytest

from sads.core.enums import Classification
from sads.providers.config import ProvidersFile
from sads.providers.registry import ProviderRegistry
from sads.providers.router import NoProviderError, Router, RouteRequest
from sads.providers.types import Capability

EDIT = [Capability.EDIT_FILES]


def registry(routing: dict[str, Any] | None = None, **overrides: Any) -> ProviderRegistry:
    providers: dict[str, Any] = {
        "claude": {
            "type": "claude_code",
            "models": {"opus": {"rank": 10}, "haiku": {"rank": 40}},
        },
        "ollama": {
            "type": "openai_compat",
            "base_url": "http://127.0.0.1:11434/v1",
            "data_location": "local",
            "models": {
                "coder": {"capabilities": ["tool_use"], "rank": 60},
                "chat": {"rank": 50},  # no tool use: completion only
            },
        },
        "vps": {
            "type": "openai_compat",
            "base_url": "https://llm.example.invalid/v1",
            "data_location": "self_hosted",
            "models": {
                "big": {
                    "capabilities": ["tool_use"],
                    "rank": 30,
                    "pricing": {"input_per_mtok": 0.1, "output_per_mtok": 0.2},
                }
            },
        },
    }
    for pid, value in overrides.items():
        providers[pid] = value
    return ProviderRegistry(
        ProvidersFile.model_validate({"providers": providers, "routing": routing or {}})
    )


def refs(router: Router, **req: Any) -> list[str]:
    request = RouteRequest(
        capabilities=req.pop("capabilities", EDIT),
        classification=req.pop("classification", Classification.INTERNAL),
        **req,
    )
    return [c.ref for c in router.route(request).candidates]


def test_quality_strategy_orders_by_rank() -> None:
    assert refs(Router(registry())) == ["claude/opus", "vps/big", "claude/haiku", "ollama/coder"]


def test_completion_only_models_cannot_be_agents() -> None:
    decision = Router(registry()).route(
        RouteRequest(capabilities=[], classification=Classification.INTERNAL)
    )
    assert "ollama/chat" not in [c.ref for c in decision.candidates]
    assert "agent" in decision.rejected["ollama/chat"]
    plain = Router(registry()).route(
        RouteRequest(capabilities=[], classification=Classification.INTERNAL, need_agent=False)
    )
    assert "ollama/chat" in [c.ref for c in plain.candidates]


def test_classification_is_always_enforced() -> None:
    router = Router(registry())
    assert refs(router, classification=Classification.CONFIDENTIAL) == ["vps/big", "ollama/coder"]
    assert refs(router, classification=Classification.LOCAL_ONLY) == ["ollama/coder"]
    # An override cannot move confidential code to the cloud.
    with pytest.raises(NoProviderError, match="pinned provider 'claude'"):
        refs(router, classification=Classification.CONFIDENTIAL, override="claude")


def test_capabilities_filter() -> None:
    router = Router(registry())
    assert refs(router, capabilities=[Capability.WEB_ACCESS]) == ["claude/opus", "claude/haiku"]
    with pytest.raises(NoProviderError) as info:
        refs(router, capabilities=[Capability.VISION])
    assert "missing capabilities ['vision']" in str(info.value)


def test_allowed_providers_and_disabled() -> None:
    router = Router(registry(ollama={"type": "claude_code", "enabled": False, "models": {"x": {}}}))
    assert refs(router, allowed_providers=["vps"]) == ["vps/big"]
    decision = router.route(RouteRequest(capabilities=EDIT, classification=Classification.PUBLIC))
    assert decision.rejected["ollama/x"] == "disabled"


def test_override_preferences_and_role_overrides() -> None:
    router = Router(
        registry(routing={"preferences": ["ollama"], "role_overrides": {"code-reviewer": "vps"}})
    )
    assert refs(router)[0] == "ollama/coder"
    assert refs(router, role="code-reviewer")[0] == "vps/big"
    assert refs(router, override="claude/haiku")[0] == "claude/haiku"
    # The override wins over the role override; the rest stays as fallback.
    ordered = refs(router, role="code-reviewer", override="claude")
    assert ordered[:2] == ["claude/opus", "claude/haiku"] and len(ordered) == 4


def test_strategies() -> None:
    assert refs(Router(registry(routing={"strategy": "local-first"})))[0] == "ollama/coder"
    assert refs(Router(registry(routing={"strategy": "cost"})))[0] == "vps/big"


def test_budget_pause_and_verification() -> None:
    reg = registry(vps={**registry().config.providers["vps"].model_dump(), "daily_budget_usd": 1})
    router = Router(reg, spent_today=lambda pid: 5.0 if pid == "vps" else 0.0)
    assert "vps/big" not in refs(router)
    paused = Router(registry(), is_paused=lambda pid: pid == "claude")
    assert refs(paused) == ["vps/big", "ollama/coder"]
    verified_only = Router(
        registry(routing={"require_verified": True}),
        is_verified=lambda pid, model: (pid, model) == ("claude", "haiku"),
    )
    assert refs(verified_only) == ["claude/haiku"]


def test_no_providers_configured() -> None:
    with pytest.raises(NoProviderError, match="no providers configured"):
        Router(ProviderRegistry(ProvidersFile())).route(
            RouteRequest(capabilities=[], classification=Classification.PUBLIC)
        )
