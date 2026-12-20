"""One-time login codes: open the dashboard already signed in, without copying the token.

``sads open`` and ``sads up`` create a code and open the dashboard at
``/#/login/<code>``. The code sits in the URL *fragment*, which the browser never sends
to a server and which no access log records. The dashboard exchanges it once, through
``POST /api/v1/auth/exchange``, for the API token, then removes it from the address bar.

A code is 256 random bits, valid for ``CODE_TTL_S`` seconds, and usable once. Only its
SHA-256 is written to disk, in ``SADS_HOME/login-codes`` (owner-only, never backed up),
so a code cannot be recovered from the disk. Claiming a code renames its file: of two
concurrent exchanges, exactly one succeeds.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import secrets
import time
from pathlib import Path

from sads.core.settings import Settings

CODE_TTL_S = 60
DIR_NAME = "login-codes"


def codes_dir(settings: Settings) -> Path:
    return settings.home / DIR_NAME


def _digest(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()


def create_login_code(settings: Settings, *, now: float | None = None) -> str:
    """Create a one-time code and return it. Expired codes are purged on the way."""
    directory = codes_dir(settings)
    directory.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(NotImplementedError, OSError):
        os.chmod(directory, 0o700)
    current = time.time() if now is None else now
    purge_expired(settings, now=current)
    code = secrets.token_urlsafe(32)
    path = directory / _digest(code)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(f"{current + CODE_TTL_S:.3f}")
    return code


def consume_login_code(settings: Settings, code: str, *, now: float | None = None) -> bool:
    """True once for a valid, unexpired code; False for anything else."""
    if not code or len(code) > 128:
        return False
    path = codes_dir(settings) / _digest(code)
    claimed = path.with_name(f"{path.name}.{secrets.token_hex(8)}.claimed")
    try:
        os.replace(path, claimed)  # atomic: only one claimant can move the file
    except OSError:
        return False
    try:
        expires = float(claimed.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    finally:
        with contextlib.suppress(OSError):
            claimed.unlink()
    return (time.time() if now is None else now) <= expires


def purge_expired(settings: Settings, *, now: float | None = None) -> int:
    """Delete expired codes and leftovers of interrupted claims. Returns how many."""
    directory = codes_dir(settings)
    if not directory.is_dir():
        return 0
    current = time.time() if now is None else now
    removed = 0
    for path in directory.iterdir():
        try:
            stale = path.name.endswith(".claimed") or (
                float(path.read_text(encoding="utf-8").strip()) < current
            )
        except (OSError, ValueError):
            stale = True
        if stale:
            with contextlib.suppress(OSError):
                path.unlink()
                removed += 1
    return removed


def login_url(base_url: str, code: str) -> str:
    return f"{base_url.rstrip('/')}/#/login/{code}"
