/*
 * Frozen synthetic operation summaries for the analysis progress model (checklist INF-B01).
 *
 * Every value here is invented: identifiers are synthetic `uuid7`-shaped strings, the two source
 * versions are reserved `.test`-style constants, and no fixture carries learner text, a source
 * excerpt, a model answer or a result payload. A fixture therefore also proves the boundary the plan
 * freezes — the summary publishes identity, states, phases and an opaque `result_run_id`, never the
 * content a detail route reads.
 *
 * The builders return plain values. Nothing is cached or shared between calls, so a test may hand
 * two results to a state without one arriving already mutated, and `withRepeatedPoll` deliberately
 * returns the same revision as two distinct objects to prove the model compares revisions rather
 * than object identity.
 *
 * `assertFixturesAreSummaries` is the type-level check: every builder's result is assignable to
 * `AnalysisOperationSummary` and, through it, to the generated `AnalysisOperationDocument`, so a
 * member the published contract renames fails `npm run typecheck` here.
 */
import type { components } from "../../api/generated";
import type {
  AnalysisOperationSummary,
  AnalysisStep,
  OperationState,
  StepPhase,
  StepStage,
  StepState,
} from "./analysisProgress";

/** Synthetic saved advert snapshot every job operation pins, at version 2. */
const JOB_SOURCE = "source:01a50000-0000-7000-8000-000000000001";

/** Synthetic saved experience snapshot every review operation pins, at version 1. */
const CANDIDATE_SOURCE = "source:01a50000-0000-7000-8000-000000000002";

/** Synthetic identifier of the advert child run. */
const JOB_CHILD_RUN = "run:01a50000-0001-7000-8000-000000000001";

/** Synthetic identifier of the experience child run. */
const CANDIDATE_CHILD_RUN = "run:01a50000-0001-7000-8000-000000000002";

/** Synthetic identifier of the gap child run. */
const GAPS_CHILD_RUN = "run:01a50000-0001-7000-8000-000000000003";

/** Synthetic identifier of a review parent operation. */
const REVIEW_RUN = "run:01a50000-0002-7000-8000-000000000001";

/** Synthetic identifier of a job operation. */
const JOB_RUN = "run:01a50000-0002-7000-8000-000000000002";

/** Synthetic identifier of a result an existing detail route can serve. */
const COMMITTED_RESULT_RUN = "run:01a50000-0003-7000-8000-000000000001";

/** Synthetic identifier of a job operation that reused an earlier committed result. */
const REUSING_JOB_RUN = "run:01a50000-0002-7000-8000-000000000003";

/** Synthetic identifier of the earlier committed result such an operation reuses. */
const REUSED_RESULT_RUN = "run:01a50000-0003-7000-8000-000000000002";

/** The instant every fixture is stamped with before an override. */
const UPDATED_AT = "2026-12-07T10:00:00.000Z";

/** Options shared by every builder, so a test can place a fixture in a sequence. */
export type FixtureOptions = {
  /** Monotonic revision per run; 1 by default. */
  readonly revision?: number;
  /** Display timestamp; never compared by the model. */
  readonly updatedAt?: string;
};

/**
 * Builds the two pinned inputs a job operation reads: its saved advert, and nothing else.
 * @returns One input pair, synthetic and independent of any other fixture.
 */
function jobInputs(): AnalysisOperationSummary["inputs"] {
  return [{ schema_version: 1, source_id: JOB_SOURCE, version: 2 }];
}

/**
 * Builds the three pinned inputs a review operation reads: advert, experience and reviewed catalog.
 * @returns The input pairs, in the order the review start pinned them.
 */
function reviewInputs(): AnalysisOperationSummary["inputs"] {
  return [
    { schema_version: 1, source_id: JOB_SOURCE, version: 2 },
    { schema_version: 1, source_id: CANDIDATE_SOURCE, version: 1 },
  ];
}

/**
 * Builds one step entry.
 * @param state State the server published for the step.
 * @param phase Phase the server recorded, or null when none was recorded.
 * @param runId Child run identifier, or null when the step has no child run.
 * @returns The step, exactly as a summary publishes it.
 */
function step(state: StepState, phase: StepPhase | null, runId: string | null): AnalysisStep {
  return { schema_version: 1, state, phase, run_id: runId };
}

/**
 * Assembles one summary from its varying members, with the contract's defaults filled in.
 * @param members The run, kind, state and steps this fixture states.
 * @param options Revision and timestamp for the fixture.
 * @returns The summary value.
 */
function summary(
  members: {
    readonly runId: string;
    readonly kind: AnalysisOperationSummary["kind"];
    readonly state: OperationState;
    readonly inputs: AnalysisOperationSummary["inputs"];
    readonly steps: Partial<Record<StepStage, AnalysisStep>>;
    readonly retryable?: boolean;
    readonly errorCode?: components["schemas"]["ErrorCode"] | null;
    readonly resultRunId?: string | null;
  },
  options: FixtureOptions = {},
): AnalysisOperationSummary {
  return {
    schema_version: 1,
    run_id: members.runId,
    kind: members.kind,
    state: members.state,
    revision: options.revision ?? 1,
    updated_at: options.updatedAt ?? UPDATED_AT,
    inputs: members.inputs.map((input) => ({ ...input })),
    steps: { ...members.steps },
    retryable: members.retryable ?? false,
    error_code: members.errorCode ?? null,
    result_run_id: members.resultRunId ?? null,
  };
}

/**
 * Builds a job operation that the server has queued but not started.
 * @param options Revision and timestamp.
 * @returns The queued job summary.
 */
export function jobQueued(options: FixtureOptions = {}): AnalysisOperationSummary {
  return summary(
    {
      runId: JOB_RUN,
      kind: "job",
      state: "queued",
      inputs: jobInputs(),
      steps: { job: step("queued", "queued", JOB_CHILD_RUN) },
    },
    options,
  );
}

/**
 * Builds a job operation the server reports as running at one recorded phase.
 * @param phase The phase the server recorded for the advert step.
 * @param options Revision and timestamp.
 * @returns The running job summary.
 */
export function jobRunning(
  phase: StepPhase,
  options: FixtureOptions = {},
): AnalysisOperationSummary {
  return summary(
    {
      runId: JOB_RUN,
      kind: "job",
      state: "running",
      inputs: jobInputs(),
      steps: { job: step("running", phase, JOB_CHILD_RUN) },
    },
    options,
  );
}

/**
 * Builds a job operation whose result was committed and can be read from the detail route.
 * @param options Revision and timestamp.
 * @returns The complete job summary, with an opaque result identifier.
 */
export function jobComplete(options: FixtureOptions = {}): AnalysisOperationSummary {
  return summary(
    {
      runId: JOB_RUN,
      kind: "job",
      state: "complete",
      inputs: jobInputs(),
      steps: { job: step("complete", "ready", JOB_CHILD_RUN) },
      resultRunId: COMMITTED_RESULT_RUN,
    },
    options,
  );
}

/**
 * Builds a job operation whose advert analysis failed.
 * @param code Closed error code the server published for the failure.
 * @param options Revision and timestamp.
 * @returns The failed job summary, retryable as the server states.
 */
export function jobFailed(
  code: components["schemas"]["ErrorCode"],
  options: FixtureOptions = {},
): AnalysisOperationSummary {
  return summary(
    {
      runId: JOB_RUN,
      kind: "job",
      state: "failed",
      inputs: jobInputs(),
      steps: { job: step("failed", null, JOB_CHILD_RUN) },
      retryable: true,
      errorCode: code,
    },
    options,
  );
}

/**
 * Builds a job operation whose attempt expired with an uncertain provider outcome.
 * @param options Revision and timestamp.
 * @returns The interrupted job summary, retryable and with no result.
 */
export function jobInterrupted(options: FixtureOptions = {}): AnalysisOperationSummary {
  return summary(
    {
      runId: JOB_RUN,
      kind: "job",
      state: "interrupted",
      inputs: jobInputs(),
      steps: { job: step("interrupted", null, JOB_CHILD_RUN) },
      retryable: true,
    },
    options,
  );
}

/**
 * Builds a job operation that reused an already compatible committed result.
 *
 * The reuse is visible only as the opaque `result_run_id`: it names the earlier committed run that
 * the detail route can already read, and the operation's own step carries that same child run. No
 * fixture here invents requirements, inferred targets, claims or any other result payload, because
 * the detail route owns those documents and B02 reads them there.
 * @param options Revision and timestamp.
 * @returns The complete job summary naming the reused result.
 */
export function jobCompleteReusingCommittedResult(
  options: FixtureOptions = {},
): AnalysisOperationSummary {
  return summary(
    {
      runId: REUSING_JOB_RUN,
      kind: "job",
      state: "complete",
      inputs: jobInputs(),
      steps: { job: step("complete", "ready", REUSED_RESULT_RUN) },
      resultRunId: REUSED_RESULT_RUN,
    },
    options,
  );
}

/**
 * Builds a review operation the server has queued, with its third stage not started.
 * @param options Revision and timestamp.
 * @returns The queued review summary.
 */
export function reviewQueued(options: FixtureOptions = {}): AnalysisOperationSummary {
  return summary(
    {
      runId: REVIEW_RUN,
      kind: "review",
      state: "queued",
      inputs: reviewInputs(),
      steps: {
        job: step("queued", "queued", JOB_CHILD_RUN),
        candidate: step("queued", "queued", CANDIDATE_CHILD_RUN),
        gaps: step("pending", null, null),
      },
    },
    options,
  );
}

/** The step states one review fixture states for its three published stages. */
export type ReviewStepStates = {
  /** State of the advert stage. */
  readonly job: StepState;
  /** State of the experience stage. */
  readonly candidate: StepState;
  /** State of the gap stage. */
  readonly gaps: StepState;
};

/** Options for the running review fixture, extending the shared fixture options. */
export type ReviewRunningOptions = FixtureOptions & {
  /** Operation state the parent reports; `running` by default. */
  readonly state?: OperationState;
  /** Phase recorded for every step the caller leaves `running`. */
  readonly phase?: StepPhase;
  /** Whether the parent allows an explicit retry; false by default. */
  readonly retryable?: boolean;
  /** Closed error code the parent published, when it published one. */
  readonly errorCode?: components["schemas"]["ErrorCode"] | null;
};

/**
 * Builds a review operation mid-flight, from the state of each published stage.
 *
 * The parent state is the caller's, because a review can be `running` with one child `partial`, or
 * `needs_input` with its gap stage `skipped`; this builder never derives an outcome the server would
 * have had to publish. A step's phase follows its state: a running step reports the caller's phase
 * (`requesting_model` by default), a complete step reports `ready`, and a pending, skipped or
 * decided step records no phase at all.
 * @param steps State of the advert, experience and gap stages.
 * @param options Parent state, recorded phase, revision, timestamp and retryability.
 * @returns The review summary.
 */
export function reviewRunning(
  steps: ReviewStepStates,
  options: ReviewRunningOptions = {},
): AnalysisOperationSummary {
  const phase = options.phase ?? "requesting_model";
  /**
   * Builds one step, choosing the phase its state allows.
   * @param state State the fixture states for this stage.
   * @param runId Child run identifier of this stage.
   * @returns The step entry.
   */
  const entry = (state: StepState, runId: string): AnalysisStep => {
    switch (state) {
      case "running":
        return step(state, phase, runId);
      case "queued":
        return step(state, "queued", runId);
      case "complete":
        return step(state, "ready", runId);
      case "pending":
      case "skipped":
        return step(state, null, null);
      case "partial":
      case "needs_input":
      case "failed":
      case "interrupted":
        return step(state, null, runId);
    }
  };
  return summary(
    {
      runId: REVIEW_RUN,
      kind: "review",
      state: options.state ?? "running",
      inputs: reviewInputs(),
      steps: {
        job: entry(steps.job, JOB_CHILD_RUN),
        candidate: entry(steps.candidate, CANDIDATE_CHILD_RUN),
        gaps: entry(steps.gaps, GAPS_CHILD_RUN),
      },
      retryable: options.retryable ?? false,
      errorCode: options.errorCode ?? null,
    },
    options,
  );
}

/**
 * Builds a review operation whose three stages all committed.
 * @param options Revision and timestamp.
 * @returns The complete review summary.
 */
export function reviewComplete(options: FixtureOptions = {}): AnalysisOperationSummary {
  return summary(
    {
      runId: REVIEW_RUN,
      kind: "review",
      state: "complete",
      inputs: reviewInputs(),
      steps: {
        job: step("complete", "ready", JOB_CHILD_RUN),
        candidate: step("complete", "ready", CANDIDATE_CHILD_RUN),
        gaps: step("complete", "ready", GAPS_CHILD_RUN),
      },
      resultRunId: COMMITTED_RESULT_RUN,
    },
    options,
  );
}

/**
 * Builds a review operation whose experience stage failed, leaving the gap stage unstarted.
 * @param code Closed error code the server published for the failure.
 * @param options Revision and timestamp.
 * @returns The failed review summary, with the gap stage published as skipped.
 */
export function reviewFailed(
  code: components["schemas"]["ErrorCode"],
  options: FixtureOptions = {},
): AnalysisOperationSummary {
  return summary(
    {
      runId: REVIEW_RUN,
      kind: "review",
      state: "failed",
      inputs: reviewInputs(),
      steps: {
        job: step("complete", "ready", JOB_CHILD_RUN),
        candidate: step("failed", null, CANDIDATE_CHILD_RUN),
        gaps: step("skipped", null, null),
      },
      retryable: true,
      errorCode: code,
    },
    options,
  );
}

/**
 * Builds a review operation that stopped needing input after one child came back partial.
 *
 * This is the combination a screen must render without implying success or a gap start: the advert
 * stage committed, the experience stage is `partial`, the gap stage was published as `skipped`, and
 * the parent reports `needs_input` with an explicit retry available.
 * @param options Revision and timestamp.
 * @returns The needs-input review summary.
 */
export function reviewNeedsInput(options: FixtureOptions = {}): AnalysisOperationSummary {
  return reviewRunning(
    { job: "complete", candidate: "partial", gaps: "skipped" },
    { state: "needs_input", retryable: true, ...options },
  );
}

/** Two summaries of one run, the second strictly newer than the first. */
export type OutOfOrderPair = {
  /** The summary a delayed or duplicated response carries. */
  readonly older: AnalysisOperationSummary;
  /** The summary the server has already moved on to. */
  readonly newer: AnalysisOperationSummary;
};

/**
 * Builds an older and a newer summary of the same review run, for out-of-order and duplicate polls.
 * @returns The pair, at revisions 4 and 5 of the same run.
 */
export function outOfOrderPair(): OutOfOrderPair {
  return {
    older: reviewRunning(
      { job: "running", candidate: "queued", gaps: "pending" },
      { revision: 4, phase: "requesting_model" },
    ),
    newer: reviewRunning(
      { job: "running", candidate: "queued", gaps: "pending" },
      { revision: 5, phase: "validating" },
    ),
  };
}

/** One revision read twice, as two distinct values the server returned for the same revision. */
export type RepeatedPoll = {
  /** The first answer for that revision. */
  readonly first: AnalysisOperationSummary;
  /** The same revision read again; a distinct object with equal members. */
  readonly second: AnalysisOperationSummary;
};

/**
 * Builds two answers for one revision of a running job operation.
 *
 * A poll that repeats is not new information, so the model must ignore the second answer rather than
 * re-announcing or re-deriving it. The two values are separate objects on purpose: the model may not
 * rely on reference equality to notice the repeat.
 * @returns The two answers, both at revision 6 of the same run.
 */
export function withRepeatedPoll(): RepeatedPoll {
  const options: FixtureOptions = { revision: 6 };
  return {
    first: jobRunning("requesting_model", options),
    second: jobRunning("requesting_model", options),
  };
}

/**
 * Proves, at type level, that one fixture is the published operation summary.
 *
 * The identity return means a test can also call this to make the intent explicit without changing
 * the value it asserts on. Nothing is validated at run time: the contract is a type, the fixtures are
 * built from it, and `npm run typecheck` is what fails when they stop agreeing.
 * @param fixture A fixture, which must be assignable to the published summary.
 * @returns The same fixture.
 */
export function assertsSummary(fixture: AnalysisOperationSummary): AnalysisOperationSummary {
  return fixture;
}

/**
 * Runs every builder once so a member the contract renames fails the typecheck in one place.
 * @returns Every fixture this module publishes, in builder order.
 */
export function assertFixturesAreSummaries(): readonly AnalysisOperationSummary[] {
  const pair = outOfOrderPair();
  const repeated = withRepeatedPoll();
  return [
    jobQueued(),
    jobRunning("validating"),
    jobComplete(),
    jobCompleteReusingCommittedResult(),
    jobFailed("PROVIDER_UNAVAILABLE"),
    jobInterrupted(),
    reviewQueued(),
    reviewRunning({ job: "running", candidate: "running", gaps: "pending" }),
    reviewNeedsInput(),
    reviewComplete(),
    reviewFailed("INVALID_DOCUMENT"),
    pair.older,
    pair.newer,
    repeated.first,
    repeated.second,
  ].map(assertsSummary);
}
