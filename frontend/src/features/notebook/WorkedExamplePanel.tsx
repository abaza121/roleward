import { useId } from "react";
import type { JSX } from "react";
import { WORKED_EXAMPLE_REQUEST } from "./tutorModes";
import styles from "./NotebookPage.module.css";

/** Props of the worked-example control. */
export type WorkedExamplePanelProps = {
  /** True while a turn is in flight, so no control arms something the server would refuse. */
  readonly busy: boolean;
  /** True while the learner's composer holds text the control would otherwise replace. */
  readonly composerHasText: boolean;
  /** True when the composer already holds exactly this request. */
  readonly composed: boolean;
  /** Puts the worked-example request in the composer and arms the direct solution for it. */
  readonly onCompose: () => void;
};

/**
 * Renders the worked-example control: one request, shown in full before it can be sent.
 *
 * The control composes and never submits, so the learner reads the exact message that will be sent
 * before pressing Send. It is offered only while the composer is empty or already holds this same
 * request, because replacing text the learner wrote would be a silent edit; nothing here claims the
 * learner has learned anything, and the answer that follows carries the assistance the server
 * recorded rather than a verdict about the learner.
 * @param props The conversation's busy flag, its composer state and the compose action.
 * @returns The worked-example region with its quoted request and one control.
 */
export function WorkedExamplePanel(props: WorkedExamplePanelProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const requestId = `${prefix}-request`;
  const helpId = `${prefix}-help`;
  const canCompose = !props.busy && (props.composed || !props.composerHasText);

  return (
    <section className={styles.modePanel} aria-labelledby={titleId}>
      <h3 className={styles.subtitle} id={titleId}>
        Worked example
      </h3>
      <p className={styles.notice} id={helpId}>
        A worked example is an explicit request for the direct solution. The control below writes
        the exact message into your message box and arms the direct-solution request with it, so the
        turn is recorded as assisted. Nothing is sent until you send it, and a worked example is
        never presented as independent work.
      </p>
      <blockquote className={styles.excerpt} id={requestId}>
        <p className={styles.excerptText}>{WORKED_EXAMPLE_REQUEST}</p>
      </blockquote>
      <div className={styles.actions}>
        <button
          aria-describedby={helpId}
          className={styles.button}
          disabled={!canCompose}
          onClick={props.onCompose}
          type="button"
        >
          {props.composed
            ? "The worked-example request is in your message box"
            : "Put the worked-example request in your message box"}
        </button>
      </div>
      <p className={styles.hint}>
        {props.composerHasText && !props.composed
          ? "Your message box already holds text, so this request is not offered rather than replacing it silently. Send or clear your message first."
          : "Sending it records a direct-solution exposure against this session, lesson version and objective, exactly as the direct-solution control above does."}
      </p>
    </section>
  );
}
