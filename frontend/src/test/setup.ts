import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

/**
 * Registers DOM cleanup between tests.
 *
 * Vitest runs without globals, so Testing Library cannot install its own
 * automatic cleanup; this setup file is loaded once per test file and removes
 * any rendered tree after each test.
 */
afterEach(() => {
  cleanup();
});
