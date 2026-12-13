import { createIncident, expect, test, uniqueName } from './fixtures';

const DEMO_LABEL = 'Demo mode: sample AI output';

test.describe('AI insights (offline demo mode)', () => {
  test('labels the panel as demo output', async ({ page, request }) => {
    const incident = await createIncident(request, { title: uniqueName('Demo label check') });
    await page.goto(`/incidents/${incident.id}`);

    await expect(page.getByTestId('demo-badge')).toHaveText(DEMO_LABEL);
  });

  test('generates and regenerates a summary', async ({ page, request }) => {
    const incident = await createIncident(request, {
      title: uniqueName('Checkout API timeouts'),
      service: 'checkout-api',
      description:
        'Checkout requests fail with ERR_DB_TIMEOUT after 30s. The orders-db connection pool is saturated.',
    });
    await page.goto(`/incidents/${incident.id}`);

    const card = page.getByTestId('insight-summary');
    await expect(card).toHaveAttribute('data-status', 'none');

    await page.getByTestId('insight-generate-summary').click();
    await expect(card).toHaveAttribute('data-status', 'ready');
    await expect(page.getByTestId('insight-footer-summary')).toContainText('mock-local');
    await expect(card.locator('.prose')).not.toBeEmpty();

    const regenerate = page.getByTestId('insight-generate-summary');
    await expect(regenerate).toHaveText('Regenerate');
    const responsePromise = page.waitForResponse(
      (response) =>
        response.url().endsWith(`/api/v1/incidents/${incident.id}/insights`) &&
        response.request().method() === 'POST',
    );
    await regenerate.click();
    // A regeneration replaces the row, so the API answers 200 rather than 201.
    expect((await responsePromise).status()).toBe(200);
    await expect(card).toHaveAttribute('data-status', 'ready');
    await expect(page.getByTestId('demo-badge')).toHaveText(DEMO_LABEL);
  });

  test('generates a root cause analysis with next steps', async ({ page, request }) => {
    const incident = await createIncident(request, {
      title: uniqueName('Workflow runs stuck in queued state'),
      service: 'workflow-engine',
      description: 'Approval workflows never leave the queued state; queue depth grows steadily.',
    });
    await page.goto(`/incidents/${incident.id}`);

    await page.getByTestId('insight-generate-root_cause').click();

    const card = page.getByTestId('insight-root_cause');
    await expect(card).toHaveAttribute('data-status', 'ready');
    await expect(card.getByRole('meter')).toBeVisible();
    await expect(card.getByRole('heading', { name: 'Next steps' })).toBeVisible();
    await expect(page.getByTestId('insight-footer-root_cause')).toContainText(
      'no model was called',
    );
  });
});
