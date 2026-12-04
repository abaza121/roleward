/**
 * Typed browser client for the Roleward API.
 *
 * The shape of every route comes from `generated.d.ts`, which `npm run gen:api` writes from the
 * committed `backend/openapi.json`. Nothing here restates a server rule: a path, a payload member
 * or an error code that the server stops publishing fails `npm run typecheck` instead of surfacing
 * as an undefined value in a component.
 *
 * Three contracts hold for every call.
 *
 * **Versioned paths.** A caller names a route relative to `/api/v1`; the base path lives here, so
 * no component builds a URL and the Vite dev proxy and the same-origin build both keep working.
 *
 * **Enveloped responses.** A successful response is `{status: "complete", result, schema_version}`
 * and a failed one is `{status: "failed", result, schema_version}`. The two share the `status`
 * discriminant, so one check separates them: `unwrap` returns the typed `result` of a success and
 * `ApiError` is thrown for a failure.
 *
 * **Untrusted responses.** A response body is parsed as `unknown` before it is read. The envelope
 * checks prove the members this client consumes; they do not re-validate the whole generated
 * contract, because the payload is produced by this project's own server and re-implementing the
 * schema here would duplicate it. A response that is neither shape — an HTML error page from a
 * proxy, a truncated body — becomes `INTERNAL` with a fixed message, never a render of foreign text.
 *
 * **Session authority.** The session cookie is `HttpOnly`, so no script reads it; this module never
 * stores it, and the session view it returns lives in the caller's memory. An unsafe write carries
 * the session's `X-CSRF-Token` from that view and the `Idempotency-Key` the route documents, both
 * passed in by the caller: nothing is read from `localStorage`, a URL or a module-level variable.
 */

import type { components } from "./generated";

/** Component schemas the generated document publishes for this client. */
type Schemas = components["schemas"];

/** One closed error code of the failure envelope. A caller switches on this, never on a string. */
export type ApiErrorCode = Schemas["ErrorCode"];

/** Allowlisted structured facts a failure may carry; empty when the server has nothing safe to add. */
export type ApiErrorDetails = Schemas["OperationFailure"]["details"];

/** Metadata of one frozen scenario: identity, manifest digest and the synthetic marker. */
export type FixtureSummary = Schemas["DevScenarioSummary"];

/** Payload of the dev fixture-list route. */
export type FixtureList = Schemas["DevFixturesResult"];

/** Payload of the dev fetch-one route: identity, verified file set and the loader's typed inputs. */
export type Fixture = Schemas["DevFixtureResult"];

/** The whole `/api/v1/meta` document. Unlike the operation routes it is not wrapped in an envelope. */
export type Meta = Schemas["MetaResponse"];

/**
 * The metadata members the shell renders.
 *
 * `getMeta` proves exactly these members, so a badge never prints an absent value and a missing
 * dev-fixture flag disables the request rather than being read as permission for it.
 */
export type MetaSummary = Pick<Meta, "mode" | "environment" | "build_id"> & {
  feature_flags: Pick<Meta["feature_flags"], "dev_fixtures">;
};

/** The session view a signed-in client holds in memory, without the contract-version member. */
export type SessionView = Omit<Schemas["SessionResult"], "schema_version">;

/** Preparation mode of one journey, as the contract publishes it. */
export type JourneyMode = Schemas["JourneyMode"];

/** One entry of the journey list: the summary a resume decision is made from. */
export type JourneySummary = Schemas["JourneySummaryResult"];

/** The journey document a create, read or update returns. */
export type JourneyDetail = Schemas["JourneyDetailResult"];

/** Body of a create, exactly as `POST /api/v1/journeys` publishes it. */
export type JourneyCreatePayload = Schemas["CreateJourneyRequest"];

/** Body of a replacement, exactly as `PATCH /api/v1/journeys/{journey_id}` publishes it. */
export type JourneyUpdatePayload = Schemas["UpdateJourneyRequest"];

/** Safe text reported when a response is not the documented envelope. It echoes no server text. */
const UNREADABLE_MESSAGE = "The server returned a response this client cannot read.";

/** Base path every versioned route sits under. The dev server proxies it to the API. */
const API_BASE_PATH = "/api/v1";

/** A failed request, carrying the failure envelope's typed error document. */
export class ApiError extends Error {
  /** HTTP status of the failed response, for example `404` or `503`. */
  readonly status: number;

  /** Closed code the caller switches on, for example `NOT_FOUND`. */
  readonly code: ApiErrorCode;

  /** Allowlisted structured facts about the failure; always an object, empty when none apply. */
  readonly details: ApiErrorDetails;

  /** Whether retrying the same request may succeed. */
  readonly retryable: boolean;

  /**
   * Builds one typed failure from a validated failure envelope result.
   * @param status HTTP status the response carried.
   * @param failure Error document from the envelope's `result`.
   */
  constructor(status: number, failure: Schemas["OperationFailure"]) {
    super(failure.message);
    this.name = "ApiError";
    this.status = status;
    this.code = failure.code;
    this.details = failure.details;
    this.retryable = failure.retryable;
  }

  /**
   * Builds the failure reported when a response is not a documented envelope or payload.
   * @param status HTTP status the response carried, or `0` when no response arrived.
   * @returns An `INTERNAL` failure with a fixed message and no details.
   */
  static unreadable(status: number): ApiError {
    return new ApiError(status, {
      code: "INTERNAL",
      message: UNREADABLE_MESSAGE,
      details: {},
      retryable: false,
      schema_version: 1,
    });
  }
}

/** A JSON object parsed from a response, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/**
 * Reports whether a parsed response is a non-null JSON object.
 * @param value Parsed response body, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reports whether a parsed response is the failure envelope.
 *
 * The check proves the members this client reads — `status`, and the code, message, details and
 * retryable flag of the error document — rather than restating the generated schema field by field.
 * @param document Parsed response body, still untrusted.
 * @returns True when the document is a failure envelope with a readable error document.
 */
function isFailureDocument(document: unknown): document is {
  status: "failed";
  result: Schemas["OperationFailure"];
} {
  if (!isRecord(document) || document.status !== "failed") {
    return false;
  }
  const result = document.result;
  return (
    isRecord(result) &&
    typeof result.code === "string" &&
    typeof result.message === "string" &&
    typeof result.details === "object" &&
    result.details !== null &&
    typeof result.retryable === "boolean"
  );
}

/**
 * Reports whether a parsed response is a success envelope carrying a result.
 * @param document Parsed response body, still untrusted.
 * @returns True when `status` is `complete` and a `result` member is present.
 */
function isSuccessDocument(document: unknown): document is { status: "complete"; result: unknown } {
  return (
    isRecord(document) && document.status === "complete" && Object.hasOwn(document, "result")
  );
}

/**
 * Reports whether one untrusted member is a string with at least one character.
 * @param value Member of a parsed document.
 * @returns True when the value is safe to render as a non-empty label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether a parsed document carries every metadata member the shell renders.
 *
 * The check is deliberately narrower than `Meta`: this client reads a badge and one feature flag,
 * and proving the members it reads is what keeps an unread document from becoming `undefined` in
 * the header. The rest of the document is the generated contract's business, not this guard's.
 * @param document Parsed response body, still untrusted.
 * @returns True when mode, environment, build identifier and the dev-fixture flag are readable.
 */
function isMetaSummary(document: unknown): document is MetaSummary {
  if (!isRecord(document)) {
    return false;
  }
  const featureFlags = document.feature_flags;
  return (
    (document.mode === "fixture" || document.mode === "live") &&
    isNonEmptyString(document.environment) &&
    isNonEmptyString(document.build_id) &&
    isRecord(featureFlags) &&
    typeof featureFlags.dev_fixtures === "boolean"
  );
}

/**
 * Reports whether a parsed response carries every member of the session view.
 *
 * The session view is the one payload this client copies into a request header, so its unsafe
 * members are proved before use: a `csrf_token` that is absent would otherwise be sent as the
 * string `undefined`. The check proves presence and type, not the server's own validation rules.
 * @param value Parsed payload of a session envelope, still untrusted.
 * @returns True when the four members a client holds are readable strings.
 */
function isSessionView(value: unknown): value is SessionView {
  return (
    isRecord(value) &&
    isNonEmptyString(value.owner_id) &&
    isNonEmptyString(value.email) &&
    isNonEmptyString(value.csrf_token) &&
    isNonEmptyString(value.expires_at)
  );
}

/** One parsed response: the status a caller may report and the body it still has to check. */
type ParsedResponse = {
  /** HTTP status the response carried. */
  status: number;
  /** Parsed body, `undefined` when the body was not JSON. */
  document: unknown;
};

/**
 * Requests one route and parses its body, throwing for a documented failure.
 *
 * A failure envelope is turned into `ApiError` before the status is inspected, because the envelope
 * is the server's own authority on what went wrong: a 503 may be `SOURCE_UNAVAILABLE` and a 422 is
 * `INVALID_DOCUMENT` with a `field` detail.
 * @param path Route below `/api/v1`, for example `/dev/fixtures`.
 * @param init Optional fetch options; headers are merged over the JSON defaults.
 * @returns The response status and its parsed body, unchecked beyond the failure envelope.
 * @throws ApiError If the response is a failure envelope, or is not ok and carries no envelope.
 */
async function requestJson(path: string, init?: RequestInit): Promise<ParsedResponse> {
  const response = await fetch(`${API_BASE_PATH}${path}`, {
    ...init,
    headers: { Accept: "application/json", ...init?.headers },
  });
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    // A truncated or non-JSON body is not the envelope; the status check below reports it.
    document = undefined;
  }
  if (isFailureDocument(document)) {
    throw new ApiError(response.status, document.result);
  }
  if (!response.ok) {
    throw ApiError.unreadable(response.status);
  }
  return { status: response.status, document };
}

/**
 * Unwraps the `result` of a success envelope into the caller's generated payload type.
 *
 * The envelope check proves the discriminant and the presence of a result; the payload itself
 * arrives from this project's own server and its type is the generated contract, so the one
 * assertion here is the deliberate narrowing at the network boundary rather than a second copy of
 * the schema. Every caller passes the payload type its route documents, and `tsc` proves the call
 * site against it.
 * @param response Parsed response whose body is still unknown.
 * @returns The typed payload of the success envelope.
 * @throws ApiError If the body is not a success envelope.
 */
function unwrap<TResult>(response: ParsedResponse): TResult {
  if (!isSuccessDocument(response.document)) {
    throw ApiError.unreadable(response.status);
  }
  return response.document.result as TResult;
}

/**
 * Unwraps a session envelope and proves the members the client keeps in memory.
 * @param response Parsed response whose body is still unknown.
 * @returns The session view, with no cookie value and no contract-version member.
 * @throws ApiError If the body is not a success envelope carrying a readable session view.
 */
function sessionFrom(response: ParsedResponse): SessionView {
  const view = unwrap<unknown>(response);
  if (!isSessionView(view)) {
    throw ApiError.unreadable(response.status);
  }
  return view;
}

/** Header options of one unsafe, JSON-bodied request. */
type JsonRequestOptions = {
  /** Method the route documents for the write. */
  method: "POST" | "PATCH";
  /** Value serialised as the JSON body; omitted for a route that takes none. */
  body?: unknown;
  /** Session token the route requires in `X-CSRF-Token`; omitted only where the route takes none. */
  csrfToken?: string;
  /** Replay key the create and update routes require; omitted elsewhere. */
  idempotencyKey?: string;
};

/**
 * Builds the headers of one JSON write.
 *
 * The values are copied from the caller's in-memory arguments on every call, so a retry after a
 * reload uses the token the session read returned rather than a copy this module remembered.
 * @param options Method, body and the per-request credentials.
 * @returns A plain header record, merged over the client's defaults by `requestJson`.
 */
function jsonHeaders(options: JsonRequestOptions): Record<string, string> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (options.csrfToken !== undefined) {
    headers["X-CSRF-Token"] = options.csrfToken;
  }
  if (options.idempotencyKey !== undefined) {
    headers["Idempotency-Key"] = options.idempotencyKey;
  }
  return headers;
}

/**
 * Sends one JSON-bodied write and returns its parsed response for the caller to unwrap.
 * @param path Route below `/api/v1`, for example `/journeys`.
 * @param options Method, body and the per-request credentials.
 * @returns The response status and its parsed body.
 * @throws ApiError For any documented failure envelope, or an unenveloped non-ok response.
 */
async function requestWrite(
  path: string,
  options: JsonRequestOptions,
): Promise<ParsedResponse> {
  return requestJson(path, {
    method: options.method,
    headers: jsonHeaders(options),
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
}

/**
 * Lists the frozen evaluation scenarios the dev server exposes.
 *
 * The route exists only while `ROLEWARD_ENV=dev`; outside that environment it is not registered, so
 * the call fails with `NOT_FOUND` exactly as a request to an unknown route does.
 * @returns One metadata entry per scenario: identity, manifest digest and the synthetic marker.
 * @throws ApiError With `NOT_FOUND` outside the dev environment, or when the response is unreadable.
 */
export async function listDevFixtures(): Promise<FixtureList> {
  const response = await requestJson("/dev/fixtures");
  return unwrap<FixtureList>(response);
}

/**
 * Reads one frozen scenario and its typed inputs through the fixture loader.
 * @param scenarioId Scenario directory name, for example `backend-01`; URL-encoded here.
 * @returns The scenario's identity, verified file set and typed inputs.
 * @throws ApiError With `NOT_FOUND` for an unknown scenario or outside the dev environment, with
 * `INVALID_DOCUMENT` when the identifier does not match the documented pattern, and with
 * `INTERNAL` when the response is unreadable.
 */
export async function getDevFixture(scenarioId: string): Promise<Fixture> {
  const response = await requestJson(`/dev/fixtures/${encodeURIComponent(scenarioId)}`);
  return unwrap<Fixture>(response);
}

/**
 * Reads the build metadata the shell's badges and feature flags are derived from.
 *
 * `/api/v1/meta` answers with the bare `MetaResponse` document rather than an operation envelope:
 * it is the handshake a client performs before it trusts a response shape. A failure is still an
 * envelope, so `requestJson` reports it as `ApiError` exactly as it does for every other route.
 * @returns Mode, environment, build identifier and the dev-fixture flag, member by member proved.
 * @throws ApiError With `INTERNAL` when the document is not the shape the contract publishes.
 */
export async function getMeta(): Promise<MetaSummary> {
  const response = await requestJson("/meta");
  if (!isMetaSummary(response.document)) {
    throw ApiError.unreadable(response.status);
  }
  return response.document;
}

/**
 * Reads the session the browser's cookie resolves to.
 *
 * This is the route a reload uses: the cookie is `HttpOnly`, so the only way back into a session is
 * to ask the server, and the CSRF token a later write must echo comes from this response rather
 * than from anything stored in the browser.
 * @returns The session view: owner, email, CSRF token and expiry, with no cookie value.
 * @throws ApiError With `UNAUTHENTICATED` (401) when no session is presented, and with `INTERNAL`
 * when a 200 body is not the documented session envelope.
 */
export async function getSession(): Promise<SessionView> {
  const response = await requestJson("/auth/session");
  return sessionFrom(response);
}

/**
 * Registers a new account and opens its first session.
 * @param credentials Address and password, exactly as the register route publishes them.
 * @returns The session view the response sets the cookie for, held in memory by the caller.
 * @throws ApiError With `POLICY_REJECTED` (409) when the address already has an account, or
 * `INVALID_DOCUMENT` (422) when the address or password does not satisfy the documented shape.
 */
export async function registerAccount(
  credentials: Schemas["RegisterRequest"],
): Promise<SessionView> {
  const response = await requestWrite("/auth/register", {
    method: "POST",
    body: credentials,
  });
  return sessionFrom(response);
}

/**
 * Signs in with an existing credential and opens a session.
 * @param credentials Address and password, exactly as the sign-in route publishes them.
 * @returns The session view the response sets the cookie for, held in memory by the caller.
 * @throws ApiError With `UNAUTHENTICATED` (401) for any credential that matches no account; the
 * server answers an unknown address and a wrong password identically.
 */
export async function signIn(credentials: Schemas["LoginRequest"]): Promise<SessionView> {
  const response = await requestWrite("/auth/login", {
    method: "POST",
    body: credentials,
  });
  return sessionFrom(response);
}

/**
 * Deletes the current session on the server and expires its cookie.
 *
 * The route requires the session's CSRF token, which the caller holds in memory, so a cross-site
 * request cannot end a session it cannot prove.
 * @param csrfToken Token from the session view that is being ended.
 * @throws ApiError With `ACCESS_DENIED` (403) when the token does not match, or `UNAUTHENTICATED`
 * (401) when the session has already expired.
 */
export async function signOut(csrfToken: string): Promise<void> {
  const response = await requestWrite("/auth/logout", { method: "POST", csrfToken });
  const result = unwrap<Schemas["LogoutResult"]>(response);
  // The route answers `logged_out: true` only after the session row is gone; read it so a
  // success envelope that omitted the payload is reported as unreadable instead of as a sign-out.
  if (result.logged_out !== true) {
    throw ApiError.unreadable(response.status);
  }
}

/**
 * Lists the signed-in account's journeys, newest change first.
 * @returns One summary per journey; empty when the account has none.
 * @throws ApiError With `UNAUTHENTICATED` (401) when the session has expired.
 */
export async function listJourneys(): Promise<JourneySummary[]> {
  const response = await requestJson("/journeys");
  const result = unwrap<Schemas["JourneyListResult"]>(response);
  return result.journeys;
}

/**
 * Reads one journey, including the constraints a resumed form is rebuilt from.
 * @param journeyId Journey identifier from the list, encoded into one path segment.
 * @returns The journey document with its current version.
 * @throws ApiError With `NOT_FOUND` (404) for an unknown or another account's identifier, which
 * the server answers identically, and `UNAUTHENTICATED` (401) when the session has expired.
 */
export async function getJourney(journeyId: string): Promise<JourneyDetail> {
  const response = await requestJson(`/journeys/${encodeURIComponent(journeyId)}`);
  return unwrap<JourneyDetail>(response);
}

/**
 * Creates the account's active journey from the constraint form.
 * @param payload The whole US-04 form; no owner, journey or version member is accepted.
 * @param headers The session's CSRF token and a caller-generated idempotency key.
 * @returns The committed journey at version 1, or the original journey a replay commits.
 * @throws ApiError With `POLICY_REJECTED` (422) when the account already has an active journey,
 * `STALE_VERSION` or `IDEMPOTENCY_CONFLICT` (409) for a key that committed something else, and
 * `ACCESS_DENIED` (403) for a rejected CSRF token.
 */
export async function createJourney(
  payload: JourneyCreatePayload,
  headers: { csrfToken: string; idempotencyKey: string },
): Promise<JourneyDetail> {
  const response = await requestWrite("/journeys", {
    method: "POST",
    body: payload,
    csrfToken: headers.csrfToken,
    idempotencyKey: headers.idempotencyKey,
  });
  return unwrap<JourneyDetail>(response);
}

/**
 * Replaces one journey's constraints, asserting the version the client last read.
 * @param journeyId Journey to replace.
 * @param payload The whole form plus `expected_version`; there is no partial update.
 * @param headers The session's CSRF token and a caller-generated idempotency key.
 * @returns The journey at its new version; a replay of the same key returns it unchanged.
 * @throws ApiError With `STALE_VERSION` (409) and both versions in the details when the stored
 * journey changed, `NOT_FOUND` (404) for an identifier the caller cannot see, and
 * `ACCESS_DENIED` (403) for a rejected CSRF token.
 */
export async function updateJourney(
  journeyId: string,
  payload: JourneyUpdatePayload,
  headers: { csrfToken: string; idempotencyKey: string },
): Promise<JourneyDetail> {
  const response = await requestWrite(`/journeys/${encodeURIComponent(journeyId)}`, {
    method: "PATCH",
    body: payload,
    csrfToken: headers.csrfToken,
    idempotencyKey: headers.idempotencyKey,
  });
  return unwrap<JourneyDetail>(response);
}

/**
 * Reports whether a failure means the requested route or record is not available.
 *
 * The shell uses this to tell an expected state from a defect: outside the development environment
 * the fixture routes are not registered at all, so `NOT_FOUND` renders a disabled panel instead of
 * an error page. A bare 404 without an envelope counts too, because a proxy can answer before the
 * application does.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns True for a documented `NOT_FOUND` failure or an unenveloped 404 response.
 */
export function isNotFoundError(error: unknown): boolean {
  return error instanceof ApiError && (error.code === "NOT_FOUND" || error.status === 404);
}
