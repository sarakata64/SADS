from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from sads.core.settings import Settings
from sads.db.migrate import upgrade
from sads.db.models import Project, Task
from sads.db.session import create_db_engine, create_session_factory


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Every test gets its own SADS_HOME and no inherited SADS_* variables."""
    for key in list(os.environ):
        if key.startswith("SADS_"):
            monkeypatch.delenv(key)
    home = tmp_path / "sads-home"
    monkeypatch.setenv("SADS_HOME", str(home))
    monkeypatch.chdir(tmp_path)  # no stray .env from the repo
    return home


@pytest.fixture
def settings() -> Settings:
    s = Settings()
    s.ensure_dirs()
    return s


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    upgrade(settings.effective_database_url)
    eng = create_db_engine(settings.effective_database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)


@pytest.fixture
def session(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as s:
        yield s


@pytest.fixture
def project(session: Session) -> Project:
    p = Project(name="demo", repo_path="/repos/demo")
    session.add(p)
    session.commit()
    return p


GIT_ID = ["-c", "user.name=SADS Test", "-c", "user.email=test@example.invalid"]


def make_git_repo(path: Path, files: dict[str, str] | None = None) -> Path:
    """A real git repository with one commit on ``main``."""
    from sads.vcs.git import run_git

    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-q", "-b", "main")
    for rel, content in (files or {"README.md": "# test\n"}).items():
        target = path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    run_git(path, "add", "-A")
    run_git(path, *GIT_ID, "commit", "-q", "-m", "initial")
    return path.resolve()


def make_task(session: Session, project: Project, **overrides: Any) -> Task:
    fields: dict[str, Any] = {"project_id": project.id, "role": "backend", "title": "t"}
    fields.update(overrides)
    task = Task(**fields)
    session.add(task)
    session.flush()
    return task
