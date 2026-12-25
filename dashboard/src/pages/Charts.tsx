// Charts: SADS's activity over a chosen period, in the manner of Grafana. A time range
// (presets, or dates), auto-refresh, grouping and a project filter in one row; figures
// for the period; panels sharing a crosshair, drag to zoom, double-click to zoom out.
import { useEffect, useMemo, useState } from "react";
import { api, type SeriesGroup, type SeriesSet } from "../api";
import { usd } from "../charts";
import { type MessageKey, useI18n } from "../i18n";
import { CountUp, Sparkline } from "../motion";
import { type Frame, TimePanel, timeLabel } from "../timeseries";
import { ErrorBox, useData } from "../ui";

const PRESETS: { id: string; ms: number }[] = [
  { id: "1h", ms: 3_600_000 },
  { id: "6h", ms: 6 * 3_600_000 },
  { id: "24h", ms: 24 * 3_600_000 },
  { id: "7d", ms: 7 * 86_400_000 },
  { id: "30d", ms: 30 * 86_400_000 },
];
const REFRESH = [0, 10, 30, 60];
const GROUPS: SeriesGroup[] = ["outcome", "role", "provider", "model", "project"];
const KEY = "sads.charts";
// Series keys with a translated name; any other key (a role, a model...) is shown as is.
const NAMED = new Set([
  "succeeded", "failed", "timed_out", "interrupted", "cancelled", "running", "passed", "skipped",
  "done", "needs_human", "in", "out", "avg", "p95", "agents", "other",
]);

interface Range {
  preset: string | null; // relative to now while set
  from: number;
  to: number;
}

interface Saved {
  preset: string;
  refresh: number;
  group: SeriesGroup;
  project: string;
}

function load(): Saved {
  try {
    const raw = JSON.parse(sessionStorage.getItem(KEY) ?? "{}") as Partial<Saved>;
    return {
      preset: PRESETS.some((p) => p.id === raw.preset) ? (raw.preset as string) : "24h",
      refresh: REFRESH.includes(raw.refresh ?? -1) ? (raw.refresh as number) : 30,
      group: GROUPS.includes(raw.group as SeriesGroup) ? (raw.group as SeriesGroup) : "outcome",
      project: typeof raw.project === "string" ? raw.project : "",
    };
  } catch {
    return { preset: "24h", refresh: 30, group: "outcome", project: "" };
  }
}

// The page's settings also live in its address (#/charts?range=7d&group=role...), so a
// view can be bookmarked or sent to someone; the address wins over the tab's memory.
interface FromUrl {
  range?: Range;
  refresh?: number;
  group?: SeriesGroup;
  project?: string;
}

function readUrl(hash = location.hash): FromUrl {
  const q = new URLSearchParams(hash.split("?")[1] ?? "");
  const out: FromUrl = {};
  const preset = q.get("range");
  const from = Date.parse(q.get("from") ?? "");
  const to = Date.parse(q.get("to") ?? "");
  if (preset && PRESETS.some((p) => p.id === preset)) out.range = presetRange(preset);
  else if (Number.isFinite(from) && Number.isFinite(to) && from < to) out.range = { preset: null, from, to };
  const refresh = Number(q.get("refresh"));
  if (q.has("refresh") && REFRESH.includes(refresh)) out.refresh = refresh;
  const group = q.get("group") as SeriesGroup | null;
  if (group && GROUPS.includes(group)) out.group = group;
  const project = q.get("project");
  if (project !== null) out.project = project;
  return out;
}

function urlFor(range: Range, refresh: number, group: SeriesGroup, project: string): string {
  const q = new URLSearchParams();
  if (range.preset) q.set("range", range.preset);
  else {
    q.set("from", new Date(range.from).toISOString());
    q.set("to", new Date(range.to).toISOString());
  }
  q.set("group", group);
  if (project) q.set("project", project);
  q.set("refresh", String(refresh));
  return `#/charts?${q.toString()}`;
}

function presetRange(id: string, now = Date.now()): Range {
  const ms = PRESETS.find((p) => p.id === id)?.ms ?? 86_400_000;
  return { preset: id, from: now - ms, to: now };
}

const toInput = (ms: number) => {
  const d = new Date(ms - new Date(ms).getTimezoneOffset() * 60_000);
  return d.toISOString().slice(0, 16);
};

const compact = (v: number): string =>
  v >= 1e9 ? `${(v / 1e9).toFixed(1)}G` : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${(v / 1e3).toFixed(1)}k` : String(Math.round(v * 100) / 100);
const trim = (v: number) => String(Math.round(v * 10) / 10);
const seconds = (v: number): string => (v >= 3600 ? `${trim(v / 3600)} h` : v >= 60 ? `${trim(v / 60)} min` : `${Math.round(v)} s`);
const count = (v: number): string => (Number.isInteger(v) ? String(v) : v.toFixed(1));

export function Charts() {
  const { t, lang } = useI18n();
  const saved = useMemo(load, []);
  const url = useMemo(() => readUrl(), []);
  const [range, setRange] = useState<Range>(() => url.range ?? presetRange(saved.preset));
  const [history, setHistory] = useState<Range[]>([]);
  const [refresh, setRefresh] = useState(url.refresh ?? saved.refresh);
  const [group, setGroup] = useState<SeriesGroup>(url.group ?? saved.group);
  const [project, setProject] = useState(url.project ?? saved.project);
  const [copied, setCopied] = useState(false);
  const [hover, setHover] = useState<number | null>(null);
  const [tick, setTick] = useState(0);
  const projects = useData(() => api.projects(), [], false);

  useEffect(() => {
    sessionStorage.setItem(KEY, JSON.stringify({ preset: range.preset ?? saved.preset, refresh, group, project }));
  }, [range.preset, refresh, group, project, saved.preset]);

  // Keep the address in step, without a new history entry for every zoom.
  useEffect(() => {
    if (!location.hash.startsWith("#/charts")) return;
    const next = urlFor(range, refresh, group, project);
    if (location.hash !== next) window.history.replaceState(window.history.state, "", next);
    setCopied(false);
  }, [range, refresh, group, project]);

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      setCopied(true);
    } catch {
      window.prompt(t("charts.copyLink"), location.href); // no clipboard (plain http, old browser)
    }
  };

  // Auto-refresh: a relative range moves with the clock; a zoomed one stays where it is.
  useEffect(() => {
    if (!refresh) return;
    const timer = window.setInterval(() => {
      setRange((r) => (r.preset ? presetRange(r.preset) : r));
      setTick((n) => n + 1);
    }, refresh * 1000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const data = useData(
    () =>
      api.series({
        from: new Date(range.from).toISOString(),
        to: new Date(range.to).toISOString(),
        group,
        project: project || undefined,
      }),
    [range.from, range.to, group, project, tick],
    false,
  );

  const animKey = `${range.preset ?? `${range.from}-${range.to}`}|${group}|${project}`;
  const zoom = (from: number, to: number) => {
    if (from < 0) {
      // double-click: twice as wide, around the same middle (never past now)
      const mid = (range.from + range.to) / 2;
      const half = range.to - range.from;
      const end = Math.min(Date.now(), mid + half);
      setHistory((h) => [...h, range]);
      setRange({ preset: null, from: end - 2 * half, to: end });
      return;
    }
    setHistory((h) => [...h, range]);
    setRange({ preset: null, from, to });
  };
  const back = () => {
    const prev = history[history.length - 1];
    if (!prev) return;
    setHistory((h) => h.slice(0, -1));
    setRange(prev.preset ? presetRange(prev.preset) : prev);
  };
  const choose = (id: string) => {
    setHistory([]);
    setRange(presetRange(id));
  };

  return (
    <div className="stack charts" data-testid="charts">
      <div className="ts-toolbar" role="toolbar" aria-label={t("charts.toolbar")}>
        <div className="ts-presets" role="group" aria-label={t("charts.range")}>
          {PRESETS.map((p) => (
            <button
              key={p.id}
              type="button"
              className={`btn btn-secondary${range.preset === p.id ? " ts-on" : ""}`}
              aria-pressed={range.preset === p.id}
              onClick={() => choose(p.id)}
            >
              {t(`charts.preset.${p.id}` as MessageKey)}
            </button>
          ))}
        </div>
        <label className="inline small">
          {t("charts.from")}
          <input
            type="datetime-local"
            value={toInput(range.from)}
            onChange={(e) => {
              const v = new Date(e.target.value).getTime();
              if (v < range.to) zoom(v, range.to);
            }}
          />
        </label>
        <label className="inline small">
          {t("charts.to")}
          <input
            type="datetime-local"
            value={toInput(range.to)}
            onChange={(e) => {
              const v = new Date(e.target.value).getTime();
              if (v > range.from) zoom(range.from, v);
            }}
          />
        </label>
        <button type="button" className="btn btn-secondary" onClick={back} disabled={!history.length}>
          {t("charts.back")}
        </button>
        <button type="button" className="btn btn-secondary" onClick={() => zoom(-1, -1)}>
          {t("charts.zoomOut")}
        </button>
        <label className="inline small">
          {t("charts.groupBy")}
          <select value={group} onChange={(e) => setGroup(e.target.value as SeriesGroup)}>
            {GROUPS.map((g) => (
              <option key={g} value={g}>
                {t(`charts.group.${g}` as MessageKey)}
              </option>
            ))}
          </select>
        </label>
        <label className="inline small">
          {t("charts.project")}
          <select value={project} onChange={(e) => setProject(e.target.value)}>
            <option value="">{t("charts.allProjects")}</option>
            {(projects.data ?? []).map((p) => (
              <option key={p.id} value={p.name}>
                {p.name}
              </option>
            ))}
          </select>
        </label>
        <label className="inline small">
          {t("charts.refresh")}
          <select value={refresh} onChange={(e) => setRefresh(Number(e.target.value))}>
            {REFRESH.map((r) => (
              <option key={r} value={r}>
                {r ? t("charts.every", { n: r }) : t("charts.off")}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className="btn btn-secondary" onClick={() => void copyLink()} data-testid="charts-copy">
          {copied ? t("charts.copied") : t("charts.copyLink")}
        </button>
      </div>
      <p className="muted small" data-testid="charts-range">
        {timeLabel(range.from, 60, lang, true)} → {timeLabel(range.to, 60, lang, true)}
        {data.data ? ` · ${t("charts.bucket", { size: seconds(data.data.step) })}` : ""} · {t("charts.howTo")}
      </p>
      {data.error ? <ErrorBox message={data.error} /> : null}
      {data.data ? <Board s={data.data} hover={hover} setHover={setHover} zoom={zoom} animKey={animKey} /> : <p className="muted">{t("common.loading")}</p>}
    </div>
  );
}

function Board({ s, hover, setHover, zoom, animKey }: {
  s: SeriesSet;
  hover: number | null;
  setHover: (i: number | null) => void;
  zoom: (from: number, to: number) => void;
  animKey: string;
}) {
  const { t } = useI18n();
  const frame: Frame = useMemo(() => ({ buckets: s.buckets.map((b) => Date.parse(b)), step: s.step }), [s]);
  const total = (key: keyof SeriesSet["panels"]) =>
    frame.buckets.map((_, i) => s.panels[key].reduce((sum, x) => sum + (x.values[i] ?? 0), 0));
  const rate = s.totals.gates_passed + s.totals.gates_failed;
  const name = (k: string) => (NAMED.has(k) ? t(`charts.key.${k}` as MessageKey) : k);
  const common = { frame, hover, setHover, onZoom: zoom, animKey, nameOf: name };
  const outcome = s.group === "outcome";
  return (
    <>
      <div className="ts-stats">
        <Stat label={t("charts.stat.runs")} value={s.totals.runs} spark={total("runs")} testId="stat-runs" />
        <Stat label={t("charts.stat.peak")} value={s.totals.peak_agents} spark={s.panels.active[0]?.values.map((v) => v ?? 0) ?? []} testId="stat-peak" />
        <Stat label={t("charts.stat.cost")} value={s.totals.cost} format={usd} spark={total("cost")} testId="stat-cost" />
        <Stat label={t("charts.stat.tokens")} value={s.totals.tokens} format={compact} spark={total("tokens")} testId="stat-tokens" />
        <Stat
          label={t("charts.stat.gates")}
          value={rate ? (100 * s.totals.gates_passed) / rate : 0}
          format={(v) => (rate ? `${Math.round(v)} %` : "–")}
          spark={total("gates")}
          testId="stat-gates"
        />
        <Stat
          label={t("charts.stat.tasks")}
          value={s.totals.tasks_done}
          format={(v) => `${Math.round(v)} / ${s.totals.tasks_failed}`}
          spark={total("tasks")}
          testId="stat-tasks"
        />
      </div>
      <div className="ts-grid">
        <TimePanel {...common} title={t("charts.panel.runs", { group: t(`charts.group.${s.group}` as MessageKey).toLowerCase() })} series={s.panels.runs} kind="bars" space={s.group} statusLike={outcome} format={count} integer testId="panel-runs" />
        <TimePanel {...common} title={t("charts.panel.active")} help={t("charts.panel.activeHelp")} series={s.panels.active} kind="line" space="active" format={count} legendValue="max" integer testId="panel-active" />
        <TimePanel {...common} title={t("charts.panel.duration")} help={t("charts.panel.durationHelp")} series={s.panels.duration} kind="line" space="duration" format={seconds} legendValue="mean" duration testId="panel-duration" />
        <TimePanel {...common} title={t("charts.panel.cost", { group: t(`charts.group.${outcome ? "provider" : s.group}` as MessageKey).toLowerCase() })} series={s.panels.cost} kind="bars" space={outcome ? "provider" : s.group} format={usd} testId="panel-cost" />
        <TimePanel {...common} title={t("charts.panel.tokens")} series={s.panels.tokens} kind="line" space="tokens" format={compact} testId="panel-tokens" />
        <TimePanel {...common} title={t("charts.panel.gates")} series={s.panels.gates} kind="bars" space="gates" statusLike format={count} integer testId="panel-gates" />
        <TimePanel {...common} title={t("charts.panel.tasks")} series={s.panels.tasks} kind="bars" space="tasks" statusLike format={count} integer testId="panel-tasks" />
      </div>
    </>
  );
}

function Stat({ label, value, format, spark, testId }: {
  label: string;
  value: number;
  format?: (v: number) => string;
  spark: number[];
  testId: string;
}) {
  return (
    <div className="card ts-stat" data-testid={testId}>
      <div className="muted small">{label}</div>
      <div className="ts-stat-value">
        <CountUp value={value} format={format} />
      </div>
      <Sparkline values={spark} label={label} />
    </div>
  );
}
