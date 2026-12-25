// Provider settings from the dashboard: a provider's address, command, timeout, data
// location and key; its models; new providers; and how SADS chooses a model. Everything
// is written to providers.yaml by the API (the previous file is kept as .bak). A key typed
// here goes to the OS keychain and is never shown again.
import { type FormEvent, useState } from "react";
import { type ModelIn, type Provider, type ProviderModel, type ProviderSettings, type Routing, api } from "./api";
import { type MessageKey, useI18n } from "./i18n";
import { ErrorBox } from "./ui";

const HTTP_TYPES = ["openai_compat", "anthropic", "gemini"];
// external_cli needs a command template: it is declared in providers.yaml.
const ADDABLE = ["openai_compat", "anthropic", "gemini", "claude_code"];
const message = (err: unknown) => (err instanceof Error ? err.message : String(err));
const numberOrNull = (v: string) => (v.trim() === "" ? null : Number(v));

type KeyMode = "keep" | "type" | "ref" | "none";
interface KeyValue {
  mode: KeyMode;
  key: string;
  ref: string;
}

/** The key part of a change: nothing, the typed key, a reference, or no key. */
function keyChange(k: KeyValue): { api_key?: string; api_key_ref?: string | null } {
  if (k.mode === "type") return { api_key: k.key };
  if (k.mode === "ref") return { api_key_ref: k.ref.trim() };
  if (k.mode === "none") return { api_key_ref: null };
  return {};
}

function KeyField({ value, onChange, current }: { value: KeyValue; onChange: (v: KeyValue) => void; current: string | null }) {
  const { t } = useI18n();
  const modes: KeyMode[] = current ? ["keep", "type", "ref", "none"] : ["none", "type", "ref"];
  return (
    <fieldset className="pv-key">
      <legend>{t("pv.key")}</legend>
      <div className="pv-key-modes">
        {modes.map((m) => (
          <label key={m} className="inline small">
            <input type="radio" name="key-mode" checked={value.mode === m} onChange={() => onChange({ ...value, mode: m })} />
            {m === "keep" ? t("pv.key.keep", { ref: current ?? "" }) : t(`pv.key.${m}` as MessageKey)}
          </label>
        ))}
      </div>
      {value.mode === "type" ? (
        <label>
          {t("pv.key.value")}
          <input type="password" autoComplete="off" value={value.key} onChange={(e) => onChange({ ...value, key: e.target.value })} required />
          <span className="muted small">{t("pv.key.typeHelp")}</span>
        </label>
      ) : null}
      {value.mode === "ref" ? (
        <label>
          {t("pv.key.refValue")}
          <input value={value.ref} onChange={(e) => onChange({ ...value, ref: e.target.value })} placeholder="env://OPENAI_API_KEY" required />
          <span className="muted small">{t("pv.key.refHelp")}</span>
        </label>
      ) : null}
    </fieldset>
  );
}

export function ProviderForm({ provider, settings, onDone, onClose }: {
  provider: Provider;
  settings: ProviderSettings;
  onDone: () => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [description, setDescription] = useState(provider.description);
  const [baseUrl, setBaseUrl] = useState(provider.base_url ?? "");
  const [command, setCommand] = useState(provider.command ?? "");
  const [timeout, setTimeoutS] = useState(String(provider.timeout_s));
  const [location, setLocation] = useState(provider.data_location);
  const [key, setKey] = useState<KeyValue>({ mode: provider.api_key_ref ? "keep" : "none", key: "", ref: "" });
  const [error, setError] = useState<string>();
  const http = HTTP_TYPES.includes(provider.type);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    try {
      const keyPart = key.mode === "none" && !provider.api_key_ref ? {} : keyChange(key);
      await api.changeProvider(provider.id, {
        description: description.trim() || null,
        ...(http ? { base_url: baseUrl.trim() || null } : {}),
        ...(provider.type === "claude_code" ? { command: command.trim() || null } : {}),
        timeout_s: numberOrNull(timeout),
        data_location: location,
        ...keyPart,
      });
      onDone();
      onClose();
    } catch (err) {
      setError(message(err));
    }
  };
  return (
    <form className="pv-form" aria-label={t("pv.editNamed", { name: provider.id })} onSubmit={submit}>
      <div className="pv-fields">
        <label className="pv-wide">
          {t("pv.description")}
          <input value={description} onChange={(e) => setDescription(e.target.value)} maxLength={500} />
        </label>
        {http ? (
          <label className="pv-wide">
            {t("pv.baseUrl")}
            <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://api.example.com/v1" />
          </label>
        ) : null}
        {provider.type === "claude_code" ? (
          <label>
            {t("pv.command")}
            <input value={command} onChange={(e) => setCommand(e.target.value)} placeholder="claude" />
          </label>
        ) : null}
        <label>
          {t("pv.timeout")}
          <input type="number" min={5} max={86400} value={timeout} onChange={(e) => setTimeoutS(e.target.value)} />
        </label>
        <label>
          {t("providers.location")}
          <select value={location} onChange={(e) => setLocation(e.target.value)}>
            {settings.data_locations.map((d) => (
              <option key={d} value={d}>
                {t(`pv.location.${d}` as MessageKey)}
              </option>
            ))}
          </select>
        </label>
      </div>
      {http || provider.api_key_ref ? <KeyField value={key} onChange={setKey} current={provider.api_key_ref} /> : null}
      <p className="muted small">{t("pv.fileOnly")}</p>
      <div className="pv-buttons">
        <button type="submit" className="btn btn-primary">
          {t("providers.save")}
        </button>
        <button type="button" className="btn btn-secondary" onClick={onClose}>
          {t("webhooks.cancel")}
        </button>
      </div>
      {error ? <ErrorBox message={error} /> : null}
    </form>
  );
}

const emptyModel: ModelIn = {
  name: "",
  capabilities: [],
  rank: 100,
  max_output_tokens: 8192,
  context_window: null,
  input_per_mtok: null,
  output_per_mtok: null,
};

export function modelIn(m: ProviderModel): ModelIn {
  return {
    name: m.name,
    capabilities: m.declared,
    rank: m.rank,
    max_output_tokens: m.max_output_tokens,
    context_window: m.context_window,
    input_per_mtok: m.pricing?.input_per_mtok ?? null,
    output_per_mtok: m.pricing?.output_per_mtok ?? null,
  };
}

function ModelFields({ value, onChange, settings, fixedName }: {
  value: ModelIn;
  onChange: (m: ModelIn) => void;
  settings: ProviderSettings;
  fixedName?: boolean;
}) {
  const { t } = useI18n();
  const num = (v: string) => numberOrNull(v);
  return (
    <>
      <div className="pv-fields">
        <label className="pv-wide">
          {t("pv.modelName")}
          <input value={value.name} onChange={(e) => onChange({ ...value, name: e.target.value })} readOnly={fixedName} required />
        </label>
        <label>
          {t("pv.rank")}
          <input type="number" min={0} value={value.rank} onChange={(e) => onChange({ ...value, rank: Number(e.target.value) })} />
        </label>
        <label>
          {t("pv.maxOutput")}
          <input type="number" min={16} value={value.max_output_tokens} onChange={(e) => onChange({ ...value, max_output_tokens: Number(e.target.value) })} />
        </label>
        <label>
          {t("pv.contextWindow")}
          <input type="number" min={1024} value={value.context_window ?? ""} onChange={(e) => onChange({ ...value, context_window: num(e.target.value) })} />
        </label>
        <label>
          {t("pv.priceIn")}
          <input type="number" min={0} step={0.01} value={value.input_per_mtok ?? ""} onChange={(e) => onChange({ ...value, input_per_mtok: num(e.target.value) })} />
        </label>
        <label>
          {t("pv.priceOut")}
          <input type="number" min={0} step={0.01} value={value.output_per_mtok ?? ""} onChange={(e) => onChange({ ...value, output_per_mtok: num(e.target.value) })} />
        </label>
      </div>
      <fieldset className="pv-caps">
        <legend>{t("pv.capabilities")}</legend>
        {settings.capabilities.map((c) => (
          <label key={c} className="inline small">
            <input
              type="checkbox"
              checked={value.capabilities.includes(c)}
              onChange={(e) =>
                onChange({
                  ...value,
                  capabilities: e.target.checked ? [...value.capabilities, c] : value.capabilities.filter((x) => x !== c),
                })
              }
            />
            {c}
          </label>
        ))}
      </fieldset>
      <p className="muted small">{t("pv.capsHelp")}</p>
    </>
  );
}

export function ModelForm({ provider, settings, model, onDone, onClose }: {
  provider: Provider;
  settings: ProviderSettings;
  model?: ProviderModel;
  onDone: () => void;
  onClose: () => void;
}) {
  const { t } = useI18n();
  const [value, setValue] = useState<ModelIn>(model ? modelIn(model) : emptyModel);
  const [error, setError] = useState<string>();
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    try {
      await api.putModel(provider.id, { ...value, name: value.name.trim() });
      onDone();
      onClose();
    } catch (err) {
      setError(message(err));
    }
  };
  return (
    <form className="pv-form" aria-label={model ? t("pv.editModelNamed", { name: model.name }) : t("pv.addModel")} onSubmit={submit}>
      <ModelFields value={value} onChange={setValue} settings={settings} fixedName={Boolean(model)} />
      <div className="pv-buttons">
        <button type="submit" className="btn btn-primary">
          {model ? t("providers.save") : t("pv.addModelButton")}
        </button>
        <button type="button" className="btn btn-secondary" onClick={onClose}>
          {t("webhooks.cancel")}
        </button>
      </div>
      {error ? <ErrorBox message={error} /> : null}
    </form>
  );
}

export function AddProvider({ settings, taken, onDone }: { settings: ProviderSettings; taken: string[]; onDone: () => void }) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [id, setId] = useState("");
  const [type, setType] = useState("openai_compat");
  const [baseUrl, setBaseUrl] = useState("");
  const [command, setCommand] = useState("claude");
  const [location, setLocation] = useState("cloud");
  const [key, setKey] = useState<KeyValue>({ mode: "none", key: "", ref: "" });
  const [model, setModel] = useState<ModelIn>({ ...emptyModel, capabilities: ["tool_use"] });
  const [error, setError] = useState<string>();
  const http = HTTP_TYPES.includes(type);
  if (!open) {
    return (
      <button type="button" className="btn btn-secondary" onClick={() => setOpen(true)}>
        {t("pv.addProvider")}
      </button>
    );
  }
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    if (taken.includes(id.trim())) {
      setError(t("webhooks.taken"));
      return;
    }
    try {
      await api.addProvider({
        id: id.trim(),
        type,
        description: "",
        data_location: location,
        base_url: http ? baseUrl.trim() || null : null,
        command: type === "claude_code" ? command.trim() || null : null,
        ...(key.mode === "none" ? {} : keyChange(key)),
        model: { ...model, name: model.name.trim() },
      });
      setOpen(false);
      setId("");
      setKey({ mode: "none", key: "", ref: "" }); // the key is not kept in the page
      onDone();
    } catch (err) {
      setError(message(err));
    }
  };
  return (
    <form className="pv-form card" aria-label={t("pv.addProvider")} onSubmit={submit}>
      <h3>{t("pv.addProvider")}</h3>
      <div className="pv-fields">
        <label>
          {t("pv.id")}
          <input value={id} onChange={(e) => setId(e.target.value)} pattern="[a-z0-9][a-z0-9_\-]{0,62}" placeholder="openrouter" required />
        </label>
        <label>
          {t("pv.type")}
          <select value={type} onChange={(e) => setType(e.target.value)}>
            {settings.types
              .filter((x) => ADDABLE.includes(x))
              .map((x) => (
                <option key={x} value={x}>
                  {t(`pv.type.${x}` as MessageKey)}
                </option>
              ))}
          </select>
        </label>
        {http ? (
          <label className="pv-wide">
            {t("pv.baseUrl")}
            <input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} placeholder="https://openrouter.ai/api/v1" />
          </label>
        ) : (
          <label>
            {t("pv.command")}
            <input value={command} onChange={(e) => setCommand(e.target.value)} />
          </label>
        )}
        <label>
          {t("providers.location")}
          <select value={location} onChange={(e) => setLocation(e.target.value)}>
            {settings.data_locations.map((d) => (
              <option key={d} value={d}>
                {t(`pv.location.${d}` as MessageKey)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="muted small">{t(`pv.typeHelp.${type}` as MessageKey)}</p>
      {http ? <KeyField value={key} onChange={setKey} current={null} /> : null}
      <h4>{t("pv.firstModel")}</h4>
      <ModelFields value={model} onChange={setModel} settings={settings} />
      <div className="pv-buttons">
        <button type="submit" className="btn btn-primary">
          {t("pv.addProviderButton")}
        </button>
        <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>
          {t("webhooks.cancel")}
        </button>
      </div>
      {error ? <ErrorBox message={error} /> : null}
    </form>
  );
}

export function RoutingCard({ settings, onChange }: { settings: ProviderSettings; onChange: (s: ProviderSettings) => void }) {
  const { t } = useI18n();
  const [strategy, setStrategy] = useState<Routing["strategy"]>(settings.routing.strategy);
  const [prefs, setPrefs] = useState(settings.routing.preferences.join(", "));
  const [verified, setVerified] = useState(settings.routing.require_verified);
  const [error, setError] = useState<string>();
  const [saved, setSaved] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(undefined);
    setSaved(false);
    try {
      const preferences = prefs.split(",").map((p) => p.trim()).filter(Boolean);
      onChange(await api.changeRouting({ strategy, preferences, require_verified: verified }));
      setSaved(true);
    } catch (err) {
      setError(message(err));
    }
  };
  return (
    <form className="pv-form" aria-label={t("pv.routing")} onSubmit={submit}>
      <div className="pv-fields">
        <label>
          {t("pv.strategy")}
          <select value={strategy} onChange={(e) => setStrategy(e.target.value as Routing["strategy"])}>
            {(["quality", "cost", "local-first"] as const).map((s) => (
              <option key={s} value={s}>
                {t(`pv.strategy.${s}` as MessageKey)}
              </option>
            ))}
          </select>
        </label>
        <label className="pv-wide">
          {t("pv.preferences")}
          <input value={prefs} onChange={(e) => setPrefs(e.target.value)} placeholder="claude, openrouter/qwen-coder" />
        </label>
        <label className="inline small pv-check">
          <input type="checkbox" checked={verified} onChange={(e) => setVerified(e.target.checked)} />
          {t("pv.requireVerified")}
        </label>
      </div>
      <p className="muted small">{t("pv.routingHelp")}</p>
      <div className="pv-buttons">
        <button type="submit" className="btn btn-primary">
          {t("providers.save")}
        </button>
        {saved ? (
          <span className="saved" role="status">
            {t("providers.saved")}
          </span>
        ) : null}
      </div>
      {error ? <ErrorBox message={error} /> : null}
    </form>
  );
}
