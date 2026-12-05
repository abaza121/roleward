import type {
  ApiErrorCode,
  ApiErrorDetails,
  JourneyDetail,
  JourneySummary,
  SessionView,
} from "../api/client";

/**
 * Synthetic contract fixtures and response builders shared by the component tests.
 *
 * Every value is invented for these tests: the address uses the reserved `.test` domain, the
 * password and CSRF token are obvious placeholders, and no fixture describes a real person. The
 * builders produce documents in the exact envelope shape the server publishes, so a test fails on
 * the page's behaviour rather than on a hand-built shape that drifted from the contract.
 */

/** The session view the auth routes answer with; the token is a synthetic placeholder. */
export const SESSION_VIEW: SessionView = {
  owner_id: "owner:01a24276-7600-71e9-a083-f932b7e2d623",
  email: "learner@example.test",
  csrf_token: "csrf-synthetic-token",
  expires_at: "2026-12-11T09:30:00Z",
};

/** A synthetic password that already satisfies the server's length policy. */
export const SYNTHETIC_PASSWORD = "synthetic passphrase 12";

/** The `/api/v1/meta` document, shaped as the route publishes it (no envelope). */
export const META_DOCUMENT = {
  schema_version: 1,
  build_id: "roleward/test",
  mode: "fixture",
  environment: "test",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: false,
    live_provider: false,
    streaming_chat: false,
  },
};

/** Journey identifier the journey fixtures use. */
export const JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d623";

/**
 * Builds a JSON response for a stubbed fetch.
 * @param status HTTP status the response carries.
 * @param body Value to serialise as the response body.
 * @returns A response the client can read without a network round trip.
 */
export function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * Wraps a typed payload in the success envelope the routes answer with.
 * @param result Payload the route documents for its success response.
 * @returns The enveloped document the server returns.
 */
export function successBody(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Builds the failure envelope one documented error is rendered from.
 * @param code Closed error code the server maps to a status.
 * @param message Safe message text the server publishes for the failure.
 * @param options Retryable flag and allowlisted details, when the failure carries them.
 * @returns The failure envelope document.
 */
export function failureBody(
  code: ApiErrorCode,
  message: string,
  options: { retryable?: boolean; details?: ApiErrorDetails } = {},
): unknown {
  return {
    schema_version: 1,
    status: "failed",
    result: {
      schema_version: 1,
      code,
      message,
      details: options.details ?? {},
      retryable: options.retryable ?? false,
    },
  };
}

/**
 * Builds a success response carrying the build metadata document.
 * @returns A response the metadata read can parse.
 */
export function metaResponse(): Response {
  return jsonResponse(200, META_DOCUMENT);
}

/**
 * Builds a success response carrying one session view.
 * @param view Session view the route reports; the shared synthetic one by default.
 * @returns A response the client and the session provider can read.
 */
export function sessionResponse(view: SessionView = SESSION_VIEW): Response {
  return jsonResponse(200, successBody(view));
}

/** One request a stub matched, as the test needs to see it. */
export type StubbedRequest = {
  /** Path the client requested, including the `/api/v1` prefix. */
  url: string;
  /** Upper-case HTTP method. */
  method: string;
  /** Parsed JSON body, or `undefined` when the request carried none. */
  body: unknown;
  /** Headers the client sent, readable case-insensitively. */
  headers: Headers;
};

/** One stubbed API answer. */
export type ApiStub = {
  /** Path below the API base, for example `/api/v1/auth/session`. */
  path: string;
  /** Method this answer belongs to; `GET` when omitted. */
  method?: "GET" | "POST" | "PATCH" | "DELETE";
  /** Builds the response, optionally waiting so the test can observe a pending request. */
  respond(request: StubbedRequest): Response | Promise<Response>;
};

/**
 * Builds a fetch stub from a table of method-and-path answers.
 *
 * The table keeps a test's expected traffic readable: an unmatched request rejects like a dropped
 * connection, so a page that asks for a route the test did not describe shows its failure state
 * instead of silently receiving an answer meant for another route. Stateful answers keep their own
 * state in the test's closure.
 * @param stubs Answers to match in order; the first matching method and path wins.
 * @returns A fetch implementation the test can install with `vi.stubGlobal`.
 */
export function stubFetch(stubs: readonly ApiStub[]): typeof fetch {
  return (input, init) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const match = stubs.find(
      (stub) => stub.path === url && (stub.method ?? "GET") === method,
    );
    if (match === undefined) {
      return Promise.reject(new Error(`unexpected request ${method} ${url}`));
    }
    const rawBody = init?.body;
    return Promise.resolve(
      match.respond({
        url,
        method,
        body: typeof rawBody === "string" ? JSON.parse(rawBody) : undefined,
        headers: new Headers(init?.headers),
      }),
    );
  };
}

/**
 * Builds one journey summary for the list route.
 * @param overrides Members to replace in the default summary.
 * @returns The list entry.
 */
export function journeySummary(overrides: Partial<JourneySummary> = {}): JourneySummary {
  return {
    schema_version: 1,
    journey_id: JOURNEY_ID,
    title: "Career transition",
    status: "active",
    mode: "career_transition",
    target_date: null,
    hours_per_week: 4,
    capacity_minutes: [240, 240, 240, 240, 240, 240],
    updated_at: "2026-12-04T10:14:00Z",
    version: 1,
    ...overrides,
  };
}

/**
 * Builds one journey detail document.
 *
 * The default is a six-week, four-hour career transition, which is the shape a create with the
 * form's defaults produces. A deadline-bound journey passes its own constraints, including the
 * capacity the learner declared for its partial final week.
 * @param overrides Members to replace in the default document.
 * @returns The journey document.
 */
export function journeyDetail(overrides: Partial<JourneyDetail> = {}): JourneyDetail {
  return {
    schema_version: 1,
    journey_id: JOURNEY_ID,
    title: "Career transition",
    status: "active",
    constraints: {
      schema_version: 1,
      mode: "career_transition",
      starts_on: "2026-12-04",
      duration_weeks: 6,
      target_date: null,
      week_capacity_minutes: [240, 240, 240, 240, 240, 240],
      total_cap_minutes: null,
    },
    hours_per_week: 4,
    final_week_capacity_minutes: null,
    updated_at: "2026-12-04T10:14:00Z",
    version: 1,
    ...overrides,
  };
}
