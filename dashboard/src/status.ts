import type { Alert, Atm } from "./api";

export type Health = "good" | "warning" | "critical";

export const HEALTH_LABEL: Record<Health, string> = {
  good: "OK",
  warning: "Warning",
  critical: "Critical",
};

export const HEALTH_RANK: Record<Health, number> = { critical: 0, warning: 1, good: 2 };

export const ALERT_KIND_LABEL: Record<string, string> = {
  offline: "Offline",
  device_fault: "Device fault",
  low_cash: "Low cash",
  cashout_risk: "Cash-out risk",
};

/** An ATM's health is its worst open alert. */
export function healthOf(alerts: Alert[] | undefined): Health {
  if (!alerts?.length) return "good";
  return alerts.some((a) => a.severity === "critical") ? "critical" : "warning";
}

export function groupByAtm(alerts: Alert[]): Map<string, Alert[]> {
  const byAtm = new Map<string, Alert[]>();
  for (const a of alerts) {
    const list = byAtm.get(a.atm_id) ?? [];
    list.push(a);
    byAtm.set(a.atm_id, list);
  }
  return byAtm;
}

/** Most urgent first: health, then soonest predicted cash-out, then ID. */
export function sortByUrgency(atms: Atm[], alertsByAtm: Map<string, Alert[]>): Atm[] {
  const soonest = (a: Atm) => (a.predicted_cashout_at ? Date.parse(a.predicted_cashout_at) : Infinity);
  return [...atms].sort(
    (a, b) =>
      HEALTH_RANK[healthOf(alertsByAtm.get(a.id))] - HEALTH_RANK[healthOf(alertsByAtm.get(b.id))] ||
      soonest(a) - soonest(b) ||
      a.id.localeCompare(b.id),
  );
}

/** Cash level bands for meters: below the low-cash threshold is critical. */
export function cashLevel(ratio: number): "normal" | "warning" | "critical" {
  if (ratio < 0.2) return "critical";
  if (ratio < 0.35) return "warning";
  return "normal";
}
