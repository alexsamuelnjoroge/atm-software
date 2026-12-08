import { percent } from "../format";
import { cashLevel } from "../status";

/** Thin meter; the fill color carries the cash level, the percentage is always shown as text. */
export function CashMeter({ value, max, label }: { value: number; max: number; label?: string }) {
  const ratio = max > 0 ? Math.min(1, value / max) : 0;
  return (
    <div className="meter-row">
      <div
        className="meter"
        role="meter"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(ratio * 100)}
        aria-label={label ?? "Cash level"}
      >
        <div className={`meter-fill meter-${cashLevel(ratio)}`} style={{ width: `${ratio * 100}%` }} />
      </div>
      <span className="meter-value">{percent(ratio)}</span>
    </div>
  );
}
