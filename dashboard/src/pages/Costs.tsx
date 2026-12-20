import { useState } from "react";
import { api } from "../api";
import { DailyBars, MeterList, fillDays } from "../charts";
import { useI18n } from "../i18n";
import { Loading, Section, useData } from "../ui";

// Three significant digits below $1 (small runs cost fractions of a cent), cents above.
const usd = (v: number) => (v === 0 ? "$0" : `$${v < 1 ? Number(v.toPrecision(3)) : v.toFixed(2)}`);

export function Costs() {
  const { t } = useI18n();
  const [days, setDays] = useState(30);
  const costs = useData(() => api.costs(days), [days]);
  const providers = useData(() => api.providers(), [], false);
  const today = new Date().toISOString().slice(0, 10);
  const budgets = (providers.data ?? [])
    .filter((p) => p.daily_budget_usd !== null)
    .map((p) => ({
      name: p.id,
      limit: p.daily_budget_usd ?? 0,
      value: (costs.data?.rows ?? [])
        .filter((r) => r.provider_id === p.id && r.day === today)
        .reduce((sum, r) => sum + r.cost_usd, 0),
    }));
  return (
    <div className="stack">
      {budgets.length ? (
        <Section title={t("costs.budgets")}>
          <p className="muted">{t("costs.budgetsHelp")}</p>
          <MeterList meters={budgets} format={usd} warn={t("costs.budgetWarn")} reached={t("costs.budgetReached")} />
        </Section>
      ) : null}
      <Section title={t("costs.perDay")}>
        <Loading data={costs.data} error={costs.error}>
          {(c) => (
            <DailyBars
              points={fillDays(
                c.rows.map((r) => ({ day: r.day, value: r.cost_usd })),
                days,
              )}
              format={usd}
              label={t("costs.perDay")}
            />
          )}
        </Loading>
      </Section>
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
    </div>
  );
}
