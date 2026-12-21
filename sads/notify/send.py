"""Posting a notice to a webhook, in the format each service expects.

- ``slack``: an incoming webhook (``{"text": …}`` with Slack links).
- ``teams``: a Teams workflow webhook ("When a Teams webhook request is received"), which
  takes an Adaptive Card.
- ``discord``: a channel webhook (``{"content": …}``).
- ``json``: any program. The body is the notice as JSON; with a signing key, the header
  ``X-SADS-Signature: sha256=<hex>`` is the HMAC-SHA256 of the exact body.

Errors never show the address: it is a secret. A failure is described by the HTTP status
or the kind of network error.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import ipaddress
import json
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from sads.core.errors import ConfigurationError
from sads.notify.config import Webhook
from sads.notify.messages import Notice
from sads.providers.config import KEYRING_SERVICE, resolve_secret

ATTEMPTS = 3
BACKOFF_S = (1.0, 4.0)
MAX_RETRY_AFTER_S = 30.0
TIMEOUT_S = 10.0
USER_AGENT = "SADS-notifier"


class DeliveryError(Exception):
    """A notice could not be delivered. The message never contains the address."""


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_address(url: str, name: str) -> str:
    """``https``, or ``http`` to this machine only (a local relay)."""
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return url
    if parts.scheme == "http" and parts.hostname and _loopback(parts.hostname):
        return url
    raise ConfigurationError(
        f"webhook '{name}': the address must start with https:// (http:// only to this machine)"
    )


def webhook_address(hook: Webhook) -> str:
    """Resolve the reference and check the address."""
    return check_address(resolve_secret(hook.url) or "", hook.name)


KEYCHAIN_SERVICE = KEYRING_SERVICE


def keychain_name(name: str) -> str:
    return f"webhook-{name}"


def store_address(name: str, url: str) -> str:
    """Check ``url``, keep it in the OS keychain, return its reference."""
    import keyring

    keyring.set_password(KEYCHAIN_SERVICE, keychain_name(name), check_address(url, name))
    return f"secret://{keychain_name(name)}"


def forget_address(hook: Webhook) -> None:
    """Remove the address SADS stored for ``hook`` (not one the person stored)."""
    if hook.url != f"secret://{keychain_name(hook.name)}":
        return
    import keyring
    from keyring.errors import PasswordDeleteError

    with contextlib.suppress(PasswordDeleteError):
        keyring.delete_password(KEYCHAIN_SERVICE, keychain_name(hook.name))


def body_for(kind: str, notice: Notice) -> dict[str, Any]:
    where = f"[{notice.project}] " if notice.project else ""
    if kind == "slack":
        text = f"*{where}{notice.title}*\n{notice.text}"
        if notice.link:
            text += f"\n<{notice.link}|{notice.link_label}>"
        return {"text": text}
    if kind == "discord":
        text = f"**{where}{notice.title}**\n{notice.text}"
        if notice.link:
            text += f"\n{notice.link_label}: <{notice.link}>"
        return {"content": text[:2000], "allowed_mentions": {"parse": []}}
    if kind == "teams":
        card: dict[str, Any] = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.4",
            "body": [
                {
                    "type": "TextBlock",
                    "text": f"{where}{notice.title}",
                    "weight": "Bolder",
                    "wrap": True,
                },
                {"type": "TextBlock", "text": notice.text, "wrap": True},
            ],
        }
        if notice.link:
            card["actions"] = [
                {"type": "Action.OpenUrl", "title": notice.link_label, "url": notice.link}
            ]
        return {
            "type": "message",
            "attachments": [
                {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
            ],
        }
    return {
        "kind": notice.kind,
        "seq": notice.seq,
        "ts": notice.ts.isoformat() if notice.ts else None,
        "project_id": notice.project_id,
        "project": notice.project,
        "title": notice.title,
        "text": notice.text,
        "link": notice.link,
        **notice.ids,
    }


def sign(key: str, body: bytes) -> str:
    return "sha256=" + hmac.new(key.encode("utf-8"), body, hashlib.sha256).hexdigest()


def deliver(
    hook: Webhook,
    notice: Notice,
    *,
    client: httpx.Client,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Post ``notice``; retry network errors, 429 and 5xx up to ``ATTEMPTS`` times."""
    url = webhook_address(hook)
    body = json.dumps(body_for(hook.kind, notice), ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if hook.kind == "json":
        headers["X-SADS-Event"] = notice.kind
        key = resolve_secret(hook.signing_key)
        if key:
            headers["X-SADS-Signature"] = sign(key, body)
    problem = ""
    for attempt in range(ATTEMPTS):
        wait = BACKOFF_S[min(attempt, len(BACKOFF_S) - 1)]
        try:
            response = client.post(url, content=body, headers=headers, timeout=TIMEOUT_S)
        except httpx.HTTPError as exc:  # the message would show the address: keep the type
            problem = f"network error ({type(exc).__name__})"
        else:
            if response.status_code < 300:
                return
            problem = f"HTTP {response.status_code}"
            if response.status_code == 429:
                with contextlib.suppress(ValueError):
                    wait = min(float(response.headers.get("Retry-After", wait)), MAX_RETRY_AFTER_S)
            elif response.status_code < 500:
                break  # the request itself is wrong (bad address, revoked hook): no retry
        if attempt + 1 < ATTEMPTS:
            sleep(wait)
    raise DeliveryError(f"webhook '{hook.name}': {problem}")
