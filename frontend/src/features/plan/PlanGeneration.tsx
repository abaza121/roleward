/**
 * The generation region of the plan page: the action, the version it states and every answer.
 *
 * **The version is the one the page read.** The button submits the journey version the page's own
 * journey read returned, so a plan is never planned from a version typed into this region or
 * remembered from an earlier screen. The region displays that version beside the action, because a
 * stale refusal is a statement about it.
 *
 * **Nothing is generated on mount, on a read or on a timer.** The only start is the one the learner
 * sends from this button, and a refused start changes only the panel below the controls: the page,
 * its empty state and the version it displays stay as they were.
 *
 * **A refusal names both versions without claiming which constraint moved.** Generation states the
 * journey's version, and the refusal reports the journey version the server holds. This region prints
 * both and says the journey's constraints changed, rather than describing the plan, which was never
 * generated. Reading the journey again is offered as a separate, explicit action.
 */
import { useCallback, useId } from "react";
import type { JSX } from "react";
import type { ApiErrorCode } from "../../api/client";
import { PlanRefusal } from "./PlanRefusal";
import type { PlanGenerationController, PlanGenerationState } from "./usePlanGeneration";
import styles from "./PlanPage.module.css";

/** Label of the control while nothing is in flight. */
const GENERATE_LABEL = "Generate a draft plan";

/** Published code the stale refusal carries, typed against the contract's closed set. */
const STALE_CODE: ApiErrorCode = "STALE_VERSION";

/** Published code the replay-key refusal carries, typed against the contract's closed set. */
const CONFLICT_CODE: ApiErrorCode = "IDEMPOTENCY_CONFLICT";

/** Props of the generation region. */
export type PlanGenerationProps = {
  /** The generation's outcome and its two actions. */
  readonly generation: PlanGenerationController;
  /** The journey version the page read, which is the version the request states. */
  readonly journeyVersion: number | null;
  /** False while the session or the journey is not available, so nothing can be sent. */
  readonly enabled: boolean;
  /** Reads the journey list again, which is the recovery a stale refusal offers. */
  readonly onReloadJourney: () => void;
};

/**
 * Renders the generate control, the version it states and the outcome of the last start.
 * @param props The generation hook, the journey version and the explicit reload action.
 * @returns The generation region.
 */
export function PlanGeneration({
  generation,
  journeyVersion,
  enabled,
  onReloadJourney,
}: PlanGenerationProps): JSX.Element {
  const headingId = useId();
  const state = generation.state;
  const busy = state.kind === "generating";
  const submitting = state.kind === "generating" ? state.journeyVersion : null;

  const send = useCallback((): void => {
    if (journeyVersion === null) {
      // The control is disabled in this state; this guard keeps a programmatic call honest.
      return;
    }
    void generation.generate(journeyVersion);
  }, [generation, journeyVersion]);

  const outcome = renderOutcome({ state, journeyVersion, onReloadJourney, onRetry: send });

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h3 className={styles.sectionTitle} id={headingId}>
        Generate the first draft
      </h3>
      <p className={styles.note}>
        Generating plans the journey&apos;s reviewed job, experience and capacity into one draft
        version, which this page then reads as its weekly budget, the objectives it leaves uncovered
        and the prerequisite order it commits.
      </p>
      <p className={styles.note}>
        The request states the journey version this page read
        {journeyVersion === null ? "" : `, version ${String(journeyVersion)}`}. A journey whose
        constraints changed since that read is refused as stale, so a plan is never scheduled from
        capacity the journey no longer has.
      </p>
      <button className={styles.button} disabled={busy || !enabled} onClick={send} type="button">
        {submitting === null
          ? GENERATE_LABEL
          : `Generating a draft from journey version ${String(submitting)}`}
      </button>
      {submitting === null ? null : (
        <p className={styles.status} role="status">
          Generating a draft plan from journey version {submitting}. The control stays disabled until
          the server answers, and nothing is filed until the draft commits.
        </p>
      )}
      {enabled || busy ? null : (
        <p className={styles.hint}>
          The session or the journey is not available right now, so this action is disabled.
        </p>
      )}
      {outcome}
    </section>
  );
}

/**
 * Renders the one outcome the last start produced, if it produced one.
 *
 * A refusal is an alert, because it changes what the reader must do next, and every panel states
 * that nothing was filed when that is what happened. A committed start renders above the page's
 * regions instead, so it survives the collection re-read that displays the draft.
 * @param props The generation state and the two recovery actions.
 * @returns The refusal panel, or null while there is nothing to report.
 */
function renderOutcome({
  state,
  journeyVersion,
  onReloadJourney,
  onRetry,
}: {
  readonly state: PlanGenerationState;
  readonly journeyVersion: number | null;
  readonly onReloadJourney: () => void;
  readonly onRetry: () => void;
}): JSX.Element | null {
  switch (state.kind) {
    case "idle":
    case "generating":
    case "committed":
      return null;
    case "stale":
      return (
        <PlanRefusal key="stale" title="Nothing was generated: the journey moved on">
          <dl className={styles.versions}>
            <dt>Version this request asserted</dt>
            <dd>{state.expectedVersion}</dd>
            <dt>Version the server reported</dt>
            <dd>{state.actualVersion === null ? "Not reported" : state.actualVersion}</dd>
          </dl>
          <p>{state.message}</p>
          <p>
            Reported error code: <code>{STALE_CODE}</code>
          </p>
          <p>
            The journey&apos;s constraints changed after this page read them, so the server refused
            the start and filed nothing.
            {journeyVersion === null
              ? " The journey version this page displays is unchanged."
              : ` Journey version ${String(journeyVersion)} is still the one this page displays. ` +
                "This page does not replace it on its own."}
          </p>
          <p>
            Reading the journey again is a separate action. It shows what the server holds now and
            still generates nothing.
          </p>
          <div className={styles.actions}>
            <button className={styles.button} onClick={onReloadJourney} type="button">
              Reload the journey
            </button>
          </div>
        </PlanRefusal>
      );
    case "conflict":
      return (
        <PlanRefusal key="conflict" title="Nothing was generated: this request was already recorded">
          <p>{state.message}</p>
          <p>
            Reported error code: <code>{CONFLICT_CODE}</code>
          </p>
          <p>
            A replay key is bound to one request, so this key already answered a different one.
            Nothing was filed, and this page keeps the journey version it read.
          </p>
          <div className={styles.actions}>
            <button className={styles.button} onClick={onRetry} type="button">
              Start again with a new replay key
            </button>
          </div>
        </PlanRefusal>
      );
    case "failed":
      return (
        <PlanRefusal key="failed" title="The draft plan was not generated">
          <p>{state.failure.message}</p>
          {state.failure.code === null ? null : (
            <p>
              Reported error code: <code>{state.failure.code}</code>
            </p>
          )}
          <p>Nothing was filed, and the version on screen is unchanged.</p>
          <div className={styles.actions}>
            {state.failure.retryable ? (
              <button className={styles.button} onClick={onRetry} type="button">
                Try again
              </button>
            ) : null}
            <button className={styles.button} onClick={onReloadJourney} type="button">
              Reload the journey
            </button>
          </div>
        </PlanRefusal>
      );
  }
}
