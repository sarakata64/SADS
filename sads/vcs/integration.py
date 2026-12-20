"""Mission integration branches, task merges and delivery.

* Each mission integrates into ``sads/integration/<mission8>-<slug>``, created from the
  project's default branch. Task branches start from it.
* Merges happen in a dedicated integration worktree under ``SADS_HOME``, never in the
  user's checkout, one at a time per mission (file lock).
* Before an agent run, the task branch is synced with the integration branch. A conflict
  is left in the task worktree for the agent to resolve; SADS never resolves conflicts
  by picking a side.
* Delivery to the default (protected) branch is a fast-forward performed only after a
  human approval. A checked-out target must be clean; SADS never overwrites local work.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from sads.core.errors import SADSError
from sads.vcs.git import run_git
from sads.vcs.locks import locked
from sads.vcs.worktree import SADS_IDENTITY, WorktreeManager, safe_dirname

CONFLICT_MARKER = re.compile(r"^(<{7}|>{7})( |$)", re.MULTILINE)


class IntegrationError(SADSError):
    pass


@dataclass
class MergeResult:
    ok: bool
    commit: str | None = None
    conflicts: list[str] = field(default_factory=list)
    already_merged: bool = False


def integration_branch_name(mission_id: str, goal: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", goal.lower()).strip("-")[:30] or "mission"
    return f"sads/integration/{mission_id[:8]}-{slug}"


def is_ancestor(path: Path, ancestor: str, descendant: str) -> bool:
    result = run_git(path, "merge-base", "--is-ancestor", ancestor, descendant, check=False)
    return result.returncode == 0


def rev(path: Path, ref: str) -> str:
    return run_git(path, "rev-parse", "--verify", f"{ref}^{{commit}}").stdout.strip()


def unmerged_files(path: Path) -> list[str]:
    out = run_git(path, "diff", "--name-only", "--diff-filter=U").stdout
    return sorted({line for line in out.splitlines() if line})


def files_with_conflict_markers(path: Path, files: list[str]) -> list[str]:
    found = []
    for rel in files:
        file = path / rel
        try:
            if file.is_file() and file.stat().st_size < 5_000_000:
                text = file.read_text(encoding="utf-8", errors="replace")
                if CONFLICT_MARKER.search(text) and "=======" in text:
                    found.append(rel)
        except OSError:
            continue
    return found


class IntegrationManager:
    def __init__(self, worktrees: WorktreeManager, locks_dir: Path) -> None:
        self.worktrees = worktrees
        self.locks_dir = locks_dir

    def lock_path(self, mission_id: str) -> Path:
        return self.locks_dir / f"integration-{mission_id}.lock"

    def ensure_branch(self, repo: Path, branch: str, base_ref: str) -> str:
        exists = run_git(
            repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False
        )
        if exists.returncode != 0:
            created = run_git(repo, "branch", branch, rev(repo, base_ref), check=False)
            if created.returncode != 0 and "already exists" not in created.stderr:
                raise IntegrationError(f"cannot create {branch}: {created.stderr.strip()[:500]}")
        return rev(repo, branch)

    def worktree_path(self, project_name: str, mission_id: str) -> Path:
        return self.worktrees.root / safe_dirname(project_name) / f"integration-{mission_id[:12]}"

    def _integration_worktree(
        self, repo: Path, project_name: str, mission_id: str, branch: str
    ) -> Path:
        path = self.worktree_path(project_name, mission_id)
        if path.is_dir() and (path / ".git").exists():
            current = run_git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
            if current != branch:
                raise IntegrationError(f"{path} is on '{current}', expected '{branch}'")
            # A merge interrupted by a crash is abandoned and retried from scratch.
            if (
                run_git(path, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False).returncode
                == 0
            ):
                run_git(path, "merge", "--abort")
            return path
        with self.worktrees.repo_lock(repo):
            run_git(repo, "worktree", "prune")
            path.parent.mkdir(parents=True, exist_ok=True)
            run_git(repo, "worktree", "add", str(path), branch)
        return path

    def merge_task(
        self,
        repo: Path,
        project_name: str,
        mission_id: str,
        integration_branch: str,
        task_branch: str,
        message: str,
    ) -> MergeResult:
        with locked(self.lock_path(mission_id), timeout_s=300):
            path = self._integration_worktree(repo, project_name, mission_id, integration_branch)
            task_head = rev(repo, task_branch)
            if is_ancestor(path, task_head, "HEAD"):
                return MergeResult(True, rev(path, "HEAD"), already_merged=True)
            merged = run_git(
                path,
                *SADS_IDENTITY,
                "merge",
                "--no-ff",
                "--no-edit",
                "-m",
                message,
                task_head,
                check=False,
            )
            if merged.returncode != 0:
                conflicts = unmerged_files(path)
                run_git(path, "merge", "--abort", check=False)
                if not conflicts:
                    raise IntegrationError(f"merge failed: {merged.stderr.strip()[:2000]}")
                return MergeResult(False, conflicts=conflicts)
            return MergeResult(True, rev(path, "HEAD"))

    def sync_task(self, task_worktree: Path, integration_branch: str) -> list[str]:
        """Merge the integration branch into the task branch. Returns conflicting files,
        left unresolved in the worktree for the agent."""
        if (
            run_git(
                task_worktree, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False
            ).returncode
            == 0
        ):
            return unmerged_files(task_worktree)  # a previous sync is still being resolved
        target = rev(task_worktree, integration_branch)
        if is_ancestor(task_worktree, target, "HEAD"):
            return []
        merged = run_git(
            task_worktree,
            *SADS_IDENTITY,
            "merge",
            "--no-ff",
            "--no-edit",
            "-m",
            f"Merge {integration_branch} into task branch",
            target,
            check=False,
        )
        if merged.returncode == 0:
            return []
        conflicts = unmerged_files(task_worktree)
        if not conflicts:
            run_git(task_worktree, "merge", "--abort", check=False)
            raise IntegrationError(f"sync failed: {merged.stderr.strip()[:2000]}")
        return conflicts

    def deliver(
        self, repo: Path, project_name: str, mission_id: str, integration_branch: str, target: str
    ) -> str:
        """Fast-forward ``target`` to the integration branch. Returns the new commit."""
        with locked(self.lock_path(mission_id), timeout_s=300):
            new = rev(repo, integration_branch)
            old = rev(repo, target)
            if not is_ancestor(repo, old, new):
                raise IntegrationError(
                    f"'{target}' has moved since the mission started; merge '{target}' into "
                    f"'{integration_branch}' (re-run the gates) before delivering"
                )
            checkout = checked_out_at(repo, target)
            if checkout is not None:
                dirty = run_git(checkout, "status", "--porcelain", "--untracked-files=no").stdout
                if dirty.strip():
                    raise IntegrationError(
                        f"'{target}' is checked out at {checkout} with uncommitted changes; "
                        "commit or stash them, then deliver again"
                    )
                run_git(checkout, "merge", "--ff-only", new)
            else:
                run_git(repo, "update-ref", f"refs/heads/{target}", new, old)
            return new

    def verification_path(self, project_name: str, mission_id: str) -> Path:
        return self.worktrees.root / safe_dirname(project_name) / f"verify-{mission_id[:12]}"

    def verification_checkout(
        self, repo: Path, project_name: str, mission_id: str, commit: str
    ) -> Path:
        """A detached checkout of ``commit``, for re-running gates on the integration result.

        It is separate from the integration worktree, so a merge cannot change files
        while gates run; the evidence is therefore exactly about ``commit``.
        """
        path = self.verification_path(project_name, mission_id)
        if not (path.is_dir() and (path / ".git").exists()):
            with self.worktrees.repo_lock(repo):
                run_git(repo, "worktree", "prune")
                path.parent.mkdir(parents=True, exist_ok=True)
                run_git(repo, "worktree", "add", "--detach", str(path), commit)
        else:
            run_git(path, "checkout", "--force", "--detach", commit)
            run_git(path, "clean", "-fd")
        return path

    def remove_worktree(self, repo: Path, project_name: str, mission_id: str) -> None:
        path = self.worktree_path(project_name, mission_id)
        self.worktrees.remove(repo, path)
        verify = self.verification_path(project_name, mission_id)
        if verify.exists():
            self.worktrees.remove(repo, verify)


def checked_out_at(repo: Path, branch: str) -> Path | None:
    """The worktree (main checkout included) that has ``branch`` checked out, if any."""
    current: Path | None = None
    for line in run_git(repo, "worktree", "list", "--porcelain").stdout.splitlines():
        if line.startswith("worktree "):
            current = Path(line.removeprefix("worktree "))
        elif line == f"branch refs/heads/{branch}" and current is not None:
            return current
    return None
