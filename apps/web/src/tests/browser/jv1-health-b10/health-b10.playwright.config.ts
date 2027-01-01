/** Test Suite ID: TS-WEB-JV1-T4-HEALTH. Run from apps/web. */
import { defineConfig, devices } from "@playwright/test";

const origin = "http://127.0.0.1:3174";

export default defineConfig({
  testDir: ".",
  testMatch: "health-b10.pw.ts",
  use: {
    ...devices["Desktop Chrome"],
    baseURL: origin,
    channel: process.env.T4_BROWSER_CHANNEL,
  },
  webServer: {
    command:
      "pnpm exec vite --config src/tests/browser/jv1-health-b10/vite.config.ts",
    url: `${origin}/src/tests/browser/jv1-health-b10/index.html`,
    reuseExistingServer: false,
  },
});
