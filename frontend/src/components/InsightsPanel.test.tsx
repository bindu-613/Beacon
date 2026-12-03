import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '../api/client';
import type { Health } from '../api/types';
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
