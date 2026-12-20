// Small hand-made SVG charts (no chart library). Colours come from CSS variables, so
// light and dark modes each use their own validated steps (styles.css).
import { type ReactNode, type RefObject, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import type { Run } from "./api";
import { type MessageKey, useI18n } from "./i18n";

export interface DayValue {
  day: string; // YYYY-MM-DD (UTC)
  value: number;
}

/** Every day from `days - 1` days ago to today (UTC), zero where nothing was spent. */
export function fillDays(points: DayValue[], days: number, today = new Date()): DayValue[] {
  const totals = new Map<string, number>();
  for (const p of points) totals.set(p.day, (totals.get(p.day) ?? 0) + p.value);
  const out: DayValue[] = [];
  for (let i = days - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate() - i));
    const day = d.toISOString().slice(0, 10);
    out.push({ day, value: totals.get(day) ?? 0 });
  }
  return out;
}

function niceMax(max: number): number {
  if (max <= 0) return 1;
  const step = 10 ** Math.floor(Math.log10(max));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * step >= max) return m * step;
  return 10 * step;
}

/** Dollars: three significant digits under $1, cents above. */
export const usd = (v: number): string =>
  v === 0 ? "$0" : `$${v < 1 ? Number(v.toPrecision(3)) : v.toFixed(2)}`;

/** The rendered width of an element, kept up to date, so charts draw in real pixels
 * and fill their card. */
export function useWidth<T extends Element>(fallback = 640): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry) setWidth(Math.max(240, Math.round(entry.contentRect.width)));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** The current time, ticking every `ms` while `active`. */
export function useNow(ms: number, active: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    setNow(Date.now());
    if (!active) return;
    const timer = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(timer);
  }, [ms, active]);
  return now;
}

const H = 190;
const LEFT = 52;
const RIGHT = 8;
const TOP = 18;
const BOTTOM = 24;

/** One series of daily values as bars: rounded at the data end, square at the baseline,
 * a 2px gap between bars, the largest value labelled, a tooltip on hover or focus. */
export function DailyBars({ points, format, label }: {
  points: DayValue[];
  format: (v: number) => string;
  label: string;
}) {
  const [hover, setHover] = useState<number>();
  const [ref, W] = useWidth<HTMLDivElement>();
  const max = niceMax(Math.max(0, ...points.map((p) => p.value)));
  const plotW = W - LEFT - RIGHT;
  const plotH = H - TOP - BOTTOM;
  const slot = plotW / Math.max(points.length, 1);
  const gap = Math.min(2, slot / 3);
  const barW = Math.max(slot - gap, 1);
  const y = (v: number) => TOP + plotH - (v / max) * plotH;
  const peak = points.reduce((best, p, i) => (p.value > (points[best]?.value ?? 0) ? i : best), 0);
  const ticks = [0, max / 2, max];
  const shown = hover !== undefined ? points[hover] : undefined;

  return (
    <div className="chart" ref={ref}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} data-testid="daily-bars">
        {ticks.map((tick) => (
          <g key={tick}>
            <line className="chart-grid" x1={LEFT} x2={W - RIGHT} y1={y(tick)} y2={y(tick)} />
            <text className="chart-axis" x={LEFT - 6} y={y(tick) + 4} textAnchor="end">
              {format(tick)}
            </text>
          </g>
        ))}
        {points.map((p, i) => {
          const x = LEFT + i * slot + gap / 2;
          const top = y(p.value);
          const h = TOP + plotH - top;
          const r = Math.min(4, barW / 2, h);
          const base = TOP + plotH;
          return (
            <g key={p.day}>
              {h > 0.5 ? (
                <path
                  className={`chart-bar${hover === i ? " chart-bar-hover" : ""}`}
                  d={`M${x},${base} V${top + r} Q${x},${top} ${x + r},${top} H${x + barW - r} Q${x + barW},${top} ${x + barW},${top + r} V${base} Z`}
                />
              ) : null}
              <rect
                className="chart-hit"
                x={LEFT + i * slot}
                y={TOP}
                width={slot}
                height={plotH}
                tabIndex={0}
                aria-label={`${p.day}: ${format(p.value)}`}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(undefined)}
                onFocus={() => setHover(i)}
                onBlur={() => setHover(undefined)}
              />
            </g>
          );
        })}
        {points[peak] && points[peak].value > 0 ? (
          <text
            className="chart-label"
            x={LEFT + peak * slot + slot / 2}
            y={y(points[peak].value) - 5}
            textAnchor="middle"
          >
            {format(points[peak].value)}
          </text>
        ) : null}
        {points.length ? (
          <>
            <text className="chart-axis" x={LEFT} y={H - 6}>
              {points[0]?.day}
            </text>
            <text className="chart-axis" x={W - RIGHT} y={H - 6} textAnchor="end">
              {points[points.length - 1]?.day}
            </text>
          </>
        ) : null}
      </svg>
      {shown ? (
        <div className="chart-tip" role="status" data-testid="chart-tip">
          <strong>{format(shown.value)}</strong> <span className="muted">{shown.day}</span>
        </div>
      ) : null}
    </div>
  );
}

export interface Meter {
  name: string;
  value: number;
  limit: number;
}

/** One row per limit: name, bar, figure. The status (warning past 80 %, reached at
 * 100 %) is written in words as well as coloured. */
export function MeterList({ meters, format, warn, reached }: {
  meters: Meter[];
  format: (v: number) => string;
  warn: string;
  reached: string;
}) {
  return (
    <ul className="meters" data-testid="budget-meters">
      {meters.map((m) => {
        const ratio = m.limit > 0 ? m.value / m.limit : 1;
        const level = ratio >= 1 ? "reached" : ratio >= 0.8 ? "warn" : "ok";
        return (
          <li key={m.name} className={`meter meter-${level}`}>
            <span className="meter-name">{m.name}</span>
            <svg className="meter-bar" viewBox="0 0 100 10" preserveAspectRatio="none" role="img"
              aria-label={`${Math.round(ratio * 100)} %`}>
              <rect className="meter-track" width={100} height={10} rx={2} />
              {ratio > 0 ? (
                <rect className="meter-fill" width={Math.max(1, Math.min(100, ratio * 100))} height={10} rx={2} />
              ) : null}
            </svg>
            <span className="meter-figure">
              {format(m.value)} / {format(m.limit)}
              {level === "reached" ? <strong> · {reached}</strong> : null}
              {level === "warn" ? <strong> · {warn}</strong> : null}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

// ---------------------------------------------------------------------------------
// Task states as one stacked bar

/** What a task state means for the person watching: the colour follows the meaning. */
export type Tone = "done" | "active" | "waiting" | "attention" | "stopped";

export function toneOf(state: string): Tone {
  if (state === "done" || state === "completed") return "done";
  if (["running", "gating", "review", "integrating", "ready"].includes(state)) return "active";
  if (["needs_human", "failed"].includes(state)) return "attention";
  if (state === "cancelled") return "stopped";
  return "waiting";
}

const TONE_ORDER: Tone[] = ["done", "active", "waiting", "attention", "stopped"];

export interface Segment {
  key: string;
  value: number;
}

/** One bar split by state, grouped by meaning (done, active, waiting, needs you), with a
 * 2px gap between segments and a legend that names every state with its count. */
export function StateBar({ segments, label, legend }: {
  segments: Segment[];
  label: string;
  legend: (s: Segment) => ReactNode;
}) {
  const [ref, width] = useWidth<HTMLDivElement>();
  const clip = useId().replace(/:/g, "");
  const shown = segments
    .filter((s) => s.value > 0)
    .sort((a, b) => TONE_ORDER.indexOf(toneOf(a.key)) - TONE_ORDER.indexOf(toneOf(b.key)) || a.key.localeCompare(b.key));
  const total = shown.reduce((sum, s) => sum + s.value, 0);
  const height = 14;
  const gaps = Math.max(shown.length - 1, 0) * 2;
  let x = 0;
  return (
    <div className="statebar" ref={ref}>
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label}>
        <defs>
          <clipPath id={clip}>
            <rect width={width} height={height} rx={4} />
          </clipPath>
        </defs>
        {total === 0 ? <rect className="meter-track" width={width} height={height} rx={4} /> : null}
        <g clipPath={`url(#${clip})`}>
          {shown.map((s) => {
            const w = ((width - gaps) * s.value) / total;
            const rect = (
              <rect key={s.key} className={`tone-${toneOf(s.key)}`} x={x} width={Math.max(w, 1)} height={height}>
                <title>{`${s.key}: ${s.value}`}</title>
              </rect>
            );
            x += w + 2;
            return rect;
          })}
        </g>
      </svg>
      <ul className="legend">
        {shown.map((s) => (
          <li key={s.key}>
            <svg width={10} height={10} aria-hidden="true">
              <rect className={`tone-${toneOf(s.key)}`} width={10} height={10} rx={2} />
            </svg>
            {legend(s)}
          </li>
        ))}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------------------------
// Agents over time

export const duration = (ms: number): string => {
  const s = Math.max(0, Math.round(ms / 1000));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min ${String(s % 60).padStart(2, "0")}`;
  return `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
};

const clock = (ms: number, withSeconds = false): string =>
  new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", ...(withSeconds ? { second: "2-digit" } : {}) });

function outcomeTone(outcome: string): string {
  if (outcome === "running") return "active";
  if (outcome === "succeeded") return "done";
  if (["failed", "timed_out", "error"].includes(outcome)) return "attention";
  return "waiting";
}

/** When a session ended: its end time, now while it runs, its start when the end was
 * never recorded (a crash, for example). */
const endOf = (r: Run, now: number): number =>
  r.ended_at ? Date.parse(r.ended_at) : r.outcome === "running" ? now : Date.parse(r.started_at);

const fit = (text: string, n: number): string =>
  n <= 1 ? "" : text.length > n ? `${text.slice(0, n - 1)}…` : text;

const ROW = 26;
const BAR = 14;
const LABEL_W = 270;
const BREAK_W = 22;

interface Piece {
  t0: number;
  t1: number;
  folded: boolean;
}

/** A time axis that folds long idle stretches into a short break, so short agent
 * sessions separated by hours stay readable. Returns the mapping and the pieces. */
export function foldedScale(spans: [number, number][], from: number, to: number, width: number) {
  const total = Math.max(to - from, 1);
  const pad = total * 0.01;
  const busy = spans
    .map(([a, b]) => [Math.max(a - pad, from), Math.min(b + pad, to)] as [number, number])
    .filter(([a, b]) => b > a)
    .sort((x, y) => x[0] - y[0]);
  const merged: [number, number][] = [];
  for (const [a, b] of busy) {
    const last = merged[merged.length - 1];
    if (last && a <= last[1]) last[1] = Math.max(last[1], b);
    else merged.push([a, b]);
  }
  const minFold = Math.max(total * 0.12, 5 * 60_000);
  const pieces: Piece[] = [];
  let cursor = from;
  for (const [a, b] of merged) {
    if (a > cursor) pieces.push({ t0: cursor, t1: a, folded: a - cursor > minFold });
    pieces.push({ t0: Math.max(a, cursor), t1: b, folded: false });
    cursor = Math.max(cursor, b);
  }
  if (cursor < to) pieces.push({ t0: cursor, t1: to, folded: to - cursor > minFold });
  if (pieces.length === 0) pieces.push({ t0: from, t1: to, folded: false });
  const folds = pieces.filter((p) => p.folded).length;
  const linear = pieces.filter((p) => !p.folded).reduce((sum, p) => sum + (p.t1 - p.t0), 0) || 1;
  const perMs = Math.max(width - folds * BREAK_W, 10) / linear;
  const starts: number[] = [];
  let px = 0;
  for (const p of pieces) {
    starts.push(px);
    px += p.folded ? BREAK_W : (p.t1 - p.t0) * perMs;
  }
  const x = (t: number): number => {
    const c = Math.min(Math.max(t, from), to);
    const i = pieces.findIndex((p) => c <= p.t1);
    const k = i < 0 ? pieces.length - 1 : i;
    const p = pieces[k] as Piece;
    const s = starts[k] ?? 0;
    const f = p.t1 > p.t0 ? (c - p.t0) / (p.t1 - p.t0) : 0;
    return s + f * (p.folded ? BREAK_W : (p.t1 - p.t0) * perMs);
  };
  return { x, pieces, perMs, starts };
}
const AXIS_H = 22;

/** Each agent session as a bar from its start to its end, or to now while it runs. The
 * chart moves every second while an agent works. Hover or focus a bar for details;
 * click it to open its task. */
const OUTCOMES = ["running", "succeeded", "failed", "timed_out", "interrupted", "cancelled"];

export function RunTimeline({ runs, from, now, titleOf, nowLine = true, maxRows = 14 }: {
  runs: Run[];
  from: number;
  now: number;
  titleOf: (run: Run) => string;
  nowLine?: boolean;
  maxRows?: number;
}) {
  const { t } = useI18n();
  const labels = {
    now: t("timeline.now"),
    empty: t("timeline.empty"),
    idle: t("timeline.idle"),
    outcome: (o: string) => (OUTCOMES.includes(o) ? t(`outcome.${o}` as MessageKey) : o),
    legend: {
      title: t("timeline.title"),
      active: t("timeline.running"),
      done: t("timeline.succeeded"),
      attention: t("timeline.failed"),
      waiting: t("timeline.other"),
    } as Record<string, string>,
  };
  const [ref, width] = useWidth<HTMLDivElement>(800);
  const [hover, setHover] = useState<string>();
  const rows = runs
    .filter((r) => endOf(r, now) >= from)
    .sort((a, b) => Date.parse(a.started_at) - Date.parse(b.started_at))
    .slice(-maxRows);
  const plotW = Math.max(width - LABEL_W - 14, 80);
  const scale = foldedScale(
    rows.map((r) => [Date.parse(r.started_at), endOf(r, now)]),
    from,
    now,
    plotW,
  );
  const x = (t: number) => LABEL_W + scale.x(t);
  const height = rows.length * ROW + AXIS_H + 6;
  // ticks about every 90 px of linear time, never inside a fold
  const stepMs = 90 / scale.perMs;
  const step = [60_000, 120_000, 300_000, 600_000, 900_000, 1_800_000, 3_600_000, 7_200_000, 21_600_000]
    .find((s) => s >= stepMs) ?? 43_200_000;
  const ticks: number[] = [];
  let lastX = -Infinity;
  for (const p of scale.pieces) {
    if (p.folded) continue;
    for (let tick = Math.ceil(p.t0 / step) * step; tick <= p.t1; tick += step) {
      const px = x(tick);
      if (px - lastX >= 56 && px < x(now) - 50) {
        ticks.push(tick);
        lastX = px;
      }
    }
  }
  const folds = scale.pieces.map((p, i) => ({ p, at: LABEL_W + (scale.starts[i] ?? 0) })).filter((f) => f.p.folded);
  const shownIndex = rows.findIndex((r) => r.id === hover);
  const shown = rows[shownIndex];
  // Place the tooltip under the hovered bar. Set through the CSSOM: the dashboard's CSP
  // forbids inline style attributes.
  const tip = useRef<HTMLDivElement>(null);
  const anchor = shown ? x(Date.parse(shown.started_at)) : 0;
  useLayoutEffect(() => {
    const el = tip.current;
    if (!el || shownIndex < 0) return;
    const below = (shownIndex + 1) * ROW + 2;
    const fitsBelow = below + el.offsetHeight < rows.length * ROW;
    el.style.top = `${fitsBelow ? below : Math.max(shownIndex * ROW - el.offsetHeight - 2, 0)}px`;
    el.style.left = `${Math.min(Math.max(anchor, LABEL_W), Math.max(width - el.offsetWidth, 0))}px`;
  }, [shownIndex, anchor, width, rows.length]);

  return (
    <div className="timeline" ref={ref}>
      {rows.length === 0 ? (
        <p className="muted">{labels.empty}</p>
      ) : (
        <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img"
          aria-label={labels.legend.title} data-testid="run-timeline">
          {ticks.map((t) => (
            <g key={t}>
              <line className="chart-grid" x1={x(t)} x2={x(t)} y1={0} y2={height - AXIS_H} />
              <text className="chart-axis" x={x(t)} y={height - 6} textAnchor="middle">{clock(t)}</text>
            </g>
          ))}
          {folds.map((f) => (
            <g key={f.p.t0} className="tl-fold">
              <title>{`${clock(f.p.t0)} – ${clock(f.p.t1)}: ${labels.idle}`}</title>
              <rect x={f.at + 3} y={0} width={BREAK_W - 6} height={height - AXIS_H} rx={3} />
              <text className="chart-axis" x={f.at + BREAK_W / 2} y={height - 6} textAnchor="middle">≈</text>
            </g>
          ))}
          {nowLine ? (
            <>
              <line className="tl-now" x1={x(now)} x2={x(now)} y1={0} y2={height - AXIS_H} />
              <text className="chart-axis tl-now-label" x={x(now)} y={height - 6} textAnchor="end">{labels.now}</text>
            </>
          ) : null}
          {rows.map((r, i) => {
            const start = Date.parse(r.started_at);
            const end = endOf(r, now);
            const x1 = x(start);
            const w = Math.max(x(end) - x1, 4);
            const y = i * ROW + (ROW - BAR) / 2;
            const tone = outcomeTone(r.outcome);
            const href = r.task_id ? `#/tasks/${r.task_id}` : `#/runs/${r.id}`;
            const title = titleOf(r);
            return (
              <a key={r.id} href={href} className="tl-row"
                onMouseEnter={() => setHover(r.id)} onMouseLeave={() => setHover(undefined)}
                onFocus={() => setHover(r.id)} onBlur={() => setHover(undefined)}
                aria-label={`${r.role} · ${title} · ${labels.outcome(r.outcome)} · ${duration(end - start)}`}>
                <rect className="tl-hit" x={0} y={i * ROW} width={width} height={ROW} />
                <text className="tl-label" x={0} y={i * ROW + ROW / 2 + 4}>
                  <tspan className="tl-role">{r.role}</tspan>
                  <tspan dx={6}>{fit(title, 40 - r.role.length)}</tspan>
                </text>
                <rect className={`tl-bar tone-${tone}${hover === r.id ? " tl-bar-hover" : ""}`}
                  x={x1} y={y} width={w} height={BAR} rx={4} />
                {r.outcome === "running" ? (
                  <circle className="tl-pulse" cx={x1 + w} cy={y + BAR / 2} r={4} />
                ) : null}
              </a>
            );
          })}
        </svg>
      )}
      {shown ? (
        <div className="chart-tip tl-tip" role="status" data-testid="timeline-tip" ref={tip}>
          <strong>{shown.role}</strong> · {titleOf(shown)}
          <br />
          <span className="muted">
            {shown.provider_id}/{shown.model} · {clock(Date.parse(shown.started_at), true)} ·{" "}
            {duration(endOf(shown, now) - Date.parse(shown.started_at))} ·{" "}
            {labels.outcome(shown.outcome)}
            {shown.cost_estimate ? ` · ${usd(shown.cost_estimate)}` : ""}
          </span>
        </div>
      ) : null}
      {rows.length ? (
        <ul className="legend">
          {["active", "done", "attention", "waiting"].map((tone) => (
            <li key={tone}>
              <svg width={10} height={10} aria-hidden="true">
                <rect className={`tone-${tone}`} width={10} height={10} rx={2} />
              </svg>
              {labels.legend[tone]}
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
