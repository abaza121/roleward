import { act, fireEvent, screen, waitFor } from "@testing-library/react";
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

/** The failure envelope an anonymous visitor's session read receives. */
const ANONYMOUS = failureBody("UNAUTHENTICATED", "Authentication is required.");

/**
 * The failure envelope a journey with no approved plan version answers with.
 *
 * The mounted pages report on a plan version, and the synthetic journey these tests save has none;
 * the documented `NOT_FOUND` is the contract's answer for that absence.
 */
const NO_PLAN = failureBody("NOT_FOUND", "No approved plan version is visible for this journey.");

/** Progress route the progress page reads, built the way the API module builds it. */
const PROGRESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/progress`;

/** Readiness route the readiness page reads, built the way the API module builds it. */
const READINESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/readiness`;

/** Export route the export page renders, built the way the API module builds it. */
const EXPORT_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/export`;

/** The answers a shell test needs unless it says otherwise: metadata and an anonymous session. */
const DEFAULT_STUBS: readonly ApiStub[] = [
  { path: "/api/v1/meta", respond: metaResponse },
  { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
];

/**
 * The answers a signed-in test needs: metadata, the session view, one synthetic journey, and the
 * journey reports the mounted pages read.
 *
 * The synthetic journey has no approved plan version, so the progress, readiness and export routes
 * answer with the documented absence; the assessment page needs no answer because a direct visit
 * carries no frozen target.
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

/**
 * The signed-in destinations the navigation must list, each with the page heading it names.
 *
 * A reader who follows an entry is named the same thing by the page they reach, so the label and the
 * heading are asserted from one table.
 */
const JOURNEY_PAGES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/journey", title: "Journey" },
  { path: "/journey/plan", title: "Plan" },
  { path: "/journey/notebook", title: "Notebook and tutor" },
  { path: "/journey/assessment", title: "Assess your work" },
  { path: "/journey/progress", title: "Progress" },
  { path: "/journey/readiness", title: "Readiness" },
  { path: "/journey/export", title: "Export" },
];

/** The pages listed above whose own data read settles without moving focus. */
const LANDMARK_PAGES: readonly { readonly path: string; readonly title: string }[] =
  JOURNEY_PAGES.filter((page) => page.path !== "/journey");

/**
 * The routes this change adds, each of which states the same heading while it waits and after it
 * settles: three resolve their journey first and one, the assessment page, states its heading at
 * once because a direct visit carries no frozen target.
 */
const NEW_ROUTES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/journey/assessment", title: "Assess your work" },
  { path: "/journey/progress", title: "Progress" },
  { path: "/journey/readiness", title: "Readiness" },
  { path: "/journey/export", title: "Export" },
];

/**
 * Installs the API answers for one shell test.
 * @param stubs Answers to serve; the shell's default answers when omitted.
 */
function serve(stubs: readonly ApiStub[] = DEFAULT_STUBS): void {
  vi.stubGlobal("fetch", stubFetch(stubs));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Layout", () => {
  it("renders one banner, one named navigation, one main landmark and one top-level heading", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    expect(screen.getByRole("banner")).toBeDefined();
    expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
    expect(screen.getByRole("main").textContent).toContain("Roleward foundation build");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("shows the mode, environment and build identifier the metadata route reports", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/");
    const mode = await screen.findByText("fixture");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    expect(mode).toBeDefined();
    expect(screen.getByText("test")).toBeDefined();
    expect(screen.getByText("roleward/test")).toBeDefined();
    expect(screen.queryByText("unknown")).toBeNull();
  });

  it("offers one sign-in entry to an anonymous visitor and no journey or sign-out control", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert
    expect(screen.getAllByRole("link", { name: "Sign in" })).toHaveLength(1);
    expect(screen.queryByRole("link", { name: "Journey" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Sign out" })).toBeNull();
    expect(screen.queryByText(/signed in as/i)).toBeNull();
  });

  it("shows the journey and a sign-out control to a signed-in learner", async () => {
    // Arrange
    serve([
      { path: "/api/v1/meta", respond: metaResponse },
      { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
    ]);

    // Act
    renderRoute("/");
    const signOut = await screen.findByRole("button", { name: "Sign out" });

    // Assert
    expect(signOut).toBeDefined();
    expect(screen.getAllByRole("link", { name: "Journey" })).toHaveLength(1);
    expect(screen.getByText(/signed in as learner@example\.test/i)).toBeDefined();
    expect(screen.queryByRole("link", { name: "Sign in" })).toBeNull();
  });

  it("sends the session's CSRF token when the learner signs out", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
        {
          path: "/api/v1/auth/logout",
          method: "POST",
          respond: () => jsonResponse(200, successBody({ schema_version: 1, logged_out: true })),
        },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/");
    const signOut = await screen.findByRole("button", { name: "Sign out" });

    // Act
    fireEvent.click(signOut);

    // Assert: the layout leaves for the sign-in page, and the request proved the session.
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    await waitFor(() => {
      expect(fetchMock.mock.calls.filter((call) => String(call[0]) === "/api/v1/auth/logout"))
        .toHaveLength(1);
    });
    const logoutCall = fetchMock.mock.calls.find(
      (call) => String(call[0]) === "/api/v1/auth/logout",
    );
    expect(new Headers(logoutCall?.[1]?.headers).get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(screen.queryByText(/signed in as/i)).toBeNull();
  });

  it("states that the metadata is unknown when the route fails instead of inventing a mode", async () => {
    // Arrange
    serve([
      { path: "/api/v1/meta", respond: () => jsonResponse(503, failureBody("INTERNAL", "Unavailable.")) },
      { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
    ]);

    // Act
    renderRoute("/");
    const unknown = await screen.findAllByText("unknown");

    // Assert
    expect(unknown).toHaveLength(3);
  });

  it("puts the skip link first and moves focus to main when it is activated", async () => {
    // Arrange
    serve();
    renderRoute("/");
    await screen.findByRole("link", { name: "Sign in" });
    const links = screen.getAllByRole("link");
    const main = screen.getByRole("main");

    // Act
    const firstLink = links[0];
    if (firstLink === undefined) {
      throw new Error("the shell rendered no links");
    }
    fireEvent.click(firstLink);

    // Assert
    expect(firstLink.textContent).toBe("Skip to main content");
    expect(document.activeElement).toBe(main);
  });

  it("points the skip link at the main landmark it moves focus into", async () => {
    // Arrange
    serve();
    renderRoute("/");
    await screen.findByRole("link", { name: "Sign in" });
    const skipLink = screen.getByRole("link", { name: "Skip to main content" });
    const main = screen.getByRole("main");

    // Assert: the fragment names the landmark, and the landmark carries that name as its id.
    expect(skipLink.getAttribute("href")).toBe("#main-content");
    expect(main.id).toBe("main-content");
  });

  it("lists every journey destination to a signed-in learner under its page's heading", async () => {
    // Arrange
    serve(SIGNED_IN_STUBS);

    // Act
    renderRoute("/");
    const navigation = await screen.findByRole("navigation", { name: "Main" });
    await screen.findByRole("link", { name: "Export" });

    // Assert: each destination is inside the one navigation, and its label names the page heading.
    for (const { path, title } of JOURNEY_PAGES) {
      const entry = screen.getByRole("link", { name: title });
      expect(navigation.contains(entry)).toBe(true);
      expect(entry.getAttribute("href")).toBe(path);
    }
  });

  it("keeps every journey destination out of an anonymous visitor's navigation", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert: a destination the guard would refuse is not offered as a link.
    for (const { title } of JOURNEY_PAGES) {
      expect(screen.queryByRole("link", { name: title })).toBeNull();
    }
  });

  it.each(LANDMARK_PAGES)(
    "keeps one banner, one named navigation, one main landmark and one heading on $path",
    async ({ path, title }) => {
      // Arrange
      serve(SIGNED_IN_STUBS);

      // Act
      renderRoute(path);
      await screen.findByRole("heading", { level: 1, name: title });

      // Assert: the shell's landmarks survive the route and the page owns the only `h1`.
      expect(screen.getByRole("banner")).toBeDefined();
      expect(screen.getByRole("navigation", { name: "Main" })).toBeDefined();
      const main = screen.getByRole("main");
      expect(main.textContent).toContain(title);
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    },
  );

  it("leaves focus on the document at first load so the skip link is still the first stop", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert: nothing moved the reader anywhere they did not ask to go.
    expect(document.activeElement).toBe(document.body);
    expect(screen.getByRole("heading", { level: 1 }).getAttribute("tabindex")).toBeNull();
  });

  it("moves focus to the new page's heading when the address changes", async () => {
    // Arrange: a signed-in learner is reading the start page when they follow a link there.
    serve(SIGNED_IN_STUBS);
    const router = renderRoute("/");
    await screen.findByRole("link", { name: "Plan" });
    expect(document.activeElement).toBe(document.body);

    // Act
    await act(async () => {
      await router.navigate("/journey/plan");
    });

    // Assert: focus is on the page they arrived at, not on the control they used to leave.
    const heading = await screen.findByRole("heading", { level: 1, name: "Plan" });
    await waitFor(() => {
      expect(document.activeElement).toBe(heading);
    });
    expect(heading.getAttribute("tabindex")).toBe("-1");
  });

  it.each(NEW_ROUTES)(
    "moves focus to $path's own heading when the address changes",
    async ({ path, title }) => {
      // Arrange: the journey is not read yet, so three of these routes open on a waiting heading.
      serve(SIGNED_IN_STUBS);
      const router = renderRoute("/");
      await screen.findByRole("link", { name: "Export" });
      expect(document.activeElement).toBe(document.body);

      // Act
      await act(async () => {
        await router.navigate(path);
      });

      // Assert: once the page itself is mounted, focus is on the heading it states rather than on
      // the waiting heading a resolution replaced.
      await waitFor(() => {
        expect(screen.queryByText(/This page needs the journey/)).toBeNull();
      });
      const heading = screen.getByRole("heading", { level: 1, name: title });
      expect(document.activeElement).toBe(heading);
      expect(heading.getAttribute("tabindex")).toBe("-1");
      expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    },
  );

  it.each(NEW_ROUTES)(
    "leaves focus on the document at the first load of $path so the skip link is still first",
    async ({ path, title }) => {
      // Arrange
      serve(SIGNED_IN_STUBS);

      // Act
      renderRoute(path);
      await screen.findByRole("heading", { level: 1, name: title });
      await waitFor(() => {
        expect(screen.queryByText(/This page needs the journey/)).toBeNull();
      });

      // Assert: settling the page does not take focus a reader never asked to move.
      expect(document.activeElement).toBe(document.body);
      const links = screen.getAllByRole("link");
      expect(links[0]?.textContent).toBe("Skip to main content");
      expect(screen.getByRole("heading", { level: 1 }).getAttribute("tabindex")).toBeNull();
    },
  );
});
