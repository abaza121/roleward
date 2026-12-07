/**
 * The bootstrap that takes a session from the next action to its first study turn, and the states
 * the page renders while it does.
 *
 * The order is the contract's: read the next action, read the plan's scheduled activities so the
 * page can pick one the lesson route will accept, prepare or reuse that activity's source pack,
 * materialise or replay the lesson against that pack, then start or resume the session. Every step
 * is idempotent on the server — preparation reuses an adequate pack, materialisation replays the
 * committed lesson for an identical pin set, and session start resumes the latest resumable
 * session with its last turn and draft. A reload therefore repeats the same calls and receives the
 * same material, which is why this hook persists nothing: there is no browser storage, no cached
 * lesson and no remembered session.
 *
 * **Which activity is taught is the plan's read, not its type name.** The progress report's
 * recommendation may be a reading activity, and the lesson route refuses an activity the plan
 * generation froze no rubric for. The activities read publishes the rubric reference frozen for
 * each scheduled activity, so this hook teaches the recommended activity when it carries one,
 * otherwise the first activity in plan order that does, and otherwise announces that the plan
 * schedules no assessed activity rather than materialising a lesson for a reading one. The
 * learner's own pick is honoured first, and only when that read proves it assessable.
 *
 * The runtime's own decisions are kept as sent. A null next action is an announced state rather
 * than an error, a blocked pack stops the sequence and is announced without being materialised, and
 * any refusal is reported with the step it belongs to and the typed code the server published. The
 * reading activity the runtime recommended stays named as its recommendation, so a page can show
 * that the plan was not misread.
 *
 * **A limited pack is a decision, not a default.** `accept_limited_pack` is the learner's explicit
 * acceptance of stated gaps, so a pack the runtime reported limited stops the sequence at its own
 * state: nothing is materialised, no session is started and no exposure is recorded until the
 * learner activates the one explicit action. Only that confirmation re-runs lesson materialisation
 * with `accept_limited_pack: true` — exactly once, consumed by a ref so no re-render, retry or
 * remount can repeat it — and the accepted state afterwards shows the lesson's own
 * `accepted_limited_pack` and `limited_objective_ids`. Reloading or leaving the limited state sends
 * no lesson request.
 *
 * **A link may name the activity, and a refusal is stated rather than substituted.** The page parses
 * one launch intent out of the address and hands it here already parsed, because a query string is
 * untrusted input like any other. The progress and activities reads stay the only authority on the
 * plan, its version and what may be taught: the activities read is pinned to the report's own
 * `plan_version`, never to the version the link named, and a named activity whose version has moved,
 * which the approved plan does not schedule, or which carries no frozen rubric is refused with the
 * reason it failed before any pack, lesson or session request is sent. A refused launch sends no
 * write of any kind and leaves the intent in the address, so a retry or reload names the same
 * target. A defective query never reaches the effect at all: the page renders its own region and
 * this hook reads nothing.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { SessionView } from "../../api/client";
import { prepareSourcePack } from "../../api/notebook";
import type { PackPreparation } from "../../api/notebook";
import { readJourneyPlanActivities } from "../../api/plans";
import type { PlanActivitiesDocument, PlanActivityEntry } from "../../api/plans";
import { readJourneyProgress } from "../../api/progress";
import type { NextActionReport } from "../../api/progress";
import { materialiseLesson, startOrResumeSession } from "../../api/sessions";
import type {
  LessonMaterialisation,
  LessonPackStatus,
  SessionStart,
} from "../../api/sessions";
import { selectPlanActivity, isAssessableActivity } from "./notebookActivities";
import type { AssessableActivity } from "./notebookActivities";
import type { LaunchParse, NotebookLaunchIntent } from "./notebookLaunch";
import { toFailureInfo } from "./notebookFailure";
import type { FailureInfo } from "./useNotebookSources";

/** The five requests of the bootstrap, in the order the page issues them. */
export type BootstrapStep = "progress" | "activities" | "pack" | "lesson" | "session";

/** Everything the first three steps produced, before any lesson is materialised. */
export type PreLessonOutcome = {
  /** The next-action report the progress read published. */
  readonly report: NextActionReport;
  /** The activity the page teaches, with the rubric reference the plan read published for it. */
  readonly chosen: AssessableActivity;
  /** The objective the pack was prepared for, taken from the chosen activity. */
  readonly objectiveId: string;
  /** The prepared or reused pack with the sources it assessed. */
  readonly preparation: PackPreparation;
};

/** Everything a successful bootstrap holds: the plan read, the pack, the lesson and the session. */
export type BootstrapOutcome = PreLessonOutcome & {
  /** The materialised or replayed lesson, with its pack status and limited objectives. */
  readonly materialised: LessonMaterialisation;
  /** The session start's response: the pinned lesson, rubric, session, resume state and draft. */
  readonly start: SessionStart;
};

/** The plan's scheduled activities as the page lists them beside the one it chose. */
export type PlanActivitiesView = {
  /** The read's own document: plan identity, exact version and every scheduled activity. */
  readonly document: PlanActivitiesDocument;
  /** The activity the page teaches, or null when no scheduled activity carries a rubric. */
  readonly chosen: AssessableActivity | null;
  /** The activity the progress report recommended, which may not be the one that is taught. */
  readonly recommendedActivityId: string | null;
};

/** The states the page renders while the five steps run. */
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
      /** The plan schedules activities, and none of them carries a rubric the lesson could use. */
      readonly kind: "no_assessable_activity";
      /** The report whose plan and version the activities were read for. */
      readonly report: NextActionReport;
      /** Every activity the read published, so the page can name what it could not teach. */
      readonly activities: readonly PlanActivityEntry[];
    }
  | {
      /** The pack is blocked, so no lesson is materialised and no session is started. */
      readonly kind: "pack_blocked";
      /** The blocked preparation, with its reasons and coverage. */
      readonly preparation: PackPreparation;
    }
  | {
      /** The pack is limited and waits for one explicit acceptance before anything is materialised. */
      readonly kind: "pack_limited";
      /** The three completed steps, held so the confirmation can continue from them. */
      readonly outcome: PreLessonOutcome;
    }
  | {
      /** The address named an activity this plan cannot open, so no pack, lesson or session exists. */
      readonly kind: "launch_unavailable";
      /** Which settled refusal applies: the version moved, the activity is absent, or it has no rubric. */
      readonly reason: "stale" | "missing" | "unassessable";
      /** The intent the address carried, exactly as the parser read it and still unvalidated. */
      readonly intent: NotebookLaunchIntent;
      /** The progress report whose own plan version the activities were read at. */
      readonly report: NextActionReport;
      /** Every activity the read published, so the page can state the read's own facts. */
      readonly activities: readonly PlanActivityEntry[];
      /** Always null in this version: a refusal names no activity it would teach beside it. */
      readonly chosen: AssessableActivity | null;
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
      /** The lesson and session settled; the page renders the lesson, rubric and conversation. */
      readonly kind: "ready";
      /** The server documents the page reads from. */
      readonly outcome: BootstrapOutcome;
    };

/** Options the page supplies to the bootstrap. */
export type UseNotebookBootstrapOptions = {
  /** Journey the page was opened for, from the caller's authorised read. */
  readonly journeyId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
  /** The launch the page parsed out of the address; the hook reads no URL itself. */
  readonly launch: LaunchParse;
};

/** The bootstrap state and the three explicit actions the page may offer. */
export type NotebookBootstrapModel = {
  /** One state the page renders. */
  readonly state: BootstrapState;
  /** The plan's activities and the chosen one, or null before the activities have been read. */
  readonly plan: PlanActivitiesView | null;
  /** Repeats the steps from the progress read, reusing the server's own replay behaviour. */
  readonly restart: () => void;
  /**
   * Accepts the limited pack the bootstrap stopped at and continues from it.
   *
   * Only this call sends `accept_limited_pack: true`; it is the page's one confirmation, and the
   * hook consumes it exactly once. It does nothing in any other state.
   */
  readonly acceptLimitedPack: () => void;
};

/** The sentence the page shows while each step is in flight. */
export const STEP_LABELS: Readonly<Record<BootstrapStep, string>> = {
  progress: "Reading the next action the plan recommends.",
  activities: "Reading the plan's scheduled activities and the rubric frozen for each.",
  pack: "Preparing or reusing the source pack for that activity and its first objective.",
  lesson: "Materialising the lesson against the pack, or replaying the committed one.",
  session: "Starting or resuming the study session, with its last turn and retained draft.",
};

/** Fixed sentence the progress step shows when its request failed. */
const PROGRESS_FALLBACK = "The next action could not be read.";

/** Fixed sentence the activities step shows when its request failed. */
const ACTIVITIES_FALLBACK = "The plan's scheduled activities could not be read.";

/** Fixed sentence the pack step shows when its request failed. */
const PACK_FALLBACK = "The source pack could not be prepared.";

/** Fixed sentence the lesson step shows when its request failed. */
const LESSON_FALLBACK = "The lesson could not be materialised.";

/** Fixed sentence the session step shows when its request failed. */
const SESSION_FALLBACK = "The study session could not be started or resumed.";

/** The sentence one step's refusal falls back to when the request never reached the server. */
const STEP_FALLBACKS: Readonly<Record<BootstrapStep, string>> = {
  progress: PROGRESS_FALLBACK,
  activities: ACTIVITIES_FALLBACK,
  pack: PACK_FALLBACK,
  lesson: LESSON_FALLBACK,
  session: SESSION_FALLBACK,
};

/** Fixed sentence an activity without an objective is announced with. */
const NO_OBJECTIVE =
  "The activity states no objective, so no pack can be prepared and nothing is read in its place.";

/** What a limited lesson reports: its status, the objectives marked limited, and the acceptance. */
export type LimitedReport = {
  /** Status the pack or the lesson reported. */
  readonly status: LessonPackStatus;
  /** Objectives the lesson was marked limited for, exactly as the server listed them. */
  readonly objectiveIds: readonly string[];
  /** The lesson's own `accepted_limited_pack`, which is true only after a confirmation. */
  readonly accepted: boolean;
};

/**
 * Reads the limited state one accepted bootstrap outcome reports.
 *
 * A lesson materialised from a confirmed limited pack carries the acceptance, the pack status and
 * the objectives it was marked limited for; the banner names those published values without
 * guessing which objective is short. The bootstrap stops before materialising a limited pack, so
 * this report exists only after the learner's confirmation.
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
 * Writes the address target a limited-pack confirmation belongs to.
 *
 * The confirmation is a decision about one activity's pack, so it is keyed by the activity and the
 * plan version the address named when it was made. A navigation that names another target must not
 * materialise the confirmed pack, and an ordinary entry is its own distinct key.
 * @param launch The parse of the address the page currently holds.
 * @returns The target key, or the empty string for the ordinary entry.
 */
function launchTargetKey(launch: LaunchParse): string {
  return launch.kind === "valid"
    ? `${launch.intent.activityId}@${String(launch.intent.planVersion)}`
    : "";
}

/**
 * Runs the bootstrap and holds its state, including the one explicit limited-pack confirmation.
 *
 * The launch the page parsed is an input like the session is: this hook does not read the address,
 * and the URL is the only authority on which activity was named — there is no preferred activity
 * held here, so a choice is a navigation and a reload revalidates the same target.
 * @param options Journey, the session view and the parsed launch the page holds.
 * @returns One state to render and the actions the state offers.
 */
export function useNotebookBootstrap(
  options: UseNotebookBootstrapOptions,
): NotebookBootstrapModel {
  const [state, setState] = useState<BootstrapState>({ kind: "idle" });
  const [attempt, setAttempt] = useState(0);
  const [confirmation, setConfirmation] = useState<PreLessonOutcome | null>(null);
  const [plan, setPlan] = useState<PlanActivitiesView | null>(null);
  // The confirmation the effect has already acted on; a ref, so no render can repeat it.
  const consumed = useRef<PreLessonOutcome | null>(null);
  // The address target the pending confirmation was made under; a navigation to another target
  // withdraws it, because a learner who moved away from an activity did not confirm that one.
  const confirmedTarget = useRef<string | null>(null);
  const ownerId = options.session?.owner_id ?? null;
  const csrfToken = options.session?.csrf_token ?? null;
  const launch = options.launch;
  const targetKey = launchTargetKey(launch);

  useEffect(() => {
    if (ownerId === null || csrfToken === null) {
      // No session means no request, so the effect has nothing to synchronise and the model
      // reports the idle state below rather than writing one from inside the effect.
      return;
    }
    if (launch.kind === "incomplete" || launch.kind === "malformed") {
      // A defective link is the page's own region: it sends no request of any kind, not even the
      // progress read, so the intent's defect cannot be mistaken for a plan the server refused.
      return;
    }
    if (confirmation !== null && confirmedTarget.current !== targetKey) {
      // The address now names another target, so the decision to accept that pack is withdrawn
      // rather than materialised for an activity the learner has moved away from.
      setConfirmation(null);
      confirmedTarget.current = null;
      return;
    }
    // Each run owns one abort controller for the progress read; cancelling it on unmount or on a
    // superseded confirmation stops a stale answer reaching a page that no longer asks.
    const abort = new AbortController();
    let cancelled = false;
    let step: BootstrapStep = "progress";

    /**
     * Reports the step that failed with the sentence and typed code the page renders.
     * @param error Value caught from the failed request.
     */
    const fail = (error: unknown): void => {
      if (!cancelled) {
        if (step === "activities") {
          // The list the page was showing came from a read this run has replaced, so it is dropped
          // rather than left beside a refusal that names the same step.
          setPlan(null);
        }
        setState({
          kind: "failed",
          step,
          failure: toFailureInfo(error, STEP_FALLBACKS[step]),
        });
      }
    };

    // A fresh confirmation materialises the limited pack once, then starts the session. The consumed
    // ref is what makes a re-render, a retry or a remount leave it at one request: only a new
    // confirmation object can enter this branch again.
    if (confirmation !== null && consumed.current !== confirmation) {
      consumed.current = confirmation;
      /**
       * Materialises the confirmed lesson and starts its session, continuing from the pack the
       * limited state was stopped at so no second preparation is issued.
       */
      const runConfirmed = async (): Promise<void> => {
        try {
          step = "lesson";
          setState({ kind: "reading", step });
          const materialised = await materialiseLesson({
            journeyId: options.journeyId,
            activityId: confirmation.chosen.activity_id,
            body: {
              schema_version: 1,
              pack: {
                schema_version: 1,
                pack_id: confirmation.preparation.pack.id,
                version: confirmation.preparation.pack.version,
              },
              // The one published signal the learner explicitly gave by activating the action.
              accept_limited_pack: true,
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
              activity_id: confirmation.chosen.activity_id,
              lesson_version: materialised.lesson.version,
              pack: {
                schema_version: 1,
                pack_id: confirmation.preparation.pack.id,
                version: confirmation.preparation.pack.version,
              },
            },
            csrfToken,
          });
          if (cancelled) {
            return;
          }
          setState({ kind: "ready", outcome: { ...confirmation, materialised, start } });
        } catch (error) {
          fail(error);
        }
      };
      void runConfirmed();
      return () => {
        cancelled = true;
        abort.abort();
      };
    }

    /**
     * Issues the unconfirmed steps in order, stopping on the first published state that ends them.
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
        const recommendation = report.next_action ?? null;
        if (recommendation === null && launch.kind !== "valid") {
          // A null recommendation is the route's own answer, not a failure: it is announced. A
          // launch that names an activity is the one exception, because that activity can open even
          // when the runtime recommends nothing at this watermark.
          setState({ kind: "no_next_action", report });
          return;
        }

        step = "activities";
        setState({ kind: "reading", step });
        // The plan pin is the progress report's own, so the activities read names the exact version
        // the recommendation was folded from rather than a version this page chose.
        const document = await readJourneyPlanActivities({
          journeyId: options.journeyId,
          planVersion: report.plan_version,
        });
        if (cancelled) {
          return;
        }
        // The read's own rubric references decide what can be taught, and a valid launch is
        // validated against them in the settled order before any write is attempted.
        let chosen: AssessableActivity | null;
        if (launch.kind === "valid") {
          const intent = launch.intent;
          /**
           * Refuses the named activity with one reason and publishes the drawer's read on the way.
           * @param reason The settled refusal this link produced.
           */
          const unavailable = (reason: "stale" | "missing" | "unassessable"): void => {
            // The drawer opens from these read values even in a refusal, so the panel states the
            // plan's own version rather than a number this page invented.
            setPlan({
              document,
              chosen: null,
              recommendedActivityId: report.next_action?.activity_id ?? null,
            });
            setState({
              kind: "launch_unavailable",
              reason,
              intent,
              report,
              activities: document.activities,
              chosen: null,
            });
          };

          // 1. The link was made against a plan version the approved plan has moved past.
          if (intent.planVersion !== report.plan_version) {
            unavailable("stale");
            return;
          }
          // 2. The approved plan at this version schedules no activity with that stored reference.
          const entry = document.activities.find(
            (activity) => activity.activity_id === intent.activityId,
          );
          if (entry === undefined) {
            unavailable("missing");
            return;
          }
          // 3. The entry exists but carries no frozen rubric, so its lesson route would refuse it.
          if (!isAssessableActivity(entry)) {
            unavailable("unassessable");
            return;
          }
          // 4. The named activity is what is taught, whatever the recommendation and plan order say.
          chosen = entry;
        } else {
          // The ordinary entry keeps the selection rule: a recommended reading activity falls
          // through to the first scheduled activity that carries a rubric, and a plan that carries
          // none ends the sequence here rather than at the lesson route's refusal.
          chosen = selectPlanActivity({
            activities: document.activities,
            recommendationActivityId: recommendation?.activity_id ?? null,
            preferredActivityId: null,
          });
        }
        setPlan({
          document,
          chosen,
          recommendedActivityId: report.next_action?.activity_id ?? null,
        });
        if (chosen === null) {
          setState({
            kind: "no_assessable_activity",
            report,
            activities: document.activities,
          });
          return;
        }

        // The activity's own first objective is what the pack serves; the read stated it, and this
        // page does not reselect one.
        const objectiveId = chosen.objective_ids[0];
        if (objectiveId === undefined) {
          setState({
            kind: "failed",
            step,
            failure: { code: null, message: NO_OBJECTIVE, retryable: false },
          });
          return;
        }

        step = "pack";
        setState({ kind: "reading", step });
        // The plan pin is the progress report's own; the objective is the chosen activity's first.
        const preparation = await prepareSourcePack({
          journeyId: options.journeyId,
          activityId: chosen.activity_id,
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
        if (preparation.pack.status === "limited") {
          // A limited pack is the learner's decision. Nothing is materialised, and the state holds
          // the three completed steps so the confirmation can continue without re-preparing.
          setState({
            kind: "pack_limited",
            outcome: { report, chosen, objectiveId, preparation },
          });
          return;
        }

        step = "lesson";
        setState({ kind: "reading", step });
        // The pack reference is the version the preparation published, never a "latest" lookup.
        const materialised = await materialiseLesson({
          journeyId: options.journeyId,
          activityId: chosen.activity_id,
          body: {
            schema_version: 1,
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

        step = "session";
        setState({ kind: "reading", step });
        const start = await startOrResumeSession({
          journeyId: options.journeyId,
          body: {
            schema_version: 1,
            activity_id: chosen.activity_id,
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
          outcome: { report, chosen, objectiveId, preparation, materialised, start },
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
  }, [ownerId, csrfToken, options.journeyId, attempt, confirmation, launch, targetKey]);

  const restart = useCallback((): void => {
    // A retry is a fresh attempt at the same steps; the server's own reuse is what makes it a resume
    // rather than a second set of records. An already consumed confirmation stays consumed, so this
    // can never resend `accept_limited_pack` without a new decision.
    setAttempt((current) => current + 1);
  }, []);

  const acceptLimitedPack = useCallback((): void => {
    if (state.kind !== "pack_limited") {
      return;
    }
    // The state's own outcome object is the confirmation, so a double activation in one render
    // hands the effect the same value and still produces exactly one materialisation. The target
    // it belongs to is recorded with it, so a later navigation can withdraw it.
    confirmedTarget.current = targetKey;
    setConfirmation(state.outcome);
  }, [state, targetKey]);

  // Without a session the page renders its own notice, so the idle state is derived rather than
  // written into state, which keeps the effect free of a synchronous state update.
  return {
    state: ownerId === null ? { kind: "idle" } : state,
    plan: ownerId === null ? null : plan,
    restart,
    acceptLimitedPack,
  };
}
