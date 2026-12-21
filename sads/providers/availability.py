"""Why a provider cannot serve right now, read from its error text.

Every runtime reports failures as text (an HTTP body, a CLI message). This module
turns that text into one of a few reasons, each with how long to wait before trying
again. None of these is the task's fault, so a task waiting on one keeps its attempts.

* ``credit``: the account has no credit or quota left. A person must top it up; SADS
  checks again every ``CREDIT_RECHECK_S`` and resumes on its own once it works.
* ``usage_limit``: a subscription's usage window is used up. When the message says
  when it resets, SADS waits until then.
* ``rate_limit``, ``outage``: short pauses.
* ``network``: this machine cannot reach the provider.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from enum import StrEnum


class PauseReason(StrEnum):
    CREDIT = "credit"
    USAGE_LIMIT = "usage_limit"
    RATE_LIMIT = "rate_limit"
    OUTAGE = "outage"
    NETWORK = "network"


CREDIT_RECHECK_S = 900.0
DEFAULT_WAIT_S: dict[PauseReason, float] = {
    PauseReason.CREDIT: CREDIT_RECHECK_S,
    PauseReason.USAGE_LIMIT: 900.0,
    PauseReason.RATE_LIMIT: 300.0,
    PauseReason.OUTAGE: 300.0,
    PauseReason.NETWORK: 120.0,
}
MAX_WAIT_S = 6 * 3600.0  # never trust a reset time further away than this

# Checked in this order: "insufficient_quota" is a credit problem, not a rate limit.
_PATTERNS: list[tuple[PauseReason, re.Pattern[str]]] = [
    (
        PauseReason.CREDIT,
        re.compile(
            r"credit balance is too low|insufficient[_ ]?(quota|credits?|funds|balance)"
            r"|exceeded your current quota|payment required|HTTP 402|billing (hard )?limit"
            r"|purchase (more )?credits|out of credits|no credits? (left|remaining)",
            re.IGNORECASE,
        ),
    ),
    (
        PauseReason.USAGE_LIMIT,
        re.compile(r"usage limit|limit reached|limit will reset|resets? at", re.IGNORECASE),
    ),
    (
        PauseReason.RATE_LIMIT,
        re.compile(r"rate.?limit|too many requests|HTTP 429|quota|try again later", re.I),
    ),
    (
        PauseReason.OUTAGE,
        re.compile(
            r"overloaded|\b529\b|\b503\b|\b502\b|temporarily unavailable|service unavailable"
            r"|internal server error|HTTP 5\d\d",
            re.IGNORECASE,
        ),
    ),
    (
        PauseReason.NETWORK,
        re.compile(
            r"ECONNRESET|ECONNREFUSED|ENOTFOUND|ETIMEDOUT|EAI_AGAIN|ENETUNREACH|getaddrinfo"
            r"|network is unreachable|fetch failed|socket hang up|connection (reset|refused|error)"
            r"|could not resolve host|name or service not known|connection failed",
            re.IGNORECASE,
        ),
    ),
]
# Claude Code prints "Claude AI usage limit reached|1767225600": the reset, in epoch seconds.
_RESET_EPOCH = re.compile(r"limit reached\|(\d{10})")


@dataclass(frozen=True)
class Unavailable:
    reason: PauseReason
    wait_s: float


def classify(text: str, *, now: float | None = None) -> Unavailable | None:
    """The reason ``text`` describes, or None when it is an ordinary failure."""
    for reason, pattern in _PATTERNS:
        if pattern.search(text):
            return Unavailable(reason, _wait(reason, text, now))
    return None


def _wait(reason: PauseReason, text: str, now: float | None) -> float:
    if reason is PauseReason.USAGE_LIMIT:
        match = _RESET_EPOCH.search(text)
        if match:
            until = float(match.group(1)) - (time.time() if now is None else now)
            if 0 < until <= MAX_WAIT_S:
                return until + 30.0  # a little after the reset, not exactly on it
    return DEFAULT_WAIT_S[reason]


LABELS: dict[PauseReason, str] = {
    PauseReason.CREDIT: "no credit or quota left on the account",
    PauseReason.USAGE_LIMIT: "usage limit reached",
    PauseReason.RATE_LIMIT: "rate limited",
    PauseReason.OUTAGE: "provider outage",
    PauseReason.NETWORK: "provider unreachable from this machine",
}
