import { api } from "../api";
import { useI18n } from "../i18n";
import { PauseNotice } from "../pauses";
import { Action, Badge, Loading, Section, useData } from "../ui";

export function Providers() {
  const { t } = useI18n();
  const providers = useData(() => api.providers(), []);
  return (
    <div className="stack">
      <p className="muted">{t("providers.edit")}</p>
      <Loading data={providers.data} error={providers.error}>
        {(rows) => (
          <>
            {rows.map((p) => (
              <Section key={p.id} title={`${p.id} (${p.type})`}>
                <PauseNotice provider={p} onResumed={providers.reload} />
                <dl className="facts">
                  <dt>{t("providers.location")}</dt>
                  <dd>
                    <Badge value={p.data_location} />
                  </dd>
                  <dt>{t("providers.key")}</dt>
                  <dd>{p.has_api_key ? t("common.yes") : t("common.no")}</dd>
                  <dt>{t("providers.budget")}</dt>
                  <dd>{p.daily_budget_usd ?? "—"}</dd>
                </dl>
                {p.description ? <p className="muted">{p.description}</p> : null}
                <table>
                  <thead>
                    <tr>
                      <th>{t("providers.models")}</th>
                      <th>runtime</th>
                      <th>capabilities</th>
                      <th>{t("providers.verification")}</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {p.models.map((m) => (
                      <tr key={m.name}>
                        <td>
                          <code>{m.name}</code>
                        </td>
                        <td>{m.runtime}</td>
                        <td>{m.capabilities.join(", ")}</td>
                        <td>
                          <Badge value={m.verification} />
                        </td>
                        <td>
                          <Action
                            label={t("providers.test")}
                            confirm={t("providers.testWarning")}
                            run={() => api.testModel(p.id, m.name)}
                            onDone={providers.reload}
                          />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Section>
            ))}
          </>
        )}
      </Loading>
    </div>
  );
}
