export type Severity = 'sev1' | 'sev2' | 'sev3' | 'sev4';
export type IncidentStatus = 'open' | 'in_progress' | 'mitigated' | 'resolved' | 'closed';
export type NoteType = 'update' | 'comment' | 'system';
export type InsightKind = 'summary' | 'root_cause';
export type InsightStatus = 'pending' | 'ready' | 'failed';

export const SEVERITIES: Severity[] = ['sev1', 'sev2', 'sev3', 'sev4'];
export const STATUSES: IncidentStatus[] = [
  'open',
  'in_progress',
  'mitigated',
  'resolved',
  'closed',
];
export const NOTE_TYPES: NoteType[] = ['comment', 'update', 'system'];

export interface Incident {
  id: string;
  title: string;
  description: string | null;
  severity: Severity;
  status: IncidentStatus;
  service: string | null;
  reporter: string;
  assignee: string | null;
  started_at: string;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Note {
  id: string;
  incident_id: string;
  author: string;
  body: string;
  note_type: NoteType;
  created_at: string;
  updated_at: string;
}

export interface IncidentDetail extends Incident {
  notes: Note[];
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface IncidentStats {
  total: number;
  by_status: Record<IncidentStatus, number>;
  by_severity: Record<Severity, number>;
}

export interface SummaryPayload {
  summary: string;
  key_points: string[];
}

export interface RootCausePayload {
  likely_cause: string;
  confidence: number;
  evidence: string[];
  next_steps: string[];
}

export interface Insight {
  id: string;
  incident_id: string;
  kind: InsightKind;
  status: InsightStatus;
  content: string | null;
  payload: SummaryPayload | RootCausePayload | null;
  model: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface Health {
  status: string;
  database: string;
  environment: string;
  version: string;
  ai_mode: 'demo' | 'live';
  llm_provider: string;
}

export interface IncidentFilters {
  severity?: Severity;
  status?: IncidentStatus;
  q?: string;
  service?: string;
  limit?: number;
  offset?: number;
}

export interface IncidentInput {
  title: string;
  description?: string | null;
  severity: Severity;
  status: IncidentStatus;
  service?: string | null;
  reporter: string;
  assignee?: string | null;
  started_at?: string | null;
}

export interface NoteInput {
  body: string;
  author: string;
  note_type: NoteType;
}
