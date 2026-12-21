import { useEffect, useState } from "react";
import { api, type Provider } from "../api";
import { useI18n } from "../i18n";
import { PauseNotice } from "../pauses";
import { Action, Badge, ErrorBox, Loading, Section, useData } from "../ui";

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
                  <dt>{t("providers.enabled")}</dt>
                  <dd>
                    <Switch provider={p} onDone={providers.reload} />
                  </dd>
                  <dt>{t("providers.budget")}</dt>
                  <dd>
                    <Budget provider={p} onDone={providers.reload} />
                  </dd>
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

function Switch({ provider, onDone }: { provider: Provider; onDone: () => void }) {
  const { t } = useI18n();
  const [error, setError] = useState<string>();
  const [on, setOn] = useState(provider.enabled);
  useEffect(() => setOn(provider.enabled), [provider.enabled]);
  const flip = async () => {
    const next = !on;
    setOn(next); // answer at once; go back if the server refuses
    setError(undefined);
    try {
      await api.changeProvider(provider.id, { enabled: next });
      onDone();
    } catch (err) {
      setOn(!next);
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <>
      <label className="switch">
        <input type="checkbox" role="switch" checked={on} onChange={flip} aria-label={t("providers.enabled")} />
        <span className="switch-track" aria-hidden="true" />
        {on ? t("providers.on") : t("providers.off")}
      </label>
      {error ? <ErrorBox message={error} /> : null}
    </>
  );
}

function Budget({ provider, onDone }: { provider: Provider; onDone: () => void }) {
  const { t } = useI18n();
  const [value, setValue] = useState(provider.daily_budget_usd === null ? "" : String(provider.daily_budget_usd));
  const [error, setError] = useState<string>();
  const [saved, setSaved] = useState(false);
  const save = async (amount: number | null) => {
    setError(undefined);
    setSaved(false);
    try {
      await api.changeProvider(provider.id, { daily_budget_usd: amount });
      setSaved(true);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <form
      className="budget-form"
      onSubmit={(e) => {
        e.preventDefault();
        const amount = value.trim() === "" ? null : Number(value);
        if (amount !== null && (!Number.isFinite(amount) || amount < 0)) {
          setError(t("providers.budgetInvalid"));
          return;
        }
        void save(amount);
      }}
    >
      <span className="muted">$</span>
      <input
        type="number"
        min={0}
        step={0.5}
        inputMode="decimal"
        value={value}
        placeholder={t("providers.noBudget")}
        aria-label={t("providers.budget")}
        onChange={(e) => {
          setValue(e.target.value);
          setSaved(false);
        }}
      />
      <button type="submit" className="btn btn-secondary">
        {t("providers.save")}
      </button>
      {saved ? <span className="saved" role="status">{t("providers.saved")}</span> : null}
      {error ? <ErrorBox message={error} /> : null}
    </form>
  );
}
