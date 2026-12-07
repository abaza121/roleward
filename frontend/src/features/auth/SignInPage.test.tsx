import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  failureBody,
  jsonResponse,
  metaResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";
import { SESSION_EXPIRED_NOTICE } from "./sessionContext";

/** The failure envelope the session route answers an anonymous visitor with. */
const ANONYMOUS = failureBody("UNAUTHENTICATED", "Authentication is required.");

/** Copy the generic 401 body carries; it is identical for an unknown address and a wrong password. */
const REJECTED_MESSAGE = "Authentication is required.";

/** Synthetic credentials that match the stubbed account. */
const EMAIL = "learner@example.test";
const PASSWORD = "synthetic passphrase 12";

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

describe("SignInPage", () => {
  it("states what signing in does without build-specific wording", async () => {
    // Arrange
    vi.stubGlobal(
      "fetch",
      stubFetch([{ path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) }]),
    );
    renderRoute("/signin");
    await screen.findByRole("button", { name: "Sign in" });

    // Act
    const lede = screen.getByText(/returns you to the page you came from/i);

    // Assert: the lede states the sign-in, the session and the return, and names no build.
    expect(lede.textContent).toContain("signs you in");
    expect(lede.textContent).toContain("session");
    expect(lede.textContent).toContain("page you came from");
    expect(screen.queryByText(/on this build/i)).toBeNull();
    expect(screen.queryByText(/you registered/i)).toBeNull();
  });

  it("keeps one top-level heading and a labelled form", async () => {
    // Arrange
    vi.stubGlobal(
      "fetch",
      stubFetch([{ path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) }]),
    );
    renderRoute("/signin");

    // Act
    const headings = await screen.findAllByRole("heading", { level: 1 });
    const email = screen.getByLabelText("Email address");
    const password = screen.getByLabelText("Password");

    // Assert: one heading names the page, and both controls belong to its form.
    expect(headings).toHaveLength(1);
    expect(headings[0]?.textContent).toBe("Sign in");
    expect(email.getAttribute("autocomplete")).toBe("email");
    expect(password.getAttribute("autocomplete")).toBe("current-password");
    expect(email.closest("form")).not.toBeNull();
    expect(password.closest("form")).toBe(email.closest("form"));
    expect(screen.getByRole("button", { name: "Sign in" }).getAttribute("type")).toBe("submit");
  });

  it("requires an email address and a password before it calls the server", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([{ path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) }]),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/signin");
    const submit = await screen.findByRole("button", { name: "Sign in" });

    // Act
    fireEvent.click(submit);

    // Assert: one alert, both messages, focus on the summary, both controls marked invalid.
    const summary = await screen.findByRole("alert");
    expect(summary.textContent).toContain("Enter your email address.");
    expect(summary.textContent).toContain("Enter your password.");
    expect(document.activeElement).toBe(summary);
    expect(screen.getByLabelText("Email address").getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByLabelText("Password").getAttribute("aria-invalid")).toBe("true");
    expect(document.getElementById(screen.getByLabelText("Password").id)).not.toBeNull();
    // Only the session read ran; a refused submit sent no credential anywhere.
    const credentialCalls = fetchMock.mock.calls.filter(
      (call) => String(call[0]) === "/api/v1/auth/login",
    );
    expect(credentialCalls).toHaveLength(0);
  });

  it("moves focus to the control a summary entry names", async () => {
    // Arrange
    vi.stubGlobal(
      "fetch",
      stubFetch([{ path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) }]),
    );
    renderRoute("/signin");
    fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));
    const summary = await screen.findByRole("alert");
    const firstEntry = summary.querySelector("a");

    // Act
    if (firstEntry === null) {
      throw new Error("the summary rendered no entry");
    }
    fireEvent.click(firstEntry);

    // Assert
    expect(document.activeElement).toBe(screen.getByLabelText("Email address"));
    expect(firstEntry.getAttribute("href")).toBe(`#${screen.getByLabelText("Email address").id}`);
  });

  it("announces the session notice verbatim rather than composing a claim", async () => {
    // Arrange: a refused journey read expires the session, and the provider writes the notice.
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
        },
        { path: "/api/v1/journeys", respond: () => jsonResponse(401, ANONYMOUS) },
      ]),
    );
    renderRoute("/app/journey");

    // Act
    await screen.findByRole("heading", { level: 1, name: "Sign in" });
    const notice = await screen.findByRole("alert");

    // Assert: one alert carries exactly the provider's sentence, with nothing added to it.
    expect(notice.textContent).toBe(SESSION_EXPIRED_NOTICE);
    expect(notice.querySelectorAll("p")).toHaveLength(1);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });

  it("submits from the keyboard and returns to the page the visitor came from", async () => {
    // Arrange: a protected page sends the anonymous visitor here and records where to return.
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
          respond: () => jsonResponse(200, successBody({ schema_version: 1, journeys: [] })),
        },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);
    const router = renderRoute("/app/journey");
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();

    // Act: Enter in a single-line field dispatches the same submit event this form receives.
    typeInto("Email address", EMAIL);
    typeInto("Password", PASSWORD);
    const form = screen.getByLabelText("Email address").closest("form");
    if (form === null) {
      throw new Error("the credentials form is missing");
    }
    fireEvent.submit(form);

    // Assert: the page that sent them here opens again, at the address it recorded.
    expect(await screen.findByRole("heading", { level: 1, name: "Journey" })).toBeDefined();
    expect(router.state.location.pathname).toBe("/app/journey");
    const loginCall = fetchMock.mock.calls.find(
      (call) => String(call[0]) === "/api/v1/auth/login",
    );
    expect(loginCall).toBeDefined();
    const body: unknown = JSON.parse(String(loginCall?.[1]?.body));
    expect(body).toEqual({ email: EMAIL, password: PASSWORD });
    // Nothing about the session is written anywhere a later script or a reload could read it.
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    expect(document.body.innerHTML).not.toContain(SESSION_VIEW.csrf_token);
  });

  it("recovers from a failed sign-in with the server's message and a reachable form", async () => {
    // Arrange
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
        {
          path: "/api/v1/auth/login",
          method: "POST",
          respond: () => jsonResponse(401, failureBody("UNAUTHENTICATED", REJECTED_MESSAGE)),
        },
      ]),
    );
    renderRoute("/signin");
    await screen.findByRole("button", { name: "Sign in" });

    // Act
    typeInto("Email address", EMAIL);
    typeInto("Password", "wrong-but-plausible");
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    // Assert: the server's own sentence plus one actionable hint, still on a usable form.
    const failure = await screen.findByRole("alert");
    expect(failure.textContent).toContain(REJECTED_MESSAGE);
    expect(failure.textContent).toContain("Check the email address and password");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Sign in");
    expect(screen.getByLabelText("Email address").getAttribute("aria-invalid")).toBe("false");
    expect(screen.getByLabelText("Password").getAttribute("aria-invalid")).toBe("false");
    const submit = screen.getByRole("button", { name: "Sign in" });
    expect(submit.hasAttribute("disabled")).toBe(false);
    expect(screen.getByLabelText("Password").closest("form")?.getAttribute("aria-busy")).toBe(
      "false",
    );
  });

  it("offers the registration route with its existing link text", async () => {
    // Arrange
    vi.stubGlobal(
      "fetch",
      stubFetch([{ path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) }]),
    );
    renderRoute("/signin");

    // Act
    const link = await screen.findByRole("link", { name: "Create one" });

    // Assert: the link keeps its text and leads to the registration page.
    expect(link.getAttribute("href")).toBe("/register");
    expect(screen.getByText(/no account yet/i).textContent).toContain("No account yet?");
    fireEvent.click(link);
    expect(
      await screen.findByRole("heading", { level: 1, name: "Create an account" }),
    ).toBeDefined();
  });
});
