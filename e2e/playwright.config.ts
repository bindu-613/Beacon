import { defineConfig, devices } from '@playwright/test';

// The suite drives the real stack: nginx serving the built frontend and
// proxying /api to the FastAPI container. Start it with
//   docker compose -p beacon-e2e -f docker-compose.yml -f docker-compose.test.yml up -d --build
// (see docs/test-plan.md). The API must run with E2E_MODE=1 for the reset route.
const baseURL = process.env.E2E_BASE_URL ?? 'http://127.0.0.1:8080';
const isCI = !!process.env.CI;

export default defineConfig({
  testDir: './tests',
  // Every test starts from the same freshly seeded database, so tests must not
  // overlap: one worker, files and tests in order.
  workers: 1,
  fullyParallel: false,
  forbidOnly: isCI,
  // One retry in CI only. A test that passes on retry is reported as "flaky"
  // in the summary, never silently green (see docs/test-plan.md).
  retries: isCI ? 1 : 0,
  timeout: 30_000,
  expect: { timeout: 10_000 },
  reporter: [
    ['list'],
    ['html', { open: 'never', outputFolder: 'playwright-report' }],
    ...(process.env.PLAYWRIGHT_JUNIT_OUTPUT_NAME ? [['junit'] as ['junit']] : []),
  ],
  use: {
    baseURL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
});
