"""Reading why a provider cannot serve: credit, usage limit, rate limit, outage, network."""

from __future__ import annotations

import pytest

from sads.providers.availability import CREDIT_RECHECK_S, PauseReason, classify

# Messages as providers and their CLIs print them.
CREDIT = [
    "Your credit balance is too low to access the Anthropic API. Please go to Plans & Billing.",
    "You exceeded your current quota, please check your plan and billing details.",
    '{"error":{"code":"insufficient_quota","type":"insufficient_quota"}}',
    "HTTP 402: Payment Required",
    "Insufficient Balance",
]


@pytest.mark.parametrize("text", CREDIT)
def test_no_credit_left_is_recognised_before_any_rate_limit(text: str) -> None:
    found = classify(text)
    assert found is not None and found.reason is PauseReason.CREDIT
    assert found.wait_s == CREDIT_RECHECK_S


def test_a_usage_limit_waits_until_its_reset() -> None:
    now = 1_800_000_000.0
    found = classify(f"Claude AI usage limit reached|{int(now) + 3600}", now=now)
    assert found is not None and found.reason is PauseReason.USAGE_LIMIT
    assert 3600 < found.wait_s <= 3700


def test_a_reset_time_in_the_past_or_too_far_falls_back_to_the_default() -> None:
    now = 1_800_000_000.0
    past = classify(f"usage limit reached|{int(now) - 10}", now=now)
    far = classify(f"usage limit reached|{int(now) + 7 * 86400}", now=now)
    assert past is not None and far is not None
    assert past.wait_s == far.wait_s == 900.0


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("HTTP 429: rate_limit_error", PauseReason.RATE_LIMIT),
        ("Too Many Requests", PauseReason.RATE_LIMIT),
        ("API Error: 529 Overloaded", PauseReason.OUTAGE),
        ("HTTP 503: service unavailable", PauseReason.OUTAGE),
        ("TypeError: fetch failed (ECONNRESET)", PauseReason.NETWORK),
        ("getaddrinfo ENOTFOUND api.anthropic.com", PauseReason.NETWORK),
    ],
)
def test_short_pauses(text: str, reason: PauseReason) -> None:
    found = classify(text)
    assert found is not None and found.reason is reason


@pytest.mark.parametrize(
    "text",
    ["exit code 1: SyntaxError in src/app.py", "error_max_turns: reached the turn limit", ""],
)
def test_an_ordinary_failure_is_the_task_s_own(text: str) -> None:
    assert classify(text) is None
