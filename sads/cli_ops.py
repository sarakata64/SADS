"""``sads backup``: back up, verify and restore SADS_HOME."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from sads.core.settings import Settings
from sads.ops.backup import BackupError, create_backup, restore_backup, verify_backup

backup_app = typer.Typer(help="Back up and restore SADS data.", no_args_is_help=True)


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(code=1)


@backup_app.command("create")
def backup_create(
    output: Annotated[
        Path | None, typer.Option(help="Zip file to write (default: SADS_HOME/backups/).")
    ] = None,
) -> None:
    """Write a consistent backup; safe while the API and the scheduler run."""
    try:
        report = create_backup(Settings(), output)
    except BackupError as exc:
        raise _fail(exc) from exc
    typer.echo(f"wrote {report.path} ({report.files} files, {report.size} bytes)")
    typer.echo(f"schema revision: {report.revision}")
    typer.echo("not included: the API token, worktrees, locks and older backups")


@backup_app.command("verify")
def backup_verify(path: Path) -> None:
    """Check a backup's manifest and file hashes without restoring it."""
    try:
        manifest = verify_backup(path)
    except BackupError as exc:
        raise _fail(exc) from exc
    typer.echo(
        f"ok: {len(manifest['files'])} files, SADS {manifest['sads_version']}, "
        f"schema {manifest['revision']}, taken {manifest['created_at']}"
    )


@backup_app.command("restore")
def backup_restore(
    path: Path,
    force: Annotated[
        bool, typer.Option(help="Move existing data to backups/pre-restore-<time>/ first.")
    ] = False,
) -> None:
    """Restore a backup into SADS_HOME. Stop 'sads serve' and 'sads run' first."""
    try:
        report = restore_backup(Settings(), path, force=force)
    except BackupError as exc:
        raise _fail(exc) from exc
    typer.echo(f"restored {report.files} files into {report.home}")
    if report.moved_aside:
        typer.echo(f"previous data kept in {report.moved_aside}")
    typer.echo(f"schema {report.revision_before} -> {report.revision_after}")
    if report.paths_rewritten:
        typer.echo(f"{report.paths_rewritten} stored paths now point to this SADS_HOME")
    typer.echo(
        f"audit chain: {'ok' if report.audit_ok else 'BROKEN'} ({report.audit_checked} events)"
    )
    for warning in report.warnings:
        typer.echo(f"warning: {warning}", err=True)
    typer.echo("a new API token is created on first use: 'sads token show'")
    if not report.audit_ok:
        raise typer.Exit(code=2)
