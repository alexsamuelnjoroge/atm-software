// Display formatting. Currency and time zone come from the platform after sign-in.

let currency = "KES";
let timeZone = "Africa/Nairobi";
const LOCALE = "en-KE";

export function configureDisplay(nextCurrency: string, nextTimeZone: string): void {
  currency = nextCurrency;
  timeZone = nextTimeZone;
}

export function displayTimeZone(): string {
  return timeZone;
}

/** Full amount, e.g. "Ksh 1,250,000". */
export function money(cents: number): string {
  return new Intl.NumberFormat(LOCALE, { style: "currency", currency, maximumFractionDigits: 0 }).format(cents / 100);
}

/** Compact amount, e.g. "Ksh 1.3M". */
export function moneyCompact(cents: number): string {
  return new Intl.NumberFormat(LOCALE, {
    style: "currency",
    currency,
    notation: "compact",
    maximumFractionDigits: 1,
  }).format(cents / 100);
}

export function percent(ratio: number): string {
  return `${Math.round(ratio * 100)}%`;
}

/** e.g. "Tue 14:28" in the fleet's time zone. */
export function dayTime(iso: string | number): string {
  return new Intl.DateTimeFormat(LOCALE, {
    timeZone,
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(iso));
}

/** e.g. "Tue 9 Dec, 14:28". */
export function dateTime(iso: string | number): string {
  return new Intl.DateTimeFormat(LOCALE, {
    timeZone,
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(iso));
}

/** A local calendar date (YYYY-MM-DD), e.g. "Fri 11 Dec". No time zone shift. */
export function calendarDay(day: string): string {
  return new Intl.DateTimeFormat(LOCALE, { timeZone: "UTC", weekday: "short", day: "numeric", month: "short" }).format(
    new Date(`${day}T12:00:00Z`),
  );
}

/** A demand multiplier as a change, e.g. 1.17 -> "+17%", 0.8 -> "−20%". */
export function demandChange(factor: number): string {
  const pct = Math.round((factor - 1) * 100);
  return pct === 0 ? "no change" : `${pct > 0 ? "+" : "−"}${Math.abs(pct)}%`;
}

/** "in 45 min", "in 7 h", "in 3 days". */
export function fromNow(hours: number): string {
  if (hours <= 0) return "now";
  if (hours < 1) return `in ${Math.max(1, Math.round(hours * 60))} min`;
  if (hours < 48) return `in ${Math.round(hours)} h`;
  return `in ${Math.round(hours / 24)} days`;
}

/** "just now", "5 min ago", "3 h ago", "2 days ago". */
export function timeAgo(iso: string | null): string {
  if (!iso) return "never";
  const minutes = (Date.now() - Date.parse(iso)) / 60_000;
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${Math.round(minutes)} min ago`;
  if (minutes < 48 * 60) return `${Math.round(minutes / 60)} h ago`;
  return `${Math.round(minutes / 1440)} days ago`;
}

export function titleCase(s: string): string {
  return s.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}
