import { useState } from "react";
import { api } from "../api";
import { useI18n } from "../i18n";
import { Loading, Section, useData } from "../ui";

export function Costs() {
  const { t } = useI18n();
  const [days, setDays] = useState(30);
  const costs = useData(() => api.costs(days), [days]);
  return (
    <Section
      title={t("nav.costs")}
      actions={
        <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="days">
          {[7, 30, 90, 365].map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
      }
    >
      <Loading data={costs.data} error={costs.error}>
        {(c) => (
          <>
            <p data-testid="cost-total">
              {t("costs.total", { days })}: <strong>${c.total_usd.toFixed(4)}</strong>
              {c.rows.some((r) => r.estimated) ? (
                <span className="muted"> ({t("costs.estimated")})</span>
              ) : null}
            </p>
            {c.rows.length === 0 ? (
              <p className="muted">{t("common.empty")}</p>
            ) : (
              <table>
                <thead>
                  <tr>
                    <th>{t("costs.day")}</th>
                    <th>{t("runs.provider")}</th>
                    <th>{t("costs.runs")}</th>
                    <th>{t("runs.tokens")}</th>
                    <th className="num">{t("runs.cost")}</th>
                  </tr>
                </thead>
                <tbody>
                  {c.rows.map((r) => (
                    <tr key={`${r.day}-${r.provider_id}-${r.model}`}>
                      <td>{r.day}</td>
                      <td>
                        {r.provider_id}/{r.model}
                      </td>
                      <td>{r.runs}</td>
                      <td>
                        {r.tokens_in} / {r.tokens_out}
                      </td>
                      <td className="num">
                        {r.cost_usd.toFixed(4)}
                        {r.estimated ? "*" : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </>
        )}
      </Loading>
    </Section>
  );
}
