from __future__ import annotations

from pathlib import Path

import pytest

from sads.agents.roles import dispatchable_roles, get_role, load_roles, load_skills
from sads.core.errors import ConfigurationError, NotFoundError
from sads.orchestrator.dispatch import build_system_prompt
from sads.projects.config import GateSpec, ProjectConfig

READ_ONLY = {
    "project-manager",
    "research-agent",
    "security-auditor",
    "performance-engineer",
    "code-reviewer",
    "reliability-engineer",
    "compliance-reviewer",
}


def test_catalogue() -> None:
    roles = load_roles()
    assert len(roles) == 20
    assert len(dispatchable_roles()) == 19
    assert not roles["master-orchestrator"].dispatchable
    assert len(load_skills()) == 8
    assert "static-website" in roles["frontend-engineer"].skills
    for name, role in roles.items():
        assert role.prompt.strip(), name
        assert set(role.skills) <= set(load_skills()), name


def test_read_only_roles_cannot_write() -> None:
    for name in READ_ONLY:
        role = get_role(name)
        assert not role.writes and role.effective_write_scope({}) == [], name


def test_scoped_roles() -> None:
    qa = get_role("qa-engineer")
    assert qa.writes and "**" not in qa.write_scope
    assert get_role("backend-engineer").write_scope == ["**"]
    assert qa.effective_write_scope({"qa-engineer": ["spec/**"]}) == ["spec/**"]


def test_unknown_role() -> None:
    with pytest.raises(NotFoundError):
        get_role("wizard")


def test_invalid_role_file_is_reported(tmp_path: Path) -> None:
    (tmp_path / "bad.md").write_text("no front matter", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_roles(tmp_path)


def test_system_prompt_assembly() -> None:
    config = ProjectConfig(
        name="demo",
        gates={"unit": GateSpec(command=["pytest", "-q"])},
        instructions="Never touch the billing module.",
        write_scopes={"qa-engineer": ["tests/**"]},
    )
    prompt = build_system_prompt(get_role("qa-engineer"), config)
    assert "Never touch the billing module." in prompt
    assert "tests/**" in prompt and "`pytest -q`" in prompt
    assert "## Skill: testing" in prompt
    reviewer = build_system_prompt(get_role("code-reviewer"), config)
    assert "write scope" not in reviewer
