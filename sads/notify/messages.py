"""From an event to a notice a person can read in a chat: a title, one sentence, a link.

Only what a person needs is sent out: the project name, the mission goal or the task title
(shortened), and a link to the dashboard. Transcripts, diffs, tool output and raw error
text never leave the machine.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from sads.db.models import Event, Mission, Project, Task

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "mission.plan_ready": "Plan ready for approval",
        "mission.plan_ready.text": "{n} tasks proposed for: {goal}",
        "approval.requested": "Approval needed: {what}",
        "approval.requested.text": "A person must decide before SADS goes on.",
        "task.needs_human": "A task needs you",
        "task.failed": "A task failed",
        "task.text": "{title}",
        "mission.completed": "Mission completed",
        "mission.failed": "Mission failed",
        "mission.cancelled": "Mission cancelled",
        "mission.planning_failed": "Planning failed",
        "mission.text": "{goal}",
        "mission.delivered": "Mission delivered",
        "mission.delivered.text": "{goal} (to {target}, commit {commit})",
        "provider.paused": "Provider {provider} paused",
        "provider.paused.text": "{reason}. Its tasks wait; SADS tries again around {until} UTC.",
        "budget.reached": "Daily budget reached: {provider}",
        "budget.reached.text": "Its tasks wait until the next day (UTC).",
        "roadmap.proposed": "Missions proposed from {spec}",
        "roadmap.proposed.text": "{n} missions to review before they go into the queue.",
        "roadmap.failed": "No missions proposed from {spec}",
        "roadmap.failed.text": "The Project Manager could not propose them; see the dashboard.",
        "alert.firing": "Alert: {name}",
        "alert.resolved": "Resolved: {name}",
        "alert.text": "{summary}",
        "test": "Test from SADS",
        "test.text": "This webhook works.",
        "more": "{n} more notices",
        "more.text": "Too many at once; see the dashboard.",
        "open": "Open in SADS",
        "reason.credit": "Out of credit",
        "reason.usage_limit": "Usage limit reached",
        "reason.rate_limit": "Rate limited",
        "reason.outage": "Service unavailable",
        "reason.network": "Network unreachable",
        "approval.plan": "a plan",
        "approval.merge_protected": "a merge into a protected branch",
        "approval.push": "a push",
        "approval.deploy": "a deployment",
        "approval.destructive_command": "a destructive command",
        "approval.secret_access": "access to a secret",
        "approval.budget_raise": "a budget raise",
        "approval.knowledge_promote": "a lesson for every project",
    },
    "fr": {
        "mission.plan_ready": "Plan prêt à approuver",
        "mission.plan_ready.text": "{n} tâches proposées pour : {goal}",
        "approval.requested": "Approbation requise : {what}",
        "approval.requested.text": "Une personne doit décider avant que SADS continue.",
        "task.needs_human": "Une tâche a besoin de vous",
        "task.failed": "Une tâche a échoué",
        "task.text": "{title}",
        "mission.completed": "Mission terminée",
        "mission.failed": "Mission en échec",
        "mission.cancelled": "Mission annulée",
        "mission.planning_failed": "La planification a échoué",
        "mission.text": "{goal}",
        "mission.delivered": "Mission livrée",
        "mission.delivered.text": "{goal} (sur {target}, commit {commit})",
        "provider.paused": "Fournisseur {provider} en pause",
        "provider.paused.text": (
            "{reason}. Ses tâches attendent ; SADS réessaie vers {until} UTC."
        ),
        "budget.reached": "Budget journalier atteint : {provider}",
        "budget.reached.text": "Ses tâches attendent le jour suivant (UTC).",
        "roadmap.proposed": "Missions proposées à partir de {spec}",
        "roadmap.proposed.text": "{n} missions à relire avant qu'elles entrent dans la file.",
        "roadmap.failed": "Aucune mission proposée à partir de {spec}",
        "roadmap.failed.text": (
            "Le chef de projet n'a pas pu les proposer ; voir le tableau de bord."
        ),
        "alert.firing": "Alerte : {name}",
        "alert.resolved": "Résolue : {name}",
        "alert.text": "{summary}",
        "test": "Test depuis SADS",
        "test.text": "Ce webhook fonctionne.",
        "more": "{n} notifications de plus",
        "more.text": "Trop d'un coup ; voir le tableau de bord.",
        "open": "Ouvrir dans SADS",
        "reason.credit": "Crédit épuisé",
        "reason.usage_limit": "Limite d'usage atteinte",
        "reason.rate_limit": "Trop de requêtes",
        "reason.outage": "Service indisponible",
        "reason.network": "Réseau injoignable",
        "approval.plan": "un plan",
        "approval.merge_protected": "une fusion dans une branche protégée",
        "approval.push": "un push",
        "approval.deploy": "un déploiement",
        "approval.destructive_command": "une commande destructive",
        "approval.secret_access": "l'accès à un secret",
        "approval.budget_raise": "une hausse de budget",
        "approval.knowledge_promote": "une leçon pour tous les projets",
    },
}
SHORT = 200


@dataclass(frozen=True)
class Notice:
    kind: str  # one of sads.notify.config.NOTICE_KINDS, or "test" / "more"
    title: str
    text: str
    link: str | None
    seq: int | None = None
    ts: datetime | None = None
    project_id: str | None = None
    project: str | None = None
    ids: dict[str, str] = field(default_factory=dict)  # mission_id, task_id, approval_id
    link_label: str = "Open in SADS"


def _short(text: str | None) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= SHORT else text[: SHORT - 1] + "…"


def _kind(event: Event) -> str | None:
    p = event.payload
    match event.topic:
        case "mission.plan_attached":
            return "mission.plan_ready"
        case "mission.finished":
            status = p.get("status")
            return f"mission.{status}" if status in ("completed", "failed") else None
        case "task.state_changed":
            to = p.get("to")
            return f"task.{to}" if to in ("needs_human", "failed") else None
        case "monitoring.alert":
            status = p.get("status")
            return f"alert.{status}" if status in ("firing", "resolved") else None
        case (
            "approval.requested"
            | "mission.delivered"
            | "mission.cancelled"
            | "mission.planning_failed"
            | "provider.paused"
            | "budget.reached"
            | "roadmap.proposed"
            | "roadmap.failed"
        ):
            return event.topic
    return None


def notice_for(
    session: Session, event: Event, *, dashboard_url: str, language: str = "en"
) -> Notice | None:
    """The notice for ``event``, or ``None`` when the event is not one people are told
    about."""
    kind = _kind(event)
    if kind is None:
        return None
    words = TEXT.get(language, TEXT["en"])
    p: dict[str, Any] = event.payload
    mission = session.get(Mission, p["mission_id"]) if p.get("mission_id") else None
    task = session.get(Task, p["task_id"]) if p.get("task_id") else None
    if mission is None and task is not None and task.mission_id:
        mission = session.get(Mission, task.mission_id)
    project_id = event.project_id or (task.project_id if task else None)
    project_id = project_id or (mission.project_id if mission else None)
    project = session.get(Project, project_id) if project_id else None
    goal = _short(mission.goal if mission else "")
    ids = {k: str(p[k]) for k in ("mission_id", "task_id", "approval_id") if p.get(k)}

    title_key, text_key, values = kind, f"{kind}.text", {"goal": goal}
    link = f"#/missions/{mission.id}" if mission else None
    if kind == "mission.plan_ready":
        values["n"] = str(p.get("tasks", "?"))
    elif kind == "approval.requested":
        what = str(p.get("kind", ""))
        values["what"] = words.get(f"approval.{what}", what)
        link = "#/approvals"
    elif kind.startswith("task."):
        text_key = "task.text"
        values["title"] = _short(task.title if task else "")
        link = f"#/tasks/{task.id}" if task else link
    elif kind == "mission.delivered":
        values["target"] = str(p.get("target", ""))
        values["commit"] = str(p.get("commit", ""))[:10]
    elif kind in (
        "mission.completed",
        "mission.failed",
        "mission.cancelled",
        "mission.planning_failed",
    ):
        text_key = "mission.text"
    elif kind == "provider.paused":
        values["provider"] = str(p.get("provider_id", ""))
        reason = str(p.get("reason", ""))
        values["reason"] = words.get(f"reason.{reason}", reason)
        until = str(p.get("until", ""))
        values["until"] = until[11:16] if len(until) >= 16 else until
        link = "#/providers"
    elif kind == "budget.reached":
        values["provider"] = str(p.get("provider_id", ""))
        link = "#/costs"
    elif kind.startswith("roadmap."):
        values["spec"] = _short(str(p.get("spec", "")))
        values["n"] = str(p.get("missions", "?"))
        link = f"#/queue/{project_id}" if project_id else "#/queue"
    elif kind.startswith("alert."):
        text_key = "alert.text"
        values["name"] = _short(str(p.get("alertname", "")))
        values["summary"] = _short(str(p.get("summary") or p.get("alertname", "")))
        link = "#/charts"
    return Notice(
        kind=kind,
        title=words[title_key].format(**values),
        text=words[text_key].format(**values),
        link=f"{dashboard_url}/{link}" if link else dashboard_url,
        seq=event.seq,
        ts=event.ts,
        project_id=project_id,
        project=project.name if project else None,
        ids=ids,
        link_label=words["open"],
    )


def simple_notice(kind: str, *, dashboard_url: str, language: str = "en", n: int = 0) -> Notice:
    """The notices SADS makes up itself: a test message, or "N more"."""
    words = TEXT.get(language, TEXT["en"])
    return Notice(
        kind=kind,
        title=words[kind].format(n=n),
        text=words[f"{kind}.text"],
        link=dashboard_url,
        link_label=words["open"],
    )
