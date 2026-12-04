import type { JSX } from "react";
import { Link, isRouteErrorResponse, useRouteError } from "react-router";
import styles from "./RouteErrorBoundary.module.css";

/**
 * Route-level error boundary content for a page that failed to render.
 *
 * React Router replaces only the failing child route with this element, so the banner, the
 * navigation and the rest of the shell keep working and the reader can leave a broken page with
 * the keyboard. It renders the route's single `h1`, and it deliberately does not print the caught
 * error's message: an exception can carry text from a response or a model, and this boundary is
 * not a rendering path for untrusted content. The router still logs the error for a developer.
 * @returns A recoverable error page with a link back to the start page.
 */
export function RouteErrorBoundary(): JSX.Element {
  const error = useRouteError();
  const status = isRouteErrorResponse(error) ? error.status : null;

  return (
    <section className={styles.panel} aria-labelledby="route-error-title">
      <h1 className={styles.title} id="route-error-title">
        This page could not be shown
      </h1>
      <p className={styles.body}>
        Something failed while this page was rendering. The rest of the shell is still usable; go
        back to the start page and try again.
      </p>
      {status === null ? null : (
        <p className={styles.body}>The page reported status {status}.</p>
      )}
      <p className={styles.body}>
        <Link className={styles.link} to="/" replace>
          Return to the start page
        </Link>
      </p>
    </section>
  );
}
