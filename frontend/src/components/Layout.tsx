import { useQuery } from "@tanstack/react-query";
import { useCallback, useRef } from "react";
import type { JSX, MouseEvent } from "react";
import { NavLink, Outlet } from "react-router";
import { getMeta } from "../api/client";
import styles from "./Layout.module.css";

/** Text a badge shows while the metadata read is still in flight. */
const CHECKING = "checking";

/** Text a badge shows when the metadata read failed; it never implies a value the build did not report. */
const UNKNOWN = "unknown";

/**
 * The shell around every route: skip link, banner, navigation, metadata badges and main landmark.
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
 * @returns The layout element with the active route inside its main landmark.
 */
export function Layout(): JSX.Element {
  const mainRef = useRef<HTMLElement>(null);
  const metadata = useQuery({ queryKey: ["meta"], queryFn: getMeta });

  /**
   * Moves focus to the main landmark when the skip link is activated.
   * @param event Activation of the skip link.
   */
  const skipToMain = useCallback((event: MouseEvent<HTMLAnchorElement>): void => {
    event.preventDefault();
    mainRef.current?.focus();
  }, []);

  const meta = metadata.data;
  const mode = meta?.mode ?? (metadata.isPending ? CHECKING : UNKNOWN);
  const environment = meta?.environment ?? (metadata.isPending ? CHECKING : UNKNOWN);
  const build = meta?.build_id ?? (metadata.isPending ? CHECKING : UNKNOWN);

  return (
    <div className={styles.layout}>
      <a className={styles.skipLink} href="#main-content" onClick={skipToMain}>
        Skip to main content
      </a>
      <header className={styles.header}>
        <p className={styles.wordmark}>Roleward</p>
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
          </ul>
        </nav>
        <main id="main-content" className={styles.main} ref={mainRef} tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
