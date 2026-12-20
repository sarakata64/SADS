from datetime import UTC, datetime

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from sads.core.enums import TaskState
from sads.core.errors import DirectStateMutationError
from sads.core.settings import Settings
from sads.db.migrate import current_revision, head_revision, upgrade
from sads.db.models import Base, Event, Project, Task, TaskDependency, include_in_autogenerate
from tests.conftest import make_task


def test_migrations_match_models(engine: Engine) -> None:
    with engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"include_name": include_in_autogenerate})
        diff = compare_metadata(context, Base.metadata)
    assert diff == [], f"models and migrations drifted: {diff}"


def test_schema_at_head(engine: Engine, settings: Settings) -> None:
    assert current_revision(engine) == head_revision(settings.effective_database_url)


def test_migrations_are_reversible(engine: Engine, settings: Settings) -> None:
    url = settings.effective_database_url
    from alembic import command

    from sads.db.migrate import alembic_config

    command.downgrade(alembic_config(url), "base")
    assert current_revision(engine) is None
    upgrade(url)
    assert current_revision(engine) == head_revision(url)


def test_upgrade_preserves_existing_rows(settings: Settings) -> None:
    """Each migration must apply to a database that already holds data."""
    from sqlalchemy import create_engine

    url = settings.effective_database_url
    upgrade(url, "0001")
    raw = create_engine(url)
    with raw.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO projects (id, name, repo_path, default_branch, protected_branches,"
                " classification, budget, status, created_at, updated_at) VALUES"
                " ('p1','legacy','/r','main','[]','internal','{}','active','2026-01-01','2026-01-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO tasks (id, project_id, role, title, spec, acceptance_criteria, kind,"
                " priority, state, attempt, max_attempts, timeout_s, required_capabilities,"
                " required_gates, version, created_at, updated_at) VALUES ('t1','p1','backend',"
                " 'old','','[]','code',100,'pending',0,3,3600,'[]','[]',1,'2026-01-01','2026-01-01')"
            )
        )
    raw.dispose()
    upgrade(url)
    raw = create_engine(url)
    with raw.connect() as conn:
        assert conn.execute(text("SELECT config, config_sha FROM projects")).one() == ("{}", "")
        assert conn.execute(text("SELECT last_error, handoff FROM tasks")).one() == ("", "")
    raw.dispose()


def test_sqlite_pragmas(engine: Engine) -> None:
    with engine.connect() as conn:
        assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"
        assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_foreign_keys_enforced(session: Session) -> None:
    session.add(Task(project_id="does-not-exist", role="backend", title="x"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_self_dependency_rejected(session: Session, project: Project) -> None:
    task = make_task(session, project)
    session.add(TaskDependency(task_id=task.id, depends_on_id=task.id))
    with pytest.raises(IntegrityError):
        session.flush()


def test_datetimes_are_utc_aware(session: Session) -> None:
    session.add(Event(topic="t", payload={}))
    session.commit()
    session.expire_all()
    row = session.query(Event).one()
    assert row.ts.tzinfo is not None
    assert row.ts.utcoffset() == UTC.utcoffset(None)


def test_naive_datetime_rejected(session: Session) -> None:
    session.add(Event(topic="t", payload={}, ts=datetime(2026, 1, 1)))
    with pytest.raises(StatementError):
        session.flush()


def test_task_defaults(session: Session, project: Project) -> None:
    task = make_task(session, project)
    assert task.state is TaskState.PENDING
    assert task.attempt == 0
    assert task.version == 1


def test_direct_state_mutation_is_refused(session: Session, project: Project) -> None:
    task = make_task(session, project)
    with pytest.raises(DirectStateMutationError):
        task.state = TaskState.DONE


def test_enum_round_trip(session: Session, project: Project) -> None:
    task = make_task(session, project, state=TaskState.NEEDS_HUMAN)
    session.commit()
    session.expire_all()
    assert session.get(Task, task.id).state is TaskState.NEEDS_HUMAN  # type: ignore[union-attr]
