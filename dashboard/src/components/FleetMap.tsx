import { CircleMarker, MapContainer, TileLayer, Tooltip } from "react-leaflet";
import type { LatLngBoundsExpression } from "leaflet";
import { useNavigate } from "react-router-dom";
import type { Alert, Atm } from "../api";
import { money } from "../format";
import { HEALTH_LABEL, HEALTH_RANK, healthOf, type Health } from "../status";
import { StatusBadge } from "./StatusBadge";

const NAIROBI: [number, number] = [-1.2921, 36.8219];

export function FleetMap({ atms, alertsByAtm }: { atms: Atm[]; alertsByAtm: Map<string, Alert[]> }) {
  const navigate = useNavigate();
  const located = atms.filter((a) => a.latitude != null && a.longitude != null);

  // Only read on first render: the map keeps the operator's pan/zoom after that.
  const bounds: LatLngBoundsExpression | undefined =
    located.length >= 2 ? located.map((a) => [a.latitude!, a.longitude!] as [number, number]) : undefined;

  // Draw critical markers last so they sit on top.
  const ordered = [...located].sort(
    (a, b) => HEALTH_RANK[healthOf(alertsByAtm.get(b.id))] - HEALTH_RANK[healthOf(alertsByAtm.get(a.id))],
  );

  return (
    <div className="map-wrap">
      <MapContainer
        className="map"
        bounds={bounds}
        boundsOptions={{ padding: [32, 32] }}
        center={bounds ? undefined : located[0] ? [located[0].latitude!, located[0].longitude!] : NAIROBI}
        zoom={bounds ? undefined : 11}
        scrollWheelZoom={false}
      >
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        {ordered.map((atm) => {
          const health: Health = healthOf(alertsByAtm.get(atm.id));
          return (
            <CircleMarker
              key={atm.id}
              center={[atm.latitude!, atm.longitude!]}
              radius={7}
              pathOptions={{ className: `map-marker marker-${health}`, weight: 2, fillOpacity: 1 }}
              eventHandlers={{ click: () => navigate(`/atms/${encodeURIComponent(atm.id)}`) }}
            >
              <Tooltip direction="top" offset={[0, -6]}>
                <strong>{atm.name}</strong>
                <br />
                {HEALTH_LABEL[health]} · {money(atm.cash_cents)}
                {!atm.online && " · Offline"}
              </Tooltip>
            </CircleMarker>
          );
        })}
      </MapContainer>
      <div className="map-legend" aria-label="Map legend">
        <StatusBadge health="good" label="OK" />
        <StatusBadge health="warning" label="Warning" />
        <StatusBadge health="critical" label="Critical" />
      </div>
    </div>
  );
}
