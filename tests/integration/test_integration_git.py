"""Integration branches, merges, sync and delivery on real repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from sads.vcs.git import run_git
from sads.vcs.integration import (
    IntegrationError,
    IntegrationManager,
    checked_out_at,
    files_with_conflict_markers,
    integration_branch_name,
    rev,
)
from sads.vcs.worktree import WorktreeManager
from tests.conftest import GIT_ID, make_git_repo

INTEG = "sads/integration/m1234567-demo"


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Path, IntegrationManager, WorktreeManager]:
    repo = make_git_repo(tmp_path / "repo", {"app.py": "A = 1\nB = 1\n", "README.md": "# r\n"})
    worktrees = WorktreeManager(tmp_path / "home" / "worktrees")
    return repo, IntegrationManager(worktrees, tmp_path / "home" / "locks"), worktrees


def task_branch(
    repo: Path, worktrees: WorktreeManager, task_id: str, files: dict[str, str]
) -> tuple[str, Path]:
    wt = worktrees.ensure(repo, "demo", task_id, f"task {task_id}", INTEG)
    for rel, content in files.items():
        (wt.path / rel).write_text(content, encoding="utf-8")
    worktrees.commit_all(wt.path, f"work {task_id}")
    return wt.branch, wt.path


def test_branch_name() -> None:
    assert integration_branch_name("abcdef1234", "Add a /health endpoint!") == (
        "sads/integration/abcdef12-add-a-health-endpoint"
    )


def test_merges_independent_tasks(setup: tuple[Path, IntegrationManager, WorktreeManager]) -> None:
    repo, integ, worktrees = setup
    base = integ.ensure_branch(repo, INTEG, "main")
    assert integ.ensure_branch(repo, INTEG, "main") == base  # idempotent
    b1, _ = task_branch(repo, worktrees, "t1aaaaaaaaaa", {"one.py": "1\n"})
    b2, _ = task_branch(repo, worktrees, "t2bbbbbbbbbb", {"two.py": "2\n"})
    r1 = integ.merge_task(repo, "demo", "m1", INTEG, b1, "merge 1")
    r2 = integ.merge_task(repo, "demo", "m1", INTEG, b2, "merge 2")
    assert r1.ok and r2.ok and r2.commit == rev(repo, INTEG)
    files = run_git(repo, "ls-tree", "--name-only", INTEG).stdout.split()
    assert {"one.py", "two.py", "app.py"} <= set(files)
    again = integ.merge_task(repo, "demo", "m1", INTEG, b1, "merge 1 again")
    assert again.ok and again.already_merged
    # The user's checkout never moved.
    assert run_git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == "main"
    assert not (repo / "one.py").exists()


def test_conflict_is_reported_and_aborted(
    setup: tuple[Path, IntegrationManager, WorktreeManager],
) -> None:
    repo, integ, worktrees = setup
    integ.ensure_branch(repo, INTEG, "main")
    b1, _ = task_branch(repo, worktrees, "t1aaaaaaaaaa", {"app.py": "A = 2\nB = 1\n"})
    b2, wt2 = task_branch(repo, worktrees, "t2bbbbbbbbbb", {"app.py": "A = 3\nB = 1\n"})
    assert integ.merge_task(repo, "demo", "m1", INTEG, b1, "merge 1").ok
    tip = rev(repo, INTEG)
    conflict = integ.merge_task(repo, "demo", "m1", INTEG, b2, "merge 2")
    assert not conflict.ok and conflict.conflicts == ["app.py"]
    assert rev(repo, INTEG) == tip  # nothing half-merged
    integ_wt = integ.worktree_path("demo", "m1")
    assert run_git(integ_wt, "status", "--porcelain").stdout == ""

    # Sync leaves the conflict in the task worktree for the agent.
    assert integ.sync_task(wt2, INTEG) == ["app.py"]
    assert files_with_conflict_markers(wt2, ["app.py"]) == ["app.py"]
    assert integ.sync_task(wt2, INTEG) == ["app.py"]  # still being resolved
    (wt2 / "app.py").write_text("A = 23\nB = 1\n", encoding="utf-8")
    worktrees.commit_all(wt2, "resolve")
    assert files_with_conflict_markers(wt2, ["app.py"]) == []
    resolved = integ.merge_task(repo, "demo", "m1", INTEG, b2, "merge 2 resolved")
    assert resolved.ok
    assert run_git(repo, "show", f"{INTEG}:app.py").stdout == "A = 23\nB = 1\n"


def test_sync_without_conflict(setup: tuple[Path, IntegrationManager, WorktreeManager]) -> None:
    repo, integ, worktrees = setup
    integ.ensure_branch(repo, INTEG, "main")
    b1, _ = task_branch(repo, worktrees, "t1aaaaaaaaaa", {"one.py": "1\n"})
    _, wt2 = task_branch(repo, worktrees, "t2bbbbbbbbbb", {"two.py": "2\n"})
    integ.merge_task(repo, "demo", "m1", INTEG, b1, "merge 1")
    assert integ.sync_task(wt2, INTEG) == []
    assert (wt2 / "one.py").is_file()
    assert integ.sync_task(wt2, INTEG) == []  # already up to date


def deliver_ready(setup: tuple[Path, IntegrationManager, WorktreeManager]) -> str:
    repo, integ, worktrees = setup
    integ.ensure_branch(repo, INTEG, "main")
    branch, _ = task_branch(repo, worktrees, "t1aaaaaaaaaa", {"one.py": "1\n"})
    result = integ.merge_task(repo, "demo", "m1", INTEG, branch, "merge")
    assert result.commit
    return result.commit


def test_deliver_into_clean_checkout(
    setup: tuple[Path, IntegrationManager, WorktreeManager],
) -> None:
    repo, integ, _ = setup
    commit = deliver_ready(setup)
    assert checked_out_at(repo, "main") == repo
    assert integ.deliver(repo, "demo", "m1", INTEG, "main") == commit
    assert rev(repo, "main") == commit
    assert (repo / "one.py").is_file()  # the checkout was fast-forwarded


def test_deliver_refuses_dirty_checkout(
    setup: tuple[Path, IntegrationManager, WorktreeManager],
) -> None:
    repo, integ, _ = setup
    deliver_ready(setup)
    before = rev(repo, "main")
    (repo / "app.py").write_text("local edit\n", encoding="utf-8")
    with pytest.raises(IntegrationError, match="uncommitted changes"):
        integ.deliver(repo, "demo", "m1", INTEG, "main")
    assert rev(repo, "main") == before
    assert (repo / "app.py").read_text(encoding="utf-8") == "local edit\n"


def test_deliver_when_target_not_checked_out(
    setup: tuple[Path, IntegrationManager, WorktreeManager],
) -> None:
    repo, integ, _ = setup
    commit = deliver_ready(setup)
    run_git(repo, "switch", "-q", "-c", "elsewhere")
    assert checked_out_at(repo, "main") is None
    assert integ.deliver(repo, "demo", "m1", INTEG, "main") == commit
    assert rev(repo, "main") == commit


def test_deliver_refuses_when_target_moved(
    setup: tuple[Path, IntegrationManager, WorktreeManager],
) -> None:
    repo, integ, _ = setup
    deliver_ready(setup)
    (repo / "hotfix.txt").write_text("x\n", encoding="utf-8")
    run_git(repo, "add", "hotfix.txt")
    run_git(repo, *GIT_ID, "commit", "-q", "-m", "hotfix on main")
    with pytest.raises(IntegrationError, match="has moved"):
        integ.deliver(repo, "demo", "m1", INTEG, "main")


def test_commit_leaves_out_new_cache_files_but_keeps_tracked_ones(
    setup: tuple[Path, IntegrationManager, WorktreeManager],
) -> None:
    repo, _integration, worktrees = setup
    wt = worktrees.ensure(repo, "demo", "t-cache", "caches", "main")
    files = {
        "app.py": "A = 2\n",
        "pkg/__pycache__/app.cpython-312.pyc": "b",
        "web/node_modules/left-pad/index.js": "x",
        "lib/old.pyc": "b",
        "docs/.DS_Store": "b",
        "src/node_modules_notes.md": "kept: not a cache directory\n",
    }
    for rel, content in files.items():
        (wt.path / rel).parent.mkdir(parents=True, exist_ok=True)
        (wt.path / rel).write_text(content, encoding="utf-8")
    head = worktrees.commit_all(wt.path, "work")
    assert worktrees.changed_files(wt.path, wt.base_commit) == [
        "app.py",
        "src/node_modules_notes.md",
    ]
    # A cache file the repository already tracks is the project's choice: it is committed.
    run_git(wt.path, *GIT_ID, "add", "-f", "lib/old.pyc")
    run_git(wt.path, *GIT_ID, "commit", "-q", "-m", "track it")
    (wt.path / "lib" / "old.pyc").write_text("c", encoding="utf-8")
    assert worktrees.commit_all(wt.path, "again") != head
    assert run_git(wt.path, "status", "--porcelain", "--untracked-files=no").stdout == ""
