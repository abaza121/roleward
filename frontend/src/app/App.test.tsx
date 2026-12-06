import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  failureBody,
  journeySummary,
  jsonResponse,
  metaResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../test/apiStubs";
import type { ApiStub } from "../test/apiStubs";
import { renderRoute } from "../test/renderRoute";
import { App } from "./App";

/** The failure envelope an anonymous visitor's session read receives. */
const ANONYMOUS = failureBody("UNAUTHENTICATED", "Authentication is required.");

/** The answers every route test needs unless it says otherwise: metadata and an anonymous session. */
const DEFAULT_STUBS: readonly ApiStub[] = [
  { path: "/api/v1/meta", respond: metaResponse },
  { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
];

/** The answers a signed-in test needs: metadata, the session view and one synthetic journey. */
const SIGNED_IN_STUBS: readonly ApiStub[] = [
  { path: "/api/v1/meta", respond: metaResponse },
  { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
  {
    path: "/api/v1/journeys",
    respond: () =>
      jsonResponse(200, successBody({ schema_version: 1, journeys: [journeySummary()] })),
  },
];

/** Routes that answer without a session, each with the one heading it owns. */
const PUBLIC_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/", title: "Roleward foundation build" },
  { path: "/contracts", title: "Contracts preview" },
  { path: "/settings/data", title: "Data and privacy" },
  { path: "/signin", title: "Sign in" },
  { path: "/register", title: "Create an account" },
];

/** Routes the shell keeps behind a confirmed session, existing ones and the core path alike. */
const GUARDED_ROUTES: readonly { readonly path: string }[] = [
  { path: "/journey" },
  { path: "/journey/inputs" },
  { path: "/journey/review" },
  { path: "/journey/plan" },
  { path: "/journey/notebook" },
];

/** The core-path pages a confirmed session reaches, each with the one heading it owns. */
const CORE_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/journey/plan", title: "Plan" },
  { path: "/journey/notebook", title: "Notebook and tutor" },
];

/**
 * Installs the API answers for one route test.
 * @param stubs Answers to serve; the anonymous shell's answers when omitted.
 */
function serve(stubs: readonly ApiStub[] = DEFAULT_STUBS): void {
  vi.stubGlobal("fetch", stubFetch(stubs));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("App", () => {
  it("renders one top-level heading inside the main landmark", async () => {
    // Arrange: the application root reads both the metadata and the session on mount.
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () => jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required.")),
        },
      ]),
    );

    // Act
    render(<App />);
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    const headings = screen.getAllByRole("heading", { level: 1 });
    const main = screen.getByRole("main");

    expect(headings).toHaveLength(1);
    expect(main.textContent).toContain("Roleward foundation build");
    expect(screen.getByRole("banner")).toBeDefined();
  });

  it.each(PUBLIC_ROUTES)("serves $path with its own top-level heading", async ({ path, title }) => {
    // Arrange
    serve();

    // Act
    renderRoute(path);

    // Assert: the address answers, and the page it answers with owns exactly one heading.
    const heading = await screen.findByRole("heading", { level: 1, name: title });
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("main").textContent).toContain(heading.textContent);
  });

  it.each(GUARDED_ROUTES)(
    "redirects an anonymous visit to $path to the sign-in page",
    async ({ path }) => {
      // Arrange
      serve();

      // Act
      const router = renderRoute(path);

      // Assert: no guard renders its page, and the address is the sign-in page's.
      await screen.findByRole("heading", { level: 1, name: "Sign in" });
      expect(router.state.location.pathname).toBe("/signin");
      expect(screen.queryByRole("heading", { level: 1, name: "Plan" })).toBeNull();
      expect(screen.queryByRole("heading", { level: 1, name: "Notebook and tutor" })).toBeNull();
    },
  );

  it.each(CORE_ROUTES)(
    "reaches $path's page once the session is confirmed",
    async ({ path, title }) => {
      // Arrange
      serve(SIGNED_IN_STUBS);

      // Act
      renderRoute(path);

      // Assert: the guard lets the page through, and the page is the only top-level heading.
      const heading = await screen.findByRole("heading", { level: 1, name: title });
      expect(heading).toBeDefined();
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
      expect(screen.getByRole("main").textContent).toContain(title);
      expect(screen.queryByRole("heading", { level: 1, name: "Sign in" })).toBeNull();
    },
  );
});
