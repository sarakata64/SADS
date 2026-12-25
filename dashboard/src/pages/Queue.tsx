// The mission queue of a project, and missions proposed from a specification (the
// "Several missions" tab of the Start page).
// Waiting goals start one after another: each once the mission before is delivered or
// cancelled. A roadmap is the Project Manager's proposal, read from a document of the
// repository; approved, its missions join the end of the queue.
import { type FormEvent, useEffect, useState } from "react";
import { type MissionQueue, type QueuedMission, type Roadmap, type RoadmapMission, api } from "../api";
import { useI18n } from "../i18n";
import { Action, Badge, ErrorBox, Loading, Section, useData, when } from "../ui";

/** Goals typed in one box: one per paragraph (separated by an empty line). */
export function splitGoals(text: string): string[] {
  return text
    .replace(/\r\n/g, "\n")
    .split(/\n\s*\n/)
    .map((g) => g.trim())
    .filter((g) => g.length > 0);
}

/** The "Several missions" tab of the Start page, for one project. */
export function QueuePanels({ project }: { project: string }) {
  const { t } = useI18n();
  return (
    <>
      <p className="muted">{t("queue.intro")}</p>
      <QueueCard project={project} />
      <RoadmapCard project={project} />
    </>
  );
}

function QueueCard({ project }: { project: string }) {
  const { t } = useI18n();
  const queue = useData(() => api.queue(project), [project]);
  const [text, setText] = useState("");
  const [error, setError] = useState<string>();
  const [shown, setShown] = useState<MissionQueue>();
  useEffect(() => setShown(queue.data), [queue.data]);

  const add = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    const goals = splitGoals(text);
    if (!goals.length) return;
    try {
      setShown(await api.addToQueue(project, goals.map((goal) => ({ goal }))));
      setText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Section title={t("queue.waiting")}>
      <Loading data={shown} error={queue.error}>
        {(q) => (
          <div className="stack">
            <QueueStatus q={q} />
            {q.waiting.length ? (
              <ol className="queue-list" data-testid="queue-waiting">
                {q.waiting.map((item, n) => (
                  <QueueItem
                    key={item.id}
                    item={item}
                    index={n}
                    last={n === q.waiting.length - 1}
                    onChange={setShown}
                  />
                ))}
              </ol>
            ) : null}
            {q.started.length ? (
              <details>
                <summary>{t("queue.started", { n: q.started.length })}</summary>
                <ul className="list">
                  {q.started.map((item) => (
                    <li key={item.id}>
                      {item.mission_id ? (
                        <a href={`#/missions/${item.mission_id}`}>
                          <Badge value={q.mission_status[item.mission_id] ?? "draft"} />{" "}
                          {item.title || item.goal.slice(0, 100)}
                        </a>
                      ) : (
                        item.title || item.goal.slice(0, 100)
                      )}{" "}
                      <span className="muted">{when(item.started_at)}</span>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
          </div>
        )}
      </Loading>
      <form onSubmit={add} className="stack">
        <label>
          {t("queue.add")}
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={4}
            placeholder={t("queue.addPlaceholder")}
          />
        </label>
        <div className="actions">
          <button type="submit" className="btn btn-primary" disabled={!splitGoals(text).length}>
            {splitGoals(text).length
              ? t("queue.addButton", { n: splitGoals(text).length })
              : t("queue.addButtonNone")}
          </button>
        </div>
        {error ? <ErrorBox message={error} /> : null}
      </form>
    </Section>
  );
}

function QueueStatus({ q }: { q: MissionQueue }) {
  const { t } = useI18n();
  if (q.paused) return <p className="notice" data-testid="queue-status">{t("queue.paused")}</p>;
  if (q.blocked_by) {
    return (
      <p className="notice" data-testid="queue-status">
        {t("queue.blocked")}{" "}
        <a href={`#/missions/${q.blocked_by.id}`}>
          <Badge value={q.blocked_by.status} /> {q.blocked_by.goal.slice(0, 120)}
        </a>
      </p>
    );
  }
  return (
    <p className="muted" data-testid="queue-status">
      {q.waiting.length ? t("queue.ready") : t("queue.empty")}
    </p>
  );
}

function QueueItem({ item, index, last, onChange }: {
  item: QueuedMission;
  index: number;
  last: boolean;
  onChange: (q: MissionQueue) => void;
}) {
  const { t } = useI18n();
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(item.title);
  const [goal, setGoal] = useState(item.goal);
  const label = item.title || item.goal.slice(0, 80);
  const done = (q: unknown) => onChange(q as MissionQueue);

  return (
    <li className="queue-item">
      {editing ? (
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
          }}
        >
          <label>
            {t("queue.itemTitle")}
            <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} />
          </label>
          <label>
            {t("missions.goal")}
            <textarea value={goal} onChange={(e) => setGoal(e.target.value)} rows={4} />
          </label>
          <div className="actions">
            <Action
              kind="primary"
              label={t("queue.save")}
              run={() => api.changeQueued(item.id, { title, goal })}
              onDone={(q) => {
                setEditing(false);
                done(q);
              }}
            />
            <button type="button" className="btn btn-secondary" onClick={() => setEditing(false)}>
              {t("queue.cancel")}
            </button>
          </div>
        </form>
      ) : (
        <>
          <span className="queue-n">{index + 1}.</span>
          <div className="queue-text">
            {item.title ? <strong>{item.title}</strong> : null}
            <span className={item.title ? "muted" : undefined}>{item.goal}</span>
          </div>
          <div className="actions">
            {index > 0 ? (
              <Action
                label={t("queue.up")}
                run={() => api.changeQueued(item.id, { index: index - 1 })}
                onDone={done}
              />
            ) : null}
            {last ? null : (
              <Action
                label={t("queue.down")}
                run={() => api.changeQueued(item.id, { index: index + 1 })}
                onDone={done}
              />
            )}
            <button
              type="button"
              className="btn btn-secondary"
              aria-label={t("queue.editOne", { name: label })}
              onClick={() => setEditing(true)}
            >
              {t("queue.edit")}
            </button>
            <Action
              kind="danger"
              label={t("queue.remove")}
              confirm={t("queue.removeConfirm", { name: label })}
              run={() => api.removeQueued(item.id)}
              onDone={done}
            />
          </div>
        </>
      )}
    </li>
  );
}

/** ``items`` with the one at ``from`` moved to ``to``. */
export function move<T>(items: T[], from: number, to: number): T[] {
  const copy = [...items];
  const [item] = copy.splice(from, 1);
  if (item !== undefined) copy.splice(to, 0, item);
  return copy;
}

function RoadmapCard({ project }: { project: string }) {
  const { t } = useI18n();
  const roadmaps = useData(() => api.roadmaps(project), [project]);
  const [spec, setSpec] = useState("");
  const [instructions, setInstructions] = useState("");
  const [error, setError] = useState<string>();
  const latest = roadmaps.data?.[0];

  const propose = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    try {
      await api.proposeRoadmap(project, spec, instructions);
      roadmaps.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Section title={t("roadmap.title")}>
      <p className="muted">{t("roadmap.intro")}</p>
      <form onSubmit={propose} className="stack">
        <label>
          {t("roadmap.spec")}
          <input
            value={spec}
            onChange={(e) => setSpec(e.target.value)}
            placeholder="docs/SPEC.md"
            required
          />
        </label>
        <label>
          {t("roadmap.instructions")}
          <textarea
            value={instructions}
            onChange={(e) => setInstructions(e.target.value)}
            rows={2}
            placeholder={t("roadmap.instructionsPlaceholder")}
            maxLength={4000}
          />
        </label>
        <div className="actions">
          <button
            type="submit"
            className="btn btn-primary"
            disabled={!spec.trim() || latest?.status === "planning"}
          >
            {t("roadmap.propose")}
          </button>
        </div>
        {error ? <ErrorBox message={error} /> : null}
      </form>
      {latest ? (
        <RoadmapView key={`${latest.id}-${latest.status}`} roadmap={latest} onDone={roadmaps.reload} />
      ) : null}
    </Section>
  );
}

function RoadmapView({ roadmap, onDone }: { roadmap: Roadmap; onDone: () => void }) {
  const { t } = useI18n();
  const [missions, setMissions] = useState<RoadmapMission[]>(roadmap.proposal?.missions ?? []);
  const summary = roadmap.proposal?.summary ?? "";
  const set = (n: number, change: Partial<RoadmapMission>) =>
    setMissions((all) => all.map((m, i) => (i === n ? { ...m, ...change } : m)));

  if (roadmap.status === "planning") {
    return (
      <p className="notice" data-testid="roadmap-status">
        {t("roadmap.reading", { spec: roadmap.spec_path })}
      </p>
    );
  }
  if (roadmap.status === "failed") {
    return (
      <div data-testid="roadmap-status">
        <ErrorBox message={`${t("roadmap.failed", { spec: roadmap.spec_path })} ${roadmap.error}`} />
      </div>
    );
  }
  if (roadmap.status !== "proposed") {
    return (
      <p className="muted" data-testid="roadmap-status">
        {t(roadmap.status === "approved" ? "roadmap.approved" : "roadmap.rejected", {
          spec: roadmap.spec_path,
          when: when(roadmap.decided_at),
        })}
      </p>
    );
  }
  const save = () => api.editRoadmap(roadmap.id, { summary, missions });
  return (
    <div className="stack" data-testid="roadmap-proposal">
      <h3>{t("roadmap.proposed", { n: missions.length, spec: roadmap.spec_path })}</h3>
      {summary ? <p>{summary}</p> : null}
      <p className="muted">{t("roadmap.order")}</p>
      <ol className="queue-list">
        {missions.map((m, n) => (
          <li key={n} className="queue-item roadmap-item">
            <span className="queue-n">{n + 1}.</span>
            <div className="stack">
              <label>
                {t("queue.itemTitle")}
                <input value={m.title} onChange={(e) => set(n, { title: e.target.value })} />
              </label>
              <label>
                {t("missions.goal")}
                <textarea value={m.goal} onChange={(e) => set(n, { goal: e.target.value })} rows={3} />
              </label>
              {m.phase ? <span className="muted">{t("roadmap.phase", { phase: m.phase })}</span> : null}
            </div>
            <div className="actions">
              {n > 0 ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  aria-label={t("roadmap.upOne", { name: m.title })}
                  onClick={() => setMissions((all) => move(all, n, n - 1))}
                >
                  {t("queue.up")}
                </button>
              ) : null}
              {n < missions.length - 1 ? (
                <button
                  type="button"
                  className="btn btn-secondary"
                  aria-label={t("roadmap.downOne", { name: m.title })}
                  onClick={() => setMissions((all) => move(all, n, n + 1))}
                >
                  {t("queue.down")}
                </button>
              ) : null}
              <button
                type="button"
                className="btn btn-secondary"
                aria-label={t("roadmap.removeOne", { name: m.title })}
                onClick={() => setMissions((all) => all.filter((_, i) => i !== n))}
              >
                {t("queue.remove")}
              </button>
            </div>
          </li>
        ))}
      </ol>
      <div className="actions">
        <Action
          kind="primary"
          label={t("roadmap.approve", { n: missions.length })}
          run={async () => {
            await save();
            return api.approveRoadmap(roadmap.id);
          }}
          onDone={onDone}
        />
        <Action label={t("queue.save")} run={save} />
        <Action
          kind="danger"
          label={t("roadmap.reject")}
          confirm={t("roadmap.rejectConfirm")}
          run={() => api.rejectRoadmap(roadmap.id)}
          onDone={onDone}
        />
      </div>
    </div>
  );
}
