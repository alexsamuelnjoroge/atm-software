import { Link, useParams } from "react-router-dom";
import { api, type Backtest, type SpecialDay } from "../api";
import { AlertList } from "../components/AlertList";
import { CashMeter } from "../components/CashMeter";
import { ForecastChart, type ChartBand } from "../components/ForecastChart";
import { StatTile } from "../components/StatTile";
import { StatusBadge } from "../components/StatusBadge";
import {
  calendarDay,
  dateTime,
  demandChange,
  displayTimeZone,
  fromNow,
  money,
  moneyCompact,
  percent,
  timeAgo,
  titleCase,
} from "../format";
import { usePolling } from "../hooks";
import { healthOf } from "../status";
import { PageState } from "./Overview";

interface CalendarGroup {
  kind: SpecialDay["kind"];
  firstDay: string;
  lastDay: string;
  label: string;
  factor: number;
  start: number;
  end: number;
}

/** Joins consecutive salary days into one span; holidays and eves stay separate. */
function groupSpecialDays(days: SpecialDay[]): CalendarGroup[] {
  const groups: CalendarGroup[] = [];
  for (const d of days) {
    const start = Date.parse(d.starts_at);
    const end = Date.parse(d.ends_at);
    const last = groups[groups.length - 1];
    if (last && d.kind === "payday" && last.kind === "payday" && last.end === start) {
      last.end = end;
      last.lastDay = d.day;
      continue;
    }
    groups.push({ kind: d.kind, firstDay: d.day, lastDay: d.day, label: d.label, factor: d.factor, start, end });
  }
  return groups;
}

const SHORT_LABEL: Record<SpecialDay["kind"], string> = { holiday: "Holiday", holiday_eve: "Eve", payday: "Salary" };

function toBands(groups: CalendarGroup[]): ChartBand[] {
  return groups.map((g) => ({ start: g.start, end: g.end, label: g.label, shortLabel: SHORT_LABEL[g.kind] }));
}

function CalendarEffects({ groups, cycleDays }: { groups: CalendarGroup[]; cycleDays: number }) {
  return (
    <div className="card">
      <h2>Calendar effects</h2>
      <p className="muted small">
        Salary days and public holidays in the next {cycleDays} days, with the demand change this ATM has shown on
        similar days.
      </p>
      {groups.length ? (
        <ul className="plain-list">
          {groups.map((g) => (
            <li key={g.start} className="row-between">
              <span>
                {g.label}
                <span className="muted small">
                  {" · "}
                  {calendarDay(g.firstDay)}
                  {g.lastDay !== g.firstDay && ` – ${calendarDay(g.lastDay)}`}
                </span>
              </span>
              <span className="num">
                {g.factor === 1 ? <span className="muted small">No history yet</span> : `${demandChange(g.factor)} demand`}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">No salary days or public holidays coming up.</p>
      )}
    </div>
  );
}

function biasSentence(bias: number | null): string {
  if (bias == null) return "";
  if (Math.abs(bias) < 0.02) return "Forecasts were neither high nor low on average.";
  return `Forecasts ran ${percent(Math.abs(bias))} ${bias > 0 ? "high" : "low"} on average.`;
}

function ForecastAccuracy({ data, loading, error }: { data?: Backtest; loading: boolean; error?: string }) {
  const names: Record<number, string> = { 24: "Next 24 hours", 168: "Next 7 days" };
  const scored = data?.horizons.filter((h) => h.wape != null) ?? [];
  const week = data?.horizons.find((h) => h.horizon_hours === 168);
  const excluded = data?.horizons.find((h) => h.horizon_hours === 24)?.excluded_hours ?? 0;
  return (
    <div className="card">
      <h2>Forecast accuracy</h2>
      <p className="muted small">
        Each day's forecast over the past {data?.days ?? 28} days, compared with actual withdrawals.
      </p>
      {!data ? (
        <p className="muted">{error ? `Couldn't load: ${error}` : loading ? "Checking past forecasts…" : ""}</p>
      ) : scored.length ? (
        <>
          <dl className="accuracy">
            {scored.map((h) => (
              <div key={h.horizon_hours}>
                <dt>{names[h.horizon_hours] ?? `Next ${h.horizon_hours} h`}, average error</dt>
                <dd>{percent(h.wape!)}</dd>
                {h.baseline_wape != null && (
                  <span className="compare muted small">
                    {percent(h.baseline_wape)} without calendar effects · {h.origins} forecasts
                  </span>
                )}
              </div>
            ))}
          </dl>
          <p className="muted small">
            {biasSentence(week?.bias ?? scored[0].bias)}
            {excluded > 0 && ` ${excluded} hours when the ATM was out of cash aren't counted.`}
          </p>
        </>
      ) : (
        <p className="muted">Not enough history yet. Accuracy appears after about two weeks of withdrawals.</p>
      )}
    </div>
  );
}

export function AtmDetail() {
  const { id = "" } = useParams();
  const { data, error, loading } = usePolling(
    async () => {
      const [atm, forecast, alerts] = await Promise.all([
        api.atm(id),
        api.forecast(id),
        api.alerts({ state: "all", atmId: id, limit: 20 }),
      ]);
      return { atm, forecast, alerts };
    },
    [id],
  );

  // Replaying past forecasts is slow and changes daily, so refresh it rarely.
  const accuracy = usePolling(() => api.backtest(id), [id], 15 * 60_000);

  if (!data) return <PageState loading={loading} error={error} />;
  const { atm, forecast, alerts } = data;
  const calendar = groupSpecialDays(forecast.special_days);
  const open = alerts.filter((a) => !a.resolved_at);
  const resolved = alerts.filter((a) => a.resolved_at);
  const cashRatio = atm.capacity_cents ? atm.cash_cents / atm.capacity_cents : 0;

  return (
    <>
      <Link to="/" className="back-link">
        ← Fleet overview
      </Link>
      <header className="page-head">
        <div>
          <h1>{atm.name}</h1>
          <p className="muted">
            {atm.id} · {titleCase(atm.site_type)} · {atm.address || "No address"}
          </p>
        </div>
        <div className="head-status">
          <StatusBadge health={healthOf(open)} />
          <span className="muted small">
            {atm.online ? "Online" : "Offline"} · last contact {timeAgo(atm.last_seen_at)}
          </span>
        </div>
      </header>
      {error && <p className="error small">Couldn't refresh: {error}</p>}

      <section className="tiles">
        <StatTile label="Cash on hand" value={moneyCompact(atm.cash_cents)} detail={`${percent(cashRatio)} of capacity`} />
        <StatTile
          label="Expected withdrawals, next 24 h"
          value={moneyCompact(forecast.expected_demand_24h_cents)}
        />
        <StatTile
          label="Runs out"
          value={forecast.predicted_cashout_at ? fromNow(forecast.hours_until_cashout ?? 0) : "Not within 14 days"}
          detail={forecast.predicted_cashout_at ? dateTime(forecast.predicted_cashout_at) : undefined}
        />
        <StatTile
          label="Load at next visit"
          value={moneyCompact(forecast.recommended_load_cents)}
          detail={`Covers ${forecast.replenishment_cycle_days} days · ${forecast.confidence} confidence`}
        />
      </section>

      <section className="card">
        <h2>Projected cash on hand</h2>
        <p className="muted small">
          Based on {Math.round(forecast.history_hours / 24)} days of withdrawals, assuming no refill. Shaded days are
          salary days or holidays. Times in {displayTimeZone()}.
        </p>
        <ForecastChart
          projection={forecast.projection}
          cashoutAt={forecast.predicted_cashout_at}
          bands={toBands(calendar)}
        />
      </section>

      <section className="split even">
        <CalendarEffects groups={calendar} cycleDays={forecast.replenishment_cycle_days} />
        <ForecastAccuracy data={accuracy.data} loading={accuracy.loading} error={accuracy.error} />
      </section>

      <section className="split even">
        <div className="card">
          <h2>Cassettes</h2>
          {atm.cassettes.length ? (
            <ul className="plain-list">
              {atm.cassettes.map((c) => (
                <li key={c.position}>
                  <div className="row-between">
                    <span>
                      {money(c.denomination_cents)} notes <span className="muted small">· cassette {c.position}</span>
                    </span>
                    <span className="muted small num">
                      {c.count.toLocaleString()} / {c.capacity.toLocaleString()}
                    </span>
                  </div>
                  <CashMeter value={c.count} max={c.capacity} label={`Cassette ${c.position} fill level`} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No cassette data reported yet.</p>
          )}
        </div>
        <div className="card">
          <h2>Devices</h2>
          {Object.keys(atm.devices).length ? (
            <ul className="plain-list">
              {Object.entries(atm.devices).map(([name, state]) => (
                <li key={name} className="row-between">
                  <span>{titleCase(name)}</span>
                  <StatusBadge
                    health={state === "fault" ? "critical" : state === "warning" ? "warning" : "good"}
                    label={state === "ok" ? "OK" : titleCase(state)}
                  />
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">No device status reported yet.</p>
          )}
        </div>
      </section>

      <section className="split even">
        <div className="card">
          <h2>Open alerts</h2>
          <AlertList alerts={open} />
        </div>
        <div className="card">
          <h2>Recently resolved</h2>
          <AlertList alerts={resolved} emptyText="Nothing resolved recently." />
        </div>
      </section>
    </>
  );
}
