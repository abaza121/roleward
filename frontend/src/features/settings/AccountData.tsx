/**
 * Account data controls: one signed-in account deletion with its policy, confirmation and receipt.
 *
 * The section states what the deletion removes and what it keeps before it offers any action, and it
 * states policy rather than a live count: the counts a reader sees are the ones the server returns in
 * the receipt, never a number this page computed. Opening the confirmation is a separate step and
 * sends nothing; the destructive action stays disabled until the exact signed-in email address is
 * typed, is never focused by default and is never the visually primary control. A stale refusal keeps
 * both generations on the page beside the typed confirmation and offers one explicit reload; a
 * completed deletion keeps the receipt as durable evidence, announces itself and signs the browser
 * out.
 *
 * The component reads the session only through the hook, so the surface it renders never holds a
 * token or an address of its own. A completed deletion outlives the session it started with: the
 * receipt state is the component's own, so the completed region stays rendered after `signOut()`
 * clears the shell's view.
 */
import { useEffect, useId, useRef, useState } from "react";
import type { JSX, ReactNode } from "react";
import { DeletionConfirmation } from "./DeletionConfirmation";
import { DeletionReceiptPanel } from "./DeletionReceiptPanel";
import { DeletionStateNotice } from "./DeletionStateNotice";
import { useAccountDeletion } from "./useAccountDeletion";
import type { AccountDeletion } from "./useAccountDeletion";
import styles from "./AccountData.module.css";

/**
 * Identifier of this section inside the data page.
 *
 * The privacy page links to this exact anchor, so the value is a stable contract between the two
 * static sections; a change has to move both.
 */
const SECTION_ID = "account-deletion";

/**
 * Renders one account deletion control.
 *
 * The section owns the typed confirmation because it must survive a stale refusal and an explicit
 * generation reload; the hook owns everything that talks to the server. Focus moves to the
 * confirmation step itself when it opens, so a keyboard user starts at the new step's explanation
 * rather than on the destructive action.
 * @returns The account data section.
 */
export function AccountData(): JSX.Element {
  const titleId = useId();
  const stepRef = useRef<HTMLDivElement>(null);
  const [typed, setTyped] = useState("");
  const deletion = useAccountDeletion();

  // Opening the confirmation is the step change worth a focus move: the description is replaced by a
  // different set of controls, and the destructive action must not inherit focus from the opener.
  useEffect(() => {
    if (deletion.state.kind === "confirming") {
      stepRef.current?.focus();
    }
  }, [deletion.state.kind]);

  const open = (): void => {
    setTyped("");
    deletion.open();
  };

  const cancel = (): void => {
    setTyped("");
    deletion.cancel();
  };

  const send = (): void => {
    // The hook repeats the exact-address guard, so a disabled or raced activation still sends nothing.
    void deletion.send(typed);
  };

  const notice = stateNoticeOf(deletion);

  /**
   * Renders the one step the section is in.
   *
   * The branches are ordered by what the reader can do next: a completed deletion keeps only its
   * evidence, a sessionless page offers no action, the closed page offers the separate confirmation,
   * and every other state is the confirmation with the notice that explains it.
   * @returns The step's region.
   */
  function renderStep(): JSX.Element {
    const email = deletion.email;
    if (deletion.state.kind === "complete") {
      return (
        <div className={styles.complete}>
          <div className={styles.completeNotice} role="status" aria-live="polite">
            <p className={styles.noticeTitle}>The account was deleted</p>
            <p>
              The receipt below is the server&rsquo;s evidence: one count per stored family, the
              deletion time and the receipt&rsquo;s own hash. The account&rsquo;s sessions were deleted
              with it, and this browser is signed out.
            </p>
          </div>
          <DeletionReceiptPanel receipt={deletion.state.receipt} />
        </div>
      );
    }
    if (email === null) {
      return (
        <p className={styles.body} role="status">
          Waiting for a signed-in session. The deletion control needs the account&rsquo;s email
          address and the session&rsquo;s request token, and it offers no action while it holds
          neither.
        </p>
      );
    }
    if (deletion.state.kind === "closed") {
      return (
        <div>
          <p className={styles.body}>
            Deleting your account is a two-step control. Opening the confirmation sends nothing; the
            deletion runs only after you type the account&rsquo;s email address and activate the
            destructive action.
          </p>
          <button className={styles.secondaryButton} onClick={open} type="button">
            Open the deletion confirmation
          </button>
        </div>
      );
    }
    return (
      <DeletionConfirmation
        email={email}
        focusRef={stepRef}
        generation={deletion.generation}
        notice={notice}
        onCancel={cancel}
        onDelete={send}
        onReloadGeneration={deletion.reloadGeneration}
        onTyped={setTyped}
        pending={deletion.state.kind === "pending"}
        blocked={deletion.state.kind === "stale" || deletion.state.kind === "refused"}
        typed={typed}
      />
    );
  }

  return (
    <section aria-labelledby={titleId} className={styles.section} id={SECTION_ID}>
      <h2 className={styles.title} id={titleId}>
        Delete your account
      </h2>
      <p className={styles.body}>
        Deleting your account removes every journey this account holds and the data derived from
        them: the plans, source packs, passages, notebooks, lessons, sessions with the tutor, turns,
        attempts, evaluations, evidence, projections, readiness reports and exports. It also removes
        the account record and its sessions. Nothing here counts your stored data; the counts appear
        only in the receipt the server returns after the deletion.
      </p>
      <p className={styles.body}>
        A hashed deletion receipt is retained after the account is gone. It states the target, one
        count per stored family, the time and a hash of its own contents, and it carries none of your
        content.
      </p>
      {renderStep()}
    </section>
  );
}

/**
 * Builds the announced notice one deletion state explains itself with.
 *
 * Pending, stale and refused are the only states that need a notice; every other state either has
 * no request behind it or already renders the receipt that stands for the completed deletion.
 * @param deletion The hook's current step and the two operations a notice offers.
 * @returns The notice element, or null when this state needs none.
 */
function stateNoticeOf(deletion: AccountDeletion): ReactNode {
  const state = deletion.state;
  // A request in flight is progress, so the notice is a polite status rather than an alert.
  if (state.kind === "pending") {
    return <DeletionStateNotice kind="pending" />;
  }
  // A stale refusal keeps both generations and offers the one explicit reload.
  if (state.kind === "stale") {
    return (
      <DeletionStateNotice
        actualVersion={state.actualVersion}
        expectedVersion={state.expectedVersion}
        kind="stale"
        message={state.message}
        onReload={deletion.reloadGeneration}
      />
    );
  }
  // Any other documented refusal prints its closed code and the server's safe explanation.
  if (state.kind === "refused") {
    return (
      <DeletionStateNotice
        failure={state.failure}
        kind="refused"
        onReload={deletion.reloadGeneration}
      />
    );
  }
  return null;
}
