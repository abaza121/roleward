import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/**
 * Build and test configuration for the Roleward web workspace.
 *
 * The dev server proxies `/api` to the FastAPI application on
 * `127.0.0.1:8000`, so the browser only ever talks to one same-origin
 * application during development and no API credential belongs in this file.
 * Component tests run in jsdom with an explicit setup file and never in a real
 * browser; Playwright covers browser behaviour from G1 onward.
 *
 * @returns The Vite configuration shared by `vite`, Vitest and `vite build`.
 */
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
