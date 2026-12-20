"""Thin, safe wrapper around the ``git`` executable.

Arguments are always passed as a list (never through a shell). Interactive prompts
are disabled and output is decoded as UTF-8 with replacement, so a hostile file name
or a credential prompt can never hang or crash SADS.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from sads.core.errors import SADSError


class GitError(SADSError):
    def __init__(self, args: list[str], returncode: int, stderr: str) -> None:
        super().__init__(f"git {' '.join(args)} failed ({returncode}): {stderr.strip()[:2000]}")
        self.returncode = returncode
        self.stderr = stderr


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: str
    stderr: str


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_ASKPASS="",
        GCM_INTERACTIVE="never",
        # `git status` may otherwise rewrite .git/index to refresh its stat cache, which
        # would break the read-only guarantee of scans.
        GIT_OPTIONAL_LOCKS="0",
        LC_ALL="C",
        LANG="C",
    )
    return env


LOCK_RETRIES = 4
_TRANSIENT_LOCK = re.compile(
    r"\.lock': File exists|Unable to create '.*\.lock'|cannot lock ref|"
    r"Permission denied|Resource temporarily unavailable",
    re.IGNORECASE,
)


def run_git(
    cwd: Path, *args: str, check: bool = True, timeout: float = 120, input_text: str | None = None
) -> GitResult:
    argv = ["git", "-c", "core.quotepath=false", *args]
    for attempt in range(LOCK_RETRIES + 1):
        proc = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_env(),
            timeout=timeout,
            input=input_text,
            check=False,
        )
        # Another git process (or, on Windows, an indexer or antivirus scan) briefly holds
        # a lock file. Retry; a lock left by a crashed process still fails in the end.
        if proc.returncode == 0 or not _TRANSIENT_LOCK.search(proc.stderr):
            break
        if attempt < LOCK_RETRIES:
            time.sleep(0.2 * 2**attempt)
    if check and proc.returncode != 0:
        raise GitError(list(args), proc.returncode, proc.stderr)
    return GitResult(proc.returncode, proc.stdout, proc.stderr)


def repo_root(path: Path) -> Path | None:
    """The top-level directory of the repository containing ``path``, or None."""
    if not path.is_dir():
        return None
    result = run_git(path, "rev-parse", "--show-toplevel", check=False)
    if result.returncode != 0:
        return None
    return Path(result.stdout.strip()).resolve()


def is_repo_root(path: Path) -> bool:
    root = repo_root(path)
    return root is not None and root == path.resolve()


def current_branch(path: Path) -> str | None:
    result = run_git(path, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    return result.stdout.strip() or None if result.returncode == 0 else None


def head_commit(path: Path) -> str | None:
    result = run_git(path, "rev-parse", "--verify", "--quiet", "HEAD", check=False)
    return result.stdout.strip() or None if result.returncode == 0 else None


def remotes(path: Path) -> dict[str, str]:
    result = run_git(path, "remote", "-v", check=False)
    found: dict[str, str] = {}
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] not in found:
            found[parts[0]] = _redact_url(parts[1])
    return found


def is_dirty(path: Path) -> bool:
    return bool(run_git(path, "status", "--porcelain", check=False).stdout.strip())


def local_branches(path: Path) -> list[str]:
    out = run_git(path, "for-each-ref", "--format=%(refname:short)", "refs/heads", check=False)
    return [b for b in out.stdout.splitlines() if b]


def _redact_url(url: str) -> str:
    """Drop credentials embedded in remote URLs (https://user:token@host/...)."""
    if "://" in url and "@" in url.split("://", 1)[1].split("/", 1)[0]:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://***@{rest.split('@', 1)[1]}"
    return url
