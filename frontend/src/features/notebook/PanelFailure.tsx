import { useId } from "react";
import type { JSX } from "react";
import type { FailureInfo } from "./useNotebookSources";
import styles from "./SourcesPanel.module.css";

/** Props of one announced refusal. */
export type PanelFailureProps = {
  /** Heading naming which read or write was refused, in sentence case. */
  title: string;
  /** The typed failure the request reported. */
  failure: FailureInfo;
  /** Retry action the caller offers, or omitted when only a reload elsewhere can answer it. */
  onRetry?: () => void;
  /** Text of the retry control, for example `Try the read again`. */
  retryLabel?: string;
};

/**
 * Renders one refusal as an announced region.
 *
 * The wrapper is an alert, so a failure that arrives after the panel was drawn is spoken once
 * instead of leaving a region that quietly changed. The typed code is rendered as the closed token
 * the server sent, the message as the server's own safe text — never a thrown error's string, which
 * can carry a request body or an internal path — and the retryability the server reported decides
 * the sentence that follows. A retry control is offered only when the caller has one, so a failure
 * never shows a button that cannot do what it says.
 * @param props Heading, the typed failure and the optional retry action.
 * @returns An alert region naming the refusal and the way forward.
 */
export function PanelFailure({
  title,
  failure,
  onRetry,
  retryLabel = "Try again",
}: PanelFailureProps): JSX.Element {
  const headingId = useId();

  return (
    <div className={styles.failure} role="alert" aria-labelledby={headingId}>
      <h3 className={styles.failureTitle} id={headingId}>
        {title}
      </h3>
      {failure.code === null ? (
        <p className={styles.statusLine}>{failure.message}</p>
      ) : (
        <p className={styles.statusLine}>
          The server answered <span className={styles.mono}>{failure.code}</span>.
        </p>
      )}
      {failure.code === null ? null : <p className={styles.statusLine}>{failure.message}</p>}
      <p className={styles.statusLine}>
        {failure.retryable
          ? "The server reported that the same request may succeed later."
          : "The server reported that repeating this request unchanged will not succeed."}
      </p>
      {onRetry === undefined ? null : (
        <button className={styles.button} onClick={onRetry} type="button">
          {retryLabel}
        </button>
      )}
    </div>
  );
}
