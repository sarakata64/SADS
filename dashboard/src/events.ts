// Turns a raw event into one readable line: what happened, to which task or mission,
// and a tone for its marker. Unknown topics fall back to the topic and a few fields.
import type { Event } from "./api";
import type { MessageKey } from "./i18n";

export type EventTone = "done" | "active" | "attention" | "waiting" | "neutral";

export interface Described {
  text: string;
  tone: EventTone;
}

type T = (key: MessageKey, vars?: Record<string, string | number>) => string;

const str = (v: unknown): string => (typeof v === "string" ? v : v === undefined || v === null ? "" : String(v));

export function describeEvent(
  e: Event,
  t: T,
  taskTitle: (id: string) => string | undefined,
  missionTitle: (id: string) => string | undefined,
): Described {
  const p = e.payload;
  const taskId = str(p.task_id);
  const task = (taskId && taskTitle(taskId)) || (taskId ? taskId.slice(0, 8) : "");
  const missionId = str(p.mission_id);
  const mission = (missionId && missionTitle(missionId)) || missionId.slice(0, 8);

  switch (e.topic) {
    case "task.state_changed": {
      const to = str(p.to);
      const tone: EventTone =
        to === "done" ? "done" : ["needs_human", "failed"].includes(to) ? "attention"
          : ["running", "gating", "review", "integrating"].includes(to) ? "active" : "waiting";
      return { text: t("ev.state", { title: task, from: str(p.from), to }), tone };
    }
    case "run.started": {
      const vars = { role: str(p.role) || "agent", title: task, provider: str(p.provider) };
      return { text: t(task ? "ev.runStarted" : "ev.runStartedAlone", vars), tone: "active" };
    }
    case "run.finished": {
      const outcome = str(p.outcome);
      return {
        text: t(task ? "ev.runFinished" : "ev.runFinishedAlone", { title: task, outcome }),
        tone: outcome === "succeeded" ? "done" : outcome === "running" ? "active" : "attention",
      };
    }
    case "task.gated": {
      const results = p.results && typeof p.results === "object" ? (p.results as Record<string, unknown>) : {};
      const parts = Object.entries(results).map(([gate, status]) => `${gate} ${str(status)}`);
      const failed = Object.values(results).some((v) => v === "failed");
      return { text: t("ev.gated", { title: task, results: parts.join(", ") }), tone: failed ? "attention" : "done" };
    }
    case "review.started":
      return { text: t("ev.reviewStarted", { title: task || str(p.title), reviewer: str(p.reviewer) }), tone: "active" };
    case "task.reviewed": {
      const ok = p.approved === true;
      return { text: t("ev.reviewed", { title: task, verdict: t(ok ? "ev.approved" : "ev.changes") }), tone: ok ? "done" : "attention" };
    }
    case "task.integrated":
      return { text: t("ev.integrated", { title: task }), tone: "done" };
    case "knowledge.lesson_captured":
      return { text: t("ev.lesson", { title: task }), tone: "neutral" };
    case "approval.requested":
      return { text: t("ev.approvalRequested", { kind: str(p.kind) }), tone: "attention" };
    case "provider.verified": {
      const ok = p.ok === true;
      const vars = { provider: str(p.provider), model: str(p.model) };
      return { text: t(ok ? "ev.providerOk" : "ev.providerFailed", vars), tone: ok ? "done" : "attention" };
    }
    case "provider.paused":
      return {
        text: t("ev.providerPaused", { provider: str(p.provider_id), why: t(`pause.short.${str(p.reason) || "outage"}` as MessageKey) }),
        tone: "attention",
      };
    case "provider.resumed":
      return { text: t("ev.providerResumed", { provider: str(p.provider_id) }), tone: "done" };
    case "budget.reached":
      return { text: t("ev.budgetReached", { provider: str(p.provider_id) }), tone: "attention" };
    case "monitoring.alert": {
      const firing = p.status === "firing";
      const vars = { name: str(p.alertname), summary: str(p.summary) || str(p.alertname) };
      return { text: t(firing ? "ev.alertFiring" : "ev.alertResolved", vars), tone: firing ? "attention" : "done" };
    }
    case "notify.failed":
      return {
        text: t(p.retry_at ? "ev.notifyRetry" : "ev.notifyGaveUp", { webhook: str(p.webhook) }),
        tone: "attention",
      };
    case "queue.started":
      return { text: t("ev.queueStarted", { title: mission }), tone: "active" };
    case "queue.changed":
      return { text: t("ev.queueChanged"), tone: "neutral" };
    case "roadmap.requested":
      return { text: t("ev.roadmapRequested", { spec: str(p.spec) }), tone: "active" };
    case "roadmap.proposed":
      return { text: t("ev.roadmapProposed", { n: str(p.missions), spec: str(p.spec) }), tone: "attention" };
    case "roadmap.failed":
      return { text: t("ev.roadmapFailed", { spec: str(p.spec) }), tone: "attention" };
    case "roadmap.approved":
      return { text: t("ev.roadmapApproved", { n: str(p.missions) }), tone: "done" };
    case "roadmap.rejected":
      return { text: t("ev.roadmapRejected"), tone: "neutral" };
    case "project.registered":
      return { text: t("ev.projectRegistered", { name: str(p.name) || str(p.project_id) }), tone: "neutral" };
    case "project.config_changed":
      return { text: t("ev.projectReloaded", { sha: str(p.sha).slice(0, 8) }), tone: "neutral" };
    case "approval.decided":
      return { text: t("ev.approvalDecided", { status: str(p.status) }), tone: "neutral" };
    default:
      if (e.topic.startsWith("mission.")) {
        const what = str(p.status) || e.topic.slice("mission.".length).replace(/_/g, " ");
        const tone: EventTone = ["completed", "delivered", "finished", "verified", "approved"].includes(what)
          ? "done" : what.includes("failed") || what.includes("rejected") ? "attention" : "neutral";
        return { text: t("ev.mission", { title: mission, what }), tone };
      }
      return { text: `${e.topic} ${fields(p)}`.trim(), tone: "neutral" };
  }
}

function fields(p: Record<string, unknown>): string {
  return Object.entries(p)
    .filter(([, v]) => typeof v === "string" || typeof v === "number" || typeof v === "boolean")
    .slice(0, 4)
    .map(([k, v]) => `${k}=${str(v).length > 24 ? `${str(v).slice(0, 23)}…` : str(v)}`)
    .join(" ");
}

/** Time of day for today's events, date and time otherwise. */
export function eventTime(iso: string, now = new Date()): string {
  const d = new Date(iso);
  return d.toDateString() === now.toDateString()
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })
    : d.toLocaleString([], { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}
