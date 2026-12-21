"""``providers.yaml``: the user's declaration of which LLMs SADS may use.

The file lives in ``SADS_HOME/config/providers.yaml`` (machine-specific, never
committed). ``configs/providers.example.yaml`` in the repository documents every field.

Secrets are references only: ``env://VAR`` or ``secret://name`` (OS keychain). A
literal key in the file is rejected.
"""

from __future__ import annotations

import os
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


def update_provider(
    home: Path,
    provider_id: str,
    *,
    enabled: bool | None = None,
    daily_budget_usd: float | None = _UNSET,
) -> ProvidersFile:
    """Change one provider's on/off switch or daily budget in ``providers.yaml``.

    Only those keys change; the rest of the file is kept as written, except its
    comments. The previous file is kept as ``providers.yaml.bak``. The new content is
    validated before anything is written."""
    path = providers_path(home)
    if not path.is_file():
        raise ConfigurationError(f"{path} does not exist")
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    entry = (data.get("providers") or {}).get(provider_id)
    if not isinstance(entry, dict):
        raise NotFoundError(f"no provider '{provider_id}' in providers.yaml")
    if enabled is not None:
        entry["enabled"] = enabled
    if daily_budget_usd is not _UNSET:
        if daily_budget_usd is None:
            entry.pop("daily_budget_usd", None)
        else:
            entry["daily_budget_usd"] = float(daily_budget_usd)
    try:
        config = ProvidersFile.model_validate(data)
    except ValueError as exc:
        raise ConfigurationError(f"{path}: {exc}") from exc
    path.with_name(path.name + ".bak").write_text(text, encoding="utf-8")
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        "# SADS providers (machine-specific; do not commit). Secrets are references only.\n"
        "# Last changed from the dashboard or the API; the previous file is providers.yaml.bak\n"
        + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    tmp.replace(path)
    return config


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
