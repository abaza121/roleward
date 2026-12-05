import type { JSX } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { CredentialsForm } from "./CredentialsForm";
import { returnPathFrom } from "./returnPath";
import { useSession } from "./sessionContext";
import styles from "./AuthPage.module.css";

/**
 * Sign-in page.
 *
 * It is public: an anonymous visitor sees the form, and a visitor who was redirected here from a
 * protected page is returned to that page once the server accepts the credentials. The page never
 * claims a sign-in happened — `SessionProvider` holds the session only after the server answered
 * with a session view.
 * @returns The sign-in page.
 */
export function SignInPage(): JSX.Element {
  const session = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const returnPath = returnPathFrom(location.state);

  return (
    <section className={styles.page} aria-labelledby="signin-title">
      <h1 id="signin-title">Sign in</h1>
      <p className={styles.lede}>
        Sign in with the account you registered on this build. The session lasts until it expires
        or you sign out, and the browser holds its cookie where the page cannot read it.
      </p>
      {session.notice === null ? null : (
        <div className={styles.notice} role="alert">
          <p>{session.notice}</p>
        </div>
      )}
      <CredentialsForm
        mode="signin"
        submit={async (credentials) => {
          await session.signIn(credentials);
          navigate(returnPath, { replace: true });
        }}
      />
      <p className={styles.alternate}>
        No account yet?{" "}
        <Link className={styles.link} to="/register">
          Create one
        </Link>
        .
      </p>
    </section>
  );
}
