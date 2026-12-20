"""Provider-neutral agent roles (``agents/*.md``) and skills (``skills/*/SKILL.md``).

A role file is YAML front matter + a Markdown prompt. The front matter declares what
the role may do (tool categories, write scope, web access). The policy engine enforces
it; the prompt only explains it.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from sads.core.errors import ConfigurationError, NotFoundError
from sads.providers.types import Capability

REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DIR = REPO_ROOT / "agents"
SKILLS_DIR = REPO_ROOT / "skills"
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.DOTALL)
ToolCategory = Literal["read", "write", "shell", "web"]


def _read_only() -> list[ToolCategory]:
    return ["read"]


class Role(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-z][a-z0-9-]{1,63}$")
    title: str
    description: str
    dispatchable: bool = True
    tools: list[ToolCategory] = Field(default_factory=_read_only)
    write_scope: list[str] = Field(default_factory=list)
    web: bool = False
    required_capabilities: list[Capability] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    independent: bool = False  # must not be executed by the session that authored the work
    produces: Literal["code", "analysis"] = "code"
    prompt: str = ""

    @property
    def writes(self) -> bool:
        return "write" in self.tools

    def effective_write_scope(self, project_scopes: dict[str, list[str]]) -> list[str]:
        if not self.writes:
            return []
        return project_scopes.get(self.name, self.write_scope)


class Skill(BaseModel):
    name: str
    description: str
    body: str


def _parse(path: Path) -> tuple[dict[str, object], str]:
    match = _FRONT_MATTER.match(path.read_text(encoding="utf-8"))
    if not match:
        raise ConfigurationError(f"{path}: missing YAML front matter")
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict):
        raise ConfigurationError(f"{path}: front matter must be a mapping")
    return meta, match.group(2).strip()


@lru_cache(maxsize=4)
def load_roles(directory: Path = AGENTS_DIR) -> dict[str, Role]:
    roles: dict[str, Role] = {}
    for path in sorted(directory.glob("*.md")):
        meta, body = _parse(path)
        try:
            role = Role.model_validate({**meta, "prompt": body})
        except ValueError as exc:
            raise ConfigurationError(f"{path}: {exc}") from exc
        if role.name != path.stem:
            raise ConfigurationError(f"{path}: name '{role.name}' must match the file name")
        roles[role.name] = role
    return roles


@lru_cache(maxsize=4)
def load_skills(directory: Path = SKILLS_DIR) -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    for path in sorted(directory.glob("*/SKILL.md")):
        meta, body = _parse(path)
        skills[str(meta["name"])] = Skill(
            name=str(meta["name"]), description=str(meta["description"]), body=body
        )
    return skills


def get_role(name: str) -> Role:
    role = load_roles().get(name)
    if role is None:
        raise NotFoundError(f"unknown role '{name}'")
    return role


def dispatchable_roles() -> list[str]:
    return sorted(name for name, role in load_roles().items() if role.dispatchable)
