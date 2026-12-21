// Time-series panels for the Charts page, in the manner of Grafana: lines or stacked
// bars over shared time buckets, a crosshair shared by every panel, drag to zoom on the
// time axis, a legend that isolates a series, and a table view of the same numbers.
// Hand-made SVG; colours come from CSS classes (the dashboard's CSP forbids inline styles).
import { type PointerEvent, type ReactElement, useMemo, useRef, useState } from "react";
import type { Series } from "./api";
import { useWidth } from "./charts";
import { useI18n } from "./i18n";

export interface Frame {
  buckets: number[]; // bucket starts, ms since epoch
  step: number; // seconds
}

// Status-like keys keep the status colours, with their name always shown beside them.
const STATUS: Record<string, string> = {
  succeeded: "ok",
  passed: "ok",
  done: "ok",
  failed: "bad",
  timed_out: "bad",
  interrupted: "warn",
  needs_human: "warn",
  skipped: "warn",
  cancelled: "muted",
  running: "1",
  other: "muted",
};
// Categorical slots are handed out in a fixed order, per kind of series, and kept for the
// whole session: a series keeps its colour when a filter or the time range changes.
const slots = new Map<string, Map<string, number>>();

export function tone(space: string, key: string, statusLike = false): string {
  if (statusLike && STATUS[key]) return STATUS[key];
  if (key === "other") return "muted";
  let taken = slots.get(space);
  if (!taken) {
    taken = new Map();
    slots.set(space, taken);
  }
  let slot = taken.get(key);
  if (slot === undefined) {
    slot = Math.min(taken.size + 1, 8); // the API sends at most 7 series plus "other"
    taken.set(key, slot);
  }
  return String(slot);
}

/** A round tick step so that four steps cover ``max``; whole numbers for counts. */
const DURATION_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14_400];

function tickStep(max: number, integer: boolean, duration = false): number {
  if (!(max > 0)) return integer ? 1 : 0.25;
  const raw = max / 4;
  if (duration) return DURATION_STEPS.find((s) => s >= raw) ?? Math.ceil(raw / 3600) * 3600;
  const mag = 10 ** Math.floor(Math.log10(raw));
  let step = 10 * mag;
  for (const m of [1, 2, 2.5, 5, 10]) {
    if (m * mag >= raw) {
      step = m * mag;
      break;
    }
  }
  return integer ? Math.max(1, Math.ceil(step)) : step;
}

export function timeLabel(ms: number, step: number, lang: string, long = false): string {
  const d = new Date(ms);
  if (step >= 86_400) return d.toLocaleDateString(lang, { day: "2-digit", month: "short" });
  const time = d.toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" });
  return long ? `${d.toLocaleDateString(lang, { day: "2-digit", month: "short" })} ${time}` : time;
}

const H = 200;
const LEFT = 52;
const RIGHT = 10;
const TOP = 12;
const BOTTOM = 24;

export function TimePanel({
  title,
  help,
  frame,
  series,
  kind,
  space,
  statusLike = false,
  format,
  nameOf = (k) => k,
  legendValue = "sum",
  integer = false,
  duration = false,
  hover,
  setHover,
  onZoom,
  animKey,
  testId,
}: {
  title: string;
  help?: string;
  frame: Frame;
  series: Series[];
  kind: "line" | "bars";
  space: string;
  statusLike?: boolean;
  format: (v: number) => string;
  nameOf?: (key: string) => string;
  legendValue?: "sum" | "max" | "mean";
  integer?: boolean;
  duration?: boolean;
  hover: number | null;
  setHover: (i: number | null) => void;
  onZoom: (from: number, to: number) => void;
  animKey: string;
  testId: string;
}) {
  const { t, lang } = useI18n();
  const [ref, W] = useWidth<HTMLDivElement>();
  const [only, setOnly] = useState<string | null>(null);
  const [table, setTable] = useState(false);
  const [inside, setInside] = useState(false);
  const [drag, setDrag] = useState<{ a: number; b: number } | null>(null);
  const svgRef = useRef<SVGSVGElement>(null);
  const n = frame.buckets.length;
  const shown = series.filter((s) => only === null || s.key === only);
  const plotW = W - LEFT - RIGHT;
  const plotH = H - TOP - BOTTOM;
  const slot = plotW / Math.max(n, 1);

  const max = useMemo(() => {
    let m = 0;
    for (let i = 0; i < n; i++) {
      if (kind === "bars") m = Math.max(m, shown.reduce((sum, s) => sum + (s.values[i] ?? 0), 0));
      else for (const s of shown) m = Math.max(m, s.values[i] ?? 0);
    }
    return tickStep(m, integer, duration) * 4;
  }, [shown, n, kind, integer, duration]);
  const y = (v: number) => TOP + plotH - (v / max) * plotH;
  const xMid = (i: number) => LEFT + i * slot + slot / 2;
  const empty = !series.some((s) => s.values.some((v) => (v ?? 0) > 0));

  const summary = (s: Series): number => {
    const vals = s.values.filter((v): v is number => v !== null);
    if (!vals.length) return 0;
    if (legendValue === "max") return Math.max(...vals);
    if (legendValue === "mean") return vals.reduce((a, b) => a + b, 0) / vals.length;
    return vals.reduce((a, b) => a + b, 0);
  };

  const indexAt = (e: PointerEvent<SVGRectElement>): number => {
    const box = svgRef.current?.getBoundingClientRect();
    const x = box ? e.clientX - box.left : 0;
    return Math.max(0, Math.min(n - 1, Math.floor((x - LEFT) / slot)));
  };

  const ticks = [0, max / 4, max / 2, (3 * max) / 4, max];
  const longAxis = frame.step < 86_400 && n * frame.step > 86_400; // several days, by the hour
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor(plotW / (longAxis ? 120 : 84)))));
  const isolate = (key: string) => setOnly((cur) => (cur === key ? null : key));

  // The tooltip, drawn in SVG next to the crosshair of the panel under the pointer.
  let tip: ReactElement | null = null;
  if (hover !== null && inside && !drag && hover < n) {
    const rows = shown
      .map((s) => ({ s, v: s.values[hover] }))
      .filter((r) => r.v !== null && r.v !== undefined)
      .sort((a, b) => (b.v ?? 0) - (a.v ?? 0))
      .slice(0, 9);
    const head = timeLabel(frame.buckets[hover] ?? 0, frame.step, lang, true);
    const lines = rows.map((r) => `${nameOf(r.s.key)}  ${format(r.v ?? 0)}`);
    const longest = Math.max(head.length, ...lines.map((l) => l.length));
    const w = Math.min(280, longest * 6.6 + 34);
    const h = 22 + rows.length * 17;
    const x0 = xMid(hover);
    const x = x0 + 14 + w > W ? x0 - 14 - w : x0 + 14;
    tip = (
      <g className="ts-tip" pointerEvents="none" data-testid={`${testId}-tip`}>
        <rect className="ts-tip-bg" x={x} y={TOP} width={w} height={h} rx={6} />
        <text x={x + 10} y={TOP + 15} className="ts-tip-head">
          {head}
        </text>
        {rows.map((r, j) => (
          <g key={r.s.key}>
            <rect className={`ts-swatch s-${tone(space, r.s.key, statusLike)}`} x={x + 10} y={TOP + 24 + j * 17} width={9} height={9} rx={2} />
            <text x={x + 24} y={TOP + 32 + j * 17} className="ts-tip-row">
              {nameOf(r.s.key)}
            </text>
            <text x={x + w - 10} y={TOP + 32 + j * 17} textAnchor="end" className="ts-tip-value">
              {format(r.v ?? 0)}
            </text>
          </g>
        ))}
      </g>
    );
  }

  return (
    <section className="card ts-panel" data-testid={testId}>
      <header className="card-head">
        <h2 title={help}>{title}</h2>
        <div className="actions">
          <button type="button" className="linkish small" onClick={() => setTable((v) => !v)} aria-pressed={table}>
            {table ? t("charts.asChart") : t("charts.asTable")}
          </button>
        </div>
      </header>
      {table ? (
        <SeriesTable frame={frame} series={shown} format={format} nameOf={nameOf} />
      ) : (
        <div className="chart ts-chart" ref={ref}>
          <svg
            ref={svgRef}
            width={W}
            height={H}
            viewBox={`0 0 ${W} ${H}`}
            role="img"
            aria-label={`${title}. ${shown.map((s) => `${nameOf(s.key)}: ${format(summary(s))}`).join(", ")}`}
          >
            {ticks.map((tick) => (
              <g key={tick}>
                <line className="chart-grid" x1={LEFT} x2={W - RIGHT} y1={y(tick)} y2={y(tick)} />
                <text className="chart-axis" x={LEFT - 6} y={y(tick) + 4} textAnchor="end">
                  {format(tick)}
                </text>
              </g>
            ))}
            {frame.buckets.map((b, i) =>
              i % every === 0 ? (
                <text key={b} className="chart-axis" x={xMid(i)} y={H - 6} textAnchor="middle">
                  {timeLabel(b, frame.step, lang, longAxis)}
                </text>
              ) : null,
            )}
            <g key={animKey} className={kind === "bars" ? "ts-bars" : "ts-lines"}>
              {kind === "bars" ? <Bars frame={frame} series={shown} space={space} statusLike={statusLike} y={y} slot={slot} /> : null}
              {kind === "line"
                ? shown.map((s) => (
                    <g key={s.key}>
                      <path className={`ts-line s-${tone(space, s.key, statusLike)}`} d={linePath(s.values, xMid, y)} />
                      {s.values.map((v, i) =>
                        v !== null && (s.values[i - 1] ?? null) === null && (s.values[i + 1] ?? null) === null ? (
                          <circle key={i} className={`ts-dot s-${tone(space, s.key, statusLike)}`} cx={xMid(i)} cy={y(v)} r={3} />
                        ) : null,
                      )}
                    </g>
                  ))
                : null}
            </g>
            {kind === "line" && hover !== null
              ? shown.map((s) => {
                  const v = s.values[hover];
                  return v === null || v === undefined ? null : (
                    <circle key={s.key} className={`ts-dot s-${tone(space, s.key, statusLike)}`} cx={xMid(hover)} cy={y(v)} r={4} />
                  );
                })
              : null}
            {hover !== null && hover < n ? (
              <line className="ts-cross" x1={xMid(hover)} x2={xMid(hover)} y1={TOP} y2={TOP + plotH} />
            ) : null}
            {drag ? (
              <rect
                className="ts-select"
                x={LEFT + Math.min(drag.a, drag.b) * slot}
                y={TOP}
                width={(Math.abs(drag.b - drag.a) + 1) * slot}
                height={plotH}
              />
            ) : null}
            {empty ? (
              <text className="chart-axis" x={LEFT + plotW / 2} y={TOP + plotH / 2} textAnchor="middle">
                {t("charts.noData")}
              </text>
            ) : null}
            <rect
              className="ts-hit"
              x={LEFT}
              y={TOP}
              width={plotW}
              height={plotH}
              data-testid={`${testId}-plot`}
              onPointerEnter={() => setInside(true)}
              onPointerLeave={() => {
                setInside(false);
                setHover(null);
                setDrag(null);
              }}
              onPointerMove={(e) => {
                const i = indexAt(e);
                setHover(i);
                if (drag) setDrag({ a: drag.a, b: i });
              }}
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture(e.pointerId);
                const i = indexAt(e);
                setDrag({ a: i, b: i });
              }}
              onPointerUp={() => {
                if (drag && drag.a !== drag.b) {
                  const lo = Math.min(drag.a, drag.b);
                  const hi = Math.max(drag.a, drag.b);
                  onZoom(frame.buckets[lo] ?? 0, (frame.buckets[hi] ?? 0) + frame.step * 1000);
                }
                setDrag(null);
              }}
              onDoubleClick={() => onZoom(-1, -1)}
            />
            {tip}
          </svg>
        </div>
      )}
      <ul className="ts-legend">
        {series.map((s) => (
          <li key={s.key}>
            <button
              type="button"
              className={`ts-legend-item${only !== null && only !== s.key ? " ts-dim" : ""}`}
              aria-pressed={only === s.key}
              onClick={() => isolate(s.key)}
              title={t("charts.isolate")}
            >
              <span className={`ts-key s-${tone(space, s.key, statusLike)}`} aria-hidden="true" />
              {nameOf(s.key)}
              <span className="muted">{format(summary(s))}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function linePath(values: (number | null)[], x: (i: number) => number, y: (v: number) => number): string {
  let d = "";
  let pen = false;
  values.forEach((v, i) => {
    if (v === null || v === undefined) {
      pen = false;
      return;
    }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    pen = true;
  });
  return d;
}

/** Stacked bars: the first series at the baseline, a 2px surface gap between segments
 * and between bars, the top of each stack rounded. */
function Bars({ frame, series, space, statusLike, y, slot }: {
  frame: Frame;
  series: Series[];
  space: string;
  statusLike: boolean;
  y: (v: number) => number;
  slot: number;
}) {
  const gap = Math.min(2, slot / 4);
  const w = Math.max(slot - gap, 1);
  const out: ReactElement[] = [];
  frame.buckets.forEach((b, i) => {
    let acc = 0;
    const parts = series.map((s) => ({ s, v: s.values[i] ?? 0 })).filter((p) => p.v > 0);
    parts.forEach((p, j) => {
      const y0 = y(acc);
      acc += p.v;
      const y1 = y(acc);
      const top = j === parts.length - 1;
      const h = Math.max(y0 - y1 - (top ? 0 : gap / 2), 0.5);
      const x = LEFT + i * slot + gap / 2;
      const r = top ? Math.min(3, w / 2, h) : 0;
      const yTop = y1 + (top ? 0 : gap / 2);
      out.push(
        <path
          key={`${b}-${p.s.key}`}
          className={`ts-bar s-${tone(space, p.s.key, statusLike)}`}
          d={`M${x},${yTop + h} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} H${x + w - r} Q${x + w},${yTop} ${x + w},${yTop + r} V${yTop + h} Z`}
        />,
      );
    });
  });
  return <>{out}</>;
}

function SeriesTable({ frame, series, format, nameOf }: {
  frame: Frame;
  series: Series[];
  format: (v: number) => string;
  nameOf: (k: string) => string;
}) {
  const { t, lang } = useI18n();
  const rows = frame.buckets
    .map((b, i) => ({ b, values: series.map((s) => s.values[i]) }))
    .filter((r) => r.values.some((v) => v !== null && v !== 0));
  if (!rows.length) return <p className="muted">{t("charts.noData")}</p>;
  return (
    <div className="ts-table">
      <table>
        <thead>
          <tr>
            <th>{t("charts.time")}</th>
            {series.map((s) => (
              <th key={s.key}>{nameOf(s.key)}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.b}>
              <td>{timeLabel(r.b, frame.step, lang, true)}</td>
              {r.values.map((v, j) => (
                <td key={series[j]?.key ?? j} className="num">
                  {v === null || v === undefined ? "–" : format(v)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
