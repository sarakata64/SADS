"""Schema of ``.sads/project.yaml``: the per-project contract between a repository and SADS.

The file lives in the project repository and is versioned with it. SADS proposes it
from a read-only scan; a human confirms before it is ever written.
"""

from __future__ import annotations

import hashlib
import json
import shlex
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sads.core.enums import Classification
from sads.core.errors import ConfigurationError

CONFIG_RELPATH = Path(".sads") / "project.yaml"
NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$"
GATE_PATTERN = r"^[a-z][a-z0-9_-]{0,63}$"


class GateSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: list[str] = Field(min_length=1)
    timeout_s: int = Field(default=900, ge=1, le=86_400)
    mandatory: bool = True
    env: list[str] = Field(default_factory=list, description="secret/env names to inject")
    docker_image: str | None = None
    # Docker gates run with --network none unless they declare they need the network.
    network: bool = False

    @field_validator("command", mode="before")
    @classmethod
    def _split_string(cls, value: Any) -> Any:
        if isinstance(value, str):
            return shlex.split(value, posix=True)
        return value


class ProjectConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1] = 1
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    classification: Classification = Classification.INTERNAL
    default_branch: str = "main"
    protected_branches: list[str] = Field(default_factory=lambda: ["main", "master"])
    stacks: list[str] = Field(default_factory=list)
    gates: dict[str, GateSpec] = Field(default_factory=dict)
    write_scopes: dict[str, list[str]] = Field(default_factory=dict)
    allowed_providers: list[str] | None = None
    budget: dict[str, float] = Field(default_factory=dict)
    max_parallel_tasks: int = Field(default=1, ge=1, le=16)
    instructions: str = ""

    @field_validator("gates")
    @classmethod
    def _gate_names(cls, value: dict[str, GateSpec]) -> dict[str, GateSpec]:
        import re

        bad = [name for name in value if not re.match(GATE_PATTERN, name)]
        if bad:
            raise ValueError(f"invalid gate names {bad}: use lowercase letters, digits, - and _")
        return value

    @model_validator(mode="after")
    def _default_branch_protected(self) -> ProjectConfig:
        if self.default_branch not in self.protected_branches:
            self.protected_branches = [self.default_branch, *self.protected_branches]
        return self

    def mandatory_gates(self) -> list[str]:
        return [name for name, gate in self.gates.items() if gate.mandatory]

    def gates_in_order(self, names: Iterable[str]) -> dict[str, GateSpec]:
        """The declared gates among ``names``, in declaration order, whatever order
        ``names`` has: a gate may need an earlier one's output (configure, build, test)."""
        wanted = set(names)
        return {name: gate for name, gate in self.gates.items() if name in wanted}

    def fingerprint(self) -> str:
        canonical = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(canonical.encode()).hexdigest()


def load_project_config(repo: Path) -> ProjectConfig | None:
    path = repo / CONFIG_RELPATH
    if not path.is_file():
        return None
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        return ProjectConfig.model_validate(data)
    except (yaml.YAMLError, ValueError) as exc:
        raise ConfigurationError(f"{path}: {exc}") from exc


def dump_project_config(config: ProjectConfig) -> str:
    data = config.model_dump(mode="json", exclude_defaults=False)
    header = (
        "# SADS project configuration. Versioned with this repository.\n"
        "# Reference: docs/architecture/ARCHITECTURE.md (section 9) in the SADS repository.\n"
    )
    return header + yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def write_project_config(repo: Path, config: ProjectConfig, *, overwrite: bool = False) -> Path:
    """Write ``.sads/project.yaml``. Callers must have explicit human confirmation."""
    path = repo / CONFIG_RELPATH
    if path.exists() and not overwrite:
        raise ConfigurationError(f"{path} already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_project_config(config), encoding="utf-8")
    return path
