/**
 * The reads and the one write the path page performs, each reduced to the states the page renders.
 *
 * The hooks own the request lifecycle so the page owns only presentation: the path read starts once
 * for the journey it was given, the progress read starts once that path is known, and both cancel
 * their request when the journey changes or the page unmounts. Nothing is retried automatically — a
 * retry is the reader activating the page's own control — and no state is inferred from a body a
 * typed read rejected.
 *
 * Three distinctions are made here rather than in the page.
 *
 * **`not_covered` is an answer, not a failure.** A path the reviewed content cannot derive is
 * returned by `api/path.ts` as an explicit member, so the page renders it as a state with what the
 * learner can do instead. It is not an error banner and not a retry loop, because no retry of the
 * same read can change the reviewed content.
 *
 * **No approved plan is not a defect.** The progress route answers `NOT_FOUND` for a journey whose
 * path exists but whose plan is not approved yet, identically to an unknown journey. The page says
 * that no approved plan is reportable rather than showing an empty metric or a retry that cannot
 * succeed on its own.
 *
 * **A skip is a learner action, then a re-read.** The write records the skip with the learner's own
 * reason and the page then reads the fold again; the hook never patches a step's state locally, so a
 * step can only read `skipped` because the server folded a recorded event.
 */
import { useCallback, useEffect, useState } from "react";
import { getPath } from "../../api/path";
import type { SkillPathVersion } from "../../api/path";
import { getPathProgress } from "../../api/pathProgress";
import type { PathProgress } from "../../api/pathProgress";
import { failureFacts, isMissingRecord, isRefusal } from "./pathFailure";
import type { ReadFailure } from "./pathFailure";

/** The states the path read can put the page in. */
export type PathState =
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly path: SkillPathVersion }
  | { readonly kind: "not_covered"; readonly reason: string | null }
  | { readonly kind: "refused" }
  | { readonly kind: "failed"; readonly failure: ReadFailure };

/** The states the progress read can put the page in. */
export type ProgressState =
  | { readonly kind: "idle" }
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly progress: PathProgress }
  | { readonly kind: "no_plan" }
  | { readonly kind: "refused" }
  | { readonly kind: "failed"; readonly failure: ReadFailure };

/** One settled path read, remembered with the request it answered. */
type SettledPath = {
  /** Identity of the journey and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: PathState;
};

/** One settled progress read, remembered with the request it answered. */
type SettledProgress = {
  /** Identity of the journey, path version and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: ProgressState;
};

/**
 * Builds the identity of one path read attempt.
 * @param journeyId Journey the read addresses.
 * @param attempt How many retries have been requested.
 * @returns A stable identity for that one read.
 */
function pathKey(journeyId: string, attempt: number): string {
  return JSON.stringify(["path", journeyId, attempt]);
}

/**
 * Translates one caught failure of the path read into the state the page renders.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused or failed state for that failure.
 */
function pathFailureState(error: unknown): PathState {
  if (isRefusal(error)) {
    return { kind: "refused" };
  }
  return { kind: "failed", failure: failureFacts(error) };
}

/**
 * Translates one caught failure of the progress read into the state the page renders.
 *
 * A missing record is the route's own answer for a journey with no stored path or no approved plan,
 * so it is its own state; a refused session and an unreadable document stay failures the page names.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused, no-plan or failed state for that failure.
 */
function progressFailureState(error: unknown): ProgressState {
  if (isRefusal(error)) {
    return { kind: "refused" };
  }
  if (isMissingRecord(error)) {
    return { kind: "no_plan" };
  }
  return { kind: "failed", failure: failureFacts(error) };
}

/** What one path read returns: the state and the explicit way to read again. */
export type PathReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: PathState;
  /** Starts a fresh read, used by the page's own retry control. */
  readonly retry: () => void;
};

/**
 * Reads the journey's current path version or its not-covered answer.
 *
 * The effect's cleanup marks the read cancelled and aborts its request, so an answer that arrives
 * after the journey changed cannot replace the newer read's state. A retry is the only way a read
 * starts: mounting, re-rendering or a state change of the page never repeats it.
 * @param journeyId Journey whose path is read, from the caller's authorised read.
 * @returns The current state and the retry action.
 */
export function usePathRead(journeyId: string): PathReadResult {
  const [settled, setSettled] = useState<SettledPath | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = pathKey(journeyId, attempt);
  // A new journey or attempt has no answer yet, so the state is loading until one settles. This is
  // derived rather than assigned in the effect, so a retry never renders the previous answer.
  const state: PathState = settled?.key === key ? settled.state : { kind: "loading" };

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    void getPath({ journeyId, signal: controller.signal })
      .then((read) => {
        if (cancelled) {
          return;
        }
        setSettled({
          key,
          state:
            read.kind === "path"
              ? { kind: "ready", path: read.path }
              : { kind: "not_covered", reason: read.reason },
        });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: pathFailureState(error) });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [journeyId, key]);

  /**
   * Starts one fresh read of the same journey's path.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, retry };
}

/** What one progress read returns: the state and the explicit way to read again. */
export type ProgressReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: ProgressState;
  /** Starts a fresh read, used after a recorded skip and by the page's retry control. */
  readonly read: () => void;
};

/**
 * Reads the journey's step fold and US-14 report once a path version is known.
 *
 * The read is skipped entirely while the path is unknown or not covered, so a journey with no
 * derivable path issues one request rather than two. The path version is part of the request's
 * identity, so a new path version re-reads progress instead of showing the previous version's fold,
 * and an answer that belongs to an older version is discarded rather than rendered.
 * @param journeyId Journey whose progress is read, from the caller's authorised read.
 * @param pathVersion Current path version, or null when no path version is known yet.
 * @returns The current state and the action that reads again.
 */
export function useProgressRead(
  journeyId: string,
  pathVersion: number | null,
): ProgressReadResult {
  const [settled, setSettled] = useState<SettledProgress | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify(["progress", journeyId, pathVersion, attempt]);
  const state: ProgressState =
    pathVersion === null
      ? { kind: "idle" }
      : settled?.key === key
        ? settled.state
        : { kind: "loading" };

  useEffect(() => {
    if (pathVersion === null) {
      return;
    }
    const controller = new AbortController();
    let cancelled = false;

    void getPathProgress({ journeyId, signal: controller.signal })
      .then((progress) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: { kind: "ready", progress } });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: progressFailureState(error) });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [journeyId, pathVersion, key]);

  /**
   * Starts one fresh read of the journey's progress.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const read = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, read };
}
