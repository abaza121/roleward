import { useQuery } from "@tanstack/react-query";
import { useCallback, useId, useMemo } from "react";
import type { JSX } from "react";
import { Link } from "react-router";
import type { RouteObject } from "react-router";
import { listJourneys } from "../api/client";
import { privateQueryKey } from "../api/queryKeys";
import { EmptyState } from "../components/EmptyState";
import { Layout } from "../components/Layout";
import { LoadingState } from "../components/LoadingState";
import { RouteErrorBoundary } from "../components/RouteErrorBoundary";
import { RegisterPage } from "../features/auth/RegisterPage";
import { RequireSession } from "../features/auth/RequireSession";
import { SignInPage } from "../features/auth/SignInPage";
import sessionStyles from "../features/auth/ShellSession.module.css";
import { useSession } from "../features/auth/sessionContext";
import { ContractsPreviewPage } from "../features/contracts/ContractsPreviewPage";
import { IntakePage } from "../features/intake/IntakePage";
import { JourneyPage } from "../features/journey/JourneyPage";
import { NotebookPage } from "../features/notebook/NotebookPage";
import { PlanPage } from "../features/plan/PlanPage";
import { AnalysisReviewPage } from "../features/review/AnalysisReviewPage";
import { SettingsDataPage } from "../features/settings/SettingsDataPage";
import styles from "./App.module.css";

/*
 * The home and not-found pages live here as static elements rather than as extra component files:
 * they are one heading and a short paragraph each, and a component would add a module without
 * adding a seam. The contracts preview owns a query and its states, the data page owns a
 * disclosure with its sections, and the auth and journey pages own a form, so each of those is a
 * component.
 */

/**
 * Start page of the foundation build.
 *
 * The copy is the honest scope statement for this build: contracts, storage, the web shell and one
 * saved journey exist, and no analysis of a job advert or a CV does. It is the only top-level
 * heading on `/`.
 */
const homeContent: JSX.Element = (
  <section className={styles.page} aria-labelledby="home-title">
    <h1 id="home-title">Roleward foundation build</h1>
    <p className={styles.lede}>
      This build contains no analysis yet. It carries the contracts, the typed API client and the
      frozen synthetic fixtures the first learning journey will be built on, so the next milestones
      can add analysis instead of plumbing.
    </p>
    <p>
      The contracts preview shows the scenario metadata those fixtures publish. A signed-in learner
      can register, sign in and save the one active journey's preparation constraints; the
      requirements, plan and lessons that read those constraints arrive in later work.
    </p>
  </section>
);

/**
 * Page shown for an address the shell does not know.
 *
 * It states the address is unknown instead of redirecting silently, and keeps the shell's
 * landmarks, so a mistyped or stale link is still navigable with a keyboard.
 */
const notFoundContent: JSX.Element = (
  <section className={styles.page} aria-labelledby="not-found-title">
    <h1 id="not-found-title">Page not found</h1>
    <p className={styles.lede}>
      No page exists at this address. This build serves the start page, the contracts preview, the
      data and privacy page, the sign-in, registration and journey pages, and the plan and notebook
      pages behind a session.
    </p>
    <p>
      <Link className={styles.textLink} to="/">
        Go to the start page
      </Link>
    </p>
  </section>
);

/** Top-level heading of the notebook route before its page, and of the page itself. */
const NOTEBOOK_TITLE = "Notebook and tutor";

/**
 * Mounts the notebook and tutor page for the account's own active journey.
 *
 * The page studies one journey and its address carries no identifier a browser could substitute,
 * so the journey is read from the account's own list — the same list the plan page reads, under the
 * same cache key — and the page is mounted only once that read names one. Until then this route
 * renders one top-level heading and the state the read is in: a polite status while it is pending,
 * an alert with an explicit retry when it failed, and a labelled empty state when the account has
 * no journey yet. Nothing refetches on its own.
 *
 * The component is defined in the route table rather than in a module of its own. The Fast Refresh
 * rule suppressed below asks for that separate module, but this file exports the plain route array
 * that `App` and the tests import, so it can never be a Fast Refresh boundary anyway, and a module
 * for one route element would add a seam the route table already owns.
 * @returns The notebook page, or the state that must resolve before it can be mounted.
 */
// eslint-disable-next-line react-refresh/only-export-components -- the route table cannot be a Fast Refresh boundary
function NotebookRoute(): JSX.Element {
  const { session } = useSession();
  const ownerId = session?.owner_id ?? null;
  const titleId = useId();
  const journeysKey = useMemo(() => [...privateQueryKey(ownerId), "journeys"], [ownerId]);
  const journeys = useQuery({
    queryKey: journeysKey,
    queryFn: listJourneys,
    enabled: ownerId !== null,
  });
  const journeyId = journeys.data?.[0]?.journey_id ?? null;

  /**
   * Re-reads the account's journeys after a failed read.
   *
   * The retry is the reader's own action; React Query reports the outcome on the same state this
   * element renders.
   */
  const retryJourneys = useCallback((): void => {
    void journeys.refetch();
  }, [journeys]);

  if (journeyId !== null) {
    return <NotebookPage journeyId={journeyId} />;
  }

  return (
    <section className={styles.page} aria-labelledby={titleId}>
      <h1 id={titleId}>{NOTEBOOK_TITLE}</h1>
      <p className={styles.lede}>
        This page studies the journey the server reports for your account, so it opens once that
        journey has been read.
      </p>
      {journeys.status === "error" ? (
        <div role="alert">
          <p>Your journey could not be read, so this page is not shown yet. Nothing was changed.</p>
          <p>
            <button className={sessionStyles.retryButton} onClick={retryJourneys} type="button">
              Try again
            </button>
          </p>
        </div>
      ) : journeys.status === "pending" ? (
        <LoadingState label="Loading your journey" />
      ) : (
        <EmptyState title="No journey yet">
          <p>
            The page studies the one journey the server reports for this account, and there is none
            yet. Create it, then open this page again.
          </p>
          <p>
            <Link className={styles.textLink} to="/journey">
              Open the journey form
            </Link>
          </p>
        </EmptyState>
      )}
    </section>
  );
}

/**
 * Route table of the shell.
 *
 * The layout route owns the landmarks, the skip link and the navigation; each child owns one
 * top-level heading and its own data. `errorElement` is installed on every child rather than on the
 * layout, so a failing route is replaced inside React Router's outlet and the shell around it stays
 * rendered and keyboard-operable. Unknown addresses fall through to the not-found route instead of
 * the error boundary, because nothing failed.
 */
export const APP_ROUTES: RouteObject[] = [
  {
    path: "/",
    element: <Layout />,
    children: [
      { index: true, element: homeContent, errorElement: <RouteErrorBoundary /> },
      {
        path: "contracts",
        element: <ContractsPreviewPage />,
        errorElement: <RouteErrorBoundary />,
      },
      {
        path: "settings/data",
        element: <SettingsDataPage />,
        errorElement: <RouteErrorBoundary />,
      },
      { path: "signin", element: <SignInPage />, errorElement: <RouteErrorBoundary /> },
      { path: "register", element: <RegisterPage />, errorElement: <RouteErrorBoundary /> },
      {
        path: "journey",
        element: (
          <RequireSession title="Journey">
            <JourneyPage />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The intake page reads the journey from the account's own list, so the address carries no
        // identifier a browser could substitute for one the server has not verified.
        path: "journey/inputs",
        element: (
          <RequireSession title="Job and experience">
            <IntakePage />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The review page applies the same rule: the journey and every analysis run are read from
        // identifiers the server issued to this session, never from a query string.
        path: "journey/review",
        element: (
          <RequireSession title="Review the analysis">
            <AnalysisReviewPage />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The plan page reads the account's own journey list and every version it displays from
        // that answer, so the address names no journey and no version of its own.
        path: "journey/plan",
        element: (
          <RequireSession title="Plan">
            <PlanPage />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The notebook page is guarded the same way; `NotebookRoute` resolves the journey it
        // studies from the server's list rather than from the address.
        path: "journey/notebook",
        element: (
          <RequireSession title={NOTEBOOK_TITLE}>
            <NotebookRoute />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      { path: "*", element: notFoundContent },
    ],
  },
];
