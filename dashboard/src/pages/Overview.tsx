import { api } from "../api";
import { AlertList } from "../components/AlertList";
import { AtmTable } from "../components/AtmTable";
import { FleetMap } from "../components/FleetMap";
import { StatTile } from "../components/StatTile";
import { moneyCompact, percent } from "../format";
import { usePolling } from "../hooks";
import { groupByAtm } from "../status";

export function Overview() {
  const { data, error, loading } = usePolling(
    async () => {
      const [summary, atms, alerts] = await Promise.all([api.summary(), api.atms(), api.alerts()]);
      return { summary, atms, alerts };
    },
    [],
  );

  if (!data) return <PageState loading={loading} error={error} />;
  const { summary, atms, alerts } = data;
  const alertsByAtm = groupByAtm(alerts);
  const atmsById = new Map(atms.map((a) => [a.id, a]));
  const sortedAlerts = [...alerts].sort(
    (a, b) => (a.severity === b.severity ? b.created_at.localeCompare(a.created_at) : a.severity === "critical" ? -1 : 1),
  );

  return (
    <>
      <header className="page-head">
        <h1>Fleet overview</h1>
        {error && <span className="error small">Couldn't refresh: {error}</span>}
      </header>

      <section className="tiles">
        <StatTile
          label="ATMs online"
          value={`${summary.online} / ${summary.total_atms}`}
          detail={summary.offline ? `${summary.offline} offline` : "All reporting"}
        />
        <StatTile
          label="Cash in the network"
          value={moneyCompact(summary.total_cash_cents)}
          detail={`${percent(summary.total_cash_cents / Math.max(1, summary.total_capacity_cents))} of ${moneyCompact(summary.total_capacity_cents)} capacity`}
        />
        <StatTile
          label="At risk of running out"
          value={summary.atms_at_cashout_risk}
          detail="ATMs within 24 h of cash-out"
        />
        <StatTile
          label="Open alerts"
          value={summary.open_alerts.critical + summary.open_alerts.warning}
          detail={`${summary.open_alerts.critical} critical · ${summary.open_alerts.warning} warning`}
        />
      </section>

      <section className="split">
        <div className="card">
          <h2>Map</h2>
          <FleetMap atms={atms} alertsByAtm={alertsByAtm} />
        </div>
        <div className="card scroll-card">
          <h2>Open alerts</h2>
          <AlertList alerts={sortedAlerts} atmsById={atmsById} />
        </div>
      </section>

      <section className="card">
        <h2>All ATMs</h2>
        <p className="muted small">Most urgent first. Select an ATM for its forecast.</p>
        <AtmTable atms={atms} alertsByAtm={alertsByAtm} />
      </section>
    </>
  );
}

export function PageState({ loading, error }: { loading: boolean; error?: string }) {
  if (error) return <p className="error">Couldn't load this page: {error}</p>;
  return <p className="muted">{loading ? "Loading…" : "Nothing to show."}</p>;
}
