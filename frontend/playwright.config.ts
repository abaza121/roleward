import { defineConfig, devices } from "@playwright/test";

/**
 * The one Node global this configuration reads.
 *
 * Playwright loads the configuration in Node, where `process.env` exists, but the application's
 * `tsconfig` deliberately types the browser build only (no Node ambient types), so the fact is
 * declared here instead of widening the application's type environment for a test config.
 */
declare const process: { readonly env: { readonly CI?: string } };

/**
 * Browser-test configuration for the Roleward web workspace.
 *
 * The suite runs against the Vite development server on a fixed IPv4 address and port. The host is
 * pinned because Vite binds `localhost` to the IPv6 loopback on some machines, which would leave a
 * readiness check against `127.0.0.1` waiting until it timed out. `reuseExistingServer` is off in CI
 * so a stale server cannot answer a run that should have failed to start, and it is on locally so a
 * developer's running `npm run dev` is reused instead of fighting for the port.
 *
 * Chromium is the only project: the shell's contract is semantic and keyboard-driven, so a browser
 * matrix would multiply the runtime without testing a second rendering engine the product targets
 * at this milestone. Traces and screenshots are kept only for a failed run, which is what the CI
 * job uploads.
 *
 * Most suites stub the API per test with `page.route`, because the shell's browser contract —
 * landmarks, focus order, headings, console cleanliness — must hold even when no server answers.
 * The I2–I4 journey is the exception: `tests/e2e/fixtures/api-server.ts` owns a real fixture-mode
 * API process, so the frontend CI job installs the backend toolchain and runs `uv sync --frozen`
 * before the browser suite. The typed client is still the only path the page uses to reach those
 * responses.
 */

/** Port the suite's development server listens on. Fixed so two runs cannot pick different ports. */
const PORT = 5173;

/** Loopback address the suite binds and navigates to, kept in one place for the command and the URL. */
const HOST = "127.0.0.1";

/** Origin every test navigates to, also used as the server readiness check. */
const BASE_URL = `http://${HOST}:${PORT}`;

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  workers: process.env.CI ? 1 : undefined,
  timeout: 30_000,
  expect: { timeout: 5_000 },
  reporter: process.env.CI
    ? [["github"], ["html", { open: "never" }]]
    : [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: BASE_URL,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "off",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `npm run dev -- --host ${HOST} --port ${PORT} --strictPort`,
    url: BASE_URL,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
