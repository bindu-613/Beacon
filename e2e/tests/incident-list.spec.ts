import { createIncident, expect, SEEDED_INCIDENTS, test, uniqueName } from './fixtures';

test.describe('incident list', () => {
  test('shows the seeded incidents with a page of 25', async ({ page }) => {
    await page.goto('/incidents');

    await expect(page.getByRole('heading', { name: 'Incidents', level: 1 })).toBeVisible();
    await expect(page.getByTestId('incident-row')).toHaveCount(25);
    await expect(page.getByTestId('incident-range')).toHaveText(`1–25 of ${SEEDED_INCIDENTS}`);
  });

  test('filters by severity and keeps the filter in the URL', async ({ page }) => {
    await page.goto('/incidents');
    await page.getByTestId('filter-severity').selectOption('sev1');

    await expect(page).toHaveURL(/severity=sev1/);
    const severities = page.getByTestId('row-severity');
    await expect(severities.first()).toBeVisible();
    // Every visible row must carry the chosen severity.
    for (const badge of await severities.all()) {
      await expect(badge).toHaveText('SEV1');
    }
  });

  test('filters by status', async ({ page }) => {
    await page.goto('/incidents');
    await page.getByTestId('filter-status').selectOption('resolved');

    await expect(page).toHaveURL(/status=resolved/);
    const statuses = page.getByTestId('row-status');
    await expect(statuses.first()).toBeVisible();
    for (const badge of await statuses.all()) {
      await expect(badge).toHaveClass(/status-resolved/);
    }
  });

  test('search finds an incident by a unique title and clear resets the list', async ({
    page,
    request,
  }) => {
    const title = uniqueName('Searchable ledger outage');
    await createIncident(request, { title });

    await page.goto('/incidents');
    await page.getByTestId('incident-search').fill(title);

    await expect(page).toHaveURL(/q=/);
    await expect(page.getByTestId('incident-row')).toHaveCount(1);
    await expect(page.getByRole('link', { name: title })).toBeVisible();

    await page.getByTestId('filter-clear').click();
    await expect(page.getByTestId('incident-range')).toHaveText(`1–25 of ${SEEDED_INCIDENTS + 1}`);
  });

  test('a search with no match shows the empty state', async ({ page }) => {
    await page.goto('/incidents');
    await page.getByTestId('incident-search').fill(uniqueName('no such incident'));

    await expect(page.getByTestId('empty-state')).toContainText('No incidents match');
    await expect(page.getByTestId('incident-row')).toHaveCount(0);
  });
});
