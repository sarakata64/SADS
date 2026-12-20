"""Backup and restore of SADS_HOME, on real SQLite databases and real zip files."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.cli import app
from sads.core.enums import AuditDecision, GateStatus, RunOutcome
from sads.core.settings import Settings
from sads.db.models import AuditEvent, GateResult, Project, Run, SchedulerHeartbeat
from sads.db.session import create_db_engine, create_session_factory, write_session
from sads.db.types import utcnow
from sads.ops.backup import BackupError, create_backup, restore_backup, verify_backup
from sads.security.audit import append_audit, verify_chain
from sads.security.tokens import load_or_create_api_token
from tests.conftest import make_task


def populate(settings: Settings, sf: sessionmaker[Session], session: Session) -> dict[str, str]:
    project = Project(name="demo", repo_path="/repos/demo")
    session.add(project)
    session.commit()
    task = make_task(session, project)
    transcript = settings.transcripts_dir / "r1.jsonl"
    transcript.write_text('{"type": "task"}\n', encoding="utf-8")
    gate_log = settings.logs_dir / "gates" / "g1.log"
    gate_log.parent.mkdir(parents=True, exist_ok=True)
    gate_log.write_text("unit ok\n", encoding="utf-8")
    (settings.home / "runs" / "r1").mkdir(parents=True)
    (settings.home / "runs" / "r1" / "audit.jsonl").write_text("{}\n", encoding="utf-8")
    (settings.config_dir / "providers.yaml").write_text("providers: {}\n", encoding="utf-8")
    (settings.worktrees_dir / "demo" / "wt").mkdir(parents=True)
    (settings.worktrees_dir / "demo" / "wt" / "file.py").write_text("x\n", encoding="utf-8")
    run = Run(
        task_id=task.id,
        provider_id="p",
        model="m",
        runtime="sads_agent",
        outcome=RunOutcome.SUCCEEDED,
        transcript_path=str(transcript),
    )
    session.add(run)
    session.add(
        GateResult(
            task_id=task.id,
            gate="unit",
            command="python -m unittest",
            status=GateStatus.PASSED,
            commit_sha="a" * 40,
            log_path=str(gate_log),
        )
    )
    session.commit()
    with write_session(sf) as s:
        for i in range(5):
            append_audit(s, actor="user:owner", action=f"act{i}", decision=AuditDecision.ALLOW)
        s.commit()
    load_or_create_api_token(settings)
    return {"project": project.id, "task": task.id, "run": run.id}


def other_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    home = tmp_path / "restored-home"
    monkeypatch.setenv("SADS_HOME", str(home))
    return Settings()


def test_round_trip_into_another_home(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ids = populate(settings, session_factory, session)
    report = create_backup(settings)
    assert report.path.parent == settings.backups_dir and report.revision

    with zipfile.ZipFile(report.path) as archive:
        names = set(archive.namelist())
    assert {
        "sads.db",
        "manifest.json",
        "config/providers.yaml",
        "transcripts/r1.jsonl",
        "logs/gates/g1.log",
        "runs/r1/audit.jsonl",
    } <= names
    assert "config/api_token" not in names  # a credential never goes into a backup
    assert not any(n.startswith(("worktrees/", "backups/", "locks/")) for n in names)

    target = other_home(tmp_path, monkeypatch)
    restored = restore_backup(target, report.path)
    assert restored.audit_ok and restored.audit_checked == 5
    assert restored.moved_aside is None
    assert restored.revision_after == report.revision
    assert restored.paths_rewritten == 2  # the transcript and the gate log

    engine = create_db_engine(target.effective_database_url)
    try:
        with create_session_factory(engine)() as s:
            assert s.get_one(Project, ids["project"]).repo_path == "/repos/demo"
            run = s.get_one(Run, ids["run"])
            path = Path(run.transcript_path or "")
            assert path.is_relative_to(target.home) and path.read_text(encoding="utf-8")
            log = Path(s.scalars(select(GateResult)).one().log_path or "")
            assert log.is_relative_to(target.home) and log.is_file()
            assert verify_chain(s).ok
    finally:
        engine.dispose()
    assert (target.config_dir / "providers.yaml").is_file()
    assert not (target.config_dir / "api_token").exists()
    assert load_or_create_api_token(target) != load_or_create_api_token(settings)


def test_backup_is_consistent_while_another_process_writes(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    populate(settings, session_factory, session)
    stop = threading.Event()

    def writer() -> None:
        while not stop.is_set():
            with write_session(session_factory) as s:
                append_audit(s, actor="sads:test", action="tick", decision=AuditDecision.ALLOW)
                s.commit()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        backups = [create_backup(settings, tmp_path / f"b{i}.zip") for i in range(3)]
    finally:
        stop.set()
        thread.join()
    for i, backup in enumerate(backups):
        monkeypatch.setenv("SADS_HOME", str(tmp_path / f"home{i}"))
        report = restore_backup(Settings(), backup.path)
        assert report.audit_ok, report.warnings  # a snapshot never cuts the chain


def test_tampered_or_unsafe_archives_are_refused(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    populate(settings, session_factory, session)
    good = create_backup(settings, tmp_path / "good.zip").path
    with zipfile.ZipFile(good) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        contents = {n: archive.read(n) for n in archive.namelist()}

    def rebuild(name: str, files: dict[str, bytes], listed: dict[str, str]) -> Path:
        path = tmp_path / name
        with zipfile.ZipFile(path, "w") as archive:
            for member, data in files.items():
                if member != "manifest.json":
                    archive.writestr(member, data)
            archive.writestr("manifest.json", json.dumps({**manifest, "files": listed}))
        return path

    corrupt = dict(contents, **{"transcripts/r1.jsonl": b"changed"})
    with pytest.raises(BackupError, match="does not match its recorded hash"):
        verify_backup(rebuild("corrupt.zip", corrupt, manifest["files"]))

    extra = dict(contents, **{"config/extra.yaml": b"x"})
    with pytest.raises(BackupError, match="does not match its manifest"):
        verify_backup(rebuild("extra.zip", extra, manifest["files"]))

    for evil in ("../escape.txt", "config/../../escape.txt", "C:/escape.txt", "worktrees/x"):
        files = dict(contents, **{evil: b"x"})
        listed = dict(manifest["files"], **{evil: "0" * 64})
        with pytest.raises(BackupError, match="unsafe member"):
            verify_backup(rebuild("evil.zip", files, listed))

    newer = tmp_path / "newer.zip"
    with zipfile.ZipFile(newer, "w") as archive:
        for member, data in contents.items():
            if member != "manifest.json":
                archive.writestr(member, data)
        archive.writestr("manifest.json", json.dumps({**manifest, "revision": "9999_future"}))
    target = other_home(tmp_path, monkeypatch)
    with pytest.raises(BackupError, match="newer than this SADS"):
        restore_backup(target, newer)
    assert not (tmp_path / "escape.txt").exists()
    assert not target.home.exists() or not any(target.home.rglob("*.db"))

    with pytest.raises(BackupError, match="not a zip"):
        verify_backup(Path(__file__))


def test_existing_data_is_moved_aside_never_deleted(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
    engine: Engine,
) -> None:
    populate(settings, session_factory, session)
    backup = create_backup(settings, tmp_path / "b.zip").path
    with write_session(session_factory) as s:
        append_audit(s, actor="user:owner", action="after-backup", decision=AuditDecision.ALLOW)
        s.commit()
    session.close()
    engine.dispose()  # the API and the scheduler are stopped

    with pytest.raises(BackupError, match="already holds SADS data"):
        restore_backup(settings, backup)

    report = restore_backup(settings, backup, force=True)
    aside = report.moved_aside
    assert aside is not None and (aside / "sads.db").is_file()
    assert (aside / "transcripts" / "r1.jsonl").is_file()
    eng = create_db_engine(settings.effective_database_url)
    try:
        with create_session_factory(eng)() as s:
            actions = list(s.scalars(select(AuditEvent.action)))
    finally:
        eng.dispose()
    assert "after-backup" not in actions and len(actions) == 5


def test_restore_refuses_while_a_scheduler_runs(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
) -> None:
    populate(settings, session_factory, session)
    backup = create_backup(settings, tmp_path / "b.zip").path
    session.add(
        SchedulerHeartbeat(
            worker_id="host|1|0|n",
            host="host",
            pid=1,
            started_at=utcnow() - timedelta(minutes=5),
            seen_at=utcnow(),
        )
    )
    session.commit()
    with pytest.raises(BackupError, match="a scheduler is running"):
        restore_backup(settings, backup, force=True)


def test_cli_round_trip(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    populate(settings, session_factory, session)
    runner = CliRunner()
    out = tmp_path / "cli.zip"
    created = runner.invoke(app, ["backup", "create", "--output", str(out)])
    assert created.exit_code == 0, created.output
    assert "not included: the API token" in created.output
    verified = runner.invoke(app, ["backup", "verify", str(out)])
    assert verified.exit_code == 0 and verified.output.startswith("ok:")

    monkeypatch.setenv("SADS_HOME", str(tmp_path / "cli-home"))
    restored = runner.invoke(app, ["backup", "restore", str(out)])
    assert restored.exit_code == 0, restored.output
    assert "audit chain: ok (5 events)" in restored.output

    again = runner.invoke(app, ["backup", "restore", str(out)])
    assert again.exit_code == 1 and "already holds SADS data" in again.output
    missing = runner.invoke(app, ["backup", "verify", str(tmp_path / "nope.zip")])
    assert missing.exit_code == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows refuses to move an open file")
def test_restore_refuses_a_database_still_open_and_touches_nothing(
    settings: Settings,
    session_factory: sessionmaker[Session],
    session: Session,
    tmp_path: Path,
) -> None:
    populate(settings, session_factory, session)
    backup = create_backup(settings, tmp_path / "b.zip").path
    holder = subprocess.Popen(  # another process keeps the database open, like 'sads serve'
        [
            sys.executable,
            "-c",
            "import sqlite3, sys, time; c = sqlite3.connect(sys.argv[1]); "
            "c.execute('select 1 from projects').fetchall(); print('open', flush=True); "
            "time.sleep(60)",
            str(settings.home / "sads.db"),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "open"
        with pytest.raises(BackupError, match="the database is in use"):
            restore_backup(settings, backup, force=True)
    finally:
        holder.kill()
        holder.wait()
    assert (settings.home / "sads.db").is_file()
    assert (settings.transcripts_dir / "r1.jsonl").is_file()
    assert not list(settings.backups_dir.glob("pre-restore-*"))
