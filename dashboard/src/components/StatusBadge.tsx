import { HEALTH_LABEL, type Health } from "../status";

/** Status icon: shape differs per state, so it never relies on color alone. */
export function StatusIcon({ health }: { health: Health }) {
  return (
    <svg className={`status-icon status-${health}`} width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
      {health === "good" && (
        <>
          <circle cx="7" cy="7" r="7" className="status-fill" />
          <path d="M4 7.2l2 2 4-4.2" fill="none" className="status-glyph" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </>
      )}
      {health === "warning" && (
        <>
          <path d="M7 0.8L13.6 12.6H0.4Z" className="status-fill" strokeLinejoin="round" />
          <path d="M7 5v3.6" className="status-glyph" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="7" cy="10.6" r="1" className="status-glyph-dot" />
        </>
      )}
      {health === "critical" && (
        <>
          <path d="M4.1 0.5h5.8l4.1 4.1v5.8l-4.1 4.1H4.1L0 10.4V4.6Z" className="status-fill" />
          <path d="M7 3.6v4" className="status-glyph" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="7" cy="10.2" r="1" className="status-glyph-dot" />
        </>
      )}
    </svg>
  );
}

export function StatusBadge({ health, label }: { health: Health; label?: string }) {
  return (
    <span className="status-badge">
      <StatusIcon health={health} />
      <span>{label ?? HEALTH_LABEL[health]}</span>
    </span>
  );
}
