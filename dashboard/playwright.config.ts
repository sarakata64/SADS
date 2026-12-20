import { randomBytes } from "node:crypto";
import { defineConfig, devices } from "@playwright/test";

// One random token per test run. Set here, in the runner, so workers inherit it.
process.env.SADS_E2E_TOKEN ??= randomBytes(32).toString("hex");
const port = Number(process.env.SADS_E2E_PORT ?? 8799);

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1, // the tests share one seeded backend and some of them change it
  timeout: 30_000,
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    ...devices["Desktop Chrome"],
    locale: "en-US",
  },
  webServer: {
    // The real API and the built dashboard, on a throwaway SADS_HOME.
    command: `uv run python ../tests/e2e/dashboard_server.py ${port}`,
    url: `http://127.0.0.1:${port}/livez`,
    timeout: 120_000,
    reuseExistingServer: false,
    env: { SADS_API_TOKEN: process.env.SADS_E2E_TOKEN },
    stdout: "pipe",
    stderr: "pipe",
  },
});
