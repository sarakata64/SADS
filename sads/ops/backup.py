"""Backup and restore of ``SADS_HOME``.

A backup is one zip file:

* ``sads.db``: a consistent copy made with SQLite's online backup API, so it can be
  taken while the API and the scheduler are writing;
* ``config/`` (``providers.yaml``), ``logs/``, ``runs/`` (per-run policies and hook
  audit logs) and ``transcripts/``: the evidence the database points to;
* ``manifest.json``: format version, SADS version, schema revision, the original
  ``SADS_HOME``, and a SHA-256 for every file.

Never included: the API token (a credential: a restored installation creates a new
one), ``worktrees/`` (transient: SADS recreates them), ``locks/`` and ``backups/``.

Restore checks the archive before touching anything:
* the manifest and every file hash;
* no member that escapes the target directory;
* the schema is not newer than this SADS;
* no scheduler is running;
* the database passes ``PRAGMA integrity_check``.

Existing data is never deleted. With ``force`` it is moved aside to
``backups/pre-restore-<time>/``. The restored database is then migrated to the
current schema, paths under the old ``SADS_HOME`` are rewritten to the new one, and
the audit chain is verified.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from sads import __version__
from sads.core.errors import SADSError
from sads.core.settings import Settings

FORMAT_VERSION = 1
MANIFEST = "manifest.json"
DB_NAME = "sads.db"
INCLUDED_DIRS = ("config", "logs", "runs", "transcripts")
EXCLUDED_FILES = {("config", "api_token")}
PATH_COLUMNS = (
    ("runs", "transcript_path"),
    ("gate_results", "log_path"),
    ("tasks", "worktree_path"),
)
SCHEDULER_ACTIVE_S = 60


class BackupError(SADSError):
    pass


@dataclass
class BackupReport:
    path: Path
    files: int
    size: int
    revision: str | None


@dataclass
class RestoreReport:
    home: Path
    files: int
    revision_before: str | None
    revision_after: str | None
    moved_aside: Path | None
    paths_rewritten: int
    audit_ok: bool
    audit_checked: int
    warnings: list[str] = field(default_factory=list)


def _sqlite_path(settings: Settings) -> Path:
    url = settings.effective_database_url
    if not url.startswith("sqlite:///"):
        raise BackupError("backup and restore support the built-in SQLite database only")
    return Path(url.removeprefix("sqlite:///"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _revision(db: Path) -> str | None:
    with closing(sqlite3.connect(db)) as con:
        try:
            row = con.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.OperationalError:
            return None
    return str(row[0]) if row else None


def create_backup(settings: Settings, output: Path | None = None) -> BackupReport:
    source = _sqlite_path(settings)
    if not source.is_file():
        raise BackupError(f"no database at {source}; nothing to back up")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = output or settings.backups_dir / f"sads-backup-{stamp}.zip"
    if target.exists():
        raise BackupError(f"{target} already exists")
    target.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="sads-backup-") as tmp:
        snapshot = Path(tmp) / DB_NAME
        src = sqlite3.connect(source)
        dst = sqlite3.connect(snapshot)
        try:
            src.backup(dst)  # consistent even while other processes write (WAL)
        finally:
            dst.close()
            src.close()

        members: list[tuple[str, Path]] = [(DB_NAME, snapshot)]
        for name in INCLUDED_DIRS:
            root = settings.home / name
            if not root.is_dir():
                continue
            for file in sorted(p for p in root.rglob("*") if p.is_file()):
                rel = file.relative_to(settings.home)
                if tuple(rel.parts) in EXCLUDED_FILES or file.is_symlink():
                    continue
                members.append((rel.as_posix(), file))

        manifest: dict[str, Any] = {
            "format": FORMAT_VERSION,
            "sads_version": __version__,
            "created_at": datetime.now(UTC).isoformat(),
            "revision": _revision(snapshot),
            "home": str(settings.home),
            "files": {},
        }
        partial = target.with_name(target.name + ".partial")
        try:
            with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for arcname, file in members:
                    manifest["files"][arcname] = _sha256(file)
                    archive.write(file, arcname)
                archive.writestr(MANIFEST, json.dumps(manifest, indent=2))
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
    return BackupReport(target, len(members), target.stat().st_size, manifest["revision"])


def read_manifest(archive: zipfile.ZipFile) -> dict[str, Any]:
    try:
        manifest: dict[str, Any] = json.loads(archive.read(MANIFEST))
    except (KeyError, json.JSONDecodeError) as exc:
        raise BackupError("not a SADS backup: missing or invalid manifest") from exc
    if manifest.get("format") != FORMAT_VERSION:
        raise BackupError(f"unsupported backup format {manifest.get('format')!r}")
    files = manifest.get("files")
    if not isinstance(files, dict) or DB_NAME not in files:
        raise BackupError("the backup has no database")
    return manifest


def _safe_member(name: str) -> PurePosixPath:
    rel = PurePosixPath(name)
    if (
        rel.is_absolute()
        or ".." in rel.parts
        or not rel.parts
        or ":" in rel.parts[0]
        or "\\" in name
        or (rel.parts[0] != DB_NAME and rel.parts[0] not in INCLUDED_DIRS)
        or tuple(rel.parts) in EXCLUDED_FILES
    ):
        raise BackupError(f"refusing unsafe member {name!r}")
    return rel


def verify_backup(path: Path) -> dict[str, Any]:
    """Check the manifest, every member's name and every hash. Returns the manifest."""
    if not zipfile.is_zipfile(path):
        raise BackupError(f"{path} is not a zip archive")
    with zipfile.ZipFile(path) as archive:
        manifest = read_manifest(archive)
        names = {i.filename for i in archive.infolist() if not i.is_dir()} - {MANIFEST}
        listed = set(manifest["files"])
        if names != listed:
            extra, missing = sorted(names - listed), sorted(listed - names)
            raise BackupError(
                f"archive does not match its manifest (extra {extra}, missing {missing})"
            )
        for name in sorted(names):
            _safe_member(name)
            digest = hashlib.sha256()
            with archive.open(name) as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    digest.update(chunk)
            if digest.hexdigest() != manifest["files"][name]:
                raise BackupError(f"{name} does not match its recorded hash; backup is corrupt")
    return manifest


def _scheduler_running(db: Path) -> bool:
    if not db.is_file():
        return False
    with closing(sqlite3.connect(db)) as con:
        try:
            row = con.execute("SELECT max(seen_at) FROM scheduler_heartbeats").fetchone()
        except sqlite3.OperationalError:
            return False
    if not row or not row[0]:
        return False
    seen = datetime.fromisoformat(str(row[0]))
    if seen.tzinfo is None:
        seen = seen.replace(tzinfo=UTC)
    return (datetime.now(UTC) - seen).total_seconds() < SCHEDULER_ACTIVE_S


def restore_backup(settings: Settings, path: Path, *, force: bool = False) -> RestoreReport:
    from sads.db.migrate import head_revision, upgrade

    manifest = verify_backup(path)
    db = _sqlite_path(settings)
    code_head = head_revision(settings.effective_database_url)
    known = _known_revisions(settings)
    if manifest.get("revision") and manifest["revision"] not in known:
        raise BackupError(
            f"the backup's schema {manifest['revision']} is newer than this SADS "
            f"(head {code_head}); upgrade SADS first"
        )
    if _scheduler_running(db):
        raise BackupError("a scheduler is running on this SADS_HOME; stop it before restoring")
    present = [p for p in (db, *(settings.home / d for d in INCLUDED_DIRS)) if p.exists()]
    has_data = db.exists() or any(
        f for d in INCLUDED_DIRS for f in (settings.home / d).rglob("*") if f.is_file()
    )
    if has_data and not force:
        raise BackupError(
            f"{settings.home} already holds SADS data; use --force to move it aside first"
        )

    moved: Path | None = None
    if present:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        moved = settings.backups_dir / f"pre-restore-{stamp}"
        moved.mkdir(parents=True)
        # The database goes first: if a process still has it open (Windows refuses to
        # move an open file), nothing has been touched yet.
        if db.exists():
            try:
                db.replace(moved / db.name)
            except OSError as exc:
                moved.rmdir()
                raise BackupError(
                    f"the database is in use ({exc.strerror}); stop 'sads serve' and "
                    "'sads run' before restoring"
                ) from exc
        for suffix in ("-wal", "-shm"):
            side = db.with_name(db.name + suffix)
            if side.exists():
                shutil.move(str(side), str(moved / side.name))
        for item in present:
            if item != db:
                shutil.move(str(item), str(moved / item.name))

    settings.ensure_dirs()
    with zipfile.ZipFile(path) as archive:
        for name in manifest["files"]:
            rel = _safe_member(name)
            target = (db if name == DB_NAME else settings.home.joinpath(*rel.parts)).resolve()
            if name != DB_NAME and not target.is_relative_to(settings.home):
                raise BackupError(f"refusing unsafe member {name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)

    with closing(sqlite3.connect(db)) as con:
        check = con.execute("PRAGMA integrity_check").fetchone()
    if not check or check[0] != "ok":
        raise BackupError(f"restored database failed its integrity check: {check}")

    rewritten = _rewrite_home(db, str(manifest.get("home") or ""), str(settings.home))
    before = manifest.get("revision")
    upgrade(settings.effective_database_url)
    after = _revision(db)

    from sads.db.session import create_db_engine, create_session_factory
    from sads.security.audit import verify_chain

    engine = create_db_engine(settings.effective_database_url)
    try:
        with create_session_factory(engine)() as session:
            chain = verify_chain(session)
    finally:
        engine.dispose()
    warnings = []
    if not chain.ok:
        warnings.append(f"audit chain broken at seq {chain.first_broken_seq}: {chain.detail}")
    return RestoreReport(
        settings.home,
        len(manifest["files"]),
        before,
        after,
        moved,
        rewritten,
        chain.ok,
        chain.checked,
        warnings,
    )


def _known_revisions(settings: Settings) -> set[str]:
    from alembic.script import ScriptDirectory

    from sads.db.migrate import alembic_config

    script = ScriptDirectory.from_config(alembic_config(settings.effective_database_url))
    return {rev.revision for rev in script.walk_revisions()}


def _rewrite_home(db: Path, old: str, new: str) -> int:
    """Point stored paths under the backup's SADS_HOME at the restored one."""
    if not old or old == new:
        return 0
    changed = 0
    with closing(sqlite3.connect(db)) as con:
        for table, column in PATH_COLUMNS:
            # Static statement per (table, column) pair from the constant above.
            sql = (
                f"UPDATE {table} SET {column} = ? || substr({column}, ?) "  # noqa: S608
                f"WHERE substr({column}, 1, ?) = ?"
            )
            cur = con.execute(sql, (new, len(old) + 1, len(old), old))
            changed += cur.rowcount
        con.commit()
    return changed
