/*
 * The visible progress states of one analysis operation, and the pure transitions between them.
 *
 * This is the state model the Goal and Analysis Review screens share while the async analysis
 * operation is being built (plan §3 "HTTP and browser behavior"; checklist INF-B01). It holds no
 * React, sends no request and reads no clock: every value that varies in time is an argument, so the
 * same module drives a scripted fixture and a live poll.
 *
 * **Types bound to the generated contract.** The declarations below are extractions of
 * `frontend/src/api/generated.d.ts`, which `npm run gen:api` produces from `backend/openapi.json`,
 * so a state, a phase, a step or a summary member is the server's own type rather than a paraphrase
 * of it. Only two narrowings are stated here, and each is a fact the client proves before a summary
 * reaches a view: a summary may not report the two child-only step states, and `steps` is keyed by
 * the three stages this application publishes instead of the generated document's open string map.
 *
 * **Six states, one discriminant.** `local_pending` is the immediate feedback a screen gives after
 * activation, before any server summary exists; `durable` is the server's own `queued`/`running`
 * summary; `reconnecting` is a *status read* failure that keeps the last summary and is not a failed
 * operation; `result_loading` is a `complete` summary whose result has not been read yet; `ready` is
 * only reachable after the result read returned the identifier the summary named; `terminal` carries
 * the four outcomes that are not success.
 *
 * Five invariants this module exists to keep:
 *
 * 1. `ready` is never produced without a successful result read, and only when the read identifier
 *    equals the summary's `result_run_id ?? run_id`. `resultLoaded` is the only writer of `ready`.
 * 2. `partial` and `needs_input` are terminal, never success, and never authorise a gap start.
 * 3. A summary whose `run_id` differs from the operation in hand is foreign and is ignored, and a
 *    summary that is not newer than the one already applied cannot overwrite it. Only a strictly
 *    newer revision moves a decided state, so a duplicated or out-of-order poll is harmless.
 * 4. A status read failure is `reconnecting`: it keeps the last summary, never fails the operation,
 *    and cannot un-ready a rendered result.
 * 5. No percentage and no inferred completion exists here. `elapsedLabel` reports only the coarse
 *    wall-clock time since a start, a phase is announced only when the server recorded it, and a
 *    skipped or pending phase is never announced as finished. The one estimate this module carries
 *    is the server's own absolute instant, parsed by `deadlineOf` and never divided into a
 *    proportion of the work.
 * 6. A deadline belongs to exactly one attempt. `deadlineOf` parses the summary already applied
 *    under invariant 3, so a document for another run or an older revision can never contribute an
 *    instant; the parse then refuses a missing or malformed member, an operation that is no longer
 *    active reports no countdown at all, and a reconnection keeps the parsed instant but pauses it.
 *    Nothing measures a tick: the instant is compared with a caller's clock, so a reload, a slept
 *    tab or a late poll produces the same remaining time rather than a value accumulated here.
 */
import type { components } from "../../api/generated";

/** Which analysis an operation runs: a saved advert, or a job-and-candidate review. */
export type AnalysisKind = components["schemas"]["AnalysisOperationKind"];

/**
 * The closed set of operation states a summary may publish.
 *
 * The generated `WorkItemState` also carries the two child-only states `pending` and `skipped`,
 * because a step shares the operation vocabulary; a summary may not report either, so they are
 * excluded here and the client's narrowing refuses a summary that names one.
 */
export type OperationState = Exclude<
  components["schemas"]["WorkItemState"],
  "pending" | "skipped"
>;

/** The three stages a review publishes; a job operation publishes the first alone. */
export type StepStage = "job" | "candidate" | "gaps";

/** One step's state: an operation state, or the two states only a step can be in. */
export type StepState = components["schemas"]["WorkItemState"];

/** The execution phase a step reports while it runs; null before execution and when not recorded. */
export type StepPhase = components["schemas"]["WorkItemPhase"];

/**
 * One published step: its state, the phase the server recorded, and any child run it carries.
 *
 * Every member the generated step document carries is required here, because that is what the
 * client's narrowing proves before a step reaches a view: the step is schema-versioned and names
 * both the phase it recorded (null when none) and the child run it belongs to (null when it has
 * none). A step that omits one is refused rather than rendered with a member missing.
 */
export type AnalysisStep = Required<components["schemas"]["AnalysisOperationStep"]>;

/**
 * One analysis operation summary, exactly as the additive status route publishes it.
 *
 * Every member but `state` and `steps` is the generated operation document's own member, including
 * the schema-versioned `inputs` pairs that a reattach compares with the visible selection. `state`
 * is narrowed to the seven states a summary may publish, because the document shares its state
 * vocabulary with a step and a summary may not report `pending` or `skipped`. `steps` is narrowed
 * from the document's open string map to the stages this application publishes, so a stage outside
 * them is a compile-time fact rather than a runtime guess; an absent key still means the stage does
 * not apply rather than that it has not started.
 *
 * `revision` is monotonic per run and is the only ordering authority; `updated_at` is display text
 * and is never compared. `result_run_id` is opaque metadata naming a result the existing detail
 * route can read; this contract carries no payload. `estimated_finish_at` is the server's optional
 * absolute instant for this run and nothing else: an uncalibrated deployment and a decided
 * operation omit it, and `deadlineOf` is the only reader, so an absent member simply means there is
 * no estimate to show.
 */
export type AnalysisOperationSummary = Omit<
  components["schemas"]["AnalysisOperationDocument"],
  "state" | "steps"
> & {
  state: OperationState;
  steps: Partial<Record<StepStage, AnalysisStep>>;
};

/** One failed status read, reduced to the two facts a view renders. */
export type StatusReadFailure = {
  /** Closed error code the read reported, or null when the request never reached the server. */
  code: string | null;
  /** Whether the server said the same read may succeed later; a view stops polling when false. */
  retryable: boolean;
};

/** The four outcomes that end an operation without a result this model presents as success. */
export type TerminalOutcome = Extract<
  OperationState,
  "partial" | "needs_input" | "failed" | "interrupted"
>;

/** The fixed order steps are listed and announced in. */
export const STEP_STAGES: readonly StepStage[] = ["job", "candidate", "gaps"];

/** One published stage, in the fixed order, paired with the step the server published for it. */
export type AnalysisStepRow = {
  /** Which stage this row is. */
  readonly stage: StepStage;
  /** The published step, copied from the summary unchanged. */
  readonly step: AnalysisStep;
};

/**
 * One state a screen renders, discriminated by `kind`.
 *
 * The union holds only what the server published and what the browser learned locally: the intent
 * key of a local start, the last summary, the read failure, the result identifier the detail route
 * returned, and the retryability of a decided outcome.
 */
export type AnalysisProgressState =
  | {
      /** Immediate local feedback after activation, before any server summary has arrived. */
      readonly kind: "local_pending";
      /** Which analysis was asked for, so a summary for another kind can be refused. */
      readonly analysisKind: AnalysisKind;
      /** Identity of the intent this attempt belongs to, from `intentKeyOf`. */
      readonly intentKey: string;
      /** Instant the attempt started, as a caller-supplied timestamp; used for elapsed text only. */
      readonly startedAt: string;
      /** Which attempt at this intent this is: 1 for the first, 2 for the first retry. */
      readonly attempt: number;
    }
  | {
      /** A durable server summary in progress: `queued` or `running`, and nothing else. */
      readonly kind: "durable";
      /** The summary exactly as the status route published it. */
      readonly summary: AnalysisOperationSummary;
      /** Which attempt at this intent this summary belongs to. */
      readonly attempt: number;
    }
  | {
      /** A status read failed; the operation itself is unchanged and the last summary is kept. */
      readonly kind: "reconnecting";
      /** The last summary that was read, or null when no read ever succeeded. */
      readonly summary: AnalysisOperationSummary | null;
      /** What the failed read reported. */
      readonly failure: StatusReadFailure;
      /** The attempt this connection belongs to, so a retry continues the count. */
      readonly attempt: number;
    }
  | {
      /** The server reported `complete`; the result has not been read yet, so this is not ready. */
      readonly kind: "result_loading";
      /** The complete summary whose result is being read. */
      readonly summary: AnalysisOperationSummary;
      /** Which attempt at this intent produced that summary. */
      readonly attempt: number;
    }
  | {
      /** The result read succeeded and named the result this summary expects. */
      readonly kind: "ready";
      /** The summary the rendered result belongs to. */
      readonly summary: AnalysisOperationSummary;
      /** Result identifier the detail read returned, which equals the summary's expected id. */
      readonly resultRunId: string;
      /** Which attempt at this intent produced the rendered result. */
      readonly attempt: number;
    }
  | {
      /** The operation ended without a result this model treats as success. */
      readonly kind: "terminal";
      /** The summary that reported the outcome. */
      readonly summary: AnalysisOperationSummary;
      /** Which of the four non-success outcomes ended the operation. */
      readonly outcome: TerminalOutcome;
      /** Whether the server allows an explicit retry of this outcome. */
      readonly retryable: boolean;
      /** Which attempt at this intent ended, so an explicit retry counts on from it. */
      readonly attempt: number;
    };

/**
 * How a surface presents one parsed deadline.
 *
 * `counting` is a live estimate the surface can confirm on every poll; `paused` is the same instant
 * while the surface cannot confirm it, so the number is hidden rather than shown stale.
 */
export type DeadlinePresentation = "counting" | "paused";

/** Why a surface shows no countdown for the operation it is rendering. */
export type DeadlineAbsenceReason =
  /** No published instant exists: a local start, or a summary that published no member. */
  | "no_server_estimate"
  /** The summary published the member, but not as an instant this client can read. */
  | "invalid_timestamp"
  /** The operation is no longer active: its result is being read, is shown, or it decided. */
  | "not_active";

/**
 * The one deadline a surface may count down to, parsed once from the summary, or why there is none.
 *
 * `finishesAt` is the published string unchanged, so a caller can re-read or display it without
 * reformatting; `finishMs` is the same instant parsed, which is what a countdown compares against a
 * clock. `runId` names the attempt the instant belongs to, so a view can refuse a deadline that does
 * not describe the summary beside it.
 */
export type AnalysisDeadline =
  | {
      /** A published instant this surface may count down to. */
      readonly kind: "estimated";
      /** The run the instant belongs to, copied from the summary that published it. */
      readonly runId: string;
      /** The exact instant the server published, unchanged. */
      readonly finishesAt: string;
      /** The same instant in milliseconds since the epoch, or the parse would have failed. */
      readonly finishMs: number;
      /** Whether the surface may count down now or must pause while it cannot confirm. */
      readonly presentation: DeadlinePresentation;
    }
  | {
      /** There is no countdown to render for this operation. */
      readonly kind: "none";
      /** Why there is none, so a caller can tell "not yet" from "never again". */
      readonly reason: DeadlineAbsenceReason;
    };

/** Titles used inside sentences, keyed by the operation kind. */
const KIND_TITLES: Readonly<Record<AnalysisKind, string>> = {
  job: "job advert analysis",
  review: "review analysis",
};

/** Noun phrases a sentence uses for one stage; each completes "The … is …". */
const STEP_PARTS: Readonly<Record<StepStage, string>> = {
  job: "job advert analysis",
  candidate: "experience analysis",
  gaps: "gap analysis",
};

/** Predicate each recorded phase contributes to a sentence about one stage. */
const PHASE_TEXTS: Readonly<Record<StepPhase, string>> = {
  queued: "queued",
  loading_inputs: "loading its pinned inputs",
  requesting_model: "waiting for the model",
  validating: "checking the answer",
  committing: "recording the result",
  ready: "finished",
};

/** Sentence a status read failure announces; one sentence, so a flapping poll repeats nothing. */
const RECONNECTING_SENTENCE =
  "Progress could not be read from the server, so this page is reconnecting. The analysis itself " +
  "is unchanged.";

/**
 * Builds the state a screen shows immediately after an analysis is activated.
 * @param analysisKind Which analysis was asked for.
 * @param intentKey Identity of the intent, from `intentKeyOf` or the caller's own pinned selection.
 * @param startedAt Instant the attempt started; used for the coarse elapsed label only.
 * @param attempt Which attempt this is, 1 by default; a caller continuing a count passes its own.
 * @returns The local pending state, with no summary attached.
 */
export function startAnalysis(
  analysisKind: AnalysisKind,
  intentKey: string,
  startedAt: string,
  attempt = 1,
): AnalysisProgressState {
  return { kind: "local_pending", analysisKind, intentKey, startedAt, attempt };
}

/**
 * Derives the intent key of an operation from the inputs its summary pinned.
 *
 * The key covers the kind and every exact source version, so two operations with the same key asked
 * the same thing. It is display- and retry-side identity only: the server's replay receipt remains
 * the authority on whether two requests are one attempt.
 * @param summary The summary whose pinned inputs identify the intent.
 * @returns A deterministic key, for example `job|source:…@3`.
 */
export function intentKeyOf(summary: AnalysisOperationSummary): string {
  const pins = summary.inputs.map((input) => `${input.source_id}@${String(input.version)}`);
  return [summary.kind, ...pins].join("|");
}

/**
 * Returns the summary the state currently holds, if any.
 * @param state Any progress state.
 * @returns The summary, or null for a local start and for a reconnection that never read one.
 */
export function currentSummary(state: AnalysisProgressState): AnalysisOperationSummary | null {
  return state.kind === "local_pending" ? null : state.summary;
}

/**
 * Reads the one deadline the operation in hand may count down to.
 *
 * The instant is read from the summary this state already holds and is never inferred: a local start
 * has no server summary yet, a decided operation is not counting anything, and a result being read
 * has already handed over to its own content. A summary that published no member, or one whose
 * member this client cannot parse, reports that reason instead of an invented time. The parse is the
 * whole calculation, so the answer depends on the summary alone and not on how many polls happened.
 * @param state Any progress state.
 * @returns The parsed deadline with its presentation, or the reason there is none.
 */
export function deadlineOf(state: AnalysisProgressState): AnalysisDeadline {
  switch (state.kind) {
    case "local_pending":
      return { kind: "none", reason: "no_server_estimate" };
    case "durable":
      return publishedDeadline(state.summary, "counting");
    case "reconnecting":
      // The kept summary is still the last thing the server said, so the instant is the same one;
      // only its presentation changes, because an unconfirmed estimate is not worth counting.
      return state.summary === null
        ? { kind: "none", reason: "no_server_estimate" }
        : publishedDeadline(state.summary, "paused");
    case "result_loading":
    case "ready":
    case "terminal":
      return { kind: "none", reason: "not_active" };
  }
}

/**
 * Reports the countdown a surface renders beside one summary, or null when it renders none.
 *
 * This is the surface's own gate, and it proves the two facts a prop pair can contradict: the
 * deadline must name the run the summary belongs to, and that run must still be active. A caller
 * that hands a stale instant beside a newer summary, or keeps an instant while the operation is
 * decided or handing over its result, gets no countdown rather than a wrong one.
 * @param deadline The parsed deadline a caller derived from its state.
 * @param summary The summary the same surface is rendering.
 * @returns The instant to count down to and how to present it, or null for no countdown.
 */
export function deadlineForSummary(
  deadline: AnalysisDeadline,
  summary: AnalysisOperationSummary,
): { readonly finishesAt: string; readonly presentation: DeadlinePresentation } | null {
  if (deadline.kind !== "estimated") {
    return null;
  }
  if (deadline.runId !== summary.run_id) {
    return null;
  }
  if (summary.state !== "queued" && summary.state !== "running") {
    return null;
  }
  return { finishesAt: deadline.finishesAt, presentation: deadline.presentation };
}

/**
 * Parses the optional instant one summary published, or says why it cannot be counted down to.
 * @param summary The summary to read; already the operation this surface renders.
 * @param presentation Whether the surface can confirm the instant right now.
 * @returns The parsed deadline, or the reason there is none.
 */
function publishedDeadline(
  summary: AnalysisOperationSummary,
  presentation: DeadlinePresentation,
): AnalysisDeadline {
  const published = summary.estimated_finish_at;
  if (published === null || published === undefined) {
    return { kind: "none", reason: "no_server_estimate" };
  }
  const finishMs = Date.parse(published);
  if (!Number.isFinite(finishMs)) {
    return { kind: "none", reason: "invalid_timestamp" };
  }
  return {
    kind: "estimated",
    runId: summary.run_id,
    finishesAt: published,
    finishMs,
    presentation,
  };
}

/**
 * Applies one status summary to the current state.
 *
 * A summary of another run, or of another kind of analysis than the one a local start asked for, is
 * not this operation and changes nothing. A summary that is not newer than the one already applied
 * changes nothing either, which is what makes a duplicated or out-of-order poll harmless; the one
 * exception is a reconnection, where a reread of the same revision proves the read works again and
 * therefore resolves the state. A rendered result is final for its run, so `ready` accepts no
 * further summary and a late poll cannot replace what is already on screen.
 *
 * The mapping itself is the server's: `queued` and `running` are durable, `complete` becomes
 * `result_loading` (never `ready`), and `partial`, `needs_input`, `failed` and `interrupted` become
 * terminal with their own retryability.
 * @param state State to move from.
 * @param summary Summary the status route published.
 * @returns The next state, or `state` itself when the summary is foreign or not newer.
 */
export function applySummary(
  state: AnalysisProgressState,
  summary: AnalysisOperationSummary,
): AnalysisProgressState {
  if (state.kind === "ready") {
    // The result is already rendered for this run; nothing a poll says may take it away.
    return state;
  }
  if (state.kind === "local_pending" && summary.kind !== state.analysisKind) {
    return state;
  }
  const applied = currentSummary(state);
  if (applied !== null) {
    if (applied.run_id !== summary.run_id) {
      return state;
    }
    if (summary.revision < applied.revision) {
      return state;
    }
    if (summary.revision === applied.revision && state.kind !== "reconnecting") {
      // Idempotent for the same revision: the same document read again is not new information.
      return state;
    }
  }
  return stateOfSummary(summary, state.attempt);
}

/**
 * Reports that one status read failed, without failing the operation.
 *
 * The last summary is kept, so a view still knows what the server last said, and the state becomes
 * `reconnecting` with the read's own code and retryability. A ready state is left untouched: a late
 * poll cannot un-ready a rendered result. The attempt the state belongs to is kept, so a reconnection
 * followed by an explicit retry counts on from the attempt that failed rather than restarting.
 * @param state State to move from.
 * @param failure What the failed read reported.
 * @returns The reconnecting state, or `state` when it is already ready.
 */
export function statusReadFailed(
  state: AnalysisProgressState,
  failure: StatusReadFailure,
): AnalysisProgressState {
  if (state.kind === "ready") {
    return state;
  }
  return {
    kind: "reconnecting",
    summary: currentSummary(state),
    failure: { code: failure.code, retryable: failure.retryable },
    // Which attempt this connection belongs to, not a count of failures: the client owns backoff.
    attempt: state.attempt,
  };
}

/**
 * Starts an explicit retry, and only where the server allows one.
 *
 * A retry is the learner activating a control, so this function never runs by itself: it is
 * reachable from a terminal outcome the server marked retryable and from a reconnection, and from
 * nowhere else. The intent is preserved — the same kind and the same pinned-input key — so a retry
 * asks the same question rather than a new one, and the attempt counts on from the one that ended.
 * A reconnection that never read a summary has no intent to re-ask, so the caller rereads status
 * instead of starting an attempt.
 * @param state State to move from.
 * @param startedAt Instant the retry starts, used for the coarse elapsed label.
 * @returns A new local pending state, or `state` when a retry is not offered here.
 */
export function retryRequested(
  state: AnalysisProgressState,
  startedAt: string,
): AnalysisProgressState {
  const summary = currentSummary(state);
  const offered =
    summary !== null &&
    (state.kind === "reconnecting" || (state.kind === "terminal" && state.retryable));
  if (!offered) {
    return state;
  }
  return {
    kind: "local_pending",
    analysisKind: summary.kind,
    intentKey: intentKeyOf(summary),
    startedAt,
    attempt: state.attempt + 1,
  };
}

/**
 * Attaches the summary a retry's start returned.
 *
 * The accepted answer to a retry is a `queued` summary for the same kind of analysis: the server
 * committed a new attempt and pinned its inputs. Anything else — a summary for another kind, or one
 * that already reports an outcome — is not a start receipt and leaves the pending state alone, so a
 * pending screen is never silently turned into a result.
 * @param state State to move from, expected to be the retry's local pending state.
 * @param summary Summary the start route returned.
 * @returns The durable state, or `state` when the summary is not that start's receipt.
 */
export function retryAccepted(
  state: AnalysisProgressState,
  summary: AnalysisOperationSummary,
): AnalysisProgressState {
  if (state.kind !== "local_pending") {
    return state;
  }
  if (summary.kind !== state.analysisKind || summary.state !== "queued") {
    return state;
  }
  return { kind: "durable", summary, attempt: state.attempt };
}

/**
 * Records that the result of a complete operation was read.
 *
 * This is the only way a state becomes `ready`. The read's identifier must equal the summary's
 * `result_run_id`, or its `run_id` when the summary names no separate result, so a document for
 * another run can never be presented as this operation's result. A mismatch, a call from any state
 * other than `result_loading`, or an empty identifier leaves the state unchanged.
 * @param state State to move from.
 * @param resultRunId Result identifier the detail read returned.
 * @returns The ready state, or `state` unchanged.
 */
export function resultLoaded(
  state: AnalysisProgressState,
  resultRunId: string,
): AnalysisProgressState {
  if (state.kind !== "result_loading") {
    return state;
  }
  const expected = state.summary.result_run_id ?? state.summary.run_id;
  if (resultRunId !== expected) {
    return state;
  }
  return { kind: "ready", summary: state.summary, resultRunId, attempt: state.attempt };
}

/**
 * Lists the steps one summary published, in the fixed order.
 *
 * A stage the summary does not name is not listed at all, because an absent key means the stage does
 * not apply to that operation. A published step that is `pending` or `skipped` is listed with that
 * state, so a screen can say the step did not run instead of leaving a hole.
 * @param summary Summary to read.
 * @returns The published rows, `job`, `candidate`, `gaps`, in that order.
 */
export function stepRows(summary: AnalysisOperationSummary): readonly AnalysisStepRow[] {
  const rows: AnalysisStepRow[] = [];
  for (const stage of STEP_STAGES) {
    const step = summary.steps[stage];
    if (step !== undefined) {
      rows.push({ stage, step });
    }
  }
  return rows;
}

/**
 * Reports whether the gap analysis may start for this operation.
 *
 * Only two committed results authorise it: both of a review's job and candidate steps must have
 * reached `complete`. A `partial` or `needs_input` outcome, a failed or interrupted step, and a step
 * that is still running or was skipped all answer false, because the gap call reads two committed
 * results and nothing else.
 * @param summary Summary to read.
 * @returns True only when `job` and `candidate` are both `complete`.
 */
export function gapAllowed(summary: AnalysisOperationSummary): boolean {
  const job = summary.steps.job;
  const candidate = summary.steps.candidate;
  return (
    job !== undefined &&
    candidate !== undefined &&
    job.state === "complete" &&
    candidate.state === "complete"
  );
}

/**
 * Writes the one polite sentence a live region announces for the current milestone.
 *
 * The sentence follows the server's own facts: the local start, a queued operation, the phase the
 * server recorded for a step, the result read, a rendered result, a decided outcome, or a
 * reconnection. A phase the server did not record is never announced, so a skipped or pending stage
 * is never described as finished, and no sentence states a proportion of the work.
 *
 * Deduplication is the caller's one remembered value: pass the sentence last announced and this
 * returns null when the milestone has not moved. The same run at the same revision in the same phase
 * therefore produces one sentence, however many polls report it.
 * @param state Any progress state.
 * @param announced The sentence last announced, or null before anything has been announced.
 * @returns The sentence to announce, or null when this milestone was already announced.
 */
export function announcementFor(
  state: AnalysisProgressState,
  announced: string | null = null,
): string | null {
  const sentence = milestoneSentence(state);
  return sentence === announced ? null : sentence;
}

/**
 * Formats how long an attempt has been running, coarsely and without any estimate.
 *
 * The label reports elapsed wall-clock time only: under a minute is stated as such, and minutes and
 * hours are truncated. A clock that reports an earlier instant than the start, or a start that
 * cannot be parsed, yields the shortest label rather than a negative duration. Nothing here is a
 * percentage, a rate or a prediction of when the work will finish.
 * @param startedAt Instant the attempt started, as the caller recorded it.
 * @param now The current instant, injected so this function stays pure.
 * @returns A label such as `Working for 1m 20s`.
 */
export function elapsedLabel(startedAt: string, now: Date): string {
  const started = Date.parse(startedAt);
  if (Number.isNaN(started)) {
    return "Working for less than a minute";
  }
  const seconds = Math.max(0, Math.floor((now.getTime() - started) / 1000));
  if (seconds < 60) {
    return "Working for less than a minute";
  }
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) {
    return `Working for ${String(minutes)}m ${String(seconds % 60)}s`;
  }
  return `Working for ${String(Math.floor(minutes / 60))}h ${String(minutes % 60)}m`;
}

/**
 * Maps a summary onto the state its own operation state stands for.
 * @param summary Summary to read.
 * @param attempt The attempt at this intent the summary belongs to.
 * @returns The durable, result-loading or terminal state for that summary.
 */
function stateOfSummary(
  summary: AnalysisOperationSummary,
  attempt: number,
): AnalysisProgressState {
  switch (summary.state) {
    case "queued":
    case "running":
      return { kind: "durable", summary, attempt };
    case "complete":
      // Complete is not ready: the result must be read and matched before it is presented.
      return { kind: "result_loading", summary, attempt };
    case "partial":
    case "needs_input":
    case "failed":
    case "interrupted":
      return {
        kind: "terminal",
        summary,
        outcome: summary.state,
        retryable: summary.retryable,
        attempt,
      };
  }
}

/**
 * Lists the steps whose recorded phase should be announced, in the fixed order.
 *
 * Only a step the server reports as `running` or `queued`, with a phase it actually recorded, is
 * eligible. A phase of `ready` is excluded because a finished step is announced by the operation
 * state that belongs to it, never by a phase a skipped or pending step never reached.
 * @param summary Summary to read.
 * @returns The eligible rows, in the fixed order.
 */
function reportingSteps(summary: AnalysisOperationSummary): readonly AnalysisStepRow[] {
  return stepRows(summary).filter(
    (row) =>
      (row.step.state === "running" || row.step.state === "queued") &&
      row.step.phase !== null &&
      row.step.phase !== "ready",
  );
}

/**
 * Writes the sentence for one milestone, without the deduplication the caller applies.
 * @param state Any progress state.
 * @returns The sentence for that milestone.
 */
function milestoneSentence(state: AnalysisProgressState): string {
  switch (state.kind) {
    case "local_pending": {
      const subject = KIND_TITLES[state.analysisKind];
      return state.attempt > 1 ? `Trying the ${subject} again.` : `Starting the ${subject}.`;
    }
    case "durable": {
      const subject = KIND_TITLES[state.summary.kind];
      if (state.summary.state === "queued") {
        return `The ${subject} is queued and has not started yet.`;
      }
      return (
        phaseSentence(state.summary) ??
        `The ${subject} is running and no step has reported a phase yet.`
      );
    }
    case "reconnecting":
      return RECONNECTING_SENTENCE;
    case "result_loading":
      return `The ${KIND_TITLES[state.summary.kind]} finished; reading its saved result now.`;
    case "ready":
      return `The ${KIND_TITLES[state.summary.kind]} result is ready and shown below.`;
    case "terminal":
      return terminalSentence(state.summary.kind, state.outcome);
  }
}

/**
 * Writes the sentence naming the phase the server recorded for a running operation.
 *
 * Every published step that reports the same phase is named together, so two steps running at once
 * read as one sentence rather than two competing announcements.
 * @param summary A running summary.
 * @returns The sentence, or null when no step reports a phase.
 */
function phaseSentence(summary: AnalysisOperationSummary): string | null {
  const reporting = reportingSteps(summary);
  const first = reporting[0];
  if (first === undefined || first.step.phase === null) {
    return null;
  }
  const phase = first.step.phase;
  const parts = reporting
    .filter((row) => row.step.phase === phase)
    .map((row) => STEP_PARTS[row.stage]);
  const subject = listPhrase(parts);
  return `The ${subject} ${parts.length === 1 ? "is" : "are"} ${PHASE_TEXTS[phase]}.`;
}

/**
 * Writes the sentence for a decided, non-success outcome.
 * @param kind Which analysis ended.
 * @param outcome The outcome the server recorded.
 * @returns The sentence to announce.
 */
function terminalSentence(kind: AnalysisKind, outcome: TerminalOutcome): string {
  const subject = KIND_TITLES[kind];
  switch (outcome) {
    case "partial":
      return `The ${subject} stopped with a partial result. It is not complete.`;
    case "needs_input":
      return `The ${subject} needs input before it can finish.`;
    case "failed":
      return `The ${subject} failed and committed no result.`;
    case "interrupted":
      return `The ${subject} was interrupted before it finished.`;
  }
}

/**
 * Joins noun phrases into one English list.
 * @param parts The phrases, in order.
 * @returns One phrase, two joined with `and`, or three or more with commas and `and`.
 */
function listPhrase(parts: readonly string[]): string {
  if (parts.length <= 1) {
    return parts[0] ?? "";
  }
  const last = parts[parts.length - 1] ?? "";
  return `${parts.slice(0, -1).join(", ")} and ${last}`;
}
