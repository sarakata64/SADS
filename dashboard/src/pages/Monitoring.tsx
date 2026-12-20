import { useState } from "react";
import { api } from "../api";
import { useI18n } from "../i18n";
import { Badge, Loading, Section, useData } from "../ui";

const pct = (value: number | null): string => (value === null ? "—" : `${Math.round(value * 100)}%`);

export function Monitoring() {
  const { t } = useI18n();
  const [days, setDays] = useState(7);
  const health = useData(() => api.health(), []);
  const metrics = useData(() => api.metrics(days), [days]);
  return (
    <div className="stack">
      <Section title={t("monitoring.services")}>
        <Loading data={health.data} error={health.error}>
          {(h) => (
            <ul className="plain" data-testid="services">
              {Object.entries(h.services).map(([name, check]) => (
                <li key={name}>
                  <Badge value={check.ok ? "ok" : "failed"} /> <strong>{name}</strong>: {check.detail}
                </li>
              ))}
            </ul>
          )}
        </Loading>
      </Section>
      <Loading data={metrics.data} error={metrics.error}>
        {(m) => (
          <>
            <Section
              title={t("monitoring.queue")}
              actions={
                <select
                  aria-label="days"
                  value={days}
                  onChange={(e) => setDays(Number(e.target.value))}
                >
                  {[1, 7, 30, 90].map((d) => (
                    <option key={d} value={d}>
                      {t("monitoring.days", { days: d })}
                    </option>
                  ))}
                </select>
              }
            >
              <ul className="plain" data-testid="queue">
                {Object.entries(m.queue).map(([state, n]) => (
                  <li key={state}>
                    <Badge value={state} /> {n}
                  </li>
                ))}
              </ul>
            </Section>
            <Section title={t("monitoring.runs")}>
              {m.runs.length === 0 ? (
                <p className="muted">{t("common.empty")}</p>
              ) : (
                <table data-testid="run-stats">
                  <thead>
                    <tr>
                      <th>role</th>
                      <th>{t("runs.provider")}</th>
                      <th className="num">{t("costs.runs")}</th>
                      <th className="num">{t("monitoring.successRate")}</th>
                      <th className="num">{t("monitoring.avgDuration")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {m.runs.map((r) => (
                      <tr key={`${r.role}-${r.provider_id}-${r.model}`}>
                        <td>{r.role}</td>
                        <td>
                          {r.provider_id}/{r.model}
                        </td>
                        <td className="num">{r.runs}</td>
                        <td className="num">{pct(r.success_rate)}</td>
                        <td className="num">
                          {r.avg_duration_s === null ? "—" : r.avg_duration_s.toFixed(1)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Section>
            <Section title={t("monitoring.gates")}>
              {m.gates.length === 0 ? (
                <p className="muted">{t("common.empty")}</p>
              ) : (
                <table data-testid="gate-stats">
                  <thead>
                    <tr>
                      <th>{t("quality.gate")}</th>
                      <th className="num">{t("costs.runs")}</th>
                      <th className="num">{t("monitoring.passRate")}</th>
                      <th className="num">{t("monitoring.skipped")}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {m.gates.map((g) => (
                      <tr key={g.gate}>
                        <td>
                          <code>{g.gate}</code>
                        </td>
                        <td className="num">{g.runs}</td>
                        <td className="num">{pct(g.pass_rate)}</td>
                        <td className="num">{g.skipped}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </Section>
          </>
        )}
      </Loading>
    </div>
  );
}
