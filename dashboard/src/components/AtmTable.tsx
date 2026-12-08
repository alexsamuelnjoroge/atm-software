import { useNavigate } from "react-router-dom";
import type { Alert, Atm } from "../api";
import { dateTime, money, timeAgo, titleCase } from "../format";
import { healthOf, sortByUrgency } from "../status";
import { CashMeter } from "./CashMeter";
import { StatusBadge } from "./StatusBadge";

export function AtmTable({ atms, alertsByAtm }: { atms: Atm[]; alertsByAtm: Map<string, Alert[]> }) {
  const navigate = useNavigate();
  const open = (id: string) => navigate(`/atms/${encodeURIComponent(id)}`);

  return (
    <div className="table-wrap">
      <table className="data-table">
        <thead>
          <tr>
            <th>ATM</th>
            <th>Status</th>
            <th>Cash</th>
            <th className="num">On hand</th>
            <th>Runs out</th>
            <th>Last contact</th>
          </tr>
        </thead>
        <tbody>
          {sortByUrgency(atms, alertsByAtm).map((atm) => (
            <tr
              key={atm.id}
              className="clickable"
              tabIndex={0}
              onClick={() => open(atm.id)}
              onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && open(atm.id)}
            >
              <td>
                <div className="cell-title">{atm.name}</div>
                <div className="muted small">
                  {atm.id} · {titleCase(atm.site_type)}
                </div>
              </td>
              <td>
                <StatusBadge health={healthOf(alertsByAtm.get(atm.id))} />
                {!atm.online && <div className="muted small">Offline</div>}
              </td>
              <td className="meter-cell">
                <CashMeter value={atm.cash_cents} max={atm.capacity_cents} label={`Cash level of ${atm.name}`} />
              </td>
              <td className="num">{money(atm.cash_cents)}</td>
              <td>{atm.predicted_cashout_at ? dateTime(atm.predicted_cashout_at) : <span className="muted">Not soon</span>}</td>
              <td className="muted">{timeAgo(atm.last_seen_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
