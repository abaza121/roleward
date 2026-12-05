import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useState } from "react";
import type { JSX } from "react";
import { ApiError, getJourney, listJourneys } from "../../api/client";
import type { ApiErrorCode, JourneyDetail, JourneySummary } from "../../api/client";
import { privateQueryKey } from "../../api/queryKeys";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "../auth/sessionContext";
import { JourneyForm } from "./JourneyForm";
import type { JourneyEditorSource } from "./JourneyForm";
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
 * @returns The journey page.
 */
export function JourneyPage(): JSX.Element {
  const { expireSession, session } = useSession();
  const [reloadToken, setReloadToken] = useState(0);
  const [activeJourneyLoaded, setActiveJourneyLoaded] = useState(false);
  const ownerId = session?.owner_id ?? null;
  const ownerKey = privateQueryKey(ownerId);

  const list = useQuery({
    queryKey: [...ownerKey, "journeys", "list"],
    queryFn: listJourneys,
    enabled: ownerId !== null,
  });
  const existing: JourneySummary | null = list.data?.[0] ?? null;
  const journeyId = existing?.journey_id ?? null;

  const detail = useQuery({
    queryKey: [...ownerKey, "journeys", "detail", journeyId],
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
   * Reloads the saved journey after a version conflict and remounts the form with the new values.
   *
   * Both reads are repeated: the detail carries the constraints, and the list carries the weekly
   * hours the summary declares, so remounting after only one of them could prefill a stale value.
   * The remount waits for both: the editor then starts from what the server just returned.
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
   * @returns An empty source, or the resumed journey with the weekly hours its summary declares.
   */
  const source = ((): JourneyEditorSource => {
    if (existing === null || detail.data === null || detail.data === undefined) {
      return { kind: "new" };
    }
    return {
      kind: "resumed",
      journey: detail.data,
      hoursPerWeek: existing.hours_per_week,
    };
  })();

  const editorKey = `${journeyId ?? "new"}-${String(reloadToken)}`;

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
      {activeJourneyLoaded ? (
        <div className={styles.notice} role="status">
          <p>
            An active journey already exists for this account, so the saved one was loaded instead
            of creating a second.
          </p>
        </div>
      ) : null}
      {content}
    </section>
  );
}
