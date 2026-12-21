// Desktop notifications and the tab-title counter for events that need the user.
// Notifications are opt-in (Settings page) and shown only while the tab is hidden.
import type { Event } from "./api";
import type { MessageKey } from "./i18n";

const KEY = "sads.notify";

export type Translate = (key: MessageKey, vars?: Record<string, string | number>) => string;

export function notificationsSupported(): boolean {
  return "Notification" in window;
}

export function notificationsOn(): boolean {
  return (
    notificationsSupported() &&
    localStorage.getItem(KEY) === "on" &&
    Notification.permission === "granted"
  );
}

/** Ask the browser for permission (needs a click), then remember the choice. */
export async function enableNotifications(): Promise<boolean> {
  if (!notificationsSupported()) return false;
  const permission = await Notification.requestPermission();
  const on = permission === "granted";
  localStorage.setItem(KEY, on ? "on" : "off");
  return on;
}

export function disableNotifications(): void {
  localStorage.setItem(KEY, "off");
}

/** What an event asks of the user, if anything: a title, a body and where to go. */
export function attentionFor(
  event: Event,
  t: Translate,
): { title: string; body: string; href: string } | null {
  const p = event.payload;
  const str = (v: unknown): string => (typeof v === "string" ? v : "");
  switch (event.topic) {
    case "approval.requested":
      return { title: t("notify.approval"), body: str(p.kind), href: "#/approvals" };
    case "mission.plan_attached":
      return {
        title: t("notify.plan"),
        body: t("notify.planBody", { n: Number(p.tasks ?? 0) }),
        href: `#/missions/${str(p.mission_id)}`,
      };
    case "mission.finished":
      return {
        title: str(p.status) === "completed" ? t("notify.completed") : t("notify.failed"),
        body: str(p.status),
        href: `#/missions/${str(p.mission_id)}`,
      };
    case "provider.paused":
      // Only what a person must act on: money or a usage window, not a short outage.
      return ["credit", "usage_limit"].includes(str(p.reason))
        ? {
            title: t("notify.providerPaused", { provider: str(p.provider_id) }),
            body: t(`pause.short.${str(p.reason)}` as MessageKey),
            href: "#/providers",
          }
        : null;
    case "budget.reached":
      return {
        title: t("notify.budgetReached", { provider: str(p.provider_id) }),
        body: t("notify.budgetBody"),
        href: "#/costs",
      };
    case "task.state_changed":
      return str(p.to) === "needs_human"
        ? { title: t("notify.needsHuman"), body: str(p.reason), href: `#/tasks/${str(p.task_id)}` }
        : null;
    default:
      return null;
  }
}

export function showNotification(note: { title: string; body: string; href: string }): void {
  if (!notificationsOn() || document.visibilityState === "visible") return;
  const shown = new Notification(note.title, { body: note.body.slice(0, 200), tag: note.href });
  shown.onclick = () => {
    window.focus();
    location.hash = note.href;
    shown.close();
  };
}
