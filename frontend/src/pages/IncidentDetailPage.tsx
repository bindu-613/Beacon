import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';

import { useIncident, useUpdateIncident } from '../api/hooks';
import { SEVERITIES, STATUSES, type IncidentStatus, type Severity } from '../api/types';
import { ErrorNote, SeverityBadge, StatusBadge } from '../components/Badges';
import InsightsPanel from '../components/InsightsPanel';
import NotesPanel from '../components/NotesPanel';
import { durationLabel, formatDateTime, label } from '../lib/format';

export default function IncidentDetailPage() {
  const { incidentId } = useParams<{ incidentId: string }>();
  const navigate = useNavigate();
  const incidentQuery = useIncident(incidentId);
  const updateIncident = useUpdateIncident(incidentId ?? '');
  const [saveError, setSaveError] = useState<string | null>(null);
  const [slowLoad, setSlowLoad] = useState(false);
  useEffect(() => {
    if (!incidentQuery.isLoading) {
      setSlowLoad(false);
      return;
    }
    const timer = window.setTimeout(() => setSlowLoad(true), 4000);
    return () => window.clearTimeout(timer);
  }, [incidentQuery.isLoading]);

  if (incidentQuery.isLoading) {
    return slowLoad ? (
      <p className="muted">
        The demo server is waking up, this can take up to a minute.
      </p>
    ) : (
      <p className="muted">Loading incident…</p>
    );
  }

  if (incidentQuery.isError || !incidentQuery.data) {
    return (
      <div className="stack">
        <ErrorNote
          message={
            incidentQuery.error instanceof Error
              ? incidentQuery.error.message
              : 'Incident could not be loaded'
          }
        />
        <Link className="button ghost" to="/incidents">
          Back to incidents
        </Link>
      </div>
    );
  }

  const incident = incidentQuery.data;

  function patch(next: { severity?: Severity; status?: IncidentStatus }) {
    setSaveError(null);
    updateIncident.mutate(next, {
      onError: (error) => {
        setSaveError(error instanceof Error ? error.message : 'Update failed');
      },
    });
  }

  return (
    <div className="stack">
      <nav className="crumbs">
        <button type="button" className="link-button" onClick={() => navigate('/incidents')}>
          ← Incidents
        </button>
        <span className="mono muted">{incident.id.slice(0, 8)}</span>
      </nav>

      <section className="page-head">
        <div className="stack-tight">
          <div className="badge-row">
            <SeverityBadge severity={incident.severity} testId="incident-severity" />
            <StatusBadge status={incident.status} testId="incident-status" />
            <span className="muted">
              {durationLabel(incident.status, incident.started_at, incident.resolved_at)}
            </span>
          </div>
          <h1 data-testid="incident-title">{incident.title}</h1>
          <p className="muted">
            {incident.service ? <span className="mono">{incident.service}</span> : 'No service'} ·{' '}
            reported by {incident.reporter} · started {formatDateTime(incident.started_at)}
          </p>
        </div>

        <div className="control-row">
          <label className="field">
            <span>Severity</span>
            <select
              data-testid="severity-select"
              value={incident.severity}
              disabled={updateIncident.isPending}
              onChange={(event) => patch({ severity: event.target.value as Severity })}
            >
              {SEVERITIES.map((value) => (
                <option key={value} value={value}>
                  {value.toUpperCase()}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Status</span>
            <select
              data-testid="status-select"
              value={incident.status}
              disabled={updateIncident.isPending}
              onChange={(event) => patch({ status: event.target.value as IncidentStatus })}
            >
              {STATUSES.map((value) => (
                <option key={value} value={value}>
                  {label(value)}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      {saveError && <ErrorNote message={saveError} />}

      <div className="detail-grid">
        <div className="stack">
          <section className="card">
            <header className="card-head">
              <h2>Description</h2>
            </header>
            <p className={incident.description ? 'prose' : 'muted'}>
              {incident.description ?? 'No description was recorded.'}
            </p>
            <dl className="meta-grid">
              <div>
                <dt>Assignee</dt>
                <dd title={incident.assignee ?? 'Unassigned'}>
                  {incident.assignee ?? 'Unassigned'}
                </dd>
              </div>
              <div>
                <dt>Reporter</dt>
                <dd title={incident.reporter}>{incident.reporter}</dd>
              </div>
              <div>
                <dt>Resolved</dt>
                <dd title={incident.resolved_at ? formatDateTime(incident.resolved_at) : 'Not resolved'}>
                  {incident.resolved_at ? formatDateTime(incident.resolved_at) : 'Not resolved'}
                </dd>
              </div>
              <div>
                <dt>Last update</dt>
                <dd title={formatDateTime(incident.updated_at)}>
                  {formatDateTime(incident.updated_at)}
                </dd>
              </div>
            </dl>
          </section>

          <NotesPanel incidentId={incident.id} notes={incident.notes} />
        </div>

        <InsightsPanel incidentId={incident.id} />
      </div>
    </div>
  );
}
