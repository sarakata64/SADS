import { type FormEvent, useEffect, useState } from "react";
import { type Project, api } from "../api";
import { useI18n } from "../i18n";
import { Badge, ErrorBox, Loading, Section, useData } from "../ui";
import { QueuePanels } from "./Queue";

export type StartTab = "one" | "several";

/** A guided start: check SADS is ready, pick or create a project, then either state one
 * goal and get a plan (reviewed and approved on the mission page), or line up several
 * missions that start one after another (the mission queue, `#/queue/<project>`). */
export function Start({ projectId, tab = "one" }: { projectId?: string; tab?: StartTab }) {
  const { t } = useI18n();
  const health = useData(() => api.health(), []);
  const providers = useData(() => api.providers(), [], false);
  const all = useData(() => api.projects(), []);
  // An archived project takes no new mission: offer only the active ones.
  const projects = { ...all, data: all.data?.filter((p) => p.status === "active") };
  const [chosen, setChosen] = useState(projectId ?? "");
  useEffect(() => {
    if (projectId) setChosen(projectId);
  }, [projectId]);
  const project = projects.data?.find((p) => p.id === (chosen || projects.data?.[0]?.id));

  return (
    <div className="stack start">
      <Section title={t("start.title")}>
        <p>{t("start.intro")}</p>
        <Loading data={health.data} error={health.error}>
          {(h) => (
            <ul className="plain" data-testid="readiness">
              <Ready ok={Boolean(providers.data?.length)} text={t("start.providers")} hint={t("start.providersHint")} />
              <Ready
                ok={h.services.scheduler?.ok ?? false}
                text={t("start.scheduler")}
                hint={t("start.schedulerHint")}
              />
              <Ready ok={Boolean(projects.data?.length)} text={t("start.project")} hint={t("start.projectHint")} />
            </ul>
          )}
        </Loading>
      </Section>
      <Section title={`1. ${t("start.step1")}`}>
        <Loading data={projects.data} error={projects.error}>
          {(rows) => (
            <label>
              {t("missions.project")}
              <select
                value={project?.id ?? ""}
                onChange={(e) => {
                  setChosen(e.target.value);
                  if (tab === "several") location.hash = `#/queue/${e.target.value}`;
                }}
              >
                {rows.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          )}
        </Loading>
        <p className="muted">
          {t("start.newProject")} <a href="#/projects">{t("start.newProjectLink")}</a>
        </p>
      </Section>
      {project ? (
        <>
          <div className="tabs" role="tablist" aria-label={t("start.how")}>
            {(["one", "several"] as const).map((name) => (
              <button
                key={name}
                type="button"
                role="tab"
                aria-selected={tab === name}
                className={tab === name ? "tab tab-on" : "tab"}
                onClick={() => {
                  location.hash = name === "one" ? `#/start/${project.id}` : `#/queue/${project.id}`;
                }}
              >
                {t(name === "one" ? "start.tabOne" : "start.tabSeveral")}
              </button>
            ))}
          </div>
          <div role="tabpanel" className="stack">
            {tab === "one" ? <Goal project={project} /> : <QueuePanels project={project.id} />}
          </div>
        </>
      ) : null}
    </div>
  );
}

function Ready({ ok, text, hint }: { ok: boolean; text: string; hint: string }) {
  return (
    <li>
      <Badge value={ok ? "ok" : "pending"} /> {text}
      {ok ? null : <span className="muted"> — {hint}</span>}
    </li>
  );
}

function Goal({ project }: { project: Project }) {
  const { t } = useI18n();
  const [goal, setGoal] = useState("");
  const [stage, setStage] = useState<"idle" | "creating" | "planning">("idle");
  const [error, setError] = useState<string>();
  const [missionId, setMissionId] = useState<string>();

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    setStage("creating");
    try {
      const mission = await api.createMission(project.id, goal.trim());
      setMissionId(mission.id);
      setStage("planning");
      await api.planAuto(mission.id);
      location.hash = `#/missions/${mission.id}`;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setStage("idle");
    }
  };

  return (
    <Section title={`2. ${t("start.step2")}`}>
      <form onSubmit={submit} className="stack" data-testid="start-goal">
        <p className="muted">{t("start.goalHelp")}</p>
        <ul className="muted examples">
          <li>{t("start.example1")}</li>
          <li>{t("start.example2")}</li>
        </ul>
        <label>
          {t("missions.goal")}
          <textarea value={goal} onChange={(e) => setGoal(e.target.value)} rows={5} minLength={5} required />
        </label>
        <div>
          <button type="submit" className="btn btn-primary" disabled={stage !== "idle"}>
            {t("start.launch")}
          </button>
        </div>
        {stage === "planning" ? (
          <p className="notice" role="status">
            {t("start.planning")}{" "}
            {missionId ? <a href={`#/missions/${missionId}`}>{t("start.openMission")}</a> : null}
          </p>
        ) : null}
        <p className="muted">3. {t("start.step3")}</p>
        {error ? <ErrorBox message={error} /> : null}
      </form>
    </Section>
  );
}
