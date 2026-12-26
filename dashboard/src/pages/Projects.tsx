import { type FormEvent, useState } from "react";
import { type Project, api } from "../api";
import { useI18n } from "../i18n";
import { Action, Badge, ErrorBox, Loading, Pre, Section, useData } from "../ui";

export function Projects() {
  const { t } = useI18n();
  const projects = useData(() => api.projects(), []);
  const [open, setOpen] = useState<string>();

  return (
    <div className="stack">
      <Section title={t("nav.projects")}>
        <Loading data={projects.data} error={projects.error}>
          {(rows) => (
            <table data-testid="project-table">
              <thead>
                <tr>
                  <th>{t("missions.project")}</th>
                  <th>{t("projects.path")}</th>
                  <th>{t("projects.branch")}</th>
                  <th>{t("projects.classification")}</th>
                  <th>{t("projects.gates")}</th>
                  <th>{t("projects.taskBudget")}</th>
                  <th>{t("quality.status")}</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((p) => (
                  <ProjectRow
                    key={p.id}
                    p={p}
                    open={open === p.id}
                    toggle={() => setOpen(open === p.id ? undefined : p.id)}
                    reload={projects.reload}
                  />
                ))}
              </tbody>
            </table>
          )}
        </Loading>
      </Section>
      <FromTemplate onCreated={projects.reload} />
      <RegisterExisting onAdded={projects.reload} />
    </div>
  );
}

function ProjectRow({ p, open, toggle, reload }: {
  p: Project;
  open: boolean;
  toggle: () => void;
  reload: () => void;
}) {
  const { t } = useI18n();
  const [reloaded, setReloaded] = useState(false);
  return (
    <>
      <tr>
        <td>
          <a href="#/missions">{p.name}</a>
        </td>
        <td>
          <code>{p.repo_path}</code>
        </td>
        <td>{p.default_branch}</td>
        <td>
          <Badge value={p.classification} />
        </td>
        <td>{Object.keys((p.config.gates as object | undefined) ?? {}).join(", ")}</td>
        <td>
          <TaskBudget p={p} onDone={reload} />
        </td>
        <td>
          <Badge value={p.status} />
        </td>
        <td>
          <div className="actions">
            <button type="button" className="btn" aria-expanded={open} onClick={toggle}>
              {t("projects.config")}
            </button>
            <Action
              label={t("projects.reload")}
              run={() => api.reloadProject(p.id)}
              onDone={() => {
                setReloaded(true);
                reload();
              }}
            />
          </div>
          {reloaded ? <p className="ok">{t("projects.reloaded")}</p> : null}
        </td>
      </tr>
      {open ? (
        <tr>
          <td colSpan={8}>
            <p className="muted">{t("projects.configHelp")}</p>
            <Pre text={toYaml(p.config)} label={`config-${p.name}`} />
          </td>
        </tr>
      ) : null}
    </>
  );
}

/** The per-task budget in force: chosen in SADS, else the one of .sads/project.yaml. */
export function taskBudget(p: Project): { usd: number | null; fromFile: boolean } {
  const fromFile = p.budget_override === null || p.budget_override === undefined;
  const source = fromFile ? ((p.config.budget as { per_task_usd?: number } | undefined) ?? {}) : p.budget_override!;
  const usd = source.per_task_usd;
  return { usd: typeof usd === "number" ? usd : null, fromFile };
}

/** Change the per-task budget without touching the repository: an amount, empty for
 * no limit, or back to the value of .sads/project.yaml. */
function TaskBudget({ p, onDone }: { p: Project; onDone: () => void }) {
  const { t } = useI18n();
  const current = taskBudget(p);
  const [value, setValue] = useState(current.usd === null ? "" : String(current.usd));
  const [error, setError] = useState<string>();
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const send = async (body: { follow_file?: boolean; per_task_usd?: number | null }) => {
    setError(undefined);
    setSaved(false);
    setBusy(true);
    try {
      const updated = await api.setProjectBudget(p.id, body);
      const now = taskBudget(updated);
      setValue(now.usd === null ? "" : String(now.usd));
      setSaved(true);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className="budget-form"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        const amount = value.trim() === "" ? null : Number(value);
        if (amount !== null && (!Number.isFinite(amount) || amount <= 0 || amount > 1000)) {
          setError(t("projects.taskBudgetInvalid"));
          return;
        }
        void send({ per_task_usd: amount });
      }}
    >
      <span className="muted">$</span>
      <input
        type="number"
        min={0.01}
        max={1000}
        step={0.5}
        inputMode="decimal"
        value={value}
        placeholder={t("projects.noLimit")}
        aria-label={t("projects.taskBudgetOf", { name: p.name })}
        onChange={(e) => {
          setValue(e.target.value);
          setSaved(false);
        }}
      />
      <button type="submit" className="btn btn-secondary" disabled={busy}>
        {t("providers.save")}
      </button>
      {current.fromFile ? null : (
        <button type="button" className="btn btn-secondary" disabled={busy} onClick={() => void send({ follow_file: true })}>
          {t("projects.useFile")}
        </button>
      )}
      <span className="muted">{current.fromFile ? t("projects.budgetFromFile") : t("projects.budgetFromSads")}</span>
      {saved ? <span className="saved" role="status">{t("providers.saved")}</span> : null}
      {error ? <ErrorBox message={error} /> : null}
    </form>
  );
}

/** A readable YAML rendering of the configuration (display only). */
export function toYaml(config: Record<string, unknown>): string {
  return yamlLines(config, "").join("\n");
}

function scalar(v: unknown): string {
  if (typeof v === "string") return /^[\w./@*-][\w ./@*:-]*$/.test(v) && !v.endsWith(" ") ? v : JSON.stringify(v);
  return JSON.stringify(v) ?? "null";
}

function yamlLines(obj: Record<string, unknown>, indent: string): string[] {
  const out: string[] = [];
  for (const [k, v] of Object.entries(obj)) {
    if (typeof v === "string" && v.includes("\n")) {
      out.push(`${indent}${k}: |`);
      for (const line of v.trimEnd().split("\n")) out.push(`${indent}  ${line}`);
    } else if (Array.isArray(v)) {
      if (v.every((x) => typeof x !== "object" || x === null)) {
        out.push(`${indent}${k}: [${v.map(scalar).join(", ")}]`);
      } else {
        out.push(`${indent}${k}:`);
        for (const item of v) {
          const lines = yamlLines(item as Record<string, unknown>, `${indent}  `);
          lines[0] = `${indent}- ${lines[0]?.trimStart() ?? ""}`;
          out.push(...lines);
        }
      }
    } else if (v !== null && typeof v === "object") {
      const entries = Object.keys(v);
      if (entries.length === 0) out.push(`${indent}${k}: {}`);
      else out.push(`${indent}${k}:`, ...yamlLines(v as Record<string, unknown>, `${indent}  `));
    } else {
      out.push(`${indent}${k}: ${scalar(v)}`);
    }
  }
  return out;
}

function FromTemplate({ onCreated }: { onCreated: () => void }) {
  const { t } = useI18n();
  const templates = useData(() => api.templates(), [], false);
  const [template, setTemplate] = useState("");
  const [path, setPath] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [created, setCreated] = useState<Project>();
  const chosen = template || templates.data?.[0]?.name || "";
  const info = templates.data?.find((x) => x.name === chosen);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    setCreated(undefined);
    try {
      const project = await api.initProject({
        path: path.trim(),
        template: chosen,
        name: name.trim() || undefined,
        description,
      });
      setCreated(project);
      setPath("");
      setName("");
      setDescription("");
      onCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Section title={t("projects.fromTemplate")}>
      <p className="muted">{t("projects.fromTemplateHelp")}</p>
      <form onSubmit={submit} className="stack" data-testid="template-form">
        <div className="row">
          <label>
            {t("projects.template")}
            <select value={chosen} onChange={(e) => setTemplate(e.target.value)}>
              {(templates.data ?? []).map((x) => (
                <option key={x.name} value={x.name}>
                  {x.name}
                </option>
              ))}
            </select>
          </label>
          <label className="grow">
            {t("projects.newPath")}
            <input value={path} onChange={(e) => setPath(e.target.value)} required />
          </label>
          <label>
            {t("projects.name")}
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t("projects.nameDefault")}
            />
          </label>
        </div>
        {info ? <p className="muted">{info.description}</p> : null}
        <label>
          {t("projects.description")}
          <textarea
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            rows={3}
            placeholder={t("projects.descriptionHint")}
          />
        </label>
        <div>
          <button type="submit" className="btn btn-primary" disabled={busy || !chosen}>
            {t("projects.create")}
          </button>
        </div>
      </form>
      {created ? (
        <p className="ok" data-testid="template-created">
          {t("projects.created", { name: created.name })}{" "}
          <a href={`#/start/${created.id}`}>{t("projects.nextMission")}</a>
        </p>
      ) : null}
      {error ? <ErrorBox message={error} /> : null}
    </Section>
  );
}

function RegisterExisting({ onAdded }: { onAdded: () => void }) {
  const { t } = useI18n();
  const [path, setPath] = useState("");
  const [message, setMessage] = useState<string>();
  const [error, setError] = useState<string>();

  const add = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    setMessage(undefined);
    try {
      await api.addProject(path.trim());
      setMessage(t("projects.added"));
      setPath("");
      onAdded();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <Section title={t("projects.add")}>
      <form onSubmit={add} className="row">
        <label className="grow">
          {t("projects.path")}
          <input value={path} onChange={(e) => setPath(e.target.value)} required />
        </label>
        <button type="submit" className="btn btn-primary">
          {t("projects.add")}
        </button>
      </form>
      {message ? <p className="ok">{message}</p> : null}
      {error ? <ErrorBox message={error} /> : null}
    </Section>
  );
}
