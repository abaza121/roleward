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
 * protected page is returned to that page once the server accepts the credentials. The lede states
 * what the form does and what the session is; it carries no build or fixture wording. The page never
 * claims a sign-in happened — `SessionProvider` holds the session only after the server answered
 * with a session view, and the notice it writes is rendered as written.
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
        This form signs you in to a session on this device and returns you to the page you came
        from. The session lasts until it expires or you sign out.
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
