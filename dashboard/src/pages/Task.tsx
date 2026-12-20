import { api } from "../api";
import { useI18n } from "../i18n";
import { Action, Badge, Loading, Pre, Section, short, useData, when } from "../ui";
import { GateTable } from "./Quality";
import { RunView } from "./Runs";

export function TaskPage({ id }: { id: string }) {
  const { t } = useI18n();
  const task = useData(() => api.task(id), [id]);
  const runs = useData(() => api.runs({ task_id: id }), [id]);
  const gates = useData(() => api.gates({ task_id: id }), [id]);

  return (
    <div className="stack">
      <Loading data={task.data} error={task.error}>
        {(task_) => (
          <Section
            title={task_.title}
            actions={
              <>
                {["failed", "needs_human", "interrupted"].includes(task_.state) ? (
                  <Action
                    kind="primary"
                    label={t("tasks.requeue")}
                    run={() => api.requeueTask(task_.id, "requeued from the dashboard")}
                    onDone={task.reload}
                  />
                ) : null}
                {!["done", "cancelled"].includes(task_.state) ? (
                  <Action
                    kind="danger"
                    label={t("tasks.cancel")}
                    confirm={t("common.confirm")}
                    run={() => api.cancelTask(task_.id, "cancelled from the dashboard")}
                    onDone={task.reload}
                  />
                ) : null}
              </>
            }
          >
            <dl className="facts">
              <dt>{t("quality.status")}</dt>
              <dd>
                <Badge value={task_.state} /> {t("tasks.attempt")} {task_.attempt}/
                {task_.max_attempts}
              </dd>
              <dt>role</dt>
              <dd>{task_.role}</dd>
              <dt>branch</dt>
              <dd>
                <code>{task_.branch ?? "—"}</code> @ <code>{short(task_.head_commit)}</code>
              </dd>
              {task_.mission_id ? (
                <>
                  <dt>mission</dt>
                  <dd>
                    <a href={`#/missions/${task_.mission_id}`}>{short(task_.mission_id)}</a>
                  </dd>
                </>
              ) : null}
            </dl>
            {task_.spec ? <Pre text={task_.spec} /> : null}
            {task_.last_error ? (
              <>
                <h3>{t("tasks.error")}</h3>
                <Pre text={task_.last_error} label="last-error" />
              </>
            ) : null}
            {task_.handoff ? (
              <>
                <h3>{t("tasks.handoff")}</h3>
                <Pre text={task_.handoff} />
              </>
            ) : null}
          </Section>
        )}
      </Loading>
      {runs.data?.find((r) => r.outcome === "running") ? (
        <Section title={t("tasks.live")}>
          <p className="muted">{t("tasks.liveHelp")}</p>
          <div data-testid="live-run">
            <RunView id={runs.data.find((r) => r.outcome === "running")?.id ?? ""} />
          </div>
        </Section>
      ) : null}
      <Section title={t("tasks.runs")}>
        <Loading data={runs.data} error={runs.error}>
          {(rows) => (
            <ul className="list">
              {rows.map((r) => (
                <li key={r.id}>
                  <a href={`#/runs/${r.id}`}>
                    <Badge value={r.outcome} /> {r.purpose} · {r.role} · {r.provider_id}/{r.model}{" "}
                    <span className="muted">{when(r.started_at)}</span>
                  </a>
                </li>
              ))}
            </ul>
          )}
        </Loading>
      </Section>
      <Section title={t("tasks.gates")}>
        <Loading data={gates.data} error={gates.error}>
          {(rows) => <GateTable rows={rows} />}
        </Loading>
      </Section>
    </div>
  );
}
