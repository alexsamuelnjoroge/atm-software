import { useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import type { CashPoint } from "../api";
import { dateTime, dayTime, displayTimeZone, money, moneyCompact } from "../format";
import { useWidth } from "../hooks";

const HEIGHT = 260;
const M = { top: 20, right: 20, bottom: 32, left: 76 };
const HOUR = 3_600_000;

interface Point {
  t: number;
  v: number;
}

/** A round axis maximum and step, e.g. 3.4M -> max 4M, step 1M. */
function niceScale(max: number, targetTicks = 4): { max: number; step: number } {
  const raw = max / targetTicks;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * pow).find((s) => s >= raw) ?? 10 * pow;
  return { max: Math.ceil(max / step) * step, step };
}

/** Time ticks on local-hour boundaries (every 6, 12 or 24 h by span). */
function timeTicks(t0: number, t1: number): { t: number; label: string }[] {
  const span = (t1 - t0) / HOUR;
  const every = span <= 48 ? 6 : span <= 96 ? 12 : 24;
  const hourFmt = new Intl.DateTimeFormat("en-GB", { timeZone: displayTimeZone(), hour: "2-digit", hourCycle: "h23" });
  const dayFmt = new Intl.DateTimeFormat("en-KE", { timeZone: displayTimeZone(), weekday: "short", day: "numeric" });
  const ticks = [];
  for (let t = Math.ceil(t0 / HOUR) * HOUR; t <= t1; t += HOUR) {
    const hour = Number(hourFmt.format(t));
    if (hour % every === 0) ticks.push({ t, label: hour === 0 ? dayFmt.format(t) : `${String(hour).padStart(2, "0")}:00` });
  }
  return ticks;
}

/** A shaded span behind the line, e.g. a public holiday. */
export interface ChartBand {
  start: number;
  end: number;
  label: string;
  /** Shorter label for narrow bands; the band is unlabelled if even this doesn't fit. */
  shortLabel?: string;
}

interface Props {
  projection: CashPoint[];
  cashoutAt: string | null;
  bands?: ChartBand[];
}

const CHAR_PX = 6.2; // approximate width of an 11px label character

/** Projected cash on hand. One series, so no legend: the card title names it. */
export function ForecastChart({ projection, cashoutAt, bands = [] }: Props) {
  const wrapRef = useRef<HTMLDivElement>(null);
  const width = useWidth(wrapRef);
  const [hover, setHover] = useState<number | null>(null);

  const series = useMemo<Point[]>(() => {
    const pts = projection.map((p) => ({ t: Date.parse(p.at), v: p.cash_cents }));
    if (!pts.length) return pts;
    // Show at least 24 h; once empty, the ATM stays at zero until refilled.
    const end = Math.max(pts[pts.length - 1].t, pts[0].t + 24 * HOUR);
    if (pts[pts.length - 1].t < end) pts.push({ t: end, v: pts[pts.length - 1].v });
    return pts;
  }, [projection]);

  if (series.length < 2) return <p className="muted">Not enough data to project.</p>;

  const t0 = series[0].t;
  const t1 = series[series.length - 1].t;
  const { max: yMax, step: yStep } = niceScale(Math.max(...series.map((p) => p.v), 1));
  const plotW = width - M.left - M.right;
  const plotH = HEIGHT - M.top - M.bottom;
  const x = (t: number) => M.left + ((t - t0) / (t1 - t0)) * plotW;
  const y = (v: number) => M.top + (1 - v / yMax) * plotH;

  const line = series.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join("");
  const area = `${line}L${x(t1).toFixed(1)},${y(0)}L${x(t0).toFixed(1)},${y(0)}Z`;
  const yTicks = Array.from({ length: Math.round(yMax / yStep) + 1 }, (_, i) => i * yStep);
  const xTicks = timeTicks(t0, t1);

  const cashout = cashoutAt ? Date.parse(cashoutAt) : null;
  const showCashout = cashout != null && cashout >= t0 && cashout <= t1;

  const nearest = (t: number) => {
    let best = 0;
    for (let i = 1; i < series.length; i++) if (Math.abs(series[i].t - t) < Math.abs(series[best].t - t)) best = i;
    return best;
  };
  const onMove = (e: MouseEvent<SVGRectElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    setHover(nearest(t0 + ((e.clientX - box.left) / box.width) * (t1 - t0)));
  };
  const onKey = (e: KeyboardEvent<SVGSVGElement>) => {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const delta = e.key === "ArrowRight" ? 1 : -1;
    setHover((h) => Math.min(series.length - 1, Math.max(0, (h ?? 0) + delta)));
  };

  const hp = hover != null ? series[hover] : null;
  const hoverBand = hp ? bands.find((b) => hp.t >= b.start && hp.t < b.end) : undefined;
  const visibleBands = bands
    .filter((b) => b.end > t0 && b.start < t1)
    .map((b) => {
      const bx0 = x(Math.max(b.start, t0));
      const bx1 = x(Math.min(b.end, t1));
      const room = bx1 - bx0 - 8;
      const text = [b.label, b.shortLabel].find((l) => l && l.length * CHAR_PX <= room);
      return { ...b, x0: bx0, x1: bx1, text };
    });
  const summary = showCashout
    ? `Projected cash falls from ${money(series[0].v)} to zero by ${dateTime(cashout!)}.`
    : `Projected cash falls from ${money(series[0].v)} to ${money(series[series.length - 1].v)} by ${dateTime(t1)}.`;

  return (
    <div className="chart" ref={wrapRef}>
      <svg
        width={width}
        height={HEIGHT}
        role="img"
        aria-label={`Projected cash on hand. ${summary} Use the left and right arrow keys to read values.`}
        tabIndex={0}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        {yTicks.map((v) => (
          <g key={v}>
            <line className="grid" x1={M.left} x2={width - M.right} y1={y(v)} y2={y(v)} />
            <text className="tick" x={M.left - 8} y={y(v)} textAnchor="end" dominantBaseline="middle">
              {moneyCompact(v)}
            </text>
          </g>
        ))}
        <line className="baseline" x1={M.left} x2={width - M.right} y1={y(0)} y2={y(0)} />
        {xTicks.map((tk) => (
          <text key={tk.t} className="tick" x={x(tk.t)} y={HEIGHT - 10} textAnchor="middle">
            {tk.label}
          </text>
        ))}

        {visibleBands.map((b) => (
          <g key={b.start}>
            <rect className="band" x={b.x0} y={M.top} width={b.x1 - b.x0} height={plotH} />
            {b.text && (
              <text className="tick band-label" x={b.x0 + 4} y={M.top + 12}>
                {b.text}
              </text>
            )}
          </g>
        ))}

        <path className="series-area" d={area} />
        <path className="series-line" d={line} />

        {showCashout && (
          <g>
            <circle className="mark-critical" cx={x(cashout!)} cy={y(0)} r={5} />
            <text
              className="chart-label"
              x={x(cashout!) + (x(cashout!) > width - 160 ? -10 : 10)}
              y={y(0) - 12}
              textAnchor={x(cashout!) > width - 160 ? "end" : "start"}
            >
              Runs out {dayTime(cashout!)}
            </text>
          </g>
        )}

        {hp && (
          <g pointerEvents="none">
            <line className="crosshair" x1={x(hp.t)} x2={x(hp.t)} y1={M.top} y2={y(0)} />
            <circle className="mark-series" cx={x(hp.t)} cy={y(hp.v)} r={4} />
          </g>
        )}
        <rect
          x={M.left}
          y={M.top}
          width={plotW}
          height={plotH}
          fill="transparent"
          onMouseMove={onMove}
          onMouseLeave={() => setHover(null)}
        />
      </svg>

      {hp && (
        <div
          className="tooltip"
          style={{
            left: Math.min(Math.max(x(hp.t), 90), width - 90),
            top: Math.max(0, y(hp.v) - 64),
          }}
          role="status"
        >
          <div className="muted small">{dateTime(hp.t)}</div>
          <div className="tooltip-value">{money(hp.v)}</div>
          {hoverBand && <div className="muted small">{hoverBand.label}</div>}
        </div>
      )}

      <details className="table-view">
        <summary>Show as table</summary>
        <table className="data-table compact">
          <thead>
            <tr>
              <th>Time</th>
              <th className="num">Projected cash</th>
            </tr>
          </thead>
          <tbody>
            {series
              // Every 6 hours, plus the first and last points.
              .filter((_, i) => i % 6 === 0 || i === series.length - 1)
              .map((p) => (
                <tr key={p.t}>
                  <td>{dateTime(p.t)}</td>
                  <td className="num">{money(p.v)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
