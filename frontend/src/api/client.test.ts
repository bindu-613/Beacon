import { afterEach, describe, expect, it, vi } from 'vitest';

import { api, ApiError, newRequestId } from './client';

function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json', ...headers },
  });
}

function sentRequestId(fetchMock: ReturnType<typeof vi.fn>): string {
  const init = fetchMock.mock.calls[0][1] as RequestInit;
  return (init.headers as Record<string, string>)['X-Request-ID'];
}

describe('request IDs', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('sends a fresh X-Request-ID with every call', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => jsonResponse(200, { items: [], total: 0, limit: 25, offset: 0 }));
    vi.stubGlobal('fetch', fetchMock);

    await api.listIncidents();
    await api.listIncidents();

    const first = (fetchMock.mock.calls[0][1] as RequestInit).headers as Record<string, string>;
    const second = (fetchMock.mock.calls[1][1] as RequestInit).headers as Record<string, string>;
    expect(first['X-Request-ID']).toMatch(/^[0-9a-f-]{32,36}$/);
    expect(first['X-Request-ID']).not.toBe(second['X-Request-ID']);
  });

  it('puts the request ID from the error body on the ApiError', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse(404, { detail: 'Incident x not found', code: 'incident_not_found', request_id: 'srv-123' }),
      ),
    );

    const error = await api.getIncident('x').catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).requestId).toBe('srv-123');
    expect((error as ApiError).message).toBe('Incident x not found');
  });

  it('falls back to the response header, then to the ID it sent', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('<html>bad gateway</html>', { status: 502, headers: { 'X-Request-ID': 'hdr-9' } })));
    const fromHeader = (await api.stats().catch((e: unknown) => e)) as ApiError;
    expect(fromHeader.requestId).toBe('hdr-9');

    const fetchMock = vi.fn().mockResolvedValue(new Response('', { status: 503 }));
    vi.stubGlobal('fetch', fetchMock);
    const fromClient = (await api.stats().catch((e: unknown) => e)) as ApiError;
    expect(fromClient.requestId).toBe(sentRequestId(fetchMock));
  });

  it('keeps the request ID when the API cannot be reached', async () => {
    const fetchMock = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'));
    vi.stubGlobal('fetch', fetchMock);

    const error = (await api.stats().catch((e: unknown) => e)) as ApiError;
    expect(error.code).toBe('network_error');
    expect(error.requestId).toBe(sentRequestId(fetchMock));
  });

  it('generates IDs without crypto.randomUUID (plain-HTTP hosts)', () => {
    const original = crypto.randomUUID;
    Object.defineProperty(crypto, 'randomUUID', { value: undefined, configurable: true });
    try {
      expect(newRequestId()).toMatch(/^[0-9a-f]{32}$/);
    } finally {
      Object.defineProperty(crypto, 'randomUUID', { value: original, configurable: true });
    }
  });
});
