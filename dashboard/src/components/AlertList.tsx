import { Link } from "react-router-dom";
import type { Alert, Atm } from "../api";
import { timeAgo } from "../format";
import { ALERT_KIND_LABEL } from "../status";
import { StatusBadge } from "./StatusBadge";

interface Props {
  alerts: Alert[];
  atmsById?: Map<string, Atm>;
  emptyText?: string;
}

export function AlertList({ alerts, atmsById, emptyText = "No open alerts." }: Props) {
  if (!alerts.length) return <p className="muted">{emptyText}</p>;
  return (
    <ul className="alert-list">
      {alerts.map((a) => (
        <li key={a.id} className={a.resolved_at ? "resolved" : undefined}>
          <div className="alert-head">
            <StatusBadge health={a.resolved_at ? "good" : a.severity} label={ALERT_KIND_LABEL[a.kind] ?? a.kind} />
            <span className="muted small">
              {a.resolved_at ? `Resolved ${timeAgo(a.resolved_at)}` : `Since ${timeAgo(a.created_at)}`}
            </span>
          </div>
          {atmsById && (
            <Link className="alert-atm" to={`/atms/${encodeURIComponent(a.atm_id)}`}>
              {atmsById.get(a.atm_id)?.name ?? a.atm_id}
            </Link>
          )}
          <div className="alert-message">{a.message}</div>
        </li>
      ))}
    </ul>
  );
}
