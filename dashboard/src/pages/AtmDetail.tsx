import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { AlertList } from "../components/AlertList";
import { CashMeter } from "../components/CashMeter";
import { ForecastChart } from "../components/ForecastChart";
import { StatTile } from "../components/StatTile";
import { StatusBadge } from "../components/StatusBadge";
import { dateTime, displayTimeZone, fromNow, money, moneyCompact, percent, timeAgo, titleCase } from "../format";
import { usePolling } from "../hooks";
import { healthOf } from "../status";
import { PageState } from "./Overview";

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

  if (!data) return <PageState loading={loading} error={error} />;
  const { atm, forecast, alerts } = data;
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
          Based on {Math.round(forecast.history_hours / 24)} days of withdrawals, assuming no refill. Times in{" "}
          {displayTimeZone()}.
        </p>
        <ForecastChart projection={forecast.projection} cashoutAt={forecast.predicted_cashout_at} />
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
