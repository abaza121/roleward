/**
 * Typed same-origin transport for one journey's attempt, assessment, feedback and review routes
 * (I4.01–I4.04).
 *
 * Four operations, all taken from `generated.d.ts`: the attempt submission
 * (`POST /api/v1/journeys/{journey_id}/attempts`), the judgement of a stored attempt
 * (`POST …/attempts/{attempt_id}/assessment`), the read of an attempt with its feedback
 * (`GET …/attempts/{attempt_id}/feedback`) and the filing of a dispute or correction
 * (`POST …/evaluations/{evaluation_id}/reviews`). Every path, request member and result member is a
 * generated type, so a field the server renames fails `npm run typecheck` here instead of reaching
 * a learner as `undefined`; this module hand-writes no response shape.
 *
 * **Session authority.** Each unsafe call carries the session's `X-CSRF-Token` and an
 * `Idempotency-Key` as arguments and copies them from the caller's in-memory session view. This
 * module reads no storage, no cookie and no URL, and keeps no credential. The journey and record
 * identifiers come from the caller's authorised read, never from a form field, so nothing a learner
 * types can widen the scope.
 *
 * **The client judges nothing.** The submission body names the exact activity, lesson version,
 * rubric identifier and rubric version the learner saw, and nothing else; the assessment body is
 * the empty document the route documents, because the rubric and its version are read from the
 * stored attempt rather than supplied again. The evidence method, the assistance classification,
 * every criterion outcome, the aggregate and the refusals are the server's values, and this module
 * never derives a score from them.
 *
 * **One key per logical request.** The page owns the keys: a retry of a failed request presents the
 * same key and replays its receipt, while a second attempt after a judgement is a new logical
 * request — the contract states that a new attempt is a new identifier even when the answer is
 * identical — and therefore receives a fresh key. A changed body is always a new request. Keys
 * live in the caller's memory, never in browser storage.
 *
 * **Conflicts are typed results, not exceptions.** The two conflict codes the review route
 * documents are returned as members of `ReviewOutcome`: a `STALE_VERSION` carries the version the
 * caller asserted and the version the server holds, so a form can show both and offer an explicit
 * reload, and an `IDEMPOTENCY_CONFLICT` is its own member so a changed body under one key is shown
 * distinctly. Every other refusal stays the shell's `ApiError`, which the caller switches on by
 * `code` and `retryable` rather than by message text.
 */
import { ApiError } from "./client";
import type { ApiErrorDetails } from "./client";
import type { components, operations, paths } from "./generated";

/** How much help the learner received, from the contract's closed set. */
export type AssistanceLevel = components["schemas"]["AssistanceLevel"];

/** Assistance classification the stored level records, as the submission and feedback publish it. */
export type AssistanceClassification = components["schemas"]["AssistanceClassification"];

/** Evidence method the stored response text supports. */
export type EvidenceMethod = components["schemas"]["EvidenceMethod"];

/** Closed outcome of one criterion or of a runtime aggregate; never a satisfaction score. */
export type RubricOutcome = components["schemas"]["RubricOutcome"];

/** Whether the learner disputes a judgement or supplies a correction. */
export type EvaluationReviewKind = components["schemas"]["EvaluationReviewKind"];

/** One immutable submitted attempt, exactly as the routes publish it. */
export type Attempt = components["schemas"]["Attempt"];

/** One criterion's outcome with the response slice and the reason it rests on. */
export type CriterionResult = components["schemas"]["CriterionResult"];

/** One immutable per-criterion judgement of an attempt. */
export type Evaluation = components["schemas"]["Evaluation"];

/** One dispute or correction filed against an evaluation. */
export type EvaluationReview = components["schemas"]["EvaluationReview"];

/** What `submitJourneyAttempt` publishes: the stored attempt, its derived facts and the replay flag. */
export type AttemptSubmissionResult =
  operations["submitJourneyAttempt"]["responses"][201]["content"]["application/json"]["result"];

/** What `assessJourneyAttempt` publishes: the committed judgement and its run. */
export type AttemptAssessmentResult =
  operations["assessJourneyAttempt"]["responses"][200]["content"]["application/json"]["result"];

/** What `readJourneyAttemptFeedback` publishes: the attempt, its judgement and every review. */
export type AttemptFeedback =
  operations["readJourneyAttemptFeedback"]["responses"][200]["content"]["application/json"]["result"];

/** What `reviewJourneyEvaluation` publishes: the filing, its review and any superseding judgement. */
export type EvaluationReviewFiling =
  operations["reviewJourneyEvaluation"]["responses"][200]["content"]["application/json"]["result"];

/**
 * The frozen material one submission names, member by member from the target the lesson passed.
 *
 * The page builds this from its validated router state; no member is derived from a form field,
 * from a stored record or from a "latest" read, so a later refresh cannot be sent as the material
 * the learner actually saw.
 */
export type AttemptDraft = {
  /** Activity the submission answers. */
  readonly activityId: string;
  /** Session the learner answered in, or `null` for an attempt outside a session. */
  readonly sessionId: string | null;
  /** Exact lesson version the learner worked through. */
  readonly lessonVersion: number;
  /** Rubric record the attempt is judged against. */
  readonly rubricId: string;
  /** Exact rubric version frozen before the learner wrote. */
  readonly rubricVersion: string;
  /** The learner's response, exactly as they wrote it; the client applies no length ceiling. */
  readonly response: string;
  /** Assistance the learner recorded, so an assisted answer stays distinguishable. */
  readonly assistance: AssistanceLevel;
};

/** The submission body exactly as `submitJourneyAttempt` documents it. */
type AttemptSubmissionBody =
  operations["submitJourneyAttempt"]["requestBody"]["content"]["application/json"];

/** The filing body exactly as `reviewJourneyEvaluation` documents it. */
type EvaluationReviewBody =
  operations["reviewJourneyEvaluation"]["requestBody"]["content"]["application/json"];

/** One review exactly as the learner can state it, with the version the filing asserts. */
export type ReviewDraft = {
  /** Whether the learner disputes the judgement or supplies a correction. */
  readonly kind: EvaluationReviewKind;
  /** What the learner says, one bounded paragraph in their own words. */
  readonly rationale: string;
  /** Whether the review is material enough to send the affected projection to review. */
  readonly material: boolean;
  /** Review-note version this filing asserts; 0 with no review of that kind, 1 with one. */
  readonly expectedVersion: number;
};

/**
 * What one filing reported: a committed review, or one of the two conflicts the route documents.
 *
 * A conflict keeps every value the learner entered, because nothing here rewrites or clears them:
 * the outcome is a value the form renders beside the fields it still holds.
 */
export type ReviewOutcome =
  | {
      /** The review committed, or replayed the filing the first request committed. */
      readonly kind: "filed";
      /** The committed review, the replay flag and any superseding judgement. */
      readonly filing: EvaluationReviewFiling;
    }
  | {
      /** A review of this kind is already filed at a version the request did not assert. */
      readonly kind: "stale";
      /** Review-note version the request asserted. */
      readonly expectedVersion: number;
      /** Version detail the server published, or null when the failure carried none. */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The key already committed a different request; nothing was written. */
      readonly kind: "idempotency_conflict";
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    };

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for an attempt segment. */
const ATTEMPT_PARAM = "{attempt_id}";

/** Path template parameter the generated document publishes for an evaluation segment. */
const EVALUATION_PARAM = "{evaluation_id}";

/** Path template of one journey's attempt collection. */
const ATTEMPTS_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/attempts`> =
  "/api/v1/journeys/{journey_id}/attempts";

/** Path template of one attempt's assessment. */
const ASSESSMENT_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/attempts/${string}/assessment`
> = "/api/v1/journeys/{journey_id}/attempts/{attempt_id}/assessment";

/** Path template of one attempt's feedback read. */
const FEEDBACK_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/attempts/${string}/feedback`
> = "/api/v1/journeys/{journey_id}/attempts/{attempt_id}/feedback";

/** Path template of one evaluation's review collection. */
const REVIEWS_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/evaluations/${string}/reviews`
> = "/api/v1/journeys/{journey_id}/evaluations/{evaluation_id}/reviews";

/** Allowlisted detail key that carries the review version the request asserted. */
const EXPECTED_VERSION_DETAIL = "expected_version";

/** Allowlisted detail key that carries the review version the store holds. */
const ACTUAL_VERSION_DETAIL = "actual_version";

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
 * Sends one assessment request and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. A body that is neither envelope becomes `INTERNAL`
 * with the client's fixed message, so an HTML error page from a proxy is never rendered as a
 * judgement.
 * @param path Versioned path below `/api/v1`, built from a generated template.
 * @param init Method, headers and body of the request.
 * @returns The success envelope's result, still typed as `unknown` for the caller to narrow.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body that
 * is not the documented success envelope.
 */
async function request(path: string, init: RequestInit): Promise<unknown> {
  const response = await fetch(path, init);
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
  return document.result;
}

/**
 * Builds the versioned path of one journey's attempt collection.
 * @param journeyId Server-issued journey identifier, encoded into the one path segment.
 * @returns The concrete path a submission is sent to.
 */
function attemptsPath(journeyId: string): string {
  return ATTEMPTS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one attempt's assessment.
 * @param journeyId Journey the attempt belongs to.
 * @param attemptId `attempt:<uuid7>` identifier the submission receipt named.
 * @returns The concrete path a judgement request is sent to.
 */
function assessmentPath(journeyId: string, attemptId: string): string {
  return ASSESSMENT_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    ATTEMPT_PARAM,
    encodeURIComponent(attemptId),
  );
}

/**
 * Builds the versioned path of one attempt's feedback read.
 * @param journeyId Journey the attempt belongs to.
 * @param attemptId `attempt:<uuid7>` identifier the judgement names.
 * @returns The concrete path a feedback read is sent to.
 */
function feedbackPath(journeyId: string, attemptId: string): string {
  return FEEDBACK_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    ATTEMPT_PARAM,
    encodeURIComponent(attemptId),
  );
}

/**
 * Builds the versioned path of one evaluation's review collection.
 * @param journeyId Journey the judgement belongs to.
 * @param evaluationId `evaluation:<uuid7>` identifier the judgement published.
 * @returns The concrete path a filing is sent to.
 */
function reviewsPath(journeyId: string, evaluationId: string): string {
  return REVIEWS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    EVALUATION_PARAM,
    encodeURIComponent(evaluationId),
  );
}

/**
 * Builds the submission body, member by member from the learner's own values.
 *
 * Nothing is derived from a stored record or a "latest" read: the activity, the lesson version, the
 * rubric identifier and its version are the exact material the target carried, which is what makes
 * the stored attempt name the material the learner saw.
 * @param draft Frozen material, response and assistance the learner recorded.
 * @returns The typed request body the route documents.
 */
function attemptBody(draft: AttemptDraft): AttemptSubmissionBody {
  return {
    schema_version: 1,
    activity_id: draft.activityId,
    session_id: draft.sessionId,
    lesson_version: draft.lessonVersion,
    rubric_id: draft.rubricId,
    rubric_version: draft.rubricVersion,
    response: draft.response,
    assistance: draft.assistance,
  };
}

/**
 * Builds the filing body, member by member from the learner's own review.
 * @param draft The review the learner stated and the version the filing asserts.
 * @returns The typed request body the route documents.
 */
function reviewBody(draft: ReviewDraft): EvaluationReviewBody {
  return {
    schema_version: 1,
    kind: draft.kind,
    rationale: draft.rationale,
    material: draft.material,
    expected_version: draft.expectedVersion,
  };
}

/**
 * Reads one allowlisted version detail, refusing anything that is not a whole record version.
 * @param details Allowlisted failure details, still untrusted.
 * @param key Detail key the failure is expected to carry.
 * @returns The version, or null when the failure carried no usable value for that key.
 */
function detailVersion(details: ApiErrorDetails, key: string): number | null {
  const value = details[key];
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0) {
    return null;
  }
  return value;
}

/**
 * Translates the two conflict codes the review route documents into their typed outcome.
 *
 * The expected version falls back to the version the request asserted, because that is a value the
 * caller already holds; the actual version stays null when the failure published no allowlisted
 * value, so the page never invents the version the store holds.
 * @param error Failure the request reported.
 * @param draft The review the request asserted, used for the expected-version fallback.
 * @returns The typed outcome, or null for a failure that is not one of those conflicts.
 */
function conflict(error: ApiError, draft: ReviewDraft): ReviewOutcome | null {
  if (error.status !== 409) {
    return null;
  }
  switch (error.code) {
    case "STALE_VERSION":
      return {
        kind: "stale",
        expectedVersion:
          detailVersion(error.details, EXPECTED_VERSION_DETAIL) ?? draft.expectedVersion,
        actualVersion: detailVersion(error.details, ACTUAL_VERSION_DETAIL),
        message: error.message,
      };
    case "IDEMPOTENCY_CONFLICT":
      return { kind: "idempotency_conflict", message: error.message };
    default:
      return null;
  }
}

/**
 * Reports the review-note version a filing of one kind asserts.
 *
 * The review route keys a review by the judgement and its kind and documents the expected version
 * as one review note per kind: 0 while no review of that kind is listed and 1 once one is. The
 * feedback read publishes no version member of its own, so the listed reviews are the whole
 * evidence a client has, and this function returns no third value.
 * @param reviews Every review the feedback read published for this judgement.
 * @param kind The kind this filing states.
 * @returns 0 with no review of that kind, otherwise 1.
 */
export function expectedReviewVersion(
  reviews: readonly EvaluationReview[],
  kind: EvaluationReviewKind,
): number {
  return reviews.some((review) => review.kind === kind) ? 1 : 0;
}

/**
 * Saves one immutable attempt against the frozen lesson and rubric versions the learner saw.
 *
 * The response is stored as data: nothing here executes it, fetches it or sends it to a shell. The
 * key is the caller's; the same attempt sent twice replays the attempt the first call committed,
 * and the same key with a different answer is the route's own conflict.
 * @param options Journey, session token, replay key and the frozen material plus response.
 * @returns The stored attempt, its derived method and classification, and whether it replayed.
 * @throws ApiError With `INVALID_DOCUMENT` (422) for an answer the contract refuses (including an
 * over-long one, which the client never pre-empts), `STALE_VERSION` (409) when the lesson or rubric
 * moved on, `IDEMPOTENCY_CONFLICT` (409) for a key already bound to another answer,
 * `ACCESS_DENIED` (403) for a rejected CSRF token, `UNAUTHENTICATED` (401), `NOT_FOUND` (404) or
 * `INTERNAL` for an unreadable response.
 */
export async function submitAttempt(options: {
  readonly journeyId: string;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
  readonly draft: AttemptDraft;
}): Promise<AttemptSubmissionResult> {
  const body = JSON.stringify(attemptBody(options.draft));
  const result = await request(attemptsPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body,
  });
  // The envelope check proves the discriminant; the payload is the generated result document, so
  // this one assertion is the deliberate narrowing at the network boundary.
  return result as AttemptSubmissionResult;
}

/**
 * Judges one stored attempt against the rubric and lesson version it names.
 *
 * The body is the empty document the route documents: the rubric and its version are read from the
 * stored attempt, never supplied again, so a page cannot judge one attempt against another rubric.
 * @param options Journey, attempt identifier, session token and replay key.
 * @returns The committed judgement with its criterion results, provenance and run.
 * @throws ApiError With `INVALID_MODEL_OUTPUT` (502) when the assessor's proposal failed validation,
 * `SOURCE_UNAVAILABLE` (503) when the gateway could not answer and the attempt stays saved,
 * `NOT_FOUND` (404), `UNAUTHENTICATED` (401), `ACCESS_DENIED` (403) or `INTERNAL`.
 */
export async function assessAttempt(options: {
  readonly journeyId: string;
  readonly attemptId: string;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
}): Promise<AttemptAssessmentResult> {
  const result = await request(assessmentPath(options.journeyId, options.attemptId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify({ schema_version: 1 }),
  });
  // The envelope check proves the discriminant; the payload is the generated result document.
  return result as AttemptAssessmentResult;
}

/**
 * Reads one attempt with the judgement and reviews that stand for it.
 *
 * The read is the only way the displayed review list changes: nothing re-reads on a timer, so a
 * stale refusal never silently re-bases the version the learner is filing against. The judgement
 * member is absent while the attempt has not been judged, which this read states rather than fills.
 * @param options Journey and the attempt identifier the judgement names.
 * @returns The stored attempt, its method and classification, the judgement that stands for it and
 * every review filed against it, oldest first.
 * @throws ApiError With `NOT_FOUND` for an attempt this session cannot see, `UNAUTHENTICATED` (401),
 * `INVALID_DOCUMENT` (422) for a stored record that no longer decodes, or `INTERNAL`.
 */
export async function readAttemptFeedback(options: {
  readonly journeyId: string;
  readonly attemptId: string;
}): Promise<AttemptFeedback> {
  const result = await request(feedbackPath(options.journeyId, options.attemptId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  // The envelope check proves the discriminant; the payload is the generated feedback document.
  return result as AttemptFeedback;
}

/**
 * Files one dispute or correction beside a judgement, at the review version it asserts.
 *
 * The original attempt and judgement are never replaced: a review is a second record, and a
 * material review adds a contradicting evidence record so the affected projection goes to review
 * instead of being silently upgraded or erased. A repeated filing of the same kind and rationale
 * replays its receipt; a different review of an already-filed kind is the route's stale refusal.
 * @param options Journey, judgement identifier, session token, replay key and the review.
 * @returns The committed filing with any superseding judgement, or one of the two typed conflicts.
 * @throws ApiError With `INVALID_DOCUMENT` (422) for a review that disputes nothing,
 * `NOT_FOUND` (404), `UNAUTHENTICATED` (401), `ACCESS_DENIED` (403) or `INTERNAL`.
 */
export async function fileEvaluationReview(options: {
  readonly journeyId: string;
  readonly evaluationId: string;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
  readonly draft: ReviewDraft;
}): Promise<ReviewOutcome> {
  let result: unknown;
  try {
    result = await request(reviewsPath(options.journeyId, options.evaluationId), {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": options.csrfToken,
        "Idempotency-Key": options.idempotencyKey,
      },
      body: JSON.stringify(reviewBody(options.draft)),
    });
  } catch (error) {
    const typed = error instanceof ApiError ? conflict(error, options.draft) : null;
    if (typed === null) {
      throw error;
    }
    return typed;
  }
  // The envelope check proves the discriminant; the payload is the generated filing document.
  return { kind: "filed", filing: result as EvaluationReviewFiling };
}
