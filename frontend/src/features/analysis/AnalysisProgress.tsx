/*
 * The shared progress view of one durable analysis operation (checklist INF-B03).
 *
 * It renders what the server's own summary states and nothing it does not: the stage that is running
 * is named in the learner's words, the published steps are listed in their fixed order with one
 * marked current, and the operation's kind names the work when no published step occupies a stage.
 * There is no percentage, no fraction, no bar and no estimate, because the published states are
 * indeterminate; the only progress signal is the stage the server recorded.
 *
 * One polite live region carries the milestone sentence. The sentence is derived from the current
 * stage and its recorded phase, and the component keeps the last sentence it announced: a repeat poll
 * of the same stage produces the same sentence, so React updates no text and a screen reader hears
 * nothing again. A changed stage replaces the sentence once.
 *
 * Nothing here animates and nothing here moves focus. The current step is named in words and marked
 * with a badge, so `prefers-reduced-motion` needs no special case, and the only focusable element is
 * the explicit retry, offered from a retryable terminal summary and from nowhere else. No retry ever
 * begins by itself: `onRetry` is the learner's own activation.
 */
import { useState } from "react";
import type { JSX } from "react";
import { STEP_STAGES, stepRows } from "./analysisProgress";
import type {
  AnalysisKind,
  AnalysisOperationSummary,
  AnalysisStep,
  OperationState,
  StepPhase,
  StepStage,
} from "./analysisProgress";
import styles from "./AnalysisProgress.module.css";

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
};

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
 * expects and the sentence a reopening hint uses.
 * @returns The labelled progress region.
 */
export function AnalysisProgress({
  summary,
  onRetry,
  retrying,
  stages,
  runningHint,
}: AnalysisProgressProps): JSX.Element {
  const listed = listedSteps(summary, stages);
  const current = currentStageOf(summary);
  const sentence = sentenceFor(summary);
  const [announced, setAnnounced] = useState(sentence);
  if (sentence !== announced) {
    // One announcement per milestone: the changed sentence replaces the old one during this render,
    // and a repeat poll derives the same sentence again, so no text changes and nothing is re-read.
    setAnnounced(sentence);
  }
  const inProgress = summary.state === "queued" || summary.state === "running";
  const busy = inProgress || retrying === true;
  const retryOffered =
    onRetry !== undefined && summary.retryable && isTerminalState(summary.state);

  return (
    <section aria-busy={busy} aria-label="Analysis progress" className={styles.panel}>
      <p className={styles.status} role="status">
        {announced}
      </p>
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
