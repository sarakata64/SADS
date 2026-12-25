"""SADS's figures in the Prometheus text format, for Prometheus and Grafana.

Everything is read from the database when Prometheus asks (``GET /api/v1/metrics/
prometheus``, behind the API token): nothing is stored twice. Counters (``*_total``) count
every recorded run, gate result or event since the database was created, so Prometheus's
``rate()`` and ``increase()`` work on them. Gauges describe now.

Labels carry names only (project, role, provider, model, gate, state). No goal, title,
path, error text or secret ever appears here.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from sads import __version__
from sads.core.enums import ApprovalStatus, MissionStatus, RunOutcome, TaskState
from sads.core.errors import ConfigurationError
from sads.core.settings import Settings
from sads.db.models import (
    Approval,
    Event,
    GateResult,
    Mission,
    NotificationCursor,
    NotificationRetry,
    Project,
    Run,
    SchedulerHeartbeat,
    Task,
)
from sads.db.types import utcnow
from sads.orchestrator.control import scheduling_wish
from sads.orchestrator.provider_pause import current_pause

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"
STALE_AFTER = timedelta(seconds=60)
# Events whose count says something about the work (not one per tool call).
COUNTED_TOPICS = (
    "mission.created",
    "mission.approved",
    "mission.finished",
    "mission.delivered",
    "mission.cancelled",
    "mission.planning_failed",
    "approval.requested",
    "approval.decided",
    "provider.paused",
    "provider.resumed",
    "budget.reached",
    "notify.failed",
    "knowledge.lesson_captured",
)


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _number(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(float(value))


@dataclass
class Family:
    name: str
    kind: str  # counter | gauge | summary
    help: str
    samples: list[tuple[str, dict[str, str], float]] = field(default_factory=list)

    def add(self, value: float, *, suffix: str = "", **labels: str) -> None:
        self.samples.append((suffix, labels, float(value)))

    def render(self) -> list[str]:
        lines = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} {self.kind}"]
        for suffix, labels, value in self.samples:
            name = self.name + suffix
            inner = ",".join(f'{k}="{_escape(v)}"' for k, v in sorted(labels.items()))
            lines.append(
                f"{name}{{{inner}}} {_number(value)}" if inner else f"{name} {_number(value)}"
            )
        return lines


def _value(enum_or_str: object) -> str:
    return str(getattr(enum_or_str, "value", enum_or_str))


def collect(session: Session, settings: Settings, *, now: datetime | None = None) -> list[Family]:
    now = now or utcnow()
    names = dict(session.execute(select(Project.id, Project.name)).all())

    def project(pid: str | None) -> str:
        return names.get(pid or "", "") if pid else ""

    out: list[Family] = []

    info = Family("sads_info", "gauge", "SADS version (always 1).")
    info.add(1, version=__version__)
    out.append(info)

    # --- runs ---------------------------------------------------------------------------
    runs = Family("sads_runs_total", "counter", "Agent runs started, by outcome.")
    tokens = Family("sads_tokens_total", "counter", "Tokens used by agent runs.")
    cost = Family("sads_cost_usd_total", "counter", "Estimated cost of agent runs, in USD.")
    seconds = Family("sads_run_duration_seconds", "summary", "Duration of finished runs.")
    duration = (func.julianday(Run.ended_at) - func.julianday(Run.started_at)) * 86_400.0
    done = Run.ended_at.is_not(None)
    for row in session.execute(
        select(
            Run.project_id,
            Run.role,
            Run.provider_id,
            Run.model,
            Run.outcome,
            func.count(Run.id),
            func.coalesce(func.sum(Run.tokens_in), 0),
            func.coalesce(func.sum(Run.tokens_out), 0),
            func.coalesce(func.sum(Run.cost_estimate), 0.0),
            func.coalesce(func.sum(case((done, duration), else_=0.0)), 0.0),
            func.sum(case((done, 1), else_=0)),
        ).group_by(Run.project_id, Run.role, Run.provider_id, Run.model, Run.outcome)
    ):
        pid, role, provider, model, outcome, n, t_in, t_out, usd, secs, n_done = row
        base = {"project": project(pid), "role": role or "", "provider": provider, "model": model}
        runs.add(n, **base, outcome=_value(outcome))
        tokens.add(t_in, **base, direction="in")
        tokens.add(t_out, **base, direction="out")
        cost.add(usd, **base)
        if n_done:
            seconds.add(secs, suffix="_sum", **base)
            seconds.add(n_done, suffix="_count", **base)
    active = Family("sads_runs_active", "gauge", "Agent runs in progress now.")
    for pid, role, provider, n in session.execute(
        select(Run.project_id, Run.role, Run.provider_id, func.count(Run.id))
        .where(Run.outcome == RunOutcome.RUNNING)
        .group_by(Run.project_id, Run.role, Run.provider_id)
    ):
        active.add(n, project=project(pid), role=role or "", provider=provider)
    out += [runs, active, tokens, cost, seconds]

    # --- gates --------------------------------------------------------------------------
    gates = Family("sads_gate_results_total", "counter", "Gate results, by status.")
    gate_secs = Family("sads_gate_duration_seconds", "summary", "Time spent in gates.")
    gate_project = func.coalesce(Task.project_id, Mission.project_id)
    for pid, gate, status, n, secs in session.execute(
        select(
            gate_project,
            GateResult.gate,
            GateResult.status,
            func.count(GateResult.id),
            func.coalesce(func.sum(GateResult.duration_s), 0.0),
        )
        .outerjoin(Task, Task.id == GateResult.task_id)
        .outerjoin(Mission, Mission.id == GateResult.mission_id)
        .group_by(gate_project, GateResult.gate, GateResult.status)
    ):
        gates.add(n, project=project(pid), gate=gate, status=_value(status))
        labels = {"project": project(pid), "gate": gate, "status": _value(status)}
        gate_secs.add(secs, suffix="_sum", **labels)
        gate_secs.add(n, suffix="_count", **labels)
    out += [gates, gate_secs]

    # --- work now -----------------------------------------------------------------------
    tasks = Family("sads_tasks", "gauge", "Tasks now, by state.")
    counts = {
        (pid, _value(state)): n
        for pid, state, n in session.execute(
            select(Task.project_id, Task.state, func.count(Task.id)).group_by(
                Task.project_id, Task.state
            )
        )
    }
    for pid in sorted({p for p, _ in counts} | set(names)):
        for state in TaskState:
            tasks.add(counts.get((pid, state.value), 0), project=project(pid), state=state.value)
    missions = Family("sads_missions", "gauge", "Missions now, by status.")
    mcounts = dict(
        ((pid, _value(st)), n)
        for pid, st, n in session.execute(
            select(Mission.project_id, Mission.status, func.count(Mission.id)).group_by(
                Mission.project_id, Mission.status
            )
        )
    )
    for pid in sorted({p for p, _ in mcounts} | set(names)):
        for mstatus in MissionStatus:
            missions.add(
                mcounts.get((pid, mstatus.value), 0), project=project(pid), status=mstatus.value
            )
    pending = Family("sads_approvals_pending", "gauge", "Approvals waiting for a person.")
    pending.add(
        session.scalar(
            select(func.count(Approval.id)).where(Approval.status == ApprovalStatus.PENDING)
        )
        or 0
    )
    out += [tasks, missions, pending]

    # --- scheduler ----------------------------------------------------------------------
    alive = session.scalars(
        select(SchedulerHeartbeat).where(SchedulerHeartbeat.seen_at >= now - STALE_AFTER)
    ).all()
    wish = scheduling_wish(session)
    up = Family("sads_scheduler_up", "gauge", "1 when at least one scheduler is alive.")
    up.add(1 if alive else 0)
    procs = Family("sads_scheduler_processes", "gauge", "Scheduler processes alive.")
    procs.add(len(alive))
    paused = Family("sads_scheduler_paused", "gauge", "1 when a person paused scheduling.")
    paused.add(1 if wish.paused else 0)
    limit = Family("sads_scheduler_concurrency", "gauge", "Tasks allowed to run at once.")
    limit.add(wish.concurrency or settings.max_concurrency)
    out += [up, procs, paused, limit]

    # --- providers ----------------------------------------------------------------------
    try:
        from sads.providers.config import load_providers

        providers = load_providers(settings.home).providers
    except ConfigurationError:
        providers = {}
    p_paused = Family("sads_provider_paused", "gauge", "1 while SADS does not use a provider.")
    budget = Family("sads_provider_daily_budget_usd", "gauge", "Daily budget of a provider.")
    spent = Family("sads_provider_spent_today_usd", "gauge", "Estimated spending today (UTC).")
    enabled = Family("sads_provider_enabled", "gauge", "1 when a provider is switched on.")
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    for pid_, spec in sorted(providers.items()):
        pause = current_pause(session, pid_, now)
        p_paused.add(1 if pause else 0, provider=pid_, reason=pause.reason.value if pause else "")
        enabled.add(1 if spec.enabled else 0, provider=pid_)
        if spec.daily_budget_usd is not None:
            budget.add(spec.daily_budget_usd, provider=pid_)
        spent.add(
            float(
                session.scalar(
                    select(func.coalesce(func.sum(Run.cost_estimate), 0.0)).where(
                        Run.provider_id == pid_, Run.started_at >= midnight
                    )
                )
                or 0.0
            ),
            provider=pid_,
        )
    out += [enabled, p_paused, budget, spent]

    # --- events and webhooks ------------------------------------------------------------
    events = Family("sads_events_total", "counter", "Recorded events of interest, by topic.")
    ecounts = dict(
        session.execute(
            select(Event.topic, func.count(Event.seq))
            .where(Event.topic.in_(COUNTED_TOPICS))
            .group_by(Event.topic)
        ).all()
    )
    for topic in COUNTED_TOPICS:
        events.add(ecounts.get(topic, 0), topic=topic)
    failing = Family("sads_webhook_failing", "gauge", "1 when a webhook's last delivery failed.")
    for c in session.scalars(select(NotificationCursor)):
        bad = c.last_error_at is not None and (
            c.last_ok_at is None or c.last_error_at > c.last_ok_at
        )
        failing.add(1 if bad else 0, webhook=c.name)
    waiting = Family(
        "sads_webhook_waiting", "gauge", "Notices waiting to be sent again to a webhook."
    )
    retries: dict[str, int] = dict(
        session.execute(
            select(NotificationRetry.webhook, func.count()).group_by(NotificationRetry.webhook)
        ).all()
    )
    for c in session.scalars(select(NotificationCursor)):
        waiting.add(retries.get(c.name, 0), webhook=c.name)
    out += [events, failing, waiting]
    return out


def render(families: Iterable[Family]) -> str:
    lines: list[str] = []
    for family in families:
        lines += family.render()
    return "\n".join(lines) + "\n"
