"""CLI commands for providers, secrets, automatic planning and the agent scheduler."""

from __future__ import annotations

import asyncio
import contextlib
import signal
from typing import Annotated

import typer

from sads.core.errors import SADSError
from sads.core.settings import Settings

provider_app = typer.Typer(help="Configure and verify LLM providers.", no_args_is_help=True)
secret_app = typer.Typer(help="Secrets in the OS keychain (service 'sads').", no_args_is_help=True)
scheduler_app = typer.Typer(
    help="Pause, resume or size the scheduler (it keeps running; see 'sads run').",
    no_args_is_help=True,
)


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(code=1)


# --- providers -------------------------------------------------------------------------


@provider_app.command("list")
def provider_list() -> None:
    """List configured providers, their models, runtime and last verification."""
    from sqlalchemy import select

    from sads.db.models import ProviderVerification
    from sads.db.session import create_db_engine, create_session_factory
    from sads.providers.config import load_providers, providers_path

    settings = Settings()
    try:
        config = load_providers(settings.home)
    except SADSError as exc:
        raise _fail(exc) from exc
    if not config.providers:
        typer.echo(f"no providers configured ({providers_path(settings.home)})")
        typer.echo("start with 'sads provider init-claude' or copy configs/providers.example.yaml")
        return
    from sads.orchestrator.provider_pause import pauses

    verified: dict[tuple[str, str], bool] = {}
    paused: dict[str, dict[str, object]] = {}
    engine = create_db_engine(settings.effective_database_url)
    try:
        with create_session_factory(engine)() as s:
            for row in s.scalars(
                select(ProviderVerification).order_by(ProviderVerification.created_at)
            ):
                verified[(row.provider_id, row.model)] = row.ok
            paused = pauses(s, list(config.providers))
    except Exception:  # database not initialised yet: verification state is simply unknown
        verified, paused = {}, {}
    finally:
        engine.dispose()
    for pid, spec in config.providers.items():
        state = "enabled" if spec.enabled else "disabled"
        typer.echo(f"{pid}  [{spec.type}, {spec.data_location}, {state}]")
        if pid in paused:
            pause = paused[pid]
            typer.echo(f"  PAUSED: {pause['label']} until {pause['until']}")
            typer.echo(f"  resume it now with 'sads provider resume {pid}'")
        for model in spec.models:
            seen = verified.get((pid, model))
            status = "unverified" if seen is None else ("live-verified" if seen else "probe failed")
            caps = ",".join(sorted(c.value for c in spec.capabilities(model)))
            typer.echo(f"  {model:<28} runtime={spec.runtime_for(model):<12} {status:<14} {caps}")


@provider_app.command("set")
def provider_set(
    provider_id: str,
    enabled: Annotated[
        bool | None, typer.Option("--enable/--disable", help="Use the provider or not.")
    ] = None,
    budget: Annotated[
        float | None, typer.Option(min=0, help="Daily budget in USD (0 stops it for the day).")
    ] = None,
    no_budget: Annotated[bool, typer.Option(help="Remove the daily budget.")] = False,
    base_url: Annotated[str | None, typer.Option(help="The API address ('' removes it).")] = None,
    command: Annotated[str | None, typer.Option(help="The CLI to run ('' removes it).")] = None,
    timeout: Annotated[int | None, typer.Option(min=5, help="Timeout of one call, s.")] = None,
    key_ref: Annotated[
        str | None,
        typer.Option(help="Where the API key is: env://VAR or secret://name ('' removes it)."),
    ] = None,
    key: Annotated[
        bool, typer.Option("--key", help="Type the API key; it is kept in the OS keychain.")
    ] = False,
) -> None:
    """Change a provider's settings in providers.yaml (the previous file is kept as .bak)."""
    from typing import Any

    from sads.providers.config import (
        change_provider,
        forget_key,
        key_name,
        load_providers,
        store_key,
    )

    home = Settings().home
    changes: dict[str, Any] = {}
    if enabled is not None:
        changes["enabled"] = enabled
    if no_budget:
        changes["daily_budget_usd"] = None
    elif budget is not None:
        changes["daily_budget_usd"] = budget
    for name, value in (("base_url", base_url), ("command", command), ("timeout_s", timeout)):
        if value is not None:
            changes[name] = value
    if key and key_ref is not None:
        raise _fail(SADSError("use --key or --key-ref, not both"))
    if key_ref is not None:
        changes["api_key"] = key_ref
    if key:
        changes["api_key"] = f"secret://{key_name(provider_id)}"
    if not changes:
        raise _fail(SADSError("nothing to change: see sads provider set --help"))
    try:
        old = load_providers(home).providers.get(provider_id)
        change_provider(home, provider_id, changes, dry_run=True)
        if key:
            store_key(provider_id, typer.prompt("API key", hide_input=True))
        spec = change_provider(home, provider_id, changes).providers[provider_id]
    except SADSError as exc:
        raise _fail(exc) from exc
    if old is not None and "api_key" in changes and spec.api_key != old.api_key:
        forget_key(provider_id, old.api_key)
    shown = "none" if spec.daily_budget_usd is None else f"${spec.daily_budget_usd:.2f}"
    state = "enabled" if spec.enabled else "disabled"
    typer.echo(f"{provider_id}: {state}, daily budget {shown}, key {spec.api_key or 'none'}")
    typer.echo("a running scheduler picks this up on its next routing; no restart needed")


@provider_app.command("resume")
def provider_resume(provider_id: str) -> None:
    """End a provider's pause now (for example once its account is topped up)."""
    from sads.db.session import create_db_engine, create_session_factory, write_session
    from sads.orchestrator.provider_pause import resume_provider
    from sads.providers.config import load_providers

    settings = Settings()
    try:
        if provider_id not in load_providers(settings.home).providers:
            raise SADSError(f"no provider '{provider_id}' in providers.yaml")
    except SADSError as exc:
        raise _fail(exc) from exc
    engine = create_db_engine(settings.effective_database_url)
    try:
        with write_session(create_session_factory(engine)) as s:
            woken = resume_provider(s, provider_id, actor=settings.human_actor)
            s.commit()
    finally:
        engine.dispose()
    typer.echo(f"resumed {provider_id}; {woken} waiting tasks start again")


@provider_app.command("test")
def provider_test(
    provider_id: str,
    model: Annotated[str | None, typer.Option(help="Model to probe (default: all).")] = None,
) -> None:
    """Probe a provider for real (a few tokens) and record the result."""
    from sads.db.session import create_db_engine, create_session_factory, write_session
    from sads.orchestrator.dispatch import record_probe
    from sads.providers.config import load_providers
    from sads.providers.registry import ProviderRegistry

    settings = Settings()
    try:
        registry = ProviderRegistry(load_providers(settings.home))
        spec = registry.spec(provider_id)
    except SADSError as exc:
        raise _fail(exc) from exc
    models = [model] if model else list(spec.models)
    engine = create_db_engine(settings.effective_database_url)
    failed = False
    try:
        factory = create_session_factory(engine)
        for name in models:
            if name not in spec.models:
                raise _fail(SADSError(f"provider '{provider_id}' has no model '{name}'"))
            result = asyncio.run(registry.probe(provider_id, name))
            with write_session(factory) as s:
                record_probe(s, provider_id, name, result.ok, result.checks)
                s.commit()
            verdict = "ok" if result.ok else "FAILED"
            typer.echo(
                f"{provider_id}/{name}: {verdict} in {result.duration_s:.1f}s {result.checks}"
            )
            failed = failed or not result.ok
    finally:
        engine.dispose()
    if failed:
        raise typer.Exit(code=1)


@provider_app.command("init-claude")
def provider_init_claude(
    provider_id: Annotated[str, typer.Option(help="Id for the provider.")] = "claude",
    force: Annotated[bool, typer.Option(help="Replace an existing entry with this id.")] = False,
) -> None:
    """Add a provider that runs the locally installed Claude Code CLI."""
    from sads.providers.config import (
        ModelSpec,
        ProviderSpec,
        load_providers,
        save_providers,
    )
    from sads.providers.types import Capability

    settings = Settings()
    try:
        config = load_providers(settings.home)
    except SADSError as exc:
        raise _fail(exc) from exc
    if provider_id in config.providers and not force:
        raise _fail(SADSError(f"provider '{provider_id}' already exists (use --force)"))
    reasoning = [Capability.LONG_CONTEXT]
    config.providers[provider_id] = ProviderSpec(
        type="claude_code",
        description="Claude Code CLI installed on this machine",
        command="claude",
        models={
            "opus": ModelSpec(capabilities=reasoning, rank=10),
            "sonnet": ModelSpec(capabilities=reasoning, rank=20),
            "haiku": ModelSpec(capabilities=[], rank=40),
        },
    )
    path = save_providers(settings.home, config)
    typer.echo(f"wrote {path}")
    typer.echo(f"verify it with: sads provider test {provider_id} --model haiku")


# --- secrets ---------------------------------------------------------------------------


@secret_app.command("set")
def secret_set(name: str) -> None:
    """Store a secret in the OS keychain. Reference it as secret://<name>."""
    import keyring

    value = typer.prompt(f"value for {name}", hide_input=True, confirmation_prompt=True)
    keyring.set_password("sads", name, value)
    typer.echo(f"stored; reference it as secret://{name}")


@secret_app.command("delete")
def secret_delete(name: str) -> None:
    import keyring
    from keyring.errors import PasswordDeleteError

    try:
        keyring.delete_password("sads", name)
    except PasswordDeleteError as exc:
        raise _fail(SADSError(f"no secret '{name}'")) from exc
    typer.echo("deleted")


# --- scheduler control -----------------------------------------------------------------


def _control(change: str, value: int | None = None) -> None:
    from sads.db.session import create_db_engine, create_session_factory, write_session
    from sads.monitoring.metrics import scheduler_status
    from sads.orchestrator.control import scheduling_wish, set_concurrency, set_paused

    settings = Settings()
    engine = create_db_engine(settings.effective_database_url)
    try:
        with write_session(create_session_factory(engine)) as s:
            if change == "pause":
                set_paused(s, True, actor=settings.human_actor)
            elif change == "resume":
                set_paused(s, False, actor=settings.human_actor)
            elif change == "concurrency":
                set_concurrency(s, value, actor=settings.human_actor)
            s.commit()
            wish = scheduling_wish(s)
            status = scheduler_status(s)
    except SADSError as exc:
        raise _fail(exc) from exc
    finally:
        engine.dispose()
    size = wish.concurrency or f"default ({settings.max_concurrency})"
    typer.echo(f"scheduler:   {'running' if status.ok else 'not running'} ({status.detail})")
    typer.echo(f"scheduling:  {'PAUSED by ' + str(wish.paused_by) if wish.paused else 'on'}")
    typer.echo(f"concurrency: {size}")


@scheduler_app.command("status")
def scheduler_show() -> None:
    """Is a scheduler running, is it paused, how many tasks may run at once."""
    _control("status")


@scheduler_app.command("pause")
def scheduler_pause() -> None:
    """Start no new task. Work in progress finishes its current step."""
    _control("pause")


@scheduler_app.command("resume")
def scheduler_resume() -> None:
    """Start tasks again."""
    _control("resume")


@scheduler_app.command("concurrency")
def scheduler_concurrency(
    value: Annotated[
        int | None, typer.Argument(min=1, max=16, help="Tasks at once; omit for the default.")
    ] = None,
) -> None:
    """How many tasks run at once, for every scheduler, from its next tick."""
    _control("concurrency", value)


# --- planning and scheduling -----------------------------------------------------------


def plan_auto(mission_id: str) -> None:
    """Let the Project Manager role propose a plan (read-only), then wait for approval."""
    from sads.db.session import create_db_engine, create_session_factory
    from sads.orchestrator.dispatch import create_agent_services
    from sads.orchestrator.planner import plan_mission

    settings = Settings()
    engine = create_db_engine(settings.effective_database_url)
    try:
        services = create_agent_services(settings, create_session_factory(engine))
        tasks = asyncio.run(plan_mission(services, mission_id))
    except SADSError as exc:
        raise _fail(exc) from exc
    finally:
        engine.dispose()
    for task in tasks:
        typer.echo(f"{task.id}  {task.plan_key:<20} {task.role:<20} {task.title}")
    typer.echo("plan attached; review it, then: sads mission approve " + mission_id)


def run_scheduler(
    max_concurrency: Annotated[
        int | None,
        typer.Option(min=1, max=64, help="Tasks run at once (default: SADS_MAX_CONCURRENCY, 2)."),
    ] = None,
    retry_base_seconds: Annotated[
        float, typer.Option(min=0, max=3600, help="First retry delay; doubles per attempt.")
    ] = 30.0,
) -> None:
    """Run the scheduler (agents, gates, review, integration) until Ctrl+C."""
    from sads.core.enums import TaskState
    from sads.core.logging import configure_logging
    from sads.db.session import create_db_engine, create_session_factory
    from sads.notify.relay import Relay
    from sads.orchestrator.dispatch import AgentStage, create_agent_services
    from sads.orchestrator.integrate import IntegrationStage
    from sads.orchestrator.quality import GatingStage, ReviewStage
    from sads.orchestrator.queue import QueueRunner
    from sads.orchestrator.scheduler import Scheduler, SchedulerConfig

    settings = Settings()
    configure_logging(settings)
    engine = create_db_engine(settings.effective_database_url)
    factory = create_session_factory(engine)
    try:
        services = create_agent_services(settings, factory)
    except SADSError as exc:
        engine.dispose()
        raise _fail(exc) from exc
    scheduler = Scheduler(
        factory,
        {
            TaskState.READY: AgentStage(services),
            TaskState.GATING: GatingStage(services),
            TaskState.REVIEW: ReviewStage(services),
            TaskState.INTEGRATING: IntegrationStage(services),
        },
        SchedulerConfig(
            max_concurrency=max_concurrency or settings.max_concurrency,
            retry_base_seconds=retry_base_seconds,
        ),
    )

    async def main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError, RuntimeError):
                loop.add_signal_handler(sig, stop.set)
        typer.echo(
            f"scheduler {scheduler.worker_id} running "
            f"(up to {scheduler.config.max_concurrency} tasks at once); Ctrl+C to stop"
        )
        # Webhook notices go out next to the scheduling, never in its way.
        relay = asyncio.create_task(Relay(settings, factory).run_forever(stop))
        # Queued missions start, and are planned, once the one before is delivered.
        queue = asyncio.create_task(QueueRunner(services).run_forever(stop))
        try:
            await scheduler.run_forever(stop)
        finally:
            stop.set()
            await scheduler.drain()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(relay, timeout=15)
            with contextlib.suppress(BaseException):
                # A planning run in progress is cut short: its mission goes back to draft.
                await asyncio.wait_for(queue, timeout=15)

    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        typer.echo("stopped")
    finally:
        engine.dispose()
