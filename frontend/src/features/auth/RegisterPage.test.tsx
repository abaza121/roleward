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

/** Synthetic credentials for the registration form. */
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

describe("RegisterPage", () => {
  it("requires an email address and a password before it calls the server", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/register");
    const submit = await screen.findByRole("button", { name: "Create account" });

    // Act
    fireEvent.click(submit);

    // Assert
    const summary = await screen.findByRole("alert");
    expect(summary.textContent).toContain("Enter your email address.");
    expect(summary.textContent).toContain("Choose a password.");
    expect(document.activeElement).toBe(summary);
    expect(screen.getByLabelText("Email address").getAttribute("aria-invalid")).toBe("true");
    expect(
      fetchMock.mock.calls.filter((call) => String(call[0]) === "/api/v1/auth/register"),
    ).toHaveLength(0);
  });

  it("describes the password control with the policy hint", async () => {
    // Arrange
    vi.stubGlobal(
      "fetch",
      stubFetch([{ path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) }]),
    );
    renderRoute("/register");
    const password = await screen.findByLabelText("Password");

    // Act
    const describedBy = password.getAttribute("aria-describedby");

    // Assert
    expect(describedBy).not.toBeNull();
    expect(document.getElementById(describedBy ?? "")?.textContent).toContain(
      "at least 12 characters",
    );
  });

  it("registers the account and opens the journey page with its first session", async () => {
    // Arrange
    const fetchMock = vi.fn(
      stubFetch([
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
        {
          path: "/api/v1/auth/register",
          method: "POST",
          respond: () => jsonResponse(201, successBody(SESSION_VIEW)),
        },
        {
          path: "/api/v1/journeys",
          respond: () => jsonResponse(200, successBody({ schema_version: 1, journeys: [] })),
        },
      ]),
    );
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/register");
    await screen.findByRole("button", { name: "Create account" });

    // Act
    typeInto("Email address", EMAIL);
    typeInto("Password", PASSWORD);
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));

    // Assert
    expect(await screen.findByRole("heading", { level: 1, name: "Journey" })).toBeDefined();
    const registerCall = fetchMock.mock.calls.find(
      (call) => String(call[0]) === "/api/v1/auth/register",
    );
    const body: unknown = JSON.parse(String(registerCall?.[1]?.body));
    expect(body).toEqual({ email: EMAIL, password: PASSWORD });
  });

  it("shows the server's own message when the password policy refuses the registration", async () => {
    // Arrange: the policy length is the server's rule, so its message is what the page renders.
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/auth/session", respond: () => jsonResponse(401, ANONYMOUS) },
        {
          path: "/api/v1/auth/register",
          method: "POST",
          respond: () =>
            jsonResponse(
              422,
              failureBody("INVALID_DOCUMENT", "a password must be at least 12 characters", {
                details: { field: "body.password" },
              }),
            ),
        },
      ]),
    );
    renderRoute("/register");
    await screen.findByRole("button", { name: "Create account" });

    // Act
    typeInto("Email address", EMAIL);
    typeInto("Password", "too-short");
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));

    // Assert
    const failure = await screen.findByRole("alert");
    expect(failure.textContent).toContain("a password must be at least 12 characters");
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Create an account");
  });
});
