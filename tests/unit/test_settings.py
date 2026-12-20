from pathlib import Path

import pytest

from sads.core.logging import configure_logging, get_logger
from sads.core.settings import LOG_CHANNELS, Settings, default_home


def test_home_comes_from_env(isolated_env: Path) -> None:
    assert Settings().home == isolated_env.resolve()


def test_default_home_is_outside_repository() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    assert not default_home().resolve().is_relative_to(repo_root)


def test_default_database_is_sqlite_in_home(settings: Settings) -> None:
    assert settings.effective_database_url == f"sqlite:///{(settings.home / 'sads.db').as_posix()}"


def test_explicit_database_url_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SADS_DATABASE_URL", "postgresql+psycopg://u@h/db")
    assert Settings().effective_database_url == "postgresql+psycopg://u@h/db"


def test_ensure_dirs_creates_tree(settings: Settings) -> None:
    for path in (settings.config_dir, settings.worktrees_dir, settings.transcripts_dir):
        assert path.is_dir()
    for channel in LOG_CHANNELS:
        assert (settings.logs_dir / channel).is_dir()


def test_invalid_port_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SADS_API_PORT", "70000")
    with pytest.raises(ValueError):
        Settings()


def test_json_logging_writes_one_object_per_line(settings: Settings) -> None:
    import json

    configure_logging(settings)
    get_logger("security").info("denied", extra={"run_id": "r1"})
    for handler in get_logger("security").handlers:
        handler.flush()
    line = (settings.logs_dir / "security" / "security.log").read_text(encoding="utf-8").strip()
    entry = json.loads(line.splitlines()[-1])
    assert entry["msg"] == "denied"
    assert entry["run_id"] == "r1"
    assert entry["level"] == "INFO"


def test_unknown_log_channel_rejected() -> None:
    with pytest.raises(ValueError):
        get_logger("nope")
