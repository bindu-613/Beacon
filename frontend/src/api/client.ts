import type {
  Health,
  Incident,
  IncidentDetail,
  IncidentFilters,
  IncidentInput,
  IncidentStats,
  Insight,
  InsightKind,
  Note,
  NoteInput,
  Page,
  Severity,
  IncidentStatus,
} from './types';

const API_PREFIX = '/api/v1';
const REQUEST_ID_HEADER = 'X-Request-ID';

/**
 * A request ID for every call. The API echoes a caller-supplied ID, so the one
 * shown in an error matches the server's log line, and a request that never
 * reached the server (network error) still has an ID to quote.
 * crypto.randomUUID needs a secure context, so plain-HTTP hosts fall back.
 */
export function newRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;

  constructor(status: number, message: string, code: string, requestId: string | null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
}

interface ErrorBody {
  detail?: unknown;
  code?: unknown;
  request_id?: unknown;
}

function detailMessage(detail: unknown, fallback: string): string {
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const parts = detail.map((entry) => {
      if (entry && typeof entry === 'object' && 'msg' in entry) {
        const record = entry as { msg?: unknown; loc?: unknown };
        const loc = Array.isArray(record.loc) ? record.loc.filter((p) => p !== 'body').join('.') : '';
        return loc ? `${loc}: ${String(record.msg)}` : String(record.msg);
      }
      return String(entry);
    });
    if (parts.length > 0) return parts.join('; ');
  }
  return fallback;
}

async function request<T>(path: string, init?: RequestInit, prefix = API_PREFIX): Promise<T> {
  const requestId = newRequestId();
  let response: Response;
  try {
    response = await fetch(`${prefix}${path}`, {
      ...init,
      headers: {
        'content-type': 'application/json',
        [REQUEST_ID_HEADER]: requestId,
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      0,
      'Cannot reach the API. Is the backend running on port 8000?',
      'network_error',
      requestId,
    );
  }

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  let body: unknown = null;
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = null;
    }
  }

  if (!response.ok) {
    const errorBody = (body ?? {}) as ErrorBody;
    throw new ApiError(
      response.status,
      detailMessage(errorBody.detail, `Request failed with status ${response.status}`),
      typeof errorBody.code === 'string' ? errorBody.code : 'request_failed',
      typeof errorBody.request_id === 'string'
        ? errorBody.request_id
        : response.headers.get(REQUEST_ID_HEADER) ?? requestId,
    );
  }

  return body as T;
}

function toQuery(params: Record<string, string | number | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === '') continue;
    search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `?${query}` : '';
}

export const api = {
  // /health lives outside the /api/v1 prefix.
  health: (): Promise<Health> => request<Health>('/health', undefined, ''),

  stats: (): Promise<IncidentStats> => request<IncidentStats>('/incidents/stats'),

  listIncidents: (filters: IncidentFilters = {}): Promise<Page<Incident>> =>
    request<Page<Incident>>(`/incidents${toQuery({ ...filters })}`),

  getIncident: (id: string): Promise<IncidentDetail> =>
    request<IncidentDetail>(`/incidents/${id}?include=notes`),

  createIncident: (input: IncidentInput): Promise<Incident> =>
    request<Incident>('/incidents', { method: 'POST', body: JSON.stringify(input) }),

  updateIncident: (
    id: string,
    patch: Partial<Pick<Incident, 'title' | 'description' | 'severity' | 'status' | 'service' | 'assignee'>>,
  ): Promise<Incident> =>
    request<Incident>(`/incidents/${id}`, { method: 'PATCH', body: JSON.stringify(patch) }),

  listNotes: (incidentId: string): Promise<Page<Note>> =>
    request<Page<Note>>(`/incidents/${incidentId}/notes?limit=100`),

  createNote: (incidentId: string, input: NoteInput): Promise<Note> =>
    request<Note>(`/incidents/${incidentId}/notes`, {
      method: 'POST',
      body: JSON.stringify(input),
    }),

  listInsights: (incidentId: string): Promise<Insight[]> =>
    request<Insight[]>(`/incidents/${incidentId}/insights`),

  generateInsight: (incidentId: string, kind: InsightKind): Promise<Insight> =>
    request<Insight>(`/incidents/${incidentId}/insights`, {
      method: 'POST',
      body: JSON.stringify({ kind }),
    }),

  deleteInsight: (incidentId: string, insightId: string): Promise<void> =>
    request<void>(`/incidents/${incidentId}/insights/${insightId}`, { method: 'DELETE' }),
};

export type { Severity, IncidentStatus };
