import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import { ContractsPreviewPage } from "./ContractsPreviewPage";

/** The meta document the route publishes, with the dev-fixture flag the page obeys. */
const META_DOCUMENT = {
  schema_version: 1,
  build_id: "roleward/test",
  mode: "fixture",
  environment: "dev",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: true,
    live_provider: false,
    streaming_chat: false,
  },
};

/** The fixture-list success envelope with one synthetic scenario and no fixture text. */
const FIXTURES_BODY = {
  schema_version: 1,
  status: "complete",
  result: {
    schema_version: 1,
    scenarios: [
      {
        schema_version: 1,
        scenario_id: "backend-01",
        manifest_sha256: "a".repeat(64),
        synthetic: true,
      },
    ],
  },
};

/** The failure envelope the fixture route answers with when it is not registered. */
const NOT_FOUND_BODY = {
  schema_version: 1,
  status: "failed",
  result: {
    schema_version: 1,
    code: "NOT_FOUND",
    message: "The requested record is not available.",
    details: {},
    retryable: false,
  },
};

const fetchMock = vi.fn<typeof fetch>();

/**
 * Builds a JSON response for the stubbed fetch.
 * @param status HTTP status the response carries.
 * @param body Value to serialise as the response body.
 * @returns A response the client can read without a network round trip.
 */
function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * Reads the request path of one stubbed call.
 * @param input Value the client passed to fetch.
 * @returns The path the client requested, or an empty string for a non-string input.
 */
function requestedPath(input: RequestInfo | URL | undefined): string {
  return typeof input === "string" ? input : "";
}

/**
 * Renders the page with a fresh query client.
 */
function renderPage(): void {
  render(
    <AppProviders>
      <ContractsPreviewPage />
    </AppProviders>,
  );
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("ContractsPreviewPage", () => {
  it("shows the scenario identifier, manifest digest and synthetic marker", async () => {
    // Arrange
    fetchMock.mockImplementation((input) =>
      Promise.resolve(
        requestedPath(input) === "/api/v1/dev/fixtures"
          ? jsonResponse(200, FIXTURES_BODY)
          : jsonResponse(200, META_DOCUMENT),
      ),
    );

    // Act
    renderPage();

    // Assert
    expect(
      await screen.findByRole("heading", { level: 3, name: "backend-01" }),
    ).toBeDefined();
    expect(screen.getByText("a".repeat(64))).toBeDefined();
    expect(screen.getByText(/no real data/i)).toBeDefined();
    expect(screen.getByRole("heading", { level: 1, name: "Contracts preview" })).toBeDefined();
  });

  it("disables the fixture request when the metadata says the environment does not serve it", async () => {
    // Arrange
    const disabledMeta = {
      ...META_DOCUMENT,
      environment: "staging",
      feature_flags: { ...META_DOCUMENT.feature_flags, dev_fixtures: false },
    };
    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse(200, disabledMeta)));

    // Act
    renderPage();

    // Assert
    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "Fixture metadata is not available in this environment",
      }),
    ).toBeDefined();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(requestedPath(fetchMock.mock.calls[0]?.[0])).toBe("/api/v1/meta");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("treats a not-found fixture route as the expected production-like state", async () => {
    // Arrange
    fetchMock.mockImplementation((input) =>
      Promise.resolve(
        requestedPath(input) === "/api/v1/dev/fixtures"
          ? jsonResponse(404, NOT_FOUND_BODY)
          : jsonResponse(200, META_DOCUMENT),
      ),
    );

    // Act
    renderPage();

    // Assert
    expect(
      await screen.findByRole("heading", {
        level: 2,
        name: "Fixture metadata is not available in this environment",
      }),
    ).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("offers a retry and keeps the failure code when the scenario list fails", async () => {
    // Arrange
    const internalFailure = {
      schema_version: 1,
      status: "failed",
      result: {
        schema_version: 1,
        code: "INTERNAL",
        message: "The server returned a response this client cannot read.",
        details: {},
        retryable: false,
      },
    };
    fetchMock.mockImplementation((input) =>
      Promise.resolve(
        requestedPath(input) === "/api/v1/dev/fixtures"
          ? jsonResponse(500, internalFailure)
          : jsonResponse(200, META_DOCUMENT),
      ),
    );

    // Act
    renderPage();
    const alert = await screen.findByRole("alert");
    const callsBeforeRetry = fetchMock.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    // Assert
    expect(alert.textContent).toContain("The frozen scenario list could not be loaded.");
    expect(alert.textContent).toContain("INTERNAL");
    await waitFor(() => {
      expect(fetchMock.mock.calls.length).toBeGreaterThan(callsBeforeRetry);
    });
  });

  it("announces that the metadata is still loading", () => {
    // Arrange
    fetchMock.mockImplementation(() => new Promise<Response>(() => undefined));

    // Act
    renderPage();

    // Assert
    expect(screen.getByRole("status").textContent).toBe("Checking the API metadata");
  });

  it("states that the frozen set is empty when the route answers with no scenarios", async () => {
    // Arrange
    const emptyBody = {
      schema_version: 1,
      status: "complete",
      result: { schema_version: 1, scenarios: [] },
    };
    fetchMock.mockImplementation((input) =>
      Promise.resolve(
        requestedPath(input) === "/api/v1/dev/fixtures"
          ? jsonResponse(200, emptyBody)
          : jsonResponse(200, META_DOCUMENT),
      ),
    );

    // Act
    renderPage();

    // Assert
    expect(
      await screen.findByRole("heading", { level: 2, name: "No frozen scenarios were found" }),
    ).toBeDefined();
  });
});
