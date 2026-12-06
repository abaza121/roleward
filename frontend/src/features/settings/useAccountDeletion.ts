/**
 * The account deletion flow: what the section reads, sends and reports.
 *
 * The hook owns the whole operation so the section owns only presentation. It reads the account
 * generation from the account's own journey list, sends exactly one deletion when the section's
 * enabled action asks for it, and reports one of six states: closed, confirming, pending, stale,
 * refused and complete.
 *
 * **The generation is derived, never invented.** The server compares the request's
 * `expected_version` with the highest journey version the owner's journeys report, at least one, so
 * this hook reads the same summaries through `listJourneys` and sends their maximum. An account with
 * no journey has generation one; an account with journeys sends a value that comes from them, and a
 * read that failed leaves the deletion unavailable rather than sending a guessed number.
 *
 * **Nothing is automatic.** A generation is read when the reader opens the confirmation step and
 * again only when the reader asks for a reload. A refusal is reported; it is never retried here. A
 * `STALE_VERSION` refusal keeps the typed confirmation in the section and offers the explicit
 * reload, because only the reader knows whether the moved journey is what they saw.
 *
 * **Session authority.** The CSRF token comes from the in-memory session view and is passed
 * through to the one request. On success the receipt is recorded first, so the evidence is on the
 * page, and then `signOut()` clears the browser's view whatever the server answers about the
 * session the deletion has already removed.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, listJourneys } from "../../api/client";
import type { ApiErrorCode, ApiErrorDetails, JourneySummary } from "../../api/client";
import { deleteAccount } from "../../api/account";
import type { DeletionReceipt } from "../../api/account";
import { useSession } from "../auth/sessionContext";

/** One reported failure, reduced to the facts the section renders. */
export type AccountDeletionFailure = {
  /** Closed error code the failure published, or null when the answer was not a typed failure. */
  readonly code: ApiErrorCode | null;
  /** Safe explanation the section shows: the server's message, or this client's fixed sentence. */
  readonly message: string;
  /** Whether the server said the same request may succeed later. */
  readonly retryable: boolean;
};

/** State of the one read that derives the account generation from the journey summaries. */
export type GenerationState =
  | {
      /** The confirmation step has not been opened, so no read has been requested. */
      readonly status: "unread";
      readonly generation: null;
    }
  | {
      /** The journey list is being read and no generation is known yet. */
      readonly status: "reading";
      readonly generation: null;
    }
  | {
      /** The journey summaries were read and the generation is their maximum version. */
      readonly status: "ready";
      readonly generation: number;
    }
  | {
      /** The journey list could not be read, so the deletion stays unavailable. */
      readonly status: "failed";
      readonly generation: null;
      readonly failure: AccountDeletionFailure;
    };

/** Step of the section's one destructive flow. */
export type DeletionState =
  | {
      /** The description is shown and the confirmation step is not open. */
      readonly kind: "closed";
    }
  | {
      /** The confirmation step is open; the generation may still be reading. */
      readonly kind: "confirming";
    }
  | {
      /** One deletion request is in flight and no answer has arrived. */
      readonly kind: "pending";
      /** Generation the request asserted, kept so the pending step can state what it sent. */
      readonly generation: number;
    }
  | {
      /** The server refused the request as stale; both generations are reported. */
      readonly kind: "stale";
      /** Generation the request asserted. */
      readonly expectedVersion: number;
      /** Generation the server holds, or null when the failure published none. */
      readonly actualVersion: number | null;
      /** The server's safe explanation. */
      readonly message: string;
    }
  | {
      /** The server refused the request for any other documented reason. */
      readonly kind: "refused";
      readonly failure: AccountDeletionFailure;
    }
  | {
      /** The deletion committed and this receipt is the server's durable evidence. */
      readonly kind: "complete";
      readonly receipt: DeletionReceipt;
    };

/** What the section receives from the hook: one state, one generation and the four operations. */
export type AccountDeletion = {
  /** Exact signed-in address the confirmation must reproduce, or null without a session. */
  readonly email: string | null;
  /** The step the section renders; exactly one member of the union. */
  readonly state: DeletionState;
  /** The generation read that gates the destructive action. */
  readonly generation: GenerationState;
  /** Opens the separate confirmation step and reads the generation once. */
  open: () => void;
  /** Closes the confirmation step, discarding an in-flight read, without changing anything. */
  cancel: () => void;
  /** Re-reads the generation on the reader's explicit request. */
  reloadGeneration: () => void;
  /** Sends the one deletion when the section's enabled action provides the exact address. */
  send: (typedEmail: string) => Promise<void>;
};

/** Text the section shows when the journey list could not be read for a non-typed failure. */
const GENERATION_READ_FAILURE =
  "The account generation could not be read, so the deletion is not available. Nothing has been " +
  "deleted.";

/** Text the section shows when the deletion request failed without a documented failure. */
const DELETION_UNKNOWN_FAILURE =
  "The deletion request received no documented answer, so this page cannot confirm what the " +
  "server did. No receipt was returned, and the receipt is the only evidence a deletion leaves.";

/**
 * Derives the account generation from the versions the journey summaries report.
 *
 * The store derives the same value from the highest journey version the owner holds, treating an
 * account without a journey as generation one. An account that holds journeys therefore sends a
 * value that came from them, never a default: a journey edited after the confirmation moves the
 * generation, and the server then refuses the stale request instead of deleting unseen data.
 * @param journeys Journey summaries the account's own list returned.
 * @returns The highest reported version, or one when the account holds no journey.
 */
export function accountGeneration(journeys: readonly JourneySummary[]): number {
  if (journeys.length === 0) {
    return 1;
  }
  // The seed is the store's own floor of one; every journey's version is a positive integer, so the
  // reduction always ends at the maximum the account reports.
  return journeys.reduce((highest, journey) => Math.max(highest, journey.version), 1);
}

/**
 * Reads the stored account generation from a stale refusal's allowlisted details.
 * @param details Structured facts of the failure envelope; keys are limited to D-06's allowlist.
 * @returns The integer the server reported, or null when it published none.
 */
function actualVersionOf(details: ApiErrorDetails): number | null {
  const value = details["actual_version"];
  return typeof value === "number" && Number.isInteger(value) && value >= 1 ? value : null;
}

/**
 * Reduces one caught failure to the facts the section renders.
 *
 * A typed failure keeps the server's safe message, its closed code and its own retryable flag, so a
 * refusal is explained by the server's published facts. Any other rejection is reported with the
 * caller's fixed client sentence and no code, because this client has nothing safe to add.
 * @param error Rejection reason from the request, still unknown until narrowed here.
 * @param fallback Fixed client sentence for a failure the server did not type.
 * @returns The failure facts the section renders.
 */
function failureOf(error: unknown, fallback: string): AccountDeletionFailure {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}

/**
 * Holds the account deletion operation for one section instance.
 *
 * The hook reads the session for its address, CSRF token and sign-out operation. It owns no browser
 * storage and remembers no credential: every request copies the token from the current in-memory
 * view, and an in-flight journey read or deletion is discarded when the section unmounts or the
 * reader closes the step. The section keeps no second copy of the generation, so a stale value can
 * only be the one the server last reported.
 * @returns The current step, the generation read state and the four operations the section uses.
 */
export function useAccountDeletion(): AccountDeletion {
  const { session, signOut } = useSession();
  const email = session?.email ?? null;
  const csrfToken = session?.csrf_token ?? null;
  const [state, setState] = useState<DeletionState>({ kind: "closed" });
  const [generation, setGeneration] = useState<GenerationState>({
    status: "unread",
    generation: null,
  });
  // Only the newest read may write state: a cancelled or superseded read is dropped by its token.
  const readToken = useRef(0);
  const mounted = useRef(true);

  // A response that arrives after the section unmounts must not write state; React would ignore it,
  // but the token above also has to stop a later reopen from adopting an older read.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const readGeneration = useCallback(async (): Promise<void> => {
    readToken.current += 1;
    const token = readToken.current;
    // The read is announced before it starts, so the destructive action is disabled while the
    // page knows no generation rather than sending a number it has not read.
    setGeneration({ status: "reading", generation: null });
    try {
      const journeys = await listJourneys();
      if (!mounted.current || readToken.current !== token) {
        return;
      }
      setGeneration({ status: "ready", generation: accountGeneration(journeys) });
    } catch (error: unknown) {
      if (!mounted.current || readToken.current !== token) {
        return;
      }
      setGeneration({
        status: "failed",
        generation: null,
        failure: failureOf(error, GENERATION_READ_FAILURE),
      });
    }
  }, []);

  const open = useCallback((): void => {
    setState({ kind: "confirming" });
    void readGeneration();
  }, [readGeneration]);

  const cancel = useCallback((): void => {
    // The token moves so an answer from the read the reader abandoned cannot populate a later step.
    readToken.current += 1;
    setState({ kind: "closed" });
    setGeneration({ status: "unread", generation: null });
  }, []);

  const reloadGeneration = useCallback((): void => {
    // A reload returns to the confirmation step: the destructive action is enabled again only with
    // the generation the fresh read reports, and the section's typed value is untouched.
    setState((current) => {
      if (current.kind === "pending" || current.kind === "complete" || current.kind === "closed") {
        return current;
      }
      return { kind: "confirming" };
    });
    void readGeneration();
  }, [readGeneration]);

  const send = useCallback(
    async (typedEmail: string): Promise<void> => {
      // The four preconditions of the one request: the confirmation step, a read generation, a
      // session token and the exact signed-in address. A near match returns here without a request,
      // which is the second guard beside the disabled action the section renders.
      if (
        state.kind !== "confirming" ||
        generation.status !== "ready" ||
        csrfToken === null ||
        email === null ||
        typedEmail !== email
      ) {
        return;
      }
      const expectedVersion = generation.generation;
      setState({ kind: "pending", generation: expectedVersion });
      let receipt: DeletionReceipt;
      try {
        receipt = await deleteAccount({ csrfToken, expectedVersion });
      } catch (error: unknown) {
        if (!mounted.current) {
          return;
        }
        if (error instanceof ApiError && error.code === "STALE_VERSION") {
          // Both generations are kept for the section: the one this page sent and the one the server
          // holds. Nothing is retried and the reader's typed confirmation stays where it is.
          setState({
            kind: "stale",
            expectedVersion,
            actualVersion: actualVersionOf(error.details),
            message: error.message,
          });
          return;
        }
        setState({ kind: "refused", failure: failureOf(error, DELETION_UNKNOWN_FAILURE) });
        return;
      }
      // The receipt is recorded before the sign-out, so the evidence is on the page while the
      // provider clears the browser's view. The provider clears it whatever the server answers, so
      // the completed state does not depend on the logout request succeeding.
      if (mounted.current) {
        setState({ kind: "complete", receipt });
      }
      await signOut();
    },
    [state.kind, generation, csrfToken, email, signOut],
  );

  return { email, state, generation, open, cancel, reloadGeneration, send };
}
