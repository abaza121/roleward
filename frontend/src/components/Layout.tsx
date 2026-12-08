import { useQuery } from "@tanstack/react-query";
import { useCallback, useEffect, useId, useRef } from "react";
import type { JSX, MouseEvent, ReactNode } from "react";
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

/** One destination the navigation offers. */
type NavDestination = {
  /** Address the entry opens. */
  readonly to: string;
  /** Label of the entry, which is the top-level heading the destination's page states. */
  readonly label: string;
};

/**
 * The destinations a learner works through, in the order they are met.
 *
 * The journey form comes first, because every other destination reports on the journey it saves.
 * The path that orders the work, the notebook that teaches it and the progress it reports on follow:
 * these are the four places a learner reads and acts on their own learning, which is what separates
 * this group from the planning and records below it.
 *
 * The label is the page's own `h1` so a reader who follows an entry is named the same thing by the
 * page they reach. Every address is under `/app`, which is where this shell is mounted: `/` itself is
 * the public landing page and is reachable from the "Start" entry in the site group instead.
 */
const LEARN_DESTINATIONS: readonly NavDestination[] = [
  { to: "/app/journey", label: "Journey" },
  { to: "/app/journey/path", label: "Your path and progress" },
  { to: "/app/journey/notebook", label: "Notebook and tutor" },
  { to: "/app/journey/progress", label: "Progress" },
];

/**
 * The destinations that decide what is worked on and keep the record of it, in the order they are
 * worked through: the goal and gap the work is aimed at, the plan that schedules it, the assessment
 * that judges an attempt, the readiness it reports and the export of the committed plan.
 *
 * These are read between learning sessions rather than during one, which is why they are named as
 * planning and records instead of being listed beside the four learning destinations.
 */
const PLAN_DESTINATIONS: readonly NavDestination[] = [
  { to: "/app/journey/goal", label: "Goal and gap" },
  { to: "/app/journey/plan", label: "Plan" },
  { to: "/app/journey/assessment", label: "Assess your work" },
  { to: "/app/journey/readiness", label: "Readiness" },
  { to: "/app/journey/export", label: "Export" },
];

/**
 * The destinations that belong to the site rather than to a journey, in the order the shell has
 * always listed them: the public start page, the frozen-contract preview and the data page.
 *
 * They are offered to every session, signed in or not, because none of them depends on a journey;
 * the account control that closes the group is what a session decides.
 */
const SITE_DESTINATIONS: readonly NavDestination[] = [
  { to: "/", label: "Start" },
  { to: "/app/contracts", label: "Contracts preview" },
  { to: "/app/settings/data", label: "Data and privacy" },
];

/** Props of one labelled group inside the shell's navigation. */
type NavigationGroupProps = {
  /** Short name of the group; it is shown above the entries and names the group for a screen reader. */
  readonly label: string;
  /** Destinations the group lists, in the order the rail shows them. */
  readonly destinations: readonly NavDestination[];
  /** Control that follows the destinations, when the group owns one: the account control. */
  readonly trailing?: ReactNode;
};

/**
 * One labelled group of destinations inside the shell's navigation.
 *
 * The heading is visible, so a reader can tell the learning destinations from planning, records and
 * account actions at a glance; it is also the group's accessible name, so the same distinction
 * reaches a screen reader without being read twice. The heading is not a control and is not a tab
 * stop, so the rail's keyboard walk still meets one entry per destination.
 * @param props The group's name, its destinations and the control that closes it.
 * @returns The group element holding its heading and its list of entries.
 */
function NavigationGroup({ label, destinations, trailing }: NavigationGroupProps): JSX.Element {
  const headingId = `${useId()}-group`;

  return (
    <div className={styles.navGroup} role="group" aria-labelledby={headingId}>
      <h2 className={styles.navGroupTitle} id={headingId}>
        {label}
      </h2>
      <ul className={styles.navGroupList}>
        {destinations.map((destination) => (
          <li key={destination.to}>
            {/* Only the start page is matched exactly; every other entry is a prefix of its subtree. */}
            <NavLink
              className={styles.navLink}
              end={destination.to === "/"}
              to={destination.to}
            >
              {destination.label}
            </NavLink>
          </li>
        ))}
        {trailing}
      </ul>
    </div>
  );
}

/**
 * The shell around the workspace: skip link, banner, navigation, metadata disclosure, session
 * controls and main landmark.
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
 * The banner carries the wordmark, the "Signed in as …" identity line and one secondary disclosure
 * named "Build metadata", which reads `/api/v1/meta` through the typed client and shows the mode, the
 * environment and the build identifier. The disclosure is closed by default, so a build identifier
 * is available without competing with the learner's own name, and it is a native `<details>`, so the
 * summary is keyboard operable and announces its state without any script. A failed read says
 * `unknown`: the shell stays usable without the API rather than pretending to know a mode, and no
 * value can ever print a credential because the route does not publish one.
 *
 * The session controls are rendered from the in-memory session view. Anonymous visitors see the
 * site's destinations and one "Sign in" entry; a signed-in learner sees the learning destinations,
 * the planning and records destinations and a sign-out control. A failed session read is shown as a
 * retryable alert in the banner instead of being treated as a sign-out, so a network failure cannot
 * look like a lost account, and the email is the only identity text the shell renders.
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
 * groups on a wide viewport and replaces the long column with one opener and a panel on a narrow one.
 * The groups are handed to it as its children, so the shell still decides what a session offers and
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
        {/*
         * A native disclosure, so the summary is keyboard operable, states open and closed without
         * script and needs no `aria-expanded` of its own. It is closed on arrival: a build
         * identifier is a deployment detail, not something a learner reads before their own name.
         */}
        <details className={styles.buildMetadata}>
          <summary className={styles.buildMetadataSummary}>Build metadata</summary>
          <dl className={styles.badges}>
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
        </details>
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
          {authenticated ? (
            <>
              <NavigationGroup destinations={LEARN_DESTINATIONS} label="Learn" />
              <NavigationGroup destinations={PLAN_DESTINATIONS} label="Plan and records" />
            </>
          ) : null}
          <NavigationGroup
            destinations={SITE_DESTINATIONS}
            label="Site and account"
            trailing={
              <>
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
              </>
            }
          />
        </PrimaryNavigation>
        <main id="main-content" className={styles.main} ref={mainRef} tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </div>
  );
}
