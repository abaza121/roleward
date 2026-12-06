/**
 * The one read the progress page performs, reduced to the states the page can render.
 *
 * The hook owns the request lifecycle so the page owns only presentation: it starts one read for
 * the journey and plan version it was given, cancels the request when those arguments change or the
 * page unmounts, and reports exactly one state. No state is inferred from a body that the typed read
 * rejected, and nothing is retried automatically — a retry is the reader activating the page's own
 * control, which is why `retry` exists beside the state.
 *
 * A report whose `next_action` is null is `ready`, not an error and not a coverage state: the route
 * answered the question it publishes. Which of the two conditions produced the absence is not
 * published, so the hook records only the document and the page states only what it said.
 */
import { useCallback, useEffect, useState } from "react";
import { readJourneyProgress } from "../../api/progress";
import type { NextActionReport } from "../../api/progress";
import { failureFacts, isMissingRecord, isRefusal } from "./failures";
import type { ReadFailure } from "./failures";

/** The five states one progress read can put the page in. */
export type ProgressState =
  | {
      /** The read is in flight and nothing has been rendered from it yet. */
      readonly kind: "loading";
    }
  | {
      /** The read returned a report, whether or not it recommends an activity. */
      readonly kind: "ready";
      /** The report exactly as the route published it. */
      readonly report: NextActionReport;
    }
  | {
      /** No approved plan version is reportable for this journey and session. */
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
      readonly failure: ReadFailure;
    };

/** Arguments of the progress hook. */
export type ProgressReadArgs = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Exact approved plan version to report on, or null for the journey's active version. */
  readonly planVersion: number | null;
};

/** What the page receives from the hook: one state and the explicit way to read again. */
export type ProgressReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: ProgressState;
  /** Starts a fresh read, used by the page's own retry control. */
  readonly retry: () => void;
};

/** One settled read, remembered with the request it answered. */
type SettledRead = {
  /** Identity of the journey, plan version and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: ProgressState;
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
 * missing approved plan is its own state because retrying the same read cannot approve one. Every
 * other failure keeps its typed code and retryability.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused, no-plan or failed state for that failure.
 */
function failureState(error: unknown): ProgressState {
  if (isRefusal(error)) {
    return { kind: "refused" };
  }
  if (isMissingRecord(error)) {
    return { kind: "no_plan" };
  }
  return { kind: "failed", failure: failureFacts(error) };
}

/**
 * Reads one journey's next-action report and reports the state the page renders.
 *
 * One read runs per journey, plan version and attempt. The effect's cleanup marks the read
 * cancelled and aborts its request, so a response that arrives after the arguments changed cannot
 * replace the newer read's state. A retry increments the attempt counter, which is the only way a
 * second read starts: mounting, re-rendering or navigating within the page never repeats the
 * request.
 * @param args Journey and the optional plan version pin.
 * @returns The current state and the retry action.
 */
export function useProgressReport(args: ProgressReadArgs): ProgressReadResult {
  const { journeyId, planVersion } = args;
  const [settled, setSettled] = useState<SettledRead | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = readKey(journeyId, planVersion, attempt);
  // A new journey, pin or attempt has no answer yet, so the state is loading until one settles.
  // This is derived rather than assigned inside the effect, so a retry never renders a stale state.
  const state: ProgressState = settled?.key === key ? settled.state : { kind: "loading" };

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    void readJourneyProgress({ journeyId, planVersion, signal: controller.signal })
      .then((report) => {
        if (cancelled) {
          return;
        }
        // A null next action is the route's own answer, so it is recorded as a readable report and
        // never folded into the no-plan state: the two absences are different documents.
        setSettled({ key, state: { kind: "ready", report } });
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
