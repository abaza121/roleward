/**
 * Announced notices of the account deletion flow: pending, stale and refused.
 *
 * Each notice is its own state because the reader acts differently on it. A pending request disables
 * every control and says so; a stale refusal reports both generations and offers one explicit reload;
 * any other refusal prints the closed code the server published and keeps the account. None of them
 * claims the account is gone, and none retries on its own.
 */
import type { JSX } from "react";
import type { AccountDeletionFailure } from "./useAccountDeletion";
import styles from "./AccountData.module.css";

/** Props of one state notice, discriminated by the state it explains. */
export type DeletionStateNoticeProps =
  | {
      /** The one deletion request is in flight. */
      readonly kind: "pending";
    }
  | {
      /** The server refused the generation the page sent. */
      readonly kind: "stale";
      /** Generation the request asserted. */
      readonly expectedVersion: number;
      /** Generation the server holds, or null when the failure published none. */
      readonly actualVersion: number | null;
      /** The server's safe explanation of the refusal. */
      readonly message: string;
      /** Re-reads the generation on the reader's explicit request. */
      readonly onReload: () => void;
    }
  | {
      /** The server refused the request for a documented reason other than staleness. */
      readonly kind: "refused";
      /** The failure the section renders: its code, safe message and retryable flag. */
      readonly failure: AccountDeletionFailure;
      /** Re-reads the generation on the reader's explicit request. */
      readonly onReload: () => void;
    };

/**
 * Renders the notice one deletion state explains itself with.
 *
 * A pending notice is a polite status, because it reports progress rather than an alarm. A refusal
 * is an alert, because the reader's next step changed. Both expose their facts as text, so a reader
 * who cannot see the colour still reads the version numbers or the closed code.
 * @param props The state to explain and, for a refusal, the reload operation.
 * @returns The announced notice region.
 */
export function DeletionStateNotice(props: DeletionStateNoticeProps): JSX.Element {
  switch (props.kind) {
    // In-flight work: a polite status that says every control is disabled meanwhile.
    case "pending":
      return (
        <div className={styles.pendingNotice} role="status" aria-live="polite">
          <p className={styles.noticeTitle}>The deletion is running</p>
          <p>
            Every control in this confirmation step is disabled until the server answers. Nothing is
            shown as deleted before the receipt arrives, and this page sends no second request.
          </p>
        </div>
      );
    // A stale refusal: both generations as words, then the one explicit reload.
    case "stale":
      return (
        <div className={styles.alert} role="alert">
          <p className={styles.noticeTitle}>The deletion was refused as a stale account generation</p>
          <p>
            This page asked to delete the account at generation{" "}
            <strong>{String(props.expectedVersion)}</strong>.{" "}
            {props.actualVersion === null ? (
              <>The server did not publish the generation it holds.</>
            ) : (
              <>
                The server holds generation <strong>{String(props.actualVersion)}</strong>; both
                numbers are shown so you can see what moved.
              </>
            )}
          </p>
          <p>
            Reported error code: <code className={styles.code}>STALE_VERSION</code>.
          </p>
          <p>{props.message}</p>
          <p>
            Nothing was deleted, and the typed confirmation stays in the field below. Reading the
            generation again re-reads your journeys; the deletion is not sent again until you
            activate the action after that.
          </p>
          <p>
            <button className={styles.secondaryButton} onClick={props.onReload} type="button">
              Read the account generation again
            </button>
          </p>
        </div>
      );
    // Any other refusal: the closed code, the safe message and whether a retry can succeed.
    case "refused":
      return (
        <div className={styles.alert} role="alert">
          <p className={styles.noticeTitle}>The server refused the deletion</p>
          <p>
            {props.failure.code === null ? (
              <>The request failed without a published error code.</>
            ) : (
              <>
                Reported error code: <code className={styles.code}>{props.failure.code}</code>.
              </>
            )}{" "}
            {props.failure.message}
          </p>
          <p>
            Nothing was deleted, and the account remains. The typed confirmation stays in the field
            below, so an explicit retry is still yours to make.
          </p>
          {props.failure.retryable ? null : (
            <p>
              The server reported this failure as one that will not succeed on retry. Reading the
              generation again is the safe next step.
            </p>
          )}
          <p>
            <button className={styles.secondaryButton} onClick={props.onReload} type="button">
              Read the account generation again
            </button>
          </p>
        </div>
      );
  }
}
