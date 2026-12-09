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
  /** Learned demand multiplier per kind of day, relative to a normal day. */
  day_factors: Record<string, number>;
  special_days: SpecialDay[];
}

export type DayKind = "holiday" | "holiday_eve" | "payday";

export interface SpecialDay {
  /** Local calendar date, YYYY-MM-DD. */
  day: string;
  kind: DayKind;
  label: string;
  factor: number;
  starts_at: string;
  ends_at: string;
}

export interface BacktestHorizon {
  horizon_hours: number;
  origins: number;
  actual_cents: number;
  excluded_hours: number;
  wape: number | null;
  bias: number | null;
  baseline_wape: number | null;
  baseline_bias: number | null;
}

export interface Backtest {
  atm_id: string;
  generated_at: string;
  days: number;
  horizons: BacktestHorizon[];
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

// ---------- Users and audit ----------

export type Role = "viewer" | "operator" | "admin";

export interface User {
  id: number;
  email: string;
  name: string;
  role: Role;
  phone: string | null;
  disabled: boolean;
  created_at: string;
  last_login_at: string | null;
  locked_until: string | null;
}

export interface NewUser {
  email: string;
  name: string;
  role: Role;
  phone?: string | null;
  password: string;
}

export type UserChanges = Partial<Pick<User, "name" | "role" | "phone" | "disabled">> & {
  password?: string;
  unlock?: boolean;
};

export interface AuditEvent {
  id: number;
  at: string;
  actor_email: string;
  action: string;
  target: string;
  detail: Record<string, unknown>;
  ip: string;
}

// ---------- Requests ----------
// The session lives in an HttpOnly cookie set by the API, so this code never
// sees it. The dashboard and the API must be served from the same site
// (Vite's proxy does this in development; a reverse proxy in production).

/** The session is missing or has ended; the user needs to sign in. */
export class AuthError extends Error {}

/** The API refused a request; `message` is the reason, ready to show. */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

function detailOf(body: unknown): string | undefined {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  // FastAPI validation errors: [{loc: [..., "field"], msg: "..."}]
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { loc?: unknown[]; msg?: string };
    const field = first.loc?.[first.loc.length - 1];
    return field ? `${String(field)}: ${first.msg}` : first.msg;
  }
  return undefined;
}

async function request<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = {};
  // Required by the API on cookie-authenticated writes (blocks cross-site forgery).
  if (method !== "GET") headers["X-Requested-With"] = "fetch";
  if (init.body !== undefined) headers["Content-Type"] = "application/json";

  const res = await fetch(`/api/v1${path}`, {
    method,
    headers,
    body: init.body === undefined ? undefined : JSON.stringify(init.body),
    credentials: "same-origin",
  });
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (res.status === 401) throw new AuthError(detailOf(body) ?? "Please sign in again.");
  if (!res.ok) throw new ApiError(res.status, detailOf(body) ?? `The server returned ${res.status} ${res.statusText}.`);
  return body as T;
}

const atmPath = (id: string) => `/atms/${encodeURIComponent(id)}`;

export const api = {
  login: (email: string, password: string) =>
    request<{ user: User; expires_at: string }>("/auth/login", { method: "POST", body: { email, password } }),
  logout: () => request<void>("/auth/logout", { method: "POST" }),
  me: () => request<User>("/auth/me"),
  changePassword: (current_password: string, new_password: string) =>
    request<void>("/auth/password", { method: "POST", body: { current_password, new_password } }),

  users: () => request<User[]>("/users"),
  createUser: (user: NewUser) => request<User>("/users", { method: "POST", body: user }),
  updateUser: (id: number, changes: UserChanges) => request<User>(`/users/${id}`, { method: "PATCH", body: changes }),
  audit: (limit = 100) => request<AuditEvent[]>(`/audit?limit=${limit}`),

  summary: () => request<FleetSummary>("/fleet/summary"),
  atms: () => request<Atm[]>("/atms"),
  atm: (id: string) => request<Atm>(atmPath(id)),
  forecast: (id: string) => request<Forecast>(`${atmPath(id)}/forecast`),
  backtest: (id: string, days = 28) => request<Backtest>(`${atmPath(id)}/forecast/backtest?days=${days}`),
  alerts: (opts: { state?: "open" | "resolved" | "all"; atmId?: string; limit?: number } = {}) => {
    const q = new URLSearchParams({ state: opts.state ?? "open", limit: String(opts.limit ?? 200) });
    if (opts.atmId) q.set("atm_id", opts.atmId);
    return request<Alert[]>(`/alerts?${q}`);
  },
  plan: (withinHours: number) => request<ReplenishmentPlan>(`/fleet/replenishment-plan?within_hours=${withinHours}`),
};
