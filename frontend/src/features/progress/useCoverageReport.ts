/**
 * The readiness read the progress page performs for its coverage region, reduced to states.
 *
 * This hook reads `readJourneyReadiness` and keeps the coverage rows apart from the page's own
 * next-action read: the coverage region renders its pending, absent, refused or failed state inside
 * itself, so a readiness refusal never removes a recommendation the progress route already
 * returned. `readJourneyReadiness` is imported exactly as W.07 published it; this module owns no
 * readiness rule and adds none.
 *
 * `enabled` is what keeps the page honest and quiet: while the primary progress read has not
 * settled on a plan-pinned report there is nothing for coverage to compare against, so no request
 * is sent. The hook still exists in that state — it reports `loading` and waits.
 */
import { useCallback, useEffect, useState } from "react";
import { readJourneyReadiness } from "../../api/readiness";
import type { ReadinessReport } from "../../api/readiness";
import { failureFacts, isMissingRecord, isRefusal } from "./failures";
import type { ReadFailure } from "./failures";

/** The five states the coverage region can be in. */
export type CoverageState =
  | {
      /** The read is pending, or the page has not enabled it yet. */
      readonly kind: "loading";
    }
  | {
      /** The read returned a report with at least one requirement row. */
      readonly kind: "ready";
      /** The readiness report exactly as the route published it. */
      readonly report: ReadinessReport;
    }
  | {
      /** No approved plan version is reportable, or the report carries no requirement row. */
      readonly kind: "no_plan";
    }
  | {
      /** The session was refused for the readiness read. */
      readonly kind: "refused";
    }
  | {
      /** Any other failed or unreadable answer, with the typed code it reported. */
      readonly kind: "failed";
      /** What the failure reported, without the response's own text. */
      readonly failure: ReadFailure;
    };

/** Arguments of the coverage hook. */
export type CoverageReadArgs = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Exact approved plan version to report on, or null for the journey's active version. */
  readonly planVersion: number | null;
  /** Whether the page has a plan-pinned progress report to show coverage beside. */
  readonly enabled: boolean;
};

/** What the coverage region receives from the hook. */
export type CoverageReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: CoverageState;
  /** Starts a fresh read, used by the coverage region's own retry control. */
  readonly retry: () => void;
};

/** One settled read, remembered with the request it answered. */
type SettledRead = {
  /** Identity of the journey, plan version and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: CoverageState;
};

/**
 * Builds the identity of one coverage read attempt.
 * @param journeyId Journey the read addresses.
 * @param planVersion Plan version pin, or null for the active one.
 * @param attempt How many retries have been requested.
 * @returns A stable identity for that one read.
 */
function readKey(journeyId: string, planVersion: number | null, attempt: number): string {
  return JSON.stringify([journeyId, planVersion, attempt]);
}

/**
 * Translates one caught failure into the coverage region's state.
 *
 * The three outcomes are the same three the progress read distinguishes, kept here so the region
 * states its own refusal rather than borrowing the page's alert.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused, no-plan or failed state for that failure.
 */
function failureState(error: unknown): CoverageState {
  if (isRefusal(error)) {
    return { kind: "refused" };
  }
  if (isMissingRecord(error)) {
    return { kind: "no_plan" };
  }
  return { kind: "failed", failure: failureFacts(error) };
}

/**
 * Reads the readiness report the coverage region presents, when the page enables it.
 *
 * One read runs per journey, plan version and attempt, and only while `enabled`. The cleanup
 * aborts the request and marks it cancelled, so an answer belonging to a changed journey or a
 * superseded retry never becomes the shown state. An empty row list is `no_plan`: the region has
 * nothing to count, and an empty count must be stated rather than shown as a clean zero.
 * @param args Journey, optional plan version pin and whether the read is enabled.
 * @returns The current state and the retry action.
 */
export function useCoverageReport(args: CoverageReadArgs): CoverageReadResult {
  const { journeyId, planVersion, enabled } = args;
  const [settled, setSettled] = useState<SettledRead | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = readKey(journeyId, planVersion, attempt);
  // No settled answer for this key means the region is pending; enabling the read starts the effect.
  const state: CoverageState = settled?.key === key ? settled.state : { kind: "loading" };

  useEffect(() => {
    if (!enabled) {
      // The page has no plan-pinned report to place coverage beside, so no request is sent.
      return;
    }
    const controller = new AbortController();
    let cancelled = false;

    void readJourneyReadiness({ journeyId, planVersion, signal: controller.signal })
      .then((report) => {
        if (cancelled) {
          return;
        }
        // A report with no requirement row has nothing to count; the region states that instead of
        // rendering three empty groups that would read as a result.
        setSettled({
          key,
          state: report.items.length === 0 ? { kind: "no_plan" } : { kind: "ready", report },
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
      controller.abort();
    };
  }, [journeyId, planVersion, attempt, key, enabled]);

  /**
   * Starts one fresh coverage read of the same journey and plan version.
   * @returns Nothing; the attempt counter moves and the effect reads again when enabled.
   */
  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, retry };
}
