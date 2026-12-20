import { useState } from "react";
import {
  type MissionDetail,
  type Plan,
  type PlannedTask,
  type PreviewLink,
  type Task,
  api,
} from "../api";
import { useI18n } from "../i18n";
import { Action, ErrorBox, useData } from "../ui";

const DONE = ["done"];
const NEEDS_YOU = ["needs_human", "failed"];
const ACTIVE = ["running", "gating", "review", "integrating", "awaiting_approval"];

/** Where the mission stands, in one line and one bar. */
export function Progress({ tasks }: { tasks: Task[] }) {
  const { t } = useI18n();
  const counted = tasks.filter((x) => x.state !== "cancelled");
  const done = counted.filter((x) => DONE.includes(x.state)).length;
  const active = counted.filter((x) => ACTIVE.includes(x.state)).length;
  const blocked = counted.filter((x) => NEEDS_YOU.includes(x.state)).length;
  if (counted.length === 0) return null;
  return (
    <div className="progress" data-testid="mission-progress">
      <progress value={done} max={counted.length} aria-label={t("missions.progress")} />
      <span>
        {t("missions.progressText", { done, total: counted.length })}
        {active ? ` · ${t("missions.progressActive", { n: active })}` : ""}
        {blocked ? (
          <strong className="error"> · {t("missions.progressBlocked", { n: blocked })}</strong>
        ) : null}
      </span>
    </div>
  );
}

const NODE_W = 190;
const NODE_H = 46;
const GAP_X = 56;
const GAP_Y = 14;

/** The plan as a graph: one column per dependency level, arrows from prerequisites.
 * Node borders carry the task state, which is also written inside each node. */
export function DependencyGraph({ m }: { m: MissionDetail }) {
  const { t } = useI18n();
  const planned = ((m.plan?.tasks as PlannedTask[] | undefined) ?? []).filter((p) => p.key);
  if (planned.length === 0) return null;
  const byKey = new Map(m.tasks.map((task) => [task.plan_key, task]));
  const deps = new Map(planned.map((p) => [p.key, (p.depends_on ?? []).filter((d) => d !== p.key)]));
  const level = new Map<string, number>();
  const depth = (key: string, seen: Set<string>): number => {
    const known = level.get(key);
    if (known !== undefined) return known;
    if (seen.has(key)) return 0; // plans are acyclic; stay safe anyway
    seen.add(key);
    const d = Math.max(-1, ...(deps.get(key) ?? []).map((k) => depth(k, seen))) + 1;
    level.set(key, d);
    return d;
  };
  for (const p of planned) depth(p.key, new Set());
  const columns: string[][] = [];
  for (const p of planned) {
    const l = level.get(p.key) ?? 0;
    (columns[l] ??= []).push(p.key);
  }
  const pos = new Map<string, { x: number; y: number }>();
  columns.forEach((keys, col) =>
    keys.forEach((key, row) => pos.set(key, { x: col * (NODE_W + GAP_X), y: row * (NODE_H + GAP_Y) })),
  );
  const width = columns.length * (NODE_W + GAP_X) - GAP_X + 2;
  const height = Math.max(...columns.map((c) => c.length)) * (NODE_H + GAP_Y) - GAP_Y + 2;
  const title = (key: string) => planned.find((p) => p.key === key)?.title ?? key;

  return (
    <div className="graph-wrap">
      <svg
        className="graph"
        width={width}
        height={height}
        viewBox={`-1 -1 ${width} ${height}`}
        role="img"
        aria-label={t("missions.graph")}
        data-testid="dependency-graph"
      >
        <defs>
          <marker id="arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto">
            <path d="M0,0 L8,4 L0,8 z" className="graph-arrow" />
          </marker>
        </defs>
        {planned.flatMap((p) =>
          (deps.get(p.key) ?? []).map((d) => {
            const a = pos.get(d);
            const b = pos.get(p.key);
            if (!a || !b) return null;
            const x1 = a.x + NODE_W;
            const y1 = a.y + NODE_H / 2;
            const x2 = b.x - 2;
            const y2 = b.y + NODE_H / 2;
            const mid = (x1 + x2) / 2;
            return (
              <path
                key={`${d}-${p.key}`}
                className="graph-edge"
                d={`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`}
                markerEnd="url(#arrow)"
              />
            );
          }),
        )}
        {planned.map((p) => {
          const at = pos.get(p.key);
          if (!at) return null;
          const task = byKey.get(p.key);
          const state = task?.state ?? "pending";
          const label = title(p.key);
          const node = (
            <g transform={`translate(${at.x},${at.y})`} className={`graph-node node-${state}`}>
              <title>{`${label} (${p.role}): ${state}`}</title>
              <rect width={NODE_W} height={NODE_H} rx={6} />
              <text x={10} y={19} className="graph-title">
                {label.length > 26 ? `${label.slice(0, 25)}…` : label}
              </text>
              <text x={10} y={36} className="graph-state">
                {state} · {p.role}
              </text>
            </g>
          );
          return task ? (
            <a key={p.key} href={`#/tasks/${task.id}`}>
              {node}
            </a>
          ) : (
            <g key={p.key}>{node}</g>
          );
        })}
      </svg>
    </div>
  );
}

/** A link to the mission's result, served from its integration commit. */
export function PreviewButton({ m }: { m: MissionDetail }) {
  const { t } = useI18n();
  const [link, setLink] = useState<PreviewLink>();
  if (!m.integration_branch && !m.delivered_commit) return null;
  return (
    <span className="action">
      <Action label={t("missions.preview")} run={() => api.previewLink(m.id)} onDone={(l) => setLink(l as PreviewLink)} />
      {link ? (
        link.entry ? (
          <a href={link.url} target="_blank" rel="noopener noreferrer" data-testid="preview-link">
            {t("missions.previewOpen", { entry: link.entry })}
          </a>
        ) : (
          <span className="muted">{t("missions.previewNoEntry")}</span>
        )
      ) : null}
    </span>
  );
}

/** Edit a proposed plan before approving it. */
export function PlanEditor({ m, onSaved }: { m: MissionDetail; onSaved: () => void }) {
  const { t } = useI18n();
  const roles = useData(() => api.roles(), [], false);
  const original = (m.plan as Plan | null) ?? { tasks: [] };
  const [plan, setPlan] = useState<Plan>(() => structuredClone(original));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [newKey, setNewKey] = useState("");

  const update = (key: string, change: Partial<PlannedTask>) =>
    setPlan((p) => ({ ...p, tasks: p.tasks.map((x) => (x.key === key ? { ...x, ...change } : x)) }));
  const remove = (key: string) =>
    setPlan((p) => ({
      ...p,
      tasks: p.tasks
        .filter((x) => x.key !== key)
        .map((x) => ({ ...x, depends_on: (x.depends_on ?? []).filter((d) => d !== key) })),
    }));
  const add = () => {
    const key = newKey.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "-");
    if (!key || plan.tasks.some((x) => x.key === key)) return;
    setPlan((p) => ({
      ...p,
      tasks: [...p.tasks, { key, role: "frontend-engineer", title: key, spec: "", depends_on: [] }],
    }));
    setNewKey("");
  };
  const save = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await api.editPlan(m.id, plan);
      onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="stack" data-testid="plan-editor">
      <p className="muted">{t("plan.help")}</p>
      {plan.tasks.map((task) => (
        <fieldset key={task.key} className="plan-task">
          <legend>
            <code>{task.key}</code>
          </legend>
          <div className="row">
            <label className="grow">
              {t("plan.title")}
              <input value={task.title} onChange={(e) => update(task.key, { title: e.target.value })} />
            </label>
            <label>
              {t("plan.role")}
              <select value={task.role} onChange={(e) => update(task.key, { role: e.target.value })}>
                {[...new Set([task.role, ...(roles.data ?? []).map((r) => r.name)])].map((r) => (
                  <option key={r} value={r}>
                    {r}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("plan.kind")}
              <select value={task.kind ?? "code"} onChange={(e) => update(task.key, { kind: e.target.value })}>
                <option value="code">code</option>
                <option value="analysis">analysis</option>
              </select>
            </label>
          </div>
          <label>
            {t("plan.spec")}
            <textarea rows={4} value={task.spec ?? ""} onChange={(e) => update(task.key, { spec: e.target.value })} />
          </label>
          <div className="row">
            <span className="muted">{t("plan.dependsOn")}</span>
            {plan.tasks
              .filter((other) => other.key !== task.key)
              .map((other) => (
                <label key={other.key} className="inline">
                  <input
                    type="checkbox"
                    checked={(task.depends_on ?? []).includes(other.key)}
                    onChange={(e) =>
                      update(task.key, {
                        depends_on: e.target.checked
                          ? [...(task.depends_on ?? []), other.key]
                          : (task.depends_on ?? []).filter((d) => d !== other.key),
                      })
                    }
                  />
                  {other.key}
                </label>
              ))}
            <button type="button" className="btn btn-danger" onClick={() => remove(task.key)}>
              {t("plan.remove")}
            </button>
          </div>
        </fieldset>
      ))}
      <div className="row">
        <label>
          {t("plan.newKey")}
          <input value={newKey} onChange={(e) => setNewKey(e.target.value)} placeholder="faq" />
        </label>
        <button type="button" className="btn" onClick={add}>
          {t("plan.add")}
        </button>
        <span className="grow" />
        <button type="button" className="btn" onClick={() => setPlan(structuredClone(original))}>
          {t("plan.reset")}
        </button>
        <button type="button" className="btn btn-primary" disabled={busy || plan.tasks.length === 0} onClick={save}>
          {t("plan.save")}
        </button>
      </div>
      {error ? <ErrorBox message={error} /> : null}
    </div>
  );
}
