"""Cross-process file locks that work the same on Windows and Linux.

A lock is a file created with ``O_CREAT | O_EXCL`` that records its owner's worker id
(host, pid, process start time). It is broken only when the owner is *provably* dead
on this host, or when it is older than ``stale_after_s``. On Windows a file that is
being deleted can briefly refuse to be created or opened; those errors are retried.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from collections.abc import Iterator
from pathlib import Path

from sads.core.errors import SADSError
from sads.orchestrator.workers import current_worker_id, is_known_dead


class LockTimeoutError(SADSError):
    pass


class FileLock:
    def __init__(
        self,
        path: Path,
        *,
        owner: str | None = None,
        stale_after_s: float = 6 * 3600,
    ) -> None:
        self.path = path
        self.owner = owner or str(current_worker_id())
        self.stale_after_s = stale_after_s
        self._held = False

    def try_acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):  # second pass after breaking a stale lock
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._break_if_stale():
                    continue
                return False
            except PermissionError:  # Windows: the previous file is still being deleted
                return False
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"owner": self.owner, "created": time.time()}, handle)
            self._held = True
            return True
        return False

    def acquire(self, timeout_s: float = 60.0, poll_s: float = 0.05) -> None:
        deadline = time.monotonic() + timeout_s
        while not self.try_acquire():
            if time.monotonic() >= deadline:
                raise LockTimeoutError(f"could not acquire {self.path} within {timeout_s:.0f}s")
            time.sleep(poll_s)

    def release(self) -> None:
        if not self._held:
            return
        for attempt in range(10):
            try:
                if self._read_owner() == self.owner:
                    self.path.unlink(missing_ok=True)
                break
            except PermissionError:  # Windows: another process is reading the file
                time.sleep(0.02 * (attempt + 1))
        self._held = False

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()

    def _read_owner(self) -> str | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        owner = data.get("owner") if isinstance(data, dict) else None
        return str(owner) if owner else None

    def _break_if_stale(self) -> bool:
        try:
            age = time.time() - self.path.stat().st_mtime
        except FileNotFoundError:
            return True  # released meanwhile
        except PermissionError:
            return False
        owner = self._read_owner()
        if owner is None and age < 5:
            return False  # being written right now
        if owner is not None and not is_known_dead(owner) and age < self.stale_after_s:
            return False
        with contextlib.suppress(FileNotFoundError, PermissionError):
            self.path.unlink()
        return not self.path.exists()


@contextlib.contextmanager
def locked(path: Path, timeout_s: float = 60.0) -> Iterator[FileLock]:
    lock = FileLock(path)
    lock.acquire(timeout_s)
    try:
        yield lock
    finally:
        lock.release()
