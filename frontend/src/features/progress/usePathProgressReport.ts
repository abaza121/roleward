/**
 * The path-progress read the progress page performs for its recorded-progress region.
 *
 * This hook reads `getPathProgress` and keeps the US-14 report apart from the page's own next-action
 * read and from the readiness read beside it: the region renders its pending, absent, refused or
 * failed state inside itself, so a path-progress refusal never removes a recommendation the progress
 * route already returned. `getPathProgress` is imported exactly as its module published it; this
 * hook owns no count, minute or skill rule and adds none.
 *
 * `enabled` is what keeps the page quiet: while the primary progress read has not settled on a
 * plan-pinned report there is nothing for this read to summarise, and a planless journey must not
 * spend a request to learn the same absence. The hook still exists in that state — it reports
 * `pending` and waits.
 *
 * **A documented 404 is an absence, not a defect.** The path-progress route answers `NOT_FOUND` when
 * this session cannot see the journey, it holds no stored path, or it holds no approved plan to
 * report against. That answer is `no_path`: the region states the absence and never renders a zero
 * in its place. Only a refusal or another failure is announced as an alert.
 */
import { useCallback, useEffect, useState } from "react";
import { getPathProgress } from "../../api/pathProgress";
import type { PathProgress } from "../../api/pathProgress";
import { failureFacts, isMissingRecord, isRefusal } from "./failures";
import type { ReadFailure } from "./failures";

/**
 * What a failed path-progress read reported: its closed code, or null when no documented envelope
 * answered, and whether the server said the same request may succeed later.
 */
export type PathProgressFailure = ReadFailure;

/** The five states the recorded-progress region can be in. */
export type PathProgressState =
  | {
      /** The read is pending, or the page has not enabled it yet. */
      readonly kind: "pending";
    }
  | {
      /** The read returned the step fold and the US-14 report, both exactly as published. */
      readonly kind: "ready";
      /** The whole path-progress document, member by member proved by the read. */
      readonly report: PathProgress;
    }
  | {
      /** The documented `NOT_FOUND` answer: no stored path progress this session can read. */
      readonly kind: "no_path";
    }
  | {
      /** The session was refused for the path-progress read. */
      readonly kind: "refused";
    }
  | {
      /** Any other failed or unreadable answer, with the typed code it reported. */
      readonly kind: "failed";
      /** What the failure reported, without the response's own text. */
      readonly failure: PathProgressFailure;
    };

/** Arguments of the path-progress hook. */
export type PathProgressReadArgs = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Whether the page has a settled plan-pinned report to read path progress beside. */
  readonly enabled: boolean;
};

/** What the recorded-progress region receives from the hook. */
export type PathProgressReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: PathProgressState;
  /** Starts a fresh read, used by the region's own retry control. */
  readonly retry: () => void;
};

/** One settled read, remembered with the request it answered. */
type SettledRead = {
  /** Identity of the journey and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: PathProgressState;
};

/**
 * Builds the identity of one path-progress read attempt.
 *
 * The read is addressed by the journey alone: the path-progress route reports the journey's active
 * path and plan, so there is no plan-version pin to include. The attempt counter is what makes a
 * retry a new request rather than a re-render of the previous answer.
 * @param journeyId Journey the read addresses.
 * @param attempt How many retries have been requested.
 * @returns A stable identity for that one read.
 */
function readKey(journeyId: string, attempt: number): string {
  return JSON.stringify([journeyId, attempt]);
}

/**
 * Translates one caught failure into the region's state.
 *
 * The documented `NOT_FOUND` answer is this read's absence, kept apart from a defect so the region
 * can state it as an absence; a refused session needs a new session and is never offered a retry.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused, absent or failed state for that failure.
 */
function failureState(error: unknown): PathProgressState {
  if (isRefusal(error)) {
    return { kind: "refused" };
  }
  if (isMissingRecord(error)) {
    return { kind: "no_path" };
  }
  return { kind: "failed", failure: failureFacts(error) };
}

/**
 * Reads the journey's recorded work and stored skill evidence, when the page enables it.
 *
 * One read runs per journey and attempt, and only while `enabled`. The cleanup aborts the request
 * and marks it cancelled, so an answer belonging to a changed journey or a superseded retry never
 * becomes the shown state.
 * @param args Journey and whether the page has a settled report to place this one beside.
 * @returns The current state and the retry action.
 */
export function usePathProgressReport(args: PathProgressReadArgs): PathProgressReadResult {
  const { journeyId, enabled } = args;
  const [settled, setSettled] = useState<SettledRead | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = readKey(journeyId, attempt);
  // No settled answer for this key means the region is pending; enabling the read starts the effect.
  const state: PathProgressState = settled?.key === key ? settled.state : { kind: "pending" };

  useEffect(() => {
    if (!enabled) {
      // The page has no settled plan-pinned report to summarise beside, so no request is sent.
      return;
    }
    const controller = new AbortController();
    let cancelled = false;

    void getPathProgress({ journeyId, signal: controller.signal })
      .then((report) => {
        if (cancelled) {
          return;
        }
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
      controller.abort();
    };
  }, [journeyId, attempt, key, enabled]);

  /**
   * Starts one fresh read of the same journey's path progress.
   * @returns Nothing; the attempt counter moves and the effect reads again when enabled.
   */
  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, retry };
}
