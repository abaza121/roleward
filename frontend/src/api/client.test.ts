import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  failureBody,
  jsonResponse,
  journeyDetail,
  journeySummary,
  JOURNEY_ID,
  SESSION_VIEW,
  successBody,
} from "../test/apiStubs";
import {
  ApiError,
  createJourney,
  getDevFixture,
  getJourney,
  getSession,
  listDevFixtures,
  listJourneys,
  registerAccount,
  signIn,
  signOut,
  updateJourney,
} from "./client";
import type { Fixture, FixtureList, JourneyCreatePayload, JourneyUpdatePayload } from "./client";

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
 * Reads one recorded request.
 * @param index Position of the request in the recorded order.
 * @returns The URL the client requested and the options it passed.
 */
function requestAt(index: number): { url: string; init: RequestInit | undefined } {
  const call = fetchMock.mock.calls[index];
  if (call === undefined) {
    throw new Error(`no request was recorded at index ${index}`);
  }
  return { url: String(call[0]), init: call[1] };
}

/**
 * Reads the JSON body one recorded request carried.
 * @param index Position of the request in the recorded order.
 * @returns The parsed body, still untyped until a test compares it.
 */
function bodyAt(index: number): unknown {
  const body = requestAt(index).init?.body;
  if (typeof body !== "string") {
    throw new Error(`the request at index ${index} carried no JSON text body`);
  }
  return JSON.parse(body);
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

/** The credential body both credential routes publish. */
const CREDENTIALS = {
  email: "learner@example.test",
  password: "synthetic passphrase 12",
};

/** The US-04 body a create sends: no title, owner, status or version member. */
const CREATE_PAYLOAD: JourneyCreatePayload = {
  mode: "career_transition",
  starts_on: "2026-12-04",
  duration_weeks: 6,
  target_date: null,
  hours_per_week: 4,
  total_cap_minutes: 1200,
};

/** The replacement body an update sends: the whole form plus the version it was read at. */
const UPDATE_PAYLOAD: JourneyUpdatePayload = { ...CREATE_PAYLOAD, expected_version: 1 };

/** The header values a write presents, held by the session provider in memory. */
const WRITE_HEADERS = {
  csrfToken: SESSION_VIEW.csrf_token,
  idempotencyKey: "8b0f0a2c-9e1d-4c3a-9f2b-1d5e7a6c4b21",
};

describe("getSession", () => {
  it("reads the session view from the documented envelope", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(SESSION_VIEW)));

    // Act
    const session = await getSession();

    // Assert
    expect(session).toEqual(SESSION_VIEW);
    expect(requestAt(0).url).toBe("/api/v1/auth/session");
  });

  it("surfaces a 401 as an UNAUTHENTICATED typed error instead of an empty session", async () => {
    // Arrange
    fetchMock.mockResolvedValue(
      jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required.")),
    );

    // Act
    const error = asApiError(await rejectionOf(getSession()));

    // Assert
    expect(error.status).toBe(401);
    expect(error.code).toBe("UNAUTHENTICATED");
    expect(error.message).toBe("Authentication is required.");
  });

  it("refuses a session view that carries no CSRF token", async () => {
    // Arrange: a token is copied into a request header, so an absent one must not become "undefined".
    fetchMock.mockResolvedValue(
      jsonResponse(200, successBody({ ...SESSION_VIEW, csrf_token: "" })),
    );

    // Act
    const error = asApiError(await rejectionOf(getSession()));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
  });
});

describe("signIn", () => {
  it("posts the credentials as JSON and returns the session view", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(SESSION_VIEW)));

    // Act
    const session = await signIn(CREDENTIALS);

    // Assert
    expect(session).toEqual(SESSION_VIEW);
    expect(requestAt(0).url).toBe("/api/v1/auth/login");
    expect(requestAt(0).init?.method).toBe("POST");
    expect(new Headers(requestAt(0).init?.headers).get("Content-Type")).toBe("application/json");
    expect(bodyAt(0)).toEqual(CREDENTIALS);
  });

  it("surfaces the generic 401 body the server answers for any rejected credential", async () => {
    // Arrange
    fetchMock.mockResolvedValue(
      jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required.")),
    );

    // Act
    const error = asApiError(await rejectionOf(signIn(CREDENTIALS)));

    // Assert
    expect(error.status).toBe(401);
    expect(error.message).toBe("Authentication is required.");
  });
});

describe("registerAccount", () => {
  it("posts the registration and returns the session it opened", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(201, successBody(SESSION_VIEW)));

    // Act
    const session = await registerAccount(CREDENTIALS);

    // Assert
    expect(session).toEqual(SESSION_VIEW);
    expect(requestAt(0).url).toBe("/api/v1/auth/register");
    expect(requestAt(0).init?.method).toBe("POST");
    expect(bodyAt(0)).toEqual(CREDENTIALS);
  });
});

describe("signOut", () => {
  it("sends the session's CSRF token on the logout request", async () => {
    // Arrange
    fetchMock.mockResolvedValue(
      jsonResponse(200, successBody({ schema_version: 1, logged_out: true })),
    );

    // Act
    await signOut(SESSION_VIEW.csrf_token);

    // Assert
    expect(requestAt(0).url).toBe("/api/v1/auth/logout");
    expect(requestAt(0).init?.method).toBe("POST");
    expect(new Headers(requestAt(0).init?.headers).get("X-CSRF-Token")).toBe(
      SESSION_VIEW.csrf_token,
    );
  });

  it("reports a success envelope that did not acknowledge the sign-out", async () => {
    // Arrange
    fetchMock.mockResolvedValue(jsonResponse(200, successBody({ schema_version: 1 })));

    // Act
    const error = asApiError(await rejectionOf(signOut(SESSION_VIEW.csrf_token)));

    // Assert
    expect(error.code).toBe("INTERNAL");
  });
});

describe("listJourneys", () => {
  it("returns the entries of the list envelope", async () => {
    // Arrange
    const summary = journeySummary();
    fetchMock.mockResolvedValue(
      jsonResponse(200, successBody({ schema_version: 1, journeys: [summary] })),
    );

    // Act
    const journeys = await listJourneys();

    // Assert
    expect(journeys).toEqual([summary]);
    expect(requestAt(0).url).toBe("/api/v1/journeys");
  });
});

describe("getJourney", () => {
  it("reads one journey through its encoded identifier", async () => {
    // Arrange
    const detail = journeyDetail();
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(detail)));

    // Act
    const journey = await getJourney("journey:01a2/4");

    // Assert
    expect(journey).toEqual(detail);
    expect(requestAt(0).url).toBe("/api/v1/journeys/journey%3A01a2%2F4");
  });
});

describe("createJourney", () => {
  it("posts the whole form with the CSRF token and the required idempotency key", async () => {
    // Arrange
    const detail = journeyDetail();
    fetchMock.mockResolvedValue(jsonResponse(201, successBody(detail)));

    // Act
    const journey = await createJourney(CREATE_PAYLOAD, WRITE_HEADERS);

    // Assert
    expect(journey).toEqual(detail);
    expect(requestAt(0).url).toBe("/api/v1/journeys");
    expect(requestAt(0).init?.method).toBe("POST");
    const headers = new Headers(requestAt(0).init?.headers);
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(headers.get("X-CSRF-Token")).toBe(WRITE_HEADERS.csrfToken);
    expect(headers.get("Idempotency-Key")).toBe(WRITE_HEADERS.idempotencyKey);
    expect(bodyAt(0)).toEqual(CREATE_PAYLOAD);
  });

  it("surfaces a 401 as a typed UNAUTHENTICATED failure so the caller can end the session", async () => {
    // Arrange
    fetchMock.mockResolvedValue(
      jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required.")),
    );

    // Act
    const error = asApiError(await rejectionOf(createJourney(CREATE_PAYLOAD, WRITE_HEADERS)));

    // Assert
    expect(error.status).toBe(401);
    expect(error.code).toBe("UNAUTHENTICATED");
  });

  it("keeps the allowlisted versions of a stale replacement", async () => {
    // Arrange
    fetchMock.mockResolvedValue(
      jsonResponse(
        409,
        failureBody(
          "STALE_VERSION",
          "The record changed since it was read; reload the current version and retry.",
          { retryable: true, details: { expected_version: 1, actual_version: 2 } },
        ),
      ),
    );
    const request = updateJourney(JOURNEY_ID, UPDATE_PAYLOAD, WRITE_HEADERS);

    // Act
    const error = asApiError(await rejectionOf(request));

    // Assert
    expect(error.status).toBe(409);
    expect(error.code).toBe("STALE_VERSION");
    expect(error.details).toEqual({ expected_version: 1, actual_version: 2 });
  });
});

describe("updateJourney", () => {
  it("patches the whole form with the expected version and both write headers", async () => {
    // Arrange
    const detail = journeyDetail({ version: 2 });
    fetchMock.mockResolvedValue(jsonResponse(200, successBody(detail)));

    // Act
    const journey = await updateJourney(JOURNEY_ID, UPDATE_PAYLOAD, WRITE_HEADERS);

    // Assert
    expect(journey.version).toBe(2);
    expect(requestAt(0).url).toBe(`/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`);
    expect(requestAt(0).init?.method).toBe("PATCH");
    const headers = new Headers(requestAt(0).init?.headers);
    expect(headers.get("X-CSRF-Token")).toBe(WRITE_HEADERS.csrfToken);
    expect(headers.get("Idempotency-Key")).toBe(WRITE_HEADERS.idempotencyKey);
    expect(bodyAt(0)).toEqual(UPDATE_PAYLOAD);
  });
});
