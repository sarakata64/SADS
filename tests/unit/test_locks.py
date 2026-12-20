from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from sads.vcs.locks import FileLock, LockTimeoutError, locked

HOLDER = """
import sys, time
from pathlib import Path
from sads.vcs.locks import FileLock
lock = FileLock(Path(sys.argv[1]))
assert lock.try_acquire()
print("held", flush=True)
time.sleep(60)
"""


def test_exclusive_and_reentrant_after_release(tmp_path: Path) -> None:
    path = tmp_path / "locks" / "m.lock"
    first = FileLock(path, owner="host|1|1|a")
    second = FileLock(path, owner="host|2|2|b")
    assert first.try_acquire()
    assert not second.try_acquire()
    first.release()
    assert not path.exists()
    assert second.try_acquire()
    second.release()


def test_release_never_removes_someone_elses_lock(tmp_path: Path) -> None:
    path = tmp_path / "m.lock"
    mine = FileLock(path, owner="me")
    assert mine.try_acquire()
    path.write_text(json.dumps({"owner": "someone-else"}), encoding="utf-8")
    mine.release()
    assert path.exists()


def test_lock_of_a_dead_process_is_broken(tmp_path: Path) -> None:
    path = tmp_path / "m.lock"
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    dead_owner = f"{socket.gethostname()[:100]}|{proc.pid}|1|dead"
    path.write_text(json.dumps({"owner": dead_owner, "created": time.time()}), encoding="utf-8")
    assert FileLock(path).try_acquire()


def test_lock_of_another_host_is_kept_until_stale(tmp_path: Path) -> None:
    path = tmp_path / "m.lock"
    path.write_text(json.dumps({"owner": "other-host|1|1|x"}), encoding="utf-8")
    assert not FileLock(path).try_acquire()
    old = time.time() - 7200
    os.utime(path, (old, old))
    assert FileLock(path, stale_after_s=3600).try_acquire()


def test_live_holder_in_another_process_blocks(tmp_path: Path) -> None:
    path = tmp_path / "m.lock"
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER, str(path)], stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        with pytest.raises(LockTimeoutError):
            FileLock(path).acquire(timeout_s=0.5)
    finally:
        holder.kill()
        holder.wait()
    # The holder died without releasing: its lock is broken at the next attempt.
    with locked(path, timeout_s=5) as lock:
        assert lock.path.exists()
    assert not path.exists()
