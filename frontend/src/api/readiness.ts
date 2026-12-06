/**
 * Typed same-origin read of one journey's readiness report (I4.05; PRD `ReadinessReport`).
 *
 * One operation, taken from `generated.d.ts`: `GET /api/v1/journeys/{journey_id}/readiness`, with
 * the optional `plan_version` pin the route documents. The path is the generated template rather
 * than a string written here, so a route the server stops publishing fails `npm run typecheck`
 * instead of becoming a 404 at runtime.
 *
 * **One read, no opinion.** This module returns the report the server folded: item coverage,
 * priorities, evidence and objective identifiers, the runtime's reason and the one next action. It
 * adds no count, no percentage, no score and no prediction of its own. Grouping and counting are
 * the page's presentation of these rows, and even there the arithmetic is only "how many rows did
 * the server assign to this coverage state".
 *
 * **Untrusted payload.** The response is parsed as `unknown` and the envelope is proved before the
 * report is read, exactly as `api/client.ts` does. The report's members are then proved one by one
 * — every identifier, every closed coverage and priority value, the two identifier lists, the
 * optional narration and the optional next action — because a document that is missing a member
 * would otherwise reach a component as `undefined` and render a blank row. A payload that fails
 * the check is reported as `INTERNAL` with the client's fixed message, never as a foreign value.
 *
 * **Session authority.** The route is a plain `GET` with no CSRF token and no replay key; the
 * session cookie is the authority and the journey identifier is the caller's authorised read. This
 * module stores nothing, reads no storage and keeps no credential.
 */
import { ApiError } from "./client";
import type { components, paths } from "./generated";

/** Coverage of one requirement in the report, from the contract's closed set (I4.05). */
export type ReadinessCoverage = components["schemas"]["ReadinessCoverage"];

/** Priority one requirement carries, from the contract's closed set (Engine Spec §5.2, §5.4). */
export type ReadinessPriority = components["schemas"]["RequirementPriority"];

/** One row of the report: coverage of one employer requirement, with its evidence and reason. */
export type ReadinessItem = components["schemas"]["ReadinessItem"];

/** The one activity the runtime recommends next, or the shape of its absent recommendation. */
export type NextAction = components["schemas"]["NextAction"];

/** The whole document the readiness route returns. */
export type ReadinessReport = components["schemas"]["ReadinessReport"];

/** Arguments of the one readiness read. */
export type ReadinessRead = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Exact approved plan version to report on, or null for the journey's active version. */
  readonly planVersion?: number | null;
  /** Abort signal the read is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
};

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template of one journey's readiness route. */
const READINESS_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/readiness`> =
  "/api/v1/journeys/{journey_id}/readiness";

/** Every coverage value the contract publishes, in the order the page groups them. */
const COVERAGE_VALUES: readonly ReadinessCoverage[] = ["adequate", "partial", "missing"];

/** Every priority value the contract publishes. */
const PRIORITY_VALUES: readonly ReadinessPriority[] = ["essential", "desirable", "uncertain"];

/** One JSON object parsed from a response, before any member is trusted. */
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
 * Reports whether a parsed response is the shared failure envelope.
 *
 * The check proves the members this module consumes — the discriminant and the error document's
 * code, message, details and retryable flag — rather than restating the generated schema.
 * @param document Parsed response body, still untrusted.
 * @returns True when the document is a failure envelope with a readable error document.
 */
function isFailureDocument(document: unknown): document is {
  status: "failed";
  result: components["schemas"]["OperationFailure"];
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
  return isRecord(document) && document.status === "complete" && Object.hasOwn(document, "result");
}

/**
 * Reports whether a member is a string with at least one character.
 * @param value Member of a parsed document.
 * @returns True when the value may be rendered as a non-empty label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether a member is a list of non-empty strings.
 *
 * The identifier lists are the part of a row a component iterates, so a non-array or an element
 * that is not a string would become an unreadable render rather than a typed value.
 * @param value Member of a parsed document.
 * @returns True when the value is an array of non-empty strings.
 */
function isIdentifierList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((entry: unknown) => isNonEmptyString(entry));
}

/**
 * Reports whether a member is one of the contract's coverage values.
 * @param value Member of a parsed document.
 * @returns True for `adequate`, `partial` or `missing`.
 */
function isCoverage(value: unknown): value is ReadinessCoverage {
  return COVERAGE_VALUES.some((coverage) => coverage === value);
}

/**
 * Reports whether a member is one of the contract's priority values.
 * @param value Member of a parsed document.
 * @returns True for `essential`, `desirable` or `uncertain`.
 */
function isPriority(value: unknown): value is ReadinessPriority {
  return PRIORITY_VALUES.some((priority) => priority === value);
}

/**
 * Reports whether a member is a record version, the contract's closed positive-integer type.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least one.
 */
function isRecordVersion(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1;
}

/**
 * Reports whether a member is an event watermark, the contract's closed non-negative integer type.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least zero.
 */
function isWatermark(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/**
 * Reports whether a parsed member carries every field of one readiness row the page renders.
 *
 * The check proves what the components read: the requirement identifier, the two closed
 * classifications, the two identifier lists, the runtime's reason and the review flag. Nothing
 * else is re-validated, because the rest of the document is the generated contract's business.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as a readiness row.
 */
function isReadinessItem(value: unknown): value is ReadinessItem {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.requirement_id) &&
    isPriority(value.priority) &&
    isCoverage(value.coverage) &&
    isIdentifierList(value.evidence_ids) &&
    isIdentifierList(value.objective_ids) &&
    isNonEmptyString(value.reason) &&
    typeof value.needs_review === "boolean"
  );
}

/**
 * Reports whether a parsed member carries every field of the next action the page renders.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as the recommendation.
 */
function isNextAction(value: unknown): value is NextAction {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.activity_id) &&
    isNonEmptyString(value.title) &&
    typeof value.minutes === "number" &&
    Number.isInteger(value.minutes) &&
    value.minutes >= 1 &&
    isNonEmptyString(value.reason) &&
    isIdentifierList(value.objective_ids) &&
    isIdentifierList(value.evidence_ids)
  );
}

/**
 * Reports whether a parsed member carries every field of the readiness report the page reads.
 *
 * `narration` and `next_action` are optional in the contract, so an absent or null value is
 * accepted; a value of the wrong shape is not, because the page would show it as literal prose or
 * as a missing recommendation rather than as the document that was sent.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as a readiness report.
 */
function isReadinessReport(value: unknown): value is ReadinessReport {
  if (!isRecord(value)) {
    return false;
  }
  const narration = value.narration;
  const nextAction = value.next_action;
  return (
    value.schema_version === 1 &&
    isNonEmptyString(value.plan_id) &&
    isRecordVersion(value.plan_version) &&
    isNonEmptyString(value.policy_version) &&
    isWatermark(value.watermark) &&
    Array.isArray(value.items) &&
    value.items.every((item: unknown) => isReadinessItem(item)) &&
    (narration === undefined || narration === null || isNonEmptyString(narration)) &&
    (nextAction === undefined || nextAction === null || isNextAction(nextAction))
  );
}

/** One parsed response: the status a failure is reported with and the payload it still has to prove. */
type ParsedResponse = {
  /** HTTP status the response carried. */
  readonly status: number;
  /** `result` member of the success envelope, still untrusted until the caller proves its members. */
  readonly payload: unknown;
};

/**
 * Requests the readiness route and parses its body, throwing for a documented failure.
 *
 * A failure envelope becomes the shell's `ApiError` before the status is inspected, so a caller
 * switches on the generated code and on `retryable` rather than on message text. A response that is
 * neither a failure envelope nor a success envelope becomes `INTERNAL` with the client's fixed
 * message, which is the same narrowing `api/client.ts` performs at its own boundary; the caller
 * then proves the payload's own members before it renders anything.
 * @param path Versioned path below `/api/v1`, built from the generated template.
 * @param signal Abort signal the request is cancelled with.
 * @returns The HTTP status and the still-untrusted payload of the success envelope.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body
 * that is not the documented success envelope.
 */
async function requestReport(path: string, signal?: AbortSignal): Promise<ParsedResponse> {
  const response = await fetch(path, {
    method: "GET",
    headers: { Accept: "application/json" },
    signal,
  });
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    // A truncated or non-JSON body is not the envelope; the checks below report it as unreadable.
    document = undefined;
  }
  if (isFailureDocument(document)) {
    throw new ApiError(response.status, document.result);
  }
  if (!response.ok) {
    throw ApiError.unreadable(response.status);
  }
  if (!isSuccessDocument(document)) {
    throw ApiError.unreadable(response.status);
  }
  return { status: response.status, payload: document.result };
}

/**
 * Builds the concrete path of one journey's readiness read.
 *
 * The journey identifier is URL-encoded into its one segment, and the plan version is appended only
 * when the caller pins one: the route reads the active approved version when the parameter is
 * absent, and sending an invented version would report on a plan the caller never saw.
 * @param read Arguments of the read.
 * @returns The concrete same-origin path the request is sent to.
 */
function readinessPath(read: ReadinessRead): string {
  const base = READINESS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(read.journeyId));
  const planVersion = read.planVersion ?? null;
  return planVersion === null ? base : `${base}?plan_version=${String(planVersion)}`;
}

/**
 * Reads one journey's readiness report inside the session's owner and journey scope.
 *
 * The report is the server's own fold of the approved plan version, so this read neither recomputes
 * nor adds to it. `NOT_FOUND` means the journey has no approved plan, or the pinned version is not
 * visible to this session; the two are answered identically and the page renders one honest state.
 * @param read Journey, optional plan version pin and abort signal.
 * @returns The coverage report exactly as the route published it.
 * @throws ApiError With `NOT_FOUND` (404) when no approved plan version is reportable,
 * `POLICY_REJECTED` (422) for a version that is not approved, `STALE_VERSION` (409) when storage
 * holds the view at a newer watermark, `UNAUTHENTICATED` (401) without a session, and `INTERNAL`
 * when the response is unreadable.
 */
export async function readJourneyReadiness(read: ReadinessRead): Promise<ReadinessReport> {
  const response = await requestReport(readinessPath(read), read.signal);
  if (!isReadinessReport(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}
