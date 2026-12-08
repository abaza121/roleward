import { useEffect, useId } from "react";
import type { JSX, ReactNode } from "react";
import { Navigate, useLocation } from "react-router";
import { LoadingState } from "../../components/LoadingState";
import { useSession } from "./sessionContext";
import styles from "./AuthPage.module.css";

/** Props of the protected-route wrapper. */
export type RequireSessionProps = {
  /** Title of the page being guarded; it is the heading the waiting and failure states render. */
  title: string;
  /** The protected page, rendered only once the server has confirmed the session. */
  children: ReactNode;
};

/**
 * Guards one route behind a confirmed session.
 *
 * It is also where a guarded route asks for the session read: the provider reads nothing until a
 * route asks, and this guard is mounted on every protected address and on no public one. The call
 * is idempotent, so the several components that read the view through `useSession` — this guard,
 * the shell, a page that needs the request token — still produce exactly one request, and a page
 * that mounts neither the guard nor the shell leaves the provider silent.
 *
 * The three non-authenticated states are deliberately different. `loading` announces the check and
 * leaves the heading in place, so the shell never looks empty. `failed` keeps the visitor where they
 * are with a retry, because a network failure proves nothing about their session and a redirect
 * would throw away the page they asked for. Only an anonymous session redirects, and it records the
 * full address — path and query — so a successful sign-in returns to exactly the page and the launch
 * the visitor asked for rather than to a bare path that would silently mean something else.
 * @param props Page title and the protected content.
 * @returns The protected page, or the waiting, failure or redirect element.
 */
export function RequireSession({ title, children }: RequireSessionProps): JSX.Element {
  const { status, failureCode, requestSessionCheck, retrySessionCheck } = useSession();
  const location = useLocation();
  const titleId = useId();

  // The provider reads nothing until a route asks. The hook has already asked on this mount, and
  // this call states the guard's own requirement rather than relying on that; it is a flag, so the
  // two together still send one request.
  useEffect(() => {
    requestSessionCheck();
  }, [requestSessionCheck]);

  if (status === "anonymous") {
    return <Navigate to="/signin" replace state={{ from: location.pathname + location.search }} />;
  }

  if (status === "authenticated") {
    return <>{children}</>;
  }

  return (
    <section className={styles.page} aria-labelledby={titleId}>
      <h1 id={titleId}>{title}</h1>
      {status === "loading" ? (
        <LoadingState label="Checking your session" />
      ) : (
        <div className={styles.failure} role="alert">
          <p>Your session could not be checked, so this page is not shown yet.</p>
          <p>
            This is not a sign-out: the request to the server failed. Try again; if it keeps
            failing, the service is unavailable.
          </p>
          {failureCode === null ? null : (
            <p>
              Reported error code: <code>{failureCode}</code>
            </p>
          )}
          <div className={styles.actions}>
            <button className={styles.button} onClick={retrySessionCheck} type="button">
              Try again
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
