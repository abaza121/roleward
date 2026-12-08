/*
 * The durable analysis-operation table the progress suite drives (checklist INF-B06).
 *
 * Goal and Analysis Review talk to four additive routes — start, one status read, latest-by-kind and
 * retry — and read their committed text from the existing synchronous detail routes. This module
 * answers those routes over the shared I5 journey table (`./i5-journey`), which keeps rendering the
 * session, journey, goal, gap and templates. The I5 module is imported and never edited: its table
 * answers every request this module does not own through `route.fallback()`, which is the same
 * interception style `learning-revamp.spec.ts` uses for its spec-local stub layer.
 *
 * Every document here is built from `frontend/src/api/generated.d.ts`, so a member the published
 * contract renames fails `npm run typecheck` in this module instead of reaching a test as
 * `undefined`. The identifiers, versions, instants and the two text constants are synthetic; no
 * prompt, model answer or learner text is served, asserted or stored.
 *
 * Three facts this table makes controllable, because a browser test cannot wait on a real provider:
 *
 * 1. **A route can be held.** `holdStatus`, `holdStart` and `holdResults` make matching requests
 *    wait until the test releases them, which is how a test asserts the screen before the server
 *    finishes without any sleep of its own.
 * 2. **A status read can fail.** `statusFailures` answers that many reads with the documented `500`
 *    failure envelope, which is how the poll's own reconnection budget is spent deliberately.
 * 3. **Every answer is counted.** Starts, retries, status reads, latest reads, detail reads and the
 *    legacy synchronous route are logged separately, so a single-dispatch or privacy claim is an
 *    assertion about the request the browser sent rather than about internal call order.
 */
import type { Page, Route } from "@playwright/test";
import type { components } from "../../../src/api/generated";
import {
  JOB_SNAPSHOT_ID,
  JOURNEY_ID,
  REQUIREMENT_ID,
  createI5Server,
  dispatch,
} from "./i5-journey";
import type { I5Server } from "./i5-journey";

/** One operation summary, exactly as the additive routes publish it. */
export type AnalysisDocument = components["schemas"]["AnalysisOperationDocument"];

/** One published step of an operation summary. */
export type AnalysisStage = components["schemas"]["AnalysisOperationStep"];

/** A state an operation or a stage reports. */
type OperationState = components["schemas"]["WorkItemState"];

/** The execution phase a stage records, or `null` before it records one. */
type OperationPhase = components["schemas"]["WorkItemPhase"];

/** The closed error codes the failure envelope carries. */
type ErrorCode = components["schemas"]["ErrorCode"];

/** The two analyses the additive route starts. */
type OperationKind = components["schemas"]["AnalysisOperationKind"];

/** One pinned saved input, as a summary reports it. */
type InputVersion = components["schemas"]["InputVersionDocument"];

/** The instant every document is stamped with; display text that no client orders by. */
const INSTANT = "2026-12-12T09:00:00Z";

/** Identifier of the saved advert the goal already pins; the shared table saves it too. */
export const JOB_INPUT_ID = JOB_SNAPSHOT_ID;

/** Version of that saved advert, which the shared table's save answers with. */
export const JOB_INPUT_VERSION = 1;

/** Synthetic identifier of the saved experience text the review reads. */
export const CANDIDATE_INPUT_ID = "source:01a5b0c0-1200-7000-8000-000000000002";

/** Version of that saved experience text. */
export const CANDIDATE_INPUT_VERSION = 2;

/** Synthetic identifier of a saved advert no test selects, used by the foreign-run scenario. */
export const FOREIGN_JOB_INPUT_ID = "source:01a5b0c0-1200-7000-8000-000000000003";

/** Synthetic identifier of an experience snapshot no test selects. */
export const FOREIGN_CANDIDATE_INPUT_ID = "source:01a5b0c0-1200-7000-8000-000000000004";

/** Synthetic identifier of the advert operation a start reserves. */
export const JOB_OPERATION_ID = "run:01a5b0c0-2100-7000-8000-000000000001";

/** Synthetic identifier of the review operation a start reserves. */
export const REVIEW_OPERATION_ID = "run:01a5b0c0-2100-7000-8000-000000000002";

/** Synthetic identifier of the attempt an explicit retry reserves. */
export const RETRY_OPERATION_ID = "run:01a5b0c0-2100-7000-8000-000000000003";

/** Synthetic child run the advert stage commits its requirements through. */
export const JOB_CHILD_RUN_ID = "run:01a5b0c0-2200-7000-8000-000000000001";

/** Synthetic child run the experience stage commits through. */
export const CANDIDATE_CHILD_RUN_ID = "run:01a5b0c0-2200-7000-8000-000000000002";

/** Synthetic child run the gap stage commits its mappings through. */
export const GAPS_CHILD_RUN_ID = "run:01a5b0c0-2200-7000-8000-000000000003";

/** The one requirement the synthetic advert analysis commits, quoted by no real source. */
export const REQUIREMENT_TEXT = "Build deterministic fixtures for every browser check.";

/** The rationale of the one synthetic gap finding, which the review renders verbatim. */
export const GAP_RATIONALE =
  "The saved experience states one fixture pipeline built for a practice project.";

/** The skill that finding analyses, which the goal's employer target already names. */
const GAP_SKILL_ID = "skill:deterministic-fixtures";

/** The inputs a job operation pins: the saved advert and nothing else. */
export const JOB_INPUTS: readonly InputVersion[] = [
  { schema_version: 1, source_id: JOB_INPUT_ID, version: JOB_INPUT_VERSION },
];

/** The inputs a review operation pins: the advert and the saved experience, in that order. */
export const REVIEW_INPUTS: readonly InputVersion[] = [
  ...JOB_INPUTS,
  { schema_version: 1, source_id: CANDIDATE_INPUT_ID, version: CANDIDATE_INPUT_VERSION },
];

/** The inputs a review operation of another selection pins, which this page must not adopt. */
export const FOREIGN_REVIEW_INPUTS: readonly InputVersion[] = [
  { schema_version: 1, source_id: JOB_INPUT_ID, version: JOB_INPUT_VERSION },
  {
    schema_version: 1,
    source_id: FOREIGN_CANDIDATE_INPUT_ID,
    version: CANDIDATE_INPUT_VERSION,
  },
];

/** The inputs a job operation of another selection pins, which this page must not adopt. */
export const FOREIGN_JOB_INPUTS: readonly InputVersion[] = [
  { schema_version: 1, source_id: FOREIGN_JOB_INPUT_ID, version: JOB_INPUT_VERSION },
];

/** The collection of one journey's analysis operations. */
const OPERATIONS = `/api/v1/journeys/${JOURNEY_ID}/analysis-operations`;

/** One journey's saved-input collection, which the review reads its selections from. */
const INPUTS = `/api/v1/journeys/${JOURNEY_ID}/inputs`;

/** The legacy synchronous analysis collection, which the durable path must not use. */
const ANALYSES = `/api/v1/journeys/${JOURNEY_ID}/analyses`;

/** The prefix every status or retry read of one operation shares. */
const OPERATION_PREFIX = `${OPERATIONS}/`;

/** The suffix of one operation's explicit retry. */
const RETRY_SUFFIX = "/retry";

/** One request this table answered, with the facts a test asserts on. */
export type OperationRequest = {
  /** Upper-case HTTP method. */
  readonly method: string;
  /** Decoded path below the API origin, without its query. */
  readonly path: string;
  /** Query string the request carried, or an empty string when it had none. */
  readonly query: string;
  /** Status this table answered with. */
  readonly status: number;
  /** Parsed JSON body, or undefined for a request that carried none. */
  readonly body: Record<string, unknown> | undefined;
  /** `Idempotency-Key` header the request carried, or null when it carried none. */
  readonly idempotencyKey: string | null;
};

/** One route gate a test opens when it wants the next answer. */
export type RouteGate = {
  /** Holds the next request that reaches the gate. */
  hold(): void;
  /** Releases every request waiting at the gate and lets later ones pass. */
  release(): void;
  /** Waits while the gate is held; the table calls this before it answers. */
  arrive(): Promise<void>;
};

/**
 * Builds one route gate.
 *
 * A held gate makes every request that reaches it wait, so the test decides when the server answers
 * instead of a timer doing so. A request that arrives while the gate is open passes immediately.
 * @returns The gate with its three operations.
 */
function gate(): RouteGate {
  let held = false;
  const waiting: (() => void)[] = [];
  return {
    hold: () => {
      held = true;
    },
    release: () => {
      held = false;
      for (const resolve of waiting.splice(0)) {
        resolve();
      }
    },
    arrive: async () => {
      if (!held) {
        return;
      }
      await new Promise<void>((resolve) => {
        waiting.push(resolve);
      });
    },
  };
}

/** What one test drives: the documents the routes answer and every request they logged. */
export type AnalysisFixture = {
  /** The shared I5 table that renders the session, journey, goal and gap around the two screens. */
  readonly journey: I5Server;
  /** Every request this table answered, in order, including the detail and legacy reads. */
  readonly answered: OperationRequest[];
  /** Operations the browser started, one per activation the client did not deduplicate. */
  readonly starts: OperationRequest[];
  /** Attempts the browser explicitly retried. */
  readonly retries: OperationRequest[];
  /** Status reads of one operation. */
  readonly statusReads: OperationRequest[];
  /** Latest-by-kind collection reads, which is how a reload reattaches. */
  readonly latestReads: OperationRequest[];
  /** Committed detail reads: requirements and gaps documents, which carry the text. */
  readonly resultReads: OperationRequest[];
  /** Legacy synchronous analysis calls, which the durable path never makes. */
  readonly legacyCalls: OperationRequest[];
  /** The summary a start answers with, which a test sets before activating the control. */
  startSummary: AnalysisDocument;
  /** The summary an explicit retry answers with. */
  retrySummary: AnalysisDocument;
  /** The summary latest-by-kind answers with, or null for the contract's own absence. */
  latest: AnalysisDocument | null;
  /** The summary every status read answers with while it is not held or failing. */
  summary: AnalysisDocument;
  /** How many status reads answer the documented `500` failure before the summary is served. */
  statusFailures: number;
  /** Holds the next start until the test releases it. */
  holdStart(): void;
  /** Releases a held start. */
  releaseStart(): void;
  /** Holds the next status read until the test releases it. */
  holdStatus(): void;
  /** Releases a held status read. */
  releaseStatus(): void;
  /** Holds the next committed detail read until the test releases it. */
  holdResults(): void;
  /** Releases a held committed detail read. */
  releaseResults(): void;
  /** Gate the start route waits at, read by the table's own handler. */
  readonly startGate: RouteGate;
  /** Gate the status route waits at, read by the table's own handler. */
  readonly statusGate: RouteGate;
  /** Gate the committed detail routes wait at, read by the table's own handler. */
  readonly resultsGate: RouteGate;
};

/**
 * Builds one stage entry.
 * @param state State the stage reports.
 * @param phase Phase the stage recorded, or null before it recorded one.
 * @param runId Child run of that stage, or null when it has no attempt yet.
 * @returns The stage document.
 */
export function stage(
  state: OperationState,
  phase: OperationPhase | null,
  runId: string | null,
): AnalysisStage {
  return { schema_version: 1, state, phase, run_id: runId };
}

/**
 * Assembles one operation summary from its varying members.
 * @param members Identity, state, revision, pinned inputs and published stages.
 * @param options Retryability, server code and the committed result run.
 * @returns The summary document the routes publish.
 */
function operationDocument(
  members: {
    readonly runId: string;
    readonly kind: OperationKind;
    readonly state: OperationState;
    readonly revision: number;
    readonly inputs: readonly InputVersion[];
    readonly stages: Readonly<Partial<Record<"job" | "candidate" | "gaps", AnalysisStage>>>;
  },
  options: {
    readonly retryable?: boolean;
    readonly errorCode?: ErrorCode | null;
    readonly resultRunId?: string | null;
  } = {},
): AnalysisDocument {
  return {
    schema_version: 1,
    run_id: members.runId,
    kind: members.kind,
    state: members.state,
    revision: members.revision,
    updated_at: INSTANT,
    inputs: members.inputs.map((input) => ({ ...input })),
    steps: { ...members.stages },
    retryable: options.retryable ?? false,
    error_code: options.errorCode ?? null,
    result_run_id: options.resultRunId ?? null,
  };
}

/**
 * Builds one job operation summary pinned to the saved advert on screen.
 * @param options The state, revision and published advert stage.
 * @returns The job summary the routes publish.
 */
export function jobOperation(options: {
  readonly state: OperationState;
  readonly revision: number;
  readonly stage: AnalysisStage;
  readonly runId?: string;
  readonly resultRunId?: string | null;
  readonly retryable?: boolean;
  readonly errorCode?: ErrorCode | null;
  readonly inputs?: readonly InputVersion[];
}): AnalysisDocument {
  return operationDocument(
    {
      runId: options.runId ?? JOB_OPERATION_ID,
      kind: "job",
      state: options.state,
      revision: options.revision,
      inputs: options.inputs ?? JOB_INPUTS,
      stages: { job: options.stage },
    },
    {
      ...(options.retryable === undefined ? {} : { retryable: options.retryable }),
      ...(options.errorCode === undefined ? {} : { errorCode: options.errorCode }),
      ...(options.resultRunId === undefined ? {} : { resultRunId: options.resultRunId }),
    },
  );
}

/**
 * Builds one review operation summary pinned to the two saved snapshots on screen.
 * @param options The state, revision and the stages the workflow published.
 * @returns The review summary the routes publish.
 */
export function reviewOperation(options: {
  readonly state: OperationState;
  readonly revision: number;
  readonly stages: Readonly<Partial<Record<"job" | "candidate" | "gaps", AnalysisStage>>>;
  readonly runId?: string;
  readonly resultRunId?: string | null;
  readonly retryable?: boolean;
  readonly errorCode?: ErrorCode | null;
  readonly inputs?: readonly InputVersion[];
}): AnalysisDocument {
  return operationDocument(
    {
      runId: options.runId ?? REVIEW_OPERATION_ID,
      kind: "review",
      state: options.state,
      revision: options.revision,
      inputs: options.inputs ?? REVIEW_INPUTS,
      stages: options.stages,
    },
    {
      ...(options.retryable === undefined ? {} : { retryable: options.retryable }),
      ...(options.errorCode === undefined ? {} : { errorCode: options.errorCode }),
      ...(options.resultRunId === undefined ? {} : { resultRunId: options.resultRunId }),
    },
  );
}

/**
 * Builds the advert operation a start reserves and a status read follows.
 * @returns A running summary whose advert stage is waiting for the model.
 */
export function runningJobOperation(): AnalysisDocument {
  return jobOperation({
    state: "running",
    revision: 1,
    stage: stage("running", "requesting_model", JOB_OPERATION_ID),
  });
}

/**
 * Builds the state one test starts from: signed in, with a running job operation ready to answer.
 * @returns The mutable fixture the test drives.
 */
export function createAnalysisFixture(): AnalysisFixture {
  const startGate = gate();
  const statusGate = gate();
  const resultsGate = gate();
  return {
    journey: createI5Server(),
    answered: [],
    starts: [],
    retries: [],
    statusReads: [],
    latestReads: [],
    resultReads: [],
    legacyCalls: [],
    startSummary: runningJobOperation(),
    retrySummary: jobOperation({
      state: "queued",
      revision: 1,
      stage: stage("queued", "queued", JOB_OPERATION_ID),
    }),
    latest: null,
    summary: runningJobOperation(),
    statusFailures: 0,
    holdStart: () => {
      startGate.hold();
    },
    releaseStart: () => {
      startGate.release();
    },
    holdStatus: () => {
      statusGate.hold();
    },
    releaseStatus: () => {
      statusGate.release();
    },
    holdResults: () => {
      resultsGate.hold();
    },
    releaseResults: () => {
      resultsGate.release();
    },
    startGate,
    statusGate,
    resultsGate,
  };
}

/**
 * Wraps a payload in the success envelope every operation route answers with.
 * @param result Payload the route documents.
 * @returns The enveloped document.
 */
function envelope(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Builds the shared failure envelope one refused read or write answers with.
 * @param code Closed error code the route publishes.
 * @param message Safe message the route publishes.
 * @param retryable Whether the server says the same read may succeed later.
 * @returns The failure document.
 */
function failure(code: ErrorCode, message: string, retryable = false): unknown {
  return {
    schema_version: 1,
    status: "failed",
    result: { schema_version: 1, code, message, details: {}, retryable },
  };
}

/**
 * Builds the requirements document the legacy detail route serves for one child run.
 * @param runId Child run the document belongs to.
 * @returns The committed advert analysis, with its one requirement.
 */
function requirementsDocument(runId: string): components["schemas"]["AnalyseJobResult"] {
  return {
    schema_version: 1,
    analysis_run_id: runId,
    source_id: JOB_INPUT_ID,
    source_version: JOB_INPUT_VERSION,
    content_hash: "6".repeat(64),
    policy_version: "analysis-policy-v2",
    prompt_version: "analyse-job/v2",
    model: "scripted-fixture",
    output_schema_name: "analyse-job",
    output_schema_version: 2,
    repairs: 0,
    usage: { schema_version: 1, unknown: true },
    unknowns: [],
    replayed: false,
    duration_ms: 12,
    requirements: [
      {
        schema_version: 1,
        logical_key: "synthetic-requirement-1",
        text: REQUIREMENT_TEXT,
        priority: "essential",
        basis: "explicit",
        basis_note: null,
        uncertainty: null,
        spans: [],
      },
    ],
  };
}

/**
 * Builds the gap document the legacy detail route serves for one child run.
 * @param runId Child run the document belongs to.
 * @returns The committed gap analysis, with its one documented mapping.
 */
function gapsDocument(runId: string): components["schemas"]["AnalyseGapsResult"] {
  return {
    schema_version: 1,
    analysis_run_id: runId,
    policy_version: "gap-policy-v2",
    findings: [
      {
        schema_version: 1,
        gap_id: "gap:01a5b0c0-2300-7000-8000-000000000001",
        gap_version: 1,
        requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
        skill_id: GAP_SKILL_ID,
        priority: "essential",
        depth: "working depth",
        classification: "supported",
        basis: "documented",
        rationale: GAP_RATIONALE,
        uncertainty: "The posting does not state the expected depth.",
        transfer_scope: null,
        mapping: {
          schema_version: 1,
          relation_type: "MAPS_TO_SKILL",
          from_id: REQUIREMENT_ID,
          to_id: GAP_SKILL_ID,
        },
        claim_refs: [],
        source_refs: [
          { schema_version: 1, id: CANDIDATE_INPUT_ID, version: CANDIDATE_INPUT_VERSION },
        ],
        evidence_refs: [],
        spans: [],
        recommendation: {
          schema_version: 1,
          kind: "objective",
          text: "Practise one more fixture pipeline.",
        },
      },
    ],
  };
}

/**
 * Builds the list of saved inputs the review page chooses its two selections from.
 * @returns The input list payload, with one advert and one experience text.
 */
function inputList(): components["schemas"]["InputListResult"] {
  return {
    schema_version: 1,
    inputs: [
      {
        schema_version: 1,
        input_id: JOB_INPUT_ID,
        version: JOB_INPUT_VERSION,
        kind: "job_text",
        title: "Pasted job advert (synthetic)",
        applicability: "the job this journey targets",
        content_hash: "6".repeat(64),
        byte_count: 48,
        publisher: null,
        created_at: "2026-12-11T08:02:00Z",
        visibility: "journey_private",
      },
      {
        schema_version: 1,
        input_id: CANDIDATE_INPUT_ID,
        version: CANDIDATE_INPUT_VERSION,
        kind: "candidate_text",
        title: "Pasted experience (synthetic)",
        applicability: "the learner's own experience for this journey",
        content_hash: "7".repeat(64),
        byte_count: 84,
        publisher: null,
        created_at: "2026-12-11T08:03:00Z",
        visibility: "journey_private",
      },
    ],
  };
}

/**
 * Parses one JSON request body, or reports that there was none.
 * @param route The intercepted request.
 * @returns The parsed body, or undefined for a request that carried none.
 */
function jsonBodyOf(route: Route): Record<string, unknown> | undefined {
  const text = route.request().postData();
  if (text === null || text.trim() === "") {
    return undefined;
  }
  try {
    const parsed: unknown = JSON.parse(text);
    return typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Records one request at the moment it arrives, before any gate decides when to answer it.
 *
 * The record is written on arrival because a held request is still a request the browser sent: a
 * test that asserts "one start" must see it while the answer is deliberately withheld.
 * @param route The intercepted request.
 * @param fixture The fixture the request is logged in.
 * @param log The list this request belongs to, or null when the answered log is the only record.
 * @param status Status the request will be answered with, or 200 when its route answers success.
 * @returns The record, which the caller fulfils once it has decided the document.
 */
function recordRequest(
  route: Route,
  fixture: AnalysisFixture,
  log: OperationRequest[] | null,
  status = 200,
): OperationRequest {
  const url = new URL(route.request().url());
  const record: OperationRequest = {
    method: route.request().method(),
    path: decodeURIComponent(url.pathname),
    query: url.search,
    status,
    body: jsonBodyOf(route),
    idempotencyKey: route.request().headers()["idempotency-key"] ?? null,
  };
  log?.push(record);
  fixture.answered.push(record);
  return record;
}

/**
 * Fulfils one recorded request with the document the route answers.
 * @param route The intercepted request.
 * @param record The record this answer belongs to.
 * @param json The JSON document to answer with.
 * @returns Nothing; the request is fulfilled.
 */
async function respond(route: Route, record: OperationRequest, json: unknown): Promise<void> {
  await route.fulfill({
    status: record.status,
    json,
    headers: { "Cache-Control": "no-store" },
  });
}

/**
 * Records and immediately answers one request through this table.
 * @param route The intercepted request.
 * @param fixture The fixture the request is logged in.
 * @param log The list this request belongs to, or null when the answered log is the only record.
 * @param reply The status and JSON document to answer with.
 * @returns Nothing; the request is fulfilled.
 */
async function answer(
  route: Route,
  fixture: AnalysisFixture,
  log: OperationRequest[] | null,
  reply: { readonly status?: number; readonly json: unknown },
): Promise<void> {
  const record = recordRequest(route, fixture, log, reply.status ?? 200);
  await respond(route, record, reply.json);
}

/**
 * Extracts the run identifier of one operation path.
 * @param path Decoded request path.
 * @param suffix Suffix the operation route ends with, or an empty string for a status read.
 * @returns The run identifier, or null when the path is not that route.
 */
function operationRunId(path: string, suffix: string): string | null {
  if (!path.startsWith(OPERATION_PREFIX) || !path.endsWith(suffix)) {
    return null;
  }
  const runId = path.slice(OPERATION_PREFIX.length, path.length - suffix.length);
  return runId === "" || runId.includes("/") ? null : runId;
}

/**
 * Extracts the run identifier of one legacy `/analyses/{run}/...` read.
 * @param path Decoded request path.
 * @param suffix Suffix of the detail route, for example `/requirements`.
 * @returns The run identifier, or null when the path is not that route.
 */
function analysisRunId(path: string, suffix: string): string | null {
  const prefix = `${ANALYSES}/`;
  if (!path.startsWith(prefix) || !path.endsWith(suffix)) {
    return null;
  }
  const runId = path.slice(prefix.length, path.length - suffix.length);
  return runId === "" || runId.includes("/") ? null : runId;
}

/**
 * Answers one request through this table when it owns the route.
 *
 * Everything this function does not claim resolves `false`, and the caller hands the request to the
 * shared I5 table with `route.fallback()`, so the surrounding journey keeps one source of documents.
 * @param route The intercepted request.
 * @param fixture The fixture the request is logged in.
 * @returns True when the request was answered here.
 */
export async function answerOperation(route: Route, fixture: AnalysisFixture): Promise<boolean> {
  const method = route.request().method();
  const path = decodeURIComponent(new URL(route.request().url()).pathname);

  if (method === "POST" && path === OPERATIONS) {
    const record = recordRequest(route, fixture, fixture.starts, 202);
    await fixture.startGate.arrive();
    await respond(route, record, envelope(fixture.startSummary));
    return true;
  }
  if (method === "GET" && path === OPERATIONS) {
    await answer(
      route,
      fixture,
      fixture.latestReads,
      fixture.latest === null
        ? { status: 404, json: failure("NOT_FOUND", "The requested record is not available.") }
        : { status: 200, json: envelope(fixture.latest) },
    );
    return true;
  }
  const statusRunId = operationRunId(path, "");
  if (method === "GET" && statusRunId !== null && !path.endsWith(RETRY_SUFFIX)) {
    if (fixture.statusFailures > 0) {
      // A failure is answered immediately: the poll's own fixed budget, not this table, decides how
      // many reconnections it tolerates before it reports what it knows.
      fixture.statusFailures -= 1;
      // A transient read failure is the server saying the same read may succeed later, which is the
      // one answer the client's own reconnection rule retries.
      await answer(route, fixture, fixture.statusReads, {
        status: 500,
        json: failure("INTERNAL", "The requested record could not be read.", true),
      });
      return true;
    }
    const record = recordRequest(route, fixture, fixture.statusReads);
    await fixture.statusGate.arrive();
    await respond(route, record, envelope(fixture.summary));
    return true;
  }
  const retryRunId = operationRunId(path, RETRY_SUFFIX);
  if (method === "POST" && retryRunId !== null) {
    await answer(route, fixture, fixture.retries, {
      status: 202,
      json: envelope(fixture.retrySummary),
    });
    return true;
  }
  if (method === "GET" && path === INPUTS) {
    await answer(route, fixture, null, { status: 200, json: envelope(inputList()) });
    return true;
  }
  const requirementRunId = analysisRunId(path, "/requirements");
  if (method === "GET" && requirementRunId !== null) {
    const record = recordRequest(route, fixture, fixture.resultReads);
    await fixture.resultsGate.arrive();
    await respond(route, record, envelope(requirementsDocument(requirementRunId)));
    return true;
  }
  const gapRunId = analysisRunId(path, "/gaps");
  if (method === "GET" && gapRunId !== null) {
    const record = recordRequest(route, fixture, fixture.resultReads);
    await fixture.resultsGate.arrive();
    await respond(route, record, envelope(gapsDocument(gapRunId)));
    return true;
  }
  if (method === "POST" && path === ANALYSES) {
    await answer(route, fixture, fixture.legacyCalls, {
      status: 501,
      json: failure("INTERNAL", "The legacy synchronous analysis route is not used by this path."),
    });
    return true;
  }
  if (method === "GET" && analysisRunId(path, "/status") !== null) {
    await answer(route, fixture, fixture.legacyCalls, {
      status: 501,
      json: failure("INTERNAL", "The legacy synchronous analysis route is not used by this path."),
    });
    return true;
  }
  return false;
}

/**
 * Installs the shared I5 table and this operation table on one page.
 *
 * Playwright asks the newest handler first, so this table is consulted before the shared one and
 * hands every request it does not own back with `route.fallback()`.
 * @param page The browser page under test.
 * @param fixture The fixture this test drives.
 */
export async function installAnalysisRoutes(
  page: Page,
  fixture: AnalysisFixture,
): Promise<void> {
  await page.route("**/api/v1/**", (route) => dispatch(route, fixture.journey));
  await page.route("**/api/v1/**", async (route) => {
    if (await answerOperation(route, fixture)) {
      return;
    }
    await route.fallback();
  });
}
