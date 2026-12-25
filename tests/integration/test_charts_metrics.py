"""Figures for Prometheus and Grafana, and the time series of the Charts page.

The Prometheus text is read back with the official parser (prometheus_client), and every
metric the Grafana dashboard and the alert rules use must exist in it."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from sads.api.app import create_app
from sads.core.enums import GateStatus, RunOutcome, TaskState
from sads.core.errors import ConfigurationError
from sads.core.settings import Settings
from sads.db.models import GateResult, Mission, NotificationCursor, Project, Run, Task
from sads.db.types import utcnow
from sads.monitoring.prometheus import collect, render
from sads.monitoring.series import MAX_SERIES, compute, pick_step, window
from sads.orchestrator.control import set_paused
from sads.orchestrator.events import record_event
from sads.orchestrator.provider_pause import pause_provider
from sads.providers.availability import PauseReason
from sads.providers.config import save_providers
from tests.helpers.fake_llm import fake_provider_file

ROOT = Path(__file__).resolve().parents[2]
OBS = ROOT / "docker" / "observability"
TOKEN = "m" * 43
H = {"Authorization": f"Bearer {TOKEN}"}
NOW = datetime.fromisoformat("2026-12-21T12:00:00+00:00")


def run(
    session: Session,
    project: Project,
    *,
    start: datetime,
    minutes: float | None,
    role: str = "backend-engineer",
    provider: str = "fake",
    model: str = "m1",
    outcome: RunOutcome = RunOutcome.SUCCEEDED,
    cost: float = 0.0,
    tokens: tuple[int, int] = (0, 0),
) -> Run:
    r = Run(
        project_id=project.id,
        role=role,
        provider_id=provider,
        model=model,
        runtime="test",
        started_at=start,
        ended_at=start + timedelta(minutes=minutes) if minutes is not None else None,
        outcome=outcome if minutes is not None else RunOutcome.RUNNING,
        cost_estimate=cost,
        tokens_in=tokens[0],
        tokens_out=tokens[1],
    )
    session.add(r)
    return r


@pytest.fixture
def shop(session: Session) -> Project:
    p = Project(name="shop", repo_path="/repos/shop")
    session.add(p)
    session.flush()
    return p


def families(text: str) -> dict[str, list[tuple[dict[str, str], float]]]:
    out: dict[str, list[tuple[dict[str, str], float]]] = {}
    for fam in text_string_to_metric_families(text):
        for sample in fam.samples:
            out.setdefault(sample.name, []).append((dict(sample.labels), sample.value))
    return out


def value(fams: dict[str, list[tuple[dict[str, str], float]]], name: str, **labels: str) -> float:
    return sum(
        v for lab, v in fams.get(name, []) if all(lab.get(k) == x for k, x in labels.items())
    )


# --- Prometheus ---------------------------------------------------------------------------


def test_the_prometheus_text_parses_and_counts_what_happened(
    settings: Settings, session: Session, shop: Project
) -> None:
    save_providers(settings.home, fake_provider_file(daily_budget_usd=2.0))
    run(session, shop, start=NOW - timedelta(hours=2), minutes=4, cost=0.5, tokens=(1000, 200))
    run(
        session,
        shop,
        start=NOW - timedelta(hours=1),
        minutes=2,
        outcome=RunOutcome.FAILED,
        cost=0.25,
    )
    run(session, shop, start=NOW - timedelta(minutes=5), minutes=None, role="qa-engineer")
    task = Task(project_id=shop.id, role="qa-engineer", title="Check", state=TaskState.NEEDS_HUMAN)
    session.add(task)
    session.flush()
    session.add(
        GateResult(
            task_id=task.id, gate="unit", status=GateStatus.PASSED, commit_sha="a", duration_s=3
        )
    )
    session.add(
        GateResult(
            task_id=task.id, gate="unit", status=GateStatus.FAILED, commit_sha="b", duration_s=2
        )
    )
    pause_provider(session, "fake", PauseReason.CREDIT, 900, "no credit left", now=NOW)
    set_paused(session, True, actor="user:owner")
    session.add(NotificationCursor(name="team", seq=0, last_error="HTTP 500", last_error_at=NOW))
    record_event(session, "mission.created", {"mission_id": "x"})
    session.commit()

    text = render(collect(session, settings, now=NOW))
    fams = families(text)  # the official parser accepts it
    assert value(fams, "sads_runs_total", project="shop", outcome="succeeded") == 1
    assert value(fams, "sads_runs_total", outcome="failed") == 1
    assert value(fams, "sads_runs_total", outcome="running", role="qa-engineer") == 1
    assert value(fams, "sads_runs_active", role="qa-engineer") == 1
    assert value(fams, "sads_cost_usd_total", project="shop") == pytest.approx(0.75)
    assert value(fams, "sads_tokens_total", direction="in") == 1000
    assert value(fams, "sads_run_duration_seconds_sum") == pytest.approx(360, abs=0.01)
    assert value(fams, "sads_run_duration_seconds_count") == 2
    assert value(fams, "sads_gate_results_total", gate="unit", status="passed", project="shop") == 1
    assert value(fams, "sads_gate_duration_seconds_sum", gate="unit") == 5
    assert value(fams, "sads_tasks", project="shop", state="needs_human") == 1
    assert value(fams, "sads_tasks", project="shop", state="ready") == 0  # every state is present
    assert value(fams, "sads_scheduler_up") == 0 and value(fams, "sads_scheduler_paused") == 1
    assert value(fams, "sads_provider_paused", provider="fake", reason="credit") == 1
    assert value(fams, "sads_provider_daily_budget_usd", provider="fake") == 2.0
    assert value(fams, "sads_provider_spent_today_usd", provider="fake") == pytest.approx(0.75)
    assert value(fams, "sads_webhook_failing", webhook="team") == 1
    assert value(fams, "sads_events_total", topic="mission.created") == 1
    assert "no credit left" not in text and "Check" not in text  # names only, never text


def test_grafana_and_the_alerts_use_only_metrics_that_exist(
    settings: Settings, session: Session, shop: Project
) -> None:
    save_providers(settings.home, fake_provider_file(daily_budget_usd=2.0))
    run(session, shop, start=NOW - timedelta(hours=1), minutes=1)
    session.commit()
    text = render(collect(session, settings))
    families(text)  # valid
    declared = dict(re.findall(r"^# TYPE (\S+) (\S+)$", text, flags=re.M))
    exported = {"up"}  # added by Prometheus itself
    for name, kind in declared.items():  # a family may have no sample yet
        exported |= {f"{name}_sum", f"{name}_count"} if kind == "summary" else {name}

    dashboard = json.loads(
        (OBS / "grafana" / "dashboards" / "sads.json").read_text(encoding="utf-8")
    )
    exprs = [t["expr"] for p in dashboard["panels"] for t in p.get("targets", [])]
    exprs += [v["query"]["query"] for v in dashboard["templating"]["list"]]
    rules = yaml.safe_load((OBS / "alerts.yml").read_text(encoding="utf-8"))
    exprs += [r["expr"] for g in rules["groups"] for r in g["rules"]]
    used = {m for e in exprs for m in re.findall(r"\b(sads_[a-z_]+|up)\b", e)}
    assert used and used <= exported, used - exported
    assert len(dashboard["panels"]) >= 15


def test_the_observability_files_hold_no_secret() -> None:
    prometheus = yaml.safe_load((OBS / "prometheus.yml").read_text(encoding="utf-8"))
    job = prometheus["scrape_configs"][0]
    assert job["metrics_path"] == "/api/v1/metrics/prometheus"
    assert job["authorization"] == {
        "type": "Bearer",
        "credentials_file": "/etc/prometheus/sads_token",
    }
    assert prometheus["alerting"]["alertmanagers"][0]["static_configs"][0]["targets"] == [
        "alertmanager:9093"
    ]
    manager = yaml.safe_load((OBS / "alertmanager.yml").read_text(encoding="utf-8"))
    (hook,) = manager["receivers"][0]["webhook_configs"]
    assert hook["url"].endswith("/api/v1/alerts/prometheus") and hook["send_resolved"]
    assert hook["http_config"]["authorization"] == {
        "type": "Bearer",
        "credentials_file": "/etc/alertmanager/sads_token",
    }
    compose = yaml.safe_load((OBS / "compose.yaml").read_text(encoding="utf-8"))
    assert set(compose["services"]) == {"prometheus", "alertmanager", "grafana"}
    for service in compose["services"].values():
        for port in service.get("ports", []):
            assert port.startswith("127.0.0.1:")  # never published beyond this machine


def test_the_prometheus_route_needs_the_token(settings: Settings, engine: Engine) -> None:
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/metrics/prometheus").status_code == 401
    r = client.get("/api/v1/metrics/prometheus", headers=H)
    assert r.status_code == 200 and r.headers["content-type"].startswith(
        "text/plain; version=0.0.4"
    )
    assert "sads_info" in families(r.text)


# --- time series --------------------------------------------------------------------------


def test_buckets_are_aligned_and_bounded() -> None:
    assert pick_step(timedelta(hours=1)) == 60
    assert pick_step(timedelta(hours=24)) == 900
    assert pick_step(timedelta(days=7)) == 3 * 3600
    assert pick_step(timedelta(days=30)) == 12 * 3600
    w = window(NOW + timedelta(minutes=7, seconds=13), NOW + timedelta(hours=2), 900)
    assert w.start == NOW and w.size == 8  # aligned on the quarter hour
    with pytest.raises(ConfigurationError, match="after its start"):
        window(NOW, NOW, None)
    with pytest.raises(ConfigurationError, match="buckets"):
        window(NOW - timedelta(days=30), NOW, 60)


def test_series_count_group_and_measure_runs(session: Session, shop: Project) -> None:
    start = NOW - timedelta(hours=3)
    # At most two runs at the same moment in the first hour; one ends in the second hour.
    run(session, shop, start=start + timedelta(minutes=5), minutes=20, cost=1.0, tokens=(10, 1))
    run(
        session, shop, start=start + timedelta(minutes=10), minutes=60, role="qa-engineer", cost=0.5
    )
    run(session, shop, start=start + timedelta(minutes=50), minutes=5, outcome=RunOutcome.FAILED)
    run(session, shop, start=start - timedelta(hours=5), minutes=1)  # before the range
    session.commit()

    s = compute(session, start=start, end=NOW, step=3600)
    assert len(s["buckets"]) == 3
    runs = {x["key"]: x["values"] for x in s["panels"]["runs"]}
    assert runs == {"succeeded": [2, 0, 0], "failed": [1, 0, 0]}
    assert s["panels"]["active"][0]["values"] == [2, 1, 0]  # never all three at once
    avg, p95 = s["panels"]["duration"]
    assert avg["values"][0] == pytest.approx(12.5 * 60) and avg["values"][1] == 3600
    assert avg["values"][2] is None and p95["values"][0] == pytest.approx(19.25 * 60)
    assert {x["key"]: x["values"] for x in s["panels"]["cost"]} == {"fake": [1.5, 0, 0]}
    assert s["totals"] == {
        "runs": 3,
        "cost": 1.5,
        "tokens": 11,
        "gates_passed": 0,
        "gates_failed": 0,
        "tasks_done": 0,
        "tasks_failed": 0,
        "peak_agents": 2,
    }
    by_role = compute(session, start=start, end=NOW, step=3600, group="role")
    assert {x["key"] for x in by_role["panels"]["runs"]} == {"backend-engineer", "qa-engineer"}
    by_role_cost = {x["key"]: sum(x["values"]) for x in by_role["panels"]["cost"]}
    assert by_role_cost == {"backend-engineer": 1.0, "qa-engineer": 0.5}


def test_many_groups_fold_into_other(session: Session, shop: Project) -> None:
    for i in range(MAX_SERIES + 3):
        for _ in range(i + 1):
            run(session, shop, start=NOW - timedelta(minutes=30), minutes=1, model=f"m{i:02d}")
    session.commit()
    s = compute(session, start=NOW - timedelta(hours=1), end=NOW, group="model")
    keys = [x["key"] for x in s["panels"]["runs"]]
    assert len(keys) == MAX_SERIES and keys[-1] == "other" and keys[0] == "fake/m10"
    assert sum(sum(x["values"]) for x in s["panels"]["runs"]) == s["totals"]["runs"] == 66


def test_gates_tasks_and_the_project_filter(session: Session, shop: Project) -> None:
    other = Project(name="site", repo_path="/repos/site")
    session.add(other)
    session.flush()
    mission = Mission(project_id=shop.id, goal="g")
    session.add(mission)
    t1 = Task(project_id=shop.id, role="qa-engineer", title="a")
    t2 = Task(project_id=other.id, role="qa-engineer", title="b")
    session.add_all([t1, t2])
    session.flush()
    at = NOW - timedelta(minutes=30)
    session.add_all(
        [
            GateResult(
                task_id=t1.id, gate="unit", status=GateStatus.PASSED, commit_sha="a", created_at=at
            ),
            GateResult(
                mission_id=mission.id,
                gate="unit",
                status=GateStatus.FAILED,
                commit_sha="b",
                created_at=at,
            ),
            GateResult(
                task_id=t2.id, gate="unit", status=GateStatus.PASSED, commit_sha="c", created_at=at
            ),
        ]
    )
    for task, to in ((t1, "done"), (t2, "failed"), (t1, "running")):
        e = record_event(session, "task.state_changed", {"task_id": task.id, "to": to})
        e.ts = at
    run(session, other, start=at, minutes=1)
    session.commit()

    everything = compute(session, start=NOW - timedelta(hours=1), end=NOW)
    assert everything["totals"]["gates_passed"] == 2 and everything["totals"]["gates_failed"] == 1
    assert everything["totals"]["tasks_done"] == 1 and everything["totals"]["tasks_failed"] == 1
    shop_only = compute(session, start=NOW - timedelta(hours=1), end=NOW, project="shop")
    assert shop_only["totals"]["gates_passed"] == 1 and shop_only["totals"]["gates_failed"] == 1
    assert shop_only["totals"]["tasks_done"] == 1 and shop_only["totals"]["tasks_failed"] == 0
    assert shop_only["totals"]["runs"] == 0
    with pytest.raises(ConfigurationError, match="no project"):
        compute(session, start=NOW - timedelta(hours=1), end=NOW, project="nope")
    with pytest.raises(ConfigurationError, match="group"):
        compute(session, start=NOW - timedelta(hours=1), end=NOW, group="colour")


def test_the_series_route(
    settings: Settings, engine: Engine, session: Session, shop: Project
) -> None:
    run(session, shop, start=utcnow() - timedelta(hours=2), minutes=3)
    session.commit()
    client = TestClient(create_app(settings, engine=engine, token=TOKEN))
    assert client.get("/api/v1/metrics/series").status_code == 401
    default = client.get("/api/v1/metrics/series", headers=H).json()
    assert default["totals"]["runs"] == 1 and default["step"] == 900
    week = client.get(
        "/api/v1/metrics/series",
        headers=H,
        params={"from": "2026-12-01T00:00:00", "to": "2026-12-08T00:00:00", "group": "role"},
    ).json()
    assert week["step"] == 3 * 3600 and week["start"].startswith("2026-12-01T00:00:00")
    bad = client.get("/api/v1/metrics/series", headers=H, params={"group": "colour"})
    assert bad.status_code == 422
    backwards = client.get(
        "/api/v1/metrics/series",
        headers=H,
        params={"from": "2026-12-08T00:00:00Z", "to": "2026-12-01T00:00:00Z"},
    )
    assert backwards.status_code == 400
