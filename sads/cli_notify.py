"""``sads notify``: webhooks to team chats and other programs."""

from __future__ import annotations

from typing import Annotated

import typer

from sads.core.errors import SADSError
from sads.core.settings import Settings

notify_app = typer.Typer(
    help="Send notices to Slack, Teams, Discord or any program (webhooks).",
    no_args_is_help=True,
)


def _fail(exc: Exception) -> typer.Exit:
    typer.echo(f"error: {exc}", err=True)
    return typer.Exit(code=1)


@notify_app.command("list")
def notify_list() -> None:
    """The webhooks, what they receive, and how their last delivery went."""
    from sads.db.session import create_db_engine, create_session_factory
    from sads.notify.config import load_notifications, notifications_path
    from sads.notify.relay import webhook_status

    settings = Settings()
    try:
        config = load_notifications(settings.home)
    except SADSError as exc:
        raise _fail(exc) from exc
    if not config.webhooks:
        typer.echo(f"no webhook ({notifications_path(settings.home)}); add one: sads notify add")
        return
    engine = create_db_engine(settings.effective_database_url)
    try:
        with create_session_factory(engine)() as s:
            status = webhook_status(s, [w.name for w in config.webhooks])
    finally:
        engine.dispose()
    for hook in config.webhooks:
        st = status[hook.name]
        state = "on " if hook.enabled else "off"
        last = (
            f"FAILING: {st['last_error']}"
            if st["last_error"]
            else f"last sent {st['last_ok_at']}"
            if st["last_ok_at"]
            else "nothing sent yet"
        )
        if st["waiting"]:
            last += f" ({st['waiting']} waiting to be sent again)"
        scope = ",".join(hook.projects) or "all projects"
        typer.echo(
            f"{state} {hook.name:<16} {hook.kind:<8} {','.join(hook.events):<30} {scope}  {last}"
        )


@notify_app.command("add")
def notify_add(
    name: Annotated[str, typer.Argument(help="A short name: lowercase, digits, - and _.")],
    kind: Annotated[str, typer.Option(help="slack, teams, discord or json.")] = "slack",
    url_ref: Annotated[
        str | None,
        typer.Option(
            "--url-ref",
            help="Where the address is: env://VAR or secret://name. Omit to type the "
            "address; it is kept in the OS keychain.",
        ),
    ] = None,
    events: Annotated[
        list[str] | None,
        typer.Option(
            "--event", help="A group (needs_you, finished, problems) or a kind; repeat it."
        ),
    ] = None,
    project: Annotated[
        list[str] | None, typer.Option("--project", help="Only this project; repeat it.")
    ] = None,
    signing_key: Annotated[
        str | None, typer.Option(help="json only: env:// or secret:// key for HMAC signatures.")
    ] = None,
) -> None:
    """Add a webhook. Send a test with: sads notify test NAME."""
    from sads.notify.config import DEFAULT_EVENTS, Webhook, add_webhook
    from sads.notify.send import store_address

    settings = Settings()
    try:
        reference = url_ref
        if reference is None:
            Webhook(name=name, kind=kind, url="secret://check")
            address = typer.prompt("webhook address", hide_input=True)
            reference = store_address(name, address)
        hook = Webhook(
            name=name,
            kind=kind,
            url=reference,
            events=list(events or DEFAULT_EVENTS),
            projects=list(project or []),
            signing_key=signing_key,
        )
        add_webhook(settings.home, hook)
    except (SADSError, ValueError) as exc:
        raise _fail(exc) from exc
    typer.echo(f"added {name}; the scheduler picks it up within 10 s ('sads notify test {name}')")


@notify_app.command("remove")
def notify_remove(name: str) -> None:
    """Remove a webhook (and the address SADS kept for it in the keychain)."""
    from sads.notify.config import remove_webhook
    from sads.notify.send import forget_address

    settings = Settings()
    try:
        hook = remove_webhook(settings.home, name)
    except SADSError as exc:
        raise _fail(exc) from exc
    forget_address(hook)
    typer.echo(f"removed {name}")


@notify_app.command("address")
def notify_address(
    name: str,
    url_ref: Annotated[
        str | None,
        typer.Option(
            "--url-ref",
            help="The new place of the address: env://VAR or secret://name. Omit to type "
            "the new address; it is kept in the OS keychain.",
        ),
    ] = None,
) -> None:
    """Change where a webhook posts, keeping its events and projects."""
    from sads.notify.config import load_notifications, update_webhook
    from sads.notify.send import forget_address, store_address

    settings = Settings()
    try:
        old = load_notifications(settings.home).webhook(name)
        reference = url_ref
        if reference is None:
            address = typer.prompt("new webhook address", hide_input=True)
            reference = store_address(name, address)
        update_webhook(settings.home, name, url=reference)
    except (SADSError, ValueError) as exc:
        raise _fail(exc) from exc
    if reference != old.url:
        forget_address(old)
    typer.echo(f"{name} now posts to the new address ('sads notify test {name}')")


def _switch(name: str, enabled: bool) -> None:
    from sads.notify.config import update_webhook

    try:
        update_webhook(Settings().home, name, enabled=enabled)
    except SADSError as exc:
        raise _fail(exc) from exc
    typer.echo(f"{name} {'enabled' if enabled else 'disabled'}")


@notify_app.command("enable")
def notify_enable(name: str) -> None:
    """Send to this webhook again."""
    _switch(name, True)


@notify_app.command("disable")
def notify_disable(name: str) -> None:
    """Stop sending to this webhook; it keeps its place in the event log."""
    _switch(name, False)


@notify_app.command("test")
def notify_test(name: str) -> None:
    """Send a test notice now."""
    from sads.db.session import create_db_engine, create_session_factory
    from sads.notify.config import load_notifications
    from sads.notify.relay import Relay
    from sads.notify.send import DeliveryError

    settings = Settings()
    engine = create_db_engine(settings.effective_database_url)
    relay = Relay(settings, create_session_factory(engine))
    try:
        config = load_notifications(settings.home)
        relay.test(config, config.webhook(name))
    except (SADSError, DeliveryError) as exc:
        raise _fail(exc) from exc
    finally:
        relay.close()
        engine.dispose()
    typer.echo(f"sent a test notice to {name}")
