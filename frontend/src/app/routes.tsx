import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useId, useMemo, useRef } from "react";
import type { ComponentType, JSX, MouseEvent } from "react";
import { Link, Navigate, Outlet, useNavigate } from "react-router";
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
import { AssessmentPage } from "../features/assessment/AssessmentPage";
import { ContractsPreviewPage } from "../features/contracts/ContractsPreviewPage";
import { ExportPage } from "../features/export/ExportPage";
import { GoalPage } from "../features/goal/GoalPage";
import { IntakePage } from "../features/intake/IntakePage";
import { JourneyPage } from "../features/journey/JourneyPage";
import { LandingPage } from "../features/landing/LandingPage";
import { NotebookPage } from "../features/notebook/NotebookPage";
import { OnboardingRail } from "../features/onboarding/OnboardingRail";
import { PathPage } from "../features/path/PathPage";
import { PlanPage } from "../features/plan/PlanPage";
import { ProgressPage } from "../features/progress/ProgressPage";
import { ReadinessPage } from "../features/readiness/ReadinessPage";
import { AnalysisReviewPage } from "../features/review/AnalysisReviewPage";
import { SettingsDataPage } from "../features/settings/SettingsDataPage";
import styles from "./App.module.css";

/*
 * Two route trees, one boundary (ADR-016).
 *
 * `/` is public: the landing page, the sign-in form, the registration form and the not-found page
 * render inside `PublicShell`, which mounts neither the layout nor a session guard and reads
 * nothing. Everything that belongs to a signed-in workspace lives under `/app`, inside `Layout`,
 * behind the same guards it had before the move.
 *
 * The not-found page lives here as a static element rather than as an extra component file: it is
 * one heading and a short paragraph, and a component would add a module without adding a seam. The
 * contracts preview owns a query and its states, the data page owns a disclosure with its
 * sections, and the auth and journey pages own a form, so each of those is a component.
 */

/**
 * Page shown for an address neither tree knows.
 *
 * It states the address is unknown instead of redirecting silently, and keeps the landmarks of the
 * tree it is mounted in, so a mistyped or stale link is still navigable with a keyboard. The copy
 * names the two address shapes the split introduced: public pages at the root and the workspace
 * under `/app`.
 */
const notFoundContent: JSX.Element = (
  <section className={styles.page} aria-labelledby="not-found-title">
    <h1 id="not-found-title">Page not found</h1>
    <p className={styles.lede}>
      No page exists at this address. Public pages sit at the root of this build: the start page,
      the sign-in and registration pages. The workspace is under <code>/app</code>, where the
      contracts preview, the data and privacy page and your journey's own pages are served.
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

/** Top-level heading of the assessment route before its page, and of the page itself. */
const ASSESSMENT_TITLE = "Assess your work";

/** Top-level heading of the progress route before its page, and of the page itself. */
const PROGRESS_TITLE = "Progress";

/** Top-level heading of the readiness route before its page, and of the page itself. */
const READINESS_TITLE = "Readiness";

/** Top-level heading of the export route before its page, and of the page itself. */
const EXPORT_TITLE = "Export";

/** Top-level heading of the onboarding route before its rail, and of the rail itself. */
const ONBOARDING_TITLE = "Set up your preparation";

/** Top-level heading of the goal route before its page, and of the page itself. */
const GOAL_TITLE = "Goal and gap";

/** Top-level heading of the path route before its page, and of the page itself. */
const PATH_TITLE = "Your path and progress";

/** Props every journey page mounted by {@link JourneyRoute} receives. */
type JourneyPageProps = {
  /** Journey identifier the resolver read from the account's own list, never one from the address. */
  readonly journeyId: string;
};

/** Arguments of the journey-route resolver. */
type JourneyRouteProps = {
  /** Heading this route owns until its page mounts, and the heading the page itself states. */
  readonly title: string;
  /** The page to mount once the session's own journey is known. */
  readonly page: ComponentType<JourneyPageProps>;
};

/**
 * Mounts one journey page for the account's own active journey.
 *
 * Every page mounted here studies or files one journey, and its address carries no identifier a
 * browser could substitute, so the journey is read from the account's own list — the same list the
 * plan page reads, under the same cache key — and the page is mounted only once that read names
 * one. Until then this route renders one top-level heading and the state the read is in: a polite
 * status while it is pending, an alert with an explicit retry when it failed, and a labelled empty
 * state when the account has no journey yet. Nothing refetches on its own, and no page guesses an
 * identifier from the address.
 *
 * The wrapper exists for focus. The shell moves focus into the route when the address changes, and
 * the heading it lands on is this route's waiting heading; when the page replaces that state the
 * heading is a new element, so focus would fall back to the document. Recording that a focus was
 * inside the replaced region lets the resolver hand focus to the page's own heading once it mounts,
 * which is the heading the reader is now on. A first load records nothing, so the skip link stays
 * the first stop.
 *
 * The component is defined in the route table rather than in a module of its own. The Fast Refresh
 * rule suppressed below asks for that separate module, but this file exports the plain route array
 * that `App` and the tests import, so it can never be a Fast Refresh boundary anyway, and a module
 * for one route element would add a seam the route table already owns.
 * @param props Heading of the destination and the page to mount for the resolved journey.
 * @returns The page, or the state that must resolve before it can be mounted.
 */
// eslint-disable-next-line react-refresh/only-export-components -- the route table cannot be a Fast Refresh boundary
function JourneyRoute({ title, page: Page }: JourneyRouteProps): JSX.Element {
  const { session } = useSession();
  const ownerId = session?.owner_id ?? null;
  const titleId = useId();
  const wrapperRef = useRef<HTMLDivElement>(null);
  const replaceFocus = useRef(false);
  const journeysKey = useMemo(() => [...privateQueryKey(ownerId), "journeys"], [ownerId]);
  const journeys = useQuery({
    queryKey: journeysKey,
    queryFn: listJourneys,
    enabled: ownerId !== null,
  });
  const journeyId = journeys.data?.[0]?.journey_id ?? null;

  /**
   * Records that the reader's focus sits in the state the page is about to replace.
   *
   * Only the waiting state is recorded: a mounted page owns its own focus behaviour, so a focus it
   * takes later must not be overridden by this route.
   */
  const recordWaitingFocus = useCallback((): void => {
    replaceFocus.current = journeyId === null;
  }, [journeyId]);

  /**
   * Re-reads the account's journeys after a failed read.
   *
   * The retry is the reader's own action; React Query reports the outcome on the same state this
   * element renders.
   */
  const retryJourneys = useCallback((): void => {
    void journeys.refetch();
  }, [journeys]);

  useEffect(() => {
    // Only the transition from the waiting state to the page concerns this resolver, and only when
    // the reader's focus was inside the region that transition replaced.
    if (journeyId === null || !replaceFocus.current) {
      return;
    }
    replaceFocus.current = false;
    const wrapper = wrapperRef.current;
    const active = document.activeElement;
    // A page that already took focus — an alert it must announce — keeps it.
    if (wrapper === null || (active !== null && wrapper.contains(active))) {
      return;
    }
    const heading = wrapper.querySelector("h1");
    if (heading === null) {
      return;
    }
    heading.setAttribute("tabindex", "-1");
    heading.focus();
  }, [journeyId]);

  return (
    <div ref={wrapperRef} onFocusCapture={recordWaitingFocus}>
      {journeyId === null ? (
        <section className={styles.page} aria-labelledby={titleId}>
          <h1 id={titleId}>{title}</h1>
          <p className={styles.lede}>
            This page needs the journey the server reports for your account, so it opens once that
            journey has been read.
          </p>
          {journeys.status === "error" ? (
            <div role="alert">
              <p>
                Your journey could not be read, so this page is not shown yet. Nothing was changed.
              </p>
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
                This page needs the one journey the server reports for this account, and there is
                none yet. Create it, then open this page again.
              </p>
              <p>
                <Link className={styles.textLink} to="/app/journey">
                  Open the journey form
                </Link>
              </p>
            </EmptyState>
          )}
        </section>
      ) : (
        <Page journeyId={journeyId} />
      )}
    </div>
  );
}

/**
 * Mounts the onboarding rail and decides what a created journey means for the address.
 *
 * The rail navigates nowhere of its own: it reports the journey the server committed, and this
 * route replaces the address with the journey page, which then reads that journey from the
 * account's own list like every other journey page. The replacement carries no query string and
 * leaves no rail entry in the history, so Back from the journey page does not return to a rail that
 * would create the journey a second time.
 *
 * Like `JourneyRoute`, it is defined here rather than in a module of its own: this file exports the
 * route array rather than a component, so it is never a Fast Refresh boundary and a second module
 * would only add a seam the route table already owns.
 * @returns The onboarding rail, wired to the address that follows a created journey.
 */
// eslint-disable-next-line react-refresh/only-export-components -- the route table cannot be a Fast Refresh boundary
function OnboardingRoute(): JSX.Element {
  const navigate = useNavigate();

  /**
   * Leaves the rail for the journey page once the server has committed the journey.
   *
   * The journey is not passed on: the destination reads it from the account's own list, which is
   * the same read every other journey page performs, so no identifier travels in the address.
   */
  const handleComplete = useCallback((): void => {
    navigate("/app/journey", { replace: true });
  }, [navigate]);

  return <OnboardingRail onComplete={handleComplete} />;
}

/**
 * Shell around the public pages: skip link, banner and main landmark.
 *
 * It carries exactly the landmark contract `Layout` provides, so a keyboard user meets the same
 * skip link, the same `banner` and the same `main` on both trees, and the wordmark returns to `/`.
 * Nothing else is here on purpose: the shell reads no session, mounts no query and renders no
 * session-aware navigation, which is what keeps the public tree from issuing a single API request.
 *
 * Focus is moved explicitly rather than relying on the fragment, because fragment focus behaviour
 * differs between browsers; the `href` stays so the link still works without the handler.
 *
 * Like `JourneyRoute`, it is defined here rather than in a module of its own: this file exports the
 * route array rather than a component, so it is never a Fast Refresh boundary and a second module
 * would only add a seam the route table already owns.
 * @returns The public shell with the matched public page inside its main landmark.
 */
// eslint-disable-next-line react-refresh/only-export-components -- the route table cannot be a Fast Refresh boundary
function PublicShell(): JSX.Element {
  const mainRef = useRef<HTMLElement>(null);

  /**
   * Moves focus into the main landmark when the skip link is activated.
   * @param event Activation of the skip link.
   */
  const skipToMain = useCallback((event: MouseEvent<HTMLAnchorElement>): void => {
    event.preventDefault();
    mainRef.current?.focus();
  }, []);

  return (
    <div className={styles.shell}>
      <a className={styles.skipLink} href="#main-content" onClick={skipToMain}>
        Skip to main content
      </a>
      <header className={styles.banner}>
        <p className={styles.wordmark}>
          <Link className={styles.wordmarkLink} to="/">
            Roleward
          </Link>
        </p>
      </header>
      <main id="main-content" className={styles.main} ref={mainRef} tabIndex={-1}>
        <Outlet />
      </main>
    </div>
  );
}

/**
 * Route table of the application: the public tree and the workspace tree.
 *
 * The public route owns the landing, sign-in, registration and not-found pages inside
 * `PublicShell`; it mounts no session guard, so an anonymous visitor is never sent anywhere and no
 * request leaves the page. The workspace route owns everything under `/app`, inside `Layout`, and
 * its index redirects to the journey page so `/app` alone is a usable address.
 *
 * `errorElement` is installed on every page route rather than on a shell, so a failing route is
 * replaced inside React Router's outlet and the shell around it — whichever tree it is — stays
 * rendered and keyboard-operable. An unknown address in either tree falls through to the
 * not-found route instead of the error boundary, because nothing failed.
 */
export const APP_ROUTES: RouteObject[] = [
  {
    path: "/",
    element: <PublicShell />,
    children: [
      { index: true, element: <LandingPage />, errorElement: <RouteErrorBoundary /> },
      { path: "signin", element: <SignInPage />, errorElement: <RouteErrorBoundary /> },
      { path: "register", element: <RegisterPage />, errorElement: <RouteErrorBoundary /> },
      { path: "*", element: notFoundContent },
    ],
  },
  {
    path: "/app",
    element: <Layout />,
    children: [
      { index: true, element: <Navigate to="/app/journey" replace /> },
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
      {
        // The rail is the first thing a new account sees: it states the goal, the skills and the
        // weekly availability, and the route that hosts it owns the address a created journey
        // lands on rather than the rail navigating there itself.
        path: "onboarding",
        element: (
          <RequireSession title={ONBOARDING_TITLE}>
            <OnboardingRoute />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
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
        // The goal page reads and states one goal and derives its gap, so the journey it belongs to
        // is the one the server reports for this session, never one the address supplies.
        path: "journey/goal",
        element: (
          <RequireSession title={GOAL_TITLE}>
            <JourneyRoute page={GoalPage} title={GOAL_TITLE} />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The path page shows the derived path and the recorded progress of one journey, which the
        // resolver reads from the account's own list: the address names no journey and no version.
        path: "journey/path",
        element: (
          <RequireSession title={PATH_TITLE}>
            <JourneyRoute page={PathPage} title={PATH_TITLE} />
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
        // The notebook page is guarded the same way; `JourneyRoute` resolves the journey it studies
        // from the server's list rather than from the address.
        path: "journey/notebook",
        element: (
          <RequireSession title={NOTEBOOK_TITLE}>
            <JourneyRoute page={NotebookPage} title={NOTEBOOK_TITLE} />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The assessment page validates the frozen target the lesson wrote into the router entry.
        // A direct visit carries none, and the page states that instead of inventing a target.
        path: "journey/assessment",
        element: (
          <RequireSession title={ASSESSMENT_TITLE}>
            <AssessmentPage />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The progress page reports on one journey, which the resolver reads from the account's own
        // list: the address names no journey and no plan version.
        path: "journey/progress",
        element: (
          <RequireSession title={PROGRESS_TITLE}>
            <JourneyRoute page={ProgressPage} title={PROGRESS_TITLE} />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The readiness page applies the same rule: the journey is the one the server reports for
        // this session, never one the address supplies.
        path: "journey/readiness",
        element: (
          <RequireSession title={READINESS_TITLE}>
            <JourneyRoute page={ReadinessPage} title={READINESS_TITLE} />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      {
        // The export page resolves its journey the same way and is given no plan version, so the
        // page reads the account's approved version from the server rather than from the address.
        path: "journey/export",
        element: (
          <RequireSession title={EXPORT_TITLE}>
            <JourneyRoute page={ExportPage} title={EXPORT_TITLE} />
          </RequireSession>
        ),
        errorElement: <RouteErrorBoundary />,
      },
      { path: "*", element: notFoundContent },
    ],
  },
];
