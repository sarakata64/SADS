"""One git worktree per task, outside every repository (``SADS_HOME/worktrees``).

* Each task works on its own branch ``sads/<task-id8>-<slug>``, created from the
  mission's integration branch or the project's default branch.
* SADS commits whatever the agent left uncommitted, under a SADS identity, so every
  change is attributable and diffable. New files that are only build or tool caches
  (``__pycache__``, ``node_modules`` ...) are left out even when the repository does not
  ignore them: running the tests must not turn their by-products into the change.
* Removal retries because Windows keeps files locked briefly after a process exits.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import time
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path

from sads.core.errors import SADSError
from sads.vcs.git import GitError, run_git

CACHE_DIRS = frozenset(
    {
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".tox",
        ".nox",
        ".venv",
        "node_modules",
        ".gradle",
    }
)
CACHE_SUFFIXES = (".pyc", ".pyo")
CACHE_NAMES = frozenset({".DS_Store", "Thumbs.db"})


def is_cache_path(rel: str) -> bool:
    """A path that only a build or tool cache produces, never a deliberate change."""
    parts = rel.replace("\\", "/").split("/")
    return (
        any(part in CACHE_DIRS for part in parts[:-1])
        or parts[-1] in CACHE_NAMES
        or parts[-1].endswith(CACHE_SUFFIXES)
    )


SADS_IDENTITY = [
    "-c",
    "user.name=SADS",
    "-c",
    "user.email=sads@localhost",
    "-c",
    "commit.gpgsign=false",
]


class WorktreeError(SADSError):
    pass


@dataclass(frozen=True)
class Worktree:
    path: Path
    branch: str
    base_commit: str
    created: bool  # False when an existing worktree was reused (resume)


def branch_name(task_id: str, title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "task"
    return f"sads/{task_id[:8]}-{slug}"


def safe_dirname(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text)[:60] or "x"


class WorktreeManager:
    def __init__(self, root: Path, locks_dir: Path | None = None) -> None:
        self.root = root
        self.locks_dir = locks_dir or root.parent / "locks"

    def repo_lock(self, repo: Path) -> AbstractContextManager[object]:
        """Serialises worktree administration (add, prune, remove) per repository:
        ``git worktree prune`` running during another ``add`` could drop its metadata."""
        from sads.vcs.locks import locked

        digest = hashlib.sha1(str(repo.resolve()).encode(), usedforsecurity=False).hexdigest()
        return locked(self.locks_dir / f"repo-{digest[:16]}.lock", timeout_s=300)

    def path_for(self, project_name: str, task_id: str) -> Path:
        return self.root / safe_dirname(project_name) / task_id[:12]

    def ensure(
        self, repo: Path, project_name: str, task_id: str, title: str, base_ref: str
    ) -> Worktree:
        path = self.path_for(project_name, task_id)
        branch = branch_name(task_id, title)
        if path.is_dir() and (path / ".git").exists():
            current = run_git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
            if current != branch:
                raise WorktreeError(f"{path} is on '{current}', expected '{branch}'")
            base = run_git(repo, "merge-base", base_ref, branch).stdout.strip()
            return Worktree(path, branch, base, created=False)
        with self.repo_lock(repo):
            if path.exists():
                shutil.rmtree(path, ignore_errors=True)  # stale directory without a worktree
            run_git(repo, "worktree", "prune")
            path.parent.mkdir(parents=True, exist_ok=True)
            base_commit = run_git(
                repo, "rev-parse", "--verify", f"{base_ref}^{{commit}}"
            ).stdout.strip()
            exists = run_git(
                repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False
            )
            if exists.returncode == 0:
                run_git(repo, "worktree", "add", str(path), branch)
                base_commit = run_git(repo, "merge-base", base_ref, branch).stdout.strip()
            else:
                run_git(repo, "worktree", "add", "-b", branch, str(path), base_commit)
        return Worktree(path, branch, base_commit, created=True)

    def commit_all(self, path: Path, message: str) -> str:
        """Commit every change in the worktree. Returns the resulting HEAD."""
        run_git(path, "add", "-A")
        added = run_git(path, "diff", "--cached", "--name-only", "--diff-filter=A", "-z").stdout
        caches = [rel for rel in added.split("\0") if rel and is_cache_path(rel)]
        for start in range(0, len(caches), 200):
            run_git(path, "reset", "-q", "--", *caches[start : start + 200])
        staged = run_git(path, "diff", "--cached", "--quiet", check=False)
        merging = run_git(path, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False)
        if staged.returncode == 1 or merging.returncode == 0:
            # --no-verify: with core.hooksPath pointing into the repository (e.g. husky), the
            # hook scripts are files the agent may have just edited. Executing them here
            # would run agent-written code outside the policy. Verification belongs to
            # the explicit quality gates.
            run_git(path, *SADS_IDENTITY, "commit", "-q", "--no-verify", "-m", message)
        return run_git(path, "rev-parse", "HEAD").stdout.strip()

    def head(self, path: Path) -> str:
        return run_git(path, "rev-parse", "HEAD").stdout.strip()

    def quarantine(self, path: Path, run_id: str, restore_to: str) -> str:
        """Keep the current HEAD under ``refs/sads/rejected/<run_id>`` for inspection and
        move the task branch back to ``restore_to``. Only SADS's own worktree changes:
        nothing is lost, the rejected work stays reachable through the ref."""
        ref = f"refs/sads/rejected/{run_id}"
        run_git(path, "update-ref", ref, "HEAD")
        run_git(path, "reset", "-q", "--hard", restore_to)
        return ref

    def changed_files(self, path: Path, base_commit: str) -> list[str]:
        out = run_git(path, "diff", "--name-only", "--no-renames", f"{base_commit}..HEAD").stdout
        return sorted({line for line in out.splitlines() if line})

    def is_clean(self, path: Path) -> bool:
        return not run_git(path, "status", "--porcelain").stdout.strip()

    def remove(self, repo: Path, path: Path, *, attempts: int = 5) -> None:
        for attempt in range(attempts):
            try:
                with self.repo_lock(repo):
                    if path.exists():
                        run_git(repo, "worktree", "remove", "--force", str(path))
                    run_git(repo, "worktree", "prune")
                return
            except GitError:
                if attempt == attempts - 1:
                    raise
                time.sleep(0.5 * 2**attempt)
