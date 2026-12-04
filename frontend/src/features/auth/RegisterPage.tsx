import type { JSX } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { CredentialsForm } from "./CredentialsForm";
import { returnPathFrom } from "./returnPath";
import { useSession } from "./sessionContext";
import styles from "./AuthPage.module.css";

/**
 * Registration page.
 *
 * Registering creates the account and opens its first session in one request, so the visitor lands
 * on the protected page rather than being asked to sign in again. The only client-side rules are
 * the two empty-field checks: the address shape and the password policy are the server's, and a
 * rejection shows the server's own message.
 * @returns The registration page.
 */
export function RegisterPage(): JSX.Element {
  const session = useSession();
  const navigate = useNavigate();
  const location = useLocation();
  const returnPath = returnPathFrom(location.state);

  return (
    <section className={styles.page} aria-labelledby="register-title">
      <h1 id="register-title">Create an account</h1>
      <p className={styles.lede}>
        An account keeps one active journey between visits. This build is for synthetic practice
        data only: do not register with a real email address or enter anything about a real person.
      </p>
      <CredentialsForm
        mode="register"
        submit={async (credentials) => {
          await session.register(credentials);
          navigate(returnPath, { replace: true });
        }}
      />
      <p className={styles.alternate}>
        Already have an account?{" "}
        <Link className={styles.link} to="/signin">
          Sign in
        </Link>
        .
      </p>
    </section>
  );
}
