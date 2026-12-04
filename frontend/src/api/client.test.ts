import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, getDevFixture, listDevFixtures } from "./client";
import type { Fixture, FixtureList } from "./client";

/** A frozen scenario as the dev list route reports it, with no fixture content. */
const LIST_PAYLOAD: FixtureList = {
  schema_version: 1,
  scenarios: [
    {
      schema_version: 1,
      scenario_id: "backend-01",
      manifest_sha256: "a".repeat(64),
      synthetic: true,
    },
  ],
};

/** One scenario's payload as the fetch-one route reports it. */
const FIXTURE_PAYLOAD: Fixture = {
  schema_version: 1,
  scenario_id: "backend-01",
  manifest_sha256: "a".repeat(64),
  synthetic: true,
  files: [{ schema_version: 1, path: "job.txt", bytes: 12, sha256: "b".repeat(64) }],
  job_text: "Synthetic advert.",
  candidate_text: null,
  constraints: null,
  constraints_note: "No constraints file.",
  answers: {},
  sources: {},
  pack: null,
  review_corrections: null,
  unknown_entries: [],
};

/** The failure envelope F1 defines, with the safe not-found text every missing record carries. */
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
 * Wraps a typed payload in the success envelope the routes answer with.
 * @param result Payload the route documents for its `200` response.
 * @returns The enveloped document the server returns.
 */
function successBody(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Resolves with the rejection reason of a promise expected to fail.
 * @param promise Request promise that must reject.
 * @returns The rejection reason, still `unknown` until a test narrows it.
 */
async function rejectionOf(promise: Promise<unknown>): Promise<unknown> {
  try {
    await promise;
  } catch (reason: unknown) {
    return reason;
  }
  throw new Error("expected the request to fail, but it resolved");
}

/**
 * Narrows a rejection reason to the typed failure the client reports.
 * @param reason Rejection reason captured from a failed request.
 * @returns The same value, typed as `ApiError`.
 */
function asApiError(reason: unknown): ApiError {
  if (!(reason instanceof ApiError)) {
    throw new Error(`expected an ApiError, received ${String(reason)}`);
  }
  return reason;
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("listDevFixtures", () => {
  it("unwraps the success envelope into the generated payload type", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(LIST_PAYLOAD)));

    // Act
    const result = await listDevFixtures();

    // Assert
    expect(result).toEqual(LIST_PAYLOAD);
    expect(result.scenarios[0]?.scenario_id).toBe("backend-01");
  });

  it("requests the versioned dev path and asks for JSON", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(LIST_PAYLOAD)));

    // Act
    await listDevFixtures();

    // Assert
    const firstCall = fetchMock.mock.calls[0];
    expect(firstCall?.[0]).toBe("/api/v1/dev/fixtures");
    expect(new Headers(firstCall?.[1]?.headers).get("Accept")).toBe("application/json");
  });
});

describe("getDevFixture", () => {
  it("returns the typed scenario payload for a successful response", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(FIXTURE_PAYLOAD)));

    // Act
    const result = await getDevFixture("backend-01");

    // Assert
    expect(result).toEqual(FIXTURE_PAYLOAD);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/dev/fixtures/backend-01");
  });

  it("percent-encodes the identifier into one path segment", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(FIXTURE_PAYLOAD)));

    // Act
    await getDevFixture("a/b");

    // Assert
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/dev/fixtures/a%2Fb");
  });

  it("turns a failure envelope into a typed error carrying the structured document", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(404, NOT_FOUND_BODY));

    // Act
    const error = asApiError(await rejectionOf(getDevFixture("missing-scenario")));
    const observed = {
      name: error.name,
      status: error.status,
      code: error.code,
      message: error.message,
      details: error.details,
      retryable: error.retryable,
    };

    // Assert
    expect(observed).toEqual({
      name: "ApiError",
      status: 404,
      code: "NOT_FOUND",
      message: "The requested record is not available.",
      details: {},
      retryable: false,
    });
  });

  it("keeps the allowlisted details of a rejected request", async () => {
    // Arrange
    const rejectedBody = {
      schema_version: 1,
      status: "failed",
      result: {
        schema_version: 1,
        code: "INVALID_DOCUMENT",
        message: "The request does not satisfy the API contract.",
        details: { field: "path.scenario_id" },
        retryable: false,
      },
    };
    fetchMock.mockResolvedValue(jsonResponse(422, rejectedBody));

    // Act
    const error = asApiError(await rejectionOf(getDevFixture("Backend_01")));

    // Assert
    expect(error.code).toBe("INVALID_DOCUMENT");
    expect(error.details).toEqual({ field: "path.scenario_id" });
    expect(error.status).toBe(422);
  });

  it("reports a retryable provider failure as retryable", async () => {
    // Arrange
    const unavailableBody = {
      schema_version: 1,
      status: "failed",
      result: {
        schema_version: 1,
        code: "PROVIDER_UNAVAILABLE",
        message: "The provider is temporarily unavailable.",
        details: { retry_after_seconds: 5 },
        retryable: true,
      },
    };
    fetchMock.mockResolvedValue(jsonResponse(503, unavailableBody));

    // Act
    const error = asApiError(await rejectionOf(listDevFixtures()));

    // Assert
    expect(error.retryable).toBe(true);
    expect(error.details).toEqual({ retry_after_seconds: 5 });
  });

  it("reports a response that is not an envelope instead of throwing a parse error", async () => {
    // Arrange
    fetchMock.mockResolvedValue(
      new Response("<!doctype html><title>502</title>", {
        status: 502,
        headers: { "Content-Type": "text/html" },
      }),
    );

    // Act
    const error = asApiError(await rejectionOf(listDevFixtures()));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.message).toBe("The server returned a response this client cannot read.");
    expect(error.status).toBe(502);
    expect(error.retryable).toBe(false);
    expect(error.details).toEqual({});
  });

  it("reports a body that is not a success envelope as unreadable", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, { unexpected: "shape" }));

    // Act
    const error = asApiError(await rejectionOf(listDevFixtures()));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
  });
});
