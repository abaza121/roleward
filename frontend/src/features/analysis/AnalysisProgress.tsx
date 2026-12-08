/*
 * The shared progress view of one durable analysis operation (checklist INF-B03, UX-14).
 *
 * It renders what the server's own summary states and nothing it does not: the stage that is running
 * is named in the learner's words, the published steps are listed in their fixed order with one
 * marked current, and the operation's kind names the work when no published step occupies a stage.
 * There is no percentage, no fraction and no bar, because the published states are indeterminate; the
 * stage the server recorded and, when the server published one, its absolute finish instant are the
 * only two progress signals.
 *
 * **One estimate per attempt.** A countdown is rendered only from a deadline the model already
 * declared eligible for this operation (`deadlineOf`), and only while that deadline names the run
 * this summary belongs to and that run is still active. So a caller that keeps an instant beside a
 * newer summary, or beside a decided operation, hands over nothing to render; a local start, a
 * summary that published no instant and a result being read all show no countdown. The number is the
 * countdown component's own one-second redraw of that instant, so this surface still reads no clock
 * of its own and never measures a poll.
 *
 * One polite live region carries the milestone sentence. The sentence is derived from the current
 * stage and its recorded phase, and the component keeps the last sentence it announced: a repeat poll
 * of the same stage produces the same sentence, so React updates no text and a screen reader hears
 * nothing again. A changed stage replaces the sentence once, and the countdown's own live region
 * announces an overdue or paused estimate once rather than once per second.
 *
 * The one motion is the handoff into a committed result: when the server's summary becomes
 * `complete`, the countdown stops and the panel rises 4 px into place once. That animation is
 * presentation only — it starts from a legible opacity, it never hides or defers text, it moves no
 * focus and nothing waits for it to finish — and a reader who asks for reduced motion, or whose
 * browser has no animation API, reads the result on the same frame. The current step is named in
 * words and marked with a badge, so no state depends on that motion, and the only focusable element
 * is the explicit retry, offered from a retryable terminal summary and from nowhere else.
 */
import { useEffect, useRef, useState } from "react";
import type { JSX } from "react";
import { useMediaQuery } from "../../components/useMediaQuery";
import { AnalysisCountdown } from "./AnalysisCountdown";
import type { AnalysisCountdownStatus } from "./AnalysisCountdown";
import { STEP_STAGES, deadlineForSummary, stepRows } from "./analysisProgress";
import type {
  AnalysisDeadline,
  AnalysisKind,
  AnalysisOperationSummary,
  AnalysisStep,
  OperationState,
  StepPhase,
  StepStage,
} from "./analysisProgress";
import styles from "./AnalysisProgress.module.css";

/** The accessible name of the one estimate this surface renders, so it is findable as a unit. */
const DEADLINE_LABEL = "Remaining time";

/** The query a reader's reduced-motion preference answers, read before anything animates. */
const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/** How long the one handoff motion lasts; no text, focus or action waits for it. */
const HANDOFF_DURATION_MS = 220;

/**
 * The handoff's two frames: a 4 px rise and a fade from a legible start.
 *
 * The first frame is not transparent because the result is readable the frame it appears; the motion
 * only tells the reader that the estimate handed over, and a reader who cannot see it still learns
 * the outcome from the sentence and the steps.
 */
const HANDOFF_KEYFRAMES: readonly Keyframe[] = [
  { opacity: 0.7, transform: "translateY(0.25rem)" },
  { opacity: 1, transform: "none" },
];

/** What each stage is called in the learner's own words; no enum or code name is ever rendered. */
const STAGE_LABELS: Readonly<Record<StepStage, string>> = {
  job: "The advert",
  candidate: "Your experience",
  gaps: "The gap analysis",
};

/** What each analysis is called when no published step names the current stage. */
const KIND_SUBJECTS: Readonly<Record<AnalysisKind, string>> = {
  job: "The advert analysis",
  review: "The review",
};

/** The predicate a recorded phase contributes to a sentence about one stage. */
const PHASE_TEXTS: Readonly<Record<StepPhase, string>> = {
  queued: "queued",
  loading_inputs: "loading its pinned inputs",
  requesting_model: "waiting for the model",
  validating: "checking the answer",
  committing: "recording the result",
  ready: "finished",
};

/** The predicate a stage the server has not published reads with; it is never completion. */
const UNKNOWN_STEP = "is unknown: the server has not reported this stage";

/** The in-progress hint a caller gets when it passes none of its own. */
const DEFAULT_RUNNING_HINT =
  "This analysis keeps running on the server if you close the page; reopening the goal reads " +
  "the same operation rather than starting another one.";

/** Props of the shared progress view. */
export type AnalysisProgressProps = {
  /** The operation summary the status route published, unchanged. */
  readonly summary: AnalysisOperationSummary;
  /**
   * The learner's explicit retry of a retryable outcome.
   *
   * Omitted by a caller that does not offer one; the control is rendered only when this is passed and
   * the summary itself reports the outcome as retryable. Nothing is ever retried without this call.
   */
  readonly onRetry?: () => void;
  /** Whether that explicit retry is in flight, which disables its control until it answers. */
  readonly retrying?: boolean;
  /**
   * Stages the caller expects this operation to publish, in addition to those it did.
   *
   * A caller that knows which stages its operation must report — a review always reports the advert,
   * the experience and the gap stage — passes them so a stage the server has not published yet reads
   * as an explicit unknown instead of disappearing from the list. The list is bounded to the three
   * published stages and keeps their fixed order; a stage the summary does publish is rendered from
   * the step exactly as it is without this prop.
   */
  readonly stages?: readonly StepStage[];
  /**
   * What reopening the surface reads, shown while the operation is in progress.
   *
   * Omitted by a caller whose surface is the goal page; a review passes its own sentence so the hint
   * never sends the reader to another page.
   */
  readonly runningHint?: string;
  /**
   * The parsed deadline of this operation, from `deadlineOf`.
   *
   * Omitted by a caller whose surface has no estimate to show, which renders no countdown at all.
   * The surface still proves the deadline describes what it renders: an instant naming another run,
   * or one beside an operation that stopped being active, is ignored rather than displayed.
   */
  readonly deadline?: AnalysisDeadline;
  /**
   * Reads the current wall-clock time in milliseconds since the epoch, for the countdown.
   *
   * Defaults to `Date.now` inside the countdown. A test injects a controllable clock, so every value
   * it asserts is exact and no assertion depends on the machine's clock.
   */
  readonly now?: () => number;
};

/**
 * Reports whether one operation state is still being written by the server.
 * @param state The state a summary published.
 * @returns True for `queued` and `running`, the only two states that can count down.
 */
function isActiveState(state: OperationState): boolean {
  return state === "queued" || state === "running";
}

/**
 * Pairs a caller's deadline with the countdown this surface reports for it.
 *
 * The model decides eligibility and presentation; this only translates them into the two facts the
 * countdown component asks for. A deadline for another run, or one beside an operation that is no
 * longer active, produces no countdown, so a surface renders at most one estimate per attempt.
 * @param deadline The parsed deadline, or undefined when the caller has none.
 * @param summary The summary this surface renders.
 * @returns The instant to count down to and the countdown's state, or null for no countdown.
 */
function countdownOf(
  deadline: AnalysisDeadline | undefined,
  summary: AnalysisOperationSummary,
): { readonly finishesAt: string; readonly status: AnalysisCountdownStatus } | null {
  const shown = deadline === undefined ? null : deadlineForSummary(deadline, summary);
  if (shown === null) {
    return null;
  }
  return {
    finishesAt: shown.finishesAt,
    status: shown.presentation === "counting" ? "active" : "reconnecting",
  };
}

/**
 * Reports whether one published state ends the operation without a presentable result.
 * @param state State a summary or a step published.
 * @returns True for the four non-success outcomes.
 */function isTerminalState(state: OperationState | string): boolean {
  return (
    state === "partial" ||
    state === "needs_input" ||
    state === "failed" ||
    state === "interrupted"
  );
}

/**
 * Writes the predicate that completes a sentence about one published step.
 *
 * The words are read from the step's own state and, while it runs, from the phase the server
 * recorded. A step that never recorded a phase is described as running rather than given one, so a
 * skipped, pending or unphased step is never announced as finished.
 * @param step The step exactly as the summary published it.
 * @returns Words that follow the stage's name, for example `is waiting for the model`.
 */
function predicateOfStep(step: AnalysisStep): string {
  switch (step.state) {
    case "pending":
      return "has not started";
    case "queued":
      return "is queued";
    case "running":
      return step.phase === null || step.phase === "queued"
        ? "is running"
        : `is ${PHASE_TEXTS[step.phase]}`;
    case "complete":
      return "has finished";
    case "partial":
      return "stopped with a partial result";
    case "needs_input":
      return "needs your input";
    case "failed":
      return "failed";
    case "interrupted":
      return "was interrupted";
    case "skipped":
      return "was skipped";
  }
}

/** One rendered row: a step the server published, or a stage the caller expects and it did not. */
type ListedStep = {
  /** Which stage this row is. */
  readonly stage: StepStage;
  /** The published step, or null when the server has not reported this stage. */
  readonly step: AnalysisStep | null;
};

/**
 * Lists the rows this render shows, in the fixed stage order.
 *
 * Without `stages` the list is exactly what the summary published, because an absent stage then means
 * the operation has no such stage. With `stages` the caller's list is bounded to the three published
 * stages and every listed stage appears: a stage the summary does not publish is carried with a null
 * step, so the caller's own stages read as an unknown stage rather than as one that finished.
 * @param summary The operation summary to read.
 * @param stages Stages the caller expects, or undefined to list only what was published.
 * @returns One entry per rendered row.
 */
function listedSteps(
  summary: AnalysisOperationSummary,
  stages: readonly StepStage[] | undefined,
): readonly ListedStep[] {
  if (stages === undefined) {
    return stepRows(summary).map((row) => ({ stage: row.stage, step: row.step }));
  }
  return STEP_STAGES.filter((stage) => stages.includes(stage)).map((stage) => ({
    stage,
    step: summary.steps[stage] ?? null,
  }));
}

/**
 * Writes the predicate that completes a sentence about a summary with no current step.
 * @param state The operation state the summary published.
 * @returns Words that follow the analysis's name.
 */
function predicateOfState(state: OperationState): string {
  switch (state) {
    case "queued":
      return "is queued";
    case "running":
      return "is running";
    case "complete":
      return "has finished";
    case "partial":
      return "stopped with a partial result";
    case "needs_input":
      return "needs your input";
    case "failed":
      return "failed";
    case "interrupted":
      return "was interrupted";
  }
}

/**
 * Finds the one stage the operation is currently at.
 *
 * A stage is current while its step runs, and a queued step is current until a running one exists. A
 * decided operation marks the step that decided it, so the failure is named where it happened; a
 * completed operation marks no stage, because every published step has finished.
 * @param summary The operation summary to read.
 * @returns The current stage, or null when none is current.
 */
function currentStageOf(summary: AnalysisOperationSummary): StepStage | null {
  const rows = stepRows(summary);
  const live =
    rows.find((row) => row.step.state === "running") ??
    rows.find((row) => row.step.state === "queued");
  if (live !== undefined) {
    return live.stage;
  }
  if (!isTerminalState(summary.state)) {
    return null;
  }
  const decided =
    rows.find((row) => row.step.state === summary.state) ??
    rows.find((row) => isTerminalState(row.step.state));
  return decided?.stage ?? null;
}

/**
 * Writes the one sentence the live region announces for the current milestone.
 * The sentence names the current stage and its recorded phase, or the operation as a whole when no
 * published step occupies a stage. Every state and phase is decoded into words here, so the live
 * region never reads out an enum and never states a proportion of the work.
 * @param summary The operation summary to read.
 * @returns The sentence for this milestone.
 */
function sentenceFor(summary: AnalysisOperationSummary): string {
  const current = currentStageOf(summary);
  if (current !== null) {
    const row = stepRows(summary).find((candidate) => candidate.stage === current);
    if (row !== undefined) {
      return `${STAGE_LABELS[row.stage]} ${predicateOfStep(row.step)}.`;
    }
  }
  return `${KIND_SUBJECTS[summary.kind]} ${predicateOfState(summary.state)}.`;
}

/**
 * Renders one durable operation's indeterminate progress, its published steps and its retry.
 *
 * The region is a labelled `section`, so it is reachable by name without adding a heading level the
 * surrounding page would have to accommodate. `aria-busy` is set exactly while the server's state is
 * still in progress; a decided operation reports that it is no longer busy. Every stage either reads
 * from the step the server published for it or, when the caller names the stages it expects, as an
 * explicit unknown — never as completion.
 * @param props The summary, the optional explicit retry, its in-flight flag, the stages the caller
 * expects, the sentence a reopening hint uses, the parsed deadline and the clock.
 * @returns The labelled progress region.
 */
export function AnalysisProgress({
  summary,
  onRetry,
  retrying,
  stages,
  runningHint,
  deadline,
  now,
}: AnalysisProgressProps): JSX.Element {
  const listed = listedSteps(summary, stages);
  const current = currentStageOf(summary);
  const sentence = sentenceFor(summary);
  const countdown = countdownOf(deadline, summary);
  const reducedMotion = useMediaQuery(REDUCED_MOTION_QUERY);
  const panel = useRef<HTMLElement | null>(null);
  const previousState = useRef<OperationState>(summary.state);
  // The handoff is the transition into a committed result, which is when the estimate stops and the
  // validated result takes the page over. It runs after that commit, so the result is already on
  // screen and nothing waits for the motion; a surface that opens already decided has nothing to
  // hand over and therefore does not animate on its first render. The previous state is read in an
  // effect rather than during render because it is a record of the last commit, not a render input.
  useEffect(() => {
    const previous = previousState.current;
    previousState.current = summary.state;
    if (!isActiveState(previous) || summary.state !== "complete") {
      return undefined;
    }
    const element = panel.current;
    if (reducedMotion || element === null || typeof element.animate !== "function") {
      // A browser without the animation API, and a reader who asked for reduced motion, reach the
      // same end state on the same frame.
      return undefined;
    }
    const motion = element.animate([...HANDOFF_KEYFRAMES], {
      duration: HANDOFF_DURATION_MS,
      easing: "ease-out",
      iterations: 1,
    });
    return () => {
      motion.cancel();
    };
  }, [summary.state, reducedMotion]);
  const [announced, setAnnounced] = useState(sentence);
  if (sentence !== announced) {
    // One announcement per milestone: the changed sentence replaces the old one during this render,
    // and a repeat poll derives the same sentence again, so no text changes and nothing is re-read.
    setAnnounced(sentence);
  }
  const inProgress = isActiveState(summary.state);
  const busy = inProgress || retrying === true;
  const retryOffered =
    onRetry !== undefined && summary.retryable && isTerminalState(summary.state);

  return (
    <section
      aria-busy={busy}
      aria-label="Analysis progress"
      className={styles.panel}
      ref={panel}
    >
      <p className={styles.status} role="status">
        {announced}
      </p>
      {countdown === null ? null : (
        <div aria-label={DEADLINE_LABEL} className={styles.deadline} role="group">
          <AnalysisCountdown
            finishesAt={countdown.finishesAt}
            now={now}
            status={countdown.status}
          />
        </div>
      )}
      {listed.length === 0 ? (
        <p className={styles.hint}>
          The server has published no stage for this operation yet, so this page names no stage.
        </p>
      ) : (
        <ol className={styles.steps}>
          {listed.map((row) => (
            <li
              aria-current={row.stage === current ? "step" : undefined}
              className={styles.step}
              key={row.stage}
            >
              <span className={styles.stepLabel}>{STAGE_LABELS[row.stage]}</span>{" "}
              <span className={styles.stepState}>
                {row.step === null ? UNKNOWN_STEP : predicateOfStep(row.step)}
              </span>
              {row.stage === current && busy ? (
                <span className={styles.badge}>In progress</span>
              ) : null}
            </li>
          ))}
        </ol>
      )}
      {retryOffered ? (
        <div className={styles.actions}>
          <button
            className={styles.button}
            disabled={retrying === true}
            onClick={onRetry}
            type="button"
          >
            Try again
          </button>
        </div>
      ) : null}
      {inProgress ? <p className={styles.hint}>{runningHint ?? DEFAULT_RUNNING_HINT}</p> : null}
    </section>
  );
}
