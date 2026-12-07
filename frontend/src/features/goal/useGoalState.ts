/**
 * The three reads the goal page performs, each reduced to the states the page can render.
 *
 * The hooks own the request lifecycle so the page owns only presentation: each starts one read for
 * the journey it was given, cancels it when the journey changes or the page unmounts, and reports
 * exactly one state. Nothing is retried automatically — a retry is the reader activating the page's
 * own control — and no state is inferred from a body a typed read rejected.
 *
 * Three distinctions are made here rather than in the page.
 *
 * **No goal is not a failure.** The goal route answers `NOT_FOUND` for a journey whose goal has not
 * been stated yet, so that absence is its own state and the page opens its editor instead of an
 * error. An unknown journey and another account's journey answer identically, and the page says one
 * absence rather than guessing which it was.
 *
 * **`not_covered` is an answer.** A goal whose targets the reviewed catalogue cannot cover is
 * returned by the seam as an explicit member, and the page renders it as a state, never as an error.
 *
 * **A goal that exists has a gap.** The gap read is a second request because it derives over the
 * goal's prerequisite closure, so the page reads it only once the goal read settled with a goal, and
 * it reports `no_goal` for the same `NOT_FOUND` a journey without a goal answers.
 */
import { useCallback, useEffect, useState } from "react";
import { getGoal, listGoalTemplates } from "../../api/goal";
import type { GoalRead, GoalTemplate } from "../../api/goal";
import { getGoalGap } from "../../api/goalGap";
import type { GoalGap } from "../../api/goalGap";
import { failureFacts, isMissingRecord, isRefusal } from "./goalFailure";
import type { ReadFailure } from "./goalFailure";

/** The states one goal read can put the page in. */
export type GoalState =
  | {
      /** The read is in flight and nothing has been rendered from it yet. */
      readonly kind: "loading";
    }
  | {
      /** The journey stated a goal, which the route answered with its version. */
      readonly kind: "ready";
      /** The goal document exactly as the route published it. */
      readonly goal: import("../../api/goal").Goal;
    }
  | {
      /** The reviewed catalogue cannot cover the goal it was asked to cover, so no target was made. */
      readonly kind: "not_covered";
      /** The server's own bounded explanation and review request, or null when it publishes none. */
      readonly reason: string | null;
    }
  | {
      /** This journey holds no goal yet, so the page opens its editor on empty answers. */
      readonly kind: "no_goal";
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

/** The states the reviewed template read can put the picker in. */
export type TemplatesState =
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly templates: readonly GoalTemplate[] }
  | { readonly kind: "failed"; readonly failure: ReadFailure };

/** The states the gap read can put the report in. */
export type GapState =
  | { readonly kind: "idle" }
  | { readonly kind: "loading" }
  | { readonly kind: "ready"; readonly gap: GoalGap }
  | { readonly kind: "no_goal" }
  | { readonly kind: "refused" }
  | { readonly kind: "failed"; readonly failure: ReadFailure };

/** One settled goal read, remembered with the request it answered. */
type SettledGoal = {
  /** Identity of the journey and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: GoalState;
};

/** One settled gap read, remembered with the request it answered. */
type SettledGap = {
  /** Identity of the journey, goal version and attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: GapState;
};

/**
 * Narrows one goal seam answer into the page's state.
 * @param read The seam's published union for this journey.
 * @returns The ready, not-covered or no-goal state the page renders.
 */
function goalStateOf(read: GoalRead): GoalState {
  return read.kind === "goal"
    ? { kind: "ready", goal: read.goal }
    : { kind: "not_covered", reason: read.reason };
}

/**
 * Builds the identity of one goal read attempt.
 * @param journeyId Journey the read addresses.
 * @param attempt How many retries have been requested.
 * @returns A stable identity for that one read.
 */
function goalKey(journeyId: string, attempt: number): string {
  return JSON.stringify(["goal", journeyId, attempt]);
}

/** What one goal read returns: the state, the explicit way to read again and a revision's answer. */
export type GoalReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: GoalState;
  /** Starts a fresh read, used by the page's own retry control and after a stale refusal. */
  readonly retry: () => void;
  /**
   * Records the goal version a write returned, so the page renders that document.
   *
   * A goal write and a target revision both answer with the committed version. Recording it here
   * keeps the page from reading the same document back a second time, and it changes the version the
   * gap hook keys on, so the gap is derived for the version the server just wrote rather than for the
   * one on screen before the write.
   */
  readonly accept: (read: GoalRead) => void;
  /**
   * Reads the goal again without replacing what is on screen while the read is in flight.
   *
   * A stale refusal means the page's version is not the server's, and that is worth knowing before
   * the learner decides what to do. Replacing the rendered goal with a loading state for the length of
   * the request would unmount the editor and discard the change the learner had chosen, so this read
   * keeps the current document rendered and swaps in the answer when it arrives.
   */
  readonly reload: () => void;
};

/**
 * Reads the journey's current goal version and reports the state the page renders.
 *
 * The effect's cleanup marks the read cancelled and aborts its request, so an answer that arrives
 * after the journey changed cannot replace the newer read's state. A retry is the only way a read
 * starts: mounting, re-rendering or a state change of the page never repeats it.
 * @param journeyId Journey whose goal is read, from the caller's authorised read.
 * @returns The current state and the retry action.
 */
export function useGoalRead(journeyId: string): GoalReadResult {
  const [settled, setSettled] = useState<SettledGoal | null>(null);
  const [attempt, setAttempt] = useState(0);
  // The journey whose last read was quiet, or null after a normal retry. A reload keeps its journey's
  // rendered answer on screen until the new one arrives, so holding the journey rather than a flag
  // means a quiet read can never carry one journey's document over another's.
  const [quietJourney, setQuietJourney] = useState<string | null>(null);
  const key = goalKey(journeyId, attempt);
  // A new journey or attempt has no answer yet, so the state is loading until one settles. This is
  // derived rather than assigned in the effect, so a retry never renders the previous answer.
  const answered = settled?.key === key ? settled.state : null;
  const held = quietJourney === journeyId && settled !== null ? settled.state : null;
  const state: GoalState = answered ?? held ?? { kind: "loading" };

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    void getGoal(journeyId, { signal: controller.signal })
      .then((read) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: goalStateOf(read) });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: goalFailureState(error) });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [journeyId, key]);

  /**
   * Starts one fresh read of the same journey's goal.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const retry = useCallback((): void => {
    setQuietJourney(null);
    setAttempt((previous) => previous + 1);
  }, []);

  /**
   * Starts one read that keeps the rendered document until its answer arrives.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const reload = useCallback((): void => {
    setQuietJourney(journeyId);
    setAttempt((previous) => previous + 1);
  }, [journeyId]);

  // The committed version replaces the answer for the attempt on screen, which is the one the write
  // answered and the one the gap hook is keyed on. The effect does not run again: the key is unchanged
  // and the write has already proved the version a read would have fetched.
  const accept = useCallback(
    (read: GoalRead): void => {
      setQuietJourney(null);
      setSettled({ key, state: goalStateOf(read) });
    },
    [key],
  );

  return { state, retry, accept, reload };
}

/**
 * Translates one caught failure of the goal read into the state the page renders.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused, no-goal or failed state for that failure.
 */
function goalFailureState(error: unknown): GoalState {
  if (isRefusal(error)) {
    return { kind: "refused" };
  }
  if (isMissingRecord(error)) {
    return { kind: "no_goal" };
  }
  return { kind: "failed", failure: failureFacts(error) };
}

/** What one template read returns: the state and the explicit way to read again. */
export type TemplatesReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: TemplatesState;
  /** Starts a fresh read of the catalogue. */
  readonly retry: () => void;
};

/** One settled template read, remembered with the request it answered. */
type SettledTemplates = {
  /** Identity of the attempt this answer belongs to. */
  readonly key: string;
  /** The state that answer produced. */
  readonly state: TemplatesState;
};

/**
 * Reads the reviewed goal templates the picker offers.
 *
 * The catalogue is shared reviewed content, so this read takes no journey and returns the same
 * documents for every learner; the picker therefore never depends on which journey is open. An empty
 * catalogue is a readable answer and is rendered as the reason a template goal cannot be saved,
 * because the page never invents a template.
 * @returns The current state and the retry action.
 */
export function useGoalTemplates(): TemplatesReadResult {
  const [settled, setSettled] = useState<SettledTemplates | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify(["templates", attempt]);
  const state: TemplatesState = settled?.key === key ? settled.state : { kind: "loading" };

  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;

    void listGoalTemplates({ signal: controller.signal })
      .then((catalog) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: { kind: "ready", templates: catalog.templates } });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: { kind: "failed", failure: failureFacts(error) } });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [key]);

  /**
   * Starts one fresh read of the template catalogue.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const retry = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, retry };
}

/** What one gap read returns: the state and the explicit way to read again. */
export type GapReadResult = {
  /** The state to render; exactly one member of the union. */
  readonly state: GapState;
  /** Starts a fresh gap read, used after a save and by the page's own retry control. */
  readonly read: () => void;
};

/**
 * Reads the journey's derived gap once a goal version is known.
 *
 * The read is skipped entirely while the goal is unknown or absent, so a journey with no goal issues
 * one request rather than two. The goal version is part of the request's identity, so saving a new
 * goal version re-reads the gap instead of showing the previous version's report, and an answer that
 * belongs to an older version is discarded rather than rendered.
 * @param journeyId Journey whose gap is read, from the caller's authorised read.
 * @param goalVersion Current goal version, or null when no goal version is known yet.
 * @returns The current state and the action that reads again.
 */
export function useGoalGap(journeyId: string, goalVersion: number | null): GapReadResult {
  const [settled, setSettled] = useState<SettledGap | null>(null);
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify(["gap", journeyId, goalVersion, attempt]);
  const state: GapState =
    goalVersion === null ? { kind: "idle" } : settled?.key === key ? settled.state : { kind: "loading" };

  useEffect(() => {
    if (goalVersion === null) {
      return;
    }
    const controller = new AbortController();
    let cancelled = false;

    void getGoalGap({ journeyId, signal: controller.signal })
      .then((gap) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: { kind: "ready", gap } });
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setSettled({ key, state: gapFailureState(error) });
      });

    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [journeyId, goalVersion, key]);

  /**
   * Starts one fresh read of the journey's gap.
   * @returns Nothing; the attempt counter moves and the effect reads again.
   */
  const read = useCallback((): void => {
    setAttempt((previous) => previous + 1);
  }, []);

  return { state, read };
}

/**
 * Translates one caught failure of the gap read into the state the report renders.
 * @param error Value caught from the read, still unknown until narrowed here.
 * @returns The refused, no-goal or failed state for that failure.
 */
function gapFailureState(error: unknown): GapState {
  if (isRefusal(error)) {
    return { kind: "refused" };
  }
  if (isMissingRecord(error)) {
    return { kind: "no_goal" };
  }
  return { kind: "failed", failure: failureFacts(error) };
}
