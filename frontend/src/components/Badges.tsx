import type { IncidentStatus, Severity } from '../api/types';
import { label } from '../lib/format';

export function SeverityBadge({ severity }: { severity: Severity }) {
  return <span className={`pill severity-${severity}`}>{severity.toUpperCase()}</span>;
}

export function StatusBadge({ status }: { status: IncidentStatus }) {
  return <span className={`pill status-${status}`}>{label(status)}</span>;
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="empty-state">
      <p className="empty-title">{title}</p>
      {hint ? <p className="muted">{hint}</p> : null}
    </div>
  );
}

export function ErrorNote({ message }: { message: string }) {
  return (
    <p className="error-note" role="alert">
      {message}
    </p>
  );
}
