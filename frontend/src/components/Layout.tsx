import { useQuery } from "@tanstack/react-query";
import { useCallback, useRef } from "react";
import type { JSX, MouseEvent } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
import { getMeta } from "../api/client";
import { useSession } from "../features/auth/sessionContext";
import sessionStyles from "../features/auth/ShellSession.module.css";
import styles from "./Layout.module.css";

/** Text a badge shows while the metadata read is still in flight. */
const CHECKING = "checking";

/** Text a badge shows when the metadata read failed; it never implies a value the build did not report. */
const UNKNOWN = "unknown";

/**
 * The shell around every route: skip link, banner, navigation, metadata badges, session controls
 * and main landmark.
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
 * "Sign in" entry; a signed-in learner sees the journey and a sign-out control. A failed session
 * read is shown as a retryable alert in the banner instead of being treated as a sign-out, so a
 * network failure cannot look like a lost account, and the email is the only identity text the
 * shell renders.
 * @returns The layout element with the active route inside its main landmark.
 */
export function Layout(): JSX.Element {
  const mainRef = useRef<HTMLElement>(null);
  const metadata = useQuery({ queryKey: ["meta"], queryFn: getMeta });
  const { status, session, failureCode, signOut, retrySessionCheck } = useSession();
  const navigate = useNavigate();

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
        <nav className={styles.nav} aria-label="Main">
          <ul className={styles.navList}>
            <li>
              <NavLink className={styles.navLink} to="/" end>
                Start
              </NavLink>
            </li>
            <li>
              <NavLink className={styles.navLink} to="/contracts">
                Contracts preview
              </NavLink>
            </li>
            <li>
              <NavLink className={styles.navLink} to="/settings/data">
                Data and privacy
              </NavLink>
            </li>
            {authenticated ? (
              <li>
                <NavLink className={styles.navLink} to="/journey">
                  Journey
                </NavLink>
              </li>
            ) : null}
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
          </ul>
        </nav>
        <main id="main-content" className={styles.main} ref={mainRef} tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
