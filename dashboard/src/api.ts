// Typed client for the platform API. Amounts are in cents of the fleet currency.

export interface Cassette {
  position: number;
  denomination_cents: number;
  count: number;
  capacity: number;
}

export interface Atm {
  id: string;
  name: string;
  site_type: string;
  address: string;
  latitude: number | null;
  longitude: number | null;
  created_at: string;
  last_seen_at: string | null;
  online: boolean;
  devices: Record<string, string>;
  cassettes: Cassette[];
  cash_cents: number;
  capacity_cents: number;
  predicted_cashout_at: string | null;
  open_alerts: number;
}

export type Severity = "warning" | "critical";

export interface Alert {
  id: number;
  atm_id: string;
  kind: string;
  severity: Severity;
  message: string;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
}

export interface FleetSummary {
  currency: string;
  timezone: string;
  total_atms: number;
  online: number;
  offline: number;
  with_device_faults: number;
  total_cash_cents: number;
  total_capacity_cents: number;
  atms_at_cashout_risk: number;
  open_alerts: Record<Severity, number>;
}

export interface CashPoint {
  at: string;
  cash_cents: number;
}

export interface Forecast {
  atm_id: string;
  generated_at: string;
  cash_on_hand_cents: number;
  capacity_cents: number;
  history_hours: number;
  expected_demand_24h_cents: number;
  expected_demand_cycle_cents: number;
  replenishment_cycle_days: number;
  predicted_cashout_at: string | null;
  hours_until_cashout: number | null;
  recommended_load_cents: number;
  confidence: "low" | "medium" | "high";
  projection: CashPoint[];
}

export interface ReplenishmentItem {
  atm_id: string;
  name: string;
  site_type: string;
  reason: "out_of_cash" | "cashout_risk" | "low_cash";
  cash_cents: number;
  capacity_cents: number;
  predicted_cashout_at: string | null;
  hours_until_cashout: number | null;
  recommended_load_cents: number;
  amount_to_add_cents: number;
}

export interface ReplenishmentPlan {
  generated_at: string;
  within_hours: number;
  currency: string;
  items: ReplenishmentItem[];
  total_to_add_cents: number;
}

// ---------- Session token ----------
// Kept in sessionStorage so it is forgotten when the tab closes.
// To be replaced by SSO (OIDC) before a pilot.

const TOKEN_KEY = "atm.adminToken";

export function getToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function saveToken(token: string): void {
  try {
    sessionStorage.setItem(TOKEN_KEY, token);
  } catch {
    /* storage unavailable: the session lasts until reload */
  }
}

export function clearToken(): void {
  try {
    sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* ignore */
  }
}

// ---------- Requests ----------

export class AuthError extends Error {}

const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

async function request<T>(path: string, token: string | null = getToken()): Promise<T> {
  const res = await fetch(`${API_BASE}/api/v1${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (res.status === 401) throw new AuthError("Your session has expired. Please sign in again.");
  if (!res.ok) throw new Error(`The server returned ${res.status} ${res.statusText}.`);
  return (await res.json()) as T;
}

export const api = {
  summary: (token?: string) => request<FleetSummary>("/fleet/summary", token),
  atms: () => request<Atm[]>("/atms"),
  atm: (id: string) => request<Atm>(`/atms/${encodeURIComponent(id)}`),
  forecast: (id: string) => request<Forecast>(`/atms/${encodeURIComponent(id)}/forecast`),
  alerts: (opts: { state?: "open" | "resolved" | "all"; atmId?: string; limit?: number } = {}) => {
    const q = new URLSearchParams({ state: opts.state ?? "open", limit: String(opts.limit ?? 200) });
    if (opts.atmId) q.set("atm_id", opts.atmId);
    return request<Alert[]>(`/alerts?${q}`);
  },
  plan: (withinHours: number) => request<ReplenishmentPlan>(`/fleet/replenishment-plan?within_hours=${withinHours}`),
};
