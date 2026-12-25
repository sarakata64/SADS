"""Webhook notifications: configuration, messages, formats, the relay (cursor, at most
once, retries, filters, limits), the API and the CLI. Deliveries go to a real HTTP server
on 127.0.0.1 that records what it receives."""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import keyring
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from sads.api.app import create_app
from sads.cli import app as cli
from sads.core.enums import MissionStatus, TaskState
from sads.core.errors import ConfigurationError
from sads.core.settings import Settings
from sads.db.models import Event, Mission, NotificationCursor, NotificationRetry, Project, Task
from sads.db.types import utcnow
from sads.notify.config import (
    NotificationsFile,
    Webhook,
    add_webhook,
    load_notifications,
    notifications_path,
    remove_webhook,
    save_notifications,
    update_webhook,
)
from sads.notify.messages import Notice, notice_for
from sads.notify.relay import BACKOFF, MAX_PER_ROUND, Relay, webhook_status
from sads.notify.send import ATTEMPTS, body_for, check_address
from sads.orchestrator.events import record_event
from tests.helpers.webhook import Hook, webhook_receiver

TOKEN = "n" * 43
H = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def receiver() -> Iterator[Hook]:
    with webhook_receiver() as hook:
        yield hook


@pytest.fixture
def keychain(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], str]:
    store: dict[tuple[str, str], str] = {}
    monkeypatch.setattr(keyring, "set_password", lambda s, n, v: store.__setitem__((s, n), v))
    monkeypatch.setattr(keyring, "get_password", lambda s, n: store.get((s, n)))

    def delete(s: str, n: str) -> None:
        store.pop((s, n))

    monkeypatch.setattr(keyring, "delete_password", delete)
    return store


def configure(settings: Settings, **hook: Any) -> NotificationsFile:
    config = NotificationsFile(
        dashboard_url="https://sads.example.test",
        webhooks=[Webhook(**{"name": "team", "kind": "json", "url": "env://HOOK_URL", **hook})],
    )
    save_notifications(settings.home, config)
    return config


def mission(session: Session, goal: str = "Add a stock alert") -> Mission:
    project = session.scalar(select(Project).where(Project.name == "stock"))
    if project is None:
        project = Project(name="stock", repo_path="/repos/stock")
        session.add(project)
        session.flush()
    m = Mission(project_id=project.id, goal=goal, status=MissionStatus.AWAITING_PLAN_APPROVAL)
    session.add(m)
    session.flush()
    return m


def plan_ready(session: Session, m: Mission) -> None:
    record_event(
        session, "mission.plan_attached", {"mission_id": m.id, "tasks": 3}, project_id=m.project_id
    )


def relay(settings: Settings, sf: sessionmaker[Session], **kw: Any) -> tuple[Relay, list[float]]:
    waits: list[float] = []
    return Relay(settings, sf, sleep=waits.append, **kw), waits


# --- configuration ------------------------------------------------------------------------


def test_the_file_holds_references_only() -> None:
    with pytest.raises(ValueError, match="reference"):
        Webhook(name="team", kind="slack", url="https://hooks.slack.com/services/T/B/x")
    with pytest.raises(ValueError, match="unknown events"):
        Webhook(name="team", kind="slack", url="env://X", events=["everything"])
    with pytest.raises(ValueError, match="'json' only"):
        Webhook(name="team", kind="slack", url="env://X", signing_key="env://K")
    with pytest.raises(ValueError, match="invalid webhook name"):
        Webhook(name="Team Chat", kind="slack", url="env://X")
    with pytest.raises(ValueError, match="used twice"):
        NotificationsFile(
            webhooks=[
                Webhook(name="a", kind="slack", url="env://X"),
                Webhook(name="a", kind="teams", url="env://Y"),
            ]
        )


def test_saving_keeps_the_previous_file_and_writes_nothing_invalid(settings: Settings) -> None:
    configure(settings)
    before = notifications_path(settings.home).read_text(encoding="utf-8")
    add_webhook(settings.home, Webhook(name="chat", kind="slack", url="secret://chat"))
    assert (
        notifications_path(settings.home).with_suffix(".yaml.bak").read_text(encoding="utf-8")
        == before
    )
    assert [w.name for w in load_notifications(settings.home).webhooks] == ["team", "chat"]
    with pytest.raises(ConfigurationError, match="already exists"):
        add_webhook(settings.home, Webhook(name="chat", kind="slack", url="secret://chat"))


def test_only_https_or_this_machine() -> None:
    assert check_address(" https://hooks.example.test/x ", "a") == "https://hooks.example.test/x"
    assert check_address("http://127.0.0.1:9000/x", "a").startswith("http://127.0.0.1")
    assert check_address("http://localhost/x", "a").startswith("http://localhost")
    for bad in ("http://hooks.example.test/x", "ftp://x/y", "hooks.example.test", ""):
        with pytest.raises(ConfigurationError, match="https://"):
            check_address(bad, "a")


# --- messages and formats -----------------------------------------------------------------


def test_events_become_short_notices_in_english_or_french(session: Session) -> None:
    m = mission(session, goal="Add a stock alert " + "x" * 400)
    task = Task(project_id=m.project_id, mission_id=m.id, role="backend", title="Alert rules")
    session.add(task)
    session.flush()
    plan_ready(session, m)
    record_event(
        session,
        "task.state_changed",
        {"task_id": task.id, "from": "running", "to": "needs_human", "reason": "secret log"},
    )
    record_event(session, "task.state_changed", {"task_id": task.id, "from": "a", "to": "done"})
    record_event(
        session,
        "provider.paused",
        {"provider_id": "claude", "reason": "credit", "until": "2026-12-21T15:30:00+00:00"},
    )
    record_event(session, "run.activity", {"task_id": task.id})
    session.commit()
    events = session.scalars(select(Event).order_by(Event.seq)).all()
    url = "https://sads.example.test"
    en = [notice_for(session, e, dashboard_url=url) for e in events]
    assert [n.kind if n else None for n in en] == [
        "mission.plan_ready",
        "task.needs_human",
        None,
        "provider.paused",
        None,
    ]
    plan, needs, _, paused, _ = en
    assert plan and plan.title == "Plan ready for approval" and plan.project == "stock"
    assert plan.text.startswith("3 tasks proposed for: Add a stock alert")
    assert len(plan.text) < 250  # the goal is shortened
    assert plan.link == f"{url}/#/missions/{m.id}"
    assert needs and needs.link == f"{url}/#/tasks/{task.id}" and needs.text == "Alert rules"
    assert "secret log" not in needs.text  # the reason text stays on the machine
    assert paused and paused.title == "Provider claude paused"
    assert "Out of credit" in paused.text and "15:30" in paused.text
    fr = notice_for(session, events[0], dashboard_url=url, language="fr")
    assert fr and fr.title == "Plan prêt à approuver" and fr.link_label == "Ouvrir dans SADS"


def test_each_service_gets_its_own_format() -> None:
    notice = Notice(
        kind="mission.completed",
        title="Mission completed",
        text="Add a stock alert",
        link="https://sads.example.test/#/missions/m1",
        seq=7,
        project="stock",
        ids={"mission_id": "m1"},
    )
    slack = body_for("slack", notice)
    assert slack == {
        "text": "*[stock] Mission completed*\nAdd a stock alert\n"
        "<https://sads.example.test/#/missions/m1|Open in SADS>"
    }
    discord = body_for("discord", notice)
    assert discord["content"].startswith("**[stock] Mission completed**")
    assert discord["allowed_mentions"] == {"parse": []}
    teams = body_for("teams", notice)
    card = teams["attachments"][0]["content"]
    assert teams["type"] == "message" and card["type"] == "AdaptiveCard"
    assert card["actions"][0]["url"] == notice.link
    as_json = body_for("json", notice)
    assert as_json["kind"] == "mission.completed" and as_json["mission_id"] == "m1"
    assert as_json["seq"] == 7


# --- the relay ----------------------------------------------------------------------------


def test_a_new_webhook_skips_history_then_gets_each_notice_once_signed(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    monkeypatch.setenv("HOOK_KEY", "signing-key-for-tests")
    configure(settings, signing_key="env://HOOK_KEY")
    with session_factory() as s:
        plan_ready(s, mission(s, goal="old goal"))  # before the webhook existed
        s.commit()
    r, _ = relay(settings, session_factory)
    assert [d.sent for d in r.round()] == [0]
    assert receiver.received == []

    with session_factory() as s:
        plan_ready(s, mission(s, goal="Add a stock alert"))
        s.commit()
    assert [d.sent for d in r.round()] == [1]
    assert [d.sent for d in r.round()] == [0]  # never twice
    (body,) = receiver.received
    assert body["kind"] == "mission.plan_ready" and "Add a stock alert" in body["text"]
    headers = receiver.headers[0]
    expected = hmac.new(b"signing-key-for-tests", receiver.raw[0], hashlib.sha256).hexdigest()
    assert headers["X-SADS-Signature"] == f"sha256={expected}"
    assert headers["X-SADS-Event"] == "mission.plan_ready"
    with session_factory() as s:
        assert webhook_status(s, ["team"])["team"]["last_ok_at"] is not None


def test_a_webhook_gets_only_its_groups_and_projects(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    configure(settings, events=["problems", "mission.completed"], projects=["stock"])
    r, _ = relay(settings, session_factory)
    r.round()
    with session_factory() as s:
        m = mission(s)
        plan_ready(s, m)  # needs_you: not wanted
        record_event(s, "budget.reached", {"provider_id": "claude", "day": "2026-12-21"})
        record_event(
            s,
            "mission.finished",
            {"mission_id": m.id, "status": "completed"},
            project_id=m.project_id,
        )
        other = Project(name="site", repo_path="/repos/site")
        s.add(other)
        s.flush()
        record_event(s, "budget.reached", {"provider_id": "x"}, project_id=other.id)
        s.commit()
    r.round()
    assert [b["kind"] for b in receiver.received] == ["mission.completed"]

    configure(settings, events=["problems"])  # every project
    r.round()
    with session_factory() as s:
        record_event(s, "budget.reached", {"provider_id": "claude", "day": "2026-12-22"})
        s.commit()
    r.round()
    assert receiver.received[-1]["title"] == "Daily budget reached: claude"


def test_failures_are_retried_then_recorded_without_the_address(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    configure(settings)
    r, waits = relay(settings, session_factory)
    r.round()
    with session_factory() as s:
        plan_ready(s, mission(s))
        s.commit()
    receiver.statuses = [503, 503, 503]
    (outcome,) = r.round()
    assert outcome.failed == 1 and len(receiver.received) == ATTEMPTS
    assert len(waits) == ATTEMPTS - 1
    assert outcome.error and "HTTP 503" in outcome.error and receiver.url not in outcome.error
    with session_factory() as s:
        failed = s.scalars(select(Event).where(Event.topic == "notify.failed")).one()
        assert failed.payload["webhook"] == "team" and receiver.url not in json.dumps(
            failed.payload
        )
        assert webhook_status(s, ["team"])["team"]["last_error"] == "webhook 'team': HTTP 503"
        assert webhook_status(s, ["team"])["team"]["waiting"] == 1
        assert failed.payload["attempt"] == 1 and failed.payload["retry_at"]
    assert r.round()[0].sent == 0  # not again at once: the retry waits a minute

    with session_factory() as s:
        plan_ready(s, mission(s, goal="second"))
        s.commit()
    receiver.statuses = [404]
    count = len(receiver.received)
    assert r.round()[0].failed == 1
    assert len(receiver.received) == count + 1  # a 4xx is not retried

    receiver.statuses = [429, 200]
    with session_factory() as s:
        plan_ready(s, mission(s, goal="third"))
        s.commit()
    assert r.round()[0].sent == 1
    with session_factory() as s:
        assert webhook_status(s, ["team"])["team"]["last_error"] is None  # working again


def test_a_network_error_names_no_address(
    settings: Settings, session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOOK_URL", "http://127.0.0.1:9/never")
    configure(settings)
    r, _ = relay(settings, session_factory)
    r.round()
    with session_factory() as s:
        plan_ready(s, mission(s))
        s.commit()
    (outcome,) = r.round()
    assert outcome.error and outcome.error.startswith("webhook 'team': network error (")
    assert "127.0.0.1" not in outcome.error


def test_a_missing_address_keeps_the_events_until_it_is_set(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HOOK_URL", raising=False)
    configure(settings)
    r, _ = relay(settings, session_factory)
    r.round()
    with session_factory() as s:
        plan_ready(s, mission(s))
        s.commit()
    (outcome,) = r.round()
    assert outcome.error == "environment variable HOOK_URL is not set"
    monkeypatch.setenv("HOOK_URL", receiver.url)
    assert r.round()[0].sent == 1


def test_a_burst_is_cut_and_old_events_are_skipped(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    configure(settings)
    r, _ = relay(settings, session_factory)
    r.round()
    with session_factory() as s:
        m = mission(s)
        for _ in range(MAX_PER_ROUND + 5):
            plan_ready(s, m)
        s.commit()
    r.round()
    assert len(receiver.received) == MAX_PER_ROUND
    assert receiver.received[-1]["kind"] == "more"
    assert receiver.received[-1]["title"] == "6 more notices"

    with session_factory() as s:
        plan_ready(s, m)
        s.commit()
    later, _ = relay(settings, session_factory, clock=lambda: utcnow() + timedelta(days=2))
    assert later.round()[0].sent == 0  # too old to be news
    with session_factory() as s:
        newest = s.scalar(select(Event.seq).order_by(Event.seq.desc()).limit(1))
        assert s.get(NotificationCursor, "team").seq == newest  # type: ignore[union-attr]


def test_a_disabled_webhook_or_a_broken_file_sends_nothing(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    configure(settings, enabled=False)
    r, _ = relay(settings, session_factory)
    assert r.round() == []
    notifications_path(settings.home).write_text("webhooks: [oops\n", encoding="utf-8")
    assert r.round() == []


# --- API and CLI --------------------------------------------------------------------------


def test_the_dashboard_adds_tests_switches_and_removes_a_webhook(
    settings: Settings,
    engine: Engine,
    receiver: Hook,
    keychain: dict[tuple[str, str], str],
) -> None:
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/notifications").status_code == 401
    empty = client.get("/api/v1/notifications", headers=H).json()
    assert empty["webhooks"] == [] and "needs_you" in empty["groups"]

    refused = client.post(
        "/api/v1/notifications/webhooks",
        headers=H,
        json={"name": "team", "kind": "slack", "url": "http://hooks.example.test/x"},
    )
    assert refused.status_code == 400 and "https://" in refused.json()["detail"]
    assert keychain == {}
    bad_events = client.post(
        "/api/v1/notifications/webhooks",
        headers=H,
        json={"name": "team", "kind": "slack", "url": receiver.url, "events": ["all"]},
    )
    assert bad_events.status_code == 400 and keychain == {}

    added = client.post(
        "/api/v1/notifications/webhooks",
        headers=H,
        json={"name": "team", "kind": "slack", "url": receiver.url, "events": ["needs_you"]},
    )
    assert added.status_code == 201
    assert keychain == {("sads", "webhook-team"): receiver.url}
    assert receiver.url not in added.text  # the address never comes back
    assert receiver.url not in notifications_path(settings.home).read_text(encoding="utf-8")
    (hook,) = added.json()["webhooks"]
    assert hook["url_ref"] == "secret://webhook-team" and hook["enabled"] is True

    ok = client.post("/api/v1/notifications/webhooks/team/test", headers=H).json()
    assert ok == {"ok": True, "error": None}
    assert receiver.received[-1]["text"].startswith("*Test from SADS*")
    receiver.statuses = [410]
    failed = client.post("/api/v1/notifications/webhooks/team/test", headers=H).json()
    assert failed == {"ok": False, "error": "webhook 'team': HTTP 410"}
    listed = client.get("/api/v1/notifications", headers=H).json()["webhooks"][0]
    assert listed["last_error"] == "webhook 'team': HTTP 410"

    off = client.patch(
        "/api/v1/notifications/webhooks/team", headers=H, json={"enabled": False}
    ).json()
    assert off["webhooks"][0]["enabled"] is False
    fr = client.put(
        "/api/v1/notifications/settings", headers=H, json={"language": "fr", "dashboard_url": None}
    ).json()
    assert fr["language"] == "fr" and fr["links_to"].startswith("http://127.0.0.1")
    assert client.delete("/api/v1/notifications/webhooks/nope", headers=H).status_code == 404
    gone = client.delete("/api/v1/notifications/webhooks/team", headers=H).json()
    assert gone["webhooks"] == [] and keychain == {}


def test_the_cli_manages_webhooks(
    settings: Settings, engine: Engine, receiver: Hook, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    runner = CliRunner()
    out = runner.invoke(
        cli,
        [
            "notify",
            "add",
            "chat",
            "--kind",
            "discord",
            "--url-ref",
            "env://HOOK_URL",
            "--event",
            "finished",
        ],
    )
    assert out.exit_code == 0, out.output
    listed = runner.invoke(cli, ["notify", "list"])
    assert "chat" in listed.output and "finished" in listed.output
    assert "nothing sent yet" in listed.output
    sent = runner.invoke(cli, ["notify", "test", "chat"])
    assert sent.exit_code == 0, sent.output
    assert receiver.received[-1]["content"].startswith("**Test from SADS**")
    assert "last sent" in runner.invoke(cli, ["notify", "list"]).output
    assert runner.invoke(cli, ["notify", "disable", "chat"]).exit_code == 0
    assert runner.invoke(cli, ["notify", "list"]).output.startswith("off")
    bad = runner.invoke(cli, ["notify", "add", "x", "--url-ref", "https://hooks.example.test/x"])
    assert bad.exit_code == 1 and "reference" in bad.output
    assert runner.invoke(cli, ["notify", "remove", "chat"]).exit_code == 0
    assert load_notifications(settings.home).webhooks == []


@pytest.mark.parametrize("state", [TaskState.FAILED, TaskState.NEEDS_HUMAN])
def test_task_notices_link_to_the_task(session: Session, state: TaskState) -> None:
    m = mission(session)
    task = Task(project_id=m.project_id, mission_id=m.id, role="qa", title="Check totals")
    session.add(task)
    session.flush()
    event = record_event(session, "task.state_changed", {"task_id": task.id, "to": state.value})
    session.commit()
    notice = notice_for(session, event, dashboard_url="https://s.test", language="fr")
    assert (
        notice and notice.project == "stock" and notice.link == f"https://s.test/#/tasks/{task.id}"
    )
    assert notice.title in ("Une tâche a échoué", "Une tâche a besoin de vous")


def test_doctor_reports_a_failing_webhook_and_a_broken_file(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sads.ops.doctor import Level, check_notifications

    monkeypatch.setenv("HOOK_URL", receiver.url)
    config = configure(settings)
    r, _ = relay(settings, session_factory)
    with session_factory() as s:
        assert check_notifications(settings, s) == check_notifications(settings, s)
        (ok,) = check_notifications(settings, s)
        assert ok.level is Level.OK
    receiver.statuses = [401]
    with pytest.raises(Exception, match="HTTP 401"):
        r.test(config, config.webhooks[0])
    with session_factory() as s:
        (warn,) = check_notifications(settings, s)
    assert warn.level is Level.WARN and warn.message == "webhook 'team': HTTP 401"
    assert "sads notify test team" in warn.hint
    notifications_path(settings.home).write_text("webhooks: [oops\n", encoding="utf-8")
    with session_factory() as s:
        (broken,) = check_notifications(settings, s)
    assert broken.level is Level.FAIL


def test_a_failed_notice_is_sent_again_later_then_given_up(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    configure(settings)
    now = [utcnow()]
    r, _ = relay(settings, session_factory, clock=lambda: now[0])
    r.round()
    with session_factory() as s:
        plan_ready(s, mission(s))
        s.commit()
    receiver.statuses = [500] * ATTEMPTS
    assert r.round()[0].failed == 1
    count = len(receiver.received)
    now[0] += timedelta(seconds=30)
    assert r.round()[0].sent == 0 and len(receiver.received) == count  # not yet
    now[0] += timedelta(seconds=31)
    (ok,) = r.round()
    assert ok.sent == 1 and receiver.received[-1]["kind"] == "mission.plan_ready"
    with session_factory() as s:
        assert webhook_status(s, ["team"])["team"] == {
            "last_ok_at": now[0].isoformat(),
            "last_error": None,
            "last_error_at": None,
            "waiting": 0,
        }

    # A receiver that keeps failing: sent again after each delay, then given up.
    with session_factory() as s:
        plan_ready(s, mission(s, goal="second"))
        s.commit()
    receiver.statuses = [500] * 1000
    assert r.round()[0].failed == 1
    for delay in BACKOFF:
        now[0] += delay + timedelta(seconds=1)
        assert r.round()[0].failed == 1
    with session_factory() as s:
        assert s.scalar(select(NotificationRetry)) is None
        last = s.scalars(
            select(Event).where(Event.topic == "notify.failed").order_by(Event.seq.desc())
        ).first()
        assert last is not None
        assert last.payload["attempt"] == len(BACKOFF) + 1 and last.payload["retry_at"] is None
        assert receiver.url not in json.dumps(last.payload)
    now[0] += timedelta(days=1)
    assert r.round()[0].failed == 0  # nothing left to send


def test_retries_older_than_a_day_or_of_a_removed_webhook_are_dropped(
    settings: Settings,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    configure(settings)
    now = [utcnow()]
    r, _ = relay(settings, session_factory, clock=lambda: now[0])
    r.round()
    with session_factory() as s:
        plan_ready(s, mission(s))
        s.commit()
    receiver.statuses = [500] * ATTEMPTS
    assert r.round()[0].failed == 1

    # Switched off for more than a day: the waiting notice is given up, not sent late.
    update_webhook(settings.home, "team", enabled=False)
    now[0] += timedelta(hours=25)
    assert r.round() == []
    update_webhook(settings.home, "team", enabled=True)
    count = len(receiver.received)
    assert r.round()[0].sent == 0 and len(receiver.received) == count
    with session_factory() as s:
        last = s.scalars(
            select(Event).where(Event.topic == "notify.failed").order_by(Event.seq.desc())
        ).first()
        assert last is not None and last.payload["error"] == "given up: older than a day"
        assert s.scalar(select(NotificationRetry)) is None

    now[0] = utcnow()  # back to the events' own time
    with session_factory() as s:
        plan_ready(s, mission(s, goal="second"))
        s.commit()
    receiver.statuses = [500] * ATTEMPTS
    assert r.round()[0].failed == 1
    remove_webhook(settings.home, "team")
    assert r.round() == []
    with session_factory() as s:
        assert s.scalar(select(NotificationRetry)) is None


def test_the_address_of_a_webhook_can_be_changed(
    settings: Settings,
    engine: Engine,
    receiver: Hook,
    keychain: dict[tuple[str, str], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    old = "https://hooks.example.test/old"
    assert (
        client.post(
            "/api/v1/notifications/webhooks",
            headers=H,
            json={"name": "team", "kind": "slack", "url": old, "events": ["needs_you"]},
        ).status_code
        == 201
    )
    path = "/api/v1/notifications/webhooks/team"
    refused = client.patch(path, headers=H, json={"url": "http://hooks.example.test/x"})
    assert refused.status_code == 400 and keychain[("sads", "webhook-team")] == old
    both = client.patch(path, headers=H, json={"url": receiver.url, "url_ref": "env://X"})
    assert both.status_code == 400

    moved = client.patch(path, headers=H, json={"url": receiver.url})
    assert moved.status_code == 200 and receiver.url not in moved.text
    (hook,) = moved.json()["webhooks"]
    assert hook["url_ref"] == "secret://webhook-team" and hook["events"] == ["needs_you"]
    assert keychain == {("sads", "webhook-team"): receiver.url}
    assert client.post(f"{path}/test", headers=H).json() == {"ok": True, "error": None}

    # To an environment variable: the address SADS kept is no longer needed.
    monkeypatch.setenv("TEAM_HOOK", receiver.url)
    bad = client.patch(path, headers=H, json={"url_ref": "https://hooks.example.test/x"})
    assert bad.status_code == 400 and keychain
    to_env = client.patch(path, headers=H, json={"url_ref": "env://TEAM_HOOK"}).json()
    assert to_env["webhooks"][0]["url_ref"] == "env://TEAM_HOOK" and keychain == {}
    assert (
        client.patch("/api/v1/notifications/webhooks/nope", headers=H, json={}).status_code == 404
    )

    # The same from the command line, typing the address (it is not echoed).
    runner = CliRunner()
    out = runner.invoke(cli, ["notify", "address", "team"], input=f"{receiver.url}\n")
    assert out.exit_code == 0, out.output
    assert receiver.url not in out.output
    assert load_notifications(settings.home).webhook("team").url == "secret://webhook-team"
    assert keychain == {("sads", "webhook-team"): receiver.url}
    back = runner.invoke(cli, ["notify", "address", "team", "--url-ref", "env://TEAM_HOOK"])
    assert back.exit_code == 0, back.output
    assert keychain == {}


def alertmanager_body(status: str) -> dict[str, Any]:
    """What an Alertmanager posts (webhook format, version 4), trimmed to typical fields."""
    return {
        "version": "4",
        "groupKey": '{}:{alertname="SadsProviderPaused"}',
        "status": status,
        "receiver": "sads",
        "groupLabels": {"alertname": "SadsProviderPaused"},
        "commonLabels": {"alertname": "SadsProviderPaused"},
        "externalURL": "http://alertmanager:9093",
        "alerts": [
            {
                "status": status,
                "labels": {
                    "alertname": "SadsProviderPaused",
                    "provider": "claude",
                    "reason": "credit",
                    "severity": "warning",
                },
                "annotations": {"summary": "Provider claude paused (credit) for 15 minutes"},
                "startsAt": "2026-12-25T10:00:00Z",
                "endsAt": "0001-01-01T00:00:00Z",
                "generatorURL": "http://prometheus:9090/graph",
                "fingerprint": "c0ffee",
            }
        ],
    }


def test_prometheus_alerts_reach_the_webhooks_through_sads(
    settings: Settings,
    engine: Engine,
    session_factory: sessionmaker[Session],
    receiver: Hook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOOK_URL", receiver.url)
    configure(settings, kind="slack", events=["problems"])
    r, _ = relay(settings, session_factory)
    r.round()
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    url = "/api/v1/alerts/prometheus"
    assert client.post(url, json=alertmanager_body("firing")).status_code == 401
    got = client.post(url, headers=H, json=alertmanager_body("firing"))
    assert got.json() == {"received": 1}
    assert r.round()[0].sent == 1
    text = receiver.received[-1]["text"]
    assert text.startswith("*Alert: SadsProviderPaused*")
    assert "Provider claude paused (credit) for 15 minutes" in text and "#/charts" in text

    client.post(url, headers=H, json=alertmanager_body("resolved"))
    assert r.round()[0].sent == 1
    assert receiver.received[-1]["text"].startswith("*Resolved: SadsProviderPaused*")
    with session_factory() as s:
        events = s.scalars(select(Event).where(Event.topic == "monitoring.alert")).all()
        assert [e.payload["status"] for e in events] == ["firing", "resolved"]
        assert events[0].payload["provider"] == "claude"
        assert "generatorURL" not in json.dumps(events[0].payload)  # only what people need

    too_many = alertmanager_body("firing")
    too_many["alerts"] = too_many["alerts"] * 51
    assert client.post(url, headers=H, json=too_many).status_code == 422
    unknown = alertmanager_body("firing")
    unknown["alerts"][0]["status"] = "pending"
    assert client.post(url, headers=H, json=unknown).status_code == 422
