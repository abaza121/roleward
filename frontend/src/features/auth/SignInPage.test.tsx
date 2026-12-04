import { fireEvent, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  failureBody,
  jsonResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";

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
  it("requires an email address and a password before it calls the server", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
      ]),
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

  it("shows the server's generic message when the credentials match no account", async () => {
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

    // Assert: the server's own sentence plus one actionable hint, still on the form.
    const failure = await screen.findByRole("alert");
    expect(failure.textContent).toContain(REJECTED_MESSAGE);
    expect(failure.textContent).toContain("Check the email address and password");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Sign in");
  });

  it("posts the credentials and lands on the journey page", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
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
    renderRoute("/signin");
    await screen.findByRole("button", { name: "Sign in" });

    // Act
    typeInto("Email address", EMAIL);
    typeInto("Password", PASSWORD);
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    // Assert
    expect(await screen.findByRole("heading", { level: 1, name: "Journey" })).toBeDefined();
    expect(await screen.findByRole("button", { name: "Create journey" })).toBeDefined();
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
});
