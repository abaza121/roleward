/**
 * One learner's approval decision, and the two conflicts the route may answer it with.
 *
 * The decision surface of the plan page holds exactly two values: the version being reviewed, which
 * is the version the document on screen was read at, and whether the learner acknowledged the
 * objectives the plan does not cover. Both live here, which is what makes the stale path
 * recoverable — a `STALE_VERSION` refusal changes only this hook's outcome, never the learner's
 * acknowledgement, so nothing they entered is discarded and no reload replaces it.
 *
 * **One key per decision.** The replay key is minted for the exact request the learner sends and
 * remembered under `approvalFingerprint`, so pressing approve again on the same decision replays
 * the stored receipt instead of writing a second activation, while changing the acknowledgement is
 * a different request with a fresh key. Keys live in a ref: this component's memory, never browser
 * storage, a cookie or a URL.
 *
 * **Nothing is retried or re-read on its own.** A refusal is an outcome the page renders; the
 * learner chooses whether to reload the stored versions or send the same decision again. That is
 * the whole of the "no automatic overwrite" rule, and it is why this hook holds no timer and no
 * effect.
 */
import { useCallback, useRef, useState } from "react";
import { approveJourneyPlan, approvalFingerprint } from "../../api/plans";
import type { PlanApprovalReceipt, PlanVersionSummary } from "../../api/plans";
import { failureInfo, isSessionExpiry } from "./planFailure";
import type { FailureInfo } from "./planFailure";

/** Sentence shown when an activation request did not reach the server. */
const APPROVAL_FAILURE = "The plan was not approved: the request did not reach the server.";

/** What the last decision is doing, or what the server answered. */
export type PlanApprovalState =
  | { readonly kind: "idle" }
  | {
      /** The request is in flight; the control states which version it is submitting. */
      readonly kind: "submitting";
      /** Version being submitted, so a disabled control still says what it is doing. */
      readonly planVersion: number;
    }
  | {
      /** The activation committed, or replayed the receipt the first attempt committed. */
      readonly kind: "committed";
      /** The receipt: the approved version, the superseded draft and the recorded decision. */
      readonly receipt: PlanApprovalReceipt;
    }
  | {
      /** The reviewed draft, or an input it froze, moved on; nothing was written. */
      readonly kind: "stale";
      /** Version this request asserted, which is the version the page displayed. */
      readonly expectedVersion: number;
      /** Version the refusal reported, or null when it carried no allowlisted value. */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The replay key already recorded a different decision; nothing was written. */
      readonly kind: "conflict";
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The request was refused for another reason, or never reached the server. */
      readonly kind: "failed";
      /** What the failure reported. */
      readonly failure: FailureInfo;
    };

/** Options one page passes to the approval hook. */
export type PlanApprovalOptions = {
  /** Journey the plan belongs to, or null before the journey read answered. */
  readonly journeyId: string | null;
  /** The session's CSRF token, or null while no session is held. */
  readonly csrfToken: string | null;
  /** Called after a commit, so the page can re-read the versions the server now holds. */
  readonly onCommitted?: (receipt: PlanApprovalReceipt) => void;
};

/** The decision surface of the plan page: its two values, its outcome and its two actions. */
export type PlanApprovalController = {
  /** The acknowledgement the learner stated; preserved across every refusal. */
  readonly acknowledge: boolean;
  /** Records the learner's acknowledgement, which is part of the request's identity. */
  setAcknowledge(next: boolean): void;
  /** What the last decision is doing, or what the server answered. */
  readonly state: PlanApprovalState;
  /** Reports whether a completed failure ended the session, so the shell can be told. */
  readonly sessionExpired: boolean;
  /** Approves the displayed draft version at the version it was read at. */
  approve(version: PlanVersionSummary): Promise<void>;
  /** Forgets the last outcome, which an explicit reload does before it re-reads the versions. */
  dismiss(): void;
};

/**
 * Holds the plan page's decision: the acknowledgement, the outcome and the replay keys.
 * @param options Journey, session token and the callback a commit reports to.
 * @returns The acknowledgement, the outcome and the two actions the page offers.
 */
export function usePlanApproval(options: PlanApprovalOptions): PlanApprovalController {
  const { journeyId, csrfToken, onCommitted } = options;
  const [acknowledge, setAcknowledgeState] = useState(false);
  const [state, setState] = useState<PlanApprovalState>({ kind: "idle" });
  const [sessionExpired, setSessionExpired] = useState(false);
  const keys = useRef<Map<string, string>>(new Map());

  const setAcknowledge = useCallback((next: boolean): void => {
    setAcknowledgeState(next);
  }, []);

  /**
   * Returns the replay key this decision owns, minting it on first use.
   * @param journey Journey the decision is stated in.
   * @param planVersion Draft version the decision is stated against.
   * @param acknowledged The acknowledgement the decision carries.
   * @returns The `Idempotency-Key` header value for that exact request.
   */
  const keyFor = useCallback(
    (journey: string, planVersion: number, acknowledged: boolean): string => {
      const fingerprint = approvalFingerprint({
        journeyId: journey,
        planVersion,
        acknowledgeUncovered: acknowledged,
      });
      const remembered = keys.current.get(fingerprint);
      if (remembered !== undefined) {
        return remembered;
      }
      const minted = crypto.randomUUID();
      keys.current.set(fingerprint, minted);
      return minted;
    },
    [],
  );

  const dismiss = useCallback((): void => {
    setState({ kind: "idle" });
  }, []);

  const approve = useCallback(
    async (version: PlanVersionSummary): Promise<void> => {
      if (journeyId === null || csrfToken === null) {
        // The control is disabled in this state; this guard keeps a programmatic call honest.
        return;
      }
      // A second send while one is in flight is ignored. Two clicks in the same tick can both
      // reach here before the state updates, and that case is harmless: both carry the key of the
      // same decision, so the server replays the first attempt's receipt rather than writing twice.
      if (state.kind === "submitting") {
        return;
      }
      setState({ kind: "submitting", planVersion: version.version });
      try {
        const outcome = await approveJourneyPlan({
          journeyId,
          planVersion: version.version,
          acknowledgeUncovered: acknowledge,
          csrfToken,
          idempotencyKey: keyFor(journeyId, version.version, acknowledge),
        });
        switch (outcome.kind) {
          case "committed":
            setState({ kind: "committed", receipt: outcome.receipt });
            onCommitted?.(outcome.receipt);
            return;
          case "stale":
            setState({
              kind: "stale",
              expectedVersion: outcome.expectedVersion,
              actualVersion: outcome.actualVersion,
              message: outcome.message,
            });
            return;
          case "idempotency_conflict":
            setState({ kind: "conflict", message: outcome.message });
            return;
        }
      } catch (error: unknown) {
        setSessionExpired(isSessionExpiry(error));
        setState({ kind: "failed", failure: failureInfo(error, APPROVAL_FAILURE) });
      }
    },
    [acknowledge, csrfToken, journeyId, keyFor, onCommitted, state.kind],
  );

  return {
    acknowledge,
    setAcknowledge,
    state,
    sessionExpired,
    approve,
    dismiss,
  };
}
