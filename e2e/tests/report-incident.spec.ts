import { expect, test, uniqueName } from './fixtures';

test.describe('report an incident', () => {
  test('creates an incident and lands on its detail page', async ({ page }) => {
    const title = uniqueName('Login page returns 502');

    await page.goto('/incidents');
    await page.getByRole('link', { name: 'Report incident' }).first().click();
    await expect(page.getByRole('heading', { name: 'Report an incident' })).toBeVisible();

    await page.getByLabel('Title').fill(title);
    await page.getByLabel('Description').fill('Users see a 502 from the auth gateway after deploy.');
    await page.getByLabel('Severity').selectOption('sev2');
    await page.getByLabel('Service').fill('auth-gateway');
    await page.getByLabel('Reporter').fill('e2e.reporter');
    await page.getByRole('button', { name: 'Create incident' }).click();

    await expect(page).toHaveURL(/\/incidents\/[0-9a-f-]{36}$/);
    await expect(page.getByTestId('incident-title')).toHaveText(title);
    await expect(page.getByTestId('incident-severity')).toHaveText('SEV2');
    await expect(page.getByTestId('incident-status')).toHaveClass(/status-open/);

    // And it is findable from the list.
    await page.goto(`/incidents?q=${encodeURIComponent(title)}`);
    await expect(page.getByTestId('incident-row')).toHaveCount(1);
  });

  test('does not submit without the required fields', async ({ page }) => {
    await page.goto('/incidents/new');
    await page.getByLabel('Title').fill(uniqueName('Missing reporter'));
    await page.getByRole('button', { name: 'Create incident' }).click();

    // The browser blocks the submit on the empty required Reporter field.
    await expect(page).toHaveURL(/\/incidents\/new$/);
    const reporterValid = await page
      .getByLabel('Reporter')
      .evaluate((input: HTMLInputElement) => input.validity.valid);
    expect(reporterValid).toBe(false);
  });
});
