/**
 * The role-goal transport this page needs: the saved advert, its job analysis and the requirements
 * that analysis committed.
 *
 * Two of these calls already have a published seam — `api/i1Inputs.ts` saves a pasted advert and the
 * learner's own experience text, and this module calls it rather than restating it. The job analysis
 * start, its persisted status and its committed requirements do not: `features/review/
 * AnalysisReviewPage.tsx` keeps them as private helpers of that page, so this card cannot import them
 * without editing a file outside its allowlist. The three calls below therefore use the generated
 * path templates directly and prove the envelope the same way the sibling seams do, so the contract
 * still decides the paths and a route the server stops publishing fails `npm run typecheck`.
 *
 * **Only the advert is analysed here.** A role goal's employer requirements come from the job
 * analysis over the saved advert; the CV is saved so the review page can derive the learner's claims
 * from it, and nothing on this page treats an experience text as a requirement. Neither text is kept
 * in this module, and no requirement is mapped to a canonical skill here: the server derives the
 * goal's `job_requirement` targets from the requirement records when the goal is saved, so a client
 * that guessed a mapping would invent provenance it cannot know.
 *
 * **Bounded polling.** A status read is issued a fixed number of times and never without a bound, so
 * a run that never finishes leaves the page stating what it knows instead of polling forever.
 *
 * **Session authority.** Every unsafe call carries the session's `X-CSRF-Token` and an
 * `Idempotency-Key` minted for the attempt, both arguments copied from the caller's in-memory session
 * view. This module reads no storage, no cookie and no URL, keeps no credential and retains no text.
 */
import { ApiError } from "../../api/client";
import type { components, operations, paths } from "../../api/generated";

/** One analysis run's persisted status, exactly as the status route publishes it. */
export type AnalysisStatus =
  operations["readJourneyAnalysisStatus"]["responses"][200]["content"]["application/json"]["result"];

/** The committed document one completed job analysis publishes, with its requirements. */
export type JobRequirements =
  operations["readJourneyAnalysisRequirements"]["responses"][200]["content"]["application/json"]["result"];

/** One requirement statement the job analysis committed. */
export type RequirementStatement = JobRequirements["requirements"][number];

/**
 * Delays the page waits before each status read, in milliseconds.
 *
 * The first read is immediate, because the start route already committed the run before it answered;
 * the later entries back off so a transient failure is retried without hammering the service. The
 * length of the list is the hard attempt ceiling, which is what keeps the page from polling without
 * bound.
 */
const POLL_DELAYS_MS: readonly number[] = [0, 100, 250, 500, 1000];

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for a run segment. */
const RUN_PARAM = "{run_id}";

/** Path template of one journey's analysis collection, from the generated contract. */
const ANALYSES_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/analyses`> =
  "/api/v1/journeys/{journey_id}/analyses";

/** Path template of one run's persisted status, from the generated contract. */
const STATUS_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/analyses/${string}/status`> =
  "/api/v1/journeys/{journey_id}/analyses/{run_id}/status";

/** Path template of one run's committed requirements, from the generated contract. */
const REQUIREMENTS_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/analyses/${string}/requirements`
> = "/api/v1/journeys/{journey_id}/analyses/{run_id}/requirements";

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

/** One parsed response: its status and the success envelope's document, still unproven. */
type ParsedDocument = {
  /** HTTP status the response carried. */
  readonly status: number;
  /** The whole success document, whose members the caller proves. */
  readonly document: unknown;
};

/**
 * Sends one analysis request and returns its success document.
 * @param path Versioned path below the API base, built from the generated template.
 * @param init Method, headers and body of the request.
 * @returns The HTTP status and the still-untrusted success document.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body that
 * is not the documented success envelope.
 */
async function requestJson(path: string, init: RequestInit): Promise<ParsedDocument> {
  const response = await fetch(path, init);
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    document = undefined;
  }
  if (isFailureDocument(document)) {
    throw new ApiError(response.status, document.result);
  }
  if (!response.ok) {
    throw ApiError.unreadable(response.status);
  }
  if (!isRecord(document) || document.status !== "complete") {
    throw ApiError.unreadable(response.status);
  }
  return { status: response.status, document };
}

/**
 * Builds the versioned path of one journey's analysis collection.
 * @param journeyId Journey the analysis is started inside.
 * @returns The concrete path the request is sent to.
 */
function analysesPath(journeyId: string): string {
  return ANALYSES_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one run's persisted status.
 * @param journeyId Journey the run belongs to.
 * @param runId Run identifier the start route answered with.
 * @returns The concrete path the request is sent to.
 */
function statusPath(journeyId: string, runId: string): string {
  return STATUS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    RUN_PARAM,
    encodeURIComponent(runId),
  );
}

/**
 * Builds the versioned path of one run's committed requirements.
 * @param journeyId Journey the run belongs to.
 * @param runId Run identifier the start route answered with.
 * @returns The concrete path the request is sent to.
 */
function requirementsPath(journeyId: string, runId: string): string {
  return REQUIREMENTS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    RUN_PARAM,
    encodeURIComponent(runId),
  );
}

/**
 * Waits for one poll delay.
 * @param milliseconds Delay before the next status read.
 * @returns A promise that settles after the delay.
 */
function wait(milliseconds: number): Promise<void> {
  return new Promise((resolve) => {
    setTimeout(resolve, milliseconds);
  });
}

/**
 * Starts the job analysis over one saved advert.
 *
 * The request names the snapshot and no text: the route reads the stored advert through the session's
 * scope, so no advert content travels on this call and the run pins the exact version it read.
 * @param options Journey, session token, replay key and the saved snapshot's identifier.
 * @returns The durable run identifier the status and requirements routes address.
 * @throws ApiError With `UNKNOWN_REFERENCE` (422) for a snapshot this journey did not save,
 * `NOT_FOUND` (404) for a journey this session cannot see, `BUDGET_EXCEEDED` or
 * `PROVIDER_UNAVAILABLE` when the analysis cannot run, `ACCESS_DENIED` (403) for a rejected CSRF
 * token, `UNAUTHENTICATED` (401) without a session, or `INTERNAL` when the response is unreadable.
 */
export async function startJobAnalysis(options: {
  readonly journeyId: string;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
  readonly sourceId: string;
}): Promise<string> {
  const parsed = await requestJson(analysesPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify({ schema_version: 1, kind: "job", source_id: options.sourceId }),
  });
  const runId = isRecord(parsed.document) ? parsed.document.run_id : undefined;
  if (typeof runId !== "string" || runId.length === 0) {
    throw ApiError.unreadable(parsed.status);
  }
  return runId;
}

/**
 * Reads one run's persisted status.
 * @param options Journey the run belongs to and the run identifier.
 * @returns The status document, whose own `status` member is the run's state.
 * @throws ApiError With `NOT_FOUND` for a run this session cannot see, `UNAUTHENTICATED` without a
 * session, or `INTERNAL` when the response is unreadable.
 */
export async function readJobStatus(options: {
  readonly journeyId: string;
  readonly runId: string;
}): Promise<AnalysisStatus> {
  const parsed = await requestJson(statusPath(options.journeyId, options.runId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  const result = isRecord(parsed.document) ? parsed.document.result : undefined;
  if (
    !isRecord(result) ||
    typeof result.run_id !== "string" ||
    typeof result.status !== "string" ||
    typeof result.result_available !== "boolean"
  ) {
    throw ApiError.unreadable(parsed.status);
  }
  // The check above proves the members this page reads; the rest is the generated document.
  return result as AnalysisStatus;
}

/**
 * Reads the requirements one completed job analysis committed.
 * @param options Journey the run belongs to and the run identifier.
 * @returns The committed document, with one requirement statement per claim it extracted.
 * @throws ApiError With `NOT_FOUND` for a run this session cannot see, `INVALID_DOCUMENT` (422) when
 * the run committed no requirements document, or `INTERNAL` when the response is unreadable.
 */
export async function readJobRequirements(options: {
  readonly journeyId: string;
  readonly runId: string;
}): Promise<JobRequirements> {
  const parsed = await requestJson(requirementsPath(options.journeyId, options.runId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  const result = isRecord(parsed.document) ? parsed.document.result : undefined;
  if (!isRecord(result) || !Array.isArray(result.requirements)) {
    throw ApiError.unreadable(parsed.status);
  }
  // The check above proves the members this page reads; the rest is the generated document.
  return result as JobRequirements;
}

/** What one bounded analysis attempt reached. */
export type AnalysisOutcome =
  | {
      /** The run ended with a readable requirements document. */
      readonly kind: "complete";
      /** The requirements the analysis committed. */
      readonly requirements: readonly RequirementStatement[];
      /** Unknowns the analysis itself recorded, in its own words. */
      readonly unknowns: readonly string[];
    }
  | {
      /** The run ended without a requirements document. */
      readonly kind: "incomplete";
      /** The run's own terminal status, which says why it stopped. */
      readonly status: string;
    }
  | {
      /** A status read failed before the run reached a terminal state. */
      readonly kind: "failed";
      /** The failure that ended the attempt, still unknown until the caller narrows it. */
      readonly error: unknown;
    };

/**
 * Reports whether one persisted status is terminal, so polling must stop.
 * @param status The run's own status member.
 * @returns True for every terminal member of the published vocabulary.
 */
function isTerminal(status: string): boolean {
  return status === "complete" || status === "partial" || status === "failed" || status === "needs_input";
}

/**
 * Runs one bounded job analysis and reads its requirements when it commits them.
 *
 * The attempt stops at the first terminal status, at the attempt ceiling or at the first failed read,
 * and reports which of the three happened. It never starts a second run: a retry is the learner
 * activating the page's own control, so one attempt never costs two analyses.
 * @param options Journey, the run identifier and the abort signal the attempt is cancelled with.
 * @returns What the attempt reached.
 */
export async function awaitJobRequirements(options: {
  readonly journeyId: string;
  readonly runId: string;
  readonly signal: AbortSignal;
}): Promise<AnalysisOutcome> {
  for (const delay of POLL_DELAYS_MS) {
    if (options.signal.aborted) {
      return { kind: "incomplete", status: "cancelled" };
    }
    if (delay > 0) {
      await wait(delay);
    }
    try {
      const status = await readJobStatus({ journeyId: options.journeyId, runId: options.runId });
      if (!isTerminal(status.status)) {
        continue;
      }
      if (status.status !== "complete" || !status.result_available) {
        return { kind: "incomplete", status: status.status };
      }
      const document = await readJobRequirements({
        journeyId: options.journeyId,
        runId: options.runId,
      });
      return {
        kind: "complete",
        requirements: document.requirements,
        unknowns: document.unknowns,
      };
    } catch (error: unknown) {
      return { kind: "failed", error };
    }
  }
  // The bound was reached without a terminal status, so the page states that instead of guessing the
  // run's outcome.
  return { kind: "incomplete", status: "not_finished" };
}
