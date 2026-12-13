import { randomUUID } from 'node:crypto';

import { test as base, expect, type APIRequestContext } from '@playwright/test';

/** Rows created by the seed (backend/app/api/e2e.py: E2E_SEED_COUNT). */
export const SEEDED_INCIDENTS = 50;

export interface IncidentInput {
  title: string;
  reporter?: string;
  severity?: 'sev1' | 'sev2' | 'sev3' | 'sev4';
  status?: 'open' | 'in_progress' | 'mitigated' | 'resolved' | 'closed';
  service?: string;
  description?: string;
}

export interface Incident extends Required<Pick<IncidentInput, 'title' | 'severity' | 'status'>> {
  id: string;
}

/** A name no other test (or the seed) can produce, so assertions never depend on global state. */
export function uniqueName(prefix: string): string {
  return `${prefix} ${randomUUID().slice(0, 8)}`;
}

export async function createIncident(
  request: APIRequestContext,
  input: IncidentInput,
): Promise<Incident> {
  const response = await request.post('/api/v1/incidents', {
    data: { reporter: 'e2e@tests', severity: 'sev3', ...input },
  });
  expect(response.status(), await response.text()).toBe(201);
  return (await response.json()) as Incident;
}

interface Fixtures {
  /** Wipes the database and reseeds the demo dataset before each test. */
  freshDatabase: void;
}

export const test = base.extend<Fixtures>({
  freshDatabase: [
    async ({ request }, use) => {
      const response = await request.post('/api/v1/__e2e__/reset');
      if (response.status() === 404) {
        throw new Error(
          'The reset route is missing: start the API with E2E_MODE=1 (docker-compose.test.yml).',
        );
      }
      expect(response.status(), await response.text()).toBe(200);
      expect((await response.json()).incidents).toBe(SEEDED_INCIDENTS);
      await use();
    },
    { auto: true },
  ],
});

export { expect };
