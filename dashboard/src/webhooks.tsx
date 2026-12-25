// Team notifications: the webhooks SADS posts to (Slack, Teams, Discord, any program),
// what each receives, how its last delivery went, and a form to add one. The address
// typed here goes to the OS keychain; the API never sends it back.
import { type FormEvent, useState } from "react";
import { api, type NotificationsState, type WebhookKind, type WebhookView } from "./api";
import { type MessageKey, useI18n } from "./i18n";
import { ErrorBox, Loading, Section, useData, when } from "./ui";

const KINDS: WebhookKind[] = ["slack", "teams", "discord", "json"];
const GROUPS = ["needs_you", "finished", "problems"] as const;

function message(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export function WebhooksCard() {
  const { t } = useI18n();
  const state = useData(() => api.notifications(), []);
  const [data, setData] = useState<NotificationsState>();
  const current = data ?? state.data;
  return (
    <Section title={t("webhooks.title")}>
      <p className="muted">{t("webhooks.help")}</p>
      <Loading data={current} error={state.error}>
        {(s) => (
          <div className="stack" data-testid="webhooks">
            <MessageSettings s={s} onChange={setData} />
            {s.webhooks.length ? (
              <table className="hooks">
                <thead>
                  <tr>
                    <th>{t("webhooks.name")}</th>
                    <th>{t("webhooks.kind")}</th>
                    <th>{t("webhooks.receives")}</th>
                    <th>{t("webhooks.status")}</th>
                    <th>{t("webhooks.enabled")}</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {s.webhooks.map((w) => (
                    <HookRow key={w.name} hook={w} onChange={setData} />
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="muted">{t("webhooks.none")}</p>
            )}
            <AddHook names={s.webhooks.map((w) => w.name)} onChange={setData} />
          </div>
        )}
      </Loading>
    </Section>
  );
}

function MessageSettings({ s, onChange }: { s: NotificationsState; onChange: (s: NotificationsState) => void }) {
  const { t } = useI18n();
  const [error, setError] = useState<string>();
  const setLanguage = async (language: "en" | "fr") => {
    setError(undefined);
    try {
      onChange(await api.notificationSettings({ language }));
    } catch (err) {
      setError(message(err));
    }
  };
  return (
    <div className="hook-settings">
      <label className="inline">
        {t("webhooks.language")}
        <select value={s.language} onChange={(e) => setLanguage(e.target.value as "en" | "fr")}>
          <option value="en">English</option>
          <option value="fr">Français</option>
        </select>
      </label>
      <span className="muted small">
        {t("webhooks.linksTo")} <code>{s.links_to}</code>
      </span>
      {error ? <ErrorBox message={error} /> : null}
    </div>
  );
}

function HookRow({ hook, onChange }: { hook: WebhookView; onChange: (s: NotificationsState) => void }) {
  const { t } = useI18n();
  const [on, setOn] = useState(hook.enabled);
  const [error, setError] = useState<string>();
  const [test, setTest] = useState<{ ok: boolean; error: string | null }>();
  const [busy, setBusy] = useState(false);
  const [moving, setMoving] = useState(false);
  const [address, setAddress] = useState("");
  const [moved, setMoved] = useState(false);
  const move = async () => {
    setError(undefined);
    try {
      onChange(await api.changeWebhook(hook.name, { url: address }));
      setAddress(""); // the address is not kept in the page
      setMoving(false);
      setMoved(true);
    } catch (err) {
      setError(message(err));
    }
  };
  const flip = async () => {
    const next = !on;
    setOn(next);
    setError(undefined);
    try {
      onChange(await api.changeWebhook(hook.name, { enabled: next }));
    } catch (err) {
      setOn(!next);
      setError(message(err));
    }
  };
  const sendTest = async () => {
    setBusy(true);
    setTest(undefined);
    setError(undefined);
    try {
      setTest(await api.testWebhook(hook.name));
      onChange(await api.notifications());
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!window.confirm(t("webhooks.removeConfirm", { name: hook.name }))) return;
    try {
      onChange(await api.removeWebhook(hook.name));
    } catch (err) {
      setError(message(err));
    }
  };
  const groups = hook.events.map((e) =>
    (GROUPS as readonly string[]).includes(e) ? t(`webhooks.group.${e}` as MessageKey) : e,
  );
  return (
    <tr data-testid={`hook-${hook.name}`}>
      <td>
        <strong>{hook.name}</strong>
        <div className="muted small">
          <code>{hook.url_ref}</code>
        </div>
      </td>
      <td>
        <span className={`hook-kind hook-${hook.kind}`}>{t(`webhooks.kind.${hook.kind}` as MessageKey)}</span>
      </td>
      <td className="small">{groups.join(", ")}</td>
      <td className="small" data-testid="hook-status">
        {hook.last_error ? (
          <span className="hook-bad" title={hook.last_error_at ?? ""}>
            ✗ {hook.last_error}
          </span>
        ) : hook.last_ok_at ? (
          <span className="hook-ok">✓ {t("webhooks.lastSent", { when: when(hook.last_ok_at) })}</span>
        ) : (
          <span className="muted">{t("webhooks.nothingYet")}</span>
        )}
        {hook.waiting ? <div className="hook-bad">{t("webhooks.waiting", { n: hook.waiting })}</div> : null}
        {moved ? (
          <div className="hook-ok saved" role="status">
            {t("webhooks.moved")}
          </div>
        ) : null}
        {moving ? (
          <form
            className="hook-move"
            onSubmit={(e) => {
              e.preventDefault();
              void move();
            }}
          >
            <label>
              {t("webhooks.newAddress")}
              <input
                type="password"
                autoComplete="off"
                value={address}
                onChange={(e) => setAddress(e.target.value)}
                placeholder="https://…"
                required
              />
            </label>
            <button type="submit" className="btn btn-secondary">
              {t("webhooks.saveAddress")}
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setMoving(false)}>
              {t("webhooks.cancel")}
            </button>
          </form>
        ) : null}
        {test ? (
          <div className={test.ok ? "hook-ok saved" : "hook-bad"} role="status">
            {test.ok ? t("webhooks.testOk") : t("webhooks.testFailed", { error: test.error ?? "" })}
          </div>
        ) : null}
        {error ? <ErrorBox message={error} /> : null}
      </td>
      <td>
        <label className="switch">
          <input type="checkbox" role="switch" checked={on} onChange={flip} aria-label={t("webhooks.enabledFor", { name: hook.name })} />
          <span className="switch-track" aria-hidden="true" />
        </label>
      </td>
      <td>
        <div className="hook-actions">
          <button type="button" className="btn btn-secondary" disabled={busy} onClick={sendTest}>
            {busy ? t("webhooks.sending") : t("webhooks.test")}
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setMoving(true);
              setMoved(false);
            }}
            aria-label={t("webhooks.changeAddressNamed", { name: hook.name })}
          >
            {t("webhooks.changeAddress")}
          </button>
          <button type="button" className="btn btn-danger" onClick={remove} aria-label={t("webhooks.removeNamed", { name: hook.name })}>
            {t("webhooks.remove")}
          </button>
        </div>
      </td>
    </tr>
  );
}

function AddHook({ names, onChange }: { names: string[]; onChange: (s: NotificationsState) => void }) {
  const { t } = useI18n();
  const [name, setName] = useState("");
  const [kind, setKind] = useState<WebhookKind>("slack");
  const [url, setUrl] = useState("");
  const [events, setEvents] = useState<string[]>([...GROUPS]);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const taken = names.includes(name);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      onChange(await api.addWebhook({ name, kind, url, events }));
      setName("");
      setUrl(""); // the address is not kept in the page
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };
  const toggle = (group: string) =>
    setEvents((list) => (list.includes(group) ? list.filter((g) => g !== group) : [...list, group]));
  return (
    <form className="hook-form" onSubmit={submit} aria-label={t("webhooks.add")}>
      <h3>{t("webhooks.add")}</h3>
      <div className="hook-fields">
        <label>
          {t("webhooks.name")}
          <input
            value={name}
            onChange={(e) => setName(e.target.value.toLowerCase())}
            pattern="[a-z0-9][a-z0-9_\-]{0,40}"
            placeholder="team"
            required
          />
        </label>
        <label>
          {t("webhooks.kind")}
          <select value={kind} onChange={(e) => setKind(e.target.value as WebhookKind)}>
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {t(`webhooks.kind.${k}` as MessageKey)}
              </option>
            ))}
          </select>
        </label>
        <label className="hook-url">
          {t("webhooks.address")}
          <input
            type="password"
            autoComplete="off"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://…"
            required
          />
        </label>
      </div>
      <fieldset className="hook-groups">
        <legend>{t("webhooks.receives")}</legend>
        {GROUPS.map((g) => (
          <label key={g} className="inline">
            <input type="checkbox" checked={events.includes(g)} onChange={() => toggle(g)} />
            <span>
              <strong>{t(`webhooks.group.${g}` as MessageKey)}</strong>{" "}
              <span className="muted small">{t(`webhooks.group.${g}.help` as MessageKey)}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <p className="muted small">{t(`webhooks.where.${kind}` as MessageKey)}</p>
      <p className="muted small">{t("webhooks.secretHelp")}</p>
      <button type="submit" className="btn btn-primary" disabled={busy || taken || !events.length}>
        {t("webhooks.addButton")}
      </button>
      {taken ? <p className="error">{t("webhooks.taken")}</p> : null}
      {error ? <ErrorBox message={error} /> : null}
    </form>
  );
}
