import { act, fireEvent, screen, waitFor } from "@testing-library/react";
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

/** The failure envelope an anonymous visitor's session read receives. */
const ANONYMOUS = failureBody("UNAUTHENTICATED", "Authentication is required.");

/** The answers a shell test needs unless it says otherwise: metadata and an anonymous session. */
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

/** The core-path pages the navigation must list and whose headings receive focus. */
const CORE_PAGES: readonly { readonly path: string; readonly title: string }[] = [
  { path: "/journey/plan", title: "Plan" },
  { path: "/journey/notebook", title: "Notebook and tutor" },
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

  it("lists the plan and notebook destinations to a signed-in learner", async () => {
    // Arrange
    serve(SIGNED_IN_STUBS);

    // Act
    renderRoute("/");
    const navigation = await screen.findByRole("navigation", { name: "Main" });
    await screen.findByRole("link", { name: "Plan" });

    // Assert: both entries are in the one navigation, each naming the page it opens.
    const plan = screen.getByRole("link", { name: "Plan" });
    const notebook = screen.getByRole("link", { name: "Notebook and tutor" });
    expect(navigation.contains(plan)).toBe(true);
    expect(navigation.contains(notebook)).toBe(true);
    expect(plan.getAttribute("href")).toBe("/journey/plan");
    expect(notebook.getAttribute("href")).toBe("/journey/notebook");
  });

  it("keeps both core-path destinations out of an anonymous visitor's navigation", async () => {
    // Arrange
    serve();

    // Act
    renderRoute("/");
    await screen.findByRole("link", { name: "Sign in" });

    // Assert: a destination the guard would refuse is not offered as a link.
    expect(screen.queryByRole("link", { name: "Plan" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Notebook and tutor" })).toBeNull();
  });

  it.each(CORE_PAGES)(
    "keeps one banner, one named navigation, one main landmark and one heading on $path",
    async ({ path, title }) => {
      // Arrange
      serve(SIGNED_IN_STUBS);

      // Act
      renderRoute(path);
      await screen.findByRole("heading", { level: 1, name: title });

      // Assert: the shell's landmarks survive the new route and the page owns the only `h1`.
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
});
