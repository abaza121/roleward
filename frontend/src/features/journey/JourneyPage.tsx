import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { JSX } from "react";
import { Link } from "react-router";
import shellStyles from "../../app/App.module.css";
import { ApiError, getJourney, listJourneys } from "../../api/client";
import type { ApiErrorCode, JourneyDetail, JourneySummary } from "../../api/client";
import { privateQueryKey } from "../../api/queryKeys";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { JourneyForm } from "./JourneyForm";
import type { JourneyEditorSource } from "./JourneyForm";
import { StartLearning } from "./StartLearning";
import styles from "./JourneyPage.module.css";

/**
 * Reads the documented error code of a failed read.
 * @param error Rejection reason from React Query, still unknown until narrowed here.
 * @returns The `ErrorCode`, or `null` for a failure this client did not type.
 */
function errorCode(error: unknown): ApiErrorCode | null {
  return error instanceof ApiError ? error.code : null;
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
 * A saved journey also carries the one `StartLearning` card, which is mounted from the detail this
 * page already read: it generates and approves a starter plan from that same journey and its own
 * `version`, so the card never issues a second journey read and can never state a journey version
 * the page did not receive. It is mounted outside the form, because its click writes a plan and an
 * approval rather than a journey.
 * @returns The journey page.
 */
export function JourneyPage(): JSX.Element {
  const { expireSession, session } = useSession();
  const queryClient = useQueryClient();
  const [reloadToken, setReloadToken] = useState(0);
  const [activeJourneyLoaded, setActiveJourneyLoaded] = useState(false);
  const [createdJourneyId, setCreatedJourneyId] = useState<string | null>(null);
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

  const readFailure = list.error ?? detail.error;

  // A 401 from either read ends the session: the wrapper redirects to the sign-in page, which
  // explains why. Any other failure keeps the page where it is with a retry.
  useEffect(() => {
    if (readFailure instanceof ApiError && readFailure.status === 401) {
      expireSession();
    }
  }, [readFailure, expireSession]);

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
   * Repeats whichever read failed.
   */
  const retryRead = (): void => {
    if (list.status === "error") {
      void list.refetch();
      return;
    }
    void detail.refetch();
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
   * Renders the retry panel for a failed read.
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

  return (
    <section className={styles.page} aria-labelledby="journey-title">
      <h1 id="journey-title">Journey</h1>
      <p className={styles.lede}>
        Say how you are preparing, when you want to start and how much time each week you can give
        it. The account keeps one active journey, and every change is saved as you make it.
      </p>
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
      {detail.data === undefined || detail.data === null ? null : (
        <StartLearning csrfToken={session?.csrf_token ?? null} journey={detail.data} />
      )}
      {content}
    </section>
  );
}
