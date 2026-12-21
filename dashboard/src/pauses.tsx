// A provider SADS stopped using for a while (no credit, usage limit, outage...): what
// happened, until when, what to do, and a button to try again now.
import { api, type Provider } from "./api";
import { useI18n } from "./i18n";
import { Action } from "./ui";

export function PauseNotice({ provider, onResumed }: { provider: Provider; onResumed: () => void }) {
  const { t } = useI18n();
  const pause = provider.paused;
  if (!pause) return null;
  const until = new Date(pause.until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return (
    <div className="notice pause" data-testid={`paused-${provider.id}`}>
      <p>
        <strong>{t(`pause.${pause.reason}`, { provider: provider.id })}</strong>{" "}
        {t("pause.waiting", { until })}
      </p>
      <p className="muted">{t(pause.reason === "credit" ? "pause.creditHelp" : "pause.help")}</p>
      {pause.detail ? <p className="muted small">{pause.detail}</p> : null}
      <Action kind="primary" label={t("pause.resume")} run={() => api.resumeProvider(provider.id)} onDone={onResumed} />
    </div>
  );
}

/** Every paused provider, for the top of the overview. Nothing when all is well. */
export function PausedProviders({ providers, onResumed }: { providers: Provider[]; onResumed: () => void }) {
  const paused = providers.filter((p) => p.paused);
  if (!paused.length) return null;
  return (
    <div className="stack" data-testid="paused-providers">
      {paused.map((p) => (
        <PauseNotice key={p.id} provider={p} onResumed={onResumed} />
      ))}
    </div>
  );
}
