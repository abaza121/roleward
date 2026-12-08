/**
 * Typed same-origin transport for one journey's plan surface (PRD US-09; X.10a, X.10b).
 *
 * Five operations, all taken from `generated.d.ts`: the generation
 * (`POST /api/v1/journeys/{journey_id}/plans`), the collection read
 * (`GET /api/v1/journeys/{journey_id}/plans`), the exact-version read
 * (`GET /api/v1/journeys/{journey_id}/plans/{plan_version}`), the version's activities read
 * (`GET /api/v1/journeys/{journey_id}/plans/{plan_version}/activities`) and the activation
 * (`POST /api/v1/journeys/{journey_id}/plans/{plan_version}/approve`). Every path, request member
 * and result member is a generated type, so a field the server renames fails `npm run typecheck`
 * here instead of reaching a learner as `undefined`; this module hand-writes no response shape and
 * the whole committed document is the operation's own `result`.
 *
 * **The journey version is the page's own read.** Generation states the journey version the caller
 * read from its journey list rather than a version typed into a form, so a journey whose
 * constraints moved on is refused as stale instead of planned from capacity the learner no longer
 * has. The request carries no plan or run identifier: the server names what it committed.
 *
 * **Session authority.** Every plan route is scoped by the session and the path, so the journey
 * identifier is an argument the caller received from its own authorised read and the version comes
 * from the collection the server published. The activation additionally carries the session's
 * `X-CSRF-Token` and the `Idempotency-Key` the route requires; both are arguments on every call,
 * copied from the caller's in-memory session view. This module reads no storage, no cookie and no
 * URL, and keeps no credential.
 *
 * **One attempt, one replay key.** Each route binds the key to the request: the same decision at the
 * same version replays the stored receipt, while a key reused for a different request is the
 * documented `IDEMPOTENCY_CONFLICT`. `approvalFingerprint` and `generationFingerprint` state what
 * "the same request" means, so the caller can hold one key per attempt instead of inventing its own
 * notion of sameness.
 *
 * **Conflicts are typed results, not exceptions.** The two conflict codes the routes document are
 * returned as members of `PlanApprovalOutcome` and `PlanGenerationOutcome`: a `STALE_VERSION`
 * carries the version the caller asserted and the version the server reported, so a page can show
 * both and offer an explicit reload, and an `IDEMPOTENCY_CONFLICT` is its own member so a reused key
 * is shown distinctly. Every other refusal stays the shell's `ApiError`, which the caller switches
 * on by `code` and `retryable` rather than by message text.
 *
 * **Nothing is recomputed here.** A summary's minutes, week count and uncovered objectives are
 * returned exactly as the plan recorded them, and the document's Markdown is the bytes the version
 * was committed with. This module neither re-renders a plan nor derives a figure the server did not
 * publish.
 *
 * **An activity's rubric is the read's, or it is absent.** The activities read publishes the identifier
 * and version of the rubric the plan generation froze for each scheduled activity, and `null` for
 * both when it froze none — which is what a reading activity is. This module returns those values
 * as the document carried them and never fills in another activity's rubric, so a caller can tell
 * which activities its lesson route would accept without guessing.
 */
import { ApiError } from "./client";
import type { ApiErrorDetails } from "./client";
import type { components, operations, paths } from "./generated";

/** One plan version as the collection and version reads publish it, without the document. */
export type PlanVersionSummary = components["schemas"]["PlanVersionSummary"];

/**
 * One scheduled activity as the activities read publishes it, with the rubric frozen for it.
 *
 * `rubric_id` and `rubric_version` are absent or null together when the plan generation froze no
 * rubric, which is the case for a reading activity; neither is ever defaulted here.
 */
export type PlanActivityEntry = components["schemas"]["PlanActivityEntry"];

/** One plan version's scheduled activities in plan order, each with the rubric frozen for it. */
export type PlanActivitiesDocument = components["schemas"]["PlanActivitiesDocument"];

/** The eight-section projection filed under one plan version. */
export type PlanDocument = components["schemas"]["PlanDocument"];

/** One plan version with the document filed for it, when one is filed. */
export type PlanVersionRead = components["schemas"]["PlanVersionRead"];

/** One named section of a document with the Markdown derived for it. */
export type PlanSectionContent = components["schemas"]["PlanSectionContent"];

/** What one activation committed: the approved and superseded versions with its receipt. */
export type PlanApprovalReceipt = components["schemas"]["PlanApprovalReceipt"];

/**
 * What one generation committed: the run, the plan version it filed and the counts it schedules.
 *
 * The receipt carries no Markdown, so the draft itself is read from the version route it names.
 */
export type PlanGenerationReceipt = components["schemas"]["PlanGenerationReceipt"];

/** One acknowledgement and expected version, exactly as the approval route publishes the body. */
type ApprovalDecision =
  operations["approveJourneyPlan"]["requestBody"]["content"]["application/json"];

/** One journey version and schema version, exactly as the generate route publishes the body. */
type GenerationRequest =
  operations["generateJourneyPlan"]["requestBody"]["content"]["application/json"];

/**
 * The two conflict outcomes both write routes document, before either names what it committed.
 *
 * Sharing the shape keeps one place where those codes are translated, so the approval and the
 * generation cannot drift apart on which detail names which version.
 */
type PlanConflict =
  | {
      /** The record the request was stated against moved on; nothing was written. */
      readonly kind: "stale";
      /** Version this request asserted, which is the version the page displayed. */
      readonly expectedVersion: number;
      /** Version the refusal reported, or null when it carried no allowlisted value. */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The replay key already recorded a different request; nothing was written. */
      readonly kind: "idempotency_conflict";
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    };

/**
 * What one activation reported: a committed version, or one of the two conflicts the route
 * documents.
 *
 * A conflict keeps every value the learner entered, because nothing here rewrites or clears them:
 * the outcome is a value the page renders beside the control it still holds.
 */
export type PlanApprovalOutcome =
  | {
      /** The activation committed, or replayed the receipt the first attempt committed. */
      readonly kind: "committed";
      /** The receipt: the approved version, the superseded draft and the recorded decision. */
      readonly receipt: PlanApprovalReceipt;
    }
  | {
      /** The reviewed draft, or an input it froze, moved on; nothing was written. */
      readonly kind: "stale";
      /** Version this request asserted, which is the version the page displayed. */
      readonly expectedVersion: number;
      /**
       * Version the refusal reported, or null when it carried no allowlisted value.
       *
       * The conflict names the record that moved on, and the approval pins the draft *and* every
       * frozen input, so this value is a version of one of them. This module does not claim which
       * one, and the page says the same.
       */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The replay key already recorded a different decision; nothing was written. */
      readonly kind: "idempotency_conflict";
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    };

/**
 * What one generation reported: a committed draft, or one of the two conflicts the route documents.
 *
 * A conflict carries no receipt, because a refusal writes nothing: the page still holds the empty
 * collection it read and offers an explicit reload instead of replacing it.
 */
export type PlanGenerationOutcome =
  | {
      /** The draft committed, or replayed the receipt the first attempt committed. */
      readonly kind: "committed";
      /** The receipt: the run, the plan version and the counts the draft schedules. */
      readonly receipt: PlanGenerationReceipt;
    }
  | {
      /** The journey moved on from the version this request planned from; nothing was generated. */
      readonly kind: "stale";
      /** Version this request asserted, which is the journey version the page read. */
      readonly expectedVersion: number;
      /** Version the refusal reported, or null when it carried no allowlisted value. */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The replay key already recorded a different request; nothing was written. */
      readonly kind: "idempotency_conflict";
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    };

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for a version segment. */
const VERSION_PARAM = "{plan_version}";

/** Path template of one journey's plan collection. */
const COLLECTION_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/plans`> =
  "/api/v1/journeys/{journey_id}/plans";

/** Path template of one exact plan version. */
const VERSION_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/plans/{plan_version}`> =
  "/api/v1/journeys/{journey_id}/plans/{plan_version}";

/** Path template of one version's scheduled activities. */
const ACTIVITIES_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/plans/{plan_version}/activities`
> = "/api/v1/journeys/{journey_id}/plans/{plan_version}/activities";

/** Path template of one version's activation. */
const APPROVE_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/plans/{plan_version}/approve`
> = "/api/v1/journeys/{journey_id}/plans/{plan_version}/approve";

/** Allowlisted detail key that carries the version the request asserted. */
const EXPECTED_VERSION_DETAIL = "expected_version";

/** Allowlisted detail key that carries the version the refusal reported. */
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
 * Sends one plan request and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong; the two conflict codes are then translated by
 * `approveJourneyPlan` into its typed outcome. A body that is neither envelope becomes `INTERNAL`
 * with a fixed message, so an HTML error page from a proxy is never rendered as a plan.
 * @param path Versioned path below `/api/v1`, built from a generated template.
 * @param init Method, headers and body of the request.
 * @returns The success envelope's result, still typed as `unknown` for the caller to narrow.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body
 * that is not the documented success envelope.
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
 * Builds the versioned path of one journey's plan collection.
 * @param journeyId Server-issued journey identifier, encoded into the one path segment.
 * @returns The concrete path the collection read is sent to.
 */
function collectionPath(journeyId: string): string {
  return COLLECTION_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one exact plan version.
 * @param journeyId Journey the plan belongs to.
 * @param planVersion Positive record version the caller read from the collection.
 * @returns The concrete path the version read is sent to.
 */
function versionPath(journeyId: string, planVersion: number): string {
  return VERSION_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    VERSION_PARAM,
    String(planVersion),
  );
}

/**
 * Builds the versioned path of one version's scheduled activities.
 * @param journeyId Journey the plan belongs to.
 * @param planVersion Exact record version whose activities the caller read.
 * @returns The concrete path the activities read is sent to.
 */
function activitiesPath(journeyId: string, planVersion: number): string {
  return ACTIVITIES_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    VERSION_PARAM,
    String(planVersion),
  );
}

/**
 * Builds the versioned path of one version's activation.
 * @param journeyId Journey the plan belongs to.
 * @param planVersion Draft version the learner reviewed.
 * @returns The concrete path the activation is sent to.
 */
function approvePath(journeyId: string, planVersion: number): string {
  return APPROVE_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    VERSION_PARAM,
    String(planVersion),
  );
}

/**
 * Reads one allowlisted version detail, refusing anything that is not a record version.
 * @param details Allowlisted failure details, still untrusted.
 * @param key Detail key the failure is expected to carry.
 * @returns The version, or null when the failure carried no usable value for that key.
 */
function detailVersion(details: ApiErrorDetails, key: string): number | null {
  const value = details[key];
  if (typeof value !== "number" || !Number.isInteger(value) || value < 1) {
    return null;
  }
  return value;
}

/**
 * Lists the current plan versions the journey holds.
 *
 * The list carries no Markdown, so a page can show which versions exist and read exactly the one
 * the learner opens. The answer is the collection document's own `plans` tuple, in the order the
 * server published it.
 * @param journeyId Journey identifier from the caller's own authorised read, encoded into the path.
 * @returns One summary per current plan version; empty when the journey holds none.
 * @throws ApiError With `NOT_FOUND` (404) for a journey this session cannot see, which an unknown
 * journey shares, `UNAUTHENTICATED` (401) for an expired session, `INVALID_DOCUMENT` (422) when a
 * stored plan or document no longer decodes, and `INTERNAL` when the response is unreadable.
 */
export async function listJourneyPlans(journeyId: string): Promise<readonly PlanVersionSummary[]> {
  const result = await request(collectionPath(journeyId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  // The envelope check proves the discriminant; the payload is the generated collection document,
  // so this one assertion is the deliberate narrowing at the network boundary.
  const collection = result as components["schemas"]["PlanCollection"];
  return collection.plans;
}

/**
 * Reads one exact plan version and the document filed for it.
 *
 * A missing document is not an error: a version with no projection filed reports that honestly
 * rather than having a different one rendered in its place.
 * @param options Journey and the exact version the learner opened.
 * @returns The version's summary and the stored document, which is absent when none is filed.
 * @throws ApiError With `NOT_FOUND` for a version this session cannot see, `AMBIGUOUS_ENTITY` when
 * more than one plan lineage of the journey holds that version, `INVALID_DOCUMENT` when a stored
 * document no longer decodes or its content hash disagrees with its Markdown, and `INTERNAL` when
 * the response is unreadable.
 */
export async function readJourneyPlanVersion(options: {
  /** Journey the plan belongs to; the session and the path prove the scope. */
  readonly journeyId: string;
  /** Positive record version taken from the collection the server published. */
  readonly planVersion: number;
}): Promise<PlanVersionRead> {
  const result = await request(versionPath(options.journeyId, options.planVersion), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  // The envelope check proves the discriminant; the payload is the generated read document.
  return result as PlanVersionRead;
}

/**
 * Reads every activity one exact plan version schedules, with the rubric frozen for each.
 *
 * The version comes from the caller's own read — the progress report's plan pin or the collection
 * the server published — so the document names the version an answer is owed for and a client can
 * tell a draft's activities from the approved version's. An activity with no frozen rubric carries
 * null for both rubric members rather than an invented one, and the rubric's criteria are not on
 * this document: they are read from the rubric record by the lesson and assessment paths.
 * @param options Journey and the exact version whose activities the caller needs.
 * @returns The plan identity, the exact version and one entry per scheduled activity in plan order.
 * @throws ApiError With `NOT_FOUND` (404) for a version this session cannot see, which an unknown
 * one shares, `UNAUTHENTICATED` (401) for an expired session, `INVALID_DOCUMENT` (422) when a stored
 * plan no longer decodes or two current rubrics name one activity, and `INTERNAL` when the response
 * is unreadable.
 */
export async function readJourneyPlanActivities(options: {
  /** Journey the plan belongs to; the session and the path prove the scope. */
  readonly journeyId: string;
  /** Exact record version the caller read, taken from the progress report or the collection. */
  readonly planVersion: number;
}): Promise<PlanActivitiesDocument> {
  const result = await request(activitiesPath(options.journeyId, options.planVersion), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  // The envelope check proves the discriminant; the payload is the generated activities document.
  return result as PlanActivitiesDocument;
}

/**
 * Builds the request body of one activation from the values the learner stated.
 *
 * The version appears twice on the wire — in the path and in `expected_version` — and both are
 * built from the same argument, so a path and body that disagree (the defect the route refuses with
 * `INVALID_DOCUMENT`) cannot be produced here. No member names an owner or a journey: the scope
 * comes from the session and the path.
 * @param options The version the learner reviewed and whether they acknowledged its omissions.
 * @returns The typed body the approval route documents.
 */
function approvalDecision(options: {
  readonly planVersion: number;
  readonly acknowledgeUncovered: boolean;
}): ApprovalDecision {
  return {
    schema_version: 1,
    expected_version: options.planVersion,
    acknowledge_uncovered: options.acknowledgeUncovered,
  };
}

/**
 * Translates the two conflict codes the write routes document into their shared outcome.
 * @param error Failure the request reported.
 * @param expectedVersion Version the request asserted.
 * @returns The typed conflict, or null for a failure that is not one of those two codes.
 */
function conflict(error: ApiError, expectedVersion: number): PlanConflict | null {
  if (error.status !== 409) {
    return null;
  }
  switch (error.code) {
    case "STALE_VERSION":
      return {
        kind: "stale",
        expectedVersion:
          detailVersion(error.details, EXPECTED_VERSION_DETAIL) ?? expectedVersion,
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
 * Builds the request body of one generation from the journey version the page read.
 *
 * No member names an owner, a journey, a plan or a run: the scope comes from the session and the
 * path, and the server names what it generated. The replay key travels in its own header, so the
 * body cannot choose the key a retry is compared with.
 * @param expectedJourneyVersion Journey version the caller read, which the plan is scheduled from.
 * @returns The typed body the generate route documents.
 */
function generationRequest(expectedJourneyVersion: number): GenerationRequest {
  return { schema_version: 1, expected_journey_version: expectedJourneyVersion };
}

/**
 * Generates one draft plan version from the journey the caller read and reports what it committed.
 *
 * The body states the journey version this page displayed, so a journey whose constraints moved on
 * is refused as stale with both versions rather than planned from capacity the learner no longer
 * has. The header carries the session's CSRF token and the attempt's replay key: the same request
 * sent twice replays the receipt the first attempt committed instead of filing a second draft.
 * @param options Journey, the journey version read, and the attempt's credentials.
 * @returns A committed receipt, or one of the two typed conflicts.
 * @throws ApiError With `UNAUTHENTICATED` (401), `ACCESS_DENIED` (403), `NOT_FOUND` (404),
 * `INVALID_DOCUMENT` (422) for a body or path the route refuses, `BUDGET_EXCEEDED` (429),
 * `INVALID_MODEL_OUTPUT` (502) or `PROVIDER_UNAVAILABLE` (503) for a provider refusal, and
 * `INTERNAL` when the response is unreadable. The page renders those as its own failure, never as
 * a commit.
 */
export async function generateJourneyPlan(options: {
  /** Journey the plan belongs to; the session and the path prove the scope. */
  readonly journeyId: string;
  /** Journey version the caller read; the body states it and the server compares it. */
  readonly expectedJourneyVersion: number;
  /** Session token the route requires in `X-CSRF-Token`. */
  readonly csrfToken: string;
  /** Replay key identifying this start; see `generationFingerprint`. */
  readonly idempotencyKey: string;
}): Promise<PlanGenerationOutcome> {
  let result: unknown;
  try {
    result = await request(collectionPath(options.journeyId), {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": options.csrfToken,
        "Idempotency-Key": options.idempotencyKey,
      },
      body: JSON.stringify(generationRequest(options.expectedJourneyVersion)),
    });
  } catch (error: unknown) {
    const typed = error instanceof ApiError ? conflict(error, options.expectedJourneyVersion) : null;
    if (typed === null) {
      throw error;
    }
    return typed;
  }
  // The envelope check proves the discriminant; the payload is the generated receipt document.
  return { kind: "committed", receipt: result as PlanGenerationReceipt };
}

/**
 * Approves one reviewed draft version at the version this page displayed.
 *
 * The version, the acknowledgement and the journey are the caller's values; the header carries the
 * attempt's replay key and the session's CSRF token. The same request sent twice replays the
 * receipt the first attempt committed, and a decision stated against a version that has moved on —
 * or against frozen inputs that have — returns the `stale` outcome with nothing written.
 * @param options Journey, the draft version reviewed, the acknowledgement and the credentials.
 * @returns A committed receipt, or one of the two typed conflicts.
 * @throws ApiError With `UNAUTHENTICATED` (401), `ACCESS_DENIED` (403), `NOT_FOUND` (404),
 * `POLICY_REJECTED` (422) when the version is not a draft or an essential omission was not
 * acknowledged, `INVALID_DOCUMENT` (422) for a body or path the route refuses, and `INTERNAL` when
 * the response is unreadable. The page renders those as its own failure, never as a commit.
 */
export async function approveJourneyPlan(options: {
  /** Journey the plan belongs to; the session and the path prove the scope. */
  readonly journeyId: string;
  /** Draft version the learner reviewed; the path and the body are both built from it. */
  readonly planVersion: number;
  /** True when the learner explicitly accepted the plan's uncovered objectives. */
  readonly acknowledgeUncovered: boolean;
  /** Session token the route requires in `X-CSRF-Token`. */
  readonly csrfToken: string;
  /** Replay key identifying this decision; see `approvalFingerprint`. */
  readonly idempotencyKey: string;
}): Promise<PlanApprovalOutcome> {
  let result: unknown;
  try {
    result = await request(approvePath(options.journeyId, options.planVersion), {
      method: "POST",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": options.csrfToken,
        "Idempotency-Key": options.idempotencyKey,
      },
      body: JSON.stringify(approvalDecision(options)),
    });
  } catch (error: unknown) {
    const typed = error instanceof ApiError ? conflict(error, options.planVersion) : null;
    if (typed === null) {
      throw error;
    }
    return typed;
  }
  // The envelope check proves the discriminant; the payload is the generated receipt document.
  return { kind: "committed", receipt: result as PlanApprovalReceipt };
}

/**
 * States the stable identity of one approval decision.
 *
 * The replay key is bound to the request, so two decisions are the same attempt exactly when this
 * value matches: the journey, the version reviewed and the acknowledgement. Changing any of them
 * is a different request and needs a fresh key, while retrying the same one replays the first
 * attempt's receipt instead of writing a second activation.
 * @param options The three members the request body and path are built from.
 * @returns A deterministic string identifying that decision at that version.
 */
export function approvalFingerprint(options: {
  /** Journey the plan belongs to. */
  readonly journeyId: string;
  /** Draft version the learner reviewed. */
  readonly planVersion: number;
  /** The acknowledgement the learner stated. */
  readonly acknowledgeUncovered: boolean;
}): string {
  return JSON.stringify([
    options.journeyId,
    options.planVersion,
    options.acknowledgeUncovered,
  ]);
}

/**
 * States the stable identity of one generation start.
 *
 * The replay key is bound to the request, so two starts are the same attempt exactly when this value
 * matches: the journey and the version it was planned from. A start restated against the version a
 * reload reported is a different request and needs a fresh key, while a retry of the same one
 * replays the first attempt's receipt instead of filing a second draft.
 * @param options The journey and the journey version the request states.
 * @returns A deterministic string identifying that start at that version.
 */
export function generationFingerprint(options: {
  /** Journey the plan belongs to. */
  readonly journeyId: string;
  /** Journey version the request states it planned from. */
  readonly expectedJourneyVersion: number;
}): string {
  return JSON.stringify([options.journeyId, options.expectedJourneyVersion]);
}
