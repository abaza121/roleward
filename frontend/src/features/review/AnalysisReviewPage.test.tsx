import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { components, operations } from "../../api/generated";
import type { InputMetadata } from "../../api/i1Inputs";
import type {
  AnalysisOperationSummary,
  AnalysisStep,
  OperationState,
  StepPhase,
  StepStage,
  StepState,
} from "../analysis/analysisProgress";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  journeySummary,
  metaResponse,
  SESSION_VIEW,
  sessionResponse,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";
import {
  deriveReviewInputSteps,
  deriveReviewRail,
  deriveReviewResult,
  reviewFlowStepSentence,
  reviewInputStepSentence,
} from "./reviewInputSteps";

/**
 * Page tests for the review step, mounted on the real route table.
 *
 * Every value is synthetic: the identifiers are invented, the requirement sentence and the claim
 * text describe an invented practice project, and the hashes are repeated digits rather than
 * digests of anything. The stubs answer the analysis routes in the envelope shapes the contract
 * publishes and keep the state a real server would keep, so an assertion is about the page's
 * behaviour rather than a hand-built document.
 *
 * The claims these tests make are the card's acceptance criteria: a journey identifier from the
 * account's own list (never the address), three starts in dependency order with the session token
 * and one replay key per request, a bounded status poll that stops at the published states, the
 * authoritative requirements and gap reads behind the two panels, a retry that keeps the chosen
 * inputs and replays a recorded key, and a failure that is announced and focused.
 */

/** Path of the one journey the session sees, as the client builds it. */
const JOURNEY_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`;

/** Path of the journey's analysis collection. */
const ANALYSES_PATH = `${JOURNEY_PATH}/analyses`;

/** Path of the journey's additive analysis-operation collection. */
const OPERATIONS_PATH = `${JOURNEY_PATH}/analysis-operations`;

/** The latest-by-kind read the page makes on mount, which is how a reload reattaches. */
const LATEST_REVIEW_PATH = `${OPERATIONS_PATH}?kind=review`;

/** Identifier of the durable review operation this suite scripts. */
const OPERATION_RUN_ID = "run:0190f3a0-c000-7000-8000-abcdefabcdef";

/** The durable operation's status path. */
const OPERATION_STATUS_PATH = `${OPERATIONS_PATH}/${encodeURIComponent(OPERATION_RUN_ID)}`;

/** The durable operation's explicit retry path. */
const OPERATION_RETRY_PATH = `${OPERATION_STATUS_PATH}/retry`;

/** Saved job advert the page analyses. */
const JOB_INPUT_ID = "source:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Saved experience text the page analyses. */
const CANDIDATE_INPUT_ID = "source:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Older saved job advert, so a test can prove which saved snapshot an activation names. */
const OLDER_JOB_INPUT_ID = "source:0190f3a0-1100-7000-8000-abcdefabcdef";

/** Run identifier the job start receipt names. */
const JOB_RUN_ID = "run:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Run identifier the candidate start receipt names. */
const CANDIDATE_RUN_ID = "run:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Run identifier the gap start receipt names. */
const GAPS_RUN_ID = "run:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Requirement record the gap finding pins. */
const REQUIREMENT_ID = "requirement:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Scoped claim the gap finding cites. */
const CLAIM_ID = "claim:0190f3a0-7000-7000-8000-abcdefabcdef";

/** Canonical skill the synthetic requirement maps to. */
const SKILL_ID = "skill:csharp";

/** A second canonical skill, covered by the learner's own claim rather than a stored source. */
const SELF_SKILL_ID = "skill:distributed-systems";

/** Gap record the documented finding published. */
const DOCUMENTED_GAP_ID = "gap:0190f3a0-8000-7000-8000-abcdefabcdef";

/** Gap record the self-reported finding published. */
const SELF_GAP_ID = "gap:0190f3a0-9000-7000-8000-abcdefabcdef";

/** Scoped self-reported claim the correction may cite. */
const SELF_CLAIM_ID = "claim:0190f3a0-a000-7000-8000-abcdefabcdef";

/** Profile a previous review of the documented finding already created. */
const REVIEWED_PROFILE_ID = "profile:0190f3a0-b000-7000-8000-abcdefabcdef";

/** UUID shape a replay key must have; the server accepts any URL-safe identifier of that length. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/**
 * The contract's `profile:<uuid7>` grammar, exactly as the backend publishes it.
 *
 * The version nibble `7` and the `0b10` variant digits are part of the pattern, so a version 4
 * identifier, which `crypto.randomUUID()` returns, does not match it.
 */
const PROFILE_ID_PATTERN =
  /^profile:[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/** One persisted run status, as the status route publishes it. */
type RunStatus =
  operations["readJourneyAnalysisStatus"]["responses"][200]["content"]["application/json"]["result"];

/** One parsed request body, typed as the object the assertions read. */
type JsonBody = Record<string, unknown>;

/**
 * Builds the path of one run's persisted status.
 * @param runId Run identifier the start receipt named.
 * @returns The concrete path a status read is sent to.
 */
function statusPathOf(runId: string): string {
  return `${ANALYSES_PATH}/${encodeURIComponent(runId)}/status`;
}

/**
 * Builds the path of one run's committed requirements.
 * @param runId Run identifier the start receipt named.
 * @returns The concrete path a requirements read is sent to.
 */
function requirementsPathOf(runId: string): string {
  return `${ANALYSES_PATH}/${encodeURIComponent(runId)}/requirements`;
}

/**
 * Builds the path of one run's committed gap analysis.
 * @param runId Run identifier the start receipt named.
 * @returns The concrete path a gaps read is sent to.
 */
function gapsPathOf(runId: string): string {
  return `${ANALYSES_PATH}/${encodeURIComponent(runId)}/gaps`;
}

/**
 * Builds one published child step, exactly as the additive summary carries it.
 * @param state Closed state the server published for the stage.
 * @param phase Recorded execution phase, or null when none was recorded.
 * @param runId Child run that carries the stage, or null when it has no attempt.
 * @returns The step entry.
 */
function reviewStep(state: StepState, phase: StepPhase | null, runId: string | null): AnalysisStep {
  return { schema_version: 1, state, phase, run_id: runId };
}

/** Members a durable review summary may replace in the default the suite analyses. */
type OperationMembers = {
  /** State the operation reports. */
  readonly state: OperationState;
  /** Monotonic revision per run; the next one each time the suite scripts a change. */
  readonly revision: number;
  /** Stage entries the operation publishes, keyed by stage. */
  readonly steps: Partial<Record<StepStage, AnalysisStep>>;
  /** Whether the server offers an explicit retry; false by default. */
  readonly retryable?: boolean;
  /** Closed error code the server published, when it published one. */
  readonly errorCode?: AnalysisOperationSummary["error_code"];
  /** Run whose committed result the detail routes serve, when there is one. */
  readonly resultRunId?: string | null;
  /** Pinned inputs, which a reattach compares with the page's own selection. */
  readonly inputs?: readonly { readonly source_id: string; readonly version: number }[];
  /**
   * Absolute instant the server estimated this run's result, or undefined for a legacy document.
   *
   * Omitted by default, because the member is optional and an uncalibrated deployment omits it
   * rather than publishing an empty value.
   */
  readonly estimatedFinishAt?: string;
};

/**
 * Builds one review operation summary, member for member as the additive status route publishes it.
 *
 * The pinned inputs are the two saved snapshots this suite selects, so a summary is one the page may
 * adopt unless a test deliberately pins another snapshot.
 * @param members State, revision, published steps and the optional members to replace.
 * @returns The operation summary document.
 */
function reviewOperation(members: OperationMembers): AnalysisOperationSummary {
  return {
    schema_version: 1,
    run_id: OPERATION_RUN_ID,
    kind: "review",
    state: members.state,
    revision: members.revision,
    updated_at: "2026-12-05T10:00:02Z",
    inputs: (
      members.inputs ?? [
        { schema_version: 1, source_id: JOB_INPUT_ID, version: 1 },
        { schema_version: 1, source_id: CANDIDATE_INPUT_ID, version: 1 },
      ]
    ).map((input) => ({ schema_version: 1, source_id: input.source_id, version: input.version })),
    steps: { ...members.steps },
    retryable: members.retryable ?? false,
    error_code: members.errorCode ?? null,
    result_run_id: members.resultRunId ?? null,
    // A legacy document publishes no estimate at all, so the optional member is added only when the
    // script states one rather than being written as null on every fixture.
    ...(members.estimatedFinishAt === undefined
      ? {}
      : { estimated_finish_at: members.estimatedFinishAt }),
  };
}

/**
 * The steps a review publishes while both children run and its gap stage is queued.
 * @returns The three published entries, with the gap stage queued and not started.
 */
function bothChildrenRunning(): Partial<Record<StepStage, AnalysisStep>> {
  return {
    job: reviewStep("running", "requesting_model", JOB_RUN_ID),
    candidate: reviewStep("running", "requesting_model", CANDIDATE_RUN_ID),
    gaps: reviewStep("queued", "queued", null),
  };
}

/**
 * The steps of a review whose advert stage committed while the experience stage still runs.
 * @returns The three published entries, with the gap stage not started.
 */
function advertFinishedCandidateRunning(): Partial<Record<StepStage, AnalysisStep>> {
  return {
    job: reviewStep("complete", "ready", JOB_RUN_ID),
    candidate: reviewStep("running", "validating", CANDIDATE_RUN_ID),
    gaps: reviewStep("pending", null, null),
  };
}

/**
 * The steps of a review whose three stages all committed their result.
 * @returns The three published entries, each naming its child run.
 */
function everyStageFinished(): Partial<Record<StepStage, AnalysisStep>> {
  return {
    job: reviewStep("complete", "ready", JOB_RUN_ID),
    candidate: reviewStep("complete", "ready", CANDIDATE_RUN_ID),
    gaps: reviewStep("complete", "ready", GAPS_RUN_ID),
  };
}

/**
 * The steps of a review whose experience stage failed before the gap analysis started.
 * @returns The three published entries, with the gap stage skipped.
 */
function experienceFailed(): Partial<Record<StepStage, AnalysisStep>> {
  return {
    job: reviewStep("complete", "ready", JOB_RUN_ID),
    candidate: reviewStep("failed", null, CANDIDATE_RUN_ID),
    gaps: reviewStep("skipped", null, null),
  };
}

/**
 * Builds the queued receipt the operation start route answers with.
 * @returns The `202` envelope carrying a queued review summary at revision 1.
 */
function queuedReview(): Response {
  return jsonResponse(
    202,
    successBody(
      reviewOperation({
        state: "queued",
        revision: 1,
        steps: {
          job: reviewStep("queued", "queued", JOB_RUN_ID),
          candidate: reviewStep("queued", "queued", CANDIDATE_RUN_ID),
          gaps: reviewStep("pending", null, null),
        },
      }),
    ),
  );
}

/**
 * Answers one additive operation route as a build without it answers.
 * @returns The documented failure envelope for an absent route.
 */
function absentOperationRoute(): Response {
  return jsonResponse(404, failureBody("NOT_FOUND", "No analysis operation route is mounted."));
}

/** Path of the journey's review decision route. */
const REVIEW_PATH = `${JOURNEY_PATH}/gap-review`;

/**
 * Builds the path of one gap record's saved review.
 * @param gapId `gap:<uuid7>` identifier the gaps read published.
 * @returns The concrete path a saved-review read is sent to.
 */
function reviewPathOf(gapId: string): string {
  return `${REVIEW_PATH}/${encodeURIComponent(gapId)}`;
}

/**
 * Builds one saved input metadata entry as the list route publishes it.
 * @param overrides Members to replace in the default entry.
 * @returns The metadata entry.
 */
function inputMetadata(overrides: Partial<InputMetadata> = {}): InputMetadata {
  return {
    schema_version: 1,
    input_id: JOB_INPUT_ID,
    kind: "job_text",
    title: "Pasted job advert",
    applicability: "the job this journey targets",
    content_hash: "1".repeat(64),
    byte_count: 96,
    created_at: "2026-12-05T09:00:00Z",
    version: 1,
    visibility: "journey_private",
    publisher: null,
    ...overrides,
  };
}

/**
 * Builds the saved job advert entry.
 * @returns The job input metadata.
 */
function jobInput(): InputMetadata {
  return inputMetadata();
}

/**
 * Builds the saved experience entry.
 * @returns The candidate input metadata.
 */
function candidateInput(): InputMetadata {
  return inputMetadata({
    input_id: CANDIDATE_INPUT_ID,
    kind: "candidate_text",
    title: "Pasted experience",
    content_hash: "2".repeat(64),
    byte_count: 84,
  });
}

/**
 * Builds a second saved advert, older than the default one.
 *
 * Its title and version both differ from the default entry, so a start body naming it proves the
 * activated snapshot travelled and the newest saved one did not.
 * @returns The older job input metadata.
 */
function olderJobInput(): InputMetadata {
  return inputMetadata({
    input_id: OLDER_JOB_INPUT_ID,
    title: "Older pasted job advert",
    created_at: "2026-12-01T09:00:00Z",
    version: 3,
  });
}

/**
 * Builds one persisted status document with the members the page reads.
 * @param runId Run the document describes.
 * @param operation Registered operation name the run belongs to.
 * @param overrides Members to replace, for example a `needs_input` state.
 * @returns The typed status document.
 */
function statusDocument(
  runId: string,
  operation: string,
  overrides: Partial<RunStatus> = {},
): RunStatus {
  return {
    schema_version: 1,
    run_id: runId,
    operation,
    status: "complete",
    inputs: [],
    checkpoints: 3,
    stage: "result_ready",
    resumable: false,
    result_available: true,
    started_at: "2026-12-05T10:00:00Z",
    finished_at: "2026-12-05T10:00:01Z",
    ...overrides,
  };
}

/**
 * Wraps one status document in the status route's success envelope.
 * @param runId Run the document describes.
 * @param operation Registered operation name the run belongs to.
 * @param overrides Members to replace in the document.
 * @returns A response the page's status read can parse.
 */
function statusResponse(
  runId: string,
  operation: string,
  overrides: Partial<RunStatus> = {},
): Response {
  return jsonResponse(200, successBody(statusDocument(runId, operation, overrides)));
}

/**
 * Builds the start success document the route publishes, which is not a nested envelope.
 * @param kind Analysis kind the start requested.
 * @param runId Run identifier the receipt names.
 * @param body Parsed start body the request carried.
 * @returns The start envelope body.
 */
function startDocument(kind: string, runId: string, body: JsonBody): unknown {
  const receipt =
    kind === "gaps"
      ? {
          schema_version: 1,
          replayed: false,
          job_run_id: typeof body.job_run_id === "string" ? body.job_run_id : null,
          candidate_run_id:
            typeof body.candidate_run_id === "string" ? body.candidate_run_id : null,
        }
      : {
          schema_version: 1,
          replayed: false,
          source_id: typeof body.source_id === "string" ? body.source_id : null,
          source_version: 1,
        };
  return {
    schema_version: 1,
    status: "complete",
    operation: `analyse_${kind}`,
    run_id: runId,
    result: receipt,
  };
}

/**
 * Reads one parsed request body as an object.
 * @param request Recorded request, or `undefined` when nothing was recorded.
 * @returns The body, typed for member access.
 */
function bodyOf(request: StubbedRequest | undefined): JsonBody {
  if (request === undefined) {
    throw new Error("no request was recorded");
  }
  const body = request.body;
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new Error("the request did not carry a JSON object body");
  }
  return body as JsonBody;
}

/**
 * Reads the analysis kind one recorded start carried.
 * @param request Recorded start request.
 * @returns The kind the body selects.
 */
function kindOf(request: StubbedRequest | undefined): string {
  const kind = bodyOf(request).kind;
  if (typeof kind !== "string") {
    throw new Error("the start body carried no analysis kind");
  }
  return kind;
}

/**
 * Reads the current value of a text control without asserting its concrete type.
 * @param element Control the test looked up by its label.
 * @returns The control's value, or the empty string for an element without one.
 */
function valueOf(element: HTMLElement): string {
  if (element instanceof HTMLTextAreaElement || element instanceof HTMLInputElement) {
    return element.value;
  }
  return "";
}

/**
 * Reads one string member of a recorded request body.
 * @param request Recorded request.
 * @param key Member name.
 * @returns The submitted string.
 */
function stringMember(request: StubbedRequest | undefined, key: string): string {
  const value = bodyOf(request)[key];
  if (typeof value !== "string") {
    throw new Error(`the request body member ${key} was not a string`);
  }
  return value;
}

/**
 * Builds the committed requirements document the detail route publishes.
 * @returns The job analysis result with one explicit requirement and a withheld second passage.
 */
function requirementsDocument(): components["schemas"]["AnalyseJobResult"] {
  return {
    schema_version: 1,
    analysis_run_id: JOB_RUN_ID,
    source_id: JOB_INPUT_ID,
    source_version: 1,
    content_hash: "3".repeat(64),
    policy_version: "analysis-policy-v2",
    prompt_version: "analyse-job/v2",
    model: "scripted-fixture",
    output_schema_name: "analyse-job",
    output_schema_version: 2,
    repairs: 0,
    usage: { schema_version: 1, unknown: true },
    unknowns: ["The posting does not state the expected depth."],
    replayed: false,
    duration_ms: 12,
    requirements: [
      {
        schema_version: 1,
        logical_key: "requirement-logical-1",
        text: "Synthetic requirement: build deterministic fixtures.",
        priority: "essential",
        basis: "explicit",
        basis_note: null,
        uncertainty: "The posting does not state the expected depth.",
        spans: [
          {
            schema_version: 1,
            snapshot_id: JOB_INPUT_ID,
            start: 0,
            end: 12,
            excerpt: "Synthetic req",
          },
        ],
      },
      {
        schema_version: 1,
        logical_key: "requirement-logical-2",
        text: "Synthetic inferred topic: review test data.",
        priority: "uncertain",
        basis: "inferred",
        basis_note: "Inferred from the synthetic posting's testing topic.",
        uncertainty: null,
        spans: [],
      },
    ],
  };
}

/**
 * Builds the committed gap document the gaps route publishes.
 *
 * The documented finding rests on a source-backed claim; the self-reported finding rests on the
 * learner's own claim about another skill, which is the one basis whose claim references a
 * correction may cite.
 * @returns The gap result with one documented and one self-reported mapping.
 */
function gapDocument(): components["schemas"]["AnalyseGapsResult"] {
  return {
    schema_version: 1,
    analysis_run_id: GAPS_RUN_ID,
    policy_version: "gap-policy-v2",
    findings: [
      {
        schema_version: 1,
        gap_id: DOCUMENTED_GAP_ID,
        gap_version: 1,
        requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
        skill_id: SKILL_ID,
        priority: "essential",
        depth: "working depth",
        classification: "supported",
        basis: "documented",
        rationale: "The synthetic experience states one fixture pipeline in this skill.",
        uncertainty: "The posting does not state the expected depth.",
        transfer_scope: null,
        mapping: {
          schema_version: 1,
          relation_type: "MAPS_TO_SKILL",
          from_id: REQUIREMENT_ID,
          to_id: SKILL_ID,
        },
        claim_refs: [{ schema_version: 1, id: CLAIM_ID, version: 2, skill_id: SKILL_ID }],
        source_refs: [{ schema_version: 1, id: CANDIDATE_INPUT_ID, version: 1 }],
        evidence_refs: [],
        spans: [
          {
            schema_version: 1,
            snapshot_id: CANDIDATE_INPUT_ID,
            start: 5,
            end: 20,
            excerpt: "synthetic span text",
          },
        ],
        recommendation: {
          schema_version: 1,
          kind: "objective",
          text: "Practise one fixture pipeline.",
        },
      },
      {
        schema_version: 1,
        gap_id: SELF_GAP_ID,
        gap_version: 1,
        requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
        skill_id: SELF_SKILL_ID,
        priority: "desirable",
        depth: null,
        classification: "confirmed_learning_gap",
        basis: "self_reported",
        rationale: "Only the learner's own synthetic claim mentions this skill.",
        uncertainty: "No stored source states this, so the claim is not documentation.",
        transfer_scope: null,
        mapping: {
          schema_version: 1,
          relation_type: "MAPS_TO_SKILL",
          from_id: REQUIREMENT_ID,
          to_id: SELF_SKILL_ID,
        },
        claim_refs: [
          { schema_version: 1, id: SELF_CLAIM_ID, version: 2, skill_id: SELF_SKILL_ID },
        ],
        source_refs: [],
        evidence_refs: [],
        spans: [
          {
            schema_version: 1,
            snapshot_id: CANDIDATE_INPUT_ID,
            start: 21,
            end: 40,
            excerpt: "synthetic self-reported span",
          },
        ],
        recommendation: {
          schema_version: 1,
          kind: "diagnostic",
          text: "Ask one synthetic question about this skill.",
        },
      },
    ],
  };
}

/**
 * Builds one saved-review document, which is what a resume and a post-commit re-read see.
 *
 * Only the members this page and the correction form read are built: the record version, whether
 * it is current, the reviewed profile reference and the identifier. The stored analysis document is
 * the generated contract's business and nothing on this page re-derives it.
 * @param gapId The `gap:<uuid7>` record the review belongs to.
 * @param version Record version the read reported.
 * @param profile Reviewed profile reference, or null when no review created one yet.
 * @returns The success payload of a saved-review read.
 */
function storedReview(
  gapId: string,
  version: number,
  profile: { readonly profile_id: string; readonly profile_version: number } | null,
): unknown {
  return {
    schema_version: 1,
    gap_id: gapId,
    version,
    is_current: true,
    profile:
      profile === null
        ? null
        : {
            schema_version: 1,
            profile_id: profile.profile_id,
            profile_version: profile.profile_version,
          },
    analysis: { schema_version: 2, id: gapId, review_status: "pending_review" },
  };
}

/**
 * Answers one decision the happy path: the committed version after the version it asserted.
 * @param request Recorded decision request.
 * @returns The committed review result the form reads.
 */
function defaultReviewWrite(request: StubbedRequest): Response {
  const body = bodyOf(request);
  const expected = body.expected_version;
  return jsonResponse(
    200,
    successBody({
      schema_version: 1,
      intent: body.intent,
      replayed: false,
      analysis_version: typeof expected === "number" ? expected + 1 : 2,
      profile_version: 1,
    }),
  );
}

/** Answers one test may replace; every member falls back to the happy-path answer. */
type Answers = {
  readonly start?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly jobStatus?: () => Response;
  readonly candidateStatus?: () => Response;
  readonly gapsStatus?: () => Response;
  readonly requirements?: () => Response;
  readonly gaps?: () => Response;
  readonly inputs?: () => Response;
  readonly journeys?: () => Response;
  readonly reviewRead?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly reviewWrite?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly latestReview?: () => Response | Promise<Response>;
  readonly operationStart?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly operationStatus?: () => Response | Promise<Response>;
  readonly operationRetry?: (request: StubbedRequest) => Response | Promise<Response>;
};

/** The requests one test observed, in the order the page sent them. */
type Recorder = {
  readonly starts: StubbedRequest[];
  readonly statuses: StubbedRequest[];
  readonly requirements: StubbedRequest[];
  readonly gaps: StubbedRequest[];
  readonly reviewReads: StubbedRequest[];
  readonly reviewWrites: StubbedRequest[];
  /** Every additive analysis-operation request: the mount probe, starts, statuses and retries. */
  readonly operations: StubbedRequest[];
};

/**
 * Answers one analysis start from the body, naming the run that body's kind produces.
 * @param request Recorded start request.
 * @returns The start envelope with the run identifier for that kind.
 */
function defaultStart(request: StubbedRequest): Response {
  const body = bodyOf(request);
  const kind = kindOf(request);
  const runId =
    kind === "job" ? JOB_RUN_ID : kind === "candidate" ? CANDIDATE_RUN_ID : GAPS_RUN_ID;
  return jsonResponse(201, startDocument(kind, runId, body));
}

/**
 * Installs one in-memory analysis server as the page's fetch implementation.
 *
 * An unmatched request rejects like a dropped connection, so a page that asks for a route the test
 * did not describe shows its failure state instead of silently receiving an answer meant for
 * another route.
 * @param answers Responses to use instead of the happy-path ones.
 * @returns The requests the page sent, for the test's assertions.
 */
function serve(answers: Answers = {}): Recorder {
  const recorder: Recorder = {
    starts: [],
    statuses: [],
    requirements: [],
    gaps: [],
    reviewReads: [],
    reviewWrites: [],
    operations: [],
  };
  const stubs: ApiStub[] = [
    // The shell's own handshake: build metadata and the session the guard reads.
    { path: "/api/v1/meta", respond: metaResponse },
    { path: "/api/v1/auth/session", respond: () => sessionResponse() },
    // The journey list is what the page proves its journey identifier from.
    {
      path: "/api/v1/journeys",
      respond:
        answers.journeys ??
        (() =>
          jsonResponse(200, successBody({ schema_version: 1, journeys: [journeySummary()] }))),
    },
    // The saved inputs the analysis start bodies name.
    {
      path: `${JOURNEY_PATH}/inputs`,
      respond:
        answers.inputs ??
        (() =>
          jsonResponse(
            200,
            successBody({ schema_version: 1, inputs: [jobInput(), candidateInput()] }),
          )),
    },
    {
      path: ANALYSES_PATH,
      method: "POST",
      respond: (request) => {
        recorder.starts.push(request);
        return (answers.start ?? defaultStart)(request);
      },
    },
    // The additive operation route: absent in a build without it, and scripted by the durable
    // tests. The mount's latest-by-kind read is what a reload reattaches through.
    {
      path: LATEST_REVIEW_PATH,
      respond: (request) => {
        recorder.operations.push(request);
        return (answers.latestReview ?? absentOperationRoute)();
      },
    },
    {
      path: OPERATIONS_PATH,
      method: "POST",
      respond: (request) => {
        recorder.operations.push(request);
        return (answers.operationStart ?? absentOperationRoute)(request);
      },
    },
    {
      path: OPERATION_STATUS_PATH,
      respond: (request) => {
        recorder.operations.push(request);
        return (answers.operationStatus ?? absentOperationRoute)();
      },
    },
    {
      path: OPERATION_RETRY_PATH,
      method: "POST",
      respond: (request) => {
        recorder.operations.push(request);
        return (answers.operationRetry ?? absentOperationRoute)(request);
      },
    },
    {
      path: statusPathOf(JOB_RUN_ID),
      respond: (request) => {
        recorder.statuses.push(request);
        return (answers.jobStatus ?? (() => statusResponse(JOB_RUN_ID, "analyse_job")))();
      },
    },
    {
      path: statusPathOf(CANDIDATE_RUN_ID),
      respond: (request) => {
        recorder.statuses.push(request);
        return (
          answers.candidateStatus ?? (() => statusResponse(CANDIDATE_RUN_ID, "analyse_candidate"))
        )();
      },
    },
    {
      path: statusPathOf(GAPS_RUN_ID),
      respond: (request) => {
        recorder.statuses.push(request);
        return (answers.gapsStatus ?? (() => statusResponse(GAPS_RUN_ID, "analyse_gaps")))();
      },
    },
    {
      path: requirementsPathOf(JOB_RUN_ID),
      respond: (request) => {
        recorder.requirements.push(request);
        return (
          answers.requirements ?? (() => jsonResponse(200, successBody(requirementsDocument())))
        )();
      },
    },
    {
      path: gapsPathOf(GAPS_RUN_ID),
      respond: (request) => {
        recorder.gaps.push(request);
        return (answers.gaps ?? (() => jsonResponse(200, successBody(gapDocument()))))();
      },
    },
    // The saved review each gap record reads; the decision write is installed beside this table
    // because the shared stub vocabulary has no PUT entry.
    ...[DOCUMENTED_GAP_ID, SELF_GAP_ID].map((gapId) => ({
      path: reviewPathOf(gapId),
      respond: (request: StubbedRequest) => {
        recorder.reviewReads.push(request);
        return answers.reviewRead
          ? answers.reviewRead(request)
          : jsonResponse(200, successBody(storedReview(gapId, 1, null)));
      },
    })),
  ];
  // The shared stub table answers GET routes. A decision is a PUT, which that vocabulary cannot
  // describe, so this wrapper records and answers the one write route and delegates the rest.
  const reads = stubFetch(stubs);
  vi.stubGlobal(
    "fetch",
    (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "PUT" && url === REVIEW_PATH) {
        const rawBody = init?.body;
        const request: StubbedRequest = {
          url,
          method,
          body: typeof rawBody === "string" ? JSON.parse(rawBody) : undefined,
          headers: new Headers(init?.headers),
        };
        recorder.reviewWrites.push(request);
        return Promise.resolve((answers.reviewWrite ?? defaultReviewWrite)(request));
      }
      return reads(input, init);
    },
  );
  return recorder;
}

/**
 * Activates the newest saved advert and then the newest saved experience, as a learner does.
 *
 * The review opens its experience step only after an advert activation and reveals its start control
 * only after an experience activation, so every test that starts an analysis performs both
 * activations here instead of reaching for a control the page has not offered yet. A click on a radio
 * is the event a pointer, Space and Enter all send, so the same helper covers the pointer and the
 * keyboard path jsdom can represent.
 * @returns The start control the second activation reveals.
 */
async function chooseTheSavedInputs(): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole("radio", { name: /Pasted job advert/u }));
  fireEvent.click(await screen.findByRole("radio", { name: /Pasted experience/u }));
  return screen.findByRole("button", { name: "Start the analyses" });
}

/**
 * Waits for the page to show its saved-input section, which is where a review begins.
 *
 * The page reveals its start control only after both saved inputs are activated, so a test that only
 * needs to know the journey and its saved inputs loaded waits for this heading instead.
 * @returns The saved-input section's heading.
 */
async function findInputsStep(): Promise<HTMLElement> {
  return screen.findByRole("heading", { level: 2, name: "Inputs for this analysis" });
}

/**
 * Reads the rail's ordered list items in flow order, which is the order a reader hears them in.
 * @returns Every step item the mounted rail lists.
 */
function railItems(): readonly HTMLElement[] {
  const rail = screen.getByRole("navigation", { name: "Analysis review steps" });
  return within(rail).getAllByRole("listitem");
}

/**
 * Reads the state the rail reports for each step.
 * @returns One `data-state` per step, in flow order.
 */
function railStates(): readonly (string | null)[] {
  return railItems().map((item) => item.getAttribute("data-state"));
}

/**
 * Reads the one step the rail reports as the reader's place now.
 * @returns The item carrying `aria-current="step"`, which exactly one step does.
 */
function railCurrent(): HTMLElement {
  const current = railItems().filter((item) => item.getAttribute("aria-current") === "step");
  expect(current).toHaveLength(1);
  const [only] = current;
  if (only === undefined) {
    throw new Error("The rail is mounted without a current step.");
  }
  return only;
}

/**
 * Waits for the page's own progress region to announce a sentence.
 * @param pattern Text the announcement must contain.
 */
async function expectAnnouncement(pattern: RegExp): Promise<void> {
  await waitFor(() => {
    const statuses = screen.getAllByRole("status").map((element) => element.textContent ?? "");
    expect(statuses.some((text) => pattern.test(text))).toBe(true);
  });
}

/** The instant every estimate case starts the frozen clock the countdown reads at. */
const ESTIMATE_START = Date.parse("2026-12-07T10:00:00.000Z");

/** Accessible name of the one estimate the progress view renders, so it is findable as a unit. */
const ESTIMATE_LABEL = "Remaining time";

/**
 * Writes the absolute instant a scripted estimate falls on.
 * @param milliseconds Offset from {@link ESTIMATE_START} the estimated result is expected at.
 * @returns The UTC instant the status route publishes.
 */
function instantAfter(milliseconds: number): string {
  return new Date(ESTIMATE_START + milliseconds).toISOString();
}

/**
 * Freezes the clock the countdown reads, so every remaining time this suite asserts is exact.
 *
 * Only `Date.now` is frozen: the page's real timers, waits and transports keep running, and a frozen
 * reading makes the countdown's one-second redraw produce the same number rather than a value that
 * depends on how long a case took.
 * @param at Milliseconds since the epoch every clock reading reports.
 */
function frozenClock(at: number): void {
  vi.spyOn(Date, "now").mockReturnValue(at);
}

/**
 * Builds a promise the test releases when it wants one held answer to settle.
 * @returns The held promise and the function that releases it.
 */
function deferred(): { readonly promise: Promise<void>; readonly release: () => void } {
  let settle: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    settle = resolve;
  });
  return { promise, release: () => settle() };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

/**
 * Waits for the progress region to announce one milestone and returns the region that carries it.
 *
 * The region is replaced when the first summary arrives, so a test that kept the sentence shown before
 * the poll answered would hold a detached element. This lookup resolves the region afresh once its
 * live sentence is the expected one.
 * @param sentence Text the region's status must read.
 * @returns The progress region element on screen for that milestone.
 */
async function progressRegionShowing(sentence: string | RegExp): Promise<HTMLElement> {
  await waitFor(() => {
    const region = screen.getByRole("region", { name: "Analysis progress" });
    expect(within(region).getByRole("status").textContent).toMatch(sentence);
  });
  return screen.getByRole("region", { name: "Analysis progress" });
}

/**
 * The one member of Node's file-system module the motion check calls.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser build
 * only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install.
 */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads the stylesheet the shared progress view is written to.
 *
 * The file is read from the test process rather than imported: a Vite CSS-module import resolves to
 * an object whose keys are the hashed class names, and the declarations are what the reduced-motion
 * check reads.
 * @returns The stylesheet text, or null when the file is not beside this test.
 */
async function readProgressStylesheet(): Promise<string | null> {
  const loaded: unknown = await import(NODE_FILE_SYSTEM);
  if (
    typeof loaded !== "object" ||
    loaded === null ||
    typeof (loaded as Record<string, unknown>).readFileSync !== "function"
  ) {
    return null;
  }
  const reader = loaded as { readFileSync: (path: string, encoding: "utf8") => string };
  const testPath = expect.getState().testPath;
  if (testPath === undefined) {
    return null;
  }
  const directory = testPath.split(/[\\/]/u).slice(0, -1).join("/");
  try {
    return reader.readFileSync(`${directory}/../analysis/AnalysisProgress.module.css`, "utf8");
  } catch {
    return null;
  }
}

describe("AnalysisReviewPage", () => {
  it("starts the three analyses over the server's journey and renders their authoritative results", async () => {
    // Arrange: one saved job advert, one saved experience text, and a complete run for each kind.
    const recorder = serve();
    const router = renderRoute("/app/journey/review?journey_id=journey%3Aforeign");

    // Act: start the chain from the protected page.
    await screen.findByRole("heading", { level: 1, name: "Review the analysis" });
    await findInputsStep();
    const progress = screen.getByRole("region", { name: "Analysis progress" });
    expect(within(progress).getByRole("status").textContent).toContain(
      "No analysis has been started.",
    );
    fireEvent.click(await chooseTheSavedInputs());

    // Assert: both result panels render the documents the routes returned.
    const requirements = await screen.findByRole("region", { name: "Requirements" });
    const mappings = await screen.findByRole("region", { name: "Candidate mappings" });

    // Assert: the three starts ran in dependency order, each with the session token and a key.
    expect(recorder.starts.map(kindOf)).toEqual(["job", "candidate", "gaps"]);
    for (const start of recorder.starts) {
      expect(start.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
      const key = start.headers.get("Idempotency-Key");
      expect(key).not.toBeNull();
      expect(UUID_PATTERN.test(key ?? "")).toBe(true);
    }
    expect(recorder.starts.map((start) => start.url)).toEqual([
      ANALYSES_PATH,
      ANALYSES_PATH,
      ANALYSES_PATH,
    ]);
    expect(stringMember(recorder.starts[0], "source_id")).toBe(JOB_INPUT_ID);
    expect(stringMember(recorder.starts[1], "source_id")).toBe(CANDIDATE_INPUT_ID);
    // The gap start carries the two run identifiers the earlier receipts named, never a guess.
    expect(stringMember(recorder.starts[2], "job_run_id")).toBe(JOB_RUN_ID);
    expect(stringMember(recorder.starts[2], "candidate_run_id")).toBe(CANDIDATE_RUN_ID);
    // The three requests are distinct attempts, so each owns its own replay key.
    expect(new Set(recorder.starts.map((start) => start.headers.get("Idempotency-Key"))).size).toBe(
      3,
    );

    // Assert: the two detail reads addressed the runs the start receipts named.
    expect(recorder.statuses.map((read) => read.url)).toEqual([
      statusPathOf(JOB_RUN_ID),
      statusPathOf(CANDIDATE_RUN_ID),
      statusPathOf(GAPS_RUN_ID),
    ]);
    expect(recorder.requirements.map((read) => read.url)).toEqual([requirementsPathOf(JOB_RUN_ID)]);
    expect(recorder.gaps.map((read) => read.url)).toEqual([gapsPathOf(GAPS_RUN_ID)]);

    // Assert: the requirement is rendered with the analysis's own labels and exact span.
    expect(
      within(requirements).getByRole("heading", { name: /build deterministic fixtures/ }),
    ).toBeDefined();
    expect(within(requirements).getByText("Must-have")).toBeDefined();
    expect(within(requirements).getByText("Quoted from the posting")).toBeDefined();
    expect(within(requirements).getByText(/Inferred, not a direct quote/)).toBeDefined();
    fireEvent.click(
      within(requirements).getByRole("button", { name: /Show source passage 1 of 1/ }),
    );
    expect(within(requirements).getByText(/offsets 0 to 12, end excluded/)).toBeDefined();
    expect(within(requirements).getByText("Synthetic req")).toBeDefined();

    // Assert: the mapping is rendered with its basis, classification and recommendation.
    expect(within(mappings).getByRole("heading", { name: SKILL_ID })).toBeDefined();
    expect(within(mappings).getByText("Documented experience")).toBeDefined();
    expect(within(mappings).getByText("Supported by the recorded experience")).toBeDefined();
    expect(
      within(mappings).getByText(/Recommended learning objective: Practise one fixture pipeline\./),
    ).toBeDefined();
    expect(within(mappings).getAllByText(REQUIREMENT_ID).length).toBeGreaterThan(0);
    expect(within(mappings).getAllByText(/at version 2/).length).toBeGreaterThan(0);

    // Assert: the progress region announced the finished chain and no draft reached storage.
    await expectAnnouncement(/All three analyses finished/);
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    // The page read the journey from its own list and left the address exactly as it found it.
    expect(router.state.location.pathname).toBe("/app/journey/review");
    expect(router.state.location.search).toBe("?journey_id=journey%3Aforeign");
  });

  it("stops at a needs-input status, shows its stage and resumability, and replays the key on retry", async () => {
    // Arrange: the first job status stopped at its pins; the retry's read reports completion.
    let jobReads = 0;
    const recorder = serve({
      jobStatus: () => {
        jobReads += 1;
        return jobReads === 1
          ? statusResponse(JOB_RUN_ID, "analyse_job", {
              status: "needs_input",
              stage: "inputs_pinned",
              resumable: true,
              result_available: false,
              checkpoints: 1,
              finished_at: null,
            })
          : statusResponse(JOB_RUN_ID, "analyse_job");
      },
    });
    renderRoute("/app/journey/review");

    // Act: start once and let the page stop at the persisted needs-input state.
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByText("The job advert analysis needs input");

    // Assert: the stage and resumability are stated, nothing downstream started, no result read.
    expect(screen.getAllByText("Inputs pinned").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Yes: the pinned inputs can be resumed").length).toBeGreaterThan(0);
    expect(recorder.starts).toHaveLength(1);
    expect(recorder.statuses).toHaveLength(1);
    expect(recorder.requirements).toHaveLength(0);
    expect(recorder.gaps).toHaveLength(0);

    // Act: retry, which must reuse the recorded key and the chosen inputs.
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("heading", { name: "Candidate mappings" });

    // Assert: the retried job start replays the same request, and the chain completes.
    expect(recorder.starts.map(kindOf)).toEqual(["job", "job", "candidate", "gaps"]);
    expect(recorder.starts[1]?.headers.get("Idempotency-Key")).toBe(
      recorder.starts[0]?.headers.get("Idempotency-Key"),
    );
    expect(stringMember(recorder.starts[1], "source_id")).toBe(JOB_INPUT_ID);
    expect(stringMember(recorder.starts[3], "job_run_id")).toBe(JOB_RUN_ID);
    expect(stringMember(recorder.starts[3], "candidate_run_id")).toBe(CANDIDATE_RUN_ID);
  });

  it("announces a failed run with its typed code, focuses the alert and retries the same attempt", async () => {
    // Arrange: the job run ends without a result, keeping its resumable pins.
    const recorder = serve({
      jobStatus: () =>
        statusResponse(JOB_RUN_ID, "analyse_job", {
          status: "failed",
          stage: "inputs_pinned",
          resumable: true,
          result_available: false,
          checkpoints: 1,
          error_code: "INVALID_MODEL_OUTPUT",
        }),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await chooseTheSavedInputs());
    const alert = await screen.findByRole("alert");

    // Assert: the code is shown as text, the alert holds focus and a retry is offered.
    expect(within(alert).getByText(/INVALID_MODEL_OUTPUT/)).toBeDefined();
    expect(within(alert).getByText(/finished with a partial result|failed/)).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });

    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(recorder.starts).toHaveLength(2);
    });
    expect(recorder.starts[1]?.headers.get("Idempotency-Key")).toBe(
      recorder.starts[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("issues one start when the start control is activated twice before the answer arrives", async () => {
    // Arrange: hold every start answer until the test releases it.
    const gate = deferred();
    const recorder = serve({
      start: async (request) => {
        await gate.promise;
        return defaultStart(request);
      },
    });
    renderRoute("/app/journey/review");

    // Act: two activations while the first request is still in flight.
    fireEvent.click(await chooseTheSavedInputs());
    fireEvent.click(screen.getByRole("button", { name: "Analysing" }));
    await waitFor(() => {
      expect(recorder.starts).toHaveLength(1);
    });
    gate.release();

    // Assert: the chain completed with exactly one start per stage and no duplicate job start.
    await screen.findByRole("region", { name: "Candidate mappings" });
    expect(recorder.starts.filter((start) => kindOf(start) === "job")).toHaveLength(1);
    expect(recorder.starts).toHaveLength(3);
  });

  it("stops bounded status polling at the ceiling and offers a retry", async () => {
    // Arrange: every status read fails with a retryable refusal.
    const recorder = serve({
      jobStatus: () =>
        jsonResponse(
          503,
          failureBody("SOURCE_UNAVAILABLE", "The status could not be read yet.", {
            retryable: true,
          }),
        ),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await chooseTheSavedInputs());
    const alert = await screen.findByRole("alert", undefined, { timeout: 4000 });

    // Assert: the page asked at most the fixed number of times and says what it knows.
    expect(recorder.statuses).toHaveLength(5);
    expect(within(alert).getByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeDefined();
  });

  it("re-reads the authoritative gap result when the panel's retry is chosen", async () => {
    // Arrange: the first gap read fails, the second returns the committed document.
    let gapReads = 0;
    const recorder = serve({
      gaps: () => {
        gapReads += 1;
        return gapReads === 1
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The committed result could not be read.", {
                retryable: true,
              }),
            )
          : jsonResponse(200, successBody(gapDocument()));
      },
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await chooseTheSavedInputs());
    const mappings = await screen.findByRole("region", { name: "Candidate mappings" });
    expect(await within(mappings).findByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    fireEvent.click(within(mappings).getByRole("button", { name: "Try again" }));

    // Assert: the second read is the same run's authoritative document.
    expect(await within(mappings).findByRole("heading", { name: SKILL_ID })).toBeDefined();
    expect(recorder.gaps.map((read) => read.url)).toEqual([
      gapsPathOf(GAPS_RUN_ID),
      gapsPathOf(GAPS_RUN_ID),
    ]);
  });

  it("names each mapping's review control with its visible text and opens the decision form", async () => {
    // Arrange: a complete run with two reviewable mappings, so both controls are on the page.
    serve();
    renderRoute("/app/journey/review");
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });

    // Act
    const documented = await screen.findByRole("button", {
      name: `Review this mapping for ${SKILL_ID}`,
    });
    const selfReported = screen.getByRole("button", {
      name: `Review this mapping for ${SELF_SKILL_ID}`,
    });

    // Assert: each accessible name starts with the visible label, so a speech-input user can say
    // what the control shows (axe label-content-name-mismatch), and the skill keeps the two apart.
    expect(documented.textContent).toBe("Review this mapping");
    expect(documented.getAttribute("aria-label")).toBe(`Review this mapping for ${SKILL_ID}`);
    expect(selfReported.getAttribute("aria-label")).not.toBe(
      documented.getAttribute("aria-label"),
    );

    // Act: choose the self-reported mapping.
    fireEvent.click(selfReported);

    // Assert: the decision form opens for the chosen mapping, and its control now says so with a
    // close label that also begins with the visible text.
    await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(selfReported.getAttribute("aria-expanded")).toBe("true");
    expect(documented.getAttribute("aria-expanded")).toBe("false");
    expect(selfReported.textContent).toBe("Close this mapping");
    expect(selfReported.getAttribute("aria-label")).toBe(`Close this mapping for ${SELF_SKILL_ID}`);
  });

  it("mounts the form on the saved review and re-reads the committed version", async () => {
    // Arrange: a previous review already left the documented mapping at version 2 with a profile,
    // and after the commit the page's re-read reports a version even newer than the commit's.
    const note = "Synthetic note: I agree with this mapping.";
    let reads = 0;
    const recorder = serve({
      reviewRead: () => {
        reads += 1;
        return jsonResponse(
          200,
          successBody(
            reads === 1
              ? storedReview(DOCUMENTED_GAP_ID, 2, {
                  profile_id: REVIEWED_PROFILE_ID,
                  profile_version: 1,
                })
              : storedReview(DOCUMENTED_GAP_ID, 4, {
                  profile_id: REVIEWED_PROFILE_ID,
                  profile_version: 3,
                }),
          ),
        );
      },
      reviewWrite: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            intent: "confirm",
            replayed: false,
            analysis_version: 3,
            profile_version: 2,
          }),
        ),
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });

    // Assert: opening the page does not read or write a decision by itself.
    expect(recorder.reviewReads).toHaveLength(0);
    expect(recorder.reviewWrites).toHaveLength(0);

    // Act: open one mapping, which reads its saved review and never submits.
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(recorder.reviewReads.map((read) => read.url)).toEqual([
      reviewPathOf(DOCUMENTED_GAP_ID),
    ]);
    expect(recorder.reviewWrites).toHaveLength(0);
    // The form is stated against the saved review, not against the finding's minted version.
    expect(within(form).getByText("Analysis version").nextElementSibling?.textContent).toBe("2");
    expect(within(form).getByText("Profile version").nextElementSibling?.textContent).toBe("1");

    // Act: state a confirm in the learner's own words and send it.
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the decision is the form's own request, stated against the read versions.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(1);
    });
    const write = recorder.reviewWrites[0];
    const body = bodyOf(write);
    expect(body.intent).toBe("confirm");
    expect(body.note).toBe(note);
    expect(body.gap_id).toBe(DOCUMENTED_GAP_ID);
    expect(body.expected_version).toBe(2);
    expect(body.profile_id).toBe(REVIEWED_PROFILE_ID);
    expect(body.expected_profile_version).toBe(1);
    expect(write?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(UUID_PATTERN.test(write?.headers.get("Idempotency-Key") ?? "")).toBe(true);

    // Assert: the page re-read the saved review and the form it mounts next is stated against it.
    await waitFor(() => {
      expect(recorder.reviewReads).toHaveLength(2);
    });
    expect(recorder.reviewWrites).toHaveLength(1);
    const reRead = await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(within(reRead).getByText("Analysis version").nextElementSibling?.textContent).toBe("4");
    expect(within(reRead).getByText("Profile version").nextElementSibling?.textContent).toBe("3");
    expect(screen.getByText(/Committed analysis version 3, profile version 2/)).toBeDefined();
  });

  it("keeps the unsaved edit on a stale decision and reloads only when asked", async () => {
    // Arrange: the first decision asserts version 1, which the server has already moved on.
    const note = "Synthetic note kept across the stale refusal.";
    let reads = 0;
    const recorder = serve({
      reviewRead: () => {
        reads += 1;
        return jsonResponse(
          200,
          successBody(storedReview(DOCUMENTED_GAP_ID, reads === 1 ? 1 : 2, null)),
        );
      },
      reviewWrite: (request) => {
        const expected = bodyOf(request).expected_version;
        if (expected === 1) {
          return jsonResponse(
            409,
            failureBody("STALE_VERSION", "The saved review moved on from the version you sent.", {
              details: { expected_version: 1, actual_version: 2 },
            }),
          );
        }
        return defaultReviewWrite(request);
      },
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: both versions are explained, the edit is untouched and nothing reloaded on its own.
    await within(form).findByText(/This form sent version 1/);
    expect(within(form).getByText(/The saved review is now version 2/)).toBeDefined();
    expect(valueOf(within(form).getByLabelText("Your reason"))).toBe(note);
    expect(recorder.reviewReads).toHaveLength(1);
    expect(recorder.reviewWrites).toHaveLength(1);

    // Act: the deliberate reload, which reads and submits nothing.
    fireEvent.click(within(form).getByRole("button", { name: "Reload the saved review" }));
    await waitFor(() => {
      expect(recorder.reviewReads).toHaveLength(2);
    });
    expect(recorder.reviewWrites).toHaveLength(1);
    await waitFor(() => {
      expect(within(form).getByText("Analysis version").nextElementSibling?.textContent).toBe("2");
    });
    expect(valueOf(within(form).getByLabelText("Your reason"))).toBe(note);

    // Act: reply the preserved decision against the version the reload reported.
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(2);
    });
    const retried = bodyOf(recorder.reviewWrites[1]);
    expect(retried.expected_version).toBe(2);
    expect(retried.note).toBe(note);
    expect(recorder.reviewWrites[1]?.headers.get("Idempotency-Key")).not.toBe(
      recorder.reviewWrites[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("offers a self-reported claim for a correction and sends it pinned to the version read", async () => {
    // Arrange: the self-reported finding carries the only claim a correction may cite.
    const note = "Synthetic correction in my own words.";
    const recorder = serve();
    renderRoute("/app/journey/review");
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SELF_SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });

    // Act: state a correction with the claim the finding pinned.
    fireEvent.click(within(form).getByRole("radio", { name: "Correct my statement" }));
    fireEvent.change(within(form).getByLabelText("The statement your correction makes"), {
      target: { value: "partially_supported" },
    });
    fireEvent.click(within(form).getByLabelText(new RegExp(SELF_CLAIM_ID)));
    fireEvent.change(within(form).getByLabelText("The change in your own words"), {
      target: { value: note },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the request carries the learner's statement and the pinned claim reference.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(1);
    });
    const body = bodyOf(recorder.reviewWrites[0]);
    expect(body.intent).toBe("correct");
    expect(body.classification).toBe("partially_supported");
    expect(body.claim_refs).toEqual([{ schema_version: 1, id: SELF_CLAIM_ID, version: 2 }]);
    expect(body.gap_id).toBe(SELF_GAP_ID);
    expect(body.expected_version).toBe(1);
    expect(body.expected_profile_version).toBeNull();
    const profileId = body.profile_id;
    if (typeof profileId !== "string") {
      throw new Error("the decision carried no profile identifier");
    }
    expect(
      /^profile:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(profileId),
    ).toBe(true);
    expect(body.note).toBe(note);
  });

  it("mints the first decision's profile in the contract's uuid7 grammar and keeps it", async () => {
    // Arrange: no review of either mapping exists yet, so the page must name the profile its own
    // first decision creates, in the one layout the `profile:` grammar accepts.
    const note = "Synthetic first decision on a fresh account.";
    const recorder = serve();
    renderRoute("/app/journey/review");
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });

    // Act: open a mapping whose saved review reports no profile and send the first decision.
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the body asserts no profile version and carries an identifier the grammar accepts.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(1);
    });
    const body = bodyOf(recorder.reviewWrites[0]);
    expect(body.expected_profile_version).toBeNull();
    const profileId = body.profile_id;
    if (typeof profileId !== "string") {
      throw new Error("the first decision carried no profile identifier");
    }
    expect(profileId).toMatch(PROFILE_ID_PATTERN);
    // The two digits the grammar fixes are where the layout puts them, which a version 4 cannot be.
    // The type prefix shifts every offset, so the UUID is read without it first.
    const uuid = profileId.slice("profile:".length);
    expect(uuid.charAt(14)).toBe("7");
    expect("89ab").toContain(uuid.charAt(19));

    // Act: state the first decision of the other mapping, which is the same page session.
    fireEvent.click(
      screen.getByRole("button", { name: `Review this mapping for ${SELF_SKILL_ID}` }),
    );
    const otherForm = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(otherForm).getByLabelText("Your reason"), {
      target: { value: note },
    });
    fireEvent.click(within(otherForm).getByRole("button", { name: "Send this decision" }));

    // Assert: the mint is the page session's, so the second first decision names the same profile.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(2);
    });
    const second = bodyOf(recorder.reviewWrites[1]);
    expect(second.gap_id).toBe(SELF_GAP_ID);
    expect(second.expected_profile_version).toBeNull();
    expect(second.profile_id).toBe(profileId);
  });

  it("shows an idempotency conflict distinctly and keeps the decision on the form", async () => {
    // Arrange: the key already committed another request, which is not a stale version.
    const note = "Synthetic note kept across the conflicting key.";
    const recorder = serve({
      reviewWrite: () =>
        jsonResponse(
          409,
          failureBody(
            "IDEMPOTENCY_CONFLICT",
            "This replay key already committed a different request.",
          ),
        ),
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the conflict is explained as a spent key, with the draft still on the form.
    await within(form).findByText(/replay key had already committed a different request/);
    expect(within(form).queryByText(/This form sent version/)).toBeNull();
    expect(valueOf(within(form).getByLabelText("Your reason"))).toBe(note);

    // Act: sending again starts a new attempt, which is a new key rather than a replay.
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(2);
    });
    expect(recorder.reviewWrites[1]?.headers.get("Idempotency-Key")).not.toBe(
      recorder.reviewWrites[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("focuses a failed saved-review read and opens the form when the retry succeeds", async () => {
    // Arrange: the first saved-review read is refused, the retry succeeds.
    let reads = 0;
    const recorder = serve({
      reviewRead: () => {
        reads += 1;
        return reads === 1
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The saved review is unavailable.", {
                retryable: true,
              }),
            )
          : jsonResponse(200, successBody(storedReview(DOCUMENTED_GAP_ID, 1, null)));
      },
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));

    // Assert: the failure is a focused alert with its typed code and no form or decision.
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
    expect(recorder.reviewWrites).toHaveLength(0);
    expect(
      screen.queryByRole("region", { name: "Your review of this mapping" }),
    ).toBeNull();

    // Act: the retry reads the saved review and opens the form against it.
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(within(form).getByText("Analysis version").nextElementSibling?.textContent).toBe("1");
    expect(recorder.reviewReads).toHaveLength(2);
    expect(recorder.reviewWrites).toHaveLength(0);
  });

  it("reads the requirements of a partial job run but issues no gap start", async () => {
    // Arrange: the job run committed a partial result, so it cannot supply a side of the gap run.
    const recorder = serve({
      jobStatus: () =>
        statusResponse(JOB_RUN_ID, "analyse_job", {
          status: "partial",
          result_available: true,
          resumable: false,
        }),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await chooseTheSavedInputs());
    const requirements = await screen.findByRole("region", { name: "Requirements" });
    await within(requirements).findByText(/This analysis is partial/);

    // Assert: only the job start ran, and no gap start or gap read was issued.
    expect(recorder.starts.map(kindOf)).toEqual(["job"]);
    expect(recorder.gaps).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Candidate mappings" })).toBeNull();
    await expectAnnouncement(/gap analysis was not started/);
  });

  it("renders the normal missing-journey state when the input route answers 404", async () => {
    // Arrange: the list reports the journey, but its saved inputs are not available.
    serve({
      inputs: () =>
        jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available.")),
    });

    // Act
    renderRoute("/app/journey/review");

    // Assert: the page states the journey is gone and offers the way back, with no start control.
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("The journey is no longer available")).toBeDefined();
    expect(within(alert).getByRole("link", { name: "Open your journey" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
  });

  it("redirects a signed-out visitor to the sign-in page through the route guard", async () => {
    // Arrange: the session route answers the documented unauthenticated failure.
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () =>
            jsonResponse(401, failureBody("UNAUTHENTICATED", "Sign in to continue.")),
        },
      ]),
    );

    // Act
    renderRoute("/app/journey/review");

    // Assert: the guard replaces the page with the sign-in form and no review control is rendered.
    await screen.findByRole("heading", { name: /sign in/i });
    expect(screen.queryByRole("heading", { name: "Review the analysis" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
  });

  it("test_a_review_start_sends_one_operation_with_both_snapshot_ids", async () => {
    // Arrange: the additive route serves a queued review operation, then reports both children
    // running over the three stages it publishes.
    const recorder = serve({
      operationStart: () => queuedReview(),
      operationStatus: () =>
        jsonResponse(
          200,
          successBody(
            reviewOperation({ state: "running", revision: 2, steps: bothChildrenRunning() }),
          ),
        ),
    });
    renderRoute("/app/journey/review");

    // Act: start the review from the protected page.
    fireEvent.click(await chooseTheSavedInputs());
    const progress = await progressRegionShowing("The advert is waiting for the model.");

    // Assert: exactly one operation start carries both saved snapshots, the session token and one
    // replay key; the page issued no serial analysis start at all.
    await waitFor(() => {
      expect(
        recorder.operations.filter(
          (request) => request.url === OPERATIONS_PATH && request.method === "POST",
        ),
      ).toHaveLength(1);
    });
    const start = recorder.operations.find(
      (request) => request.url === OPERATIONS_PATH && request.method === "POST",
    );
    expect(start?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(UUID_PATTERN.test(start?.headers.get("Idempotency-Key") ?? "")).toBe(true);
    expect(bodyOf(start)).toEqual({
      schema_version: 1,
      kind: "review",
      job_source_id: JOB_INPUT_ID,
      candidate_source_id: CANDIDATE_INPUT_ID,
    });
    expect(recorder.starts).toHaveLength(0);

    // Assert: the mount read the latest review once and adopted nothing, and the poll follows the
    // operation the start receipt named.
    expect(recorder.operations.filter((request) => request.url === LATEST_REVIEW_PATH)).toHaveLength(
      1,
    );
    await waitFor(() => {
      expect(
        recorder.operations.filter((request) => request.url === OPERATION_STATUS_PATH).length,
      ).toBeGreaterThanOrEqual(1);
    });
    expect(within(progress).getByRole("status").textContent).toBe(
      "The advert is waiting for the model.",
    );
  });

  it("test_both_children_running_and_a_queued_gap_are_rendered_from_the_server_steps", async () => {
    // Arrange: the summary reports both children running while the gap stage is still queued.
    serve({
      operationStart: () => queuedReview(),
      operationStatus: () =>
        jsonResponse(
          200,
          successBody(
            reviewOperation({ state: "running", revision: 2, steps: bothChildrenRunning() }),
          ),
        ),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await chooseTheSavedInputs());
    const progress = await progressRegionShowing("The advert is waiting for the model.");

    // Assert: the three published stages are listed in order, each from its own step.
    const steps = within(progress).getAllByRole("listitem");
    expect(steps).toHaveLength(3);
    expect(steps[0]?.textContent).toContain("The advert");
    expect(steps[0]?.textContent).toContain("waiting for the model");
    expect(steps[1]?.textContent).toContain("Your experience");
    expect(steps[1]?.textContent).toContain("waiting for the model");
    expect(steps[2]?.textContent).toContain("The gap analysis");

    // Assert: the queued gap stage reads as queued, never as running or finished.
    expect(steps[2]?.textContent).toContain("is queued");
    expect(steps[2]?.textContent).not.toContain("is running");
    expect(steps[2]?.textContent).not.toContain("finished");

    // Assert: exactly one stage is current, and it is the advert stage.
    const current = steps.filter((step) => step.getAttribute("aria-current") === "step");
    expect(current).toHaveLength(1);
    expect(current[0]).toBe(steps[0]);

    // Assert: no result panel is rendered before the server reports a committed stage.
    expect(screen.queryByRole("region", { name: "Requirements" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Candidate mappings" })).toBeNull();

    // Assert: the shared rail is on Analysis while the operation runs, never on Results.
    expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Analysis Current step" }));
  });

  it("test_a_failed_candidate_shows_retry_and_never_suggests_gap_completion", async () => {
    // Arrange: the experience stage failed, the server published the gap stage as skipped and it
    // offers one explicit retry of the outcome.
    const recorder = serve({
      operationStart: () => queuedReview(),
      operationStatus: () =>
        jsonResponse(
          200,
          successBody(
            reviewOperation({
              state: "failed",
              revision: 3,
              steps: experienceFailed(),
              retryable: true,
              errorCode: "INVALID_MODEL_OUTPUT",
            }),
          ),
        ),
      operationRetry: () => queuedReview(),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await chooseTheSavedInputs());
    const progress = await progressRegionShowing("Your experience failed.");
    const alert = await screen.findByRole("alert");

    // Assert: the failed child is named where it failed and the gap stage reads as skipped.
    const steps = within(progress).getAllByRole("listitem");
    expect(steps[0]?.textContent).toContain("has finished");
    expect(steps[1]?.textContent).toContain("failed");
    expect(steps[2]?.textContent).toContain("was skipped");
    expect(progress.textContent).not.toMatch(/gap analysis has finished/iu);
    expect(progress.textContent).not.toMatch(/gap analysis[^.]*complete/iu);

    // Assert: the server's own code and this page's sentence explain the outcome, and the only
    // retry control is the explicit one beside the progress.
    expect(within(alert).getByText(/INVALID_MODEL_OUTPUT/)).toBeDefined();
    expect(within(alert).getByText(/The review failed and committed no complete result\./)).toBeDefined();

    // Assert: a failed review keeps the flow on Analysis with the status it published.
    expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Analysis Current step" }));
    expect(screen.queryByText(/Step 4 of 4/u)).toBeNull();
    const retry = within(progress).getByRole("button", { name: "Try again" });
    expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(1);

    // Act: the learner asks for one new attempt.
    fireEvent.click(retry);

    // Assert: the retry is one request under its own key, which is not the start's key.
    await waitFor(() => {
      expect(
        recorder.operations.filter((request) => request.url === OPERATION_RETRY_PATH),
      ).toHaveLength(1);
    });
    const retried = recorder.operations.find(
      (request) => request.url === OPERATION_RETRY_PATH,
    );
    expect(retried?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(UUID_PATTERN.test(retried?.headers.get("Idempotency-Key") ?? "")).toBe(true);
    const startKey = recorder.operations.find(
      (request) => request.url === OPERATIONS_PATH && request.method === "POST",
    )?.headers.get("Idempotency-Key");
    expect(retried?.headers.get("Idempotency-Key")).not.toBe(startKey);
  });

  it("test_a_finished_child_reads_its_result_from_the_existing_detail_route", async () => {
    // Arrange: the advert stage commits while the experience stage still runs, then every stage
    // commits and the operation names the gap run its result belongs to.
    let reads = 0;
    const recorder = serve({
      operationStart: () => queuedReview(),
      operationStatus: () => {
        reads += 1;
        return reads === 1
          ? jsonResponse(
              200,
              successBody(
                reviewOperation({
                  state: "running",
                  revision: 2,
                  steps: advertFinishedCandidateRunning(),
                }),
              ),
            )
          : jsonResponse(
              200,
              successBody(
                reviewOperation({
                  state: "complete",
                  revision: 3,
                  steps: everyStageFinished(),
                  resultRunId: GAPS_RUN_ID,
                }),
              ),
            );
      },
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await chooseTheSavedInputs());

    // Assert: the finished advert step is read from the requirements route at its child run, and
    // its panel renders while the rest of the operation is still running.
    const requirements = await screen.findByRole("region", { name: "Requirements" });
    expect(
      within(requirements).getByRole("heading", { name: /build deterministic fixtures/ }),
    ).toBeDefined();
    expect(recorder.requirements.map((read) => read.url)).toEqual([
      requirementsPathOf(JOB_RUN_ID),
    ]);

    // Assert: the completed operation is read from the gaps route at its own child run, exactly as
    // the serial chain reads a committed gap analysis.
    const mappings = await screen.findByRole("region", { name: "Candidate mappings" });
    expect(within(mappings).getByRole("heading", { name: SKILL_ID })).toBeDefined();
    await waitFor(() => {
      expect(recorder.gaps.map((read) => read.url)).toEqual([gapsPathOf(GAPS_RUN_ID)]);
    });

    // Assert: the correction and review controls the page already had are on screen, and the
    // progress region reports the server's completion rather than a stage still running.
    await screen.findByRole("heading", { name: "Review decisions" });
    await progressRegionShowing("The review has finished.");

    // Assert: the rail advances to Results only with the completed operation's own result read, and
    // it counts that analysis as complete.
    expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Results Current step" }));
    expect(railStates()).toEqual(["completed", "completed", "completed", "current"]);
  });

  it("test_reload_reattaches_only_the_summary_pinned_to_the_selected_snapshots", async () => {
    // Arrange: the journey's latest operation analysed another saved advert, so it is not this
    // selection's operation and may not be shown as its progress.
    const foreign = serve({
      latestReview: () =>
        jsonResponse(
          200,
          successBody(
            reviewOperation({
              state: "running",
              revision: 2,
              steps: bothChildrenRunning(),
              inputs: [
                { source_id: "source:0190f3a0-d000-7000-8000-abcdefabcdef", version: 1 },
                { source_id: CANDIDATE_INPUT_ID, version: 1 },
              ],
            }),
          ),
        ),
    });
    renderRoute("/app/journey/review");

    // Act: the mount reattach read answers with that other operation.
    await findInputsStep();
    await waitFor(() => {
      expect(foreign.operations.filter((request) => request.url === LATEST_REVIEW_PATH)).toHaveLength(
        1,
      );
    });

    // Assert: nothing was adopted or dispatched, so the page stays idle.
    const idle = screen.getByRole("region", { name: "Analysis progress" });
    expect(within(idle).getByRole("status").textContent).toBe("No analysis has been started.");
    expect(foreign.operations.filter((request) => request.url === OPERATION_STATUS_PATH)).toHaveLength(
      0,
    );
    expect(
      foreign.operations.filter(
        (request) => request.url === OPERATIONS_PATH && request.method === "POST",
      ),
    ).toHaveLength(0);
    cleanup();

    // Arrange: a reload on the same selection, whose latest operation pins exactly these snapshots.
    const reattached = serve({
      latestReview: () =>
        jsonResponse(
          200,
          successBody(
            reviewOperation({ state: "running", revision: 2, steps: bothChildrenRunning() }),
          ),
        ),
      operationStatus: () =>
        jsonResponse(
          200,
          successBody(
            reviewOperation({ state: "running", revision: 2, steps: bothChildrenRunning() }),
          ),
        ),
    });
    renderRoute("/app/journey/review");

    // Assert: the pinned operation's progress is shown without a new dispatch.
    await progressRegionShowing("The advert is waiting for the model.");
    await waitFor(() => {
      expect(
        reattached.operations.filter((request) => request.url === OPERATION_STATUS_PATH).length,
      ).toBeGreaterThanOrEqual(1);
    });
    expect(
      reattached.operations.filter(
        (request) => request.url === OPERATIONS_PATH && request.method === "POST",
      ),
    ).toHaveLength(0);
    expect(reattached.starts).toHaveLength(0);
  });

  it("test_a_double_activation_creates_one_operation", async () => {
    // Arrange: hold the operation start until the test has activated the control twice.
    const gate = deferred();
    const recorder = serve({
      operationStart: async () => {
        await gate.promise;
        return queuedReview();
      },
      operationStatus: () =>
        jsonResponse(
          200,
          successBody(
            reviewOperation({ state: "running", revision: 2, steps: bothChildrenRunning() }),
          ),
        ),
    });
    renderRoute("/app/journey/review");

    // Act: two activations while the first request is still in flight.
    const start = await chooseTheSavedInputs();
    fireEvent.click(start);
    fireEvent.click(screen.getByRole("button", { name: "Analysing" }));

    // Assert: the control reports the pending activation and one operation was sent.
    await waitFor(() => {
      expect(
        recorder.operations.filter(
          (request) => request.url === OPERATIONS_PATH && request.method === "POST",
        ),
      ).toHaveLength(1);
    });
    gate.release();

    // Assert: the joined activation still produces one operation and no serial start.
    await progressRegionShowing("The advert is waiting for the model.");
    expect(
      recorder.operations.filter(
        (request) => request.url === OPERATIONS_PATH && request.method === "POST",
      ),
    ).toHaveLength(1);
    expect(recorder.starts).toHaveLength(0);
  });

  it("test_latest_404_is_absent_and_starts_nothing", async () => {
    // Arrange: the mount's latest-by-kind read answers the contract's scoped 404, because the journey
    // holds no review operation for the selection on screen.
    const recorder = serve();
    renderRoute("/app/journey/review");
    await findInputsStep();
    await waitFor(() => {
      expect(recorder.operations.some((request) => request.url === LATEST_REVIEW_PATH)).toBe(true);
    });

    // Assert: one collection read and nothing else — the absence followed nothing and started nothing.
    expect(
      recorder.operations.filter((request) => request.url === LATEST_REVIEW_PATH),
    ).toHaveLength(1);
    expect(recorder.operations.some((request) => request.url === OPERATIONS_PATH)).toBe(false);
    expect(recorder.starts).toHaveLength(0);
    // Assert: the page states that nothing has started, so the absence adopted nothing.
    const region = screen.getByRole("region", { name: "Analysis progress" });
    expect(within(region).getByRole("status").textContent).toBe("No analysis has been started.");

    // Act: choose both saved inputs, which offers the start control without starting anything.
    const start = await chooseTheSavedInputs();

    // Assert: the activation opened the analysis step and one collection read remains the only
    // request, so choosing a saved input is not a dispatch.
    expect(start).toBeDefined();
    expect(
      recorder.operations.filter((request) => request.url === LATEST_REVIEW_PATH),
    ).toHaveLength(1);
    expect(recorder.operations.some((request) => request.url === OPERATIONS_PATH)).toBe(false);
    expect(recorder.starts).toHaveLength(0);
  });

  it("test_a_missing_additive_route_keeps_the_existing_serial_chain", async () => {
    // Arrange: this build answers the additive routes as absent and keeps its serial analysis routes.
    const recorder = serve();
    renderRoute("/app/journey/review");

    // Act: start the review, which probes the additive route once before falling back.
    fireEvent.click(await chooseTheSavedInputs());
    await screen.findByRole("region", { name: "Candidate mappings" });

    // Assert: the three serial starts ran in the same order, over the same routes, with the same
    // result reads the page made before the additive route existed.
    expect(recorder.starts.map(kindOf)).toEqual(["job", "candidate", "gaps"]);
    expect(recorder.statuses.map((read) => read.url)).toEqual([
      statusPathOf(JOB_RUN_ID),
      statusPathOf(CANDIDATE_RUN_ID),
      statusPathOf(GAPS_RUN_ID),
    ]);
    expect(recorder.requirements.map((read) => read.url)).toEqual([requirementsPathOf(JOB_RUN_ID)]);
    expect(recorder.gaps.map((read) => read.url)).toEqual([gapsPathOf(GAPS_RUN_ID)]);

    // Assert: the additive route was probed once on mount and once on the start, and no durable
    // operation exists.
    expect(recorder.operations.filter((request) => request.url === LATEST_REVIEW_PATH)).toHaveLength(
      1,
    );
    expect(
      recorder.operations.filter(
        (request) => request.url === OPERATIONS_PATH && request.method === "POST",
      ),
    ).toHaveLength(1);

    // Assert: the page's own serial progress and its copy are the ones on screen.
    const progress = screen.getByRole("region", { name: "Analysis progress" });
    await waitFor(() => {
      expect(within(progress).getByRole("status").textContent).toContain(
        "All three analyses finished.",
      );
    });
  });

  it("test_the_progress_region_announces_once_and_honours_reduced_motion", async () => {
    // Arrange: every status read reports the same phase at a newer revision, which is the repeat a
    // poll of a long stage produces.
    let reads = 0;
    const recorder = serve({
      operationStart: () => queuedReview(),
      operationStatus: () => {
        reads += 1;
        return jsonResponse(
          200,
          successBody(
            reviewOperation({
              state: "running",
              revision: reads + 1,
              steps: bothChildrenRunning(),
            }),
          ),
        );
      },
    });
    renderRoute("/app/journey/review");

    // Act: start the review and wait for the first announced milestone.
    fireEvent.click(await chooseTheSavedInputs());
    const progress = await progressRegionShowing("The advert is waiting for the model.");
    const status = within(progress).getByRole("status");
    expect(progress.getAttribute("aria-busy")).toBe("true");
    const mutations: MutationRecord[] = [];
    const observer = new MutationObserver((records) => {
      mutations.push(...records);
    });
    observer.observe(status, { childList: true, characterData: true, subtree: true });

    // Act: a later poll reports the same phase again.
    await waitFor(() => {
      expect(
        recorder.operations.filter((request) => request.url === OPERATION_STATUS_PATH).length,
      ).toBeGreaterThanOrEqual(2);
    });
    await act(async () => {
      await Promise.resolve();
    });

    // Assert: no text changed, so the milestone was announced once.
    expect(mutations).toHaveLength(0);
    expect(status.textContent).toBe("The advert is waiting for the model.");

    // Assert: the region shows no percentage, no native progress value and no inline motion, and the
    // stylesheet it is written to declares no animation or transition to reduce.
    expect(progress.querySelectorAll("[style]")).toHaveLength(0);
    expect(progress.querySelector("progress")).toBeNull();
    expect(progress.querySelector("[aria-valuenow]")).toBeNull();
    const css = await readProgressStylesheet();
    expect(css).not.toBeNull();
    const declarations = (css ?? "").replace(/\/\*[\s\S]*?\*\//gu, "");
    expect(declarations).not.toMatch(/animation/iu);
    expect(declarations).not.toMatch(/transition/iu);
    expect(declarations).not.toMatch(/@keyframes/iu);
    observer.disconnect();
  });

  it("opens each saved-input step from an activation and starts nothing until the start control", async () => {
    // Arrange: one saved advert and one saved experience, and a build with no additive route.
    const recorder = serve();
    renderRoute("/app/journey/review");
    await findInputsStep();

    // Assert: only the advert step is offered, and nothing has been dispatched.
    expect(screen.getByText(/Step 1 of 4/u)).toBeDefined();
    expect(screen.queryByRole("radio", { name: /Pasted experience/u })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
    expect(recorder.starts).toHaveLength(0);
    expect(recorder.operations.filter((request) => request.method === "POST")).toHaveLength(0);

    // Act: focus the saved advert without activating it, which is what moving through the form is.
    const advert = screen.getByRole<HTMLInputElement>("radio", { name: /Pasted job advert/u });
    advert.focus();
    fireEvent.focus(advert);

    // Assert: focus alone opened nothing and committed nothing.
    expect(document.activeElement).toBe(advert);
    expect(screen.queryByRole("radio", { name: /Pasted experience/u })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();

    // Act: activate it, which is the click event a pointer, Space and Enter all send on a radio.
    fireEvent.click(advert);

    // Assert: Experience opened, the advert's choice is stated, and still nothing was dispatched.
    expect(await screen.findByRole("radio", { name: /Pasted experience/u })).toBeDefined();
    expect(screen.getByText(/Job advert: Pasted job advert \(version 1/u)).toBeDefined();
    expect(screen.getByRole("button", { name: "Change the job advert" })).toBeDefined();
    expect(screen.getByText(/Step 2 of 4/u)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
    expect(recorder.starts).toHaveLength(0);

    // Act: activate the saved experience, which is the step that reveals the existing start action.
    fireEvent.click(screen.getByRole("radio", { name: /Pasted experience/u }));

    // Assert: the analysis step holds the start control, and choosing the inputs started nothing.
    const start = await screen.findByRole("button", { name: "Start the analyses" });
    expect(screen.getByText(/Step 3 of 4/u)).toBeDefined();
    expect(screen.getByText(/Nothing is analysed until you activate the start control/u)).toBeDefined();
    expect(recorder.starts).toHaveLength(0);
    expect(recorder.operations.filter((request) => request.method === "POST")).toHaveLength(0);

    // Act: the one deliberate start.
    fireEvent.click(start);

    // Assert: the start ran the same three analyses it ran before this step existed.
    await screen.findByRole("region", { name: "Candidate mappings" });
    expect(recorder.starts.map(kindOf)).toEqual(["job", "candidate", "gaps"]);
  });

  it("commits the saved option it already shows when a keyboard activation asks for it", async () => {
    // Arrange: the page defaults to the newest saved advert, so the one option its first step offers
    // is rendered checked before the learner has activated anything.
    const recorder = serve();
    renderRoute("/app/journey/review");
    const advert = await screen.findByRole<HTMLInputElement>("radio", { name: /Pasted job advert/u });

    // Assert: the selection is the page's default and not a commit, and the keyboard learner is
    // offered a control that can commit it.
    expect(advert.checked).toBe(true);
    expect(screen.getByRole("button", { name: /Use this advert: Pasted job advert/u })).toBeDefined();
    expect(screen.queryByRole("radio", { name: /Pasted experience/u })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
    expect(recorder.starts).toHaveLength(0);

    // Act: Space on the option that is already checked. This is the key a keyboard learner presses on
    // a radio, and the one a browser reports no click, change or input event for when the checkedness
    // does not change, which is every option in a one-option group.
    fireEvent.keyDown(advert, { code: "Space", key: " " });

    // Assert: the activation committed the advert and opened Experience, and dispatched nothing.
    const experience = await screen.findByRole<HTMLInputElement>("radio", {
      name: /Pasted experience/u,
    });
    expect(experience.checked).toBe(true);
    expect(screen.getByText(/Job advert: Pasted job advert \(version 1/u)).toBeDefined();
    expect(screen.getByText(/Step 2 of 4/u)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
    expect(recorder.starts).toHaveLength(0);

    // Act: Enter on the saved experience, which is selected for the same reason as the advert was.
    fireEvent.keyDown(experience, { code: "Enter", key: "Enter" });

    // Assert: both choices are committed, the start action is offered and nothing was dispatched.
    expect(await screen.findByRole("button", { name: "Start the analyses" })).toBeDefined();
    expect(screen.getByText(/Step 3 of 4/u)).toBeDefined();
    expect(recorder.starts).toHaveLength(0);
    expect(recorder.operations.filter((request) => request.method === "POST")).toHaveLength(0);
  });

  it("names each per-input commit for its own snapshot and leaves an unchecked option to the browser", async () => {
    // Arrange: two saved adverts, so the newer one the page defaults to is checked and the older one
    // is not.
    const recorder = serve({
      inputs: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            inputs: [olderJobInput(), jobInput(), candidateInput()],
          }),
        ),
    });
    renderRoute("/app/journey/review");

    // Assert: every option carries its own commit control, named for the snapshot it commits and
    // rendered as the native button Enter and Space activate.
    const useOlder = await screen.findByRole("button", {
      name: /Use this advert: Older pasted job advert/u,
    });
    expect(useOlder.tagName).toBe("BUTTON");
    const older = screen.getByRole<HTMLInputElement>("radio", {
      name: /Older pasted job advert/u,
    });
    expect(older.checked).toBe(false);

    // Act: Enter on the unchecked option, whose activation belongs to the browser's own radio group.
    fireEvent.keyDown(older, { code: "Enter", key: "Enter" });

    // Assert: the page committed nothing on a key it does not own, so no step advanced.
    expect(screen.queryByRole("radio", { name: /Pasted experience/u })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();

    // Act: the commit control of the option that is not the page's default.
    fireEvent.click(useOlder);

    // Assert: it committed the older snapshot it names, not the newest one the page defaulted to.
    expect(await screen.findByRole("radio", { name: /Pasted experience/u })).toBeDefined();
    expect(screen.getByText(/Job advert: Older pasted job advert \(version 3/u)).toBeDefined();
    expect(recorder.starts).toHaveLength(0);
  });

  it("keeps each saved choice when its step is reopened and offers the next action again", async () => {
    // Arrange: both saved inputs are activated, which opens the analysis step without starting it.
    const recorder = serve();
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("radio", { name: /Pasted job advert/u }));
    fireEvent.click(await screen.findByRole("radio", { name: /Pasted experience/u }));
    await screen.findByRole("button", { name: "Start the analyses" });

    // Act: reopen the experience step.
    fireEvent.click(screen.getByRole("button", { name: "Change the experience" }));

    // Assert: the step returns with its saved choice still selected and the start control withdrawn.
    const experience = await screen.findByRole<HTMLInputElement>("radio", {
      name: /Pasted experience/u,
    });
    expect(experience.checked).toBe(true);
    expect(screen.getByText(/Step 2 of 4/u)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();

    // Act: activate the same saved experience again, which re-exposes the action that follows it.
    fireEvent.click(experience);

    // Assert: the analysis step is open again with the same two choices.
    expect(await screen.findByRole("button", { name: "Start the analyses" })).toBeDefined();
    expect(screen.getByText(/Step 3 of 4/u)).toBeDefined();

    // Act: reopen the advert step from there.
    fireEvent.click(screen.getByRole("button", { name: "Change the job advert" }));

    // Assert: the advert step shows the same saved advert checked, keeps the experience summary and
    // does not offer the start control from a step that is not the analysis step.
    const advert = await screen.findByRole<HTMLInputElement>("radio", { name: /Pasted job advert/u });
    expect(advert.checked).toBe(true);
    expect(screen.getByRole("button", { name: "Change the experience" })).toBeDefined();
    expect(screen.getByText(/Step 1 of 4/u)).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();

    // Act: activate the still-checked advert, which opens Experience again.
    fireEvent.click(advert);

    // Assert: Experience is open with its saved choice retained, and nothing was ever dispatched.
    expect(await screen.findByRole("radio", { name: /Pasted experience/u })).toBeDefined();
    expect(screen.getByText(/Step 2 of 4/u)).toBeDefined();
    expect(recorder.starts).toHaveLength(0);
    expect(recorder.operations.filter((request) => request.method === "POST")).toHaveLength(0);
  });

  it("names the saved snapshots the learner activated rather than the newest saved ones", async () => {
    // Arrange: two saved adverts, with the older one in front of the newest the page defaults to.
    const recorder = serve({
      inputs: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            inputs: [olderJobInput(), jobInput(), candidateInput()],
          }),
        ),
    });
    renderRoute("/app/journey/review");

    // Act: activate the older advert and then the saved experience, then start explicitly.
    fireEvent.click(await screen.findByRole("radio", { name: /Older pasted job advert/u }));
    fireEvent.click(await screen.findByRole("radio", { name: /Pasted experience/u }));
    const start = await screen.findByRole("button", { name: "Start the analyses" });
    expect(recorder.starts).toHaveLength(0);
    fireEvent.click(start);

    // Assert: the start bodies name the activated advert and the unchanged saved experience, and no
    // third saved source was minted for the choice.
    await screen.findByRole("region", { name: "Candidate mappings" });
    expect(recorder.starts.map(kindOf)).toEqual(["job", "candidate", "gaps"]);
    expect(stringMember(recorder.starts[0], "source_id")).toBe(OLDER_JOB_INPUT_ID);
    expect(stringMember(recorder.starts[1], "source_id")).toBe(CANDIDATE_INPUT_ID);
  });

  it("never opens a later step from a default, a focus or a reopened one", async () => {
    // Arrange: the journey lists both saved inputs, so the page shows the newest of each by default.
    const recorder = serve();
    renderRoute("/app/journey/review");
    await findInputsStep();

    // Assert: the default is shown as checked, and it is not a choice: no step advanced.
    const advert = screen.getByRole<HTMLInputElement>("radio", { name: /Pasted job advert/u });
    expect(advert.checked).toBe(true);
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();

    // Act: activate the advert, reopen it, and activate it again, which never touches Experience.
    fireEvent.click(advert);
    fireEvent.click(await screen.findByRole("button", { name: "Change the job advert" }));
    fireEvent.click(await screen.findByRole("radio", { name: /Pasted job advert/u }));

    // Assert: Experience is open, and the analysis step is still not reachable from this step.
    expect(await screen.findByRole("radio", { name: /Pasted experience/u })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();

    // Act: reopen the advert step and stop there, which is where Back leaves the page.
    fireEvent.click(screen.getByRole("button", { name: "Change the job advert" }));
    await act(async () => {
      await Promise.resolve();
    });

    // Assert: the page dispatched no analysis and recorded no POST for any step it opened.
    expect(recorder.starts).toHaveLength(0);
    expect(recorder.operations.filter((request) => request.method === "POST")).toHaveLength(0);
  });

  describe("the shared rail", () => {
    it("walks Advert, Experience, Analysis and Results from the same derivation the panels use", async () => {
      // Arrange: a build without the additive route, so the chain's own statuses decide the rail.
      const recorder = serve();
      renderRoute("/app/journey/review");
      await findInputsStep();

      // Assert: the rail lists the four flow steps in order and starts on Advert, before any start.
      expect(railStates()).toEqual(["current", "upcoming", "upcoming", "upcoming"]);
      expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Advert Current step" }));
      expect(screen.getByText(/Step 1 of 4/u)).toBeDefined();

      // Act: activate the advert, which is the one thing that opens Experience.
      fireEvent.click(screen.getByRole("radio", { name: /Pasted job advert/u }));

      // Assert: Advert is behind the reader, Experience is current and nothing was dispatched.
      expect(await screen.findByRole("radio", { name: /Pasted experience/u })).toBeDefined();
      expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Experience Current step" }));
      expect(railStates()).toEqual(["completed", "current", "upcoming", "upcoming"]);
      expect(screen.getByText(/Step 2 of 4/u)).toBeDefined();
      expect(recorder.starts).toHaveLength(0);

      // Act: activate the experience, then the explicitly offered start control.
      fireEvent.click(screen.getByRole("radio", { name: /Pasted experience/u }));
      expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Analysis Current step" }));
      fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));

      // Assert: the rail reaches Results only with the run's own authorized document on screen.
      await screen.findByRole("region", { name: "Candidate mappings" });
      expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Results Current step" }));
      expect(railStates()).toEqual(["completed", "completed", "completed", "current"]);
      expect(screen.getByText(/Step 4 of 4/u)).toBeDefined();
    });

    it("keeps a partial run on Analysis and states the status it published", async () => {
      // Arrange: the advert run commits a partial result, so the chain issues no gap start.
      serve({
        jobStatus: () =>
          statusResponse(JOB_RUN_ID, "analyse_job", {
            status: "partial",
            result_available: true,
            resumable: false,
          }),
      });
      renderRoute("/app/journey/review");

      // Act
      fireEvent.click(await chooseTheSavedInputs());
      await screen.findByRole("region", { name: "Requirements" });

      // Assert: the flow stays on Analysis, the stopped analysis is never complete, and the rail's
      // own sentence says what happened rather than promising a result.
      expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Analysis Current step" }));
      expect(railStates()).toEqual(["completed", "completed", "current", "upcoming"]);
      expect(screen.getByText(/Step 3 of 4: the analysis stopped with a partial result/u)).toBeDefined();
      expect(screen.queryByText(/Step 4 of 4/u)).toBeNull();
    });

    it("keeps the completed result off Results once the selection stops being the run's own", async () => {
      // Arrange: two saved adverts, so the learner can move to a snapshot this run never read.
      const recorder = serve({
        inputs: () =>
          jsonResponse(
            200,
            successBody({
              schema_version: 1,
              inputs: [olderJobInput(), jobInput(), candidateInput()],
            }),
          ),
      });
      renderRoute("/app/journey/review");

      // Act: run the chain to its committed result, which puts the rail on Results.
      fireEvent.click(await chooseTheSavedInputs());
      await screen.findByRole("region", { name: "Candidate mappings" });
      expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Results Current step" }));
      const dispatched = recorder.starts.length;

      // Act: reopen the advert step from the rail and choose the other saved advert.
      fireEvent.click(screen.getByRole("button", { name: "Reopen the Advert step" }));
      fireEvent.click(await screen.findByRole("radio", { name: /Older pasted job advert/u }));
      fireEvent.click(await screen.findByRole("radio", { name: /Pasted experience/u }));

      // Assert: the document on screen was read for the earlier selection, so it opens no step; the
      // flow waits on Analysis and the reopening dispatched nothing.
      expect(railCurrent()).toBe(screen.getByRole("listitem", { name: "Analysis Current step" }));
      expect(screen.getByText(/result for these inputs is not available yet/u)).toBeDefined();
      expect(railStates()).toEqual(["completed", "completed", "current", "upcoming"]);
      expect(recorder.starts).toHaveLength(dispatched);
    });
  });

  describe("deriveReviewInputSteps", () => {
    /** The saved identifiers the derivation's cases share. */
    const saved = {
      savedAdvertIds: [JOB_INPUT_ID, OLDER_JOB_INPUT_ID],
      savedExperienceIds: [CANDIDATE_INPUT_ID],
    };

    it("opens only the advert step before any activation", () => {
      // Act: no activation happened, although the page asks to open Experience.
      const steps = deriveReviewInputSteps({
        ...saved,
        activatedAdvertId: null,
        activatedExperienceId: null,
        openStepId: "experience",
      });

      // Assert: the request is ignored and nothing is committed.
      expect(steps.current).toBe("advert");
      expect(steps.currentPosition).toBe(1);
      expect(steps.advertCommitted).toBe(false);
      expect(steps.experienceCommitted).toBe(false);
      expect(steps.steps.map((step) => step.state)).toEqual(["current", "upcoming", "upcoming"]);
    });

    it("commits an activation only while the journey still lists it", () => {
      // Arrange: one activation names a saved advert, one names an identifier the list never carried
      // and one is blank, which is what an empty or restored value looks like.
      const listed = deriveReviewInputSteps({
        ...saved,
        activatedAdvertId: OLDER_JOB_INPUT_ID,
        activatedExperienceId: null,
        openStepId: "experience",
      });
      const unlisted = deriveReviewInputSteps({
        ...saved,
        activatedAdvertId: "source:0190f3a0-ffff-7000-8000-abcdefabcdef",
        activatedExperienceId: null,
        openStepId: "experience",
      });
      const blank = deriveReviewInputSteps({
        ...saved,
        activatedAdvertId: "",
        activatedExperienceId: null,
        openStepId: "experience",
      });

      // Assert: only the listed activation opens Experience.
      expect(listed.current).toBe("experience");
      expect(listed.advertCommitted).toBe(true);
      expect(listed.steps.map((step) => step.state)).toEqual(["complete", "current", "upcoming"]);
      for (const selection of [unlisted, blank]) {
        expect(selection.current).toBe("advert");
        expect(selection.advertCommitted).toBe(false);
        expect(selection.experienceCommitted).toBe(false);
      }
    });

    it("never opens the analysis step without both activated inputs", () => {
      // Act: an advert is activated while the experience activation carries a value the list lacks.
      const steps = deriveReviewInputSteps({
        ...saved,
        activatedAdvertId: JOB_INPUT_ID,
        activatedExperienceId: "",
        openStepId: "analysis",
      });

      // Assert: the analysis step stays ahead of the learner, so no start can come from it.
      expect(steps.current).toBe("experience");
      expect(steps.experienceCommitted).toBe(false);
      expect(steps.steps.map((step) => step.state)).toEqual(["complete", "current", "upcoming"]);
      expect(reviewInputStepSentence(steps)).toBe(
        "Step 2 of 3: choose the saved experience the analysis reads.",
      );
    });

    it("honours a reopened step up to the furthest committed one", () => {
      // Arrange: both saved inputs are chosen and the learner reopens the advert step.
      const reopened = deriveReviewInputSteps({
        ...saved,
        activatedAdvertId: JOB_INPUT_ID,
        activatedExperienceId: CANDIDATE_INPUT_ID,
        openStepId: "advert",
      });

      // Assert: the advert step is open, the experience behind it stays complete, and both commits
      // survive, so the action after the reopened step is still available.
      expect(reopened.current).toBe("advert");
      expect(reopened.advertCommitted).toBe(true);
      expect(reopened.experienceCommitted).toBe(true);
      expect(reopened.steps.map((step) => step.position)).toEqual([1, 2, 3]);
      expect(reopened.steps.map((step) => step.state)).toEqual(["current", "complete", "upcoming"]);
      expect(reopened.steps.map((step) => step.label)).toEqual([
        "Job advert",
        "Experience",
        "Analysis",
      ]);
    });
  });

  describe("deriveReviewRail", () => {
    /** The progression of a learner who activated both saved inputs and opened Analysis. */
    const selection = deriveReviewInputSteps({
      savedAdvertIds: [JOB_INPUT_ID, OLDER_JOB_INPUT_ID],
      savedExperienceIds: [CANDIDATE_INPUT_ID],
      activatedAdvertId: JOB_INPUT_ID,
      activatedExperienceId: CANDIDATE_INPUT_ID,
      openStepId: "analysis",
    });

    /** The evidence of a completed run whose own document is the one on screen. */
    const authorized = {
      runId: GAPS_RUN_ID,
      documentRunId: GAPS_RUN_ID,
      selectionCurrent: true,
    } as const;

    it("lists the four flow steps and opens Results only for an authorized document", () => {
      // Arrange: the one reading that may open Results.
      const result = deriveReviewResult({ status: "complete", ...authorized });

      // Assert: the derivation hands the rail the run it proved, and the rail reaches Results.
      expect(result).toEqual({ kind: "ready", runId: GAPS_RUN_ID });
      const rail = deriveReviewRail({ selection, result });
      expect(rail.steps.map((step) => step.label)).toEqual([
        "Advert",
        "Experience",
        "Analysis",
        "Results",
      ]);
      expect(rail.steps.map((step) => step.position)).toEqual([1, 2, 3, 4]);
      expect(rail.active).toBe("results");
      expect(rail.activePosition).toBe(4);
      expect(rail.steps.map((step) => step.state)).toEqual([
        "complete",
        "complete",
        "complete",
        "current",
      ]);
    });

    it("keeps every stopped status on Analysis and states it as itself", () => {
      // Assert: a partial, failed, needs-input or interrupted run never becomes a result.
      for (const status of ["partial", "failed", "needs_input", "interrupted"] as const) {
        const result = deriveReviewResult({ status, ...authorized });
        expect(result).toEqual({ kind: "stopped", status });

        const rail = deriveReviewRail({ selection, result });
        expect(rail.active).toBe("analysis");
        expect(rail.steps.map((step) => step.state)).toEqual([
          "complete",
          "complete",
          "current",
          "upcoming",
        ]);
        expect(reviewFlowStepSentence(rail)).toContain("produced no result");
      }
    });

    it("refuses a foreign document, a stale selection and a document not yet held", () => {
      // Arrange: a completed status with a document read for another run, one read for another
      // saved selection, and no document at all.
      const foreign = deriveReviewResult({
        status: "complete",
        runId: GAPS_RUN_ID,
        documentRunId: JOB_RUN_ID,
        selectionCurrent: true,
      });
      const stale = deriveReviewResult({ status: "complete", ...authorized, selectionCurrent: false });
      const absent = deriveReviewResult({ status: "complete", ...authorized, documentRunId: null });
      const unnamed = deriveReviewResult({ status: "complete", ...authorized, runId: null });

      // Assert: each one leaves the flow on Analysis with the read's own state, and none of them
      // claims the analysis is complete.
      for (const result of [foreign, stale, absent, unnamed]) {
        expect(result).toEqual({ kind: "reading" });
        const rail = deriveReviewRail({ selection, result });
        expect(rail.active).toBe("analysis");
        expect(rail.steps.map((step) => step.state)).toEqual([
          "complete",
          "complete",
          "current",
          "upcoming",
        ]);
      }
    });

    it("stays on Analysis while nothing terminal has been published", () => {
      // Act
      const result = deriveReviewResult({
        status: null,
        runId: null,
        documentRunId: null,
        selectionCurrent: false,
      });

      // Assert: the flow waits on the analysis step that holds the explicit start control.
      expect(result).toEqual({ kind: "pending" });
      const rail = deriveReviewRail({ selection, result });
      expect(rail.active).toBe("analysis");
      expect(reviewFlowStepSentence(rail)).toBe(
        "Step 3 of 4: both saved inputs are chosen. Nothing is analysed until you activate the " +
          "start control.",
      );
    });

    it("honours a reopened saved-input step even when a result is ready", () => {
      // Arrange: the learner reopens the advert step after an authorized result exists.
      const reopened = deriveReviewInputSteps({
        savedAdvertIds: [JOB_INPUT_ID, OLDER_JOB_INPUT_ID],
        savedExperienceIds: [CANDIDATE_INPUT_ID],
        activatedAdvertId: JOB_INPUT_ID,
        activatedExperienceId: CANDIDATE_INPUT_ID,
        openStepId: "advert",
      });

      // Act
      const rail = deriveReviewRail({ selection: reopened, result: { kind: "ready", runId: GAPS_RUN_ID } });

      // Assert: the reopened step is where the reader is, the analysis behind it stays complete and
      // the sentence describes the step the rail is showing.
      expect(rail.active).toBe("advert");
      expect(rail.steps.map((step) => step.state)).toEqual([
        "current",
        "complete",
        "complete",
        "upcoming",
      ]);
      expect(reviewFlowStepSentence(rail)).toBe(
        "Step 1 of 4: choose the saved job advert this analysis reads.",
      );
    });
  });

  describe("the estimate the server published", () => {
    afterEach(() => {
      vi.restoreAllMocks();
    });

    it("test_shows_the_published_estimate_of_the_running_review", async () => {
      // Arrange: a calibrated deployment, whose summary publishes the instant its result is
      // expected at, and a status route that keeps reporting the same running operation.
      frozenClock(ESTIMATE_START);
      serve({
        operationStart: () => queuedReview(),
        operationStatus: () =>
          jsonResponse(
            200,
            successBody(
              reviewOperation({
                state: "running",
                revision: 2,
                steps: bothChildrenRunning(),
                estimatedFinishAt: instantAfter(90_000),
              }),
            ),
          ),
      });
      renderRoute("/app/journey/review");

      // Act
      fireEvent.click(await chooseTheSavedInputs());

      // Assert: exactly one estimate, derived from the published instant and the frozen clock.
      const estimate = await screen.findByRole("group", { name: ESTIMATE_LABEL });
      expect(estimate.textContent).toBe("Est. 1:30 left");
      const progress = screen.getByRole("region", { name: "Analysis progress" });
      expect(within(progress).getAllByRole("group", { name: ESTIMATE_LABEL })).toHaveLength(1);

      // Assert: the number is not a proportion, and the published stages are still listed beside it.
      expect(progress.textContent ?? "").not.toMatch(/\d+\s*%/u);
      expect(progress.querySelector("progress")).toBeNull();
      expect(within(progress).getAllByRole("listitem")).toHaveLength(3);
      expect(
        within(progress).getAllByRole("status").map((node) => node.textContent),
      ).toContain("The advert is waiting for the model.");

      // Assert: the countdown's own live region carries no number, so no second is announced.
      expect(
        within(progress)
          .getAllByRole("status")
          .filter((node) => (node.textContent ?? "").includes("Est.")),
      ).toHaveLength(0);

      // Assert: a further poll of the same operation and clock changes no visible time.
      await waitFor(() => {
        expect(screen.getByRole("group", { name: ESTIMATE_LABEL }).textContent).toBe(
          "Est. 1:30 left",
        );
      });
    });

    it("test_keeps_the_stage_display_when_a_legacy_document_published_no_estimate", async () => {
      // Arrange: a document from a deployment that published no member at all.
      frozenClock(ESTIMATE_START);
      serve({
        operationStart: () => queuedReview(),
        operationStatus: () =>
          jsonResponse(
            200,
            successBody(reviewOperation({ state: "running", revision: 2, steps: bothChildrenRunning() })),
          ),
      });
      renderRoute("/app/journey/review");

      // Act
      fireEvent.click(await chooseTheSavedInputs());
      const progress = await progressRegionShowing("The advert is waiting for the model.");

      // Assert: the stage display this page already had is unchanged, with no invented estimate.
      expect(within(progress).queryByRole("group", { name: ESTIMATE_LABEL })).toBeNull();
      expect(progress.textContent ?? "").not.toContain("Est.");
      expect(within(progress).getAllByRole("status")).toHaveLength(1);
    });

    it("test_shows_no_estimate_for_a_review_pinned_to_another_selection", async () => {
      // Arrange: the journey's latest review analysed another saved advert and published an instant
      // of its own, so it is not this selection's operation.
      frozenClock(ESTIMATE_START);
      serve({
        latestReview: () =>
          jsonResponse(
            200,
            successBody(
              reviewOperation({
                state: "running",
                revision: 2,
                steps: bothChildrenRunning(),
                inputs: [
                  { source_id: "source:0190f3a0-d000-7000-8000-abcdefabcdef", version: 1 },
                  { source_id: CANDIDATE_INPUT_ID, version: 1 },
                ],
                estimatedFinishAt: instantAfter(90_000),
              }),
            ),
          ),
      });
      renderRoute("/app/journey/review");

      // Act: the mount's reattach read answers with that other operation.
      await findInputsStep();
      await waitFor(() => {
        expect(screen.getByRole("region", { name: "Analysis progress" })).toBeDefined();
      });

      // Assert: nothing was adopted, so another selection's instant is never shown as this one's.
      const idle = screen.getByRole("region", { name: "Analysis progress" });
      expect(within(idle).getByRole("status").textContent).toBe("No analysis has been started.");
      expect(within(idle).queryByRole("group", { name: ESTIMATE_LABEL })).toBeNull();
      expect(document.body.textContent ?? "").not.toContain("Est.");
    });

    it("test_stops_the_estimate_when_the_review_decides", async () => {
      // Arrange: a running review counting down, whose next status read the server decides with one
      // retryable outcome; the second read is held until the estimate has been read.
      frozenClock(ESTIMATE_START);
      let release: (response: Response) => void = () => {
        throw new Error("the second status read was not held yet");
      };
      const held = new Promise<Response>((resolve) => {
        release = resolve;
      });
      let reads = 0;
      serve({
        operationStart: () => queuedReview(),
        operationStatus: () => {
          reads += 1;
          if (reads > 1) {
            return held;
          }
          return jsonResponse(
            200,
            successBody(
              reviewOperation({
                state: "running",
                revision: 2,
                steps: bothChildrenRunning(),
                estimatedFinishAt: instantAfter(60_000),
              }),
            ),
          );
        },
      });
      renderRoute("/app/journey/review");

      // Act
      fireEvent.click(await chooseTheSavedInputs());
      expect(
        (await screen.findByRole("group", { name: ESTIMATE_LABEL })).textContent,
      ).toBe("Est. 1:00 left");

      // Act: the server decides the attempt, still publishing the instant it published before.
      await act(async () => {
        release(
          jsonResponse(
            200,
            successBody(
              reviewOperation({
                state: "failed",
                revision: 3,
                steps: experienceFailed(),
                retryable: true,
                errorCode: "PROVIDER_UNAVAILABLE",
                estimatedFinishAt: instantAfter(60_000),
              }),
            ),
          ),
        );
      });

      // Assert: the decision ends the countdown, though the summary keeps publishing the instant.
      await waitFor(() => {
        expect(screen.queryByRole("group", { name: ESTIMATE_LABEL })).toBeNull();
      });
      const decided = screen.getByRole("region", { name: "Analysis progress" });
      expect(decided.textContent ?? "").not.toContain("Est.");
      expect(within(decided).getByRole("status").textContent).toBe("Your experience failed.");
      // Assert: the region still offers the one explicit retry and sent none by itself.
      expect(within(decided).getByRole("button", { name: "Try again" })).toBeDefined();
    });
  });
});
