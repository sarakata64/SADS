"""Everyday commands: ``sads up``, ``sads open`` and ``sads doctor``.

``sads up`` starts what is not already running (the API with the dashboard, and the
scheduler) as child processes, waits for the API, then opens the dashboard already
signed in. Ctrl+C stops the children it started, and only those.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, TextIO

import typer

from sads.core.settings import Settings
from sads.ops.doctor import Finding

if TYPE_CHECKING:
    import psutil

STOP_GRACE_S = 30.0  # the scheduler finishes its current step before it exits


def _api_alive(base_url: str) -> bool:
    import httpx

    try:
        return httpx.get(f"{base_url}/livez", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def _open_dashboard(settings: Settings, base_url: str, *, browser: bool) -> None:
    from sads.security.login_codes import CODE_TTL_S, create_login_code, login_url

    url = login_url(base_url, create_login_code(settings))
    opened = browser and webbrowser.open(url)
    if opened:
        typer.echo(f"dashboard opened in your browser ({base_url})")
    else:
        typer.echo(f"open this link within {CODE_TTL_S} s to sign in (it works once):")
        typer.echo(url)


def open_command(
    print_only: Annotated[
        bool, typer.Option("--print", help="Print the sign-in link instead of opening it.")
    ] = False,
) -> None:
    """Open the dashboard already signed in (a one-time link valid 60 s)."""
    from sads.ops.doctor import api_base_url

    settings = Settings()
    base = api_base_url(settings)
    if not _api_alive(base):
        typer.echo(f"the API is not answering on {base}: start it with 'sads up'", err=True)
        raise typer.Exit(code=1)
    _open_dashboard(settings, base, browser=not print_only)


def _scheduler_running(settings: Settings) -> bool:
    from sads.db.session import create_db_engine, create_session_factory
    from sads.monitoring.metrics import scheduler_status

    engine = create_db_engine(settings.effective_database_url)
    try:
        with create_session_factory(engine)() as s:
            return scheduler_status(s).ok
    except Exception:  # database not initialised: nothing is running on it
        return False
    finally:
        engine.dispose()


def up_command(
    browser: Annotated[bool, typer.Option(help="Open the dashboard when ready.")] = True,
    port: Annotated[int | None, typer.Option(help="API port (default from settings).")] = None,
    max_concurrency: Annotated[
        int | None,
        typer.Option(min=1, max=64, help="Tasks run at once (default: SADS_MAX_CONCURRENCY)."),
    ] = None,
    scheduler: Annotated[
        bool, typer.Option(help="Also run the scheduler (agents, gates, review).")
    ] = True,
    log_file: Annotated[
        Path | None,
        typer.Option(help="Write all output to this file (for running without a console)."),
    ] = None,
) -> None:
    """Start the API, the dashboard and the scheduler, then open the dashboard. Ctrl+C stops."""
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        log = log_file.open("a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log  # also covers pythonw, which has no console at all
        _up(browser, port, max_concurrency, scheduler, output=log)
    else:
        _up(browser, port, max_concurrency, scheduler, output=None)


def _up(
    browser: bool,
    port: int | None,
    max_concurrency: int | None,
    scheduler: bool,
    *,
    output: TextIO | None,
) -> None:
    from sads.cli import init
    from sads.ops.doctor import api_base_url

    settings = Settings()
    init()  # idempotent: database, token, shared knowledge
    base = api_base_url(settings, port)
    entry = [sys.executable, "-m", "sads.cli"]
    children: list[tuple[str, subprocess.Popen[bytes]]] = []

    def start(name: str, argv: list[str]) -> None:
        stderr = subprocess.STDOUT if output is not None else None
        children.append((name, subprocess.Popen(argv, stdout=output, stderr=stderr)))

    if _api_alive(base):
        typer.echo(f"API already running on {base}: using it")
    else:
        start("api", [*entry, "serve", *(["--port", str(port)] if port else [])])
    if not scheduler:
        typer.echo("scheduler not started (--no-scheduler)")
    elif _scheduler_running(settings):
        typer.echo("a scheduler is already running: using it")
    else:
        concurrency = ["--max-concurrency", str(max_concurrency)] if max_concurrency else []
        start("scheduler", [*entry, "run", *concurrency])
    if children:
        _write_pid_file(settings)

    try:
        deadline = time.monotonic() + 180
        while not _api_alive(base):
            for name, proc in children:
                if proc.poll() is not None:
                    typer.echo(f"{name} exited with code {proc.returncode}", err=True)
                    raise typer.Exit(code=1)
            if time.monotonic() > deadline:
                typer.echo(f"the API did not answer on {base} within 180 s", err=True)
                raise typer.Exit(code=1)
            time.sleep(0.5)
        typer.echo(f"SADS is up: {base}")
        _open_dashboard(settings, base, browser=browser)
        if not children:
            return
        typer.echo("Ctrl+C stops what this command started")
        while True:
            for name, proc in children:
                if proc.poll() is not None:
                    typer.echo(f"{name} exited with code {proc.returncode}", err=True)
                    raise typer.Exit(code=proc.returncode or 1)
            time.sleep(1)
    except KeyboardInterrupt:
        typer.echo("stopping...")
    finally:
        _stop(children)
        if children:
            _remove_pid_file(settings)


PID_FILE = "up.pid"


def _write_pid_file(settings: Settings) -> None:
    import psutil

    me = psutil.Process()
    (settings.home / PID_FILE).write_text(f"{me.pid} {me.create_time()}", encoding="utf-8")


def _remove_pid_file(settings: Settings) -> None:
    with contextlib.suppress(OSError):
        (settings.home / PID_FILE).unlink()


def _running_up(settings: Settings) -> psutil.Process | None:
    """The 'sads up' process recorded in SADS_HOME, if it is still that same process."""
    import psutil

    try:
        pid_text, created = (settings.home / PID_FILE).read_text(encoding="utf-8").split()
        proc = psutil.Process(int(pid_text))
        same = abs(proc.create_time() - float(created)) < 1.0  # not a reused pid
    except (OSError, ValueError, psutil.Error):
        return None
    return proc if same else None


def down_command() -> None:
    """Stop the services that 'sads up' started (for example at logon by 'sads service')."""
    import psutil

    settings = Settings()
    proc = _running_up(settings)
    if proc is None:
        _remove_pid_file(settings)
        typer.echo("no 'sads up' is running on this SADS_HOME")
        return
    tree = [proc, *proc.children(recursive=True)]
    for p in tree:
        with contextlib.suppress(psutil.NoSuchProcess):
            p.terminate()
    _gone, alive = psutil.wait_procs(tree, timeout=STOP_GRACE_S)
    for p in alive:
        with contextlib.suppress(psutil.NoSuchProcess):
            p.kill()
    _remove_pid_file(settings)
    typer.echo(f"stopped 'sads up' (pid {proc.pid}) and {len(tree) - 1} child processes")
    typer.echo("interrupted tasks resume when the scheduler starts again")


def _stop(children: list[tuple[str, subprocess.Popen[bytes]]]) -> None:
    """Stop the children this command started, and their own children, nothing else.

    Ctrl+C in a console reaches the whole process group, so the children usually stop
    on their own; this waits for them, then terminates and finally kills stragglers."""
    import psutil

    procs: list[psutil.Process] = []
    for _name, popen in children:
        with contextlib.suppress(psutil.NoSuchProcess):
            parent = psutil.Process(popen.pid)
            procs.extend([parent, *parent.children(recursive=True)])
    if not procs:
        return
    _gone, alive = psutil.wait_procs(procs, timeout=STOP_GRACE_S)
    for p in alive:
        with contextlib.suppress(psutil.NoSuchProcess):
            p.terminate()
    _gone, alive = psutil.wait_procs(alive, timeout=10)
    for p in alive:
        with contextlib.suppress(psutil.NoSuchProcess):
            p.kill()
    for _name, popen in children:
        with contextlib.suppress(subprocess.TimeoutExpired):
            popen.wait(timeout=10)


_MARK = {"ok": "ok  ", "info": "info", "warn": "WARN", "fail": "FAIL"}


def doctor_command() -> None:
    """Find what stops SADS from making progress, and say what to do. Changes nothing."""
    from sqlalchemy.exc import SQLAlchemyError

    from sads.db.migrate import current_revision, head_revision
    from sads.db.session import create_db_engine, create_session_factory
    from sads.ops.doctor import (
        Level,
        check_installation,
        check_providers,
        check_services,
        check_work,
    )

    settings = Settings()
    findings: list[Finding] = list(check_installation(settings))
    if not _database_exists(settings):
        findings.append(Finding("database", Level.FAIL, "not initialised", "sads init"))
        _report(findings)
        return
    engine = create_db_engine(settings.effective_database_url)
    try:
        current, head = current_revision(engine), head_revision(settings.effective_database_url)
        if current is None:
            findings.append(Finding("database", Level.FAIL, "not initialised", "sads init"))
        elif current != head:
            findings.append(
                Finding(
                    "database", Level.FAIL, f"schema {current}, expected {head}", "sads db upgrade"
                )
            )
        else:
            findings.append(Finding("database", Level.OK, f"schema {current}"))
            with create_session_factory(engine)() as s:
                findings += check_providers(settings, s)
                findings += check_services(settings, s, api_alive=_api_alive)
                findings += check_work(s)
    except SQLAlchemyError as exc:
        findings.append(Finding("database", Level.FAIL, f"unreachable: {exc}", "sads init"))
    finally:
        engine.dispose()

    _report(findings)


def _database_exists(settings: Settings) -> bool:
    """False for a SQLite file that does not exist yet (opening it would create it)."""
    from sqlalchemy.engine import make_url

    url = make_url(settings.effective_database_url)
    if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
        return Path(url.database).is_file()
    return True


def _report(findings: list[Finding]) -> None:
    from sads.ops.doctor import Level

    for f in findings:
        typer.echo(f"{_MARK[f.level]}  {f.area:<20} {f.message}")
        if f.hint and f.level != Level.OK:
            typer.echo(f"{'':<26}-> {f.hint}")
    failures = sum(f.level == Level.FAIL for f in findings)
    warnings = sum(f.level == Level.WARN for f in findings)
    typer.echo(f"\n{failures} problems, {warnings} warnings")
    if failures:
        raise typer.Exit(code=1)


service_app = typer.Typer(
    help="Start SADS automatically when you log on (no administrator rights needed).",
    no_args_is_help=True,
)


@service_app.command("install")
def service_install() -> None:
    """Run 'sads up' (without opening the browser) at each logon."""
    from sads.core.errors import SADSError
    from sads.ops.service import install

    try:
        typer.echo(install(Settings()))
    except SADSError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo("open the dashboard any time with: sads open")


@service_app.command("uninstall")
def service_uninstall() -> None:
    """Remove the automatic start. Running services keep running: 'sads down' stops them."""
    from sads.core.errors import SADSError
    from sads.ops.service import uninstall

    try:
        typer.echo(uninstall(Settings()))
    except SADSError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@service_app.command("status")
def service_status() -> None:
    """Show whether the automatic start is installed, and whether 'sads up' is running."""
    from sads.ops.service import status

    settings = Settings()
    typer.echo(f"automatic start: {status(settings).detail}")
    running = _running_up(settings)
    typer.echo(
        f"sads up:         {'running (pid ' + str(running.pid) + ')' if running else 'not running'}"
    )
