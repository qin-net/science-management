import { defineConfig, devices } from "@playwright/test";

// Started through scripts/e2e.py, which brings up the real stack and sets these variables.
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  reporter: "list",
  outputDir: "test-results",
  use: {
    baseURL: process.env.E2E_BASE_URL,
    trace: "retain-on-failure",
    connectOptions: process.env.E2E_BROWSER_WS_ENDPOINT
      ? { wsEndpoint: process.env.E2E_BROWSER_WS_ENDPOINT }
      : undefined,
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], deviceScaleFactor: 1 } }],
});
