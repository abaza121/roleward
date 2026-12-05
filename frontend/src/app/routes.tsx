import type { JSX } from "react";
import { Link } from "react-router";
import type { RouteObject } from "react-router";
import { Layout } from "../components/Layout";
import { RouteErrorBoundary } from "../components/RouteErrorBoundary";
import { RegisterPage } from "../features/auth/RegisterPage";
import { RequireSession } from "../features/auth/RequireSession";
import { SignInPage } from "../features/auth/SignInPage";
import { ContractsPreviewPage } from "../features/contracts/ContractsPreviewPage";
import { IntakePage } from "../features/intake/IntakePage";
import { JourneyPage } from "../features/journey/JourneyPage";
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
      data and privacy page, and the sign-in, registration and journey pages.
    </p>
    <p>
      <Link className={styles.textLink} to="/">
        Go to the start page
      </Link>
    </p>
  </section>
);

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
      { path: "*", element: notFoundContent },
    ],
  },
];
