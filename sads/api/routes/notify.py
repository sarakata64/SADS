"""Webhooks from the dashboard: list them with their last delivery, add, switch, remove,
send a test. Addresses typed here go to the OS keychain; the API never returns one."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from sads.api.deps import Ctx, ReadSession, WriteSession
from sads.core.errors import ConfigurationError, SADSError
from sads.notify.config import (
    DEFAULT_EVENTS,
    GROUPS,
    NOTICE_KINDS,
    NotificationsFile,
    Webhook,
    add_webhook,
    change,
    load_notifications,
    remove_webhook,
    update_webhook,
)
from sads.notify.relay import Relay, dashboard_url, webhook_status
from sads.notify.send import DeliveryError, forget_address, store_address
from sads.orchestrator.events import record_event

router = APIRouter(tags=["notifications"])
MAX_ALERTS = 50


class AlertIn(BaseModel):
    """One alert as an Alertmanager sends it (webhook format, version 4)."""

    model_config = ConfigDict(extra="ignore")
    status: Literal["firing", "resolved"]
    labels: dict[str, str] = Field(default_factory=dict)
    annotations: dict[str, str] = Field(default_factory=dict)
    startsAt: str | None = None  # Alertmanager's own field names
    endsAt: str | None = None
    fingerprint: str | None = None


class AlertmanagerIn(BaseModel):
    model_config = ConfigDict(extra="ignore")
    version: str | None = None
    status: str | None = None
    alerts: list[AlertIn] = Field(default_factory=list, max_length=MAX_ALERTS)


class WebhookIn(BaseModel):
    name: str
    kind: Literal["slack", "teams", "discord", "json"]
    # Either the address itself (kept in the OS keychain) or a reference to it.
    url: str | None = Field(default=None, max_length=2000)
    url_ref: str | None = None
    events: list[str] = Field(default_factory=lambda: list(DEFAULT_EVENTS))
    projects: list[str] = Field(default_factory=list)
    signing_key: str | None = None


class WebhookChange(BaseModel):
    enabled: bool | None = None
    events: list[str] | None = None
    projects: list[str] | None = None
    # A new address (kept in the OS keychain) or a new reference to it; not both.
    url: str | None = Field(default=None, max_length=2000)
    url_ref: str | None = None


class SettingsChange(BaseModel):
    language: Literal["en", "fr"] | None = None
    dashboard_url: str | None = None


def _view(ctx: Ctx, session: Any, config: NotificationsFile) -> dict[str, Any]:
    status = webhook_status(session, [w.name for w in config.webhooks])
    return {
        "language": config.language,
        "dashboard_url": config.dashboard_url,
        "links_to": dashboard_url(ctx.settings, config),
        "groups": {k: list(v) for k, v in GROUPS.items()},
        "kinds": list(NOTICE_KINDS),
        "webhooks": [
            {
                "name": w.name,
                "kind": w.kind,
                "url_ref": w.url,  # a reference (env:// or secret://), never the address
                "events": w.events,
                "projects": w.projects,
                "enabled": w.enabled,
                "signed": w.signing_key is not None,
                **status[w.name],
            }
            for w in config.webhooks
        ],
    }


@router.get("/notifications")
def get_notifications(ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    return _view(ctx, session, load_notifications(ctx.settings.home))


@router.put("/notifications/settings")
def change_settings(body: SettingsChange, ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    """The language of the messages, and the address their links start with
    (``null``: this machine's API)."""
    fields = body.model_fields_set

    def edit(data: dict[str, Any]) -> None:
        if "language" in fields and body.language:
            data["language"] = body.language
        if "dashboard_url" in fields:
            data["dashboard_url"] = body.dashboard_url or None

    return _view(ctx, session, change(ctx.settings.home, edit))


@router.post("/notifications/webhooks", status_code=201)
def add(body: WebhookIn, ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    if (body.url is None) == (body.url_ref is None):
        raise ConfigurationError("give either url (the address) or url_ref (env:// or secret://)")
    config = load_notifications(ctx.settings.home)
    if any(w.name == body.name for w in config.webhooks):
        raise ConfigurationError(f"a webhook named '{body.name}' already exists")
    try:  # check everything before the address reaches the keychain
        Webhook(
            name=body.name,
            kind=body.kind,
            url=body.url_ref or "secret://check",
            events=body.events,
            projects=body.projects,
            signing_key=body.signing_key,
        )
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc
    reference = body.url_ref or store_address(body.name, body.url or "")
    hook = Webhook(
        name=body.name,
        kind=body.kind,
        url=reference,
        events=body.events,
        projects=body.projects,
        signing_key=body.signing_key,
    )
    try:
        return _view(ctx, session, add_webhook(ctx.settings.home, hook))
    except SADSError:
        forget_address(hook)
        raise


@router.patch("/notifications/webhooks/{name}")
def change_webhook(
    name: str, body: WebhookChange, ctx: Ctx, session: ReadSession
) -> dict[str, Any]:
    if body.url is not None and body.url_ref is not None:
        raise ConfigurationError("give url (the address) or url_ref, not both")
    old = load_notifications(ctx.settings.home).webhook(name)
    reference = body.url_ref
    if body.url is not None:
        reference = store_address(name, body.url)  # checked first; replaces the old one
    update_webhook(
        ctx.settings.home,
        name,
        enabled=body.enabled,
        events=body.events,
        projects=body.projects,
        url=reference,
    )
    if reference is not None and reference != old.url:
        forget_address(old)  # the address SADS kept before, now unused
    return _view(ctx, session, load_notifications(ctx.settings.home))


@router.delete("/notifications/webhooks/{name}")
def remove(name: str, ctx: Ctx, session: ReadSession) -> dict[str, Any]:
    forget_address(remove_webhook(ctx.settings.home, name))
    return _view(ctx, session, load_notifications(ctx.settings.home))


@router.post("/notifications/webhooks/{name}/test")
def test(name: str, ctx: Ctx) -> dict[str, Any]:
    """Send a test notice now. ``ok: false`` carries the reason (never the address)."""
    config = load_notifications(ctx.settings.home)
    hook = config.webhook(name)
    relay = Relay(ctx.settings, ctx.session_factory)
    try:
        relay.test(config, hook)
    except (DeliveryError, SADSError) as exc:
        return {"ok": False, "error": str(exc)}
    finally:
        relay.close()
    return {"ok": True, "error": None}


@router.post("/alerts/prometheus", tags=["monitoring"])
def receive_alerts(body: AlertmanagerIn, session: WriteSession) -> dict[str, int]:
    """Receive alerts from an Alertmanager (its ``webhook_configs``) and pass them on to the
    webhooks that take the "problems" group. Each alert is recorded as a
    ``monitoring.alert`` event; only its name, state, severity and summary are kept."""

    def cut(value: str | None, size: int = 300) -> str:
        return (value or "")[:size]

    for alert in body.alerts:
        record_event(
            session,
            "monitoring.alert",
            {
                "alertname": cut(alert.labels.get("alertname"), 120) or "alert",
                "status": alert.status,
                "severity": cut(alert.labels.get("severity"), 40) or None,
                "summary": cut(
                    alert.annotations.get("summary") or alert.annotations.get("description")
                ),
                "provider": cut(alert.labels.get("provider"), 64) or None,
                "fingerprint": cut(alert.fingerprint, 64) or None,
                "starts_at": cut(alert.startsAt, 40) or None,
            },
        )
    session.commit()
    return {"received": len(body.alerts)}
