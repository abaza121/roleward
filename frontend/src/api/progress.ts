/**
 * Typed same-origin read of one journey's next-action report (I4.05; PRD flow B step 1).
 *
 * One operation, taken from `generated.d.ts`: `GET /api/v1/journeys/{journey_id}/progress`, with
 * the optional `plan_version` pin the route documents. The path is the generated template rather
 * than a string written here, so a route the server stops publishing fails `npm run typecheck`
 * instead of becoming a 404 at runtime.
 *
 * **This is the whole published payload.** The route returns `NextActionReport`: the approved plan
 * identifier and version, the journal watermark the projection was folded at, and one
 * `NextAction` — activity identifier, title, integer minutes, objectives, motivating evidence and
 * the runtime's reason — or `null` when no activity is recommended. There is no activity completion
 * list, no attempt history, no study time and no skill state on this document, so this module adds
 * none of them: a caller that needs those facts has to read a route that publishes them.
 *
 * **The step-progress fold is published beside the report, not on this route.** `ProgressCheck` is
 * the frozen `schema/v4/ProgressCheck.json` — pinned path and goal versions, watermark, one state per
 * step key, the next step and the reason — and I5.10 publishes it on
 * `GET .../journeys/{journey_id}/path/progress` beside the US-14 report, which `api/pathProgress.ts`
 * reads. This module therefore reads only the next-action document and publishes the fold's type for
 * the pages that render it; it invents no fold of its own and asks this route for none. A step state
 * is never a skill state, so neither document promotes a skill here (D-29).
 *
 * **Untrusted payload.** The response is parsed as `unknown` and the envelope is proved before the
 * report is read, exactly as `api/client.ts` does. The report's members are then proved one by one
 * — the plan identifier, the two pinning integers, and the optional recommendation with its own
 * closed members — because a document missing a member would otherwise reach a component as
 * `undefined` and render a blank row. A payload that fails the check is reported as `INTERNAL` with
 * the client's fixed message, never as a foreign value.
 *
 * The envelope and member guards below repeat `api/readiness.ts`: this card's allowlist admits one
 * API module, and re-implementing the schema in `client.ts` is not what either guard does — each
 * proves exactly the members its own read consumes and leaves the rest to the generated contract.
 *
 * **Session authority.** The route is a plain `GET` with no CSRF token and no replay key; the
 * session cookie is the authority and the journey identifier is the caller's authorised read. This
 * module stores nothing, reads no storage and keeps no credential.
 */
import { ApiError } from "./client";
import type { components, paths } from "./generated";

/** The one activity the runtime recommends next, or the shape of its absent recommendation. */
export type NextAction = components["schemas"]["NextAction"];

/**
 * The closed state of one path step, exactly as the generated document names it.
 *
 * The five members are ADR-014 §7's list. None of them is a skill state: what `done` means depends
 * on the step's kind, and no member here promotes the skill the step teaches (D-29).
 */
export type StepState = components["schemas"]["StepState"];

/**
 * The recorded state of one step, as this client reads it from the generated document.
 *
 * The generated document publishes `reason` as optional because the wire allows an absent member.
 * The route always serialises it — the frozen contract declares a `null` default — and the guard in
 * `api/pathProgress.ts` refuses a document that omits it rather than reading an absence as "no
 * reason stated". The type therefore states the member the guard proves, so a page renders the
 * reason or the honest absence of one without a second check.
 */
export type StepProgress = components["schemas"]["StepProgress"] & {
  /** Why the step is in this state; the contract requires one for `blocked` and `skipped`. */
  readonly reason: string | null;
};

/**
 * The read-only progress fold over one path version, as this client reads it from the generated
 * document.
 *
 * It is **not** the document this route publishes: that route answers `NextActionReport` (above), and
 * the fold is published beside the US-14 report by `GET .../path/progress`, which
 * `api/pathProgress.ts` reads and guards. `next_step` and `reason` are the same case as the step
 * entry's: optional on the wire, always serialised in practice, and proved present by that guard, so
 * the type states them and the page reads a stated absence rather than an `undefined`.
 */
export type ProgressCheck = Omit<
  components["schemas"]["ProgressCheck"],
  "next_step" | "reason" | "steps"
> & {
  /** One entry per step key of the path, each once, exactly as the fold published them. */
  readonly steps: readonly StepProgress[];
  /** Key of the step the learner should open next, or null when none is actionable. */
  readonly next_step: string | null;
  /** Why that step is the one named, or why no step is named. */
  readonly reason: string | null;
};

/** The whole document the progress route returns: one recommendation pinned to plan and watermark. */
export type NextActionReport = components["schemas"]["NextActionReport"];

/** Arguments of the one progress read. */
export type ProgressRead = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Exact approved plan version to report on, or null for the journey's active version. */
  readonly planVersion?: number | null;
  /** Abort signal the read is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
};

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template of one journey's progress route. */
const PROGRESS_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/progress`> =
  "/api/v1/journeys/{journey_id}/progress";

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
 * The two identifier lists are what a component iterates over, so a non-array or a non-string
 * element would become an unreadable render rather than a typed value.
 * @param value Member of a parsed document.
 * @returns True when the value is an array of non-empty strings.
 */
function isIdentifierList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((entry: unknown) => isNonEmptyString(entry));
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
 * Reports whether a member is an event watermark, the contract's non-negative integer type.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least zero.
 */
function isWatermark(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/**
 * Reports whether a parsed member carries every field of the recommendation the page renders.
 *
 * The check proves exactly what a component reads: the activity identity and title, the integer
 * effort, the reason and the two identifier lists. The route publishes no completion state for the
 * activity, so none is accepted or invented here.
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
 * Reports whether a parsed member carries every field of the report the page reads.
 *
 * `next_action` is optional in the contract, so an absent or null value is accepted: the route
 * publishes an empty answer rather than an invented task. A value of the wrong shape is refused,
 * because the page would otherwise render a recommendation the document did not send.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as a next-action report.
 */
function isNextActionReport(value: unknown): value is NextActionReport {
  if (!isRecord(value)) {
    return false;
  }
  const nextAction = value.next_action;
  return (
    value.schema_version === 1 &&
    isNonEmptyString(value.plan_id) &&
    isRecordVersion(value.plan_version) &&
    isWatermark(value.watermark) &&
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
 * Requests the progress route and parses its body, throwing for a documented failure.
 *
 * A failure envelope becomes the shell's `ApiError` before the status is inspected, so a caller
 * switches on the generated code and on `retryable` rather than on message text. A response that is
 * neither a failure envelope nor a success envelope becomes `INTERNAL` with the client's fixed
 * message, the same narrowing `api/client.ts` performs; the caller then proves the payload's own
 * members before it renders anything.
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
 * Builds the concrete path of one journey's progress read.
 *
 * The journey identifier is URL-encoded into its one segment, and the plan version is appended only
 * when the caller pins one: the route answers for the active approved version when the parameter is
 * absent, and sending an invented version would report on a plan the caller never saw.
 * @param read Arguments of the read.
 * @returns The concrete same-origin path the request is sent to.
 */
function progressPath(read: ProgressRead): string {
  const base = PROGRESS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(read.journeyId));
  const planVersion = read.planVersion ?? null;
  return planVersion === null ? base : `${base}?plan_version=${String(planVersion)}`;
}

/**
 * Reads one journey's next action inside the session's owner and journey scope.
 *
 * The recommendation is the runtime's own fold of the approved plan version, so this read neither
 * reselects nor reschedules it. `NOT_FOUND` means the journey has no approved plan version this
 * session may report on; the page renders that as its own honest state rather than as an empty
 * recommendation.
 * @param read Journey, optional plan version pin and abort signal.
 * @returns The report exactly as the route published it; `next_action` may be null.
 * @throws ApiError With `NOT_FOUND` (404) when no approved plan version is reportable,
 * `POLICY_REJECTED` (422) for a version that is not approved, `STALE_VERSION` (409) when storage
 * holds the view at a newer watermark, `UNAUTHENTICATED` (401) without a session, and `INTERNAL`
 * when the response is unreadable.
 */
export async function readJourneyProgress(read: ProgressRead): Promise<NextActionReport> {
  const response = await requestReport(progressPath(read), read.signal);
  if (!isNextActionReport(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}
