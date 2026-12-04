import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '../api/client';
import type { Health, Insight, InsightStatus } from '../api/types';
import InsightsPanel from './InsightsPanel';

const BADGE = 'Demo mode: sample AI output';
const LIVE_COPY = 'Generated from the incident description and notes. One current insight per kind.';
const INCIDENT_ID = '11111111-1111-1111-1111-111111111111';

function health(aiMode: 'demo' | 'live'): Health {
  return {
    status: 'ok',
    database: 'ok',
    environment: 'test',
    version: 'test',
    ai_mode: aiMode,
    llm_provider: aiMode === 'demo' ? 'mock' : 'anthropic',
  };
}

function renderPanel() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <InsightsPanel incidentId={INCIDENT_ID} />
    </QueryClientProvider>,
  );
}

function insight(status: InsightStatus): Insight {
  return {
    id: '22222222-2222-2222-2222-222222222222',
    incident_id: INCIDENT_ID,
    kind: 'summary',
    status,
    content: null,
    payload: null,
    model: null,
    error: null,
    created_at: '2026-12-01T10:00:00Z',
    updated_at: '2026-12-01T10:00:00Z',
  };
}

describe('InsightsPanel polling', () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it(
    'polls every 3 seconds while an insight is pending, then stops',
    async () => {
      vi.spyOn(api, 'health').mockResolvedValue(health('demo'));
      const list = vi
        .spyOn(api, 'listInsights')
        .mockResolvedValueOnce([insight('pending')])
        .mockResolvedValue([insight('ready')]);

      renderPanel();

      expect(await screen.findByText('Analysing the timeline…')).toBeTruthy();
      await waitFor(() => expect(list).toHaveBeenCalledTimes(2), { timeout: 5_000 });
      expect(await screen.findByText('Regenerate')).toBeTruthy();

      const callsWhenReady = list.mock.calls.length;
      await new Promise((resolve) => setTimeout(resolve, 3_400));
      expect(list.mock.calls.length).toBe(callsWhenReady);
    },
    15_000,
  );

  it(
    'does not poll when nothing is pending',
    async () => {
      vi.spyOn(api, 'health').mockResolvedValue(health('demo'));
      const list = vi.spyOn(api, 'listInsights').mockResolvedValue([insight('ready')]);

      renderPanel();
      expect(await screen.findByText('Regenerate')).toBeTruthy();

      await new Promise((resolve) => setTimeout(resolve, 3_400));
      expect(list).toHaveBeenCalledTimes(1);
    },
    15_000,
  );
});

describe('InsightsPanel demo-mode badge', () => {
  beforeEach(() => {
    vi.spyOn(api, 'listInsights').mockResolvedValue([]);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('labels offline mock output as sample AI output', async () => {
    vi.spyOn(api, 'health').mockResolvedValue(health('demo'));

    renderPanel();

    expect(await screen.findByText(BADGE)).toBeTruthy();
    expect(screen.getByText(/No LLM provider is configured/)).toBeTruthy();
  });

  it('hides the badge once a real provider is configured', async () => {
    vi.spyOn(api, 'health').mockResolvedValue(health('live'));

    renderPanel();

    expect(await screen.findByText(LIVE_COPY)).toBeTruthy();
    expect(screen.queryByText(BADGE)).toBeNull();
  });
});
