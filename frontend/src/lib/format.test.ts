import { afterEach, describe, expect, it, vi } from 'vitest';

import { durationLabel } from './format';

const STARTED = '2026-12-01T10:00:00Z';
const RESOLVED = '2026-12-01T13:00:00Z';

describe('durationLabel', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('says Open for while an incident is still live', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(RESOLVED));

    expect(durationLabel('open', STARTED, null)).toBe('Open for 3h 0m');
    expect(durationLabel('in_progress', STARTED, null)).toBe('Open for 3h 0m');
  });

  it('still says Open for a mitigated incident that is not resolved', () => {
    expect(durationLabel('mitigated', STARTED, RESOLVED)).toBe('Open for 3h 0m');
  });

  it('says Resolved after once the incident is resolved or closed', () => {
    expect(durationLabel('resolved', STARTED, RESOLVED)).toBe('Resolved after 3h 0m');
    expect(durationLabel('closed', STARTED, RESOLVED)).toBe('Resolved after 3h 0m');
  });

  it('measures from resolved_at, not from now, when resolved', () => {
    const later = '2026-12-01T15:30:00Z';
    expect(durationLabel('resolved', STARTED, later)).toBe('Resolved after 5h 30m');
  });
});
