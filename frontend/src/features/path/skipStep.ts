/**
 * The one write the path page performs: recording that the learner skipped a `validate` step.
 *
 * **This route has no publisher yet, and this module says so.** No mounted or unmounted route in
 * `backend/roleward/api/routes/goal.py` records a step skip: I5.07 made a skip and a reopen journal
 * events (`path_step_skipped` / `path_step_reopened`) and the fold reads them, but the transport half
 * that writes one is not published and `generated.d.ts` therefore carries no template for it. This
 * card's allowlist admits `features/path/**` and one API module, so the transport lives here, as
 * `features/goal/roleAnalysis.ts` keeps its own three unpublished calls: one documented constant, the
 * path built from it, and the envelope proved the way every sibling seam proves one. When the route is
 * published, W5.08 replaces the constant with the generated template and proves there is no drift; the
 * shape below is what that publisher has to answer.
 *
 * **A skip is a learner act, not a state change.** The body carries the step key and the learner's own
 * reason — their words, or the page's fixed sentence when they typed none — and nothing else. It
 * carries no state, no minutes and no skill: the page never asserts `skipped` and the server's fold
 * decides what the step's state is. That is why the page re-reads the fold after this write instead of
 * patching the row it just wrote.
 *
 * **One event per action.** The key is the caller's: a retry of the same skip presents the same key and
 * the server replays its receipt, while a second, different skip is a new action and receives a fresh
 * key. Keys live in the caller's memory, never in browser storage, and this module keeps no credential.
 *
 * **Session authority.** The write is unsafe, so it carries the session's `X-CSRF-Token` from the
 * caller's in-memory session view, and the journey identifier comes from the caller's authorised read
 * rather than from a form field.
 */
import { ApiError } from "../../api/client";
import type { components } from "../../api/generated";

/** What one recorded skip answers with: the receipt of the event it wrote. */
export type StepSkipReceipt = {
  /** Contract version of the document, always `1`. */
  readonly schema_version: 1;
  /** `event:<uuid7>` identifier of the journal row the skip committed. */
  readonly event_id: string;
  /** Key of the step the learner skipped, exactly as the path spells it. */
  readonly step_key: string;
  /** The reason recorded with the skip: the learner's own, or the page's fixed sentence. */
  readonly reason: string;
};

/** Arguments of one recorded skip. */
export type StepSkipOptions = {
  /** Journey the step belongs to, from the caller's authorised read. */
  readonly journeyId: string;
  /** Key of the `validate` step the learner skipped, exactly as the path spells it. */
  readonly stepKey: string;
  /** The reason to record, already the learner's own words or the page's fixed sentence. */
  readonly reason: string;
  /** Session token the route requires in `X-CSRF-Token`, from the in-memory session view. */
  readonly csrfToken: string;
  /** One key per logical action, minted by the caller so a retry replays its receipt. */
  readonly idempotencyKey: string;
  /** Abort signal the write is cancelled with. */
  readonly signal?: AbortSignal;
};

/** Path template parameter the unpublished route would carry for one journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the unpublished route would carry for one step-key segment. */
const STEP_KEY_PARAM = "{step_key}";

/** Path template of one step's skip write, awaiting its publisher. */
const STEP_SKIP_PATH = `/api/v1/journeys/${JOURNEY_PARAM}/path/steps/${STEP_KEY_PARAM}/skip`;

/**
 * The method-and-path pair of the one operation this module publishes.
 *
 * The pair is exported so a table test can prove the address a future publisher must serve, and so a
 * typo becomes a failing assertion here instead of a 404 at runtime.
 */
export const STEP_SKIP_ROUTE = { method: "POST", path: STEP_SKIP_PATH } as const;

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
 * Reports whether a parsed member carries every field of the receipt one skip answers with.
 * @param value `result` member of the success envelope, still untrusted.
 * @returns True when the value may be rendered as the committed receipt.
 */
function isStepSkipReceipt(value: unknown): value is StepSkipReceipt {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    typeof value.event_id === "string" &&
    value.event_id.length > 0 &&
    typeof value.step_key === "string" &&
    value.step_key.length > 0 &&
    typeof value.reason === "string" &&
    value.reason.length > 0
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
 * Records that the learner skipped one `validate` step, stating their reason.
 *
 * The write changes no step itself: it appends the learner's act to the journal the fold reads, which
 * is what keeps a skip an explicit, unvalidated record rather than a silent edit of a step. The receipt
 * is proved and returned so a caller can say what was recorded; what the page renders is the fold read
 * after this call, never this document.
 * @param options Journey, the step key, the reason, the session's CSRF token and the action's key.
 * @returns The committed receipt of the recorded skip.
 * @throws ApiError With `NOT_FOUND` (404) when this session cannot see the journey or it holds no such
 * step, `STALE_VERSION` (409) when the path moved since the fold was read, `INVALID_DOCUMENT` (422) for
 * a reason the contract refuses, `ACCESS_DENIED` (403) for a rejected CSRF token, `UNAUTHENTICATED`
 * (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function skipPathStep(options: StepSkipOptions): Promise<StepSkipReceipt> {
  const response = await fetch(stepSkipPath(options.journeyId, options.stepKey), {
    method: STEP_SKIP_ROUTE.method,
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify({ schema_version: 1, reason: options.reason }),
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
  if (!isSuccessDocument(document) || !isStepSkipReceipt(document.result)) {
    throw ApiError.unreadable(response.status);
  }
  return document.result;
}
