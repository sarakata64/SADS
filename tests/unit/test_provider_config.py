from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from sads.core.errors import ConfigurationError
from sads.providers.config import (
    ProvidersFile,
    ProviderSpec,
    load_providers,
    providers_path,
    resolve_secret,
    save_providers,
)
from sads.providers.types import Capability

REPO = Path(__file__).resolve().parents[2]


def spec(**data: object) -> ProviderSpec:
    return ProviderSpec.model_validate({"models": {"m": {}}, **data})


def test_literal_api_keys_are_rejected() -> None:
    with pytest.raises(ValidationError, match="reference"):
        spec(type="anthropic", api_key="sk-ant-literal")
    assert spec(type="anthropic", api_key="env://X").api_key == "env://X"
    assert spec(type="anthropic", api_key="secret://x").api_key == "secret://x"


def test_type_requirements() -> None:
    with pytest.raises(ValidationError, match="base_url"):
        spec(type="openai_compat")
    with pytest.raises(ValidationError, match="command_template"):
        spec(type="external_cli")
    with pytest.raises(ValidationError, match=r"\{prompt\}"):
        spec(type="external_cli", command_template=["tool", "--go"])
    with pytest.raises(ValidationError):
        spec(type="unknown_vendor")


def test_capabilities_and_runtime() -> None:
    claude = spec(type="claude_code")
    assert claude.runtime_for("m") == "claude_code"
    assert Capability.EDIT_FILES in claude.capabilities("m")

    tool_model = ProviderSpec.model_validate(
        {
            "type": "openai_compat",
            "base_url": "http://x",
            "models": {"m": {"capabilities": ["tool_use"]}},
        }
    )
    assert tool_model.runtime_for("m") == "sads_agent"
    assert {Capability.EDIT_FILES, Capability.RUN_SHELL} <= tool_model.capabilities("m")

    plain = spec(type="openai_compat", base_url="http://x")
    assert plain.runtime_for("m") == "completion"
    assert Capability.EDIT_FILES not in plain.capabilities("m")


def test_provider_ids_are_validated() -> None:
    with pytest.raises(ValidationError, match="invalid provider ids"):
        ProvidersFile.model_validate(
            {"providers": {"Bad Id": {"type": "claude_code", "models": {"m": {}}}}}
        )


def test_save_and_load(tmp_path: Path) -> None:
    config = ProvidersFile(providers={"claude": spec(type="claude_code")})
    path = save_providers(tmp_path, config)
    assert path == providers_path(tmp_path)
    assert load_providers(tmp_path) == config
    assert load_providers(tmp_path / "empty") == ProvidersFile()
    path.write_text("providers: [1, 2", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_providers(tmp_path)


def test_example_file_is_valid_and_has_no_literal_secrets() -> None:
    data = yaml.safe_load((REPO / "configs" / "providers.example.yaml").read_text(encoding="utf-8"))
    config = ProvidersFile.model_validate(data)
    types = {s.type for s in config.providers.values()}
    assert types == {"claude_code", "openai_compat", "anthropic", "gemini", "external_cli"}
    for provider in config.providers.values():
        assert provider.api_key is None or provider.api_key.startswith(("env://", "secret://"))


def test_resolve_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    assert resolve_secret(None) is None
    monkeypatch.setenv("SADS_TEST_SECRET", "value")
    assert resolve_secret("env://SADS_TEST_SECRET") == "value"
    monkeypatch.delenv("SADS_TEST_SECRET")
    with pytest.raises(ConfigurationError, match="not set"):
        resolve_secret("env://SADS_TEST_SECRET")
    with pytest.raises(ConfigurationError):
        resolve_secret("plain-value")


def test_keychain_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyring

    store = {("sads", "token"): "from-keychain"}
    monkeypatch.setattr(keyring, "get_password", lambda svc, name: store.get((svc, name)))
    assert resolve_secret("secret://token") == "from-keychain"
    with pytest.raises(ConfigurationError, match="sads secret set other"):
        resolve_secret("secret://other")
