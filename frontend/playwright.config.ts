import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './e2e', workers: 1, use: { baseURL: process.env.PPR_TEST_URL ?? 'http://127.0.0.1:3000',
    httpCredentials: process.env.PPR_TEST_TEAM_PASSWORD ? { username: 'team', password: process.env.PPR_TEST_TEAM_PASSWORD } : undefined,
    ignoreHTTPSErrors: process.env.PPR_TEST_LOCAL_TLS === '1',
    launchOptions: { executablePath: process.env.PPR_BROWSER } },
  projects: [{ name: 'desktop', use: { ...devices['Desktop Chrome'] } }, { name: 'mobile', use: { ...devices['Pixel 5'] } }],
});
