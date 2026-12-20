import { type ReactNode, createContext, useCallback, useContext, useEffect, useState } from "react";
import type { Event } from "./api";
import { useI18n } from "./i18n";

/** Loads data, reloads on demand and whenever a live event arrives (when `live`). */
export function useData<T>(
  load: () => Promise<T>,
  deps: unknown[],
  live = true,
): { data: T | undefined; error: string | undefined; reload: () => void } {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const [tick, setTick] = useState(0);
  const { lastSeq } = useLive();
  const reload = useCallback(() => setTick((n) => n + 1), []);
  useEffect(() => {
    let cancelled = false;
    load().then(
      (value) => {
        if (!cancelled) {
          setData(value);
          setError(undefined);
        }
      },
      (err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [...deps, tick, live ? lastSeq : 0]);
  return { data, error, reload };
}

export interface Live {
  connected: boolean;
  lastSeq: number;
  recent: Event[];
}

export const LiveContext = createContext<Live>({ connected: false, lastSeq: 0, recent: [] });
export const useLive = (): Live => useContext(LiveContext);

export function Badge({ value }: { value: string }) {
  return <span className={`badge badge-${value.replace(/[^a-z_]/gi, "")}`}>{value}</span>;
}

export function Section({ title, children, actions }: {
  title: string;
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <section className="card">
      <header className="card-head">
        <h2>{title}</h2>
        {actions ? <div className="actions">{actions}</div> : null}
      </header>
      {children}
    </section>
  );
}

export function Loading<T>({ data, error, children }: {
  data: T | undefined;
  error: string | undefined;
  children: (data: T) => ReactNode;
}) {
  const { t } = useI18n();
  if (error) return <ErrorBox message={error} />;
  if (data === undefined) return <p className="muted">{t("common.loading")}</p>;
  if (Array.isArray(data) && data.length === 0) return <p className="muted">{t("common.empty")}</p>;
  return <>{children(data)}</>;
}

export function ErrorBox({ message }: { message: string }) {
  const { t } = useI18n();
  return (
    <div className="error" role="alert">
      <strong>{t("common.error")}:</strong> {message}
    </div>
  );
}

export function Pre({ text, label }: { text: string; label?: string }) {
  return (
    <pre className="pre" aria-label={label}>
      {text}
    </pre>
  );
}

export const short = (sha: string | null | undefined): string => (sha ? sha.slice(0, 12) : "—");

export const when = (iso: string | null | undefined): string =>
  iso ? new Date(iso).toLocaleString() : "—";

/** A button that runs an async action, shows its error, and disables itself meanwhile. */
export function Action({ label, run, confirm, kind = "secondary", onDone }: {
  label: string;
  run: () => Promise<unknown>;
  confirm?: string;
  kind?: "primary" | "secondary" | "danger";
  onDone?: (result: unknown) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const click = async () => {
    if (confirm && !window.confirm(confirm)) return;
    setBusy(true);
    setError(undefined);
    try {
      const result = await run();
      onDone?.(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <span className="action">
      <button type="button" className={`btn btn-${kind}`} disabled={busy} onClick={click}>
        {label}
      </button>
      {error ? <ErrorBox message={error} /> : null}
    </span>
  );
}
