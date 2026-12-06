/**
 * The bootstrap that takes a session from the next action to its first study turn, and the states
 * the page renders while it does.
 *
 * The order is the contract's: read the next action, prepare or reuse the activity's source pack,
 * materialise or replay the lesson against that pack, then start or resume the session. Every step
 * is idempotent on the server — preparation reuses an adequate pack, materialisation replays the
 * committed lesson for an identical pin set, and session start resumes the latest resumable
 * session with its last turn and draft. A reload therefore repeats the same four calls and receives
 * the same material, which is why this hook persists nothing: there is no browser storage, no
 * cached lesson and no remembered session.
 *
 * The runtime's own decisions are kept as sent. A null next action is an announced state rather
 * than an error, a blocked pack stops the sequence and is announced without being materialised, and
 * any refusal is reported with the step it belongs to and the typed code the server published. The
 * one acceptance this hook sends is `accept_limited_pack` for a pack the runtime already reported
 * limited; the page announces that state in its banner immediately, so the acceptance is never
 * silent.
 */
import { useCallback, useEffect, useState } from "react";
import type { SessionView } from "../../api/client";
import { prepareSourcePack } from "../../api/notebook";
import type { PackPreparation } from "../../api/notebook";
import { readJourneyProgress } from "../../api/progress";
import type { NextAction, NextActionReport } from "../../api/progress";
import { materialiseLesson, startOrResumeSession } from "../../api/sessions";
import type {
  LessonMaterialisation,
  LessonPackStatus,
  SessionStart,
} from "../../api/sessions";
import { toFailureInfo } from "./notebookFailure";
import type { FailureInfo } from "./useNotebookSources";

/** The four requests of the bootstrap, in the order the page issues them. */
export type BootstrapStep = "progress" | "pack" | "lesson" | "session";

/** Everything a successful bootstrap holds: the recommendation, the pack, the lesson and the session. */
export type BootstrapOutcome = {
  /** The next-action report the progress read published. */
  readonly report: NextActionReport;
  /** The one activity the report recommended. */
  readonly action: NextAction;
  /** The objective the pack was prepared for, taken from the recommendation. */
  readonly objectiveId: string;
  /** The prepared or reused pack with the sources it assessed. */
  readonly preparation: PackPreparation;
  /** The materialised or replayed lesson, with its pack status and limited objectives. */
  readonly materialised: LessonMaterialisation;
  /** The session start's response: the pinned lesson, rubric, session, resume state and draft. */
  readonly start: SessionStart;
};

/** The states the page renders while the four steps run. */
export type BootstrapState =
  | {
      /** No session is presented, so no request was sent and the page shows its own notice. */
      readonly kind: "idle";
    }
  | {
      /** One step is in flight; the page names it and sends nothing else. */
      readonly kind: "reading";
      /** Which request the page is waiting on. */
      readonly step: BootstrapStep;
    }
  | {
      /** The runtime recommended no activity; the page announces that state. */
      readonly kind: "no_next_action";
      /** The report, whose `next_action` is null. */
      readonly report: NextActionReport;
    }
  | {
      /** The pack is blocked, so no lesson is materialised and no session is started. */
      readonly kind: "pack_blocked";
      /** The blocked preparation, with its reasons and coverage. */
      readonly preparation: PackPreparation;
    }
  | {
      /** One step was refused or unreadable; the page names the step and the typed code. */
      readonly kind: "failed";
      /** The step whose request failed. */
      readonly step: BootstrapStep;
      /** What the failure reported. */
      readonly failure: FailureInfo;
    }
  | {
      /** All four steps settled; the page renders the lesson, rubric and conversation. */
      readonly kind: "ready";
      /** The four server documents the page reads from. */
      readonly outcome: BootstrapOutcome;
    };

/** Options the page supplies to the bootstrap. */
export type UseNotebookBootstrapOptions = {
  /** Journey the page was opened for, from the caller's authorised read. */
  readonly journeyId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
};

/** The bootstrap state and the one action that repeats the sequence. */
export type NotebookBootstrapModel = {
  /** One state the page renders. */
  readonly state: BootstrapState;
  /** Repeats the four steps from the progress read, reusing the server's own replay behaviour. */
  readonly restart: () => void;
};

/** The sentence the page shows while each step is in flight. */
export const STEP_LABELS: Readonly<Record<BootstrapStep, string>> = {
  progress: "Reading the next action the plan recommends.",
  pack: "Preparing or reusing the source pack for that activity and its first objective.",
  lesson: "Materialising the lesson against the pack, or replaying the committed one.",
  session: "Starting or resuming the study session, with its last turn and retained draft.",
};

/** Fixed sentence the progress step shows when its request failed. */
const PROGRESS_FALLBACK = "The next action could not be read.";

/** Fixed sentence the pack step shows when its request failed. */
const PACK_FALLBACK = "The source pack could not be prepared.";

/** Fixed sentence the lesson step shows when its request failed. */
const LESSON_FALLBACK = "The lesson could not be materialised.";

/** Fixed sentence the session step shows when its request failed. */
const SESSION_FALLBACK = "The study session could not be started or resumed.";

/** The sentence one step's refusal falls back to when the request never reached the server. */
const STEP_FALLBACKS: Readonly<Record<BootstrapStep, string>> = {
  progress: PROGRESS_FALLBACK,
  pack: PACK_FALLBACK,
  lesson: LESSON_FALLBACK,
  session: SESSION_FALLBACK,
};

/** Fixed sentence a recommendation without an objective is announced with. */
const NO_OBJECTIVE =
  "The recommended activity states no objective, so no pack can be prepared and nothing is read " +
  "in its place.";

/** What a limited lesson reports: its status, the objectives marked limited, and the acceptance. */
export type LimitedReport = {
  /** Status the pack or the lesson reported. */
  readonly status: LessonPackStatus;
  /** Objectives the lesson was marked limited for, exactly as the server listed them. */
  readonly objectiveIds: readonly string[];
  /** Whether the page materialised the lesson with `accept_limited_pack`. */
  readonly accepted: boolean;
};

/**
 * Reads the limited state one bootstrap outcome reports.
 *
 * A limited pack, a lesson materialised from a limited pack, a non-empty limited-objective list and
 * an accepted limited pack are four published signals of the same state; the first three are read
 * from the outcome as sent, and the banner names them without guessing which objective is short.
 * @param outcome The successful bootstrap.
 * @returns The limited report, or null when every published signal is absent.
 */
export function limitedReport(outcome: BootstrapOutcome): LimitedReport | null {
  const lesson = outcome.materialised;
  const limited =
    lesson.pack_status === "limited" ||
    outcome.preparation.pack.status === "limited" ||
    lesson.limited_objective_ids.length > 0 ||
    lesson.accepted_limited_pack;
  if (!limited) {
    return null;
  }
  return {
    status: lesson.pack_status,
    objectiveIds: lesson.limited_objective_ids,
    accepted: lesson.accepted_limited_pack,
  };
}

/**
 * Runs the four bootstrap steps and holds their state.
 * @param options Journey and the session view the page holds.
 * @returns One state to render and the action that repeats the sequence.
 */
export function useNotebookBootstrap(
  options: UseNotebookBootstrapOptions,
): NotebookBootstrapModel {
  const [state, setState] = useState<BootstrapState>({ kind: "idle" });
  const [attempt, setAttempt] = useState(0);
  const ownerId = options.session?.owner_id ?? null;
  const csrfToken = options.session?.csrf_token ?? null;

  useEffect(() => {
    if (ownerId === null || csrfToken === null) {
      // No session means no request, so the effect has nothing to synchronise and the model
      // reports the idle state below rather than writing one from inside the effect.
      return;
    }
    // The progress read is the one request with an abort signal; cancelling it on unmount stops a
    // reload from resolving into a page that no longer exists.
    const abort = new AbortController();
    let cancelled = false;
    let step: BootstrapStep = "progress";

    /**
     * Reports the step that failed with the sentence and typed code the page renders.
     * @param error Value caught from the failed request.
     */
    const fail = (error: unknown): void => {
      if (!cancelled) {
        setState({
          kind: "failed",
          step,
          failure: toFailureInfo(error, STEP_FALLBACKS[step]),
        });
      }
    };

    /**
     * Issues the four requests in order, stopping on the first published state that ends the sequence.
     */
    const run = async (): Promise<void> => {
      try {
        setState({ kind: "reading", step });
        const report = await readJourneyProgress({
          journeyId: options.journeyId,
          signal: abort.signal,
        });
        if (cancelled) {
          return;
        }
        const action = report.next_action ?? null;
        if (action === null) {
          // A null recommendation is the route's own answer, not a failure: it is announced.
          setState({ kind: "no_next_action", report });
          return;
        }
        const objectiveId = action.objective_ids[0];
        if (objectiveId === undefined) {
          setState({
            kind: "failed",
            step: "progress",
            failure: { code: null, message: NO_OBJECTIVE, retryable: false },
          });
          return;
        }

        step = "pack";
        setState({ kind: "reading", step });
        // The plan pin is the progress report's own; the objective is the recommendation's first.
        const preparation = await prepareSourcePack({
          journeyId: options.journeyId,
          activityId: action.activity_id,
          body: {
            schema_version: 1,
            plan_id: report.plan_id,
            plan_version: report.plan_version,
            objective_id: objectiveId,
          },
          csrfToken,
        });
        if (cancelled) {
          return;
        }
        if (preparation.pack.status === "blocked") {
          // A blocked pack may not carry a lesson, so the sequence stops and the page announces it.
          setState({ kind: "pack_blocked", preparation });
          return;
        }

        step = "lesson";
        setState({ kind: "reading", step });
        // The pack reference is the version the preparation published, never a "latest" lookup.
        const materialised = await materialiseLesson({
          journeyId: options.journeyId,
          activityId: action.activity_id,
          body: {
            schema_version: 1,
            pack: {
              schema_version: 1,
              pack_id: preparation.pack.id,
              version: preparation.pack.version,
            },
            ...(preparation.pack.status === "limited" ? { accept_limited_pack: true } : {}),
          },
          csrfToken,
        });
        if (cancelled) {
          return;
        }

        step = "session";
        setState({ kind: "reading", step });
        const start = await startOrResumeSession({
          journeyId: options.journeyId,
          body: {
            schema_version: 1,
            activity_id: action.activity_id,
            lesson_version: materialised.lesson.version,
            pack: {
              schema_version: 1,
              pack_id: preparation.pack.id,
              version: preparation.pack.version,
            },
          },
          csrfToken,
        });
        if (cancelled) {
          return;
        }
        setState({
          kind: "ready",
          outcome: { report, action, objectiveId, preparation, materialised, start },
        });
      } catch (error) {
        fail(error);
      }
    };

    void run();
    return () => {
      cancelled = true;
      abort.abort();
    };
  }, [ownerId, csrfToken, options.journeyId, attempt]);

  const restart = useCallback((): void => {
    // A retry is a fresh attempt at the same four calls; the server's own reuse is what makes it a
    // resume rather than a second set of records.
    setAttempt((current) => current + 1);
  }, []);

  // Without a session the page renders its own notice, so the idle state is derived rather than
  // written into state, which keeps the effect free of a synchronous state update.
  return { state: ownerId === null ? { kind: "idle" } : state, restart };
}
