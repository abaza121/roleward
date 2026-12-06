/**
 * The approval region: the acknowledgement, the approve control and every answer it can receive.
 *
 * **The version is the one on screen.** The control submits the version whose document the reader
 * just read, and the request states that version in its path and in its body, so an approval can
 * never name a version this page did not display. Nothing is approved on mount, on a read or on a
 * timer: the only activation is the one the learner sends from this region.
 *
 * **The learner's own values survive a refusal.** The acknowledgement lives in the approval hook,
 * not here, so a stale, conflicting or failed answer changes the panel below the controls and never
 * the controls themselves. A refusal offers reading the stored versions again as a separate,
 * explicit action; it never reloads over the reader's head.
 *
 * **The refusal names both versions without inventing which one.** The approval pins the draft and
 * every frozen input it froze, and the conflict reports the version of the record that moved on.
 * This region prints the version the request asserted and the version the server reported, and says
 * that either the draft or one of its pinned inputs is the one that changed — rather than claiming
 * the draft alone did.
 */
import { useCallback, useEffect, useId, useRef } from "react";
import type { JSX, ReactNode } from "react";
import type { PlanVersionSummary } from "../../api/plans";
import type { PlanApprovalController, PlanApprovalState } from "./usePlanApproval";
import styles from "./PlanPage.module.css";

/** Props of the approval region. */
export type PlanApprovalProps = {
  /** The displayed version's summary: the version the control submits and its approval state. */
  readonly summary: PlanVersionSummary;
  /** The decision's values, its outcome and its two actions. */
  readonly approval: PlanApprovalController;
  /** Reads the stored versions again, which is the recovery a refusal offers. */
  readonly onReload: () => void;
  /** False while the session or the journey is not available, so nothing can be sent. */
  readonly enabled: boolean;
};

/**
 * Renders the acknowledgement, the approve control and the outcome of the last decision.
 * @param props The displayed summary, the decision hook and the explicit reload action.
 * @returns The approval region.
 */
export function PlanApproval({
  summary,
  approval,
  onReload,
  enabled,
}: PlanApprovalProps): JSX.Element {
  const headingId = useId();
  const prefix = useId();
  const acknowledgeId = `${prefix}-acknowledge`;
  const hintId = `${prefix}-acknowledge-hint`;
  const state = approval.state;
  const busy = state.kind === "submitting";
  const isDraft = summary.approval_state === "proposed";

  const send = useCallback((): void => {
    void approval.approve(summary);
  }, [approval, summary]);

  const outcome = renderOutcome({ state, onReload, onRetry: send });

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        Approve this draft
      </h2>
      {isDraft ? (
        <>
          <p className={styles.note}>
            Approving activates version {summary.version} as the version this journey works
            through. The decision is stated against that exact version, so a version that moved on
            is refused instead of approved.
          </p>
          <div className={styles.check}>
            <input
              aria-describedby={hintId}
              checked={approval.acknowledge}
              id={acknowledgeId}
              onChange={(event) => {
                approval.setAcknowledge(event.target.checked);
              }}
              type="checkbox"
            />
            <label className={styles.checkLabel} htmlFor={acknowledgeId}>
              I have read the objectives this plan does not cover and accept them
            </label>
          </div>
          <p className={styles.hint} id={hintId}>
            The server refuses an approval that leaves a covered-by-nothing requirement
            unacknowledged. This box is the acknowledgement the decision records, and it stays as
            you set it even when the approval is refused.
          </p>
          <button
            className={styles.button}
            disabled={busy || !enabled}
            onClick={send}
            type="button"
          >
            {busy ? `Approving version ${summary.version}` : `Approve version ${summary.version}`}
          </button>
        </>
      ) : (
        <p className={styles.note}>
          Version {summary.version} is already approved, so there is no draft decision to send for
          it. An approval applies to a draft version, which is the one this page displays when the
          journey holds one.
        </p>
      )}
      {outcome}
    </section>
  );
}

/**
 * Renders the one outcome the last decision produced, if it produced one.
 *
 * A commit is a polite status; a refusal is an alert, because it changes what the reader must do
 * next. Every panel states that nothing was written when that is what happened, so a refusal can
 * never read as a partial success.
 * @param props The decision state and the two recovery actions.
 * @returns The outcome panel, or null while there is nothing to report.
 */
function renderOutcome({
  state,
  onReload,
  onRetry,
}: {
  readonly state: PlanApprovalState;
  readonly onReload: () => void;
  readonly onRetry: () => void;
}): JSX.Element | null {
  switch (state.kind) {
    case "idle":
    case "submitting":
      return null;
    case "committed":
      return (
        <div className={styles.status} role="status">
          <h3 className={styles.statusTitle}>
            Version {state.receipt.plan_version} is approved
          </h3>
          <p>
            The draft you reviewed was version {state.receipt.previous_version}, and it is now
            superseded by the approved version {state.receipt.plan_version}.
            {state.receipt.replayed
              ? " This request replayed the receipt the first attempt committed, so nothing was written twice."
              : ""}
          </p>
          <p>
            {state.receipt.acknowledge_uncovered
              ? "The recorded decision acknowledges that this plan leaves objectives uncovered."
              : "The recorded decision acknowledged no uncovered objective."}
          </p>
        </div>
      );
    case "stale":
      return (
        <RefusalPanel key="stale" title="Nothing was approved: the reviewed version moved on">
          <dl className={styles.versions}>
            <dt>Version this request asserted</dt>
            <dd>{state.expectedVersion}</dd>
            <dt>Version the server reported</dt>
            <dd>{state.actualVersion === null ? "Not reported" : state.actualVersion}</dd>
          </dl>
          <p>{state.message}</p>
          <p>
            The draft you reviewed, or one of the frozen inputs it pins, is no longer that version,
            so the server refused the approval and wrote nothing. Your acknowledgement and the
            version on screen stay exactly as you set them; this page does not replace them on its
            own.
          </p>
          <p>
            Reading the stored versions again is a separate action. It shows what the server holds
            now and still approves nothing.
          </p>
          <div className={styles.actions}>
            <button className={styles.button} onClick={onReload} type="button">
              Reload the stored versions
            </button>
          </div>
        </RefusalPanel>
      );
    case "conflict":
      return (
        <RefusalPanel key="conflict" title="Nothing was approved: this decision was already recorded">
          <p>{state.message}</p>
          <p>
            A replay key is bound to one request, so this key already answered a different
            decision. Your acknowledgement and the version on screen are unchanged.
          </p>
          <div className={styles.actions}>
            <button className={styles.button} onClick={onReload} type="button">
              Reload the stored versions
            </button>
          </div>
        </RefusalPanel>
      );
    case "failed":
      return (
        <RefusalPanel key="failed" title="The plan was not approved">
          <p>{state.failure.message}</p>
          {state.failure.code === null ? null : (
            <p>
              Reported error code: <code>{state.failure.code}</code>
            </p>
          )}
          <p>
            Nothing was written. Your acknowledgement and the version on screen are unchanged.
          </p>
          <div className={styles.actions}>
            {state.failure.retryable ? (
              <button className={styles.button} onClick={onRetry} type="button">
                Try again
              </button>
            ) : null}
            <button className={styles.button} onClick={onReload} type="button">
              Reload the stored versions
            </button>
          </div>
        </RefusalPanel>
      );
  }
}

/** Props of the refusal panel. */
type RefusalPanelProps = {
  /** Heading naming what was refused and what was not written. */
  readonly title: string;
  /** The facts of the refusal, its explanation and its recovery action. */
  readonly children: ReactNode;
};

/**
 * Renders one refusal as an alert that takes focus.
 *
 * The panel owns its ref, so no ref value crosses a function called during render, and it mounts
 * exactly when a new answer arrives — a stale refusal, a conflicting key or a refused request — so
 * its mount is the moment a keyboard reader needs to meet the reason before returning to the
 * approve control.
 * @param props The heading and the refusal's own facts and actions.
 * @returns The focusable alert panel.
 */
function RefusalPanel({ title, children }: RefusalPanelProps): JSX.Element {
  const alertRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    alertRef.current?.focus();
  }, []);

  return (
    <div className={styles.alert} ref={alertRef} role="alert" tabIndex={-1}>
      <h3 className={styles.alertTitle}>{title}</h3>
      {children}
    </div>
  );
}
