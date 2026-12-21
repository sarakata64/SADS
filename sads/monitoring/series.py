"""Time series for the dashboard's Charts page, computed from recorded facts.

A request names a time range and a bucket size. Each panel gives one value per bucket:
runs started (grouped by outcome, role, provider, model or project), agents at work,
run duration (average and 95th percentile of the runs that ended in the bucket), cost,
tokens, gate results and tasks finished. At most ``MAX_SERIES`` groups are kept; the
rest are added up as "other".
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from sads.core.errors import ConfigurationError
from sads.db.models import Event, GateResult, Mission, Project, Run, Task

Group = Literal["outcome", "role", "provider", "model", "project"]
GROUPS: tuple[str, ...] = ("outcome", "role", "provider", "model", "project")
MAX_BUCKETS = 500
MAX_SERIES = 8
STEPS = (60, 300, 900, 1800, 3600, 3 * 3600, 6 * 3600, 12 * 3600, 86_400)


def pick_step(span: timedelta, target: int = 96) -> int:
    """The smallest usual bucket size giving at most ``target`` buckets."""
    seconds = span.total_seconds()
    for step in STEPS:
        if seconds / step <= target:
            return step
    return STEPS[-1]


@dataclass
class Window:
    start: datetime
    end: datetime
    step: int

    @property
    def size(self) -> int:
        return max(1, math.ceil((self.end - self.start).total_seconds() / self.step))

    def index(self, at: datetime) -> int | None:
        i = int((at - self.start).total_seconds() // self.step)
        return i if 0 <= i < self.size else None

    def edges(self) -> list[datetime]:
        return [self.start + timedelta(seconds=i * self.step) for i in range(self.size)]


def window(start: datetime, end: datetime, step: int | None) -> Window:
    if end <= start:
        raise ConfigurationError("the end of the range must come after its start")
    step = step or pick_step(end - start)
    # Align on the step, so the same bucket keeps the same edges while time passes.
    epoch = int(start.timestamp())
    aligned = start - timedelta(seconds=epoch % step, microseconds=start.microsecond)
    w = Window(aligned, end, step)
    if w.size > MAX_BUCKETS:
        raise ConfigurationError(
            f"{w.size} buckets: use a larger step or a shorter range (at most {MAX_BUCKETS})"
        )
    return w


def _series(
    w: Window, counts: dict[str, list[float]], *, limit: int = MAX_SERIES
) -> list[dict[str, Any]]:
    ranked = sorted(counts.items(), key=lambda kv: (-sum(kv[1]), kv[0]))
    kept, rest = ranked[: limit - 1], ranked[limit - 1 :]
    if len(rest) == 1:
        kept, rest = ranked, []
    out = [{"key": k, "values": [round(v, 6) for v in vals]} for k, vals in kept]
    if rest:
        other = [round(sum(vals[i] for _, vals in rest), 6) for i in range(w.size)]
        out.append({"key": "other", "values": other})
    return out


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    k = (len(ordered) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


def compute(
    session: Session,
    *,
    start: datetime,
    end: datetime,
    step: int | None = None,
    group: str = "outcome",
    project: str | None = None,
) -> dict[str, Any]:
    if group not in GROUPS:
        raise ConfigurationError(f"group must be one of {list(GROUPS)}")
    w = window(start, end, step)
    names = dict(session.execute(select(Project.id, Project.name)).all())
    project_id: str | None = None
    if project:
        project_id = next((pid for pid, name in names.items() if name == project), None)
        if project_id is None:
            raise ConfigurationError(f"no project '{project}'")

    runs = session.scalars(
        select(Run).where(
            Run.started_at < w.end,
            or_(Run.ended_at.is_(None), Run.ended_at >= w.start),
            *([Run.project_id == project_id] if project_id else []),
        )
    ).all()

    def key_of(run: Run) -> str:
        match group:
            case "outcome":
                return str(getattr(run.outcome, "value", run.outcome))
            case "role":
                return run.role or "(none)"
            case "provider":
                return run.provider_id
            case "model":
                return f"{run.provider_id}/{run.model}"
        return names.get(run.project_id or "", "(none)")

    zero: Callable[[], list[float]] = lambda: [0.0] * w.size  # noqa: E731
    started: dict[str, list[float]] = defaultdict(zero)
    cost: dict[str, list[float]] = defaultdict(zero)
    tokens: dict[str, list[float]] = defaultdict(zero)
    active = [0.0] * w.size
    durations: list[list[float]] = [[] for _ in range(w.size)]
    edges = w.edges()
    for run in runs:
        i = w.index(run.started_at)
        if i is not None:
            started[key_of(run)][i] += 1
            cost[key_of(run) if group != "outcome" else run.provider_id][i] += run.cost_estimate
            tokens["in"][i] += run.tokens_in
            tokens["out"][i] += run.tokens_out
        if run.ended_at is not None:
            j = w.index(run.ended_at)
            if j is not None:
                durations[j].append((run.ended_at - run.started_at).total_seconds())

    # Agents at work: the most runs in progress at the same moment within each bucket.
    changes = sorted(
        [(r.started_at, 1) for r in runs] + [(r.ended_at, -1) for r in runs if r.ended_at],
        key=lambda c: (c[0], c[1]),  # an end before a start at the same instant
    )
    now_running, k = 0, 0
    for b, edge in enumerate(edges):
        while k < len(changes) and changes[k][0] <= edge:
            now_running += changes[k][1]
            k += 1
        peak = now_running
        stop = edge + timedelta(seconds=w.step)
        while k < len(changes) and changes[k][0] < stop:
            now_running += changes[k][1]
            peak = max(peak, now_running)
            k += 1
        active[b] = float(peak)

    gates: dict[str, list[float]] = defaultdict(zero)
    gate_project = Task.project_id if project_id else None
    query = (
        select(GateResult.created_at, GateResult.status)
        .outerjoin(Task, Task.id == GateResult.task_id)
        .outerjoin(Mission, Mission.id == GateResult.mission_id)
        .where(GateResult.created_at >= w.start, GateResult.created_at < w.end)
    )
    if gate_project is not None:
        query = query.where(or_(Task.project_id == project_id, Mission.project_id == project_id))
    for at, status in session.execute(query):
        i = w.index(at)
        if i is not None:
            gates[str(getattr(status, "value", status))][i] += 1

    finished: dict[str, list[float]] = defaultdict(zero)
    task_project = (
        dict(session.execute(select(Task.id, Task.project_id)).all()) if project_id else {}
    )
    for at, payload in session.execute(
        select(Event.ts, Event.payload).where(
            Event.topic == "task.state_changed", Event.ts >= w.start, Event.ts < w.end
        )
    ):
        to = payload.get("to")
        if to not in ("done", "failed", "needs_human"):
            continue
        if project_id and task_project.get(str(payload.get("task_id"))) != project_id:
            continue
        i = w.index(at)
        if i is not None:
            finished[str(to)][i] += 1

    avg = [round(sum(d) / len(d), 3) if d else None for d in durations]
    p95 = [round(_percentile(d, 0.95), 3) if d else None for d in durations]
    return {
        "start": w.start.isoformat(),
        "end": w.end.isoformat(),
        "step": w.step,
        "group": group,
        "project": project,
        "buckets": [e.isoformat() for e in edges],
        "panels": {
            "runs": _series(w, started),
            "active": [{"key": "agents", "values": active}],
            "duration": [{"key": "avg", "values": avg}, {"key": "p95", "values": p95}],
            "cost": _series(w, cost),
            "tokens": _series(w, tokens),
            "gates": _series(w, gates),
            "tasks": _series(w, finished),
        },
        "totals": {
            "runs": int(sum(sum(v) for v in started.values())),
            "cost": round(sum(sum(v) for v in cost.values()), 6),
            "tokens": int(sum(sum(v) for v in tokens.values())),
            "gates_passed": int(sum(gates.get("passed", []))),
            "gates_failed": int(sum(gates.get("failed", []))),
            "tasks_done": int(sum(finished.get("done", []))),
            "tasks_failed": int(sum(finished.get("failed", []))),
            "peak_agents": int(max(active, default=0)),
        },
    }
