import { type FormEvent, useEffect, useMemo, useState } from "react";
import {
  type Event,
  checkToken,
  exchangeLoginCode,
  getToken,
  loginCodeFromHash,
  setToken,
  subscribe,
} from "./api";
import { I18nContext, type Lang, type MessageKey, initialLang, translate, useI18n } from "./i18n";
import { Approvals } from "./pages/Approvals";
import { Costs } from "./pages/Costs";
import { Knowledge } from "./pages/Knowledge";
import { Missions } from "./pages/Missions";
import { Monitoring } from "./pages/Monitoring";
import { Charts } from "./pages/Charts";
import { Overview } from "./pages/Overview";
import { Projects } from "./pages/Projects";
import { Providers } from "./pages/Providers";
import { Quality } from "./pages/Quality";
import { Runs } from "./pages/Runs";
import { Security } from "./pages/Security";
import { Settings } from "./pages/Settings";
import { TaskPage } from "./pages/Task";
import { attentionFor, showNotification } from "./notify";
import { Start } from "./pages/Start";
import { LiveContext } from "./ui";

const PAGES: { path: string; key: MessageKey }[] = [
  { path: "start", key: "nav.start" },
  { path: "overview", key: "nav.overview" },
  { path: "projects", key: "nav.projects" },
  { path: "missions", key: "nav.missions" },
  { path: "runs", key: "nav.runs" },
  { path: "quality", key: "nav.quality" },
  { path: "security", key: "nav.security" },
  { path: "costs", key: "nav.costs" },
  { path: "approvals", key: "nav.approvals" },
  { path: "knowledge", key: "nav.knowledge" },
  { path: "monitoring", key: "nav.monitoring" },
  { path: "charts", key: "nav.charts" },
  { path: "providers", key: "nav.providers" },
  { path: "settings", key: "nav.settings" },
];

function useRoute(): string[] {
  const read = () => location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const onChange = () => setRoute(read());
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

function useToken(): string | null {
  const [token, set] = useState(getToken);
  useEffect(() => {
    const onChange = () => set(getToken());
    window.addEventListener("sads-auth", onChange);
    return () => window.removeEventListener("sads-auth", onChange);
  }, []);
  return token;
}

export function App() {
  const [lang, setLangState] = useState<Lang>(initialLang);
  const i18n = useMemo(
    () => ({
      lang,
      setLang: (next: Lang) => {
        localStorage.setItem("sads.lang", next);
        setLangState(next);
      },
      t: (key: MessageKey, vars?: Record<string, string | number>) => translate(lang, key, vars),
    }),
    [lang],
  );
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  const token = useToken();
  const link = useLoginLink();
  return (
    <I18nContext.Provider value={i18n}>
      {link === "working" ? (
        <main className="login">
          <p className="card">{i18n.t("login.linkWorking")}</p>
        </main>
      ) : token ? (
        <Shell />
      ) : (
        <Login linkFailed={link === "failed"} />
      )}
    </I18nContext.Provider>
  );
}

/** Signs in with the one-time code of a `sads up` / `sads open` link, then removes the
 * code from the address bar and the history. */
function useLoginLink(): "none" | "working" | "failed" {
  const [state, setState] = useState<"none" | "working" | "failed">(() =>
    loginCodeFromHash() ? "working" : "none",
  );
  useEffect(() => {
    const code = loginCodeFromHash();
    if (!code) return;
    history.replaceState(null, "", `${location.pathname}#/overview`);
    exchangeLoginCode(code)
      .catch(() => null)
      .then((token) => {
        if (token) {
          setToken(token);
          setState("none");
        } else setState("failed");
      });
  }, []);
  return state;
}

function Login({ linkFailed = false }: { linkFailed?: boolean }) {
  const { t } = useI18n();
  const [value, setValue] = useState("");
  const [error, setError] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const token = value.trim();
    // Check before storing: a refused token must not mount the shell.
    if (await checkToken(token).catch(() => false)) setToken(token);
    else setError(true);
  };
  return (
    <main className="login">
      <form onSubmit={submit} className="card">
        <h1>{t("login.title")}</h1>
        <p className="muted">{t("login.help")}</p>
        {linkFailed ? <p className="error">{t("login.linkFailed")}</p> : null}
        <label>
          {t("login.token")}
          <input
            type="password"
            autoComplete="off"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            required
          />
        </label>
        {error ? <p className="error">{t("login.invalid")}</p> : null}
        <button type="submit" className="btn btn-primary">
          {t("login.submit")}
        </button>
      </form>
    </main>
  );
}

function Shell() {
  const { t, lang, setLang } = useI18n();
  const route = useRoute();
  const [connected, setConnected] = useState(false);
  const [recent, setRecent] = useState<Event[]>([]);
  const [unseen, setUnseen] = useState(0);
  const translate_ = useI18n().t;
  useEffect(
    () =>
      subscribe((event) => {
        setRecent((list) => [event, ...list].slice(0, 100));
        // Events replayed after a reconnect are older than "now": only notify fresh ones.
        if (Date.now() - new Date(event.ts).getTime() > 60_000) return;
        const note = attentionFor(event, translate_);
        if (note && document.visibilityState !== "visible") {
          setUnseen((n) => n + 1);
          showNotification(note);
        }
      }, setConnected),
    [translate_],
  );
  useEffect(() => {
    const seen = () => {
      if (document.visibilityState === "visible") setUnseen(0);
    };
    document.addEventListener("visibilitychange", seen);
    return () => document.removeEventListener("visibilitychange", seen);
  }, []);
  useEffect(() => {
    document.title = unseen ? `(${unseen}) SADS` : "SADS";
  }, [unseen]);
  const live = useMemo(
    () => ({ connected, lastSeq: recent[0]?.seq ?? 0, recent }),
    [connected, recent],
  );
  const [page = "overview", id] = route;
  return (
    <LiveContext.Provider value={live}>
      <div className="shell">
        <nav className="sidebar" aria-label="main">
          <div className="brand">
            <strong>{t("app.title")}</strong>
            <span className="muted">{t("app.subtitle")}</span>
          </div>
          <ul>
            {PAGES.map((p) => (
              <li key={p.path}>
                <a href={`#/${p.path}`} aria-current={page === p.path ? "page" : undefined}>
                  {t(p.key)}
                </a>
              </li>
            ))}
          </ul>
          <div className="sidebar-foot">
            <span className={connected ? "dot dot-on" : "dot"} data-testid="live-status">
              {connected ? t("common.live") : t("common.offline")}
            </span>
            <select
              aria-label={t("settings.language")}
              value={lang}
              onChange={(e) => setLang(e.target.value as Lang)}
            >
              <option value="en">English</option>
              <option value="fr">Français</option>
            </select>
          </div>
        </nav>
        <main className="content">
          {page === "start" && <Start projectId={id} />}
          {page === "overview" && <Overview />}
          {page === "projects" && <Projects />}
          {page === "missions" && <Missions selected={id} />}
          {page === "tasks" && id && <TaskPage id={id} />}
          {page === "runs" && <Runs selected={id} />}
          {page === "quality" && <Quality />}
          {page === "security" && <Security />}
          {page === "costs" && <Costs />}
          {page === "approvals" && <Approvals />}
          {page === "knowledge" && <Knowledge />}
          {page === "monitoring" && <Monitoring />}
          {page === "charts" && <Charts />}
          {page === "providers" && <Providers />}
          {page === "settings" && <Settings />}
        </main>
      </div>
    </LiveContext.Provider>
  );
}
