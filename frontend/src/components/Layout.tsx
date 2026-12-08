import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useRef } from "react";
import type { JSX, MouseEvent } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router";
import { getMeta } from "../api/client";
import { useSession } from "../features/auth/sessionContext";
import sessionStyles from "../features/auth/ShellSession.module.css";
import styles from "./Layout.module.css";
import { PrimaryNavigation } from "./PrimaryNavigation";

/** Text a badge shows while the metadata read is still in flight. */
const CHECKING = "checking";

/** Text a badge shows when the metadata read failed; it never implies a value the build did not report. */
const UNKNOWN = "unknown";

/** One signed-in destination the navigation lists. */
type NavDestination = {
  /** Address the entry opens. */
  readonly to: string;
  /** Label of the entry, which is the top-level heading the destination's page states. */
  readonly label: string;
};

/**
 * Destinations the navigation offers a signed-in learner, in the order it lists them.
 *
 * The label is the page's own `h1` so a reader who follows an entry is named the same thing by the
 * page they reach. The journey form comes first, because every other destination reports on the
 * journey it saves. Each page then follows the order it is worked through: the goal and gap it is
 * aimed at, the plan that schedules it, the notebook, the assessment, the path that orders the
 * work, its progress, its readiness and the export. Every address is under `/app`, which is where
 * this shell is mounted: `/` itself is the public landing page and is reachable from the "Start"
 * entry instead.
 */
const JOURNEY_DESTINATIONS: readonly NavDestination[] = [
  { to: "/app/journey", label: "Journey" },
  { to: "/app/journey/goal", label: "Goal and gap" },
  { to: "/app/journey/plan", label: "Plan" },
  { to: "/app/journey/path", label: "Your path and progress" },
  { to: "/app/journey/notebook", label: "Notebook and tutor" },
  { to: "/app/journey/assessment", label: "Assess your work" },
  { to: "/app/journey/progress", label: "Progress" },
  { to: "/app/journey/readiness", label: "Readiness" },
  { to: "/app/journey/export", label: "Export" },
];

/**
 * The shell around the workspace: skip link, banner, navigation, metadata badges, session controls
 * and main landmark.
 *
 * It is mounted at `/app` (ADR-016), so every address it links to is under that prefix, and the
 * public pages — the landing page, sign-in and registration — render in `PublicShell` instead and
 * never mount this component or read the session.
 *
 * The skip link is the first focusable element in the document, so one Tab reaches it and one
 * activation moves focus into `main` instead of tabbing through the navigation. Focus is moved
 * explicitly rather than relying on the fragment, because fragment focus behaviour differs between
 * browsers; the `href` stays so the link still works without the handler.
 *
 * The badges read `/api/v1/meta` through the typed client and show the mode, the environment and
 * the build identifier. A failed read says `unknown`: the shell stays usable without the API rather
 * than pretending to know a mode, and no badge can ever print a credential because the route does
 * not publish one.
 *
 * The session controls are rendered from the in-memory session view. Anonymous visitors see one
 * "Sign in" entry; a signed-in learner sees every journey destination and a sign-out control. A
 * failed session read is shown as a retryable alert in the banner instead of being treated as a
 * sign-out, so a network failure cannot look like a lost account, and the email is the only identity
 * text the shell renders.
 *
 * The view is read here for display only, but this shell is the one place that is mounted for every
 * workspace address, including the two that carry no session guard of their own, so it is also what
 * asks the provider to start its one session read. The call is idempotent, so a guard that asks as
 * well still produces a single request, and no public page mounts this shell.
 *
 * A navigation that keeps the shell mounted changes the address inside the same document, so the
 * browser leaves focus where the previous page's control was. When the path changes, focus is
 * therefore moved to the new page's own top-level heading — made focusable for that purpose — and
 * to the main landmark if the page has no heading. The first render moves nothing: nothing changed
 * position yet, and taking focus at load would skip past the skip link the shell invites. No
 * transition is animated, so the move holds under `prefers-reduced-motion` as it is.
 *
 * The destinations themselves are rendered by `PrimaryNavigation`, which keeps this landmark and its
 * list on a wide viewport and replaces the long column with one opener and a panel on a narrow one.
 * The entries are handed to it as its children, so the shell still decides what a session offers and
 * only the shape the rail takes depends on the viewport.
 * @returns The layout element with the active route inside its main landmark.
 */
export function Layout(): JSX.Element {
  const mainRef = useRef<HTMLElement>(null);
  const metadata = useQuery({ queryKey: ["meta"], queryFn: getMeta });
  const { status, session, failureCode, signOut, requestSessionCheck, retrySessionCheck } =
    useSession();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const focusedPath = useRef<string | null>(null);

  // The workspace shell needs the session for its navigation and its account controls, so it starts
  // the one read a visitor of `/app` needs. A guarded page asks for the same read defensively; the
  // request is a flag, so both calls produce exactly one fetch per attempt.
  useEffect(() => {
    requestSessionCheck();
  }, [requestSessionCheck]);

  /**
   * Moves focus to the new page's heading when the address changes within the shell.
   *
   * The heading is a `h1` the page owns, so it is made focusable here rather than in every page; a
   * page that renders no heading still receives focus, on the main landmark, so a keyboard user is
   * never left at the previous page's control.
   */
  useEffect(() => {
    // The first render records the address without moving focus; only a change moves it.
    if (focusedPath.current === null) {
      focusedPath.current = pathname;
      return;
    }
    if (focusedPath.current === pathname) {
      return;
    }
    focusedPath.current = pathname;
    const heading = mainRef.current?.querySelector("h1") ?? null;
    if (heading === null) {
      mainRef.current?.focus();
      return;
    }
    heading.setAttribute("tabindex", "-1");
    heading.focus();
  }, [pathname]);

  /**
   * Moves focus to the main landmark when the skip link is activated.
   * @param event Activation of the skip link.
   */
  const skipToMain = useCallback((event: MouseEvent<HTMLAnchorElement>): void => {
    event.preventDefault();
    mainRef.current?.focus();
  }, []);

  /**
   * Ends the session and shows the sign-in page.
   *
   * The provider clears its view whatever the server answers, and it records a notice when the
   * request itself failed; the sign-in page is the one place that notice is visible.
   */
  const handleSignOut = useCallback((): void => {
    void signOut().then(() => {
      navigate("/signin", { replace: true });
    });
  }, [signOut, navigate]);

  const meta = metadata.data;
  const mode = meta?.mode ?? (metadata.isPending ? CHECKING : UNKNOWN);
  const environment = meta?.environment ?? (metadata.isPending ? CHECKING : UNKNOWN);
  const build = meta?.build_id ?? (metadata.isPending ? CHECKING : UNKNOWN);
  const authenticated = status === "authenticated";

  return (
    <div className={styles.layout}>
      <a className={styles.skipLink} href="#main-content" onClick={skipToMain}>
        Skip to main content
      </a>
      <header className={styles.header}>
        <p className={styles.wordmark}>Roleward</p>
        {authenticated && session !== null ? (
          <p className={sessionStyles.identity}>Signed in as {session.email}</p>
        ) : null}
        <dl className={styles.badges} aria-label="Build metadata">
          <div className={styles.badge}>
            <dt className={styles.badgeTerm}>Mode</dt>
            <dd className={styles.badgeValue}>{mode}</dd>
          </div>
          <div className={styles.badge}>
            <dt className={styles.badgeTerm}>Environment</dt>
            <dd className={styles.badgeValue}>{environment}</dd>
          </div>
          <div className={styles.badge}>
            <dt className={styles.badgeTerm}>Build</dt>
            <dd className={styles.badgeValue}>{build}</dd>
          </div>
        </dl>
        {status === "failed" ? (
          <div className={sessionStyles.sessionFailure} role="alert">
            <p className={sessionStyles.sessionFailureText}>
              Your sign-in status could not be checked, so a protected page cannot be shown right
              now. This is not a sign-out: check the connection and try again.
            </p>
            {failureCode === null ? null : (
              <p className={sessionStyles.sessionFailureText}>
                Reported error code: <code>{failureCode}</code>
              </p>
            )}
            <button className={sessionStyles.retryButton} onClick={retrySessionCheck} type="button">
              Try again
            </button>
          </div>
        ) : null}
      </header>
      <div className={styles.body}>
        <PrimaryNavigation>
          <li>
            <NavLink className={styles.navLink} to="/" end>
              Start
            </NavLink>
          </li>
          <li>
            <NavLink className={styles.navLink} to="/app/contracts">
              Contracts preview
            </NavLink>
          </li>
          <li>
            <NavLink className={styles.navLink} to="/app/settings/data">
              Data and privacy
            </NavLink>
          </li>
          {authenticated
            ? JOURNEY_DESTINATIONS.map((destination) => (
                <li key={destination.to}>
                  <NavLink className={styles.navLink} to={destination.to}>
                    {destination.label}
                  </NavLink>
                </li>
              ))
            : null}
          {status === "anonymous" ? (
            <li>
              <NavLink className={styles.navLink} to="/signin">
                Sign in
              </NavLink>
            </li>
          ) : null}
          {authenticated ? (
            <li>
              <button className={sessionStyles.navButton} onClick={handleSignOut} type="button">
                Sign out
              </button>
            </li>
          ) : null}
        </PrimaryNavigation>
        <main id="main-content" className={styles.main} ref={mainRef} tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
