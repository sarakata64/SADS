// Small hand-made SVG charts (no chart library). Colours come from CSS variables, so
// light and dark modes each use their own validated steps (styles.css).
import { useState } from "react";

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

const W = 640;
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
    <div className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} data-testid="daily-bars">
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
