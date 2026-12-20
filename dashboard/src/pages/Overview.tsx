import { api } from "../api";
import { useI18n } from "../i18n";
import { Badge, Loading, Section, useData, useLive, when } from "../ui";

export function Overview() {
  const { t } = useI18n();
  const health = useData(() => api.health(), []);
  const tasks = useData(() => api.tasks(), []);
  const pending = useData(() => api.approvals("pending"), []);
  const runs = useData(() => api.runs({ limit: 50 }), []);
  const working = (runs.data ?? []).filter((r) => r.outcome === "running");
  const { recent } = useLive();
  const counts = new Map<string, number>();
  for (const task of tasks.data ?? []) counts.set(task.state, (counts.get(task.state) ?? 0) + 1);

  return (
    <div className="grid">
      <Section title={t("overview.health")}>
        <Loading data={health.data} error={health.error}>
          {(h) => (
            <ul className="plain">
              <li>
                <Badge value={h.status} /> v{h.version}
              </li>
              {Object.entries(h.checks).map(([name, check]) => (
                <li key={name}>
                  <Badge value={check.ok ? "ok" : "failed"} /> {name}: {check.detail}
                </li>
              ))}
            </ul>
          )}
        </Loading>
      </Section>
      <Section title={t("overview.tasks")}>
        <Loading data={tasks.data} error={tasks.error}>
          {() => (
            <ul className="plain" data-testid="task-counts">
              {[...counts.entries()].sort().map(([state, n]) => (
                <li key={state}>
                  <Badge value={state} /> {n}
                </li>
              ))}
            </ul>
          )}
        </Loading>
      </Section>
      <Section title={t("overview.pending")}>
        <Loading data={pending.data} error={pending.error}>
          {(rows) => (
            <p>
              <a href="#/approvals" data-testid="pending-count">
                {rows.length}
              </a>
            </p>
          )}
        </Loading>
      </Section>
      <Section title={t("overview.working")}>
        {working.length === 0 ? (
          <p className="muted">{t("overview.nobodyWorking")}</p>
        ) : (
          <ul className="plain" data-testid="working-now">
            {working.map((r) => (
              <li key={r.id}>
                <a href={r.task_id ? `#/tasks/${r.task_id}` : `#/runs/${r.id}`}>
                  <Badge value="running" /> {r.purpose} · {r.role}
                </a>{" "}
                <span className="muted">
                  {r.provider_id}/{r.model} · {when(r.started_at)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Section>
      <Section title={t("overview.events")}>
        {recent.length === 0 ? (
          <p className="muted">{t("common.empty")}</p>
        ) : (
          <ul className="plain events" data-testid="live-events">
            {recent.slice(0, 20).map((e) => (
              <li key={e.seq}>
                <span className="muted">{when(e.ts)}</span> <code>{e.topic}</code>{" "}
                {summarize(e.payload)}
              </li>
            ))}
          </ul>
        )}
      </Section>
    </div>
  );
}

function summarize(payload: Record<string, unknown>): string {
  const from = payload.from;
  const to = payload.to;
  if (typeof from === "string" && typeof to === "string") return `${from} → ${to}`;
  const text = JSON.stringify(payload);
  return text.length > 140 ? `${text.slice(0, 140)}…` : text;
}
