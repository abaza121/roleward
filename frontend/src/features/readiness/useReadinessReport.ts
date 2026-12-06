/**
 * The one read the readiness page performs, reduced to the states the page can render.
 *
 * The hook owns the request lifecycle so the page owns only presentation: it starts one read for
 * the journey and plan version it was given, cancels the request when those arguments change or the
 * page unmounts, and reports exactly one of four states. No state is inferred from a response body
 * that the typed read rejected, and nothing is retried automatically: a retry is the reader
 * activating the page's own control, which is why `retry` exists as a value beside the state.
 *
 * `no_plan` merges two server answers that mean the same thing to a reader. A `NOT_FOUND` says the
 * journey has no approved plan version the session may report on; a report whose row list is empty
 * says the plan carries no reportable requirement. The contract publishes at least one row, so the
 * empty case is defensive, and it is stated as "nothing to report" rather than as readiness.
 */
import { useCallback, useEffect, useState } from "react";
import { ApiError, isNotFoundError } from "../../api/client";
import type { ApiErrorCode } from "../../api/client";
import { readJourneyReadiness } from "../../api/readiness";
import type { ReadinessReport } from "../../api/readiness";

/** What one failed read reported, as the page's error region renders it. */
export type ReadinessFailure = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** Whether the server said the same request may succeed later; false hides the retry control. */
  readonly retryable: boolean;
};

/** The four states one readiness read can put the page in. */
export type ReadinessState =
  | {
      /** The read is in flight and nothing has been rendered from it yet. */
      readonly kind: "loading";
    }
  | {
      /** The read returned a report with at least one row. */
      readonly kind: "ready";
      /** The report exactly as the route published it. */
      readonly report: ReadinessReport;
    }
  | {
      /** No approved plan version is reportable, or the report carries no row. */
      readonly kind: "no_plan";
    }
  | {
      /** The session was refused, so this page cannot read any journey record. */
      readonly kind: "refused";
    }
  | {
      /** Any other failed or unreadable answer, with the typed code it reported. */
      readonly kind: "failed";
      /** What the failure reported, without the response's own text. */
      readonly failure: ReadinessFailure;
    };

/** Arguments of the readiness hook. */
export type ReadinessReadArgs = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Exact approved plan version to report on, or null for the journey's active version. */
  readonly planVersion: number | null;
};

/** What the page receives from the hook: one state and the explicit way to read again. */
export type ReadinessReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: ReadinessState;
  /** Starts a fresh read, used by the page's own retry control. */
  readonly retry: () => void;
};

/** One settled read, remembered with the request it answered. */
type SettledRead = {
  /** Identity of the journey, plan version and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: ReadinessState;
};

/**
 * Builds the identity of one read attempt.
 *
 * The key is what makes the displayed state follow the request: a state is rendered only when its
 * key matches the current journey, plan version and attempt, so an answer that arrives after the
 * arguments changed can never stand in for the newer read.
 * @param journeyId Journey the read addresses.
 * @param planVersion Plan version pin, or null for the active one.
 * @param attempt How many retries have been requested.
 * @returns A stable identity for that one read.
 */
function readKey(journeyId: string, planVersion: number | null, attempt: number): string {
  return JSON.stringify([journeyId, planVersion, attempt]);
}

/**
 * Translates one caught failure into the state the page renders.
 *
 * A refused session is its own state because the reader must sign in again rather than retry; a
 * missing approved plan is its own state because retrying the same read would not approve one. Every
 * other failure keeps its typed code and retryability, and a thrown value that is not an `ApiError`
 * — a dropped connection — is reported as a retryable failure with no code.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused, no-plan or failed state for that failure.
 */
function failureState(error: unknown): ReadinessState {
  if (error instanceof ApiError) {
    if (error.status === 401 || error.code === "UNAUTHENTICATED") {
      return { kind: "refused" };
    }
    if (isNotFoundError(error)) {
      return { kind: "no_plan" };
    }
    return {
      kind: "failed",
      failure: { code: error.code, retryable: error.retryable },
    };
  }
  return { kind: "failed", failure: { code: null, retryable: true } };
}

/**
 * Reads one journey's readiness report and reports the state the page renders.
 *
 * One read runs per journey, plan version and attempt. The effect's cleanup marks the read
 * cancelled and aborts its request, so a response that arrives after the arguments changed cannot
 * replace the newer read's state. A retry increments the attempt counter, which is the only way a second read
 * starts: mounting, re-rendering or navigating within the page never repeats the request.
 * @param args Journey and the optional plan version pin.
 * @returns The current state and the retry action.
 */
export function useReadinessReport(args: ReadinessReadArgs): ReadinessReadResult {
  const { journeyId, planVersion } = args;
  const [settled, setSettled] = useState<SettledRead | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = readKey(journeyId, planVersion, attempt);
  // A new journey, pin or attempt has no answer yet, so the state is loading until one settles.
  // This is derived rather than assigned inside the effect, so a retry never renders a stale state.
  const state: ReadinessState = settled?.key === key ? settled.state : { kind: "loading" };

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    void readJourneyReadiness({ journeyId, planVersion, signal: controller.signal })
      .then((report) => {
        if (cancelled) {
          return;
        }
        // An empty report has nothing to report on, which the page presents as no approved plan;
        // it never becomes a "ready" page with zero groups and an implied result.
        setSettled({
          key,
          state:
            report.items.length === 0 ? { kind: "no_plan" } : { kind: "ready", report },
        });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: failureState(error) });
      });

    return () => {
      cancelled = true;
      // Aborting rejects the pending request; the answer is not recorded because its key is now
      // stale, and the effect never assigns a state that belongs to another read.
      controller.abort();
    };
  }, [journeyId, planVersion, attempt, key]);

  /**
   * Starts one fresh read of the same journey and plan version.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, retry };
}
