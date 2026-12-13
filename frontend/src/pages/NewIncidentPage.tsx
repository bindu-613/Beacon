import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';

import { useCreateIncident } from '../api/hooks';
import { SEVERITIES, STATUSES, type IncidentStatus, type Severity } from '../api/types';
import { ErrorNote } from '../components/Badges';
import { toErrorInfo, type ErrorInfo } from '../lib/errors';
import { label } from '../lib/format';

export default function NewIncidentPage() {
  const navigate = useNavigate();
  const createIncident = useCreateIncident();

  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [severity, setSeverity] = useState<Severity>('sev3');
  const [status, setStatus] = useState<IncidentStatus>('open');
  const [service, setService] = useState('');
  const [reporter, setReporter] = useState('');
  const [assignee, setAssignee] = useState('');
  const [error, setError] = useState<ErrorInfo | null>(null);

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);

    createIncident.mutate(
      {
        title: title.trim(),
        description: description.trim() || null,
        severity,
        status,
        service: service.trim() || null,
        reporter: reporter.trim(),
        assignee: assignee.trim() || null,
      },
      {
        onSuccess: (incident) => navigate(`/incidents/${incident.id}`),
        onError: (mutationError) => {
          setError(toErrorInfo(mutationError, 'Could not create incident'));
        },
      },
    );
  }

  return (
    <div className="stack narrow">
      <nav className="crumbs">
        <Link className="link-button" to="/incidents">
          ← Incidents
        </Link>
      </nav>

      <section className="page-head">
        <div>
          <p className="eyebrow">New</p>
          <h1>Report an incident</h1>
          <p className="muted">Capture what is broken now; details can be added as notes.</p>
        </div>
      </section>

      <form className="card form-grid" onSubmit={onSubmit}>
        <label className="field span-2">
          <span>Title</span>
          <input
            required
            minLength={3}
            maxLength={200}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Checkout requests timing out"
          />
        </label>

        <label className="field span-2">
          <span>Description</span>
          <textarea
            rows={5}
            maxLength={20000}
            value={description}
            onChange={(event) => setDescription(event.target.value)}
            placeholder="What is the user-visible impact? What changed recently?"
          />
        </label>

        <label className="field">
          <span>Severity</span>
          <select value={severity} onChange={(event) => setSeverity(event.target.value as Severity)}>
            {SEVERITIES.map((value) => (
              <option key={value} value={value}>
                {value.toUpperCase()}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>Status</span>
          <select value={status} onChange={(event) => setStatus(event.target.value as IncidentStatus)}>
            {STATUSES.map((value) => (
              <option key={value} value={value}>
                {label(value)}
              </option>
            ))}
          </select>
        </label>

        <label className="field">
          <span>Service</span>
          <input
            maxLength={100}
            value={service}
            onChange={(event) => setService(event.target.value)}
            placeholder="core-api"
          />
        </label>

        <label className="field">
          <span>Reporter</span>
          <input
            required
            maxLength={120}
            value={reporter}
            onChange={(event) => setReporter(event.target.value)}
            placeholder="dana.whitfield"
          />
        </label>

        <label className="field span-2">
          <span>Assignee (optional)</span>
          <input
            maxLength={120}
            value={assignee}
            onChange={(event) => setAssignee(event.target.value)}
            placeholder="alex.chen"
          />
        </label>

        {error && (
          <div className="span-2">
            <ErrorNote {...error} />
          </div>
        )}

        <div className="form-actions span-2">
          <Link className="button ghost" to="/incidents">
            Cancel
          </Link>
          <button className="button primary" type="submit" disabled={createIncident.isPending}>
            {createIncident.isPending ? 'Creating…' : 'Create incident'}
          </button>
        </div>
      </form>
    </div>
  );
}
