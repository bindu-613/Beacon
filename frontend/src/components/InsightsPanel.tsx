import {
  useDeleteInsight,
  useGenerateInsight,
  useHealth,
  useInsights,
} from '../api/hooks';
import type {
  Insight,
  InsightKind,
  RootCausePayload,
  SummaryPayload,
} from '../api/types';
import { ErrorNote } from './Badges';

interface Props {
  incidentId: string;
}

const DEMO_BADGE = 'Demo mode: sample AI output';

const COPY: Record<InsightKind, { title: string; blurb: string; cta: string }> = {
  summary: {
    title: 'AI summary',
    blurb: 'A short read on what broke and where it stands.',
    cta: 'Summarise',
  },
  root_cause: {
    title: 'Root cause analysis',
    blurb: 'Probable cause, confidence, evidence and next steps.',
    cta: 'Analyse',
  },
};

export default function InsightsPanel({ incidentId }: Props) {
  const insightsQuery = useInsights(incidentId);
  const generate = useGenerateInsight(incidentId);
  const remove = useDeleteInsight(incidentId);
  const health = useHealth();

  const insights = insightsQuery.data ?? [];
  const pendingKind = generate.isPending ? generate.variables : null;
  const demoMode = health.data?.ai_mode === 'demo';

  return (
    <aside className="stack">
      <section className="card insights-head">
        <div className="card-head">
          <h2>AI insights</h2>
          {demoMode && <span className="pill demo" data-testid="demo-badge">{DEMO_BADGE}</span>}
        </div>
        <p className="muted">
          {demoMode
            ? 'No LLM provider is configured: the panels below are sample output assembled offline from the incident fields, not a model analysis. The public demo runs in demo mode.'
            : 'Generated from the incident description and notes. One current insight per kind.'}
        </p>
        {generate.isError && (
          <ErrorNote
            message={generate.error instanceof Error ? generate.error.message : 'Generation failed'}
          />
        )}
      </section>

      {insightsQuery.isLoading ? (
        <p className="muted">Loading insights…</p>
      ) : (
        (Object.keys(COPY) as InsightKind[]).map((kind) => (
          <InsightCard
            key={kind}
            kind={kind}
            insight={insights.find((item) => item.kind === kind)}
            busy={pendingKind === kind}
            deleting={remove.isPending}
            onGenerate={() => generate.mutate(kind)}
            onDelete={(id) => remove.mutate(id)}
          />
        ))
      )}
    </aside>
  );
}

interface CardProps {
  kind: InsightKind;
  insight: Insight | undefined;
  busy: boolean;
  deleting: boolean;
  onGenerate: () => void;
  onDelete: (id: string) => void;
}

function InsightCard({ kind, insight, busy, deleting, onGenerate, onDelete }: CardProps) {
  const copy = COPY[kind];
  const ready = insight?.status === 'ready';
  const failed = insight?.status === 'failed';

  return (
    <section
      className={`card insight-card ${ready ? 'ready' : ''}`}
      data-testid={`insight-${kind}`}
      data-status={insight?.status ?? 'none'}
    >
      <header className="card-head">
        <div>
          <h3>{copy.title}</h3>
          <p className="muted small">{copy.blurb}</p>
        </div>
        <div className="insight-actions">
          {insight && (
            <button
              type="button"
              className="button ghost small"
              disabled={deleting}
              onClick={() => onDelete(insight.id)}
              aria-label={`Delete ${copy.title}`}
            >
              Delete
            </button>
          )}
          <button
            type="button"
            className="button small"
            data-testid={`insight-generate-${kind}`}
            onClick={onGenerate}
            disabled={busy}
          >
            {busy ? 'Working…' : ready ? 'Regenerate' : copy.cta}
          </button>
        </div>
      </header>

      {!insight && <p className="muted small">Nothing generated yet.</p>}

      {insight?.status === 'pending' && (
        <p className="muted small pulse">Analysing the timeline…</p>
      )}

      {failed && (
        <div className="stack-tight">
          <ErrorNote message={insight.error ?? 'Generation failed'} />
          <p className="muted small">The failure is stored with the insight; retry when ready.</p>
        </div>
      )}

      {ready && kind === 'summary' && insight.payload && (
        <SummaryBody payload={insight.payload as SummaryPayload} />
      )}

      {ready && kind === 'root_cause' && insight.payload && (
        <RootCauseBody payload={insight.payload as RootCausePayload} />
      )}

      {ready && insight.model && (
        <footer className="insight-foot muted small" data-testid={`insight-footer-${kind}`}>
          {insight.model === 'mock-local'
            ? 'sample output · mock-local (no model was called)'
            : insight.model}
        </footer>
      )}
    </section>
  );
}

function SummaryBody({ payload }: { payload: SummaryPayload }) {
  return (
    <div className="stack-tight">
      <p className="prose">{payload.summary}</p>
      {payload.key_points.length > 0 && (
        <ul className="bullet-list">
          {payload.key_points.map((point) => (
            <li key={point}>{point}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function RootCauseBody({ payload }: { payload: RootCausePayload }) {
  const percent = Math.round(payload.confidence * 100);

  return (
    <div className="stack-tight">
      <div className="confidence">
        <span className="muted small">Confidence</span>
        <div className="meter" role="meter" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}>
          <span style={{ width: `${percent}%` }} />
        </div>
        <span className="mono small">{percent}%</span>
      </div>

      <p className="prose">{payload.likely_cause}</p>

      {payload.evidence.length > 0 && (
        <>
          <h4 className="section-label">Evidence</h4>
          <ul className="bullet-list">
            {payload.evidence.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </>
      )}

      {payload.next_steps.length > 0 && (
        <>
          <h4 className="section-label">Next steps</h4>
          <ol className="step-list">
            {payload.next_steps.map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
        </>
      )}
    </div>
  );
}
