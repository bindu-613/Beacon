import type { IncidentStatus, Severity } from '../api/types';
import { label } from '../lib/format';

export function SeverityBadge({ severity, testId }: { severity: Severity; testId?: string }) {
  return <span className={`pill severity-${severity}`} data-testid={testId}>{severity.toUpperCase()}</span>;
}

export function StatusBadge({ status, testId }: { status: IncidentStatus; testId?: string }) {
  return <span className={`pill status-${status}`} data-testid={testId}>{label(status)}</span>;
}

export function EmptyState({ title, hint }: { title: string; hint?: string }) {
  return (
    <div className="empty-state" data-testid="empty-state">
      <p className="empty-title">{title}</p>
      {hint ? <p className="muted">{hint}</p> : null}
    </div>
  );
}

export function ErrorNote({ message, requestId }: { message: string; requestId?: string | null }) {
  return (
    <p className="error-note" role="alert">
      {message}
      {requestId ? (
        <span className="error-request-id" data-testid="error-request-id">
          Request ID: <code>{requestId}</code>
        </span>
      ) : null}
    </p>
  );
}
