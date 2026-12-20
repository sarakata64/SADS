import { useState } from "react";
import { type GateResult, api } from "../api";
import { useI18n } from "../i18n";
import { Badge, ErrorBox, Loading, Pre, Section, short, useData, when } from "../ui";

export function Quality() {
  const { t } = useI18n();
  const gates = useData(() => api.gates(), []);
  return (
    <Section title={t("nav.quality")}>
      <Loading data={gates.data} error={gates.error}>
        {(rows) => <GateTable rows={rows} />}
      </Loading>
    </Section>
  );
}

export function GateTable({ rows }: { rows: GateResult[] }) {
  const { t } = useI18n();
  const [open, setOpen] = useState<string>();
  const [log, setLog] = useState<string>();
  const [error, setError] = useState<string>();
  const show = async (id: string) => {
    setOpen(id);
    setLog(undefined);
    setError(undefined);
    try {
      const data = await api.gateLog(id);
      setLog(String(data.entries[0]?.text ?? ""));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <>
      <table data-testid="gate-table">
        <thead>
          <tr>
            <th>{t("quality.gate")}</th>
            <th>{t("quality.status")}</th>
            <th>{t("quality.commit")}</th>
            <th>scope</th>
            <th>{t("quality.duration")}</th>
            <th>{t("quality.sha")}</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((g) => (
            <tr key={g.id}>
              <td>
                <code>{g.gate}</code>
              </td>
              <td>
                <Badge value={g.status} />
              </td>
              <td>
                <code>{short(g.commit_sha)}</code>
              </td>
              <td>
                {g.task_id ? (
                  <a href={`#/tasks/${g.task_id}`}>task</a>
                ) : g.mission_id ? (
                  <a href={`#/missions/${g.mission_id}`}>mission</a>
                ) : (
                  "—"
                )}
              </td>
              <td>{g.duration_s.toFixed(2)}</td>
              <td title={g.log_sha256 ?? ""}>
                <code>{short(g.log_sha256)}</code>
              </td>
              <td>
                <button type="button" className="btn btn-secondary" onClick={() => show(g.id)}>
                  {t("quality.log")}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {open ? (
        <div className="drawer" data-testid="gate-log">
          <p className="muted">
            {when(rows.find((g) => g.id === open)?.created_at)}{" "}
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(undefined)}>
              {t("common.close")}
            </button>
          </p>
          {error ? <ErrorBox message={error} /> : null}
          {log !== undefined ? <Pre text={log} /> : null}
        </div>
      ) : null}
    </>
  );
}
