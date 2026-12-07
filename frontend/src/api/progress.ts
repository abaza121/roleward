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
 * **The step-progress fold is a second document on the same route.** `ProgressCheck` mirrors the
 * frozen `schema/v4/ProgressCheck.json` — pinned path and goal versions, watermark, one state per
 * step key, the next step and the reason — and `getProgress` reads it. The route does not publish
 * it yet: I5.08 and I5.10 extend the document, and until they do `getProgress` reports `INTERNAL`
 * rather than inventing a fold. W5.09b reconciles the two into one document when it is published.
 * A step state is never a skill state, so neither document promotes a skill here (D-29).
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
 * The closed state of one path step; mirrors `schema/v4/StepState.json`.
 *
 * The five members are ADR-014 §7's list. None of them is a skill state: what `done` means depends
 * on the step's kind, and no member here promotes the skill the step teaches (D-29).
 */
export type StepState = "not_started" | "in_progress" | "done" | "skipped" | "blocked";

/** The recorded state of one step; mirrors `schema/v4/StepProgress.json`. */
export type StepProgress = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Key of the step this state belongs to, exactly as the path spells it. */
  readonly step_key: string;
  /** Closed step state, which never promotes the skill (D-29). */
  readonly state: StepState;
  /** Why the step is in this state; required by the contract for `blocked` and `skipped`. */
  readonly reason: string | null;
};

/**
 * The read-only progress fold over one path version; mirrors `schema/v4/ProgressCheck.json`.
 *
 * It is **not** the document the progress route publishes today. That route answers
 * `NextActionReport` (above), which carries one recommendation pinned to plan and watermark; the
 * step-progress fold is what I5.08/I5.10 publish beside it, and W5.09b reconciles the single
 * document when the server publishes it (see `getProgress`).
 */
export type ProgressCheck = {
  /** Contract version of this document, always `1`. */
  readonly schema_version: 1;
  /** Path version whose steps this fold describes, pinned so a later path cannot relabel it. */
  readonly path_version: number;
  /** Goal version the path was derived for, kept beside the path version. */
  readonly goal_version: number;
  /** Event watermark the fold was rebuilt to. */
  readonly watermark: number;
  /** One entry per step key of the path, each once. */
  readonly steps: readonly StepProgress[];
  /** Key of the step the learner should open next, or null when none is actionable. */
  readonly next_step: string | null;
  /** Why that step is the one named, or why no step is named. */
  readonly reason: string | null;
};

/** The whole document the progress route returns: one recommendation pinned to plan and watermark. */
export type NextActionReport = components["schemas"]["NextActionReport"];

/** Arguments of the one step-progress read. */
export type ProgressCheckRead = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Abort signal the read is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
};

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

/** Every step state the contract publishes, in the fold's own order. */
const STEP_STATES: readonly StepState[] = [
  "not_started",
  "in_progress",
  "done",
  "skipped",
  "blocked",
];

/**
 * Reports whether a member is one of the contract's closed step states.
 * @param value Member of a parsed document.
 * @returns True for `not_started`, `in_progress`, `done`, `skipped` or `blocked`.
 */
function isStepState(value: unknown): value is StepState {
  return STEP_STATES.some((state) => state === value);
}

/**
 * Reports whether a contract-nullable text member is a non-empty string or `null`.
 *
 * The v4 document declares these members with a `null` default, which the server always
 * serialises, so an absent member is a shorter document than the contract publishes and is refused
 * rather than read as `null`. Nothing is invented into text either way.
 * @param value Member of a parsed document.
 * @returns True when the value may be read as text-or-null.
 */
function isNullableText(value: unknown): value is string | null {
  return value === null || isNonEmptyString(value);
}

/**
 * Reports whether a parsed member carries every field of one recorded step state.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one step's state.
 */
function isStepProgress(value: unknown): value is StepProgress {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.step_key) &&
    isStepState(value.state) &&
    isNullableText(value.reason)
  );
}

/**
 * Reports whether a parsed payload is the step-progress fold the v4 contract freezes.
 *
 * The steps are proved one by one because the page iterates them in the path's own order; one
 * malformed entry would become an unreadable row. Rebuild determinism and the net-step invariant are
 * the server's own and are not re-implemented here.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be rendered as one progress check.
 */
function isProgressCheck(value: unknown): value is ProgressCheck {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.path_version) &&
    isRecordVersion(value.goal_version) &&
    isWatermark(value.watermark) &&
    Array.isArray(value.steps) &&
    value.steps.every((entry: unknown) => isStepProgress(entry)) &&
    isNullableText(value.next_step) &&
    isNullableText(value.reason)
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

/**
 * Reads the step-progress fold for one journey's current path version.
 *
 * **One route, two documents, for now.** The published route answers `NextActionReport`, and this
 * read asks that same route for the step-progress document the frozen v4 contract defines
 * (`ProgressCheck`): the pinned path and goal versions, the watermark, one entry per step key, the
 * next step and the reason. I5.08 and I5.10 extend the route to publish it; until they do, a caller
 * asking for the fold receives `INTERNAL` rather than an invented one. W5.09b reconciles the two
 * into a single document when the server publishes it, and this read then returns that document
 * unchanged.
 *
 * Nothing is derived beside the fold: this module does not compute a next step, count completed
 * steps or read a step state as a skill state (D-29). A fold whose `next_step` is null is an
 * answer, not an empty recommendation to fill in.
 * @param read Journey and abort signal.
 * @returns The progress fold exactly as the route published it.
 * @throws ApiError With `NOT_FOUND` (404) when this session cannot see the journey or it has no
 * path, `UNAUTHENTICATED` (401) without a session, and `INTERNAL` when the response is unreadable
 * or does not yet carry the fold.
 */
export async function getProgress(read: ProgressCheckRead): Promise<ProgressCheck> {
  const response = await requestReport(progressPath(read), read.signal);
  if (!isProgressCheck(response.payload)) {
    throw ApiError.unreadable(response.status);
  }
  return response.payload;
}
