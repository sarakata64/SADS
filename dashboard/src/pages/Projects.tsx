import { type FormEvent, useState } from "react";
import { api } from "../api";
import { useI18n } from "../i18n";
import { Badge, ErrorBox, Loading, Section, useData } from "../ui";

export function Projects() {
  const { t } = useI18n();
  const projects = useData(() => api.projects(), []);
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
      projects.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="stack">
      <Section title={t("nav.projects")}>
        <Loading data={projects.data} error={projects.error}>
          {(rows) => (
            <table>
              <thead>
                <tr>
                  <th>{t("missions.project")}</th>
                  <th>{t("projects.path")}</th>
                  <th>{t("projects.branch")}</th>
                  <th>{t("projects.classification")}</th>
                  <th>{t("projects.gates")}</th>
                  <th>{t("quality.status")}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((p) => (
                  <tr key={p.id}>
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
                      <Badge value={p.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Loading>
      </Section>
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
    </div>
  );
}
