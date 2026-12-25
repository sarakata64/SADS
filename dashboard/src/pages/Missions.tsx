import { type FormEvent, useState } from "react";
import { type Delivery, type MissionDetail, type Verification, api } from "../api";
import { useI18n } from "../i18n";
import { Action, Badge, ErrorBox, Loading, Pre, Section, short, useData } from "../ui";
import { DependencyGraph, MissionTimeline, PlanEditor, PreviewButton, Progress } from "./MissionTools";

// Board columns, in pipeline order. Every task state appears in exactly one column.
const COLUMNS: string[][] = [
  ["pending", "blocked", "ready"],
  ["running", "interrupted", "retry_wait"],
  ["gating", "review"],
  ["awaiting_approval", "integrating"],
  ["done"],
  ["failed", "needs_human", "cancelled"],
];

export function Missions({ selected }: { selected?: string }) {
  const { t } = useI18n();
  const missions = useData(() => api.missions(), []);
  const projects = useData(() => api.projects(), [], false);
  // An archived project takes no new mission: offer only the active ones.
  const active = (projects.data ?? []).filter((p) => p.status === "active");
  const [project, setProject] = useState("");
  const [goal, setGoal] = useState("");
  const [error, setError] = useState<string>();

  const create = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    try {
      const mission = await api.createMission(project || active[0]?.id || "", goal);
      setGoal("");
      location.hash = `#/missions/${mission.id}`;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="split">
      <div className="stack narrow">
        <Section title={t("nav.missions")}>
          <Loading data={missions.data} error={missions.error}>
            {(rows) => (
              <ul className="list" data-testid="mission-list">
                {rows.map((m) => (
                  <li key={m.id} className={m.id === selected ? "selected" : undefined}>
                    <a href={`#/missions/${m.id}`}>
                      <Badge value={m.status} /> {m.goal.slice(0, 80)}
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </Loading>
        </Section>
        <Section title={t("missions.new")}>
          <form onSubmit={create} className="stack">
            <label>
              {t("missions.project")}
              <select value={project} onChange={(e) => setProject(e.target.value)}>
                {active.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("missions.goal")}
              <textarea
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
                minLength={5}
                rows={3}
                required
              />
            </label>
            <button type="submit" className="btn btn-primary">
              {t("missions.create")}
            </button>
            {error ? <ErrorBox message={error} /> : null}
          </form>
        </Section>
      </div>
      <div className="stack grow">
        {selected ? <MissionView id={selected} /> : <p className="muted">{t("missions.none")}</p>}
      </div>
    </div>
  );
}

function MissionView({ id }: { id: string }) {
  const { t } = useI18n();
  const mission = useData(() => api.mission(id), [id]);
  const [verification, setVerification] = useState<Verification>();
  const [delivery, setDelivery] = useState<Delivery>();
  const [editing, setEditing] = useState(false);

  return (
    <Loading data={mission.data} error={mission.error}>
      {(m) => (
        <>
          <Section
            title={m.goal}
            actions={<MissionActions m={m} onVerified={setVerification} onDelivery={setDelivery} reload={mission.reload} />}
          >
            <dl className="facts">
              <dt>{t("quality.status")}</dt>
              <dd>
                <Badge value={m.status} />
              </dd>
              <dt>branch</dt>
              <dd>
                <code>{m.integration_branch ?? "—"}</code>
              </dd>
              {m.delivered_commit ? (
                <>
                  <dt>{t("missions.delivered")}</dt>
                  <dd>
                    <code>{short(m.delivered_commit)}</code>
                  </dd>
                </>
              ) : null}
            </dl>
            <Progress tasks={m.tasks} />
            {verification ? (
              <div data-testid="verification">
                <h3>{t("missions.verified")} {short(verification.commit)}</h3>
                <ul className="plain">
                  {Object.entries(verification.results).map(([gate, status]) => (
                    <li key={gate}>
                      <Badge value={status} /> {gate}
                    </li>
                  ))}
                </ul>
                {verification.report ? <Pre text={verification.report} /> : null}
              </div>
            ) : null}
            {delivery && !delivery.delivered ? (
              <p className="notice" data-testid="delivery-notice">
                {t("missions.awaitingApproval", { id: delivery.approval.id })}
              </p>
            ) : null}
          </Section>
          {m.status === "awaiting_plan_approval" ? (
            <Section
              title={t("plan.edit")}
              actions={
                <button type="button" className="btn" aria-expanded={editing} onClick={() => setEditing(!editing)}>
                  {editing ? t("plan.close") : t("plan.open")}
                </button>
              }
            >
              {editing ? (
                <PlanEditor
                  key={JSON.stringify(m.plan)}
                  m={m}
                  onSaved={() => {
                    setEditing(false);
                    mission.reload();
                  }}
                />
              ) : (
                <p className="muted">{t("plan.why")}</p>
              )}
            </Section>
          ) : null}
          <Section title={t("missions.board")}>
            <div className="board" data-testid="board">
              {COLUMNS.map((states) => {
                const inColumn = m.tasks.filter((task) => states.includes(task.state));
                return (
                <div key={states.join()} className={`column${inColumn.length ? "" : " column-empty"}`}>
                  <h3>
                    {states.join(" · ")} <span className="column-count">{inColumn.length}</span>
                  </h3>
                  {inColumn.map((task) => (
                      <a key={task.id} href={`#/tasks/${task.id}`} className="task-card">
                        <strong>{task.title}</strong>
                        <span className="muted">
                          {task.role} · {t("tasks.attempt")} {task.attempt}/{task.max_attempts}
                        </span>
                        <Badge value={task.state} />
                      </a>
                    ))}
                </div>
                );
              })}
            </div>
          </Section>
          <Section title={t("timeline.mission")}>
            <MissionTimeline m={m} />
          </Section>
          <Section title={t("missions.dependencies")}>
            <DependencyGraph m={m} />
            <Dependencies m={m} />
          </Section>
        </>
      )}
    </Loading>
  );
}

function MissionActions({ m, onVerified, onDelivery, reload }: {
  m: MissionDetail;
  onVerified: (v: Verification) => void;
  onDelivery: (d: Delivery) => void;
  reload: () => void;
}) {
  const { t } = useI18n();
  const terminal = ["completed", "failed", "cancelled"].includes(m.status);
  return (
    <>
      <PreviewButton m={m} />
      {m.status === "draft" ? (
        <Action label={t("missions.planAuto")} run={() => api.planAuto(m.id)} onDone={reload} />
      ) : null}
      {m.status === "awaiting_plan_approval" ? (
        <Action
          kind="primary"
          label={t("missions.approvePlan")}
          run={() => api.approvePlan(m.id, "")}
          onDone={reload}
        />
      ) : null}
      {m.status === "completed" && !m.delivered_commit ? (
        <>
          <Action
            label={t("missions.verify")}
            run={() => api.verifyMission(m.id)}
            onDone={(v) => onVerified(v as Verification)}
          />
          <Action
            kind="primary"
            label={t("missions.deliver")}
            run={() => api.deliverMission(m.id)}
            onDone={(d) => {
              onDelivery(d as Delivery);
              reload();
            }}
          />
        </>
      ) : null}
      {!terminal ? (
        <Action
          kind="danger"
          label={t("missions.cancel")}
          confirm={t("common.confirm")}
          run={() => api.cancelMission(m.id, "cancelled from the dashboard")}
          onDone={reload}
        />
      ) : null}
    </>
  );
}

interface PlannedTask {
  key: string;
  title?: string;
  depends_on?: string[];
}

function Dependencies({ m }: { m: MissionDetail }) {
  const { t } = useI18n();
  const planned = ((m.plan?.tasks as PlannedTask[] | undefined) ?? []).filter((p) => p.key);
  if (planned.length === 0) return <p className="muted">{t("common.empty")}</p>;
  const byKey = new Map(m.tasks.map((task) => [task.plan_key, task]));
  return (
    <ul className="plain" data-testid="dependencies">
      {planned.map((p) => {
        const task = byKey.get(p.key);
        return (
          <li key={p.key}>
            {task ? <Badge value={task.state} /> : null} <strong>{p.title ?? p.key}</strong>
            {p.depends_on?.length ? (
              <span className="muted">
                {" ← "}
                {p.depends_on.map((d) => byKey.get(d)?.title ?? d).join(", ")}
              </span>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

