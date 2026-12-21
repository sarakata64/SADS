"""``sads doctor``: find what stops SADS from making progress, and say what to do.

Every check reads state only: it never starts, stops or changes anything. A finding has a
level (``ok``, ``info``, ``warn``, ``fail``), a message and, when something should be
done, a hint with the command to run. ``fail`` means work cannot progress until it is
fixed.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from datetime import time as dtime
from enum import StrEnum
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from sads.core.enums import ApprovalStatus, MissionStatus, ProjectStatus, TaskState
from sads.core.settings import Settings
from sads.db.models import Approval, Mission, Project, ProviderVerification, Run, Task
from sads.db.types import utcnow
from sads.orchestrator.control import scheduling_wish
from sads.orchestrator.provider_pause import current_pause
from sads.providers.availability import PauseReason

STUCK_AFTER = timedelta(hours=2)
BUDGET_WARN_RATIO = 0.8
WAITING_STATES = (TaskState.PENDING, TaskState.READY, TaskState.RETRY_WAIT)
ACTIVE_STATES = (TaskState.RUNNING, TaskState.GATING, TaskState.REVIEW, TaskState.INTEGRATING)


class Level(StrEnum):
    OK = "ok"
    INFO = "info"
    WARN = "warn"
    FAIL = "fail"


@dataclass(frozen=True)
class Finding:
    area: str
    level: Level
    message: str
    hint: str = ""


def api_base_url(settings: Settings, port: int | None = None) -> str:
    host = settings.api_host
    if host in ("0.0.0.0", "::", ""):  # noqa: S104 (only to build a local URL)
        host = "127.0.0.1"
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port or settings.api_port}"


def check_installation(settings: Settings) -> list[Finding]:
    """Checks that need no database: SADS_HOME, disk, dashboard build."""
    out: list[Finding] = []
    try:
        free = shutil.disk_usage(settings.home).free
    except OSError as exc:
        return [Finding("home", Level.FAIL, f"{settings.home}: {exc}", "run 'sads init'")]
    out.append(Finding("home", Level.OK, str(settings.home)))
    if free < settings.min_free_disk_bytes:
        out.append(
            Finding("disk", Level.FAIL, f"only {free // 1_000_000} MB free", "free disk space")
        )
    else:
        out.append(Finding("disk", Level.OK, f"{free // 1_000_000} MB free"))
    if (settings.effective_dashboard_dir / "index.html").is_file():
        out.append(Finding("dashboard", Level.OK, "built"))
    else:
        out.append(
            Finding(
                "dashboard",
                Level.WARN,
                "not built: the API works, the web dashboard does not",
                "cd dashboard; npm ci; npm run build",
            )
        )
    return out


def check_providers(
    settings: Settings,
    session: Session | None,
    *,
    which: Callable[[str], str | None] = shutil.which,
    now: datetime | None = None,
) -> list[Finding]:
    from sads.core.errors import SADSError
    from sads.providers.config import load_providers, providers_path

    try:
        config = load_providers(settings.home)
    except SADSError as exc:
        return [Finding("providers", Level.FAIL, str(exc), f"fix {providers_path(settings.home)}")]
    enabled = {pid: spec for pid, spec in config.providers.items() if spec.enabled}
    if not enabled:
        return [
            Finding(
                "providers",
                Level.FAIL,
                "no enabled provider: no agent can run",
                "sads provider init-claude (or see docs/providers.md)",
            )
        ]
    out: list[Finding] = []
    for pid, spec in enabled.items():
        command = spec.command or (spec.command_template[0] if spec.command_template else None)
        if command is None and spec.type == "claude_code":
            command = "claude"
        if command is not None and which(command) is None:
            out.append(
                Finding(
                    f"provider:{pid}",
                    Level.FAIL,
                    f"command '{command}' is not on PATH",
                    f"install it, or set 'command' for '{pid}' in providers.yaml",
                )
            )
            continue
        if session is None:
            out.append(Finding(f"provider:{pid}", Level.OK, f"{len(spec.models)} models"))
            continue
        unverified = [m for m in spec.models if not _verified(session, pid, m)]
        if unverified:
            out.append(
                Finding(
                    f"provider:{pid}",
                    Level.WARN,
                    f"not verified on this machine: {', '.join(unverified)}",
                    f"sads provider test {pid}",
                )
            )
        else:
            out.append(Finding(f"provider:{pid}", Level.OK, "every model verified"))
        if spec.daily_budget_usd is not None:
            out.append(_budget(session, pid, spec.daily_budget_usd, now or utcnow()))
        pause = current_pause(session, pid, now or utcnow())
        if pause is not None:
            fix = (
                f"top up the account, then 'sads provider resume {pid}'"
                if pause.reason is PauseReason.CREDIT
                else f"wait, or 'sads provider resume {pid}' to try now"
            )
            out.append(
                Finding(
                    f"paused:{pid}",
                    Level.WARN,
                    f"paused: {pause.describe()}; its tasks wait without losing attempts",
                    fix,
                )
            )
    return out


def _verified(session: Session, provider_id: str, model: str) -> bool:
    latest = session.scalar(
        select(ProviderVerification)
        .where(ProviderVerification.provider_id == provider_id, ProviderVerification.model == model)
        .order_by(ProviderVerification.created_at.desc())
        .limit(1)
    )
    return bool(latest and latest.ok)


def spent_today(session: Session, provider_id: str, now: datetime) -> float:
    midnight = datetime.combine(now.date(), dtime(0), tzinfo=UTC)
    total = session.scalar(
        select(func.coalesce(func.sum(Run.cost_estimate), 0.0)).where(
            Run.provider_id == provider_id, Run.started_at >= midnight
        )
    )
    return float(total or 0.0)


def _budget(session: Session, pid: str, budget: float, now: datetime) -> Finding:
    spent = spent_today(session, pid, now)
    text = f"${spent:.2f} of ${budget:.2f} spent today (UTC)"
    if spent >= budget:
        return Finding(
            f"budget:{pid}",
            Level.FAIL,
            f"daily budget reached: {text}; no task goes to this provider before midnight UTC",
            "wait, or raise daily_budget_usd in providers.yaml and restart 'sads run'",
        )
    if budget > 0 and spent >= BUDGET_WARN_RATIO * budget:
        return Finding(f"budget:{pid}", Level.WARN, text)
    return Finding(f"budget:{pid}", Level.OK, text)


def check_services(
    settings: Settings,
    session: Session,
    *,
    api_alive: Callable[[str], bool],
    now: datetime | None = None,
) -> list[Finding]:
    from sads.monitoring.metrics import scheduler_status

    out: list[Finding] = []
    url = api_base_url(settings)
    if api_alive(url):
        out.append(Finding("api", Level.OK, f"answering on {url}"))
    else:
        out.append(Finding("api", Level.WARN, f"not answering on {url}", "sads up"))
    sched = scheduler_status(session, now=now)
    waiting = session.scalar(
        select(func.count()).select_from(Task).where(Task.state.in_(WAITING_STATES))
    )
    if sched.ok and scheduling_wish(session).paused:
        out.append(
            Finding(
                "scheduler",
                Level.WARN,
                sched.detail,
                "sads scheduler resume (or Resume on the dashboard's Overview)",
            )
        )
    elif sched.ok:
        out.append(Finding("scheduler", Level.OK, sched.detail))
    elif waiting:
        out.append(
            Finding(
                "scheduler",
                Level.FAIL,
                f"{waiting} tasks are waiting but no scheduler is running",
                "sads up (or sads run)",
            )
        )
    else:
        out.append(Finding("scheduler", Level.INFO, sched.detail))
    return out


def check_notifications(settings: Settings, session: Session) -> list[Finding]:
    """Webhooks whose last delivery failed, or a file that does not validate."""
    from sads.core.errors import ConfigurationError
    from sads.notify.config import load_notifications, notifications_path
    from sads.notify.relay import webhook_status

    try:
        config = load_notifications(settings.home)
    except ConfigurationError as exc:
        return [
            Finding(
                "notifications", Level.FAIL, str(exc), f"fix {notifications_path(settings.home)}"
            )
        ]
    hooks = [w for w in config.webhooks if w.enabled]
    if not hooks:
        return []
    status = webhook_status(session, [w.name for w in hooks])
    out: list[Finding] = []
    for hook in hooks:
        error = status[hook.name]["last_error"]
        if error:
            out.append(
                Finding(
                    f"webhook:{hook.name}",
                    Level.WARN,
                    error,
                    f"check its address, then: sads notify test {hook.name}",
                )
            )
        else:
            out.append(Finding(f"webhook:{hook.name}", Level.OK, f"{hook.kind}, working"))
    return out


def check_work(session: Session, *, now: datetime | None = None) -> list[Finding]:
    now = now or utcnow()
    out: list[Finding] = []
    for project in session.scalars(
        select(Project).where(Project.status == ProjectStatus.ACTIVE).order_by(Project.name)
    ):
        repo = Path(project.repo_path)
        if not (repo / ".git").exists():
            out.append(
                Finding(
                    f"project:{project.name}",
                    Level.FAIL,
                    f"repository not found at {repo}",
                    "restore it, or register its new location with 'sads project add'",
                )
            )
    for mission in session.scalars(
        select(Mission).where(Mission.status == MissionStatus.AWAITING_PLAN_APPROVAL)
    ):
        out.append(
            Finding(
                f"mission:{mission.id[:8]}",
                Level.WARN,
                f"plan waiting for your approval: {mission.goal[:80]}",
                f"review it, then: sads mission approve {mission.id}",
            )
        )
    for mission in session.scalars(
        select(Mission).where(
            Mission.status == MissionStatus.COMPLETED, Mission.delivered_commit.is_(None)
        )
    ):
        out.append(
            Finding(
                f"mission:{mission.id[:8]}",
                Level.INFO,
                f"completed, not delivered yet: {mission.goal[:80]}",
                f"sads mission verify {mission.id}; sads mission deliver {mission.id}",
            )
        )
    for approval in session.scalars(
        select(Approval).where(Approval.status == ApprovalStatus.PENDING)
    ):
        out.append(
            Finding(
                f"approval:{approval.id[:8]}",
                Level.WARN,
                f"{approval.kind} waiting for a decision",
                f"sads approval approve {approval.id} (or reject), or the Approvals page",
            )
        )
    for task in session.scalars(select(Task).where(Task.state == TaskState.NEEDS_HUMAN)):
        reason = (task.last_error or "no error recorded").splitlines()[0][:160]
        out.append(
            Finding(
                f"task:{task.id[:8]}",
                Level.FAIL,
                f"needs you after {task.attempt} attempts: {task.title[:60]}: {reason}",
                f'fix the cause, then: sads task requeue {task.id} --reason "..."',
            )
        )
    for task in session.scalars(select(Task).where(Task.state.in_(ACTIVE_STATES))):
        updated = task.updated_at if task.updated_at.tzinfo else task.updated_at.replace(tzinfo=UTC)
        if now - updated > STUCK_AFTER:
            hours = (now - updated).total_seconds() / 3600
            out.append(
                Finding(
                    f"task:{task.id[:8]}",
                    Level.WARN,
                    f"{task.state} for {hours:.1f} h without change: {task.title[:60]}",
                    f"sads task show {task.id}; restart 'sads run' if it stopped",
                )
            )
    if not out:
        out.append(Finding("work", Level.OK, "nothing is waiting for you"))
    return out
