import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type ReplenishmentItem, type ReplenishmentPlan } from "../api";
import { StatTile } from "../components/StatTile";
import { StatusBadge } from "../components/StatusBadge";
import { dateTime, fromNow, money, moneyCompact } from "../format";
import { usePolling } from "../hooks";
import { PageState } from "./Overview";

const WINDOWS = [
  { hours: 24, label: "24 hours" },
  { hours: 48, label: "48 hours" },
  { hours: 72, label: "3 days" },
  { hours: 168, label: "7 days" },
];

const REASON: Record<ReplenishmentItem["reason"], string> = {
  out_of_cash: "Out of cash",
  cashout_risk: "Runs out soon",
  low_cash: "Low cash",
};

// Matches the alert engine: empty, or empty within 6 hours, is critical.
function urgency(i: ReplenishmentItem): "critical" | "warning" {
  return i.reason === "out_of_cash" || (i.hours_until_cashout ?? Infinity) <= 6 ? "critical" : "warning";
}

function toCsv(plan: ReplenishmentPlan): string {
  const header = ["Priority", "ATM ID", "Name", "Reason", "Cash now", "Runs out", "Load to", "Amount to add", "Currency"];
  const rows = plan.items.map((i, n) => [
    n + 1,
    i.atm_id,
    i.name,
    REASON[i.reason],
    i.cash_cents / 100,
    i.predicted_cashout_at ? dateTime(i.predicted_cashout_at) : "",
    i.recommended_load_cents / 100,
    i.amount_to_add_cents / 100,
    plan.currency,
  ]);
  const escape = (v: unknown) => {
    const s = String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [header, ...rows].map((r) => r.map(escape).join(",")).join("\n");
}

function download(plan: ReplenishmentPlan) {
  const url = URL.createObjectURL(new Blob([toCsv(plan)], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `cash-plan-${plan.generated_at.slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

export function CashPlan() {
  const [hours, setHours] = useState(48);
  const { data: plan, error, loading } = usePolling(() => api.plan(hours), [hours], 60_000);

  return (
    <>
      <header className="page-head">
        <div>
          <h1>Cash plan</h1>
          <p className="muted">ATMs to refill, most urgent first, and how much cash each needs.</p>
        </div>
        <div className="segmented" role="radiogroup" aria-label="Plan window">
          {WINDOWS.map((w) => (
            <button
              key={w.hours}
              role="radio"
              aria-checked={hours === w.hours}
              className={hours === w.hours ? "active" : undefined}
              onClick={() => setHours(w.hours)}
            >
              {w.label}
            </button>
          ))}
        </div>
      </header>

      {!plan ? (
        <PageState loading={loading} error={error} />
      ) : (
        <>
          <section className="tiles">
            <StatTile label="ATMs to refill" value={plan.items.length} />
            <StatTile label="Cash to dispatch" value={moneyCompact(plan.total_to_add_cents)} detail={money(plan.total_to_add_cents)} />
            <StatTile
              label="Already out of cash"
              value={plan.items.filter((i) => i.reason === "out_of_cash").length}
            />
          </section>

          <section className="card">
            <div className="row-between">
              <h2>Refill list</h2>
              <button className="button" onClick={() => download(plan)} disabled={!plan.items.length}>
                Download CSV
              </button>
            </div>
            {plan.items.length ? (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th className="num">#</th>
                      <th>ATM</th>
                      <th>Why</th>
                      <th className="num">Cash now</th>
                      <th>Runs out</th>
                      <th className="num">Load to</th>
                      <th className="num">Add</th>
                    </tr>
                  </thead>
                  <tbody>
                    {plan.items.map((i, n) => (
                      <tr key={i.atm_id}>
                        <td className="num muted">{n + 1}</td>
                        <td>
                          <Link to={`/atms/${encodeURIComponent(i.atm_id)}`} className="cell-title">
                            {i.name}
                          </Link>
                          <div className="muted small">{i.atm_id}</div>
                        </td>
                        <td>
                          <StatusBadge health={urgency(i)} label={REASON[i.reason]} />
                        </td>
                        <td className="num">{money(i.cash_cents)}</td>
                        <td>
                          {i.predicted_cashout_at ? (
                            <>
                              {dateTime(i.predicted_cashout_at)}
                              <div className="muted small">{fromNow(i.hours_until_cashout ?? 0)}</div>
                            </>
                          ) : (
                            <span className="muted">Not soon</span>
                          )}
                        </td>
                        <td className="num">{money(i.recommended_load_cents)}</td>
                        <td className="num strong">{money(i.amount_to_add_cents)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="muted">No ATM needs cash in this window.</p>
            )}
            {error && <p className="error small">Couldn't refresh: {error}</p>}
          </section>
        </>
      )}
    </>
  );
}
