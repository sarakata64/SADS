"""Read-only repository scan that proposes a ``ProjectConfig``.

The scanner never writes to the repository: it only lists files and runs read-only
git queries. A test asserts that the tree is byte-for-byte unchanged afterwards.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from sads.core.errors import ConfigurationError
from sads.projects.config import GateSpec, ProjectConfig, load_project_config
from sads.projects.detector import StackDetection, detect_stacks
from sads.vcs import git

SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    "build",
    "dist",
    "target",
    ".gradle",
    ".idea",
    ".vs",
    "bin",
    "obj",
    ".next",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
}

GATE_ORDER = ("configure", "build", "lint", "typecheck", "unit", "integration", "e2e", "deps-audit")


@dataclass
class ScanReport:
    path: Path
    is_git_repo: bool
    is_repo_root: bool
    current_branch: str | None
    head_commit: str | None
    remotes: dict[str, str]
    dirty: bool
    file_count: int
    truncated: bool
    extensions: dict[str, int]
    stacks: list[StackDetection]
    existing_config: ProjectConfig | None
    existing_config_error: str | None
    proposed_config: ProjectConfig
    warnings: list[str] = field(default_factory=list)


def scan_repository(path: Path, *, max_files: int = 50_000) -> ScanReport:
    path = path.expanduser().resolve()
    if not path.is_dir():
        raise ConfigurationError(f"{path} is not a directory")

    root = git.repo_root(path)
    is_repo = root is not None
    warnings: list[str] = []
    if not is_repo:
        warnings.append("not a git repository: SADS requires git to isolate work")
    elif root != path:
        warnings.append(f"path is inside the repository rooted at {root}; register the root")

    extensions, count, truncated = _count_files(path, max_files)
    stacks = detect_stacks(path)

    existing: ProjectConfig | None = None
    existing_error: str | None = None
    try:
        existing = load_project_config(path)
    except ConfigurationError as exc:
        existing_error = str(exc)
        warnings.append(f"existing .sads/project.yaml is invalid: {exc}")

    branch = git.current_branch(path) if is_repo else None
    proposed = propose_config(path, stacks, default_branch=branch or "main")
    if not stacks:
        warnings.append("no known stack detected: gates must be declared by hand")

    return ScanReport(
        path=path,
        is_git_repo=is_repo,
        is_repo_root=is_repo and root == path,
        current_branch=branch,
        head_commit=git.head_commit(path) if is_repo else None,
        remotes=git.remotes(path) if is_repo else {},
        dirty=git.is_dirty(path) if is_repo else False,
        file_count=count,
        truncated=truncated,
        extensions=dict(extensions.most_common(15)),
        stacks=stacks,
        existing_config=existing,
        existing_config_error=existing_error,
        proposed_config=proposed,
        warnings=warnings,
    )


def propose_config(
    path: Path, stacks: list[StackDetection], *, default_branch: str
) -> ProjectConfig:
    gates: dict[str, GateSpec] = {}
    for stack in stacks:
        for name, spec in stack.gates.items():
            key = name if name not in gates else f"{name}-{stack.stack}"
            gates[key] = spec
    ordered = dict(sorted(gates.items(), key=lambda kv: (_gate_rank(kv[0]), kv[0])))
    return ProjectConfig(
        name=_safe_name(path.name),
        default_branch=default_branch,
        protected_branches=sorted({default_branch, "main", "master"}),
        stacks=[s.stack for s in stacks],
        gates=ordered,
    )


def _gate_rank(name: str) -> int:
    base = name.split("-")[0] if name not in GATE_ORDER else name
    return GATE_ORDER.index(base) if base in GATE_ORDER else len(GATE_ORDER)


def _safe_name(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-._") or "project"
    return cleaned[:100]


def _count_files(root: Path, max_files: int) -> tuple[Counter[str], int, bool]:
    extensions: Counter[str] = Counter()
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".sads-")]
        for name in filenames:
            count += 1
            extensions[Path(name).suffix.lower() or "(none)"] += 1
            if count >= max_files:
                return extensions, count, True
        del dirpath
    return extensions, count, False
