import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useId, useMemo, useState } from "react";
import type { JSX, ToggleEvent } from "react";
import { Link } from "react-router";
import shellStyles from "../../app/App.module.css";
import { ApiError, getJourney, isNotFoundError, listJourneys } from "../../api/client";
import type { ApiErrorCode, JourneyDetail, JourneySummary } from "../../api/client";
import { readJourneyPlanActivities } from "../../api/plans";
import type { PlanActivitiesDocument } from "../../api/plans";
import { readJourneyProgress } from "../../api/progress";
import type { NextActionReport } from "../../api/progress";
import { privateQueryKey } from "../../api/queryKeys";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { JourneyForm } from "./JourneyForm";
import type { JourneyEditorSource } from "./JourneyForm";
import { NextActivityCard } from "./NextActivityCard";
import { recommendationView } from "./journeyRecommendation";
import type { ActivitiesReadState, RecommendationView } from "./journeyRecommendation";
import { StartLearning } from "./StartLearning";
import styles from "./JourneyPage.module.css";

/** The introduction the page shows while the journey itself is still the task. */
const LEDE =
  "Say how you are preparing, when you want to start and how much time each week you can give " +
  "it. The account keeps one active journey, and every change is saved as you make it.";

/** Accessible name of the disclosure that holds the availability form behind a plan. */
const DISCLOSURE_LABEL = "Edit study time";

/**
 * Reads the documented error code of a failed read.
 * @param error Rejection reason from React Query, still unknown until narrowed here.
 * @returns The `ErrorCode`, or `null` for a failure this client did not type.
 */
function errorCode(error: unknown): ApiErrorCode | null {
  return error instanceof ApiError ? error.code : null;
}

/**
 * Writes the one context line a saved journey states, from its stored title and weekly hours.
 *
 * Nothing is derived: the title is the record's own and the hours are `hours_per_week` as saved. A
 * journey with no read detail states no context line rather than a guessed one.
 * @param journey The journey detail the page already read, or null.
 * @returns The context line, or null when there is nothing saved to describe.
 */
function contextLine(journey: JourneyDetail | null): string | null {
  if (journey === null) {
    return null;
  }
  const hours = journey.hours_per_week;
  return `${journey.title} · ${String(hours)} ${hours === 1 ? "hour" : "hours"} per week`;
}

/**
 * The signed-in learner's journey page.
 *
 * It loads the account's journeys, then the one journey it has — newest change first, because the
 * account may hold only one active journey but the list is the route that answers that question.
 * Only once a journey has been read does the form resume it; a new account gets the empty form with
 * a Create action. Nothing is rendered from a guess: while a read is pending the page says so, and
 * a failed read offers a retry rather than an empty form that would quietly create a second journey.
 * The two links beside the form open the intake page, which saves the job advert and experience the
 * journey is later built from, and the review page, which analyses them. Both are ordinary links
 * outside the form, so they are reachable with Tab and leave the autosave the form wraps untouched;
 * neither waits for a saved journey, because the intake and review pages report that state
 * themselves.
 *
 * A saved journey has two shapes, decided by the progress read that answers whether an approved plan
 * exists. `NOT_FOUND` is the documented absence of one, not a failure: the page keeps the
 * `StartLearning` card — whose click is the approval — and the form exactly as the first start does.
 * A report with a recommendation turns the page into the resume surface: the next activity card
 * first, with the exact Notebook launch when the activities read proves the activity assessable, and
 * the availability form collapsed behind an `Edit study time` disclosure. Any other progress failure
 * offers a retry and states the code, and it never offers the approval card, because the page cannot
 * prove that no plan exists.
 *
 * The recommendation is never derived from the plan document: progress publishes the activity, its
 * planned minutes and the runtime's reason, the activities read publishes the stored type and the
 * frozen rubric, and `journeyRecommendation.ts` decides between them. Both reads are pinned to the
 * owner and the journey in their query keys and read again on every mount, so nothing is written to
 * client storage and no recommendation outlives the read that stated it.
 * @returns The journey page.
 */
export function JourneyPage(): JSX.Element {
  const { expireSession, session } = useSession();
  const queryClient = useQueryClient();
  const [reloadToken, setReloadToken] = useState(0);
  const [activeJourneyLoaded, setActiveJourneyLoaded] = useState(false);
  const [createdJourneyId, setCreatedJourneyId] = useState<string | null>(null);
  const recommendationTitleId = useId();
  const ownerId = session?.owner_id ?? null;
  const journeysKey = useMemo(() => [...privateQueryKey(ownerId), "journeys"], [ownerId]);
  const listKey = useMemo(() => [...journeysKey, "list"], [journeysKey]);

  const list = useQuery({
    queryKey: listKey,
    queryFn: listJourneys,
    enabled: ownerId !== null,
  });
  const existing: JourneySummary | null = list.data?.[0] ?? null;
  const journeyId = existing?.journey_id ?? null;

  const detail = useQuery({
    queryKey: [...journeysKey, "detail", journeyId],
    queryFn: async (): Promise<JourneyDetail | null> =>
      journeyId === null ? null : getJourney(journeyId),
    enabled: ownerId !== null && journeyId !== null,
  });

  /**
   * Reads the journey's next action, publishing the documented absence as its own answer.
   *
   * `NOT_FOUND` means the journey has no approved plan version this session may report on, which is
   * the first-start state rather than a failure, so it settles as `null` and the page can tell it
   * apart from a request that failed. The read is repeated on every mount: the surface a returning
   * learner lands on states only what this visit's reads answered.
   */
  const progress = useQuery({
    queryKey: [...journeysKey, "progress", journeyId],
    queryFn: async ({ signal }): Promise<NextActionReport | null> => {
      if (journeyId === null) {
        return null;
      }
      try {
        return await readJourneyProgress({ journeyId, signal });
      } catch (error) {
        if (isNotFoundError(error)) {
          return null;
        }
        throw error;
      }
    },
    enabled: ownerId !== null && journeyId !== null,
    refetchOnMount: "always",
  });

  // The report the page reasons from, or null while it is pending, failed, or documented absent.
  const report: NextActionReport | null =
    progress.status === "success" ? (progress.data ?? null) : null;
  // The activities read is pinned to the report's own version and runs only for a recommendation.
  const planVersion = report?.next_action == null ? null : report.plan_version;

  const activities = useQuery({
    queryKey: [...journeysKey, "plan-activities", journeyId, planVersion],
    queryFn: async (): Promise<PlanActivitiesDocument> => {
      // `enabled` guarantees both values; stating it keeps a request from being sent for a journey
      // or a plan version this page did not read.
      if (journeyId === null || planVersion === null) {
        throw new Error("the activities read ran without a journey and a plan version");
      }
      return readJourneyPlanActivities({ journeyId, planVersion });
    },
    enabled: ownerId !== null && journeyId !== null && planVersion !== null,
    // The plan's own record is read beside the report on every mount, so a recommendation is never
    // verified against a document this visit did not fetch.
    refetchOnMount: "always",
  });

  const readFailure = list.error ?? detail.error;
  const recommendationFailure = progress.error ?? activities.error;

  // A 401 from any of these reads ends the session: the wrapper redirects to the sign-in page, which
  // explains why. Any other failure keeps the page where it is with a retry.
  useEffect(() => {
    for (const failure of [readFailure, recommendationFailure]) {
      if (failure instanceof ApiError && failure.status === 401) {
        expireSession();
      }
    }
  }, [readFailure, recommendationFailure, expireSession]);

  /**
   * Publishes an acknowledged write to the two queries used to reopen the editor.
   * @param saved The server's returned journey detail.
   */
  const cacheSavedJourney = useCallback(
    (saved: JourneyDetail): void => {
      const summaries = queryClient.getQueryData<JourneySummary[]>(listKey);
      // A pending write can settle after sign-out removes the owner's cache.
      if (summaries === undefined) {
        return;
      }

      const detailKey = [...journeysKey, "detail", saved.journey_id];
      const cachedDetail = queryClient.getQueryData<JourneyDetail>(detailKey);
      const cachedSummary = summaries.find((entry) => entry.journey_id === saved.journey_id);
      // A replay can acknowledge an older revision. Keep a newer cached read intact.
      if (
        (cachedDetail?.version ?? 0) > saved.version ||
        (cachedSummary?.version ?? 0) > saved.version
      ) {
        void queryClient.invalidateQueries({ queryKey: journeysKey });
        return;
      }

      const summary: JourneySummary = {
        schema_version: saved.schema_version,
        journey_id: saved.journey_id,
        title: saved.title,
        status: saved.status,
        mode: saved.constraints.mode,
        target_date: saved.constraints.target_date ?? null,
        hours_per_week: saved.hours_per_week,
        capacity_minutes: saved.constraints.week_capacity_minutes,
        updated_at: saved.updated_at,
        version: saved.version,
      };
      // A read started before the commit could otherwise overwrite the acknowledged version.
      void queryClient.cancelQueries({ queryKey: journeysKey });
      if (saved.version === 1) {
        // Keep the original editor alive so it can autosave any edits made during the create.
        setCreatedJourneyId(saved.journey_id);
      }
      // Publish the detail first so switching from the empty list can use it immediately.
      queryClient.setQueryData(detailKey, saved);
      queryClient.setQueryData(listKey, [
        summary,
        ...summaries.filter((entry) => entry.journey_id !== saved.journey_id),
      ]);
    },
    [journeysKey, listKey, queryClient],
  );

  /**
   * Reloads the saved journey after a version conflict and remounts the form with the new values.
   *
   * Refreshes the journey list and detail before remounting from the detail's saved version.
   */
  const reloadSaved = useCallback((): void => {
    void Promise.all([list.refetch(), detail.refetch()]).then(() => {
      setReloadToken((previous) => previous + 1);
    });
  }, [list, detail]);

  /**
   * Recovers from a create that the server refused because an active journey already exists.
   *
   * The list is the route that reports the journey the create collided with; once it answers, the
   * detail read and the page's own prefill take over, and the reader is told what happened instead
   * of being left on a form whose Create button can never succeed.
   */
  const recoverActiveJourney = useCallback((): void => {
    void list.refetch().then((result) => {
      if ((result.data?.[0] ?? null) !== null) {
        setActiveJourneyLoaded(true);
      }
    });
  }, [list]);

  /**
   * Repeats whichever journey read failed.
   */
  const retryRead = (): void => {
    if (list.status === "error") {
      void list.refetch();
      return;
    }
    void detail.refetch();
  };

  /**
   * Repeats the progress read that stands behind the recommendation.
   */
  const retryRecommendation = (): void => {
    void progress.refetch();
  };

  /**
   * Moves focus to the form's first control when the availability disclosure is opened.
   *
   * The summary is the control that opens the form, so the reader who asked for it is taken to the
   * control itself rather than left to tab through the shell a second time. Closing the disclosure
   * leaves focus on the summary the reader just used.
   * @param event The disclosure's own toggle event.
   */
  const focusFormOnOpen = (event: ToggleEvent<HTMLDetailsElement>): void => {
    // The disclosure's own state is read rather than the event's, because a closed disclosure must
    // keep focus on its summary where the reader left it.
    if (!event.currentTarget.open) {
      return;
    }
    event.currentTarget
      .querySelector<HTMLElement>("input, select, textarea, button, a[href]")
      ?.focus();
  };

  /**
   * Builds the form's starting point from the loaded state.
   * @returns An empty source, or the detail of the journey the account resumes.
   */
  const source = ((): JourneyEditorSource => {
    if (existing === null || detail.data === null || detail.data === undefined) {
      return { kind: "new" };
    }
    return {
      kind: "resumed",
      journey: detail.data,
    };
  })();

  const editorJourneyId = journeyId === createdJourneyId ? null : journeyId;
  const editorKey = `${editorJourneyId ?? "new"}-${String(reloadToken)}`;

  /**
   * Reports what the activities read has answered for the report's own plan version.
   *
   * A pending read is not a failure, so it keeps its own state and the card offers no action; a
   * failed read states that the activity could not be verified.
   * @returns The state the recommendation decision consumes.
   */
  const activitiesRead = ((): ActivitiesReadState => {
    if (activities.status === "pending") {
      return { kind: "pending" };
    }
    if (activities.status === "error" || activities.data === undefined) {
      return { kind: "failed" };
    }
    return { kind: "ready", activities: activities.data.activities };
  })();

  const recommendation: RecommendationView | null =
    report === null ? null : recommendationView(report, activitiesRead);
  // A report was read and carries no recommendation: the plan schedules nothing to continue.
  const hasApprovedPlan = report !== null;
  // The form moves behind the disclosure once a plan exists, and only when it can be rendered.
  const formCollapsed = hasApprovedPlan && detail.status === "success";

  /**
   * Renders the retry panel for a failed journey read.
   * @returns The alert with its retry action.
   */
  const readFailurePanel = (): JSX.Element => (
    <div className={styles.failure} role="alert">
      <p>Your journey could not be loaded from the server.</p>
      <p>Nothing has been changed. Try again; if it keeps failing, the service is unavailable.</p>
      {errorCode(readFailure) === null ? null : (
        <p>
          Reported error code: <code>{errorCode(readFailure)}</code>
        </p>
      )}
      <div className={styles.actions}>
        <button className={styles.button} onClick={retryRead} type="button">
          Try again
        </button>
      </div>
    </div>
  );

  /**
   * Renders the panel that stands in for a recommendation the page could not read.
   *
   * The journey and its form stay usable, so the panel states what failed and offers the read again
   * without asking the learner to reload the page. No approval card is rendered beside it: a failed
   * progress read cannot prove that the account has no approved plan.
   * @returns The labelled alert with its retry action.
   */
  const recommendationFailurePanel = (): JSX.Element => (
    <div className={styles.failure} role="alert" aria-labelledby={recommendationTitleId}>
      <h2 className={styles.failureTitle} id={recommendationTitleId}>
        Your next activity could not be loaded
      </h2>
      <p>
        Your approved plan&apos;s next activity could not be read, so this page recommends nothing
        yet. Your journey itself was not changed.
      </p>
      {errorCode(recommendationFailure) === null ? null : (
        <p>
          Reported error code: <code>{errorCode(recommendationFailure)}</code>
        </p>
      )}
      <div className={styles.actions}>
        <button className={styles.button} onClick={retryRecommendation} type="button">
          Try again
        </button>
      </div>
    </div>
  );

  /**
   * Renders the recommendation region above the form.
   *
   * The journey's own reads own the page while they are pending or failed, so the region waits for
   * the detail and states nothing it has not read. A pending progress read states nothing either,
   * because the page cannot yet tell a plan from the first-start state.
   * @returns The card, the recommendation failure panel, or null.
   */
  const recommendationRegion = ((): JSX.Element | null => {
    if (existing === null || detail.status !== "success" || progress.status === "pending") {
      return null;
    }
    if (progress.status === "error") {
      return recommendationFailurePanel();
    }
    return recommendation === null ? null : <NextActivityCard recommendation={recommendation} />;
  })();

  /**
   * Renders the state of the page before the form is usable.
   * @returns The waiting, failure or form element.
   */
  const content = ((): JSX.Element => {
    if (list.status === "pending") {
      return <LoadingState label="Loading your journey" />;
    }
    if (list.status === "error") {
      return readFailurePanel();
    }
    if (existing !== null && detail.status === "pending") {
      return <LoadingState label="Loading the saved journey" />;
    }
    if (existing !== null && detail.status === "error") {
      return readFailurePanel();
    }
    return (
      <JourneyForm
        key={editorKey}
        onActiveJourneyExists={recoverActiveJourney}
        onReloadSaved={reloadSaved}
        onSaved={cacheSavedJourney}
        source={source}
      />
    );
  })();

  // The first-start card states the approval, so it is rendered only when the progress read proved
  // that the journey has no approved plan: never while that read is pending or failed.
  const startLearningJourney =
    progress.status === "success" && report === null ? (detail.data ?? null) : null;
  const savedContext = hasApprovedPlan ? contextLine(detail.data ?? null) : null;

  return (
    <section className={styles.page} aria-labelledby="journey-title">
      <h1 id="journey-title">Journey</h1>
      {savedContext === null ? (
        <p className={styles.lede}>{LEDE}</p>
      ) : (
        <p className={styles.context}>{savedContext}</p>
      )}
      {recommendationRegion}
      {formCollapsed ? (
        <details className={styles.disclosure} onToggle={focusFormOnOpen}>
          <summary className={styles.disclosureSummary}>{DISCLOSURE_LABEL}</summary>
          {content}
        </details>
      ) : null}
      <p>
        <Link className={shellStyles.textLink} to="/app/journey/inputs">
          Add your job and experience
        </Link>{" "}
        <Link className={shellStyles.textLink} to="/app/journey/review">
          Review the analysis of your job and experience
        </Link>
      </p>
      {activeJourneyLoaded ? (
        <div className={styles.notice} role="status">
          <p>
            An active journey already exists for this account, so the saved one was loaded instead
            of creating a second.
          </p>
        </div>
      ) : null}
      {startLearningJourney === null ? null : (
        <StartLearning csrfToken={session?.csrf_token ?? null} journey={startLearningJourney} />
      )}
      {formCollapsed ? null : content}
    </section>
  );
}
