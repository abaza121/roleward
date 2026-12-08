/*
 * The protected review page: one journey's requirements, experience and gap analyses, wired to the
 * typed analysis routes (I1.33).
 *
 * The page is the only place a review analysis becomes a request, so every rule the card states
 * lives here or in the generated contract it calls.
 *
 * **The journey comes from the server, never from the address.** The page reads the account's own
 * journey list — a route that filters inside the session's scope — and uses the identifier that
 * answer carries. There is no journey, run or owner parameter in the URL, so a visitor cannot point
 * the page at a journey or a run the server has not already proved they can see. A journey that
 * disappears answers `NOT_FOUND`, which the page renders as its normal "no longer available" state
 * instead of as a defect.
 *
 * **Three analyses, in dependency order.** A job-advert analysis reads one saved snapshot, a
 * candidate analysis reads one saved snapshot, and the gap analysis reads the two *completed* run
 * identifiers the page received from its own start receipts. No run identifier is guessed, read
 * from a URL or rebuilt from a source: the gap start is issued only after both earlier runs report
 * a completed result, and it is never issued with an identifier the page did not receive.
 *
 * **One durable operation when the build serves it.** The additive operation route runs the same
 * three analyses as one review, and publishes each child stage's state and recorded phase while it
 * runs. The page starts that operation with one replay key per selected snapshot pair and follows
 * the server's own steps; the committed text is still read from the existing requirements and gap
 * detail routes, keyed by the child run each step publishes. A `404` or `405` from the start route
 * is the one fallback signal — one probe, after which every action takes the serial chain below
 * unchanged — so a build without the route behaves exactly as it did and an accepted operation is
 * never abandoned for it.
 *
 * **Reattaching is the reload path.** Nothing is stored in the browser, so after a reload the page
 * reads the journey's latest review operation and adopts it only when its pinned inputs name the
 * exact saved advert and experience snapshots that are selected. A summary pinned to another
 * selection is never shown as this one's, and no reload ever dispatches a second analysis.
 *
 * **Bounded polling.** The start route pins the run and returns only after the attempt committed or
 * failed, so the persisted status it names is normally terminal at the first read. The page still
 * polls with a small fixed schedule and a hard attempt ceiling: a status read that fails
 * transiently is retried within that bound, and the loop stops on `complete`, `partial`, `failed`
 * or `needs_input` — the closed vocabulary the route publishes. A run that stops short is shown
 * with its last committed stage, its checkpoint count and whether it can resume, and a retry
 * re-sends the same chosen inputs. The durable operation's bounded poll is the shared client's, and
 * it neither retries the operation nor marks it failed on a read failure.
 *
 * **One replay key per request.** A start carries the session's CSRF token and an
 * `Idempotency-Key` minted for that exact request body: a retry of the same request presents the
 * same key and replays the receipt instead of running a second analysis, and a different body gets
 * a fresh key. Keys are never deleted, so a retry after a refusal replays rather than re-runs. They
 * live in a ref: this page's memory, never browser storage, a cookie or a URL.
 *
 * **The documents are the authority.** On a finished run the page reads the requirements detail and,
 * for the gap run, the persisted gap result. Every priority, basis, classification, rationale,
 * uncertainty, recommendation and source span is rendered from those documents; the page
 * recalculates nothing, joins nothing it cannot join, and invents no requirement wording, run
 * identifier or reviewable record. The gap findings name their requirement by record identifier and
 * version while the requirements document publishes logical keys, so no join between the two exists
 * at this contract and a mapping is identified by its analysed skill rather than by a sentence the
 * page made up.
 *
 * **The decision is stated against the record the gaps read published.** Every finding names the
 * `gap:<uuid7>` record and version the gap start minted, so the page can mount the correction form
 * against a record it legitimately received instead of inventing one. Choosing a mapping reads the
 * saved review first — a read, never a write — and the form is mounted with the version and profile
 * reference that read reported. The page submits nothing on mount, on a re-read or on a timer: the
 * only decision request is the one the learner sends from the form. After a commit the page reads
 * the saved review again, so the versions it shows and the form it mounts next are the
 * authoritative ones, and a stale refusal keeps the unsaved edit for a deliberate reload.
 *
 * **A correction extends the journey's candidate profile.** No route publishes a profile
 * identifier before the first review exists, so the page mints one `profile:<uuid7>` per page
 * session and asserts no expected profile version until a read reports one. After that every
 * target carries the identifier and version that read reported, and the identifier stays stable
 * while the same decision is retried because it is part of the decision's replay key.
 *
 * **The saved inputs are chosen in order.** The page walks three saved-input steps — advert,
 * experience, analysis — and only a deliberate activation commits one. Activating a saved advert
 * opens Experience, activating a saved experience reveals the existing start control, and reopening
 * either step keeps its selection and re-exposes the action that follows it. The newest saved input
 * stays the default the start bodies name, but a default, a re-render, a focus or Back never
 * advances a step, and an activated identifier the journey no longer lists commits nothing, so no
 * start can name a source the server does not hold. The order is the pure derivation in
 * `reviewInputSteps.ts`, which the page renders rather than restating.
 *
 * **The default selection is committable without a pointer.** Every saved option carries its own
 * visible commit control — "Use this advert" or "Use this experience" — and the option's own radio
 * commits on Space or Enter. Both exist because the selected option is the one a browser reports no
 * activation event for: a checked radio in a one-option group, which is exactly the default the page
 * opens with, sends no `click`, `change` or `input` for Space, Enter or an arrow key, so without them
 * a keyboard-only learner could read the default choice but never commit it. Neither control commits
 * anything the learner did not activate, and neither starts an analysis.
 *
 * **The rail states the flow; the panels stay the authority.** The page mounts the shared `StepRail`
 * over Advert → Experience → Analysis → Results, and the step it reports as current is the same
 * derivation the panels render — `deriveReviewRail` in `reviewInputSteps.ts` — so no second count or
 * mapping of statuses to steps exists here. A reopened saved-input step is where the reader stands.
 * Results opens only for the run's own authorized result document, read for the run the status named
 * at the two saved versions that run was started with, so a partial, failed, needs-input or
 * interrupted analysis — and any document from another run or another selection — leaves the flow on
 * Analysis, with that status rendered beside it and its own retry where the contract offers one.
 *
 * **No auto-submit and no stored draft.** Every request is caused by a deliberate activation;
 * mounting, refreshing or resuming only reads what the server holds. Choosing a saved input is not
 * starting an analysis: the start control is the one dispatch. The chosen inputs live in this
 * component's state, and no draft, token or selection is written to storage or to the URL.
 *
 * **The estimate is the server's own instant.** When the deployment calibrated this operation, the
 * summary it publishes carries an absolute UTC finish instant. The page measures nothing itself: it
 * passes the deadline the shared model parsed from the summary it renders, so one countdown appears
 * while the operation is active, is paused while a status read cannot be confirmed, and disappears
 * once the attempt decides or its result is read. A legacy document that publishes no instant keeps
 * the stage display this page already had, and a summary pinned to another selection supplies no
 * estimate because the page never adopts it as this analysis.
 */
import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { JSX } from "react";
import { Link } from "react-router";
import shellStyles from "../../app/App.module.css";
import { ApiError, isNotFoundError, listJourneys } from "../../api/client";
import type { ApiErrorCode, JourneySummary } from "../../api/client";
import type { components, operations, paths } from "../../api/generated";
import { listJourneyInputs } from "../../api/i1Inputs";
import type { InputMetadata } from "../../api/i1Inputs";
import { readCorrectionVersion } from "../../api/i1Analysis";
import type {
  CorrectionCitation,
  GapReviewTarget,
  ReviewedGap,
  StoredReview,
} from "../../api/i1Analysis";
import { privateQueryKey } from "../../api/queryKeys";
import { LoadingState } from "../../components/LoadingState";
import { StepRail } from "../../components/StepRail";
import type { StepRailStep } from "../../components/StepRail";
import { useSession } from "../auth/sessionContext";
import fieldStyles from "../intake/IntakeFields.module.css";
// The explicit `.jsx` specifier keeps this import exact on a case-insensitive worktree: the sibling
// `analysisProgress.ts` differs from this module's name only in casing, so a bare `AnalysisProgress`
// specifier would resolve to that module first. TypeScript and Vite both map `.jsx` onto `.tsx`.
import { AnalysisProgress } from "../analysis/AnalysisProgress.jsx";
import { STEP_STAGES, deadlineOf } from "../analysis/analysisProgress";
import type {
  AnalysisDeadline,
  AnalysisOperationSummary,
  AnalysisStep,
  StepStage,
} from "../analysis/analysisProgress";
import { CorrectionForm } from "./CorrectionForm";
import { GapMappings } from "./GapMappings";
import type { CandidateMappingEntry } from "./GapMappings";
import { RequirementsPanel } from "./RequirementsPanel";
import type { ReviewableRequirement } from "./RequirementsPanel";
import {
  REVIEW_INPUT_COMMIT_LABELS,
  deriveReviewInputSteps,
  deriveReviewRail,
  deriveReviewResult,
  reviewFlowStepSentence,
  reviewInputCommitName,
} from "./reviewInputSteps";
import type {
  ReviewInputPair,
  ReviewInputChoiceStepId,
  ReviewTerminalStatus,
} from "./reviewInputSteps";
import type { ReviewInputStepId } from "./reviewInputSteps";
import { useReviewProgress } from "./useReviewProgress";
import type { ReviewProgressState } from "./useReviewProgress";
import { uuid7 } from "./uuid7";

/** The success document of one analysis start, as the route publishes it. */
type StartDocument =
  operations["startJourneyAnalysis"]["responses"][201]["content"]["application/json"];

/** One persisted run status, exactly as the status route publishes it. */
type RunStatus =
  operations["readJourneyAnalysisStatus"]["responses"][200]["content"]["application/json"]["result"];

/** One committed job analysis, exactly as the requirements route publishes it. */
type RequirementsDocument =
  operations["readJourneyAnalysisRequirements"]["responses"][200]["content"]["application/json"];

/** One committed gap analysis, exactly as the gaps route publishes it. */
type GapsDocument =
  operations["readJourneyAnalysisGaps"]["responses"][200]["content"]["application/json"];

/** One start body, exactly as the start route publishes it. */
type StartRequest = operations["startJourneyAnalysis"]["requestBody"]["content"]["application/json"];

/** The three analyses of one review, in the order the page runs them. */
type StageName = "job" | "candidate" | "gaps";

/** Every stage, in the order the chain runs them. */
const STAGES: readonly StageName[] = ["job", "candidate", "gaps"];

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for a run segment. */
const RUN_PARAM = "{run_id}";

/** Path template of one journey's analysis collection. */
const ANALYSES_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/analyses`> =
  "/api/v1/journeys/{journey_id}/analyses";

/** Path template of one run's persisted status. */
const STATUS_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/analyses/${string}/status`> =
  "/api/v1/journeys/{journey_id}/analyses/{run_id}/status";

/** Path template of one run's committed requirements. */
const REQUIREMENTS_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/analyses/${string}/requirements`
> = "/api/v1/journeys/{journey_id}/analyses/{run_id}/requirements";

/** Path template of one run's committed gap analysis. */
const GAPS_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/analyses/${string}/gaps`> =
  "/api/v1/journeys/{journey_id}/analyses/{run_id}/gaps";

/**
 * Delays the page waits before each status read, in milliseconds.
 *
 * The first read is immediate, because the start route already committed the run before it
 * answered; the later entries back off so a transient read failure is retried without hammering the
 * service. The length of this list is the hard attempt ceiling: five status reads with at most one
 * second between them, after which the page stops polling and reports what it knows instead of
 * polling without bound.
 */
const POLL_DELAYS_MS: readonly number[] = [0, 100, 250, 500, 1000];

/** Documented source kind of a saved job advert, as the intake page records it. */
const JOB_INPUT_KIND = "job_text";

/** Documented source kind of the learner's saved experience text. */
const CANDIDATE_INPUT_KIND = "candidate_text";

/** Stage wording a reader sees; the subject forms the sentence the progress region announces. */
const STAGE_LABELS: Readonly<Record<StageName, string>> = {
  job: "Job advert requirements",
  candidate: "Your experience claims",
  gaps: "Gap mappings",
};

/** What each analysis reads, so a stage row is never only a label. */
const STAGE_QUESTIONS: Readonly<Record<StageName, string>> = {
  job: "What the posting asks for, with the passage that supports each requirement.",
  candidate: "What your saved experience states, as the claims the gap analysis reads.",
  gaps:
    "How far the recorded experience covers each requirement, and what stays open. Starts only " +
    "once both earlier analyses reached a completed result.",
};

/** The subject of each stage, used inside the sentences the live region announces. */
const STAGE_SUBJECTS: Readonly<Record<StageName, string>> = {
  job: "job advert",
  candidate: "experience",
  gaps: "gap",
};

/** Last committed stage wording, from the closed checkpoint vocabulary the route publishes. */
const CHECKPOINT_LABELS: Readonly<Record<string, string>> = {
  inputs_pinned: "Inputs pinned",
  analysis_committed: "Analysis committed",
  result_ready: "Result ready",
};

/** Wording of the four persisted states of a run. */
const RUN_STATUS_LABELS: Readonly<Record<string, string>> = {
  complete: "Complete",
  partial: "Partial: the run committed a result with gaps",
  needs_input: "Needs input: the run stopped before it finished",
  failed: "Failed: the run ended without a result",
};

/** Sentence shown when a start request never reached an answer. */
const START_FAILURE =
  "The analysis could not be started. The chosen inputs are still selected, and trying again " +
  "sends the same request under the same replay key.";

/** Sentence shown when a run's status could not be read. */
const STATUS_FAILURE =
  "The analysis was started, but its saved status could not be read, so this page does not know " +
  "whether it finished. The run itself is unchanged.";

/** Sentence shown when a status read kept failing until the polling limit. */
const STATUS_TIMEOUT =
  "The saved status kept failing until the polling limit, so this page stopped asking. The run " +
  "may still be recorded; trying again reads it without starting another analysis.";

/** Sentence shown when the requirements document could not be read. */
const REQUIREMENTS_FAILURE =
  "The requirements of this analysis could not be read. The analysis itself is unchanged.";

/** Sentence shown when the committed gap result could not be read. */
const GAPS_FAILURE = "The gap mappings could not be read. The analysis itself is unchanged.";

/** What one committed decision did, in the words the confirmation uses. */
const DECISION_LABELS: Readonly<Record<components["schemas"]["CorrectionKind"], string>> = {
  confirm: "confirmed",
  correct: "corrected",
  remove: "removed",
};

/** Sentence shown when the saved review of one mapping could not be read. */
const REVIEW_READ_FAILURE =
  "The saved review of this mapping could not be read, so no decision is offered for it. Nothing " +
  "was submitted.";

/** Sentence shown while the durable review operation is being started. */
const REVIEW_STARTING = "Starting the review analysis and recording its pinned snapshots.";

/** Sentence the shared progress view shows while a review keeps running on the server. */
const REVIEW_RUNNING_HINT =
  "This review keeps running on the server if you close the page; reopening it reads the same " +
  "operation rather than starting another one.";

/** What one published child step's committed result is, when it has one. */
type ChildResult = {
  /** The analysis status the step published, which is the panel's own note. */
  readonly status: "complete" | "partial";
  /** Child run the committed document belongs to, which the detail route addresses. */
  readonly runId: string;
};

/** What one failed request reported: its typed code, a safe sentence and whether it may pass later. */
type FailureInfo = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** Explanation written by this page, or the server's own safe message. */
  readonly message: string;
  /** Whether the server said the same request may succeed later. */
  readonly retryable: boolean;
};

/** One state of a single stage's run. */
type RunState =
  | { readonly kind: "idle" }
  | { readonly kind: "starting" }
  | {
      readonly kind: "polling";
      /** Run identifier the start receipt named. */
      readonly runId: string;
      /** Last status read, or null before the first answer. */
      readonly status: RunStatus | null;
      /** How many status reads have been answered, so the bound is visible. */
      readonly reads: number;
    }
  | { readonly kind: "finished"; readonly runId: string; readonly status: RunStatus }
  | { readonly kind: "needs_input"; readonly runId: string; readonly status: RunStatus }
  | {
      readonly kind: "failed";
      /** Run the page received, or null when the start itself failed. */
      readonly runId: string | null;
      /** Persisted status when the run itself failed, or null for a request failure. */
      readonly status: RunStatus | null;
      /** What the failure reported. */
      readonly failure: FailureInfo;
    };

/** The three stages' states. */
type RunsState = Readonly<Record<StageName, RunState>>;

/** One read of a result document: pending, finished or failed. */
type ReadState<TDocument> =
  | { readonly kind: "idle" }
  | { readonly kind: "loading"; readonly runId: string }
  | { readonly kind: "ready"; readonly document: TDocument; readonly runId: string }
  | { readonly kind: "failed"; readonly failure: FailureInfo; readonly runId: string };

/** One read of a mapping's saved review, which is what a decision is stated against. */
type SavedReviewState =
  | { readonly kind: "idle" }
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly stored: StoredReview }
  | { readonly kind: "failed"; readonly failure: FailureInfo };

/** The state before any analysis has been started. */
const IDLE_RUNS: RunsState = {
  job: { kind: "idle" },
  candidate: { kind: "idle" },
  gaps: { kind: "idle" },
};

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
 * The check proves only the members this page consumes: the discriminant and the error document's
 * code, message, details and retryable flag. Everything else is the generated contract's business.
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
function isSuccessEnvelope(document: unknown): document is { status: "complete"; result: unknown } {
  return isRecord(document) && document.status === "complete" && Object.hasOwn(document, "result");
}

/** One response the page read: its status and its parsed body. */
type ParsedResponse = {
  /** HTTP status the response carried. */
  readonly status: number;
  /** Parsed body, `undefined` when the body was not JSON. */
  readonly document: unknown;
};

/**
 * Requests one analysis route and parses its body, throwing for a documented failure.
 *
 * A failure envelope becomes the shell's `ApiError` before the status is inspected, so a caller
 * switches on the generated code and on `retryable` rather than on message text; a response that is
 * neither envelope becomes `INTERNAL` with the client's fixed message and never a render of foreign
 * text. This is the same narrowing `api/client.ts` performs, repeated here because the analysis
 * routes have no wrapper module yet and this card may not add one.
 * @param path Versioned path below `/api/v1`, built from a generated template.
 * @param init Method, headers and body of the request.
 * @returns The response status and its parsed body, unchecked beyond the failure envelope.
 * @throws ApiError For a documented failure envelope, or an unenveloped non-ok response.
 */
async function requestJson(path: string, init: RequestInit): Promise<ParsedResponse> {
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
  return { status: response.status, document };
}

/**
 * Builds the versioned path of one journey's analysis collection.
 * @param journeyId Server-issued journey identifier, encoded into the one path segment.
 * @returns The concrete path a start is sent to.
 */
function analysesPath(journeyId: string): string {
  return ANALYSES_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one run's status.
 * @param journeyId Journey the run belongs to.
 * @param runId `run:<uuid7>` identifier the start receipt named.
 * @returns The concrete path a status read is sent to.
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
 * @param runId `run:<uuid7>` identifier the start receipt named.
 * @returns The concrete path a requirements read is sent to.
 */
function requirementsPath(journeyId: string, runId: string): string {
  return REQUIREMENTS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    RUN_PARAM,
    encodeURIComponent(runId),
  );
}

/**
 * Builds the versioned path of one run's committed gap analysis.
 * @param journeyId Journey the run belongs to.
 * @param runId `run:<uuid7>` identifier the start receipt named.
 * @returns The concrete path a gaps read is sent to.
 */
function gapsPath(journeyId: string, runId: string): string {
  return GAPS_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    RUN_PARAM,
    encodeURIComponent(runId),
  );
}

/**
 * Starts one analysis with the session's token and the request's replay key.
 *
 * The start document carries the run identifier and the pinned input receipt, so it is read as a
 * whole rather than unwrapped. The pipeline is not re-validated here: the payload comes from this
 * project's own server and its type is the generated contract, so the one assertion at the end is
 * the deliberate narrowing at the network boundary.
 * @param options Journey, session token, replay key and the typed start body.
 * @returns The start document naming the durable run and what it pinned.
 * @throws ApiError For a documented refusal, or for a body that is not the start envelope.
 */
async function startAnalysis(options: {
  readonly journeyId: string;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
  readonly request: StartRequest;
}): Promise<StartDocument> {
  const response = await requestJson(analysesPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify(options.request),
  });
  const document = response.document;
  if (
    !isRecord(document) ||
    document.status !== "complete" ||
    typeof document.run_id !== "string" ||
    typeof document.operation !== "string" ||
    !isRecord(document.result)
  ) {
    throw ApiError.unreadable(response.status);
  }
  // The envelope check proves the members this page reads; the rest is the generated document.
  return document as StartDocument;
}

/**
 * Reads one run's persisted status, which is the authoritative progress document.
 * @param options Journey the run belongs to and the run identifier the start receipt named.
 * @returns The typed status document.
 * @throws ApiError With `NOT_FOUND` for a run this session cannot see, `UNAUTHENTICATED` for an
 * expired session, and `INTERNAL` when the response is unreadable.
 */
async function readAnalysisStatus(options: {
  readonly journeyId: string;
  readonly runId: string;
}): Promise<RunStatus> {
  const response = await requestJson(statusPath(options.journeyId, options.runId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  if (!isSuccessEnvelope(response.document) || !isRecord(response.document.result)) {
    throw ApiError.unreadable(response.status);
  }
  // The envelope check proves the discriminant; the payload is the generated status document.
  return response.document.result as RunStatus;
}

/**
 * Reads one job run's committed requirements.
 * @param options Journey the run belongs to and the run identifier the start receipt named.
 * @returns The typed requirements document with its provenance.
 * @throws ApiError With `NOT_FOUND` for a run this session cannot see, `INVALID_DOCUMENT` when the
 * run is not a completed job analysis, and `INTERNAL` when the response is unreadable.
 */
async function readAnalysisRequirements(options: {
  readonly journeyId: string;
  readonly runId: string;
}): Promise<RequirementsDocument> {
  const response = await requestJson(requirementsPath(options.journeyId, options.runId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  if (!isSuccessEnvelope(response.document) || !isRecord(response.document.result)) {
    throw ApiError.unreadable(response.status);
  }
  // The envelope check proves the discriminant; the payload is the generated requirements document.
  return response.document as RequirementsDocument;
}

/**
 * Reads one gap run's committed result.
 * @param options Journey the run belongs to and the run identifier the start receipt named.
 * @returns The typed gap document with every finding's lineage and spans.
 * @throws ApiError With `NOT_FOUND` for a run this session cannot see, `INVALID_DOCUMENT` when the
 * run is not a completed gap analysis, and `INTERNAL` when the response is unreadable.
 */
async function readAnalysisGaps(options: {
  readonly journeyId: string;
  readonly runId: string;
}): Promise<GapsDocument> {
  const response = await requestJson(gapsPath(options.journeyId, options.runId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  if (!isSuccessEnvelope(response.document) || !isRecord(response.document.result)) {
    throw ApiError.unreadable(response.status);
  }
  // The envelope check proves the discriminant; the payload is the generated gap document.
  return response.document as GapsDocument;
}

/**
 * Turns one caught failure into the fact this page renders.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @param fallback Sentence this page wrote for the request that failed.
 * @returns The typed code, a safe sentence and whether another attempt may succeed.
 */
function failureInfo(error: unknown, fallback: string): FailureInfo {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}

/**
 * Reports whether a stored run state is terminal for this page.
 *
 * Every member of the published status vocabulary is terminal here: `complete` and `partial` have
 * committed their result, `failed` has ended without one, and `needs_input` states that the run
 * stopped at its pins. Polling therefore never continues past one of them.
 * @param status Persisted run document.
 * @returns True when the page must stop polling this run.
 */
function isTerminal(status: RunStatus): boolean {
  return (
    status.status === "complete" ||
    status.status === "partial" ||
    status.status === "failed" ||
    status.status === "needs_input"
  );
}

/**
 * Reports whether a run committed a result document a detail read can return.
 * @param status Persisted run document.
 * @returns True when the requirements or gap detail route can serve this run.
 */
function isResultReadable(status: RunStatus): boolean {
  return status.result_available && (status.status === "complete" || status.status === "partial");
}

/**
 * Reports whether a run may supply one side of a gap analysis.
 *
 * The gaps route reads the records a completed run pinned, so the page issues the gap start only
 * for a run that reported `complete` and committed its result. A partial or unfinished run has no
 * run identifier the gap analysis may be given, and this page never supplies one it did not receive
 * from a completed run.
 * @param status Persisted run document.
 * @returns True when the run can be named in a gap start.
 */
function isGapReady(status: RunStatus): boolean {
  return status.status === "complete" && status.result_available;
}

/**
 * Builds the run state one persisted status puts the stage in.
 * @param stage Stage the run belongs to.
 * @param runId Run identifier the start receipt named.
 * @param status Persisted run document.
 * @returns The finished, needs-input or failed state for that stage.
 */
function runStateOf(stage: StageName, runId: string, status: RunStatus): RunState {
  switch (status.status) {
    case "complete":
    case "partial":
      return { kind: "finished", runId, status };
    case "needs_input":
      return { kind: "needs_input", runId, status };
    case "failed":
      return {
        kind: "failed",
        runId,
        status,
        failure: {
          code: status.error_code ?? null,
          message:
            `The ${STAGE_SUBJECTS[stage]} analysis failed at its last committed stage and ` +
            "committed no result.",
          retryable: status.resumable,
        },
      };
  }
}

/**
 * Reads an optional string member of a persisted document without trusting its meaning.
 * @param value Member of a persisted run document.
 * @returns The string, or null when the member is absent or not a string.
 */
function optionalString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

/**
 * Reads a published child step's committed result, when it published one.
 *
 * A step names a readable result only when it reached `complete` or `partial` and carries the child
 * run that result belongs to. Every other state — queued, running, pending, skipped or failed — has
 * no document to read, and the page never invents one for it.
 * @param step The step the summary published for a stage, if it published one.
 * @returns The result's analysis status and child run, or null when the step has no result.
 */
function childResultOf(step: AnalysisStep | undefined): ChildResult | null {
  if (step === undefined || step.run_id === null) {
    return null;
  }
  if (step.state === "complete" || step.state === "partial") {
    return { status: step.state, runId: step.run_id };
  }
  return null;
}

/**
 * Writes the sentence the durable progress region shows before any summary exists.
 * @param state The review-progress hook's state.
 * @returns The sentence for the starting, failed or idle state.
 */
function durablePendingSentence(state: ReviewProgressState): string {
  switch (state.kind) {
    case "starting":
      return REVIEW_STARTING;
    case "failed":
      return "The review could not be started.";
    default:
      return "No analysis has been started.";
  }
}

/**
 * Renders one persisted status's stage, checkpoint count and resumability.
 *
 * The three facts are exactly what the status route publishes for "in progress", "needs input" and
 * "finished", so the row never claims progress the document does not state.
 * @param props Persisted status to describe.
 * @returns The definition list of persisted facts.
 */
function RunStatusFacts({ status }: { readonly status: RunStatus }): JSX.Element {
  const stage = optionalString(status.stage);
  return (
    <dl>
      <dt>State</dt>
      <dd>{RUN_STATUS_LABELS[status.status] ?? status.status}</dd>
      <dt>Last committed stage</dt>
      <dd>
        {stage === null ? "No checkpoint has been written" : CHECKPOINT_LABELS[stage] ?? stage}
      </dd>
      <dt>Checkpoints</dt>
      <dd>{status.checkpoints}</dd>
      <dt>Can resume</dt>
      <dd>
        {status.resumable
          ? "Yes: the pinned inputs can be resumed"
          : "No: the analysis must be started again"}
      </dd>
      <dt>Result document</dt>
      <dd>{status.result_available ? "Available to read" : "Not available"}</dd>
    </dl>
  );
}

/**
 * Renders what one stage of the chain is doing.
 * @param props Stage state to describe.
 * @returns The stage's current explanation, with its persisted facts when a status exists.
 */
function StageDetail({ run }: { readonly run: RunState }): JSX.Element {
  switch (run.kind) {
    case "idle":
      return <p>Not started.</p>;
    case "starting":
      return <p>Starting the analysis and recording its pinned input.</p>;
    case "polling":
      return (
        <>
          <p>
            {run.status === null
              ? "Reading the saved status of this run."
              : `Answered status reads: ${run.reads} of at most ${POLL_DELAYS_MS.length}.`}
          </p>
          {run.status === null ? null : <RunStatusFacts status={run.status} />}
        </>
      );
    case "finished":
      return (
        <>
          <p>The analysis finished.</p>
          <RunStatusFacts status={run.status} />
        </>
      );
    case "needs_input":
      return (
        <>
          <p>The analysis stopped before it finished.</p>
          <RunStatusFacts status={run.status} />
        </>
      );
    case "failed":
      return (
        <>
          <p>The analysis did not finish.</p>
          {run.status === null ? null : <RunStatusFacts status={run.status} />}
        </>
      );
  }
}

/**
 * Names the stage the chain stopped in, if any.
 * @param runs Current state of the three stages.
 * @returns The first failed stage, or the first needs-input stage, or null.
 */
function stoppedStage(runs: RunsState): StageName | null {
  return (
    STAGES.find((stage) => runs[stage].kind === "failed") ??
    STAGES.find((stage) => runs[stage].kind === "needs_input") ??
    null
  );
}

/**
 * Writes the one sentence the page's live region announces.
 *
 * The sentence follows the chain's own state rather than a timer, so it changes exactly when the
 * learner has something new to know: a stage starting, a status being read, a run stopping short, or
 * every result being ready.
 * @param runs Current state of the three stages.
 * @returns The sentence to announce, or an empty string when nothing has been started.
 */
function progressSentence(runs: RunsState): string {
  const stopped = stoppedStage(runs);
  if (stopped !== null) {
    return runs[stopped].kind === "failed"
      ? `The ${STAGE_SUBJECTS[stopped]} analysis failed; the explanation above says what happened.`
      : `The ${STAGE_SUBJECTS[stopped]} analysis needs input before it can finish.`;
  }
  const startingStage = STAGES.find((stage) => runs[stage].kind === "starting");
  if (startingStage !== undefined) {
    return `Starting the ${STAGE_SUBJECTS[startingStage]} analysis.`;
  }
  const pollingStage = STAGES.find((stage) => runs[stage].kind === "polling");
  if (pollingStage !== undefined) {
    return `Reading the saved status of the ${STAGE_SUBJECTS[pollingStage]} analysis.`;
  }
  if (STAGES.every((stage) => runs[stage].kind === "idle")) {
    return "No analysis has been started.";
  }
  if (STAGES.every((stage) => runs[stage].kind === "finished")) {
    return "All three analyses finished. The results are below.";
  }
  const job = runs.job;
  if (job.kind === "finished" && !isGapReady(job.status)) {
    return "The job advert analysis finished with a partial result, so the gap analysis was not started.";
  }
  if (job.kind === "finished" && runs.candidate.kind === "idle") {
    return "The job advert analysis finished. The experience analysis starts next.";
  }
  const candidate = runs.candidate;
  if (candidate.kind === "finished" && !isGapReady(candidate.status)) {
    return "The experience analysis finished with a partial result, so the gap analysis was not started.";
  }
  if (candidate.kind === "finished" && runs.gaps.kind === "idle") {
    return "The experience analysis finished. The gap analysis starts next.";
  }
  return "";
}

/**
 * Pairs the two saved inputs selected now, at the versions a start would name.
 * @param jobInput Selected saved advert, or null when the journey lists none.
 * @param candidateInput Selected saved experience, or null when the journey lists none.
 * @returns The pair the current selection names, or null while either side is missing.
 */
function selectedPairOf(
  jobInput: InputMetadata | null,
  candidateInput: InputMetadata | null,
): ReviewInputPair | null {
  if (jobInput === null || candidateInput === null) {
    return null;
  }
  return {
    advertId: jobInput.input_id,
    advertVersion: jobInput.version,
    experienceId: candidateInput.input_id,
    experienceVersion: candidateInput.version,
  };
}

/**
 * Reports whether the run on screen was started with the two snapshots selected now.
 *
 * The durable operation publishes the exact source identifiers and versions it pinned, so that
 * document is the authority whenever it exists, including after a reload the page adopted. The
 * serial chain publishes no such document, so the pair this page dispatched is what is compared
 * against. A re-saved source, another saved source or a superseded selection fails both
 * comparisons, which is what keeps another run's document from opening the results step.
 * @param options The durable summary, the dispatched pair and the current selection.
 * @returns True when the run's own inputs are the two saved snapshots selected now.
 */
function pinnedSelectionMatches(options: {
  readonly summary: AnalysisOperationSummary | null;
  readonly dispatched: ReviewInputPair | null;
  readonly selected: ReviewInputPair | null;
}): boolean {
  const { summary, dispatched, selected } = options;
  if (selected === null) {
    return false;
  }
  if (summary === null) {
    return (
      dispatched !== null &&
      dispatched.advertId === selected.advertId &&
      dispatched.advertVersion === selected.advertVersion &&
      dispatched.experienceId === selected.experienceId &&
      dispatched.experienceVersion === selected.experienceVersion
    );
  }
  // Both snapshots must appear among the pinned inputs at their exact versions; a review pins two.
  const pins = (id: string, version: number): boolean =>
    summary.inputs.some((pin) => pin.source_id === id && pin.version === version);
  return (
    summary.inputs.length === 2 &&
    pins(selected.advertId, selected.advertVersion) &&
    pins(selected.experienceId, selected.experienceVersion)
  );
}

/**
 * Reads where the durable review operation stands, in the flow's own status vocabulary.
 * @param state The review-progress state the page renders.
 * @returns `complete` for a ready operation, the server's own outcome for a decided one, `failed`
 * for a refused request, and null while nothing terminal has been reported.
 */
function durableTerminalStatus(state: ReviewProgressState): ReviewTerminalStatus | null {
  switch (state.kind) {
    case "ready":
      return "complete";
    case "terminal":
      return state.outcome;
    case "failed":
      return "failed";
    case "idle":
    case "starting":
    case "tracking":
    case "unavailable":
      // Nothing terminal is known yet, so the flow stays on the analysis step without a stop word.
      return null;
  }
}

/**
 * Reads the run whose result a durable operation published.
 *
 * `result_run_id` is the identifier the detail route accepts and the same one the progress view
 * reads; the gap stage's own run is the fallback the contract allows when no separate result run is
 * named. The operation's own identifier is never used as a run, because no detail route accepts it.
 * @param state The review-progress state the page renders.
 * @returns The run identifier, or null when the operation names no readable result.
 */
function durableResultRunId(state: ReviewProgressState): string | null {
  if (state.kind !== "ready" && state.kind !== "terminal") {
    return null;
  }
  return state.summary.result_run_id ?? state.summary.steps.gaps?.run_id ?? null;
}

/**
 * Which attempt the estimate this page renders belongs to, as the progress model counts attempts.
 *
 * The model counts attempts so an explicit retry is kept apart from the attempt it replaced. This
 * page renders the one summary its hook holds and offers no attempt counter of its own, and the model
 * parses the estimate from that summary alone, so the deadline below states the operation on screen.
 */
const ESTIMATED_ATTEMPT = 1;

/**
 * Reads the one estimate the review's operation may count down to, from the state it renders.
 *
 * This states only which state of the shared progress model the page's own summary stands for; the
 * model decides the rest. A tracked operation whose last status read succeeded is that model's
 * durable state, so its published instant counts down; one whose read failed is the model's
 * reconnection, which keeps the same instant and pauses it. Every other state — idle, starting, a
 * decided outcome, a read result and an absent route — has nothing left to count down to, so no
 * deadline is passed and the progress view renders no countdown.
 * @param state The review-progress state the page renders.
 * @returns The parsed deadline, or undefined when this state has no estimate to render.
 */
function reviewDeadline(state: ReviewProgressState): AnalysisDeadline | undefined {
  switch (state.kind) {
    case "tracking":
      return state.reconnecting === null
        ? deadlineOf({ kind: "durable", summary: state.summary, attempt: ESTIMATED_ATTEMPT })
        : deadlineOf({
            kind: "reconnecting",
            summary: state.summary,
            failure: {
              code: state.reconnecting.code,
              retryable: state.reconnecting.retryable,
            },
            attempt: ESTIMATED_ATTEMPT,
          });
    case "idle":
    case "starting":
    case "ready":
    case "terminal":
    case "failed":
    case "unavailable":
      return undefined;
  }
}

/**
 * Reports whether one serial stage finished with a partial result.
 * @param run State of that stage.
 * @returns True when the run committed a partial result and therefore cannot supply a gap start.
 */
function isPartialRun(run: RunState): boolean {
  return run.kind === "finished" && run.status.status === "partial";
}

/**
 * Reads where the serial chain stands, from the stage that ended it.
 *
 * The first non-success stage decides, because the chain stops there and never issues the stage that
 * follows it: a failed or needs-input run is named as itself, a partial run is a stop, and only a
 * completed gap run is a complete analysis.
 * @param runs Current state of the three stages.
 * @returns The chain's terminal status, or null while it is idle, starting or polling.
 */
function serialTerminalStatus(runs: RunsState): ReviewTerminalStatus | null {
  if (STAGES.some((stage) => runs[stage].kind === "failed")) {
    return "failed";
  }
  if (STAGES.some((stage) => runs[stage].kind === "needs_input")) {
    return "needs_input";
  }
  if (STAGES.some((stage) => isPartialRun(runs[stage]))) {
    return "partial";
  }
  return runs.gaps.kind === "finished" ? "complete" : null;
}

/**
 * Reads the run a completed serial chain committed its result through.
 * @param runs Current state of the three stages.
 * @returns The gap run's identifier, or null until that run finished.
 */
function serialResultRunId(runs: RunsState): string | null {
  return runs.gaps.kind === "finished" ? runs.gaps.runId : null;
}

/**
 * Maps one generated requirement document onto the requirements panel's view model.
 *
 * Only field names move: the wording, priority, basis, labelled inference note, uncertainty and
 * every span's snapshot, offsets and excerpt are the values the analysis returned, so the panel can
 * never show a requirement as better supported or more required than the record says.
 * @param requirement One requirement the analysis returned.
 * @returns The requirement as the panel renders it.
 */
function reviewableRequirement(
  requirement: components["schemas"]["JobRequirementDocument"],
): ReviewableRequirement {
  return {
    requirementKey: requirement.logical_key,
    text: requirement.text,
    priority: requirement.priority,
    basis: requirement.basis,
    basisNote: requirement.basis_note ?? null,
    uncertainty: requirement.uncertainty ?? null,
    spans: requirement.spans.map((span) => ({
      snapshotId: span.snapshot_id,
      start: span.start,
      end: span.end,
      excerpt: span.excerpt,
    })),
  };
}

/**
 * Maps one generated gap finding onto the mapping view's view model.
 *
 * `requirementText` is deliberately null: the finding names a `requirement:<uuid7>` record and
 * version while the requirements document publishes logical keys, so no join between the two
 * documents exists at this contract. The panel then heads the row with the analysed skill the
 * analysis returned instead of a sentence this page would have had to invent.
 * @param finding One finding the gap analysis returned.
 * @returns The finding as the candidate mapping view renders it.
 */
function mappingEntry(finding: components["schemas"]["GapFindingDocument"]): CandidateMappingEntry {
  return {
    kind: "mapped",
    mapping: {
      requirementKey: finding.requirement.id,
      requirementVersion: finding.requirement.version,
      requirementText: null,
      skillId: finding.skill_id,
      priority: finding.priority,
      depth: finding.depth ?? null,
      classification: finding.classification,
      basis: finding.basis,
      rationale: finding.rationale,
      uncertainty: finding.uncertainty,
      transferScope: finding.transfer_scope ?? null,
      mapping: {
        relationType: finding.mapping.relation_type,
        fromId: finding.mapping.from_id,
        toId: finding.mapping.to_id,
      },
      claimRefs: finding.claim_refs.map((claim) => ({
        claimId: claim.id,
        version: claim.version,
        skillId: claim.skill_id,
      })),
      sourceRefs: finding.source_refs.map((source) => ({
        sourceId: source.id,
        version: source.version,
      })),
      evidenceRefs: finding.evidence_refs,
      spans: finding.spans.map((span) => ({
        snapshotId: span.snapshot_id,
        start: span.start,
        end: span.end,
        excerpt: span.excerpt,
      })),
      recommendation: {
        kind: finding.recommendation.kind,
        text: finding.recommendation.text,
      },
    },
  };
}

/**
 * One mapping the page can offer for a decision, with the record identity it reviews.
 *
 * The mapping view's own model carries no gap identifier, because it renders the analysis rather
 * than a review, so this pairs the entry with the `gap:<uuid7>` record and version the gap start
 * minted and with the claims a correction may cite.
 */
type ReviewableGap = {
  /** The mapping as the candidate mapping view renders it. */
  readonly entry: CandidateMappingEntry;
  /** `gap:<uuid7>` record the finding published, which the review routes address. */
  readonly gapId: string;
  /** Record version the finding published for that gap. */
  readonly gapVersion: number;
  /** Canonical skill the requirement maps to, shown as the decision's subject. */
  readonly skillId: string;
  /** Self-reported claims a correction of this mapping may cite; empty for every other basis. */
  readonly citations: readonly CorrectionCitation[];
};

/**
 * Pairs one finding's view model with the record identity and citations a decision needs.
 *
 * A correction may cite only a self-reported claim about the analysed skill. The gap composer
 * builds a `self_reported` finding from exactly those claims and a documented, transfer or unknown
 * finding from claims the review policy would refuse as a correction, so the claim references are
 * offered for citation on the self-reported basis alone. Every other basis still allows confirm and
 * remove through the form; it simply offers nothing the learner could legitimately cite.
 * @param finding One finding the gap analysis returned.
 * @returns The entry, its record identity and the claims a correction may cite.
 */
function reviewableGap(finding: components["schemas"]["GapFindingDocument"]): ReviewableGap {
  return {
    entry: mappingEntry(finding),
    gapId: finding.gap_id,
    gapVersion: finding.gap_version,
    skillId: finding.skill_id,
    citations:
      finding.basis === "self_reported"
        ? finding.claim_refs.map((claim) => ({ claimId: claim.id, version: claim.version }))
        : [],
  };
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
 * Names one rail step's reopen control.
 *
 * The rail carries steps, not answers, so its control is named after the step it reopens. Reusing the
 * page's own "Change the …" wording would give two controls one accessible name, which makes either
 * of them ambiguous to a screen reader and to speech input.
 * @param step The step the control reopens.
 * @returns The control's accessible name.
 */
function railEditLabel(step: StepRailStep): string {
  return `Reopen the ${step.label} step`;
}

/**
 * The protected review page: the three analyses and their authoritative results.
 *
 * The page reads the account's journey and its saved inputs, starts the job, candidate and gap
 * analyses over identifiers it received, polls each run's persisted status within a fixed bound,
 * and renders the requirements and the committed gap result through the two review panels. It
 * renders no decision surface, because the contract publishes no reviewable gap record for a run
 * this page started; the page says so rather than inventing an identifier.
 * @returns The review page, or the waiting, missing-journey or failure state that precedes it.
 */
export function AnalysisReviewPage(): JSX.Element {
  const { expireSession, session } = useSession();
  const ownerId = session?.owner_id ?? null;
  const csrfToken = session?.csrf_token ?? null;
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const inputsTitleId = `${prefix}-inputs-title`;
  const progressTitleId = `${prefix}-progress-title`;
  const alertTitleId = `${prefix}-alert-title`;
  const decisionsTitleId = `${prefix}-decisions-title`;

  const [runs, setRuns] = useState<RunsState>(IDLE_RUNS);
  const [requirements, setRequirements] = useState<ReadState<RequirementsDocument>>({
    kind: "idle",
  });
  const [gapResult, setGapResult] = useState<ReadState<GapsDocument>>({ kind: "idle" });
  // The saved inputs the learner activated, and the step they last opened. The two identifiers are
  // written by an activation and by nothing else — not by the default newest entry, a re-render, a
  // focus or Back — so the derivation below can only ever advance on a deliberate choice. Neither
  // value reaches storage or the URL, and neither starts an analysis on its own.
  const [chosenJobId, setChosenJobId] = useState<string | null>(null);
  const [chosenCandidateId, setChosenCandidateId] = useState<string | null>(null);
  const [openStepId, setOpenStepId] = useState<ReviewInputStepId>("advert");
  // The two saved input versions this attempt was dispatched with. The serial chain publishes no
  // pinned-input document, so the pair the page's own start body named is what proves a result
  // belongs to the selection on screen; re-choosing an input therefore cannot inherit an earlier
  // run's result.
  const [dispatched, setDispatched] = useState<ReviewInputPair | null>(null);
  // The review side: which mapping is open, the saved review that read returned, and the profile a
  // first correction creates. The identifier is minted once per page session, never stored, and in
  // the version 7 layout the `profile:` grammar binds to time; a read that reports a reviewed
  // profile replaces it with the server's own identity.
  const [profile, setProfile] = useState<{ readonly id: string; readonly version: number | null }>(
    () => ({ id: `profile:${uuid7()}`, version: null }),
  );
  const [selectedGapId, setSelectedGapId] = useState<string | null>(null);
  const [savedReview, setSavedReview] = useState<SavedReviewState>({ kind: "idle" });
  const [decision, setDecision] = useState<ReviewedGap | null>(null);
  const [reviewNotice, setReviewNotice] = useState<FailureInfo | null>(null);

  // Replay keys per request body, and read tickets per result read. All three live in refs: this
  // component's memory, never storage, a cookie or the URL.
  const keys = useRef<Map<string, string>>(new Map());
  const requirementsTicket = useRef(0);
  const gapsTicket = useRef(0);
  const reviewTicket = useRef(0);
  const running = useRef(false);
  const mounted = useRef(true);
  const alertRef = useRef<HTMLDivElement>(null);
  const reviewAlertRef = useRef<HTMLDivElement>(null);

  // The page only writes state while it is mounted. The flag is set again on mount, so the
  // development double-mount a strict rendering performs cannot leave it stuck at false.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const journeysKey = useMemo(() => [...privateQueryKey(ownerId), "journeys"], [ownerId]);
  const listKey = useMemo(() => [...journeysKey, "list"], [journeysKey]);
  const journeys = useQuery({
    queryKey: listKey,
    queryFn: listJourneys,
    enabled: ownerId !== null,
  });
  const journey: JourneySummary | null = journeys.data?.[0] ?? null;
  const journeyId = journey?.journey_id ?? null;

  const inputsKey = useMemo(
    () => [...journeysKey, "detail", journeyId, "inputs"],
    [journeysKey, journeyId],
  );
  const inputs = useQuery({
    queryKey: inputsKey,
    // The identifier is the one the list proved, so a disabled read never invents a journey path.
    queryFn: () =>
      journeyId === null
        ? Promise.resolve<readonly InputMetadata[]>([])
        : listJourneyInputs(journeyId),
    enabled: ownerId !== null && journeyId !== null,
  });

  const readFailure = journeys.error ?? inputs.error;

  // A 401 from either read ends the in-memory session; the route guard then redirects and explains.
  useEffect(() => {
    if (readFailure instanceof ApiError && readFailure.status === 401) {
      expireSession();
    }
  }, [readFailure, expireSession]);

  const savedInputs: readonly InputMetadata[] = inputs.data ?? [];
  const jobInputs = savedInputs.filter((input) => input.kind === JOB_INPUT_KIND);
  const candidateInputs = savedInputs.filter((input) => input.kind === CANDIDATE_INPUT_KIND);

  /**
   * Picks the chosen input of one kind, falling back to the newest saved one.
   * @param candidates Saved inputs of one kind, in the list route's order.
   * @param chosen Identifier the learner selected, or null before a choice was made.
   * @returns The selected input, the newest one, or null when none is saved.
   */
  const chosenInput = (
    candidates: readonly InputMetadata[],
    chosen: string | null,
  ): InputMetadata | null =>
    candidates.find((input) => input.input_id === chosen) ?? candidates.at(-1) ?? null;

  const jobInput = chosenInput(jobInputs, chosenJobId);
  const candidateInput = chosenInput(candidateInputs, chosenCandidateId);

  // The saved-input progression the page renders, derived from the activations alone. The analysis
  // inputs above still fall back to the newest saved entry, so a start body, a replay key and the
  // reattach comparison keep naming the same snapshots they did before this step existed; the steps
  // and the start action, however, follow only what the learner activated.
  const inputSteps = deriveReviewInputSteps({
    savedAdvertIds: jobInputs.map((input) => input.input_id),
    savedExperienceIds: candidateInputs.map((input) => input.input_id),
    activatedAdvertId: chosenJobId,
    activatedExperienceId: chosenCandidateId,
    openStepId,
  });

  /**
   * Records the saved advert the learner activated, which opens the experience step.
   *
   * The identifier is stored as activated, so the derivation may open Experience; the analysis body
   * keeps reading the newest saved entry until both steps commit, so a half-made choice is never sent.
   * An identifier the saved list does not carry opens nothing, because the derivation checks the list
   * before it advances.
   * @param inputId `source:<uuid7>` identifier of the activated saved advert.
   * @returns Nothing; the next render shows the step the derivation allows.
   */
  const activateAdvert = (inputId: string): void => {
    setChosenJobId(inputId);
    setOpenStepId("experience");
  };

  /**
   * Records the saved experience the learner activated, which opens the analysis step.
   *
   * The analysis step states that both saved inputs are chosen and holds the explicit start control;
   * this handler starts nothing itself, so an analysis still runs only when that control is activated.
   * @param inputId `source:<uuid7>` identifier of the activated saved experience text.
   * @returns Nothing; the next render shows the analysis step with its start control.
   */
  const activateExperience = (inputId: string): void => {
    setChosenCandidateId(inputId);
    setOpenStepId("analysis");
  };

  const stopped = stoppedStage(runs);
  const stoppedRun = stopped === null ? null : runs[stopped];
  const failed = stoppedRun !== null && stoppedRun.kind === "failed" ? stoppedRun : null;
  const alertFailure = failed === null ? null : failed.failure;
  const alertStage = failed === null ? null : stopped;

  // A new failure object moves focus to the alert, so a keyboard user reads the reason before
  // returning to the start control. The object identity changes only when a failure is recorded.
  useEffect(() => {
    if (alertFailure !== null) {
      alertRef.current?.focus();
    }
  }, [alertFailure]);

  // A saved review that could not be read is the one failure with no panel of its own, so its
  // alert takes focus the same way.
  useEffect(() => {
    if (savedReview.kind === "failed") {
      reviewAlertRef.current?.focus();
    }
  }, [savedReview]);

  // The mappings a decision can be stated against, with the record identity the gaps read
  // published. Both are derived from the committed document, never rebuilt from the run or the
  // requirement text.
  const reviewableGaps: readonly ReviewableGap[] =
    gapResult.kind === "ready" ? gapResult.document.result.findings.map(reviewableGap) : [];
  const selectedGap = reviewableGaps.find((gap) => gap.gapId === selectedGapId) ?? null;
  const reviewTarget: GapReviewTarget | null =
    selectedGap !== null && savedReview.kind === "ready" && journeyId !== null
      ? {
          journeyId,
          gapId: selectedGap.gapId,
          expectedVersion: savedReview.stored.version,
          profileId: profile.id,
          expectedProfileVersion: profile.version,
        }
      : null;

  /**
   * Records one stage's state, leaving the other two untouched.
   * @param stage Stage the state belongs to.
   * @param next State to render for that stage.
   * @returns Nothing; the new state is rendered on the next pass.
   */
  const setRun = useCallback((stage: StageName, next: RunState): void => {
    setRuns((previous) => ({ ...previous, [stage]: next }));
  }, []);

  /**
   * Returns the replay key one start request owns, minting it on first use.
   *
   * The key is bound to the exact body: a retry of the same request presents the same key and
   * replays the first receipt, while a changed body (another snapshot or another run pair) gets a
   * fresh key and is therefore a different attempt. Keys are kept for the life of the page, so a
   * retry replays a completed stage instead of analysing it twice.
   * @param request Body the start will send.
   * @returns The `Idempotency-Key` this request presents.
   */
  const keyFor = useCallback((request: StartRequest): string => {
    const signature = JSON.stringify([
      request.kind,
      request.source_id ?? null,
      request.job_run_id ?? null,
      request.candidate_run_id ?? null,
    ]);
    const remembered = keys.current.get(signature);
    if (remembered !== undefined) {
      return remembered;
    }
    const minted = crypto.randomUUID();
    keys.current.set(signature, minted);
    return minted;
  }, []);

  /**
   * Reads one job run's requirements and records the panel's state.
   *
   * The run the read was made for is stored with the answer, so a document that arrives after this
   * page moved on is still only ever shown as that run's own result.
   * @param activeJourneyId Journey the list proved.
   * @param runId Run identifier the start receipt named.
   * @returns Nothing; the read result is rendered on the next pass.
   */
  const loadRequirements = useCallback(
    async (activeJourneyId: string, runId: string): Promise<void> => {
      requirementsTicket.current += 1;
      const ticket = requirementsTicket.current;
      setRequirements({ kind: "loading", runId });
      try {
        const document = await readAnalysisRequirements({ journeyId: activeJourneyId, runId });
        if (!mounted.current || ticket !== requirementsTicket.current) {
          return;
        }
        setRequirements({ kind: "ready", document, runId });
      } catch (error: unknown) {
        if (!mounted.current || ticket !== requirementsTicket.current) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          expireSession();
          return;
        }
        setRequirements({
          kind: "failed",
          failure: failureInfo(error, REQUIREMENTS_FAILURE),
          runId,
        });
      }
    },
    [expireSession],
  );

  /**
   * Reads one gap run's committed result and records the panel's state.
   *
   * As with the requirements read, the run is stored beside the document: the analysis step and the
   * results step are decided on whether the document this page holds is the one its own run named.
   * @param activeJourneyId Journey the list proved.
   * @param runId Run identifier the start receipt named.
   * @returns Nothing; the read result is rendered on the next pass.
   */
  const loadGaps = useCallback(
    async (activeJourneyId: string, runId: string): Promise<void> => {
      gapsTicket.current += 1;
      const ticket = gapsTicket.current;
      setGapResult({ kind: "loading", runId });
      try {
        const document = await readAnalysisGaps({ journeyId: activeJourneyId, runId });
        if (!mounted.current || ticket !== gapsTicket.current) {
          return;
        }
        setGapResult({ kind: "ready", document, runId });
      } catch (error: unknown) {
        if (!mounted.current || ticket !== gapsTicket.current) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          expireSession();
          return;
        }
        setGapResult({ kind: "failed", failure: failureInfo(error, GAPS_FAILURE), runId });
      }
    },
    [expireSession],
  );

  /**
   * Reads one published child stage's committed result through the existing detail route.
   *
   * The progress hook calls this when a child step reaches `complete` or `partial` and names the run
   * that committed it, and awaits it for the gap stage before it reports the operation complete, so
   * the page never says a review finished before it holds the mappings it renders. The candidate
   * stage publishes no document this page renders, so it asks for nothing. A failed read is the
   * panel's own state and its own retry, so the read itself reports nothing to the hook.
   * @param stage Which published stage the result belongs to.
   * @param runId Child run the detail route addresses.
   * @returns A promise that settles when the read was attempted.
   */
  const readChildResult = useCallback(
    async (stage: StepStage, runId: string): Promise<void> => {
      if (journeyId === null) {
        return;
      }
      if (stage === "job") {
        await loadRequirements(journeyId, runId);
        return;
      }
      if (stage === "gaps") {
        await loadGaps(journeyId, runId);
      }
    },
    [journeyId, loadGaps, loadRequirements],
  );

  // The one durable operation, when this build serves it. The start action decides the path: this
  // hook's own `unavailable` answer is the only fallback signal, and no accepted operation is ever
  // abandoned for the serial chain.
  const reviewProgress = useReviewProgress({
    journeyId,
    csrfToken,
    jobSourceId: jobInput?.input_id ?? null,
    jobSourceVersion: jobInput?.version ?? null,
    candidateSourceId: candidateInput?.input_id ?? null,
    candidateSourceVersion: candidateInput?.version ?? null,
    enabled: ownerId !== null && csrfToken !== null && journeyId !== null,
    readChildResult,
    onSessionExpired: expireSession,
  });

  const durableMode = reviewProgress.state.kind !== "unavailable";
  const durableSummary = reviewProgress.summary;
  const jobChild = childResultOf(durableSummary?.steps.job);
  const gapsChild = childResultOf(durableSummary?.steps.gaps);
  const serialJobStatus: ChildResult["status"] | null =
    runs.job.kind === "finished"
      ? runs.job.status.status === "partial"
        ? "partial"
        : "complete"
      : null;
  const serialGapsStatus: ChildResult["status"] | null =
    runs.gaps.kind === "finished"
      ? runs.gaps.status.status === "partial"
        ? "partial"
        : "complete"
      : null;
  // The panel the page renders follows the path that produced the result: the published child step
  // of the durable operation, or the terminal status of the serial chain's own run.
  const jobStatus = durableMode ? (jobChild?.status ?? null) : serialJobStatus;
  const gapsStatus = durableMode ? (gapsChild?.status ?? null) : serialGapsStatus;
  const jobResultRunId = durableMode
    ? (jobChild?.runId ?? null)
    : runs.job.kind === "finished"
      ? runs.job.runId
      : null;
  const gapsResultRunId = durableMode
    ? (gapsChild?.runId ?? null)
    : runs.gaps.kind === "finished"
      ? runs.gaps.runId
      : null;

  const durableBusy =
    reviewProgress.state.kind === "starting" || reviewProgress.state.kind === "tracking";
  const serialBusy = STAGES.some((stage) => {
    const run = runs[stage];
    return run.kind === "starting" || run.kind === "polling";
  });
  const durableStarted =
    durableBusy ||
    reviewProgress.state.kind === "ready" ||
    reviewProgress.state.kind === "terminal";
  const serialStarted = STAGES.some((stage) => runs[stage].kind !== "idle");
  const busy = durableBusy || serialBusy;
  const started = durableStarted || serialStarted;

  // The flow the rail walks. The saved-input progression supplies its first three steps and the
  // run's own status and document supply the Results step, so neither the step count nor the
  // mapping from a status to a step is restated here. A stopped or unread run leaves the reader on
  // Analysis, and a document read for another run or another saved selection opens nothing.
  const rail = deriveReviewRail({
    selection: inputSteps,
    result: deriveReviewResult({
      status: durableMode
        ? durableTerminalStatus(reviewProgress.state)
        : serialTerminalStatus(runs),
      runId: durableMode
        ? durableResultRunId(reviewProgress.state)
        : serialResultRunId(runs),
      documentRunId: gapResult.kind === "ready" ? gapResult.runId : null,
      selectionCurrent: pinnedSelectionMatches({
        summary: durableSummary,
        dispatched,
        selected: selectedPairOf(jobInput, candidateInput),
      }),
    }),
  });
  // The rail's own steps, with the one control it carries: reopening a saved input the learner has
  // already committed. The rail renders it for completed steps only, and reopening is bounded by
  // the derivation, so the rail cannot unlock a step whose input was never activated.
  const railSteps: readonly StepRailStep[] = rail.steps.map((step) => ({
    id: step.id,
    label: step.label,
    onEdit:
      step.state === "complete" && step.id === "advert"
        ? () => {
            setOpenStepId("advert");
          }
        : step.state === "complete" && step.id === "experience"
          ? () => {
              setOpenStepId("experience");
            }
          : undefined,
  }));

  /**
   * Adopts the reviewed profile one saved review reported, when it reported one.
   *
   * An analysis no review has decided yet answers with no profile reference, which is why the page
   * keeps the identifier it minted. Once a read names the profile a correction extends, that
   * identity and version are what every later target states.
   * @param stored The saved review the read returned.
   * @returns Nothing; the next render uses the reported profile.
   */
  const adoptProfile = useCallback((stored: StoredReview): void => {
    const reference = stored.profile ?? null;
    if (reference !== null) {
      setProfile({ id: reference.profile_id, version: reference.profile_version });
    }
  }, []);

  /**
   * Reads one mapping's saved review, which is what a resume and a post-commit re-read both use.
   *
   * A failed read before a decision leaves the surface in its failed state with a retry; a failed
   * read after a commit keeps the committed form mounted and reports the failure beside it, because
   * the decision itself did commit and the form's own answer must not be replaced by a read error.
   * @param activeJourneyId Journey the list proved.
   * @param gapId The `gap:<uuid7>` record under review.
   * @param keepReady Whether a previous saved review and its mounted form must stay rendered.
   * @returns Nothing; the read result is rendered on the next pass.
   */
  const loadSavedReview = useCallback(
    async (activeJourneyId: string, gapId: string, keepReady: boolean): Promise<void> => {
      reviewTicket.current += 1;
      const ticket = reviewTicket.current;
      if (!keepReady) {
        setSavedReview({ kind: "loading" });
      }
      try {
        const stored = await readCorrectionVersion({ journeyId: activeJourneyId, gapId });
        if (!mounted.current || ticket !== reviewTicket.current) {
          return;
        }
        adoptProfile(stored);
        setSavedReview({ kind: "ready", stored });
        setReviewNotice(null);
      } catch (error: unknown) {
        if (!mounted.current || ticket !== reviewTicket.current) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          expireSession();
          return;
        }
        const failure = failureInfo(error, REVIEW_READ_FAILURE);
        if (keepReady) {
          setReviewNotice(failure);
        } else {
          setSavedReview({ kind: "failed", failure });
        }
      }
    },
    [adoptProfile, expireSession],
  );

  /**
   * Opens one mapping for a decision by reading its saved review first, or closes it again.
   *
   * Opening a mapping reads and never writes: the form appears at the version and profile
   * reference the read reported, and the learner's own send is the only request that can commit a
   * decision.
   * @param gap The mapping the learner chose.
   * @returns Nothing; the read result is rendered on the next pass.
   */
  const openReview = (gap: ReviewableGap): void => {
    if (selectedGapId === gap.gapId) {
      // The control is the disclosure's toggle, so a second activation closes the form rather than
      // reading the same review again.
      setSelectedGapId(null);
      setSavedReview({ kind: "idle" });
      setDecision(null);
      setReviewNotice(null);
      return;
    }
    if (journeyId === null) {
      return;
    }
    setSelectedGapId(gap.gapId);
    setDecision(null);
    setReviewNotice(null);
    setSavedReview({ kind: "idle" });
    void loadSavedReview(journeyId, gap.gapId, false);
  };

  /**
   * Polls one run's persisted status within the fixed schedule, stopping at a terminal state.
   *
   * A status read that reports `retryable` is retried within the bound, because a dropped read says
   * nothing about the run; any other refusal stops the loop with the failure the page renders. The
   * status document is stored before the loop decides, so the stage row always shows the last
   * authoritative answer even when a later read fails.
   * @param options Journey, stage, run identifier and the ticket that cancels stale work.
   * @returns The terminal status, or null when a failure or cancellation ended the loop.
   */
  const pollRun = async (options: {
    readonly activeJourneyId: string;
    readonly stage: StageName;
    readonly runId: string;
    readonly alive: () => boolean;
  }): Promise<RunStatus | null> => {
    const { activeJourneyId, stage, runId, alive } = options;
    let failure: FailureInfo | null = null;
    for (let index = 0; index < POLL_DELAYS_MS.length; index += 1) {
      const delay = POLL_DELAYS_MS[index] ?? 0;
      if (index > 0) {
        await wait(delay);
        if (!alive()) {
          return null;
        }
      }
      let status: RunStatus;
      try {
        status = await readAnalysisStatus({ journeyId: activeJourneyId, runId });
      } catch (error: unknown) {
        if (!alive()) {
          return null;
        }
        if (error instanceof ApiError && error.status === 401) {
          expireSession();
          return null;
        }
        failure = failureInfo(error, STATUS_FAILURE);
        // A refusal the server marks as final (an unknown run, a rejected document) is not worth
        // another read; a retryable transport failure is retried inside the same bound.
        if (!(error instanceof ApiError && error.retryable)) {
          break;
        }
        continue;
      }
      if (!alive()) {
        return null;
      }
      if (isTerminal(status)) {
        setRun(stage, runStateOf(stage, runId, status));
        return status;
      }
      setRun(stage, { kind: "polling", runId, status, reads: index + 1 });
    }
    if (failure === null) {
      failure = { code: null, message: STATUS_TIMEOUT, retryable: true };
    }
    setRun(stage, { kind: "failed", runId, status: null, failure });
    return null;
  };

  /**
   * Starts one analysis and polls it to its terminal status.
   * @param options Journey, session token, stage, start body and the ticket that cancels stale work.
   * @returns The terminal status, or null when the start or its status read failed.
   */
  const runStage = async (options: {
    readonly activeJourneyId: string;
    readonly token: string;
    readonly stage: StageName;
    readonly request: StartRequest;
    readonly alive: () => boolean;
  }): Promise<RunStatus | null> => {
    const { activeJourneyId, token, stage, request, alive } = options;
    setRun(stage, { kind: "starting" });
    let started: StartDocument;
    try {
      started = await startAnalysis({
        journeyId: activeJourneyId,
        csrfToken: token,
        idempotencyKey: keyFor(request),
        request,
      });
    } catch (error: unknown) {
      if (!alive()) {
        return null;
      }
      if (error instanceof ApiError && error.status === 401) {
        expireSession();
        return null;
      }
      setRun(stage, {
        kind: "failed",
        runId: null,
        status: null,
        failure: failureInfo(error, START_FAILURE),
      });
      return null;
    }
    if (!alive()) {
      return null;
    }
    setRun(stage, { kind: "polling", runId: started.run_id, status: null, reads: 0 });
    return pollRun({ activeJourneyId, stage, runId: started.run_id, alive });
  };

  /**
   * Clears every result the page rendered for a previous attempt.
   *
   * A new activation starts from an empty surface: the committed documents, the open mapping and its
   * saved review all belong to the operation that produced them, and none of them is carried into
   * the next attempt. Nothing here is a write.
   * @returns Nothing; the next render shows the cleared state.
   */
  const clearResults = useCallback((): void => {
    setRequirements({ kind: "idle" });
    setGapResult({ kind: "idle" });
    setSelectedGapId(null);
    setSavedReview({ kind: "idle" });
    setDecision(null);
    setReviewNotice(null);
  }, []);

  /**
   * Runs the existing chain: job, then candidate, then the gap analysis over two completed runs.
   *
   * This is the path a build without the additive operation route keeps, unchanged: the same three
   * starts, the same bounded status reads, the same detail reads and the same messages. The gap start
   * is issued only when both earlier statuses reported a completed result, so the run identifiers it
   * carries are the ones the start receipts named; a partial run still has a readable requirements
   * document, but the chain does not issue a gap start against it.
   * @returns Nothing; every state is rendered as it is recorded.
   */
  const runChain = async (): Promise<void> => {
    if (
      journeyId === null ||
      csrfToken === null ||
      jobInput === null ||
      candidateInput === null ||
      running.current
    ) {
      return;
    }
    // One chain at a time. A second activation while the first is in flight is ignored, so a
    // double click and a re-render cannot issue a duplicate start.
    running.current = true;
    const activeJourneyId = journeyId;
    const token = csrfToken;
    const alive = (): boolean => mounted.current;
    setRuns(IDLE_RUNS);
    clearResults();
    try {
      const job = await runStage({
        activeJourneyId,
        token,
        stage: "job",
        request: { schema_version: 1, kind: "job", source_id: jobInput.input_id },
        alive,
      });
      if (job === null) {
        return;
      }
      if (isResultReadable(job)) {
        void loadRequirements(activeJourneyId, job.run_id);
      }
      if (!isGapReady(job)) {
        return;
      }
      const candidate = await runStage({
        activeJourneyId,
        token,
        stage: "candidate",
        request: { schema_version: 1, kind: "candidate", source_id: candidateInput.input_id },
        alive,
      });
      if (candidate === null || !isGapReady(candidate)) {
        return;
      }
      const gaps = await runStage({
        activeJourneyId,
        token,
        stage: "gaps",
        request: {
          schema_version: 1,
          kind: "gaps",
          job_run_id: job.run_id,
          candidate_run_id: candidate.run_id,
        },
        alive,
      });
      if (gaps === null) {
        return;
      }
      if (isResultReadable(gaps)) {
        void loadGaps(activeJourneyId, gaps.run_id);
      }
    } finally {
      running.current = false;
    }
  };

  /**
   * Starts the review the learner asked for, through the one durable operation when it is served.
   *
   * The additive route is the default path: one operation runs the advert, the experience and then
   * the gap analysis, and the page renders the stages the server publishes. A `404` or `405` from
   * that start is the one fallback signal — this build does not serve the route — so the same
   * activation runs the existing bounded chain unchanged and every later action takes that path
   * directly. A refused start reports its own typed failure and starts nothing else, and an accepted
   * operation is never abandoned for the chain.
   * @returns Nothing; every state is rendered as it is recorded.
   */
  const startReview = async (): Promise<void> => {
    if (journeyId === null || csrfToken === null || jobInput === null || candidateInput === null) {
      return;
    }
    // Nothing starts until both activated inputs are saved sources the journey still lists. A stale
    // or restored value therefore cannot become a request, even from a retry control.
    if (!inputSteps.experienceCommitted) {
      return;
    }
    // Record the exact snapshots this attempt reads, so the flow can tell this run's result from one
    // a later selection or a re-saved source would have to be shown with.
    setDispatched({
      advertId: jobInput.input_id,
      advertVersion: jobInput.version,
      experienceId: candidateInput.input_id,
      experienceVersion: candidateInput.version,
    });
    clearResults();
    if (durableMode) {
      const outcome = await reviewProgress.start();
      if (outcome !== "unavailable") {
        return;
      }
    }
    await runChain();
  };

  /**
   * Renders the alert for a failed stage, with its typed code and one safe retry.
   * @returns The focused alert, or null when no stage failed.
   */
  const failureAlert = (): JSX.Element | null => {
    if (alertFailure === null || alertStage === null) {
      return null;
    }
    return (
      <div
        aria-labelledby={alertTitleId}
        className={fieldStyles.resultRejected}
        ref={alertRef}
        role="alert"
        tabIndex={-1}
      >
        <h2 className={fieldStyles.resultTitle} id={alertTitleId}>
          The {STAGE_SUBJECTS[alertStage]} analysis could not continue
        </h2>
        <p className={fieldStyles.resultText}>{alertFailure.message}</p>
        {alertFailure.code === null ? (
          <p className={fieldStyles.resultText}>
            The request reported no error code, which means it probably never reached the server.
          </p>
        ) : (
          <p className={fieldStyles.resultText}>
            Reported error code: <code>{alertFailure.code}</code>
          </p>
        )}
        <p className={fieldStyles.hint}>
          {alertFailure.retryable
            ? "The server said another attempt may succeed."
            : "The server said another attempt is unlikely to succeed until the cause is fixed."}
        </p>
        <div className={fieldStyles.actions}>
          <button
            className={fieldStyles.button}
            onClick={() => {
              void startReview();
            }}
            type="button"
          >
            Try again
          </button>
        </div>
      </div>
    );
  };

  /**
   * Renders the notice for a run that stopped before it finished.
   *
   * It is a polite status rather than an alert: needing input is a state, not a defect. It states
   * whether the run can resume, because that is what decides whether the retry can continue the
   * pinned work or must start again.
   * @returns The notice with its retry action, or null when no run needs input.
   */
  const needsInputNotice = (): JSX.Element | null => {
    if (stoppedRun === null || stoppedRun.kind !== "needs_input" || stopped === null) {
      return null;
    }
    const status = stoppedRun.status;
    const stage = optionalString(status.stage);
    return (
      <div className={fieldStyles.status}>
        <p className={fieldStyles.resultTitle}>
          The {STAGE_SUBJECTS[stopped]} analysis needs input
        </p>
        <p>
          It stopped at{" "}
          {stage === null
            ? "its pinned inputs, before a checkpoint was written"
            : CHECKPOINT_LABELS[stage] ?? stage}
          .{" "}
          {status.resumable
            ? "Its pinned inputs can be resumed."
            : "It cannot resume from its pins, so starting again is the only way forward."}
        </p>
        <div className={fieldStyles.actions}>
          <button
            className={fieldStyles.button}
            onClick={() => {
              void startReview();
            }}
            type="button"
          >
            Try again
          </button>
        </div>
      </div>
    );
  };

  /**
   * Renders the durable operation's progress: one labelled, indeterminate region.
   *
   * The shared view owns the region once a summary exists. It names the current stage in words,
   * lists every stage this page expects in the fixed order — including a stage the server has not
   * published yet, which reads as an explicit unknown — and carries the one polite live region. Before
   * the first summary the page says what it is doing in a status sentence of its own, so the learner
   * never sees an empty region or a stage that looks finished before the server says so.
   * @returns The heading and the labelled progress region for the durable path.
   */
  const durableProgress = (): JSX.Element => (
    <>
      <h2 className={fieldStyles.summaryTitle} id={progressTitleId}>
        Analysis progress
      </h2>
      {durableSummary === null ? (
        <section aria-label="Analysis progress">
          <p className={fieldStyles.status} role="status">
            {durablePendingSentence(reviewProgress.state)}
          </p>
        </section>
      ) : (
        <AnalysisProgress
          deadline={reviewDeadline(reviewProgress.state)}
          onRetry={reviewProgress.retry}
          retrying={reviewProgress.retrying}
          runningHint={REVIEW_RUNNING_HINT}
          stages={STEP_STAGES}
          summary={durableSummary}
        />
      )}
    </>
  );

  /**
   * Renders what the durable operation reported beyond its progress region.
   *
   * A decided operation shows the server's closed code and this page's sentence for that outcome; the
   * explicit retry stays in the progress region beside the step it would continue, so this notice
   * neither duplicates it nor moves focus away from it. A refused explicit retry and a failed read
   * are reported as their own role, and neither changes the state it is shown beside.
   * @returns The notice, or null when the operation has nothing more to say.
   */
  const durableNotice = (): JSX.Element | null => {
    if (!durableMode) {
      return null;
    }
    const state = reviewProgress.state;
    const failure = state.kind === "terminal" || state.kind === "failed" ? state.failure : null;
    const reconnecting = state.kind === "tracking" ? state.reconnecting : null;
    const refused = reviewProgress.notice;
    if (failure !== null) {
      const advice =
        state.kind === "terminal"
          ? failure.retryable
            ? "The server said a new attempt may continue this review; the control in the progress " +
              "region above asks for one."
            : "The server did not offer a retry for this outcome, so this page sends nothing else."
          : "The chosen snapshots are still selected, and the start control sends the same request " +
            "under the same replay key.";
      return (
        <div className={fieldStyles.resultRejected} role="alert">
          <p className={fieldStyles.resultTitle}>
            {state.kind === "failed"
              ? "The review could not be started"
              : "The review did not finish"}
          </p>
          <p className={fieldStyles.resultText}>{failure.message}</p>
          {failure.code === null ? (
            <p className={fieldStyles.resultText}>
              The request reported no error code, which means it probably never reached the server.
            </p>
          ) : (
            <p className={fieldStyles.resultText}>
              Reported error code: <code>{failure.code}</code>
            </p>
          )}
          <p className={fieldStyles.hint}>{advice}</p>
          {state.kind === "failed" ? (
            <div className={fieldStyles.actions}>
              <button
                className={fieldStyles.button}
                onClick={() => {
                  void startReview();
                }}
                type="button"
              >
                Try again
              </button>
            </div>
          ) : null}
        </div>
      );
    }
    if (reconnecting !== null) {
      return (
        <div className={fieldStyles.status} role="status">
          <p className={fieldStyles.resultTitle}>Progress could not be read</p>
          <p>{reconnecting.message}</p>
          {reconnecting.code === null ? null : (
            <p className={fieldStyles.hint}>
              Reported error code: <code>{reconnecting.code}</code>
            </p>
          )}
        </div>
      );
    }
    if (refused !== null) {
      return (
        <div className={fieldStyles.resultRejected} role="alert">
          <p className={fieldStyles.resultTitle}>The retry was refused</p>
          <p className={fieldStyles.resultText}>{refused.message}</p>
          {refused.code === null ? null : (
            <p className={fieldStyles.resultText}>
              Reported error code: <code>{refused.code}</code>
            </p>
          )}
        </div>
      );
    }
    return null;
  };

  /**
   * Renders the decision surface for the selected mapping.
   *
   * The surface follows the saved review, not the form's own memory: opening a mapping shows the
   * reading state, a refused read shows the typed code and a retry, and the form is mounted with
   * the versions that read returned. After a commit the page re-reads the saved review, and the
   * versions that read reports are what the remounted form is stated against; a failed re-read
   * leaves the committed form in place and reports the failure beside it.
   * @returns The reading, failure or form state, or null when no mapping is selected.
   */
  const reviewSurface = (): JSX.Element | null => {
    if (selectedGap === null) {
      return null;
    }
    if (savedReview.kind === "idle" || savedReview.kind === "loading") {
      return <LoadingState label="Reading the saved review" />;
    }
    if (savedReview.kind === "failed") {
      return (
        <div
          className={fieldStyles.resultRejected}
          ref={reviewAlertRef}
          role="alert"
          tabIndex={-1}
        >
          <h3 className={fieldStyles.resultTitle}>The saved review could not be read</h3>
          <p className={fieldStyles.resultText}>{savedReview.failure.message}</p>
          {savedReview.failure.code === null ? null : (
            <p className={fieldStyles.resultText}>
              Reported error code: <code>{savedReview.failure.code}</code>
            </p>
          )}
          <div className={fieldStyles.actions}>
            <button
              className={fieldStyles.button}
              onClick={() => {
                if (journeyId !== null) {
                  void loadSavedReview(journeyId, selectedGap.gapId, false);
                }
              }}
              type="button"
            >
              Try again
            </button>
          </div>
        </div>
      );
    }
    if (reviewTarget === null || csrfToken === null) {
      return null;
    }
    const stored = savedReview.stored;
    return (
      <>
        {decision === null ? null : (
          <div className={fieldStyles.status} role="status">
            <p className={fieldStyles.resultTitle}>Your decision was saved</p>
            <p>
              {decision.replayed
                ? "The answer replayed the first attempt's receipt, so nothing was written twice. "
                : ""}
              Saved decision: {DECISION_LABELS[decision.intent]}. Committed analysis version{" "}
              {decision.analysis_version}, profile version {decision.profile_version}. The next
              decision is stated against the saved review this page reads back, not against the
              version just sent.
            </p>
          </div>
        )}
        {reviewNotice === null ? null : (
          <div className={fieldStyles.resultRejected} role="alert">
            <p className={fieldStyles.resultTitle}>
              Your decision was saved, but the saved review could not be re-read
            </p>
            <p className={fieldStyles.resultText}>{reviewNotice.message}</p>
            {reviewNotice.code === null ? null : (
              <p className={fieldStyles.resultText}>
                Reported error code: <code>{reviewNotice.code}</code>
              </p>
            )}
            <div className={fieldStyles.actions}>
              <button
                className={fieldStyles.button}
                onClick={() => {
                  if (journeyId !== null) {
                    void loadSavedReview(journeyId, selectedGap.gapId, true);
                  }
                }}
                type="button"
              >
                Try again
              </button>
            </div>
          </div>
        )}
        <CorrectionForm
          key={
            `${String(stored.version)}:` +
            `${profile.version === null ? "no-profile" : String(profile.version)}`
          }
          citations={selectedGap.citations}
          csrfToken={csrfToken}
          onCommitted={(result) => {
            setDecision(result);
            setReviewNotice(null);
            if (journeyId !== null) {
              void loadSavedReview(journeyId, selectedGap.gapId, true);
            }
          }}
          subject={{ requirementText: null, skillId: selectedGap.skillId }}
          target={reviewTarget}
        />
      </>
    );
  };

  /**
   * Renders one group of saved inputs as a labelled radio group with an explicit commit per option.
   *
   * Each option is a real radio with its own label, which is what a pointer and a touch already
   * activate, and each carries its own visible commit control. The commit control exists because the
   * saved input the page defaults to is already selected: a checked radio in a one-option group
   * reports no `click`, `change` or `input` event for Space, Enter or an arrow key, so without it a
   * keyboard learner would have no control that commits the choice the page is showing. The control
   * is a native `button`, so Enter and Space activate it in every browser, and a re-activated option
   * commits again rather than being ignored.
   * @param props Group key, legend, the empty-state noun, entries, the chosen one, the step the panel
   * belongs to and the setter.
   * @returns The fieldset of choices, or the explanation that none is saved.
   */
  const inputChoice = (props: {
    readonly step: ReviewInputChoiceStepId;
    readonly group: string;
    readonly legend: string;
    readonly noun: string;
    readonly entries: readonly InputMetadata[];
    readonly chosen: InputMetadata | null;
    readonly onChoose: (inputId: string) => void;
  }): JSX.Element => (
    <fieldset className={fieldStyles.group}>
      <legend className={fieldStyles.legend}>{props.legend}</legend>
      {props.entries.length === 0 ? (
        <p className={fieldStyles.hint}>No saved {props.noun} is available for this journey.</p>
      ) : (
        <ul>
          {props.entries.map((input) => (
            <li key={input.input_id}>
              <input
                checked={props.chosen?.input_id === input.input_id}
                disabled={busy}
                id={`${prefix}-${props.group}-${input.input_id}`}
                name={`${prefix}-${props.group}`}
                // Both handlers are the same activation. `onChange` is what a radio group reports for
                // a new selection, including arrow-key traversal; `onClick` is what a pointer, Space or
                // Enter sends, and it is the only one of the two a browser fires when the option that
                // is already checked is activated again after the learner reopened the step.
                onChange={() => props.onChoose(input.input_id)}
                onClick={() => props.onChoose(input.input_id)}
                // A checked radio whose checkedness does not change reports no activation event at
                // all, which is every option in a one-option group. The commit key is read here so
                // Space and Enter on the option the page is already showing commit it; an unchecked
                // option is left to the browser, so one key press still commits exactly once.
                onKeyDown={(event) => {
                  if (!event.currentTarget.checked) {
                    return;
                  }
                  if (event.key !== " " && event.key !== "Enter") {
                    return;
                  }
                  event.preventDefault();
                  props.onChoose(input.input_id);
                }}
                type="radio"
              />
              <label htmlFor={`${prefix}-${props.group}-${input.input_id}`}>
                {input.title} (version {input.version}, saved {input.created_at})
              </label>
              <button
                aria-label={reviewInputCommitName(props.step, input.title)}
                className={fieldStyles.secondaryButton}
                disabled={busy}
                onClick={() => props.onChoose(input.input_id)}
                type="button"
              >
                {REVIEW_INPUT_COMMIT_LABELS[props.step]}
              </button>
            </li>
          ))}
        </ul>
      )}
    </fieldset>
  );

  /**
   * Renders one committed saved input as a summary with the control that reopens its step.
   *
   * The summary states the title, version and save time the saved-input list published, so the learner
   * can see which snapshot an analysis would read without opening the step again. Reopening the step
   * keeps that choice selected, so the action that follows the step is available again rather than
   * reset.
   * @param props Step label, the chosen input and the reopening control's own wording.
   * @returns The summary row for one committed step.
   */
  const chosenInputSummary = (props: {
    readonly label: string;
    readonly input: InputMetadata;
    readonly changeLabel: string;
    readonly onReopen: () => void;
  }): JSX.Element => (
    <div className={fieldStyles.group}>
      <p>
        {props.label}: {props.input.title} (version {props.input.version}, saved{" "}
        {props.input.created_at})
      </p>
      <p>
        <button
          className={fieldStyles.secondaryButton}
          disabled={busy}
          onClick={props.onReopen}
          type="button"
        >
          {props.changeLabel}
        </button>
      </p>
    </div>
  );

  /**
   * Renders the failure panel for a failed read of the journey or its saved inputs.
   * @param title Heading naming what could not be read.
   * @param retry Repeats the read that failed.
   * @returns The alert with its retry action.
   */
  const readFailurePanel = (title: string, retry: () => void): JSX.Element => (
    <div className={fieldStyles.resultRejected} role="alert">
      <p className={fieldStyles.resultTitle}>{title}</p>
      <p className={fieldStyles.resultText}>
        Nothing has been changed. Try again; if it keeps failing, the service is unavailable.
      </p>
      <div className={fieldStyles.actions}>
        <button className={fieldStyles.button} onClick={retry} type="button">
          Try again
        </button>
      </div>
    </div>
  );

  /**
   * Renders the state for a journey the server no longer lists for this session.
   * @returns The alert with the way back to the journey page.
   */
  const missingJourneyPanel = (): JSX.Element => (
    <div className={fieldStyles.resultRejected} role="alert">
      <p className={fieldStyles.resultTitle}>The journey is no longer available</p>
      <p className={fieldStyles.resultText}>
        This page analyses the one journey your account holds, and the server no longer reports that
        journey for this session. Nothing was changed here.
      </p>
      <p>
        <Link className={shellStyles.textLink} to="/app/journey">
          Open your journey
        </Link>
      </p>
    </div>
  );

  /**
   * Renders the state for a journey that has no saved input of one kind yet.
   * @returns The explanation with the way back to the intake page.
   */
  const missingInputsPanel = (): JSX.Element => (
    <div className={fieldStyles.resultRejected}>
      <p className={fieldStyles.resultTitle}>Save a job advert and your experience first</p>
      <p className={fieldStyles.resultText}>
        The review reads saved inputs only, and this journey is missing{" "}
        {jobInput === null ? "a job advert" : "experience text"}. Nothing is analysed until both are
        saved.
      </p>
      <p>
        <Link className={shellStyles.textLink} to="/app/journey/inputs">
          Add your job and experience
        </Link>
      </p>
    </div>
  );

  const journeyMissing = journeyId !== null && isNotFoundError(inputs.error);

  const body = ((): JSX.Element => {
    if (journeys.status === "pending") {
      return <LoadingState label="Loading your journey" />;
    }
    if (journeys.status === "error") {
      return readFailurePanel("Your journey could not be loaded", () => {
        void journeys.refetch();
      });
    }
    if (journeyMissing) {
      return missingJourneyPanel();
    }
    if (journey === null) {
      return (
        <div className={fieldStyles.resultRejected}>
          <p className={fieldStyles.resultTitle}>Save a journey first</p>
          <p className={fieldStyles.resultText}>
            An analysis belongs to the one journey your account holds, and this account has none
            yet.
          </p>
          <p>
            <Link className={shellStyles.textLink} to="/app/journey">
              Set up your journey
            </Link>
          </p>
        </div>
      );
    }
    if (inputs.status === "pending") {
      return <LoadingState label="Loading your saved inputs" />;
    }
    if (inputs.status === "error") {
      return readFailurePanel("Your saved inputs could not be loaded", () => {
        void inputs.refetch();
      });
    }
    if (jobInput === null || candidateInput === null) {
      return missingInputsPanel();
    }
    return (
      <>
        {failureAlert()}
        {needsInputNotice()}
        <StepRail
          activeStepId={rail.active}
          completedStepIds={rail.steps
            .filter((step) => step.state === "complete")
            .map((step) => step.id)}
          editActionLabel={railEditLabel}
          label="Analysis review steps"
          steps={railSteps}
        />
        <section aria-labelledby={inputsTitleId}>
          <h2 className={fieldStyles.summaryTitle} id={inputsTitleId}>
            Inputs for this analysis
          </h2>
          <p className={fieldStyles.lede}>
            The analysis reads saved inputs only and never the text on this page. Choose the saved
            job advert first, then the saved experience text it should read; each saved input has
            its own <em>Use this…</em> control, which commits that choice even when it is the one
            already selected. Both choices stay selected if an analysis needs to be tried again,
            and nothing is analysed until you activate the start control.
          </p>
          <p className={fieldStyles.status} role="status">
            {reviewFlowStepSentence(rail)}
          </p>
          {inputSteps.current === "advert"
            ? inputChoice({
                step: "advert",
                group: "job",
                legend: "Job advert",
                noun: "job advert",
                entries: jobInputs,
                chosen: jobInput,
                onChoose: activateAdvert,
              })
            : chosenInputSummary({
                label: "Job advert",
                input: jobInput,
                changeLabel: "Change the job advert",
                onReopen: () => {
                  setOpenStepId("advert");
                },
              })}
          {inputSteps.advertCommitted
            ? inputSteps.current === "experience"
              ? inputChoice({
                  step: "experience",
                  group: "candidate",
                  legend: "Experience",
                  noun: "experience text",
                  entries: candidateInputs,
                  chosen: candidateInput,
                  onChoose: activateExperience,
                })
              : chosenInputSummary({
                  label: "Experience",
                  input: candidateInput,
                  changeLabel: "Change the experience",
                  onReopen: () => {
                    setOpenStepId("experience");
                  },
                })
            : null}
          {rail.active === "analysis" ? (
            <>
              <p>
                <button
                  className={fieldStyles.button}
                  disabled={busy || started}
                  onClick={() => {
                    void startReview();
                  }}
                  type="button"
                >
                  {busy ? "Analysing" : started ? "Analyses started" : "Start the analyses"}
                </button>
              </p>
              <p className={fieldStyles.hint}>
                {started
                  ? durableMode
                    ? "The review operation was started with these snapshots. A stage that stops short " +
                      "offers its own retry, and a refused retry changes nothing, so a completed stage is " +
                      "never analysed twice."
                    : "The analyses were started with these inputs. A run that stops short offers a " +
                      "retry that keeps its recorded replay key, so a completed stage is not analysed " +
                      "twice."
                  : durableMode
                    ? "One review operation analyses the advert and your experience, then the gap " +
                      "analysis over the two committed results. It keeps running if you close the page, " +
                      "and reopening this page reads the same operation."
                    : "The job advert analysis runs first, then your experience, then the gap " +
                      "analysis over the two completed runs."}
              </p>
            </>
          ) : null}
        </section>
        {durableMode ? (
          durableProgress()
        ) : (
          <section aria-labelledby={progressTitleId}>
            <h2 className={fieldStyles.summaryTitle} id={progressTitleId}>
              Analysis progress
            </h2>
            <p className={fieldStyles.status} role="status">
              {progressSentence(runs)}
            </p>
            <ol>
              {STAGES.map((stage, index) => (
                <li key={stage}>
                  <h3>
                    {index + 1}. {STAGE_LABELS[stage]}
                  </h3>
                  <p className={fieldStyles.hint}>{STAGE_QUESTIONS[stage]}</p>
                  <StageDetail run={runs[stage]} />
                </li>
              ))}
            </ol>
          </section>
        )}
        {durableNotice()}
        {jobStatus !== null ? (
          <RequirementsPanel
            state={
              requirements.kind === "ready"
                ? {
                    kind: "ready",
                    analysisStatus: jobStatus,
                    requirements: requirements.document.result.requirements.map(
                      reviewableRequirement,
                    ),
                  }
                : requirements.kind === "failed"
                  ? {
                      kind: "failed",
                      message: requirements.failure.message,
                      code: requirements.failure.code,
                      onRetry: () => {
                        if (journeyId !== null && jobResultRunId !== null) {
                          void loadRequirements(journeyId, jobResultRunId);
                        }
                      },
                    }
                  : { kind: "loading", label: "Reading the requirements of this analysis" }
            }
          />
        ) : null}
        {gapsStatus !== null ? (
          <GapMappings
            state={
              gapResult.kind === "ready"
                ? {
                    kind: "ready",
                    analysisStatus: gapsStatus,
                    entries: gapResult.document.result.findings.map(mappingEntry),
                  }
                : gapResult.kind === "failed"
                  ? {
                      kind: "failed",
                      message: gapResult.failure.message,
                      code: gapResult.failure.code,
                      onRetry: () => {
                        if (journeyId !== null && gapsResultRunId !== null) {
                          void loadGaps(journeyId, gapsResultRunId);
                        }
                      },
                    }
                  : { kind: "loading", label: "Reading the committed gap analysis" }
            }
          />
        ) : null}
        {gapsStatus !== null && gapResult.kind === "ready" && reviewableGaps.length > 0 ? (
          <section aria-labelledby={decisionsTitleId}>
            <h2 className={fieldStyles.summaryTitle} id={decisionsTitleId}>
              Review decisions
            </h2>
            <p className={fieldStyles.lede}>
              Each mapping below is the gap record the analysis published. Choosing one reads its
              saved review and shows the decision form; nothing is sent until you activate that
              form's send control, and a mapping you do not open is not changed.
            </p>
            <ul>
              {reviewableGaps.map((gap) => (
                <li key={gap.gapId}>
                  <h3>{gap.skillId}</h3>
                  <p className={fieldStyles.hint}>
                    Gap record <code>{gap.gapId}</code> at analysis version {gap.gapVersion}.
                  </p>
                  <p>
                    <button
                      aria-expanded={selectedGapId === gap.gapId}
                      // The name starts with the visible label so a speech-input user can say what
                      // the control shows; the skill keeps two mappings distinguishable by name.
                      aria-label={
                        selectedGapId === gap.gapId
                          ? `Close this mapping for ${gap.skillId}`
                          : `Review this mapping for ${gap.skillId}`
                      }
                      className={fieldStyles.secondaryButton}
                      onClick={() => openReview(gap)}
                      type="button"
                    >
                      {selectedGapId === gap.gapId ? "Close this mapping" : "Review this mapping"}
                    </button>
                  </p>
                </li>
              ))}
            </ul>
            {reviewSurface()}
          </section>
        ) : null}
      </>
    );
  })();

  return (
    <section className={fieldStyles.section} aria-labelledby={titleId}>
      <h1 className={fieldStyles.title} id={titleId}>
        Review the analysis
      </h1>
      <p className={fieldStyles.lede}>
        This page asks what the job advert requires, what your experience states and how far that
        experience covers each requirement. It reports exactly what the analysis recorded: no
        priority, basis, classification or quote is added or re-derived here, and the review never
        states a proficiency or a hiring expectation.
      </p>
      {body}
    </section>
  );
}
