import type { JSX } from "react";
import { Link } from "react-router";
import styles from "../../app/App.module.css";

/**
 * Public landing page.
 *
 * This is the placeholder that the content card replaces; it exists so the public route tree has a
 * real index page to render. It states only what the product does — turn a role, project or stack
 * goal into a timed learning plan whose evidence is recorded and whose mastery is never claimed —
 * and offers the two calls to action the split keeps: sign in and create an account.
 *
 * It deliberately reads nothing: no session, no query, no API import and no telemetry, so a first
 * visit to `/` issues no request at all. It also carries no brand asset, no invented metric and no
 * user count, because none of those exist to publish yet.
 * @returns The landing page with its one top-level heading and both calls to action.
 */
export function LandingPage(): JSX.Element {
  return (
    <section className={styles.page} aria-labelledby="landing-title">
      <h1 id="landing-title">Roleward</h1>
      <p className={styles.lede}>
        Roleward turns a role, a project or a stack goal into a timed learning plan. The evidence
        behind each step is recorded as you produce it, so what you have done is kept apart from
        what you have only read, and mastery is never claimed on your behalf.
      </p>
      <p className={styles.actions}>
        <Link className={styles.textLink} to="/signin">
          Sign in
        </Link>
        <Link className={styles.textLink} to="/register">
          Create an account
        </Link>
      </p>
    </section>
  );
}
