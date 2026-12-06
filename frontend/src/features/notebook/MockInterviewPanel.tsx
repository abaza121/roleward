import { useId } from "react";
import type { JSX } from "react";
import {
  MOCK_INTERVIEW_REQUEST,
  MOCK_INTERVIEW_SECONDS,
  formatCountdown,
} from "./tutorModes";
import { useMockInterview } from "./useMockInterview";
import styles from "./NotebookPage.module.css";

/** Props of the timed text mock interview. */
export type MockInterviewPanelProps = {
  /** True while a turn is in flight, so no control starts something the server would refuse. */
  readonly busy: boolean;
  /** True while the learner's composer holds text, so starting it cannot discard a written message. */
  readonly composerHasText: boolean;
  /** Puts the mock-interview question request in the composer; it never sends anything. */
  readonly onComposeRequest: () => void;
  /** Writes one sentence into the conversation's single status region. */
  readonly onAnnounce: (notice: string) => void;
};

/**
 * Renders the timed text mock interview: one start control, one visible countdown, one stop control.
 *
 * The countdown is rendered as text and never as a live region of its own, so a screen reader is not
 * spoken to once a second; the phase changes are announced through the conversation's existing
 * status region instead. The panel's own message states the two promises the mode keeps: the clock is
 * presentation only, and stopping or expiring submits nothing. No control here sends a turn — the
 * composed question request is placed in the learner's own composer for the learner to send.
 * @param props The conversation's busy flag, its composer state and its compose and announce actions.
 * @returns The mock interview region with its countdown and controls.
 */
export function MockInterviewPanel(props: MockInterviewPanelProps): JSX.Element {
  const mock = useMockInterview(props.onAnnounce);
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const countdownId = `${prefix}-countdown`;
  const helpId = `${prefix}-help`;
  const state = mock.state;
  const running = state.phase === "running";
  // Until the mock starts the countdown shows the length one mock runs for, so the number on screen
  // is the number the start control will count down from; the state badge says nothing is running.
  const remaining = state.phase === "running" || state.phase === "stopped"
    ? state.remainingSeconds
    : MOCK_INTERVIEW_SECONDS;
  const canCompose = !props.busy && !props.composerHasText;

  return (
    <section className={styles.modePanel} aria-labelledby={titleId}>
      <h3 className={styles.subtitle} id={titleId}>
        Timed text mock interview
      </h3>
      <p className={styles.notice} id={helpId}>
        One text mock interview answer, timed. The countdown is presentation only: it is never sent
        with a message, never stored and never read as a claim about your work. Stopping it or
        letting it run out ends the mock and submits nothing, and the transcript above is unchanged.
      </p>
      <p className={styles.statusLine}>
        <span className={styles.factTerm}>Countdown: </span>
        {/* Rendered as text, never as a live region: the countdown must not speak once a second. */}
        <span className={styles.countdown} id={countdownId}>
          {formatCountdown(remaining)}
        </span>{" "}
        <span className={styles.factTerm}>State: </span>
        <span className={styles.badge}>{state.phase}</span>
      </p>
      <div className={styles.actions}>
        <button
          className={styles.button}
          disabled={props.busy || running}
          onClick={mock.start}
          type="button"
        >
          Start the mock interview
        </button>
        <button
          aria-describedby={helpId}
          className={styles.button}
          disabled={!running}
          onClick={mock.stop}
          type="button"
        >
          Stop the mock interview
        </button>
        <button
          className={styles.button}
          disabled={!canCompose}
          onClick={props.onComposeRequest}
          type="button"
        >
          Put the mock-question request in the message box
        </button>
      </div>
      <p className={styles.hint}>
        {running
          ? "The countdown is running. Answer in the transcript as you normally would; the timer never travels with a message."
          : state.phase === "expired"
            ? "The mock ended when the countdown ran out. Nothing was submitted; start another one if you want one."
            : state.phase === "stopped"
              ? "The mock is stopped and the time it had left is shown above. Nothing was submitted."
              : "Starting the countdown sends nothing. The message box stays exactly as you left it."}
      </p>
      <p className={styles.hint}>
        {props.composerHasText
          ? "Your message box already holds text, so the mock-question request is not offered rather than replacing it silently."
          : `The request it places in your message box is exactly: \u201c${MOCK_INTERVIEW_REQUEST}\u201d`}
      </p>
    </section>
  );
}
