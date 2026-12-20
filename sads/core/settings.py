"""Global settings and runtime paths.

Settings come from environment variables prefixed ``SADS_`` (and an optional ``.env``
file in the working directory). Runtime data lives in ``SADS_HOME``, never in the
repository.
"""

from __future__ import annotations

from pathlib import Path

from platformdirs import user_data_path
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOG_CHANNELS = ("application", "agents", "providers", "security")


def default_home() -> Path:
    """``%LOCALAPPDATA%\\SADS`` on Windows, ``~/.local/share/sads`` on Linux."""
    return user_data_path("SADS" if _is_windows() else "sads", appauthor=False, roaming=False)


def _is_windows() -> bool:
    import sys

    return sys.platform == "win32"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SADS_", env_file=".env", extra="ignore")

    home: Path = Field(default_factory=default_home)
    database_url: str | None = None
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8765, ge=1, le=65535)
    api_token: str | None = None
    max_concurrency: int = Field(default=2, ge=1, le=64)
    # Single-user installation: the API token holder acts as this human.
    owner_name: str = Field(default="owner", pattern=r"^[A-Za-z0-9._-]{1,64}$")
    min_free_disk_bytes: int = 1_000_000_000
    # Built dashboard (``dashboard/dist``). Default: the one next to the SADS sources.
    dashboard_dir: Path | None = None

    @field_validator("home")
    @classmethod
    def _absolute_home(cls, value: Path) -> Path:
        return value.expanduser().resolve()

    @property
    def human_actor(self) -> str:
        return f"user:{self.owner_name}"

    @property
    def protected_roots(self) -> list[Path]:
        """Locations a project may never overlap: SADS data and SADS's own code."""
        return [self.home, Path(__file__).resolve().parents[2]]

    @property
    def effective_dashboard_dir(self) -> Path:
        return self.dashboard_dir or Path(__file__).resolve().parents[2] / "dashboard" / "dist"

    # --- derived paths -------------------------------------------------------------
    @property
    def config_dir(self) -> Path:
        return self.home / "config"

    @property
    def logs_dir(self) -> Path:
        return self.home / "logs"

    @property
    def worktrees_dir(self) -> Path:
        return self.home / "worktrees"

    @property
    def transcripts_dir(self) -> Path:
        return self.home / "transcripts"

    @property
    def backups_dir(self) -> Path:
        return self.home / "backups"

    @property
    def effective_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.home / 'sads.db').as_posix()}"

    def ensure_dirs(self) -> None:
        """Create the runtime directory tree (idempotent)."""
        for path in (
            self.home,
            self.config_dir,
            self.worktrees_dir,
            self.transcripts_dir,
            self.backups_dir,
            *(self.logs_dir / channel for channel in LOG_CHANNELS),
        ):
            path.mkdir(parents=True, exist_ok=True)
