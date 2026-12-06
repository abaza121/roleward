/**
 * One learner's request to generate a draft plan, and every answer the route may give it.
 *
 * **The version is the one the page read.** The request states the journey version the page's own
 * journey read returned, never a value typed into a control or remembered across reloads. A journey
 * whose constraints moved on is refused as stale with both versions, which is the outcome this hook
 * reports; nothing about the page decides whether generation is allowed.
 *
 * **One key per attempt.** The replay key is minted for the exact request the learner sends and
 * remembered under `generationFingerprint`, so pressing the action again on the same request replays
 * the stored receipt instead of filing a second draft, while a request restated against the version a
 * reload reported is a different request with a fresh key. A key the server reports as already
 * bound to another request is spent, so it is dropped and the next start mints a fresh one instead
 * of meeting the same conflict again. Keys live in a ref: this component's memory, never browser
 * storage, a cookie or a URL.
 *
 * **Nothing is retried or re-read on its own.** A refusal is an outcome the page renders; the learner
 * chooses whether to read the journey again or send the same request again. This hook holds no timer
 * and no effect, so a stale answer can never replace the version on screen or generate a second
 * draft over the learner's head.
 */
import { useCallback, useRef, useState } from "react";
import { generateJourneyPlan, generationFingerprint } from "../../api/plans";
import type { PlanGenerationReceipt } from "../../api/plans";
import { failureInfo, isSessionExpiry } from "./planFailure";
import type { FailureInfo } from "./planFailure";

/** Sentence shown when a generation request did not reach the server. */
const GENERATION_FAILURE = "The draft plan was not generated: the request did not reach the server.";

/** What the last generation is doing, or what the server answered. */
export type PlanGenerationState =
  | { readonly kind: "idle" }
  | {
      /** The request is in flight; the control states which journey version it is planning from. */
      readonly kind: "generating";
      /** Journey version being submitted, so a disabled control still says what it is doing. */
      readonly journeyVersion: number;
    }
  | {
      /** The draft was generated, or the receipt the first attempt committed was replayed. */
      readonly kind: "committed";
      /** The receipt: the run, the plan version and the counts the draft schedules. */
      readonly receipt: PlanGenerationReceipt;
    }
  | {
      /** The journey moved on from the version this request planned from; nothing was generated. */
      readonly kind: "stale";
      /** Version this request asserted, which is the journey version the page displayed. */
      readonly expectedVersion: number;
      /** Version the refusal reported, or null when it carried no allowlisted value. */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    }
  | {
      /** The replay key already recorded a different request; nothing was written. */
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

/** Options one page passes to the generation hook. */
export type PlanGenerationOptions = {
  /** Journey the plan belongs to, or null before the journey read answered. */
  readonly journeyId: string | null;
  /** The session's CSRF token, or null while no session is held. */
  readonly csrfToken: string | null;
  /** Called after a commit, so the page can re-read the versions the server now holds. */
  readonly onCommitted?: (receipt: PlanGenerationReceipt) => void;
};

/** The generation surface of the plan page: its outcome and its two actions. */
export type PlanGenerationController = {
  /** What the last generation is doing, or what the server answered. */
  readonly state: PlanGenerationState;
  /** Reports whether a completed failure ended the session, so the shell can be told. */
  readonly sessionExpired: boolean;
  /** Generates one draft from the journey version the page read. */
  generate(expectedJourneyVersion: number): Promise<void>;
  /** Forgets the last outcome, which an explicit reload does before it re-reads the journey. */
  dismiss(): void;
};

/**
 * Holds the plan page's generation: the outcome, the session flag and the replay keys.
 * @param options Journey, session token and the callback a commit reports to.
 * @returns The outcome and the two actions the page offers.
 */
export function usePlanGeneration(options: PlanGenerationOptions): PlanGenerationController {
  const { journeyId, csrfToken, onCommitted } = options;
  const [state, setState] = useState<PlanGenerationState>({ kind: "idle" });
  const [sessionExpired, setSessionExpired] = useState(false);
  const keys = useRef<Map<string, string>>(new Map());

  /**
   * Returns the replay key this request owns, minting it on first use.
   * @param journey Journey the request is stated in.
   * @param expectedJourneyVersion Journey version the request states it plans from.
   * @returns The `Idempotency-Key` header value for that exact request.
   */
  const keyFor = useCallback((journey: string, expectedJourneyVersion: number): string => {
    const fingerprint = generationFingerprint({ journeyId: journey, expectedJourneyVersion });
    const remembered = keys.current.get(fingerprint);
    if (remembered !== undefined) {
      return remembered;
    }
    const minted = crypto.randomUUID();
    keys.current.set(fingerprint, minted);
    return minted;
  }, []);

  const dismiss = useCallback((): void => {
    setState({ kind: "idle" });
  }, []);

  const generate = useCallback(
    async (expectedJourneyVersion: number): Promise<void> => {
      if (journeyId === null || csrfToken === null) {
        // The control is disabled in this state; this guard keeps a programmatic call honest.
        return;
      }
      // A second send while one is in flight is ignored. Two clicks in the same tick can both reach
      // here before the state updates, and that case is harmless: both carry the key of the same
      // request, so the server replays the first attempt's receipt rather than filing twice.
      if (state.kind === "generating") {
        return;
      }
      setState({ kind: "generating", journeyVersion: expectedJourneyVersion });
      try {
        const outcome = await generateJourneyPlan({
          journeyId,
          expectedJourneyVersion,
          csrfToken,
          idempotencyKey: keyFor(journeyId, expectedJourneyVersion),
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
            // The key is bound to a different request, so it cannot be reused: forgetting it here
            // is what lets the next explicit start mint a fresh key.
            keys.current.delete(
              generationFingerprint({ journeyId, expectedJourneyVersion }),
            );
            setState({ kind: "conflict", message: outcome.message });
            return;
        }
      } catch (error: unknown) {
        setSessionExpired(isSessionExpiry(error));
        setState({ kind: "failed", failure: failureInfo(error, GENERATION_FAILURE) });
      }
    },
    [csrfToken, journeyId, keyFor, onCommitted, state.kind],
  );

  return { state, sessionExpired, generate, dismiss };
}
