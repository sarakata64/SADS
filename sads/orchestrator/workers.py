"""Worker identity and liveness.

A worker id encodes host, pid and process start time, so a lease held by a process
that has died on this host can be reclaimed at once instead of waiting for expiry.
PID reuse is ruled out by comparing the start time.
"""

from __future__ import annotations

import os
import socket
import uuid
from dataclasses import dataclass

import psutil

_SEP = "|"


@dataclass(frozen=True)
class WorkerId:
    host: str
    pid: int
    started_ms: int
    nonce: str

    def __str__(self) -> str:
        return _SEP.join((self.host, str(self.pid), str(self.started_ms), self.nonce))


def current_worker_id() -> WorkerId:
    proc = psutil.Process(os.getpid())
    return WorkerId(
        host=socket.gethostname()[:100],
        pid=proc.pid,
        started_ms=int(proc.create_time() * 1000),
        nonce=uuid.uuid4().hex[:8],
    )


def parse_worker_id(value: str) -> WorkerId | None:
    parts = value.split(_SEP)
    if len(parts) != 4:
        return None
    host, pid, started, nonce = parts
    try:
        return WorkerId(host, int(pid), int(started), nonce)
    except ValueError:
        return None


def is_known_dead(owner: str) -> bool:
    """True only when we can *prove* the owner is gone (same host, process absent or reused).

    Owners on other hosts or with unparseable ids are never declared dead here; their
    leases are reclaimed by expiry instead.
    """
    worker = parse_worker_id(owner)
    if worker is None or worker.host != socket.gethostname()[:100]:
        return False
    try:
        proc = psutil.Process(worker.pid)
        started_ms = int(proc.create_time() * 1000)
    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return True
    except psutil.AccessDenied:
        return False
    return abs(started_ms - worker.started_ms) > 1000  # pid reused by another process
