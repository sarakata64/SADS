import { type ReactNode, useState } from "react";
import { api } from "../api";
import { RunTimeline, StateBar, usd, useNow } from "../charts";
import { describeEvent, eventTime } from "../events";
import { useI18n } from "../i18n";
import { ActivityBars, CountUp, Sparkline, hourly } from "../motion";
import { PausedProviders } from "../pauses";
import { SchedulerCard } from "../scheduler";
import { Badge, Loading, Section, useData, useLive } from "../ui";

const WINDOWS = [15, 60, 360, 1440]; // minutes

export function Overview() {
  const { t } = useI18n();
  const health = useData(() => api.health(), []);
  const tasks = useData(() => api.tasks(), []);
  const missions = useData(() => api.missions(), []);
  const pending = useData(() => api.approvals("pending"), []);
  const runs = useData(() => api.runs({ limit: 500 }), []);
  const costs = useData(() => api.costs(7), []);
  const providers = useData(() => api.providers(), []);
  const [minutes, setMinutes] = useState(60);
  const { recent } = useLive();
  const history = useData(() => api.latestEvents(25), []);
  const seen = new Set<number>();
  const feed = [...recent, ...[...(history.data ?? [])].reverse()]
    .filter((e) => (seen.has(e.seq) ? false : (seen.add(e.seq), true)))
    .sort((a, b) => b.seq - a.seq)
    .slice(0, 25);

  const working = (runs.data ?? []).filter((r) => r.outcome === "running");
  const now = useNow(1000, working.length > 0);
  const counts = new Map<string, number>();
  for (const task of tasks.data ?? []) counts.set(task.state, (counts.get(task.state) ?? 0) + 1);
  const total = [...counts.entries()].filter(([s]) => s !== "cancelled").reduce((sum, [, n]) => sum + n, 0);
  const done = counts.get("done") ?? 0;
  const today = new Date().toISOString().slice(0, 10);
  const spent = (costs.data?.rows ?? []).filter((r) => r.day === today).reduce((sum, r) => sum + r.cost_usd, 0);
  const budget = (providers.data ?? []).reduce((sum, p) => sum + (p.daily_budget_usd ?? 0), 0);
  // Trends under the figures: runs per hour (24 h), tasks finished and money spent per day (7 days).
  const buckets = hourly(runs.data ?? [], now);
  const runsPerHour = buckets.map((b) => b.succeeded + b.failed + b.running);
  const days = [...Array(7).keys()].map((i) => new Date(Date.now() - (6 - i) * 86_400_000).toISOString().slice(0, 10));
  const spentPerDay = days.map((d) => (costs.data?.rows ?? []).filter((r) => r.day === d).reduce((sum, r) => sum + r.cost_usd, 0));
  const donePerDay = days.map(
    (d) => (tasks.data ?? []).filter((x) => x.state === "done" && x.updated_at.slice(0, 10) === d).length,
  );

  const taskTitles = new Map((tasks.data ?? []).map((x) => [x.id, x.title]));
  const missionTitles = new Map(
    (missions.data ?? []).map((m) => [m.id, m.goal.length > 60 ? `${m.goal.slice(0, 59)}…` : m.goal]),
  );

  return (
    <div className="stack">
      <PausedProviders providers={providers.data ?? []} onResumed={providers.reload} />
      <div className="kpis">
        <Kpi
          label={t("kpi.working")}
          live={working.length > 0}
          testId="kpi-working"
          trend={<Sparkline values={runsPerHour} label={t("kpi.trendRuns")} />}
        >
          <CountUp value={working.length} />
        </Kpi>
        <Kpi
          label={t("kpi.done")}
          sub={total ? t("kpi.ofTotal", { total }) : undefined}
          trend={<Sparkline values={donePerDay} label={t("kpi.trendDone")} />}
        >
          <CountUp value={done} />
        </Kpi>
        <Kpi label={t("overview.pending")} tone={pending.data?.length ? "attention" : undefined}>
          <a href="#/approvals" data-testid="pending-count">
            {pending.data?.length ?? "…"}
          </a>
        </Kpi>
        <Kpi
          label={t("kpi.spentToday")}
          sub={budget ? t("kpi.ofBudget", { budget: usd(budget) }) : undefined}
          trend={<Sparkline values={spentPerDay} label={t("kpi.trendSpent")} />}
        >
          <CountUp value={spent} format={usd} />
        </Kpi>
      </div>

      <Section
        title={t("overview.activity")}
        actions={
          <select
            aria-label={t("overview.window")}
            value={minutes}
            onChange={(e) => setMinutes(Number(e.target.value))}
          >
            {WINDOWS.map((m) => (
              <option key={m} value={m}>
                {m < 60 ? t("overview.lastMinutes", { n: m }) : m === 60 ? t("overview.lastHour") : t("overview.lastHours", { n: m / 60 })}
              </option>
            ))}
          </select>
        }
      >
        {working.length ? (
          <ul className="plain working" data-testid="working-now">
            {working.map((r) => (
              <li key={r.id}>
                <a href={r.task_id ? `#/tasks/${r.task_id}` : `#/runs/${r.id}`}>
                  <span className="live-dot" aria-hidden="true" />
                  <Badge value="running" /> {r.purpose} · {r.role}
                </a>{" "}
                <span className="muted">
                  {(r.task_id && taskTitles.get(r.task_id)) || ""} · {r.provider_id}/{r.model}
                </span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">{t("overview.nobodyWorking")}</p>
        )}
        <RunTimeline
          runs={runs.data ?? []}
          from={now - minutes * 60_000}
          now={now}
          titleOf={(r) => (r.task_id && taskTitles.get(r.task_id)) || r.purpose}
        />
      </Section>

      <Section title={t("activity.title")}>
        <ActivityBars buckets={buckets} />
      </Section>

      <div className="split">
        <div className="grow stack">
          <Section title={t("overview.tasks")}>
            <Loading data={tasks.data} error={tasks.error}>
              {() => (
                <div data-testid="task-counts">
                  <StateBar
                    label={t("overview.tasks")}
                    segments={[...counts.entries()].map(([key, value]) => ({ key, value }))}
                    legend={(s) => (
                      <>
                        {s.key} <strong>{s.value}</strong>
                      </>
                    )}
                  />
                </div>
              )}
            </Loading>
          </Section>
          <Section title={t("overview.events")}>
            {feed.length === 0 ? (
              <p className="muted">{t("common.empty")}</p>
            ) : (
              <ul className="feed" data-testid="live-events">
                {feed.map((e) => {
                  const d = describeEvent(e, t, (id) => taskTitles.get(id), (id) => missionTitles.get(id));
                  return (
                    <li key={e.seq} title={`${e.topic} · ${JSON.stringify(e.payload)}`}>
                      <span className={`feed-dot tone-${d.tone}`} aria-hidden="true" />
                      <time className="muted">{eventTime(e.ts)}</time>
                      <span className="feed-text">{d.text}</span>
                    </li>
                  );
                })}
              </ul>
            )}
          </Section>
        </div>
        <div className="narrow stack">
          <SchedulerCard />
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
        </div>
      </div>
    </div>
  );
}

function Kpi({ label, sub, tone, live, testId, trend, children }: {
  label: string;
  sub?: string;
  tone?: "attention";
  live?: boolean;
  testId?: string;
  trend?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className={`kpi${tone ? ` kpi-${tone}` : ""}`} data-testid={testId}>
      <span className="kpi-label">
        {live ? <span className="live-dot" aria-hidden="true" /> : null}
        {label}
      </span>
      <span className="kpi-value">{children}</span>
      {sub ? <span className="kpi-sub muted">{sub}</span> : null}
      {trend}
    </div>
  );
}
