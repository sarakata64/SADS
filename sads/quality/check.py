"""Run a repository's SADS gates outside SADS: on a developer's machine or in CI.

The same contract the agents must meet, run the same way: the built-in secret scan on
the committed changes, then every mandatory gate of ``.sads/project.yaml`` in the order
it declares them. Nothing is recorded in the SADS database; it does not need to exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sads.core.errors import ConfigurationError
from sads.projects.config import CONFIG_RELPATH, load_project_config
from sads.quality.gates import GateOutcome, GateRunner
from sads.vcs.git import GitError, run_git

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's well-known empty tree


@dataclass
class CheckReport:
    project: str
    commit: str
    base: str
    outcomes: list[GateOutcome]

    @property
    def passed(self) -> bool:
        return all(o.passed for o in self.outcomes)


def _git(repo: Path, *args: str) -> str | None:
    try:
        return run_git(repo, *args).stdout.strip() or None
    except GitError:
        return None


def default_base(repo: Path, default_branch: str) -> str:
    """What the secret scan compares against: where HEAD left the default branch, or the
    previous commit when HEAD is on it, or the empty tree for a first commit."""
    head = _git(repo, "rev-parse", "HEAD") or ""
    for ref in (f"origin/{default_branch}", default_branch):
        base = _git(repo, "merge-base", ref, "HEAD")
        if base and base != head:
            return base
    return _git(repo, "rev-parse", "HEAD~1") or EMPTY_TREE


async def check_repo(
    repo: Path, logs_dir: Path, *, only: list[str] | None = None, base: str | None = None
) -> CheckReport:
    config = load_project_config(repo)
    if config is None:
        raise ConfigurationError(
            f"{repo / CONFIG_RELPATH} not found: 'sads project scan {repo}' proposes one"
        )
    commit = _git(repo, "rev-parse", "HEAD")
    if commit is None:
        raise ConfigurationError(f"{repo} is not a git repository with at least one commit")
    wanted = only if only is not None else config.mandatory_gates()
    unknown = [g for g in wanted if g not in config.gates]
    if unknown:
        raise ConfigurationError(f"gates not declared in {CONFIG_RELPATH}: {unknown}")
    base = base or default_base(repo, config.default_branch)
    runner = GateRunner(logs_dir)
    outcomes = await runner.run_all(
        config.gates_in_order(wanted), repo, commit, base, scope=f"check-{config.name}"
    )
    return CheckReport(config.name, commit, base, outcomes)
