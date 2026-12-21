// Moving parts of the overview: numbers that count to their new value, small trend
// lines under the figures, and hourly activity bars that grow in. Every animation stops
// when the system asks for reduced motion. No inline styles (the CSP forbids them):
// everything visible is an SVG attribute or a CSS class.
import { useEffect, useRef, useState } from "react";
import type { Run } from "./api";
import { useWidth } from "./charts";
import { useI18n } from "./i18n";

const reduced = (): boolean =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** A number that counts from its previous value to the new one. */
export function CountUp({ value, format = (v) => String(Math.round(v)) }: {
  value: number;
  format?: (v: number) => string;
}) {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    const start = from.current;
    if (start === value || reduced()) {
      from.current = value;
      setShown(value);
      return;
    }
    const began = performance.now();
    let frame = 0;
    const step = (t: number) => {
      const k = Math.min(1, (t - began) / 650);
      const eased = 1 - (1 - k) ** 3;
      setShown(start + (value - start) * eased);
      if (k < 1) frame = requestAnimationFrame(step);
      else from.current = value;
    };
    frame = requestAnimationFrame(step);
    return () => {
      cancelAnimationFrame(frame);
      from.current = value;
    };
  }, [value]);
  return <>{format(shown)}</>;
}

/** A small trend line: one value per period, oldest first. Decorative, so the figure
 * beside it carries the meaning; its label says what the line shows. */
export function Sparkline({ values, label }: { values: number[]; label: string }) {
  const [ref, W] = useWidth<HTMLDivElement>(160);
  const H = 34;
  const pad = 3;
  if (values.length < 2) return <div ref={ref} className="spark" />;
  const max = Math.max(...values, 1e-9);
  const x = (i: number) => pad + (i / (values.length - 1)) * (W - pad * 2);
  const y = (v: number) => H - pad - (v / max) * (H - pad * 2);
  const line = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const area = `${line} L${x(values.length - 1).toFixed(1)},${H - pad} L${x(0).toFixed(1)},${H - pad} Z`;
  const last = values.length - 1;
  return (
    <div ref={ref} className="spark">
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        <path className="spark-area" d={area} />
        <path className="spark-line" d={line} pathLength={1} />
        <circle className="spark-dot" cx={x(last)} cy={y(values[last] ?? 0)} r={3} />
      </svg>
    </div>
  );
}

export interface HourBucket {
  start: number; // ms
  succeeded: number;
  failed: number;
  running: number;
}

/** Runs per hour over the last `hours` hours, by how they ended. */
export function hourly(runs: Run[], now: number, hours = 24): HourBucket[] {
  const hour = 3_600_000;
  const end = Math.ceil(now / hour) * hour;
  const buckets: HourBucket[] = Array.from({ length: hours }, (_, i) => ({
    start: end - (hours - i) * hour,
    succeeded: 0,
    failed: 0,
    running: 0,
  }));
  for (const r of runs) {
    const at = Date.parse(r.outcome === "running" ? new Date(now).toISOString() : (r.ended_at ?? r.started_at));
    const i = Math.floor((at - (end - hours * hour)) / hour);
    const bucket = buckets[i];
    if (!bucket) continue;
    if (r.outcome === "running") bucket.running += 1;
    else if (r.outcome === "succeeded") bucket.succeeded += 1;
    else if (r.outcome === "failed" || r.outcome === "timed_out") bucket.failed += 1;
  }
  return buckets;
}

const KEYS = ["succeeded", "failed", "running"] as const;

/** Stacked hourly bars that grow in; hover or focus a bar for its figures. */
export function ActivityBars({ buckets }: { buckets: HourBucket[] }) {
  const { t } = useI18n();
  const [ref, W] = useWidth<HTMLDivElement>();
  const [hover, setHover] = useState<number>();
  const H = 150;
  const top = 10;
  const bottom = 22;
  const left = 28;
  const plotH = H - top - bottom;
  const totals = buckets.map((b) => b.succeeded + b.failed + b.running);
  const max = Math.max(4, ...totals);
  const slot = (W - left - 4) / Math.max(buckets.length, 1);
  const barW = Math.max(slot - 3, 2);
  const hTime = (ms: number) => new Date(ms).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const shown = hover !== undefined ? buckets[hover] : undefined;
  return (
    <div className="chart activity" ref={ref}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={t("activity.label")} data-testid="activity-bars">
        {[0, max].map((v) => {
          const y = top + plotH - (v / max) * plotH;
          return (
            <g key={v}>
              <line className="chart-grid" x1={left} x2={W - 4} y1={y} y2={y} />
              <text className="chart-axis" x={left - 6} y={y + 4} textAnchor="end">{v}</text>
            </g>
          );
        })}
        {buckets.map((b, i) => {
          const x = left + i * slot + 1.5;
          let base = top + plotH;
          return (
            <g key={b.start} className="bar-grow" data-index={i}>
              {KEYS.map((k) => {
                const n = b[k];
                if (!n) return null;
                const h = (n / max) * plotH;
                base -= h;
                // 2 px of surface between stacked segments.
                return <rect key={k} className={`act-${k}`} x={x} y={base + 1} width={barW} height={Math.max(h - 2, 1)} rx={2} />;
              })}
              <rect
                className="chart-hit"
                x={left + i * slot}
                y={top}
                width={slot}
                height={plotH}
                tabIndex={0}
                aria-label={`${hTime(b.start)}: ${b.succeeded} ${t("outcome.succeeded")}, ${b.failed} ${t("outcome.failed")}, ${b.running} ${t("outcome.running")}`}
                onMouseEnter={() => setHover(i)}
                onMouseLeave={() => setHover(undefined)}
                onFocus={() => setHover(i)}
                onBlur={() => setHover(undefined)}
              />
            </g>
          );
        })}
        {buckets.length ? (
          <>
            <text className="chart-axis" x={left} y={H - 6}>{hTime(buckets[0]?.start ?? 0)}</text>
            <text className="chart-axis" x={W - 4} y={H - 6} textAnchor="end">{t("timeline.now")}</text>
          </>
        ) : null}
      </svg>
      <ul className="legend">
        {KEYS.map((k) => (
          <li key={k}>
            <svg width={10} height={10} aria-hidden="true">
              <rect className={`act-${k}`} width={10} height={10} rx={2} />
            </svg>
            {t(`outcome.${k}`)}
          </li>
        ))}
      </ul>
      {shown ? (
        <div className="chart-tip" role="status" data-testid="activity-tip">
          <strong>{hTime(shown.start)}</strong>{" "}
          <span className="muted">
            {shown.succeeded} {t("outcome.succeeded")} · {shown.failed} {t("outcome.failed")} · {shown.running} {t("outcome.running")}
          </span>
        </div>
      ) : null}
    </div>
  );
}
