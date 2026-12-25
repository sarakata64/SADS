"""Webhooks: where SADS tells a team chat (Slack, Teams, Discord) or another program what
happened. Declared in ``SADS_HOME/config/notifications.yaml``.

The address of a webhook is a secret (whoever has it can post to the channel), so the file
holds only a reference to it: ``env://VAR`` or ``secret://name`` (OS keychain), as for
provider keys. A webhook receives the notices of the groups or kinds it lists.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sads.core.errors import ConfigurationError, NotFoundError

Kind = Literal["slack", "teams", "discord", "json"]
KINDS: tuple[str, ...] = ("slack", "teams", "discord", "json")

# The kinds of notice, grouped by what they ask of a person.
GROUPS: dict[str, tuple[str, ...]] = {
    "needs_you": (
        "mission.plan_ready",
        "approval.requested",
        "task.needs_human",
        "roadmap.proposed",
    ),
    "finished": (
        "mission.completed",
        "mission.failed",
        "mission.delivered",
        "mission.cancelled",
        "mission.planning_failed",
    ),
    "problems": (
        "task.failed",
        "provider.paused",
        "budget.reached",
        "roadmap.failed",
        "alert.firing",  # from Prometheus, through an Alertmanager (docs/observability.md)
        "alert.resolved",
    ),
}
NOTICE_KINDS: tuple[str, ...] = tuple(k for kinds in GROUPS.values() for k in kinds)
DEFAULT_EVENTS: tuple[str, ...] = tuple(GROUPS)
NAME_PATTERN = r"[a-z0-9][a-z0-9_-]{0,40}"
HEADER = (
    "# SADS notifications (machine-specific; do not commit). Webhook addresses are\n"
    "# references only: env://VAR or secret://name.\n"
)


def _reference(value: str, field: str) -> str:
    if not value.startswith(("env://", "secret://")) or len(value.split("://", 1)[1]) == 0:
        raise ValueError(
            f"{field} must be a reference (env://VAR or secret://name), never the address "
            "itself: whoever has a webhook address can post to the channel"
        )
    return value


class Webhook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    kind: Kind
    url: str
    events: list[str] = Field(default_factory=lambda: list(DEFAULT_EVENTS))
    projects: list[str] = Field(default_factory=list)  # names or ids; empty: every project
    enabled: bool = True
    # ``json`` only: the body is signed with HMAC-SHA256 (header X-SADS-Signature).
    signing_key: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not re.fullmatch(NAME_PATTERN, value):
            raise ValueError(
                f"invalid webhook name '{value}': lowercase letters, digits, - and _ (at most 41)"
            )
        return value

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        return _reference(value, "url")

    @field_validator("signing_key")
    @classmethod
    def _key(cls, value: str | None) -> str | None:
        return None if value is None else _reference(value, "signing_key")

    @field_validator("events")
    @classmethod
    def _events(cls, value: list[str]) -> list[str]:
        unknown = [e for e in value if e not in GROUPS and e not in NOTICE_KINDS]
        if unknown:
            raise ValueError(
                f"unknown events {unknown}; use the groups {list(GROUPS)} "
                f"or the kinds {list(NOTICE_KINDS)}"
            )
        if not value:
            raise ValueError("a webhook needs at least one group or kind of event")
        return value

    @model_validator(mode="after")
    def _signing_only_for_json(self) -> Webhook:
        if self.signing_key is not None and self.kind != "json":
            raise ValueError("signing_key applies to kind 'json' only")
        return self

    def wants(self, notice_kind: str) -> bool:
        return any(notice_kind == e or notice_kind in GROUPS.get(e, ()) for e in self.events)


class NotificationsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Literal["en", "fr"] = "en"
    # Links in the messages start with this address; default: this machine's API.
    dashboard_url: str | None = None
    webhooks: list[Webhook] = Field(default_factory=list)

    @field_validator("dashboard_url")
    @classmethod
    def _dashboard(cls, value: str | None) -> str | None:
        if value is not None and not re.match(r"^https?://[^\s/]+", value):
            raise ValueError("dashboard_url must start with http:// or https://")
        return value.rstrip("/") if value else value

    @field_validator("webhooks")
    @classmethod
    def _unique(cls, value: list[Webhook]) -> list[Webhook]:
        names = [w.name for w in value]
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ValueError(f"webhook names used twice: {twice}")
        return value

    def webhook(self, name: str) -> Webhook:
        for hook in self.webhooks:
            if hook.name == name:
                return hook
        raise NotFoundError(f"no webhook '{name}' in notifications.yaml")


def notifications_path(home: Path) -> Path:
    return home / "config" / "notifications.yaml"


def load_notifications(home: Path) -> NotificationsFile:
    path = notifications_path(home)
    if not path.is_file():
        return NotificationsFile()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return NotificationsFile.model_validate(data)
    except (yaml.YAMLError, ValueError) as exc:
        raise ConfigurationError(f"{path}: {exc}") from exc


def save_notifications(home: Path, config: NotificationsFile) -> Path:
    """Write the file atomically; the previous one is kept as ``notifications.yaml.bak``."""
    path = notifications_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = config.model_dump(mode="json", exclude_defaults=True)
    if config.webhooks:  # keep each webhook's events written out, even the default ones
        data["webhooks"] = [
            {**w.model_dump(mode="json", exclude_defaults=True), "events": w.events}
            for w in config.webhooks
        ]
    if path.is_file():
        path.with_name(path.name + ".bak").write_bytes(path.read_bytes())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        HEADER + yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    tmp.replace(path)
    return path


def change(home: Path, edit: Any) -> NotificationsFile:
    """Load, apply ``edit(data)`` to the raw mapping, validate, save. Nothing is written
    when the result is not valid."""
    config = load_notifications(home)
    data = config.model_dump(mode="json")
    edit(data)
    try:
        new = NotificationsFile.model_validate(data)
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc
    save_notifications(home, new)
    return new


def add_webhook(home: Path, hook: Webhook) -> NotificationsFile:
    def edit(data: dict[str, Any]) -> None:
        if any(w["name"] == hook.name for w in data["webhooks"]):
            raise ConfigurationError(f"a webhook named '{hook.name}' already exists")
        data["webhooks"].append(hook.model_dump(mode="json"))

    return change(home, edit)


def remove_webhook(home: Path, name: str) -> Webhook:
    hook = load_notifications(home).webhook(name)
    change(home, lambda d: d.update(webhooks=[w for w in d["webhooks"] if w["name"] != name]))
    return hook


def update_webhook(
    home: Path,
    name: str,
    *,
    enabled: bool | None = None,
    events: list[str] | None = None,
    projects: list[str] | None = None,
    url: str | None = None,
) -> Webhook:
    """Change one webhook; ``url`` is a new reference (env:// or secret://)."""
    load_notifications(home).webhook(name)  # NotFoundError first

    def edit(data: dict[str, Any]) -> None:
        for entry in data["webhooks"]:
            if entry["name"] == name:
                if enabled is not None:
                    entry["enabled"] = enabled
                if events is not None:
                    entry["events"] = events
                if projects is not None:
                    entry["projects"] = projects
                if url is not None:
                    entry["url"] = url

    return change(home, edit).webhook(name)
