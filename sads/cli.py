"""Command-line entry point."""

from __future__ import annotations

import ipaddress
from typing import Annotated

import typer

from sads import __version__
from sads.core.settings import Settings

app = typer.Typer(help="SADS - Sarakata Agentic Development System", no_args_is_help=True)
db_app = typer.Typer(help="Database maintenance.", no_args_is_help=True)
token_app = typer.Typer(help="API token.", no_args_is_help=True)
app.add_typer(db_app, name="db")
app.add_typer(token_app, name="token")


def _register_work_commands() -> None:
    from sads.cli_work import (
        approval_app,
        audit_app,
        knowledge_app,
        metrics_command,
        mission_app,
        project_app,
        task_app,
    )

    app.add_typer(project_app, name="project")
    app.add_typer(mission_app, name="mission")
    app.add_typer(task_app, name="task")
    app.add_typer(approval_app, name="approval")
    app.add_typer(audit_app, name="audit")
    app.add_typer(knowledge_app, name="knowledge")
    app.command("metrics")(metrics_command)

    from sads.cli_agents import (
        plan_auto,
        provider_app,
        run_scheduler,
        scheduler_app,
        secret_app,
    )

    app.add_typer(provider_app, name="provider")
    app.add_typer(scheduler_app, name="scheduler")
    app.add_typer(secret_app, name="secret")
    mission_app.command("plan-auto")(plan_auto)
    app.command("run")(run_scheduler)

    from sads.cli_notify import notify_app

    app.add_typer(notify_app, name="notify")

    from sads.cli_queue import queue_app, roadmap_app

    app.add_typer(queue_app, name="queue")
    app.add_typer(roadmap_app, name="roadmap")

    from sads.cli_ops import backup_app

    app.add_typer(backup_app, name="backup")

    from sads.cli_desktop import (
        doctor_command,
        down_command,
        open_command,
        service_app,
        up_command,
    )

    app.add_typer(service_app, name="service")

    app.command("up")(up_command)
    app.command("down")(down_command)
    app.command("open")(open_command)
    app.command("doctor")(doctor_command)


_register_work_commands()


@app.callback()
def main() -> None:
    """SADS command group (keeps subcommands explicit even when only one exists)."""


@app.command()
def version() -> None:
    """Print the SADS version."""
    typer.echo(__version__)


@app.command()
def init() -> None:
    """Create SADS_HOME, apply database migrations and create the API token. Idempotent."""
    from sads.db.migrate import upgrade
    from sads.security.tokens import load_or_create_api_token

    settings = Settings()
    settings.ensure_dirs()
    upgrade(settings.effective_database_url)
    load_or_create_api_token(settings)
    _index_global_knowledge(settings)
    typer.echo(f"SADS home: {settings.home}")
    typer.echo(f"Database:  {settings.effective_database_url}")
    typer.echo("API token: ready (show it with 'sads token show')")


def _index_global_knowledge(settings: Settings) -> None:
    from sads.db.session import create_db_engine, create_session_factory, write_session
    from sads.knowledge.store import index_global

    engine = create_db_engine(settings.effective_database_url)
    try:
        with write_session(create_session_factory(engine)) as session:
            index_global(session)
            session.commit()
    finally:
        engine.dispose()


@db_app.command("upgrade")
def db_upgrade() -> None:
    """Apply pending database migrations."""
    from sads.db.migrate import upgrade

    settings = Settings()
    settings.ensure_dirs()
    upgrade(settings.effective_database_url)
    typer.echo("database is up to date")


@token_app.command("show")
def token_show() -> None:
    """Print the API bearer token (for the dashboard or API clients)."""
    from sads.security.tokens import load_or_create_api_token

    typer.echo(load_or_create_api_token(Settings()))


@app.command()
def health() -> None:
    """Check the local installation without starting the server."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import SQLAlchemyError

    from sads.db.migrate import current_revision, head_revision
    from sads.db.session import create_db_engine

    settings = Settings()
    url = settings.effective_database_url
    typer.echo(f"home:   {settings.home}")
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite" and parsed.database:
        from pathlib import Path

        if not Path(parsed.database).is_file():
            typer.echo("not initialised: run 'sads init'", err=True)
            raise typer.Exit(code=1)
    engine = create_db_engine(url)
    try:
        current, head = current_revision(engine), head_revision(url)
    except SQLAlchemyError as exc:
        typer.echo(f"database unreachable: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    finally:
        engine.dispose()
    typer.echo(f"schema: {current} (head {head})")
    if current != head:
        typer.echo("schema is not up to date: run 'sads db upgrade'", err=True)
        raise typer.Exit(code=1)
    typer.echo("ok")


@app.command()
def serve(
    host: Annotated[str | None, typer.Option(help="Bind address (default from settings).")] = None,
    port: Annotated[int | None, typer.Option(help="Port (default from settings).")] = None,
    allow_remote: Annotated[
        bool, typer.Option(help="Allow binding to a non-loopback address.")
    ] = False,
) -> None:
    """Run the API server."""
    import uvicorn

    from sads.api.app import create_app
    from sads.core.logging import configure_logging

    settings = Settings()
    bind_host = host or settings.api_host
    if not allow_remote and not _is_loopback(bind_host):
        typer.echo(f"refusing to bind to {bind_host}: use --allow-remote if intended", err=True)
        raise typer.Exit(code=2)
    configure_logging(settings)
    uvicorn.run(create_app(settings), host=bind_host, port=port or settings.api_port)


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


if __name__ == "__main__":
    app()
