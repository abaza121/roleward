import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  failureBody,
  JOURNEY_ID,
  journeyDetail,
  journeySummary,
  jsonResponse,
  metaResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";

/** The failure envelope an anonymous visitor's session read receives. */
const ANONYMOUS = failureBody("UNAUTHENTICATED", "Authentication is required.");

/** The empty journey list a new account receives. */
const NO_JOURNEYS = successBody({ schema_version: 1, journeys: [] });

afterEach(() => {
  vi.unstubAllGlobals();
});

/**
 * Types one value into a labelled control.
 * @param label Accessible name of the control.
 * @param value Text to type.
 */
function typeInto(label: string, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

/**
 * Signs in through the rendered form.
 * @param email Address to submit.
 * @param password Password to submit.
 */
function submitSignIn(email: string, password: string): void {
  typeInto("Email address", email);
  typeInto("Password", password);
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("session flow", () => {
  it("sends an anonymous visit to a protected page to sign in and returns there afterwards", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
        {
          path: "/api/v1/auth/login",
          method: "POST",
          respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
        },
        { path: "/api/v1/journeys", respond: () => jsonResponse(200, NO_JOURNEYS) },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);

    // Act: the visitor asks for the protected page.
    renderRoute("/app/journey");

    // Assert: the sign-in page is shown and no journey request was made.
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    expect(
      fetchMock.mock.calls.filter((call) => String(call[0]) === "/api/v1/journeys"),
    ).toHaveLength(0);

    // Act: the visitor signs in.
    submitSignIn("learner@example.test", "synthetic passphrase 12");

    // Assert: the sign-in returned to the page that sent them here.
    expect(await screen.findByRole("heading", { level: 1, name: "Journey" })).toBeDefined();
    expect(await screen.findByRole("button", { name: "Create journey" })).toBeDefined();
  });

  it("restores the session through GET /auth/session after a reload, holding no token in storage", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
        { path: "/api/v1/journeys", respond: () => jsonResponse(200, NO_JOURNEYS) },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);

    // Act: a fresh mount is a reload with the cookie still present.
    renderRoute("/app/journey");

    // Assert: the session read is what restored it, and the view lives in memory only.
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeDefined();
    expect(screen.getAllByRole("link", { name: "Journey" })).toHaveLength(1);
    expect(screen.getByText(/signed in as learner@example\.test/i)).toBeDefined();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    expect(document.body.innerHTML).not.toContain(SESSION_VIEW.csrf_token);
    expect(
      fetchMock.mock.calls.filter((call) => String(call[0]) === "/api/v1/auth/session"),
    ).toHaveLength(1);
  });

  it("signs out with the session's CSRF token and protects the journey page again", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
        { path: "/api/v1/journeys", respond: () => jsonResponse(200, NO_JOURNEYS) },
        {
          path: "/api/v1/auth/logout",
          method: "POST",
          respond: () =>
            jsonResponse(200, successBody({ schema_version: 1, logged_out: true })),
        },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);
    const router = renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });
    const signOut = screen.getByRole("button", { name: "Sign out" });

    // Act
    fireEvent.click(signOut);

    // Assert: the server was asked to delete the session with the CSRF header.
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    const logoutCall = fetchMock.mock.calls.find(
      (call) => String(call[0]) === "/api/v1/auth/logout",
    );
    expect(new Headers(logoutCall?.[1]?.headers).get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);

    // Act: the visitor asks for the protected page again.
    await act(async () => {
      await router.navigate("/app/journey");
    });

    // Assert: the cleared session sends them back to sign in.
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Create journey" })).toBeNull();
  });

  it("loads each account's journey after an account switch in the same tab", async () => {
    // Arrange: the first account has a saved journey and the second account's list is delayed.
    const secondSession = {
      ...SESSION_VIEW,
      owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d624",
      email: "second-learner@example.test",
    };
    let currentSession = SESSION_VIEW;
    let firstJourneyVersion = 1;
    let releaseSecondList: (() => void) | undefined;
    const secondList = new Promise<Response>((resolve) => {
      releaseSecondList = () => resolve(jsonResponse(200, NO_JOURNEYS));
    });
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
        {
          path: "/api/v1/auth/logout",
          method: "POST",
          respond: () => jsonResponse(200, successBody({ schema_version: 1, logged_out: true })),
        },
        {
          path: "/api/v1/auth/login",
          method: "POST",
          respond: () => {
            currentSession = currentSession === SESSION_VIEW ? secondSession : SESSION_VIEW;
            return jsonResponse(200, successBody(currentSession));
          },
        },
        {
          path: "/api/v1/journeys",
          respond: () =>
            currentSession === secondSession
              ? secondList
              : jsonResponse(200, successBody({
                  schema_version: 1,
                  journeys: [journeySummary({ version: firstJourneyVersion })],
                })),
        },
        {
          path: `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`,
          respond: () =>
            currentSession === secondSession
              ? jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."))
              : jsonResponse(200, successBody(journeyDetail({ version: firstJourneyVersion }))),
        },
      ]),
    );
    renderRoute("/app/journey");
    expect(await screen.findByText(/saved at .*\(version 1\)/i)).toBeDefined();

    // Act: switch accounts without remounting the providers or waiting for the cache to go stale.
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Sign in", level: 1 });
    submitSignIn(secondSession.email, "synthetic passphrase 12");

    // Assert: the second account sees a loading state, then only its empty journey form.
    expect(await screen.findByText("Loading your journey")).toBeDefined();
    expect(screen.queryByLabelText("Hours per week")).toBeNull();
    releaseSecondList?.();
    expect(await screen.findByRole("button", { name: "Create journey" })).toBeDefined();
    expect(screen.queryByText(/saved at .*\(version 1\)/i)).toBeNull();

    // A newer version saved elsewhere while signed out must appear when the first owner returns.
    firstJourneyVersion = 2;
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await screen.findByRole("heading", { name: "Sign in", level: 1 });
    submitSignIn(SESSION_VIEW.email, "synthetic passphrase 12");
    expect(await screen.findByText(/saved at .*\(version 2\)/i)).toBeDefined();
  });

  it("returns to the guarded address with its query after signing in", async () => {
    // Arrange: the address asks for a Notebook launch whose plan version is not a whole number, so
    // the page renders its own refusal from the query alone and reads nothing behind it.
    const address = "/app/journey/notebook?activity=activity%3Asynthetic&plan=two";
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
        {
          path: "/api/v1/auth/login",
          method: "POST",
          respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
        },
        {
          path: "/api/v1/journeys",
          respond: () =>
            jsonResponse(
              200,
              successBody({ schema_version: 1, journeys: [journeySummary()] }),
            ),
        },
        {
          path: `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/notebook`,
          respond: () =>
            jsonResponse(
              200,
              successBody({
                schema_version: 1,
                version: 1,
                notebook: {
                  schema_version: 1,
                  journey_id: JOURNEY_ID,
                  plan_id: "plan:01a24276-7600-71e9-a083-f932b7e2d623",
                  plan_version: 2,
                  selected_snapshot_ids: [],
                  excluded_snapshot_ids: [],
                  active_packs: [],
                  note_ids: [],
                },
                sources: [],
              }),
            ),
        },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);
    const router = renderRoute(address);

    // Act: the visitor asks for the guarded address, is sent to sign in, and signs in.
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    submitSignIn("learner@example.test", "synthetic passphrase 12");

    // Assert: the page that was asked for is the page that opens, with both query parameters.
    expect(await screen.findByRole("status", { name: "This link is incomplete" })).toBeDefined();
    expect(router.state.location.pathname).toBe("/app/journey/notebook");
    expect(router.state.location.search).toBe("?activity=activity%3Asynthetic&plan=two");
  });

  it("issues no session read on the public landing page", async () => {
    // Arrange: the public tree mounts neither the layout nor a guard, so the session route is the
    // one answer the stub table must never be asked for. A rejected unexpected request would be a
    // dropped connection, so a read here fails the landing page's own assertions as well.
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);

    // Act
    renderRoute("/");

    // Assert: the public page renders and no request left the browser at all.
    expect(await screen.findByRole("heading", { level: 1, name: "Roleward" })).toBeDefined();
    expect(screen.getByRole("banner")).toBeDefined();
    expect(screen.getByRole("link", { name: "Sign in" })).toBeDefined();
    expect(screen.getByRole("link", { name: "Create an account" })).toBeDefined();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
  });

  it("keeps the workspace shell usable when the session check fails, and retries it", async () => {
    // Arrange: the first session read fails at the server, which proves nothing about sign-in.
    let sessionReads = 0;
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () => {
            sessionReads += 1;
            return sessionReads === 1
              ? jsonResponse(503, failureBody("INTERNAL", "The server is unavailable."))
              : jsonResponse(401, ANONYMOUS);
          },
        },
      ]),
    );

    // Act: the workspace address is what starts the one read.
    renderRoute("/app/contracts");

    // Assert: the workspace page still renders and the failure is announced with a retry.
    expect(
      await screen.findByRole("heading", { level: 1, name: "Contracts preview" }),
    ).toBeDefined();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Your sign-in status could not be checked");
    expect(screen.queryByRole("link", { name: "Sign in" })).toBeNull();
    expect(sessionReads).toBe(1);

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    // Assert: the retry answers 401, which is an anonymous session, so the sign-in entry appears.
    expect(await screen.findByRole("link", { name: "Sign in" })).toBeDefined();
    expect(sessionReads).toBe(2);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("explains an expired session when a journey read is refused with 401", async () => {
    // Arrange: the session read succeeds, but the list refuses the request as unauthenticated.
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        { path: "/api/v1/auth/session", respond: () => jsonResponse(200, successBody(SESSION_VIEW)) },
        { path: "/api/v1/journeys", respond: () => jsonResponse(401, ANONYMOUS) },
      ]),
    );

    // Act
    renderRoute("/app/journey");

    // Assert: the shell cleared the session and explained why on the sign-in page.
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    const notice = await screen.findByRole("alert");
    expect(notice.textContent).toBe("Your session expired; sign in again.");
  });
});
