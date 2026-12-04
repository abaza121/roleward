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
