import { useEffect, useState } from "react";
import { api, type Provider, type ProviderSettings } from "../api";
import { useI18n } from "../i18n";
import { PauseNotice } from "../pauses";
import { AddProvider, ModelForm, ProviderForm, RoutingCard } from "../providerSettings";
import { Action, Badge, ErrorBox, Loading, Section, useData } from "../ui";

export function Providers() {
  const { t } = useI18n();
  const providers = useData(() => api.providers(), []);
  const settings = useData(() => api.providerSettings(), []);
  const reload = () => {
    providers.reload();
    settings.reload();
  };
  return (
    <div className="stack">
      <p className="muted">{t("providers.edit")}</p>
      <Loading data={settings.data} error={settings.error}>
        {(conf) => (
          <Section title={t("pv.routing")}>
            <RoutingCard settings={conf} onChange={() => settings.reload()} />
          </Section>
        )}
      </Loading>
      {/* not <Loading>: with no provider yet, the page must still offer to add one */}
      {providers.error ? <ErrorBox message={providers.error} /> : null}
      {providers.data ? (
        <>
          {providers.data.length === 0 ? <p className="muted">{t("pv.none")}</p> : null}
          {providers.data.map((p) => (
            <ProviderCard key={p.id} p={p} settings={settings.data} reload={reload} />
          ))}
          {settings.data ? <AddProvider settings={settings.data} taken={providers.data.map((p) => p.id)} onDone={reload} /> : null}
        </>
      ) : providers.error ? null : (
        <p className="muted">{t("common.loading")}</p>
      )}
    </div>
  );
}

function ProviderCard({ p, settings, reload }: { p: Provider; settings: ProviderSettings | undefined; reload: () => void }) {
  const { t } = useI18n();
  const [editing, setEditing] = useState(false);
  const [model, setModel] = useState<string | null>(null); // "" adds a model
  return (
    <Section
      title={`${p.id} (${p.type})`}
      actions={
        <div className="pv-buttons">
          <button type="button" className="btn btn-secondary" onClick={() => setEditing(!editing)} aria-label={t("pv.editNamed", { name: p.id })}>
            {t("pv.edit")}
          </button>
          <Action
            label={t("pv.remove")}
            kind="danger"
            confirm={t("pv.removeConfirm", { name: p.id })}
            run={() => api.removeProvider(p.id)}
            onDone={reload}
          />
        </div>
      }
    >
      <PauseNotice provider={p} onResumed={reload} />
      {editing && settings ? <ProviderForm provider={p} settings={settings} onDone={reload} onClose={() => setEditing(false)} /> : null}
      <dl className="facts">
        <dt>{t("providers.location")}</dt>
        <dd>
          <Badge value={p.data_location} />
        </dd>
        {p.base_url ? (
          <>
            <dt>{t("pv.baseUrl")}</dt>
            <dd>
              <code>{p.base_url}</code>
            </dd>
          </>
        ) : null}
        {p.command ? (
          <>
            <dt>{t("pv.command")}</dt>
            <dd>
              <code>{p.command}</code>
            </dd>
          </>
        ) : null}
        <dt>{t("providers.key")}</dt>
        <dd data-testid={`key-${p.id}`}>{p.api_key_ref ? <code>{p.api_key_ref}</code> : t("pv.noKey")}</dd>
        <dt>{t("providers.enabled")}</dt>
        <dd>
          <Switch provider={p} onDone={reload} />
        </dd>
        <dt>{t("providers.budget")}</dt>
        <dd>
          <Budget provider={p} onDone={reload} />
        </dd>
      </dl>
      {p.description ? <p className="muted">{p.description}</p> : null}
      <table>
        <thead>
          <tr>
            <th>{t("providers.models")}</th>
            <th>runtime</th>
            <th>capabilities</th>
            <th>{t("pv.price")}</th>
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
              <td className="small">{m.pricing ? `$${m.pricing.input_per_mtok} / $${m.pricing.output_per_mtok}` : "—"}</td>
              <td>
                <Badge value={m.verification} />
              </td>
              <td>
                <div className="pv-buttons">
                  <Action
                    label={t("providers.test")}
                    confirm={t("providers.testWarning")}
                    run={() => api.testModel(p.id, m.name)}
                    onDone={reload}
                  />
                  <button type="button" className="btn btn-secondary" onClick={() => setModel(m.name)} aria-label={t("pv.editModelNamed", { name: m.name })}>
                    {t("pv.edit")}
                  </button>
                  {p.models.length > 1 ? (
                    <Action
                      label={t("pv.remove")}
                      kind="danger"
                      confirm={t("pv.removeModelConfirm", { name: m.name })}
                      run={() => api.removeModel(p.id, m.name)}
                      onDone={reload}
                    />
                  ) : null}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {model !== null && settings ? (
        <ModelForm
          key={model}
          provider={p}
          settings={settings}
          model={p.models.find((m) => m.name === model)}
          onDone={reload}
          onClose={() => setModel(null)}
        />
      ) : (
        <button type="button" className="btn btn-secondary" onClick={() => setModel("")}>
          {t("pv.addModel")}
        </button>
      )}
    </Section>
  );
}

function Switch({ provider, onDone }: { provider: Provider; onDone: () => void }) {
  const { t } = useI18n();
  const [error, setError] = useState<string>();
  const [on, setOn] = useState(provider.enabled);
  // One change at a time: two quick flips could otherwise reach the server out of order,
  // or the reload after the first could undo the second on screen.
  const [busy, setBusy] = useState(false);
  useEffect(() => setOn(provider.enabled), [provider.enabled]);
  const flip = async () => {
    const next = !on;
    setOn(next); // answer at once; go back if the server refuses
    setBusy(true);
    setError(undefined);
    try {
      await api.changeProvider(provider.id, { enabled: next });
      onDone();
    } catch (err) {
      setOn(!next);
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <label className="switch">
        <input
          type="checkbox"
          role="switch"
          checked={on}
          disabled={busy}
          onChange={flip}
          aria-label={t("providers.enabled")}
        />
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
