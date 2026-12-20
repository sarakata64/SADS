import { useEffect } from "react";
import { type Json, type Run, api } from "../api";
import { useI18n } from "../i18n";
import { Badge, Loading, Pre, Section, useData, when } from "../ui";

export function Runs({ selected }: { selected?: string }) {
  const { t } = useI18n();
  const runs = useData(() => api.runs({ limit: 200 }), []);
  return (
    <div className="split">
      <Section title={t("nav.runs")}>
        <Loading data={runs.data} error={runs.error}>
          {(rows) => (
            <ul className="list narrow" data-testid="run-list">
              {rows.map((r) => (
                <li key={r.id} className={r.id === selected ? "selected" : undefined}>
                  <a href={`#/runs/${r.id}`}>
                    <Badge value={r.outcome} /> {r.purpose} · {r.role}
                    <br />
                    <span className="muted">
                      {r.provider_id}/{r.model} · {when(r.started_at)}
                    </span>
                  </a>
                </li>
              ))}
            </ul>
          )}
        </Loading>
      </Section>
      <div className="grow">{selected ? <RunView id={selected} /> : null}</div>
    </div>
  );
}

export function RunView({ id }: { id: string }) {
  const { t } = useI18n();
  const run = useData(() => api.run(id), [id]);
  const transcript = useData(() => api.transcript(id), [id]);
  const active = run.data?.outcome === "running";
  const { reload: reloadRun } = run;
  const { reload: reloadTranscript } = transcript;
  useEffect(() => {
    // Agent activity is written to the transcript, not the event table: poll it.
    if (!active) return;
    const timer = setInterval(() => {
      reloadRun();
      reloadTranscript();
    }, 2000);
    return () => clearInterval(timer);
  }, [active, reloadRun, reloadTranscript]);

  return (
    <div className="stack">
      <Loading data={run.data} error={run.error}>
        {(r) => <RunFacts r={r} />}
      </Loading>
      <Section title={t("runs.transcript")}>
        {active ? <p className="muted">{t("runs.autoRefresh")}</p> : null}
        <Loading data={transcript.data} error={transcript.error}>
          {(tr) => (
            <>
              {tr.truncated ? <p className="muted">{t("runs.truncated")}</p> : null}
              <ol className="transcript" data-testid="transcript">
                {tr.entries.map((entry, i) => (
                  <li key={i}>{describe(entry)}</li>
                ))}
              </ol>
            </>
          )}
        </Loading>
      </Section>
    </div>
  );
}

function RunFacts({ r }: { r: Run }) {
  const { t } = useI18n();
  return (
    <Section title={`${r.purpose} · ${r.role}`}>
      <dl className="facts">
        <dt>{t("runs.outcome")}</dt>
        <dd>
          <Badge value={r.outcome} />
        </dd>
        <dt>{t("runs.provider")}</dt>
        <dd>
          {r.provider_id}/{r.model} ({r.runtime})
        </dd>
        <dt>{t("runs.tokens")}</dt>
        <dd>
          {r.tokens_in} / {r.tokens_out}
        </dd>
        <dt>{t("runs.cost")}</dt>
        <dd>
          {r.cost_estimate.toFixed(4)} {r.cost_is_estimate ? `(${t("runs.estimate")})` : ""}
        </dd>
        {r.task_id ? (
          <>
            <dt>task</dt>
            <dd>
              <a href={`#/tasks/${r.task_id}`}>{r.task_id.slice(0, 12)}</a>
            </dd>
          </>
        ) : null}
      </dl>
      {r.summary ? <Pre text={r.summary} /> : null}
      {r.error ? <Pre text={r.error} label="run-error" /> : null}
      {r.denials.length ? (
        <>
          <h3>{t("runs.denials")}</h3>
          <ul className="plain">
            {r.denials.map((d, i) => (
              <li key={i}>
                <code>{d}</code>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </Section>
  );
}

/** One line per transcript entry, whatever the runtime's format. */
function describe(entry: Json): string {
  const type = String(entry.type ?? "?");
  const pick = (...keys: string[]) => {
    for (const key of keys) {
      const value = entry[key];
      if (typeof value === "string" && value) return value;
    }
    return "";
  };
  const text = pick("text", "summary", "output", "content", "result") || JSON.stringify(entry);
  const name = pick("name", "tool");
  return `[${type}${name ? ` ${name}` : ""}] ${text.length > 600 ? `${text.slice(0, 600)}…` : text}`;
}
