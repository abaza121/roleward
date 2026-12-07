/**
 * The one write the path page performs: recording that the learner skipped a `validate` step.
 *
 * **The operation is published, and this module names it.** `POST
 * /api/v1/journeys/{journey_id}/path/steps/{step_key}/skip` is registered as
 * `skipJourneyPathStep` in `openapi.json` and therefore in `generated.d.ts`. The template below is
 * the generated path — `Extract<keyof paths, ...>` proves it still is, so a renamed route fails
 * `npm run typecheck` here instead of answering `404` at runtime — and the request body is the
 * operation's own generated template, so the members this module sends cannot drift from the ones
 * the route publishes.
 *
 * **A skip is a learner act, not a state change.** The body carries the path version the skip is
 * recorded against and the learner's own reason — their words, or the page's fixed sentence when
 * they typed none — and nothing else. It carries no state, no minutes and no skill: the page never
 * asserts `skipped`, and the fold the route answers with is what decides the step's state. The
 * receipt is that refreshed fold, not a receipt of the write, which is why the page renders the
 * server's fold after this call rather than patching the row it just wrote.
 *
 * **One event per action.** The key is the caller's: a retry of the same skip presents the same key
 * and the server answers the same fold without appending a second event, while a second, different
 * skip is a new action and receives a fresh key. Keys live in the caller's memory, never in browser
 * storage, and this module keeps no credential.
 *
 * **Session authority.** The write is unsafe, so it carries the session's `X-CSRF-Token` from the
 * caller's in-memory session view, and the journey identifier comes from the caller's authorised read
 * rather than from a form field. Nothing is read from storage, a cookie or a URL.
 *
 * **Untrusted responses.** The body is parsed as `unknown`, the shared failure envelope is proved,
 * and the fold's members are then proved one by one: a document that fails a check becomes
 * `INTERNAL` with the client's fixed message, never a rendered `undefined`.
 */
import { ApiError } from "../../api/client";
import type { components, operations, paths } from "../../api/generated";
import type { ProgressCheck, StepProgress, StepState } from "../../api/progress";

/** What one recorded skip answers with: the fold the recorded event leaves behind. */
export type StepSkipFold = ProgressCheck;

/** Arguments of one recorded skip. */
export type StepSkipOptions = {
  /** Journey the step belongs to, from the caller's authorised read. */
  readonly journeyId: string;
  /** Key of the `validate` step the learner skipped, exactly as the path spells it. */
  readonly stepKey: string;
  /** Path version the skip is recorded against, which is the version on the page. */
  readonly pathVersion: number;
  /** The reason to record, already the learner's own words or the page's fixed sentence. */
  readonly reason: string;
  /** Session token the route requires in `X-CSRF-Token`, from the in-memory session view. */
  readonly csrfToken: string;
  /** One key per logical action, minted by the caller so a retry replays its receipt. */
  readonly idempotencyKey: string;
  /** Abort signal the write is cancelled with. */
  readonly signal?: AbortSignal;
};

/** Path template parameter the route carries for one journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the route carries for one step-key segment. */
const STEP_KEY_PARAM = "{step_key}";

/**
 * Path template of one step's skip write, taken from the generated document.
 *
 * The annotation is the drift gate: the template must be one of the published paths, so a route the
 * server stops serving is a `tsc` error rather than a request to an address nothing answers.
 */
const STEP_SKIP_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/path/steps/${string}/skip`
> = "/api/v1/journeys/{journey_id}/path/steps/{step_key}/skip";

/** Body of one skip, exactly as the generated operation publishes it. */
type StepSkipBody = operations["skipJourneyPathStep"]["requestBody"]["content"]["application/json"];

/**
 * Every step state the fold publishes, in the contract's own order.
 *
 * The fold this route answers with is the same document the progress read publishes, so it is proved
 * against the same closed list rather than trusted because it arrived from a write.
 */
const STEP_STATES: readonly StepState[] = [
  "not_started",
  "in_progress",
  "done",
  "skipped",
  "blocked",
];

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
 * @returns True when the value may be read as one non-empty label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether a contract-nullable text member is a non-empty string or `null`.
 * @param value Member of a parsed document.
 * @returns True when the value may be read as text-or-null.
 */
function isNullableText(value: unknown): value is string | null {
  return value === null || isNonEmptyString(value);
}

/**
 * Reports whether a member is a whole count, the fold's watermark and version type.
 * @param value Member of a parsed document.
 * @returns True when the value is a non-negative safe integer.
 */
function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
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
 * Reports whether a member is one of the contract's step states.
 * @param value Member of a parsed document.
 * @returns True for one of the five closed states.
 */
function isStepState(value: unknown): value is StepState {
  return STEP_STATES.some((state) => state === value);
}

/**
 * Reports whether a parsed member carries every field of one step's state.
 * @param value Member of the fold, still untrusted.
 * @returns True when the value may be rendered as one step row.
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
 * Reports whether a parsed member carries every field of the fold the skip answers with.
 *
 * The entries are proved one by one because the page iterates them; a malformed entry would become
 * an unreadable row. The fold's own uniqueness and next-step invariant are the server's, so they are
 * not re-implemented here.
 * @param value `result` member of the success envelope, still untrusted.
 * @returns True when the value may be rendered as the refreshed step fold.
 */
function isProgressCheck(value: unknown): value is ProgressCheck {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.path_version) &&
    isRecordVersion(value.goal_version) &&
    isCount(value.watermark) &&
    Array.isArray(value.steps) &&
    value.steps.every((entry: unknown) => isStepProgress(entry)) &&
    isNullableText(value.next_step) &&
    isNullableText(value.reason)
  );
}

/**
 * Builds the concrete path of one step's skip write.
 * @param journeyId Server-issued journey identifier, encoded into its one segment.
 * @param stepKey Step key the skip concerns, encoded into its one segment.
 * @returns The concrete same-origin path the request is sent to.
 */
function stepSkipPath(journeyId: string, stepKey: string): string {
  return STEP_SKIP_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    STEP_KEY_PARAM,
    encodeURIComponent(stepKey),
  );
}

/**
 * Builds the body one skip sends.
 *
 * The generated template is the authority on the members, so this builder states only the values:
 * the version the skip is recorded against, the learner's reason and the contract version. It
 * deliberately sends no `expected_version`: the route takes `path_version` as the statement of the
 * version, and a second spelling of the same fact could only disagree with it.
 * @param pathVersion Path version the skip is recorded against.
 * @param reason The reason to record, already the learner's own words or the fixed sentence.
 * @returns The body the route documents.
 */
function skipBody(pathVersion: number, reason: string): StepSkipBody {
  return { schema_version: 1, path_version: pathVersion, reason };
}

/**
 * Records that the learner skipped one `validate` step, stating their reason.
 *
 * The write changes no step itself: it appends the learner's act to the journal the fold reads, which
 * is what keeps a skip an explicit, unvalidated record rather than a silent edit of a step. The
 * refreshed fold is proved and returned, so a caller renders the server's own answer instead of
 * patching the row it just wrote.
 * @param options Journey, the step key, the path version, the reason, the session's CSRF token and
 * the action's key.
 * @returns The refreshed step fold the recorded skip leaves behind.
 * @throws ApiError With `NOT_FOUND` (404) when this session cannot see the journey or it holds no such
 * step, `STALE_VERSION` (409) when the path moved since the fold was read, `POLICY_REJECTED` (422)
 * when the step's kind is not a validation step or it is already skipped, `INVALID_DOCUMENT` (422) for
 * a reason the contract refuses, `ACCESS_DENIED` (403) for a rejected CSRF token, `UNAUTHENTICATED`
 * (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function skipPathStep(options: StepSkipOptions): Promise<StepSkipFold> {
  const response = await fetch(stepSkipPath(options.journeyId, options.stepKey), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify(skipBody(options.pathVersion, options.reason)),
    signal: options.signal,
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
  if (!isSuccessDocument(document) || !isProgressCheck(document.result)) {
    throw ApiError.unreadable(response.status);
  }
  return document.result;
}
