"""API bearer token.

The token lives in ``SADS_HOME/config/api_token``. The file is created with owner-only
permissions on POSIX, and ``%LOCALAPPDATA%`` is per-user on Windows. ``SADS_API_TOKEN``
overrides it. It stays a file, not a keychain entry, so headless servers and containers
(which usually have no keychain backend) work the same way. Backups never include it.
"""

from __future__ import annotations

import contextlib
import os
import secrets

from sads.core.settings import Settings

TOKEN_FILENAME = "api_token"  # noqa: S105 (file name, not a secret)
MIN_TOKEN_LENGTH = 32


def load_or_create_api_token(settings: Settings) -> str:
    if settings.api_token:
        if len(settings.api_token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"SADS_API_TOKEN must be at least {MIN_TOKEN_LENGTH} characters")
        return settings.api_token

    path = settings.config_dir / TOKEN_FILENAME
    existing = _read(path)
    if existing:
        return existing

    settings.ensure_dirs()
    token = secrets.token_urlsafe(32)  # 256 bits
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:  # another process won the race; use its token
        existing = _read(path)
        if existing:
            return existing
        raise
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(token)
    with contextlib.suppress(NotImplementedError, OSError):
        os.chmod(path, 0o600)
    return token


def _read(path: os.PathLike[str]) -> str | None:
    try:
        with open(path, encoding="utf-8") as handle:
            value = handle.read().strip()
    except FileNotFoundError:
        return None
    return value or None


def tokens_match(presented: str, expected: str) -> bool:
    return secrets.compare_digest(presented.encode(), expected.encode())
