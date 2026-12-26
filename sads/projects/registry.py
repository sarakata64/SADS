"""Project registry. Each project is isolated: one repository root, no overlap with
another project, never inside SADS's own runtime data."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from sads.core.enums import ProjectStatus
from sads.core.errors import ConfigurationError, NotFoundError
from sads.db.models import Project
from sads.orchestrator.events import record_event
from sads.projects.config import ProjectConfig, load_project_config
from sads.vcs import git


def register_project(
    session: Session,
    path: Path,
    config: ProjectConfig,
    *,
    forbidden_roots: Iterable[Path] = (),
) -> Project:
    repo = path.expanduser().resolve()
    if not git.is_repo_root(repo):
        raise ConfigurationError(f"{repo} is not the root of a git repository")
    for forbidden in forbidden_roots:
        forbidden = forbidden.resolve()
        if repo.is_relative_to(forbidden) or forbidden.is_relative_to(repo):
            raise ConfigurationError(f"{repo} overlaps a protected location: {forbidden}")

    for other in session.scalars(select(Project)):
        other_path = Path(other.repo_path)
        if repo == other_path or repo.is_relative_to(other_path) or other_path.is_relative_to(repo):
            raise ConfigurationError(f"{repo} overlaps registered project '{other.name}'")
        if other.name == config.name:
            raise ConfigurationError(f"a project named '{config.name}' already exists")

    project = Project(
        name=config.name,
        repo_path=str(repo),
        default_branch=config.default_branch,
        protected_branches=list(config.protected_branches),
        classification=config.classification,
        allowed_providers=config.allowed_providers,
        budget=dict(config.budget),
        config=config.model_dump(mode="json"),
        config_sha=config.fingerprint(),
    )
    session.add(project)
    session.flush()
    record_event(
        session,
        "project.registered",
        {"project_id": project.id, "name": project.name, "path": str(repo)},
        project_id=project.id,
    )
    return project


TASK_BUDGET_MAX_USD = 1000.0


def project_config(project: Project) -> ProjectConfig:
    """The project's configuration, with the per-task budget chosen in SADS (if any)
    in place of the one written in ``.sads/project.yaml``."""
    config = ProjectConfig.model_validate(project.config)
    if project.budget_override is None:
        return config
    budget = {k: v for k, v in config.budget.items() if k != "per_task_usd"}
    budget.update(project.budget_override)
    return config.model_copy(update={"budget": budget})


def task_budget(project: Project) -> float | None:
    """The per-task budget in force (None: no limit)."""
    value = project_config(project).budget.get("per_task_usd")
    return None if value is None else float(value)


def set_task_budget(
    session: Session,
    project: Project,
    *,
    follow_file: bool,
    per_task_usd: float | None,
    actor: str,
) -> None:
    """Choose the per-task budget in SADS, without touching the repository.

    ``follow_file``: use the value of ``.sads/project.yaml`` again. Otherwise
    ``per_task_usd`` is the limit, or None for no limit.
    """
    from sads.core.enums import AuditDecision
    from sads.security.audit import append_audit

    if follow_file:
        project.budget_override = None
        shown = "from .sads/project.yaml"
    elif per_task_usd is None:
        project.budget_override = {}
        shown = "no limit"
    else:
        if not 0 < per_task_usd <= TASK_BUDGET_MAX_USD:
            raise ConfigurationError(
                f"a per-task budget is between 0 and {TASK_BUDGET_MAX_USD:g} USD"
            )
        project.budget_override = {"per_task_usd": round(float(per_task_usd), 2)}
        shown = f"{per_task_usd:g} USD"
    record_event(
        session,
        "project.budget_changed",
        {"follow_file": follow_file, "per_task_usd": task_budget(project)},
        project_id=project.id,
    )
    append_audit(
        session,
        actor=actor,
        action="project.budget",
        decision=AuditDecision.ALLOW,
        target=project.name,
        reason=f"per-task budget: {shown}",
        project_id=project.id,
    )


def reload_project_config(session: Session, project: Project) -> bool:
    """Re-read ``.sads/project.yaml`` from the repository. Returns True if it changed."""
    config = load_project_config(Path(project.repo_path))
    if config is None:
        raise ConfigurationError(f"{project.repo_path} has no .sads/project.yaml")
    if config.name != project.name:
        raise ConfigurationError("renaming a project through its config file is not supported")
    sha = config.fingerprint()
    if sha == project.config_sha:
        return False
    project.config = config.model_dump(mode="json")
    project.config_sha = sha
    project.default_branch = config.default_branch
    project.protected_branches = list(config.protected_branches)
    project.classification = config.classification
    project.allowed_providers = config.allowed_providers
    project.budget = dict(config.budget)
    record_event(session, "project.config_changed", {"sha": sha}, project_id=project.id)
    return True


def get_project(session: Session, ref: str) -> Project:
    """Look a project up by id or by name."""
    project = session.get(Project, ref) or session.scalar(
        select(Project).where(Project.name == ref)
    )
    if project is None:
        raise NotFoundError(f"no project '{ref}'")
    return project


def archive_project(session: Session, project: Project) -> None:
    project.status = ProjectStatus.ARCHIVED
    record_event(session, "project.archived", {}, project_id=project.id)
