import { defineConfig, devices } from '@playwright/test';

// the browser tests fake every API call, so the app is built against an
// address that never answers: a call a test forgot to fake fails instead of
// reaching a real backend
export const FAKE_API_URL = 'http://api.solantis.test';
const PORT = 3100;
const DESKTOP = {
  ...devices['Desktop Chrome'],
  viewport: { width: 1440, height: 900 },
};

export default defineConfig({
  // the folder of the tests to run, e.g. a branch's spec tests
  testDir: process.env.PLAYWRIGHT_TEST_DIR ?? './e2e',
  fullyParallel: true,
  // one browser at a time on a developer's computer, since each one needs a
  // lot of memory; CI picks the number from its CPUs
  workers: process.env.CI ? undefined : 1,
  reporter: [['list']],
  use: {
    baseURL: `http://localhost:${PORT}`,
    trace: 'retain-on-failure',
  },
  // every test runs on the production build, as users get it
  webServer: {
    command: `pnpm build && pnpm start --port ${PORT}`,
    url: `http://localhost:${PORT}`,
    env: { NEXT_PUBLIC_API_URL: FAKE_API_URL },
    reuseExistingServer: false,
    timeout: 300_000,
  },
  // a desktop and a phone, each in the dark and the light theme
  projects: [
    {
      name: 'desktop-dark',
      use: { ...DESKTOP, colorScheme: 'dark' },
    },
    {
      name: 'desktop-light',
      use: { ...DESKTOP, colorScheme: 'light' },
    },
    {
      name: 'phone-dark',
      use: { ...devices['iPhone 16 Pro'], colorScheme: 'dark' },
    },
    {
      name: 'phone-light',
      use: { ...devices['iPhone 16 Pro'], colorScheme: 'light' },
    },
  ],
});
