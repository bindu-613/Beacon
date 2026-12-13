import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { useIncidents, useStats } from '../api/hooks';
import {
  SEVERITIES,
  STATUSES,
  type IncidentStatus,
  type Severity,
} from '../api/types';
import { EmptyState, ErrorNote, SeverityBadge, StatusBadge } from '../components/Badges';
import { label, timeAgo } from '../lib/format';

const PAGE_SIZE = 25;

export default function IncidentListPage() {
  const [params, setParams] = useSearchParams();

  const severity = (params.get('severity') ?? '') as Severity | '';
  const status = (params.get('status') ?? '') as IncidentStatus | '';
  const q = params.get('q') ?? '';
  const offset = Number(params.get('offset') ?? '0') || 0;

  const [search, setSearch] = useState(q);
  // Render's free tier can take ~30-60s to wake; surface that after a short delay
  // instead of a bare spinner so the user knows the demo is loading, not broken.
  const [slowLoad, setSlowLoad] = useState(false);
  useEffect(() => setSearch(q), [q]);

  useEffect(() => {
    if (search === q) return;
    const timer = window.setTimeout(() => {
      updateParams({ q: search || null });
    }, 350);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  function updateParams(next: Record<string, string | null>) {
    const merged = new URLSearchParams(params);
    for (const [key, value] of Object.entries(next)) {
      if (value) merged.set(key, value);
      else merged.delete(key);
    }
    if (!('offset' in next)) merged.delete('offset');
    setParams(merged, { replace: true });
  }

  const filters = {
    severity: severity || undefined,
    status: status || undefined,
    q: q || undefined,
    limit: PAGE_SIZE,
    offset,
  };

  const incidentsQuery = useIncidents(filters);
  useEffect(() => {
    if (!incidentsQuery.isLoading) {
      setSlowLoad(false);
      return;
    }
    const timer = window.setTimeout(() => setSlowLoad(true), 4000);
    return () => window.clearTimeout(timer);
  }, [incidentsQuery.isLoading]);
  const statsQuery = useStats();
  const stats = statsQuery.data;

  const active = stats
    ? stats.by_status.open + stats.by_status.in_progress + stats.by_status.mitigated
    : null;

  return (
    <div className="stack">
      <section className="page-head">
        <div>
          <p className="eyebrow">Operations</p>
          <h1>Incidents</h1>
          <p className="muted">
            Track what broke, who is on it, and what the timeline says.
          </p>
        </div>
        <Link className="button primary" to="/incidents/new">
          Report incident
        </Link>
      </section>

      <section className="stat-grid">
        <article className="stat">
          <span className="stat-label">Total</span>
          <strong className="stat-value">{stats ? stats.total : '—'}</strong>
        </article>
        <article className="stat">
          <span className="stat-label">Active</span>
          <strong className="stat-value">{active ?? '—'}</strong>
        </article>
        <article className="stat stat-critical">
          <span className="stat-label">Sev1 + Sev2</span>
          <strong className="stat-value">
            {stats ? stats.by_severity.sev1 + stats.by_severity.sev2 : '—'}
          </strong>
        </article>
        <article className="stat">
          <span className="stat-label">Resolved</span>
          <strong className="stat-value">{stats ? stats.by_status.resolved : '—'}</strong>
        </article>
      </section>

      <section className="card filters">
        <label className="field grow">
          <span>Search</span>
          <input
            type="search"
            data-testid="incident-search"
            placeholder="Title or description…"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
        <label className="field">
          <span>Severity</span>
          <select
            data-testid="filter-severity"
            value={severity}
            onChange={(event) => updateParams({ severity: event.target.value || null })}
          >
            <option value="">Any</option>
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
            data-testid="filter-status"
            value={status}
            onChange={(event) => updateParams({ status: event.target.value || null })}
          >
            <option value="">Any</option>
            {STATUSES.map((value) => (
              <option key={value} value={value}>
                {label(value)}
              </option>
            ))}
          </select>
        </label>
        {(severity || status || q) && (
          <button
            type="button"
            className="button ghost"
            data-testid="filter-clear"
            onClick={() => updateParams({ severity: null, status: null, q: null })}
          >
            Clear
          </button>
        )}
      </section>

      {incidentsQuery.isError && (
        <ErrorNote
          message={
            incidentsQuery.error instanceof Error
              ? incidentsQuery.error.message
              : 'Failed to load incidents'
          }
        />
      )}

      <section className="card table-card">
        {incidentsQuery.isLoading ? (
          slowLoad ? (
            <p className="muted pad">
              The demo server is waking up, this can take up to a minute.
            </p>
          ) : (
            <p className="muted pad">Loading incidents…</p>
          )
        ) : incidentsQuery.data && incidentsQuery.data.items.length > 0 ? (
          <>
            <table className="incident-table">
              <thead>
                <tr>
                  <th>Severity</th>
                  <th>Incident</th>
                  <th>Status</th>
                  <th>Service</th>
                  <th>Assignee</th>
                  <th>Updated</th>
                </tr>
              </thead>
              <tbody>
                {incidentsQuery.data.items.map((incident) => (
                  <tr key={incident.id} data-testid="incident-row">
                    <td>
                      <SeverityBadge severity={incident.severity} testId="row-severity" />
                    </td>
                    <td>
                      <Link className="row-link" to={`/incidents/${incident.id}`}>
                        {incident.title}
                      </Link>
                      <span className="row-meta">{incident.reporter} reported</span>
                    </td>
                    <td>
                      <StatusBadge status={incident.status} testId="row-status" />
                    </td>
                    <td className="mono">{incident.service ?? '—'}</td>
                    <td>{incident.assignee ?? <span className="muted">Unassigned</span>}</td>
                    <td className="muted">{timeAgo(incident.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <footer className="pagination">
              <span className="muted" data-testid="incident-range">
                {offset + 1}–{offset + incidentsQuery.data.items.length} of{' '}
                {incidentsQuery.data.total}
              </span>
              <div className="pagination-actions">
                <button
                  type="button"
                  className="button ghost"
                  disabled={offset === 0}
                  onClick={() => updateParams({ offset: String(Math.max(0, offset - PAGE_SIZE)) })}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="button ghost"
                  disabled={offset + PAGE_SIZE >= incidentsQuery.data.total}
                  onClick={() => updateParams({ offset: String(offset + PAGE_SIZE) })}
                >
                  Next
                </button>
              </div>
            </footer>
          </>
        ) : (
          <EmptyState
            title="No incidents match those filters"
            hint="Try clearing the search or widening the severity filter."
          />
        )}
      </section>
    </div>
  );
}
