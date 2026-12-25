"""``providers.yaml``: the user's declaration of which LLMs SADS may use.

The file lives in ``SADS_HOME/config/providers.yaml`` (machine-specific, never
committed). ``configs/providers.example.yaml`` in the repository documents every field.

Secrets are references only: ``env://VAR`` or ``secret://name`` (OS keychain). A
literal key in the file is rejected.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sads.core.errors import ConfigurationError, NotFoundError
from sads.providers.types import Capability, DataLocation

ProviderType = Literal["claude_code", "openai_compat", "anthropic", "gemini", "external_cli"]
AGENTIC_RUNTIMES: frozenset[str] = frozenset({"claude_code", "external_cli"})
HTTP_TYPES: frozenset[str] = frozenset({"openai_compat", "anthropic", "gemini"})
KEYRING_SERVICE = "sads"

# Capabilities a runtime provides natively, on top of what the model declares.
NATIVE_CAPABILITIES: dict[str, frozenset[Capability]] = {
    "claude_code": frozenset(
        {
            Capability.EDIT_FILES,
            Capability.RUN_SHELL,
            Capability.TOOL_USE,
            Capability.STRUCTURED_OUTPUT,
            Capability.RESUMABLE_SESSION,
            Capability.SUBAGENTS,
            Capability.WEB_ACCESS,
        }
    ),
    "external_cli": frozenset({Capability.EDIT_FILES, Capability.RUN_SHELL}),
}
# What the built-in sads_agent loop adds to a completion model that can call tools.
SADS_AGENT_CAPABILITIES = frozenset(
    {Capability.EDIT_FILES, Capability.RUN_SHELL, Capability.RESUMABLE_SESSION}
)


class Pricing(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)


class ModelSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    capabilities: list[Capability] = Field(default_factory=list)
    context_window: int | None = Field(default=None, ge=1024)
    max_output_tokens: int = Field(default=8192, ge=16)
    pricing: Pricing | None = None
    rank: int = Field(default=100, ge=0, description="lower = preferred for quality routing")


class ProviderSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: ProviderType
    enabled: bool = True
    description: str = ""
    data_location: DataLocation = DataLocation.CLOUD
    base_url: str | None = None
    api_key: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    command: str | None = None
    command_template: list[str] | None = None
    extra_args: list[str] = Field(default_factory=list)
    inherit_env: list[str] = Field(default_factory=list)
    max_tokens_param: Literal["max_tokens", "max_completion_tokens"] = "max_tokens"
    timeout_s: int = Field(default=600, ge=5, le=86_400)
    max_retries: int = Field(default=2, ge=0, le=10)
    daily_budget_usd: float | None = Field(default=None, ge=0)
    models: dict[str, ModelSpec] = Field(min_length=1)

    @field_validator("api_key")
    @classmethod
    def _reference_only(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith(("env://", "secret://")):
            raise ValueError(
                "api_key must be a reference (env://VAR or secret://name), never a literal key"
            )
        return value

    @model_validator(mode="after")
    def _type_requirements(self) -> ProviderSpec:
        if self.type == "openai_compat" and not self.base_url:
            raise ValueError("openai_compat providers need base_url")
        if self.type == "external_cli":
            if not self.command_template:
                raise ValueError("external_cli providers need command_template")
            if not any(
                "{prompt}" in arg or "{prompt_file}" in arg for arg in self.command_template
            ):
                raise ValueError("command_template must contain {prompt} or {prompt_file}")
        return self

    @property
    def is_agentic_runtime(self) -> bool:
        return self.type in AGENTIC_RUNTIMES

    def capabilities(self, model: str) -> frozenset[Capability]:
        """Effective capabilities, including what the runtime adds."""
        declared = frozenset(self.models[model].capabilities)
        if self.type in NATIVE_CAPABILITIES:
            return declared | NATIVE_CAPABILITIES[self.type]
        if Capability.TOOL_USE in declared:
            return declared | SADS_AGENT_CAPABILITIES
        return declared

    def runtime_for(self, model: str) -> str:
        if self.type in AGENTIC_RUNTIMES:
            return self.type
        if Capability.TOOL_USE in self.models[model].capabilities:
            return "sads_agent"
        return "completion"


class RoutingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    strategy: Literal["quality", "cost", "local-first"] = "quality"
    preferences: list[str] = Field(
        default_factory=list, description="'provider' or 'provider/model', best first"
    )
    role_overrides: dict[str, str] = Field(default_factory=dict)
    require_verified: bool = False


class ProvidersFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    providers: dict[str, ProviderSpec] = Field(default_factory=dict)
    routing: RoutingConfig = Field(default_factory=RoutingConfig)

    @field_validator("providers")
    @classmethod
    def _ids(cls, value: dict[str, ProviderSpec]) -> dict[str, ProviderSpec]:
        import re

        bad = [k for k in value if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", k)]
        if bad:
            raise ValueError(f"invalid provider ids {bad}: lowercase letters, digits, - and _")
        return value


def providers_path(home: Path) -> Path:
    return home / "config" / "providers.yaml"


def load_providers(home: Path) -> ProvidersFile:
    path = providers_path(home)
    if not path.is_file():
        return ProvidersFile()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return ProvidersFile.model_validate(data)
    except (yaml.YAMLError, ValueError) as exc:
        raise ConfigurationError(f"{path}: {exc}") from exc


def save_providers(home: Path, config: ProvidersFile) -> Path:
    path = providers_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = config.model_dump(mode="json", exclude_defaults=True)
    path.write_text(
        "# SADS providers (machine-specific; do not commit). Secrets are references only.\n"
        + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return path


_UNSET: Any = object()
FILE_HEADER = (
    "# SADS providers (machine-specific; do not commit). Secrets are references only.\n"
    "# Last changed from the dashboard or the API; the previous file is providers.yaml.bak\n"
)


def edit_providers(
    home: Path,
    edit: Callable[[dict[str, Any]], None],
    *,
    create: bool = False,
    dry_run: bool = False,
) -> ProvidersFile:
    """Apply ``edit`` to the raw content of ``providers.yaml`` and save it.

    Only what ``edit`` touches changes; the rest of the file is kept as written, except
    its comments. The new content is validated before anything is written, the previous
    file is kept as ``providers.yaml.bak`` and the new one replaces it in one step.
    ``create``: start from an empty file when there is none. ``dry_run``: check only."""
    path = providers_path(home)
    text: str | None = None
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(text) or {}
    elif create:
        data = {"version": 1}
    else:
        raise ConfigurationError(f"{path} does not exist")
    if not isinstance(data, dict):
        raise ConfigurationError(f"{path}: not a mapping")
    if not isinstance(data.get("providers"), dict):
        data["providers"] = {}
    edit(data)
    try:
        config = ProvidersFile.model_validate(data)
    except ValueError as exc:
        raise ConfigurationError(f"{path}: {exc}") from exc
    if dry_run:
        return config
    path.parent.mkdir(parents=True, exist_ok=True)
    if text is not None:
        path.with_name(path.name + ".bak").write_text(text, encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        FILE_HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    tmp.replace(path)
    return config


def _entry(data: dict[str, Any], provider_id: str) -> dict[str, Any]:
    entry = data["providers"].get(provider_id)
    if not isinstance(entry, dict):
        raise NotFoundError(f"no provider '{provider_id}' in providers.yaml")
    return entry


def update_provider(
    home: Path,
    provider_id: str,
    *,
    enabled: bool | None = None,
    daily_budget_usd: float | None = _UNSET,
) -> ProvidersFile:
    """Change one provider's on/off switch or daily budget in ``providers.yaml``."""

    def edit(data: dict[str, Any]) -> None:
        entry = _entry(data, provider_id)
        if enabled is not None:
            entry["enabled"] = enabled
        if daily_budget_usd is not _UNSET:
            if daily_budget_usd is None:
                entry.pop("daily_budget_usd", None)
            else:
                entry["daily_budget_usd"] = float(daily_budget_usd)

    return edit_providers(home, edit)


# The settings of a provider that the dashboard and the API may change. Others (headers,
# command_template, extra_args, inherit_env...) are edited in the file.
EDITABLE: frozenset[str] = frozenset(
    {
        "enabled",
        "daily_budget_usd",
        "description",
        "base_url",
        "command",
        "timeout_s",
        "data_location",
        "api_key",
    }
)


def change_provider(
    home: Path, provider_id: str, changes: dict[str, Any], *, dry_run: bool = False
) -> ProvidersFile:
    """Set the given settings of one provider; a value of ``None`` removes the setting
    (its default applies again). ``api_key`` is a reference, never a key."""
    unknown = set(changes) - EDITABLE
    if unknown:
        raise ConfigurationError(f"these settings are edited in providers.yaml: {sorted(unknown)}")

    def edit(data: dict[str, Any]) -> None:
        entry = _entry(data, provider_id)
        for key, value in changes.items():
            if value is None or value == "":
                entry.pop(key, None)
            else:
                entry[key] = value

    return edit_providers(home, edit, dry_run=dry_run)


def add_provider(
    home: Path, provider_id: str, spec: dict[str, Any], *, dry_run: bool = False
) -> ProvidersFile:
    """Add a provider (``spec`` as in the file, with at least one model)."""

    def edit(data: dict[str, Any]) -> None:
        if provider_id in data["providers"]:
            raise ConfigurationError(f"a provider named '{provider_id}' already exists")
        data["providers"][provider_id] = {k: v for k, v in spec.items() if v is not None}

    return edit_providers(home, edit, create=True, dry_run=dry_run)


def remove_provider(home: Path, provider_id: str) -> tuple[ProvidersFile, ProviderSpec]:
    """Remove a provider; returns the new file and what was removed."""
    removed = load_providers(home).providers.get(provider_id)
    if removed is None:
        raise NotFoundError(f"no provider '{provider_id}' in providers.yaml")

    def edit(data: dict[str, Any]) -> None:
        _entry(data, provider_id)
        del data["providers"][provider_id]
        routing = data.get("routing")
        if isinstance(routing, dict):  # forget the routing rules that name it
            prefs = routing.get("preferences") or []
            routing["preferences"] = [
                p for p in prefs if p != provider_id and not p.startswith(f"{provider_id}/")
            ]
            overrides = routing.get("role_overrides") or {}
            routing["role_overrides"] = {
                role: target
                for role, target in overrides.items()
                if target != provider_id and not target.startswith(f"{provider_id}/")
            }

    return edit_providers(home, edit), removed


def set_model(home: Path, provider_id: str, model: str, spec: dict[str, Any]) -> ProvidersFile:
    """Add a model to a provider, or replace its declaration."""
    if not model.strip() or len(model) > 200:
        raise ConfigurationError("a model name has 1 to 200 characters")

    def edit(data: dict[str, Any]) -> None:
        entry = _entry(data, provider_id)
        models = entry.get("models")
        if not isinstance(models, dict):
            models = entry["models"] = {}
        models[model] = {k: v for k, v in spec.items() if v is not None}

    return edit_providers(home, edit)


def remove_model(home: Path, provider_id: str, model: str) -> ProvidersFile:
    def edit(data: dict[str, Any]) -> None:
        models = _entry(data, provider_id).get("models") or {}
        if model not in models:
            raise NotFoundError(f"provider '{provider_id}' has no model '{model}'")
        if len(models) == 1:
            raise ConfigurationError("a provider keeps at least one model: remove the provider")
        del models[model]

    return edit_providers(home, edit)


def change_routing(home: Path, changes: dict[str, Any]) -> ProvidersFile:
    """Change the routing strategy, preferences or ``require_verified``."""

    def edit(data: dict[str, Any]) -> None:
        routing = data.get("routing")
        if not isinstance(routing, dict):
            routing = data["routing"] = {}
        routing.update(changes)

    return edit_providers(home, edit, create=True)


def key_name(provider_id: str) -> str:
    return f"provider-{provider_id}"


def store_key(provider_id: str, key: str) -> str:
    """Keep an API key in the OS keychain; returns its reference."""
    import keyring

    if not key.strip():
        raise ConfigurationError("the key is empty")
    keyring.set_password(KEYRING_SERVICE, key_name(provider_id), key.strip())
    return f"secret://{key_name(provider_id)}"


def forget_key(provider_id: str, reference: str | None) -> None:
    """Remove the key SADS kept for ``provider_id`` (not one the person stored)."""
    if reference != f"secret://{key_name(provider_id)}":
        return
    import keyring
    from keyring.errors import PasswordDeleteError

    with contextlib.suppress(PasswordDeleteError):
        keyring.delete_password(KEYRING_SERVICE, key_name(provider_id))


def resolve_secret(reference: str | None) -> str | None:
    if reference is None:
        return None
    if reference.startswith("env://"):
        name = reference.removeprefix("env://")
        value = os.environ.get(name)
        if not value:
            raise ConfigurationError(f"environment variable {name} is not set")
        return value
    if reference.startswith("secret://"):
        import keyring

        name = reference.removeprefix("secret://")
        value = keyring.get_password(KEYRING_SERVICE, name)
        if not value:
            raise ConfigurationError(
                f"no secret '{name}' in the OS keychain (sads secret set {name})"
            )
        return value
    raise ConfigurationError("secret references must start with env:// or secret://")
