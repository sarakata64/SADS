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
    assert len(roles) == 22
    assert len(dispatchable_roles()) == 21
    assert not roles["master-orchestrator"].dispatchable
    assert len(load_skills()) == 22
    assert "static-website" in roles["frontend-engineer"].skills
    for name, role in roles.items():
        assert role.prompt.strip(), name
        assert set(role.skills) <= set(load_skills()), name


STACK_SKILLS = {
    "nextjs-typescript": {"frontend-engineer"},
    "flutter-mobile": {"mobile-engineer"},
    "fastapi-backend": {"backend-engineer", "database-engineer"},
    "media-provenance": {"backend-engineer", "security-auditor", "cryptography-engineer"},
    "docker-deploy": {"devops-engineer", "reliability-engineer"},
    "post-quantum-crypto": {
        "backend-engineer",
        "cryptography-engineer",
        "devops-engineer",
        "mobile-engineer",
        "network-engineer",
        "security-auditor",
        "software-architect",
    },
    "seo": {"frontend-engineer", "seo-specialist"},
    "aeo": {"seo-specialist", "documentation-agent"},
    "geo": {"seo-specialist", "documentation-agent"},
    "saas-security": {"backend-engineer", "security-auditor"},
    "gdpr-privacy": {"backend-engineer", "database-engineer", "compliance-reviewer"},
    "public-api": {"backend-engineer", "software-architect"},
    "billing-subscriptions": {"backend-engineer"},
    "media-forensics": {"ai-engineer"},
}


def test_stack_skills_are_attached_and_scoped() -> None:
    skills = load_skills()
    roles = load_roles()
    for skill, users in STACK_SKILLS.items():
        assert {n for n, r in roles.items() if skill in r.skills} == users, skill
        # Every role receives its skills on every project: a stack skill must
        # say when it applies, so it stays silent on projects that do not use it.
        assert skills[skill].body.splitlines()[2].startswith("Applies "), skill
    # The static-site rules ("no framework") must not fight a framework skill.
    assert "Applies only when" in skills["static-website"].body


def test_cryptography_prefers_post_quantum() -> None:
    skills = load_skills()
    pq = skills["post-quantum-crypto"].body
    for standard in ("ML-KEM (FIPS 203)", "ML-DSA (FIPS 204)", "SLH-DSA (FIPS 205)", "Hybrid"):
        assert standard in pq, standard
    assert "post-quantum-crypto" in skills["media-provenance"].body
    assert "X25519MLKEM768" in skills["docker-deploy"].body
    assert "post-quantum" in get_role("cryptography-engineer").prompt


def test_seo_specialist_stays_on_public_pages() -> None:
    from sads.security.policy import matches_any

    scope = get_role("seo-specialist").effective_write_scope({})
    for allowed in ("apps/web/app/page.tsx", "public/robots.txt", "content/faq.mdx", "index.html"):
        assert matches_any(allowed, scope), allowed
    for refused in (
        "backend/app/main.py",
        "infrastructure/nginx/site.conf",
        ".env",
        "apps/mobile/lib/main.dart",
    ):
        assert not matches_any(refused, scope), refused


def test_skill_folder_matches_its_name() -> None:
    root = Path(__file__).resolve().parents[2] / "skills"
    for path in root.glob("*/SKILL.md"):
        assert path.parent.name in load_skills(), path
        assert load_skills()[path.parent.name].description, path


def test_stack_skills_reach_the_prompt() -> None:
    prompt = build_system_prompt(get_role("backend-engineer"), ProjectConfig(name="demo"))
    assert "## Skill: fastapi-backend" in prompt
    assert "## Skill: media-provenance" in prompt
    assert "Never implement a cryptographic primitive" in prompt
    devops = get_role("devops-engineer")
    assert "infrastructure/**" in devops.write_scope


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
