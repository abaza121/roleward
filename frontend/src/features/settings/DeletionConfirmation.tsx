/**
 * The separate confirmation step of the account deletion.
 *
 * Opening the step sends nothing. The destructive action stays disabled until the learner types the
 * signed-in email address character for character — no trimming, no case folding and no
 * pre-selection — and the action is also unavailable while the account generation is unknown, being
 * read, or after a refusal. The step is focused itself when it opens, never the destructive control,
 * so a keyboard user reads what the next action would do before reaching it; Cancel is always beside
 * it and returns to the page unchanged.
 */
import { useId } from "react";
import type { JSX, ReactNode, RefObject } from "react";
import type { GenerationState } from "./useAccountDeletion";
import styles from "./AccountData.module.css";

/** Props of the confirmation step. */
export type DeletionConfirmationProps = {
  /** Exact signed-in address the learner must reproduce. */
  readonly email: string;
  /** What the learner has typed so far; the section keeps it across a refusal and a reload. */
  readonly typed: string;
  /** Reports every keystroke to the section, which owns the one copy of the typed value. */
  readonly onTyped: (next: string) => void;
  /** The account-generation read that gates the destructive action. */
  readonly generation: GenerationState;
  /** Whether the deletion is in flight; every control this step renders is disabled then. */
  readonly pending: boolean;
  /** Whether a refusal must be reloaded before the action can be sent again. */
  readonly blocked: boolean;
  /** Asks the section to send the deletion with the exact, matching address. */
  readonly onDelete: () => void;
  /** Returns to the section's description without changing anything. */
  readonly onCancel: () => void;
  /** Re-reads the generation when the read failed. */
  readonly onReloadGeneration: () => void;
  /** Ref of this step's container, which the section focuses when the step opens. */
  readonly focusRef: RefObject<HTMLDivElement | null>;
  /** The announced pending, stale or refused notice, rendered above the controls. */
  readonly notice: ReactNode;
};

/**
 * Renders the typed confirmation and its two actions.
 * @param props The address, the typed value, the generation state and the four callbacks.
 * @returns The confirmation step inside its labelled group.
 */
export function DeletionConfirmation({
  email,
  typed,
  onTyped,
  generation,
  pending,
  blocked,
  onDelete,
  onCancel,
  onReloadGeneration,
  focusRef,
  notice,
}: DeletionConfirmationProps): JSX.Element {
  const prefix = useId();
  const introId = `${prefix}-intro`;
  const inputId = `${prefix}-email`;
  const hintId = `${prefix}-hint`;
  const hintTextId = `${prefix}-hint-text`;
  // The comparison is the whole rule: the exact string, with no trim and no case folding.
  const matches = typed === email;
  // A generation is sendable only when the read succeeded; a pending or refused flow keeps it closed.
  const enabled = generation.status === "ready" && matches && !pending && !blocked;

  return (
    <div
      className={styles.step}
      aria-labelledby={introId}
      ref={focusRef}
      role="group"
      tabIndex={-1}
    >
      <p className={styles.stepIntro} id={introId}>
        This is the confirmation step, and the deletion has not been sent. Type the email address of
        this account and activate the destructive action to send it once. Cancel returns to this page
        and changes nothing.
      </p>
      {notice}
      {/* A failed read is the one branch where the action cannot be made available at all: no
          generation was read, so the only offered control is the explicit read again. */}
      {generation.status === "failed" ? (
        <div className={styles.alert} role="alert">
          <p className={styles.noticeTitle}>The account generation could not be read</p>
          <p>{generation.failure.message}</p>
          <p>
            The destructive action stays disabled because this page will not send a generation it has
            not read. Nothing has been deleted.
          </p>
          <p>
            <button
              className={styles.secondaryButton}
              onClick={onReloadGeneration}
              type="button"
            >
              Read the account generation again
            </button>
          </p>
        </div>
      ) : null}
      <p className={styles.generation}>
        {generation.status === "ready" ? (
          <>
            Account generation: <strong>{String(generation.generation)}</strong>. The server refuses
            this deletion if a journey moved the account on since that number was read.
          </>
        ) : (
          <>Reading the account generation from your journeys. Nothing has been sent.</>
        )}
      </p>
      <div className={styles.field}>
        <label className={styles.label} htmlFor={inputId}>
          Type the email address of this account to confirm
        </label>
        <p className={styles.hint} id={hintTextId}>
          The exact address is <strong>{email}</strong>. The comparison trims nothing and changes no
          letter case.
        </p>
        <input
          aria-describedby={`${hintTextId} ${hintId}`}
          aria-invalid={typed.length > 0 && !matches}
          autoComplete="off"
          className={styles.input}
          disabled={pending}
          id={inputId}
          onChange={(event) => {
            onTyped(event.target.value);
          }}
          spellCheck={false}
          type="text"
          value={typed}
        />
        <p className={styles.hint} id={hintId}>
          {typed.length === 0
            ? "The action stays disabled until the exact address is typed."
            : matches
              ? "The address matches; the destructive action is available below."
              : "That is not the exact address. Nothing has been sent, and the action stays disabled."}
        </p>
      </div>
      <div className={styles.actions}>
        <button
          className={styles.secondaryButton}
          disabled={pending}
          onClick={onCancel}
          type="button"
        >
          Cancel
        </button>
        <button
          className={styles.dangerButton}
          disabled={!enabled}
          onClick={onDelete}
          type="button"
        >
          Delete this account and all of its data
        </button>
      </div>
      <p className={styles.warning}>
        The destructive action is not the default: it is disabled unless the address matches and a
        current generation has been read, a refusal keeps it disabled until the generation is read
        again, and it is never focused for you. The deletion cannot be undone from this page.
      </p>
    </div>
  );
}
