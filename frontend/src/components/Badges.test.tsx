import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import { toErrorInfo } from '../lib/errors';
import { ErrorNote } from './Badges';

describe('ErrorNote', () => {
  afterEach(cleanup);

  it('shows the request ID of a failed API call', () => {
    const error = new ApiError(500, 'Internal server error', 'internal_error', 'req-abc');
    render(<ErrorNote {...toErrorInfo(error, 'fallback')} />);

    expect(screen.getByRole('alert').textContent).toContain('Internal server error');
    expect(screen.getByTestId('error-request-id').textContent).toBe('Request ID: req-abc');
  });

  it('leaves the ID out when there is none', () => {
    render(<ErrorNote {...toErrorInfo(new Error('boom'), 'fallback')} />);
    expect(screen.getByRole('alert').textContent).toBe('boom');
    expect(screen.queryByTestId('error-request-id')).toBeNull();
  });

  it('uses the fallback for values that are not errors', () => {
    expect(toErrorInfo('nope', 'Could not add note')).toEqual({
      message: 'Could not add note',
      requestId: null,
    });
  });
});
