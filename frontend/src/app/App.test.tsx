import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  failureBody,
  journeySummary,
  jsonResponse,
  JOURNEY_ID,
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

/**
 * The failure envelope a journey with no approved plan version answers with.
 *
 * The journey pages mounted by this table report on a plan version, and the synthetic journey these
 * tests save has none. The documented `NOT_FOUND` is the contract's answer for that absence, so the
 * pages state they have nothing to report while still owning their one top-level heading.
 */
const NO_PLAN = failureBody("NOT_FOUND", "No approved plan version is visible for this journey.");

/** Progress route the progress page reads, built the way the API module builds it. */
const PROGRESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/progress`;

/** Readiness route the readiness page reads, built the way the API module builds it. */
const READINESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/readiness`;

/** Export route the export page renders, built the way the API module builds it. */
const EXPORT_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/export`;

/** The answers every route test needs unless it says otherwise: metadata and an anonymous session. */
const DEFAULT_STUBS: readonly ApiStub[] = [
  { path: "/api/v1/meta", respond: metaResponse },
  { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
];

/**
 * The answers a signed-in test needs: metadata, the session view, one synthetic journey, and the
 * journey reports the mounted pages read.
 *
 * The synthetic journey has no approved plan version, so the progress, readiness and export routes
 * answer with the documented absence. The assessment page needs no answer at all: it judges the
 * frozen target a lesson passes in the router entry, and a direct visit carries none.
 */
const SIGNED_IN_STUBS: readonly ApiStub[] = [
  { path: "/api/v1/meta", respond: metaResponse },
  { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
  {
    path: "/api/v1/journeys",
    respond: () =>
      jsonResponse(200, successBody({ schema_version: 1, journeys: [journeySummary()] })),
  },
  { path: PROGRESS_PATH, respond: () => jsonResponse(404, NO_PLAN) },
  { path: READINESS_PATH, respond: () => jsonResponse(404, NO_PLAN) },
  { path: EXPORT_PATH, method: "POST", respond: () => jsonResponse(404, NO_PLAN) },
];

/** Routes that answer without a session, each with the one heading it owns. */
const PUBLIC_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/", title: "Roleward" },
  { path: "/signin", title: "Sign in" },
  { path: "/register", title: "Create an account" },
];

/** Workspace routes that answer without a session, each with the one heading it owns. */
const WORKSPACE_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/app/contracts", title: "Contracts preview" },
  { path: "/app/settings/data", title: "Data and privacy" },
];

/** Routes the shell keeps behind a confirmed session, each with the one heading it owns. */
const GUARDED_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/app/journey", title: "Journey" },
  { path: "/app/journey/inputs", title: "Job and experience" },
  { path: "/app/journey/review", title: "Review the analysis" },
  { path: "/app/journey/plan", title: "Plan" },
  { path: "/app/journey/notebook", title: "Notebook and tutor" },
  { path: "/app/journey/assessment", title: "Assess your work" },
  { path: "/app/journey/progress", title: "Progress" },
  { path: "/app/journey/readiness", title: "Readiness" },
  { path: "/app/journey/export", title: "Export" },
];

/** The guarded pages a confirmed session reaches, each with the one heading it owns. */
const CORE_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/app/journey/plan", title: "Plan" },
  { path: "/app/journey/notebook", title: "Notebook and tutor" },
  { path: "/app/journey/assessment", title: "Assess your work" },
  { path: "/app/journey/progress", title: "Progress" },
  { path: "/app/journey/readiness", title: "Readiness" },
  { path: "/app/journey/export", title: "Export" },
];

/** Routes whose page is mounted by the shared journey resolver, each with the heading it owns. */
const RESOLVED_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/app/journey/notebook", title: "Notebook and tutor" },
  { path: "/app/journey/progress", title: "Progress" },
  { path: "/app/journey/readiness", title: "Readiness" },
  { path: "/app/journey/export", title: "Export" },
];

/** The failure envelope a journey list that could not be read answers with. */
const JOURNEYS_UNAVAILABLE = failureBody("INTERNAL", "The journey list could not be read.", {
  retryable: true,
});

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
  it("renders the public landing page inside its own shell, with one top-level heading", async () => {
    // Arrange: the public tree needs no session answer at all, which the stub table proves below.
    const fetchMock = vi.fn(stubFetch(DEFAULT_STUBS));
    vi.stubGlobal("fetch", fetchMock);

    // Act
    render(<App />);
    await screen.findByRole("heading", { level: 1, name: "Roleward" });

    // Assert: one heading, both landmarks, and not one API request from the public address.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByRole("main").textContent).toContain("timed learning plan");
    expect(screen.getByRole("banner")).toBeDefined();
    expect(fetchMock).not.toHaveBeenCalled();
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

  it("sends the workspace root to the journey page once the session is confirmed", async () => {
    // Arrange: the account has no journey yet, so the destination states that rather than failing.
    serve(SIGNED_IN_STUBS);

    // Act
    const router = renderRoute("/app");

    // Assert: the index of the workspace tree names the journey address it redirects to.
    await screen.findByRole("heading", { level: 1, name: "Journey" });
    expect(router.state.location.pathname).toBe("/app/journey");
  });

  it.each(WORKSPACE_ROUTES)(
    "serves $path inside the shell with its own top-level heading",
    async ({ path, title }) => {
      // Arrange
      serve();

      // Act
      renderRoute(path);

      // Assert: the workspace page is behind the shell's landmarks and owns the only heading.
      const heading = await screen.findByRole("heading", { level: 1, name: title });
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
      expect(screen.getByRole("main").textContent).toContain(heading.textContent);
      expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    },
  );

  it.each(GUARDED_ROUTES)(
    "redirects an anonymous visit to $path to the sign-in page",
    async ({ path, title }) => {
      // Arrange
      serve();

      // Act
      const router = renderRoute(path);

      // Assert: no guard renders its page, and the address is the sign-in page's.
      await screen.findByRole("heading", { level: 1, name: "Sign in" });
      expect(router.state.location.pathname).toBe("/signin");
      expect(screen.queryByRole("heading", { level: 1, name: title })).toBeNull();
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

  it.each(RESOLVED_ROUTES)(
    "states that the journey could not be read on $path and reads it again on request",
    async ({ path, title }) => {
      // Arrange: the session answers, and the journey list the route needs does not.
      const fetchMock = vi.fn(
        stubFetch([
          { path: "/api/v1/meta", respond: metaResponse },
          {
            path: "/api/v1/auth/session",
            respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
          },
          { path: "/api/v1/journeys", respond: () => jsonResponse(503, JOURNEYS_UNAVAILABLE) },
        ]),
      );
      vi.stubGlobal("fetch", fetchMock);
      const journeyReads = (): number =>
        fetchMock.mock.calls.filter((call) => String(call[0]) === "/api/v1/journeys").length;

      // Act
      renderRoute(path);

      // Assert: one heading, and the read's own failure stated with an explicit retry.
      await screen.findByRole("heading", { level: 1, name: title });
      const alert = await screen.findByRole("alert");
      expect(alert.textContent).toContain("Your journey could not be read");
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);

      // Act: the reader activates the route's own retry.
      const readsBefore = journeyReads();
      fireEvent.click(screen.getByRole("button", { name: "Try again" }));

      // Assert: one more read was sent, and the route is still honest about what it knows.
      await waitFor(() => {
        expect(journeyReads()).toBe(readsBefore + 1);
      });
      expect(screen.getByRole("alert").textContent).toContain("Your journey could not be read");
    },
  );

  it.each(RESOLVED_ROUTES)(
    "states that the account has no journey yet on $path instead of guessing one",
    async ({ path, title }) => {
      // Arrange
      serve([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
        },
        {
          path: "/api/v1/journeys",
          respond: () => jsonResponse(200, successBody({ schema_version: 1, journeys: [] })),
        },
      ]);

      // Act
      renderRoute(path);

      // Assert: the absence is a labelled empty state under the route's only top-level heading.
      await screen.findByRole("heading", { level: 1, name: title });
      expect(await screen.findByRole("heading", { level: 2, name: "No journey yet" })).toBeDefined();
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
      expect(screen.getByRole("link", { name: "Open the journey form" }).getAttribute("href"))
        .toBe("/app/journey");
      expect(screen.queryByRole("alert")).toBeNull();
    },
  );
});
