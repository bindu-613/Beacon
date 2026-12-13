import { createIncident, expect, test, uniqueName } from './fixtures';

test.describe('incident detail', () => {
  test('opens an incident from the list', async ({ page, request }) => {
    const title = uniqueName('Payments webhook retries exhausted');
    const incident = await createIncident(request, { title, severity: 'sev2' });

    await page.goto(`/incidents?q=${encodeURIComponent(title)}`);
    await page.getByRole('link', { name: title }).click();

    await expect(page).toHaveURL(`/incidents/${incident.id}`);
    await expect(page.getByTestId('incident-title')).toHaveText(title);
    await expect(page.getByTestId('incident-severity')).toHaveText('SEV2');
  });

  test('adds a note to the timeline', async ({ page, request }) => {
    const incident = await createIncident(request, { title: uniqueName('Queue backlog') });
    const body = uniqueName('Restarted worker pool, queue depth falling');

    await page.goto(`/incidents/${incident.id}`);
    await expect(page.getByTestId('note-count')).toHaveText('0 notes');

    await page.getByTestId('note-body').fill(body);
    await page.getByTestId('note-author').fill('e2e.responder');
    await page.getByTestId('note-type').selectOption('update');
    await page.getByTestId('note-submit').click();

    const note = page.getByTestId('timeline-note').filter({ hasText: body });
    await expect(note).toBeVisible();
    await expect(note).toContainText('e2e.responder');
    await expect(page.getByTestId('note-count')).toHaveText('1 note');
    // The form clears after a successful submit.
    await expect(page.getByTestId('note-body')).toHaveValue('');
  });

  test('changes status and severity, and the change survives a reload', async ({
    page,
    request,
  }) => {
    const incident = await createIncident(request, {
      title: uniqueName('Search index lag'),
      severity: 'sev3',
      status: 'open',
    });

    await page.goto(`/incidents/${incident.id}`);

    await page.getByTestId('status-select').selectOption('mitigated');
    await expect(page.getByTestId('incident-status')).toHaveClass(/status-mitigated/);

    await page.getByTestId('severity-select').selectOption('sev1');
    await expect(page.getByTestId('incident-severity')).toHaveText('SEV1');

    await page.reload();
    await expect(page.getByTestId('incident-status')).toHaveClass(/status-mitigated/);
    await expect(page.getByTestId('incident-severity')).toHaveText('SEV1');
    await expect(page.getByTestId('status-select')).toHaveValue('mitigated');
  });
});
