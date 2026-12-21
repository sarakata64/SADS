// The scheduler at a glance, and its controls: pause and resume, start one when none
// runs, and how many tasks may run at once (shown as slots that fill as agents work).
import { useEffect, useState } from "react";
import { api, type SchedulerState } from "./api";
import { useI18n } from "./i18n";
import { Action, ErrorBox, Loading, Section, useData, when } from "./ui";

export function SchedulerCard({ detailed = false }: { detailed?: boolean }) {
  const { t } = useI18n();
  const state = useData(() => api.scheduler(), []);
  const reload = state.reload;
  useEffect(() => {
    const timer = window.setInterval(reload, 10_000); // heartbeats are not events
    return () => window.clearInterval(timer);
  }, [reload]);
  return (
    <Section title={t("scheduler.title")}>
      <Loading data={state.data} error={state.error}>
        {(s) => <SchedulerBody s={s} detailed={detailed} onChange={reload} />}
      </Loading>
    </Section>
  );
}

function SchedulerBody({ s, detailed, onChange }: { s: SchedulerState; detailed: boolean; onChange: () => void }) {
  const { t } = useI18n();
  const mode = !s.running ? "stopped" : s.paused ? "paused" : "running";
  const limit = s.concurrency ?? s.default_concurrency;
  const active = s.workers.filter((w) => w.alive).reduce((sum, w) => sum + w.active, 0);
  return (
    <div className="sched" data-testid="scheduler">
      <div className={`sched-head sched-${mode}`}>
        <span className="sched-orb" aria-hidden="true" />
        <div>
          <strong className="sched-word" data-testid="scheduler-mode">
            {t(`scheduler.${mode}`)}
          </strong>
          <div className="muted small">
            {mode === "paused" && s.paused_by
              ? t("scheduler.pausedBy", { who: s.paused_by, when: when(s.paused_since ?? undefined) })
              : mode === "stopped"
                ? t("scheduler.stoppedHelp")
                : t("scheduler.runningHelp")}
          </div>
        </div>
      </div>

      <div className="slots" role="img" aria-label={t("scheduler.slots", { active, limit })}>
        {Array.from({ length: limit }, (_, i) => (
          <span key={i} className={`slot${i < active ? " slot-busy" : ""}`} />
        ))}
        <span className="muted small">{t("scheduler.slots", { active, limit })}</span>
      </div>

      <div className="sched-actions">
        {!s.running ? (
          <Action kind="primary" label={t("scheduler.start")} run={api.startScheduler} onDone={onChange} />
        ) : s.paused ? (
          <Action kind="primary" label={t("scheduler.resume")} run={api.resumeScheduler} onDone={onChange} />
        ) : (
          <Action label={t("scheduler.pause")} run={api.pauseScheduler} onDone={onChange} />
        )}
        <Concurrency s={s} onChange={onChange} />
      </div>

      {detailed ? (
        s.workers.length ? (
          <table className="sched-workers">
            <thead>
              <tr>
                <th>{t("scheduler.worker")}</th>
                <th>{t("scheduler.since")}</th>
                <th>{t("scheduler.lastSeen")}</th>
                <th>{t("scheduler.tasks")}</th>
              </tr>
            </thead>
            <tbody>
              {s.workers.map((w) => (
                <tr key={w.worker_id} className={w.alive ? "" : "muted"}>
                  <td>
                    <code>
                      {w.host} · pid {w.pid}
                    </code>
                  </td>
                  <td>{when(w.started_at)}</td>
                  <td>{when(w.seen_at)}</td>
                  <td>{w.alive ? w.active : t("scheduler.gone")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p className="muted">{t("scheduler.none")}</p>
        )
      ) : null}
    </div>
  );
}

function Concurrency({ s, onChange }: { s: SchedulerState; onChange: () => void }) {
  const { t } = useI18n();
  const current = s.concurrency ?? s.default_concurrency;
  const [error, setError] = useState<string>();
  const set = async (value: number | null) => {
    setError(undefined);
    try {
      await api.setConcurrency(value);
      onChange();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <div className="stepper" data-testid="concurrency">
      <span className="muted small">{t("scheduler.concurrency")}</span>
      <button type="button" className="btn btn-secondary" aria-label={t("scheduler.fewer")} disabled={current <= 1} onClick={() => set(current - 1)}>
        −
      </button>
      <output aria-live="polite">{current}</output>
      <button
        type="button"
        className="btn btn-secondary"
        aria-label={t("scheduler.more")}
        disabled={current >= s.max_concurrency}
        onClick={() => set(current + 1)}
      >
        +
      </button>
      {s.concurrency !== null ? (
        <button type="button" className="linkish small" onClick={() => set(null)}>
          {t("scheduler.default", { n: s.default_concurrency })}
        </button>
      ) : null}
      {error ? <ErrorBox message={error} /> : null}
    </div>
  );
}
