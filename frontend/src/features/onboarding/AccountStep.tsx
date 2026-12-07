import { useEffect, useRef, useState } from "react";
import type { FormEvent, JSX, RefObject } from "react";
import { ApiError } from "../../api/client";
import { useSession } from "../auth/sessionContext";
import type { Credentials } from "../auth/sessionContext";
import { StepErrorSummary } from "./StepErrorSummary";
import { createFieldAccess } from "./onboardingFields";
import { validateAccountStep } from "./onboardingValidation";
import type { AccountMode } from "./onboardingTypes";
import styles from "./OnboardingRail.module.css";

/** Props of the account step. */
export type AccountStepProps = {
  /** Identifier prefix that keeps this rail's controls apart from any other on the page. */
  prefix: string;
  /** Ref the rail focuses when this step refuses to advance. */
  summaryRef: RefObject<HTMLDivElement | null>;
  /** Moves the rail past this step once the session is open. */
  onContinue(): void;
};

/** A failed sign-in or registration, as the step renders it. */
type AccountFailure = {
  /** The server's own allowlisted message, or a fixed sentence when no response arrived. */
  readonly message: string;
  /** One actionable sentence this step adds for the failure kind, or `null` when it adds none. */
  readonly hint: string | null;
};

/**
 * Turns a rejection into the text this step shows.
 *
 * The message is the server's published failure text and never a serialised body. A 401 from
 * sign-in is deliberately generic — an unknown address and a wrong password are answered
 * identically — so the hint names both without claiming which was wrong.
 * @param error Rejection reason of the credential request, still unknown until narrowed here.
 * @returns The message to render and an optional hint, both fixed or server-published text.
 */
function describeFailure(error: unknown): AccountFailure {
  if (!(error instanceof ApiError)) {
    return {
      message: "The request could not be completed. Check your connection and try again.",
      hint: null,
    };
  }
  return {
    message: error.message,
    hint: error.status === 401 ? "Check the email address and password, then try again." : null,
  };
}

/**
 * The account step: the existing session context, presented as the rail's first step.
 *
 * Nothing is authenticated a second time here. A signed-in learner sees who the server says they
 * are and continues without re-authenticating; an anonymous visitor signs in or registers through
 * the same `signIn` and `register` the rest of the application uses, and registering opens the
 * session exactly as it does on the registration page.
 *
 * The address and the password live in this component's state for the duration of one request. The
 * password is never written to the device draft, a URL or a log, and a failure keeps the typed
 * address so a retry does not start from an empty form.
 *
 * The step owns its own primary action rather than using the rail's Continue, because the action is
 * a session request and not only a move to the next step: an anonymous Continue would have nothing
 * to send. Validation is the rail's own rule (empty fields only — the address shape and the
 * password policy stay the server's), and it is announced the same way every other step announces it.
 * @param props The rail's identifier prefix, its focus target and the way forward.
 * @returns The account step.
 */
export function AccountStep({ prefix, summaryRef, onContinue }: AccountStepProps): JSX.Element {
  const { register, session, signIn, status } = useSession();
  const [mode, setMode] = useState<AccountMode>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showErrors, setShowErrors] = useState(false);
  const [focusRequest, setFocusRequest] = useState(0);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<AccountFailure | null>(null);
  const failureRef = useRef<HTMLDivElement>(null);

  const errors = showErrors
    ? validateAccountStep({ authenticated: session !== null, mode, email, password })
    : [];
  const access = createFieldAccess(prefix, errors);

  // A failure that the step announced is focused once, so a keyboard user reads the reason instead
  // of being left on a button whose panel filled in above it.
  useEffect(() => {
    if (failure !== null) {
      failureRef.current?.focus();
    }
  }, [failure]);

  // Focus moves after the render that inserts the summary, so the element exists when it is focused.
  // Without this, an empty submission would leave focus on the button with nothing to read.
  useEffect(() => {
    if (focusRequest > 0) {
      summaryRef.current?.focus();
    }
  }, [focusRequest, summaryRef]);

  /**
   * Sends one credential request through the session context.
   *
   * A missing field moves focus to the summary and sends nothing, so an empty submission costs no
   * round trip and produces the more useful local message.
   * @param event Submission of the credential form.
   */
  const submitCredentials = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    setShowErrors(true);
    const checked = validateAccountStep({
      authenticated: session !== null,
      mode,
      email,
      password,
    });
    if (checked.length > 0) {
      setFocusRequest((previous) => previous + 1);
      return;
    }
    const credentials: Credentials = { email, password };
    setFailure(null);
    setPending(true);
    const request = mode === "register" ? register(credentials) : signIn(credentials);
    request
      .then(() => {
        // The password has done its work; the address stays in case the rail needs it again.
        setPassword("");
        onContinue();
      })
      .catch((error: unknown) => {
        setFailure(describeFailure(error));
      })
      .finally(() => {
        setPending(false);
      });
  };

  /**
   * Renders the signed-in half of the step.
   * @returns The identity sentence and the Continue action.
   */
  const signedInPanel = (): JSX.Element => (
    <>
      <p className={styles.notice} role="status">
        Signed in as <span className={styles.badge}>{session?.email ?? ""}</span>. Carry on from
        here; there is no second sign-in.
      </p>
      <div className={styles.actions}>
        <button className={styles.button} onClick={onContinue} type="button">
          Continue
        </button>
      </div>
    </>
  );

  /**
   * Renders the anonymous half of the step: the action choice, the credential form and the failure.
   * @returns The credential form and the panel explaining a refused request.
   */
  const anonymousPanel = (): JSX.Element => (
    <>
      {failure === null ? null : (
        <div className={styles.alert} ref={failureRef} role="alert" tabIndex={-1}>
          <p className={styles.alertTitle}>Your details were not submitted</p>
          <p>{failure.message}</p>
          {failure.hint === null ? null : <p>{failure.hint}</p>}
        </div>
      )}
      <form aria-busy={pending} className={styles.stack} noValidate onSubmit={submitCredentials}>
        <fieldset className={styles.fieldset}>
          <legend className={styles.legend}>Do you already have an account?</legend>
          <div className={styles.checkboxRow}>
            <input
              checked={mode === "signin"}
              className={styles.checkbox}
              id={`${prefix}-mode-signin`}
              name="account-mode"
              onChange={() => {
                setMode("signin");
                setFailure(null);
              }}
              type="radio"
              value="signin"
            />
            <label htmlFor={`${prefix}-mode-signin`}>Sign in</label>
          </div>
          <div className={styles.checkboxRow}>
            <input
              checked={mode === "register"}
              className={styles.checkbox}
              id={`${prefix}-mode-register`}
              name="account-mode"
              onChange={() => {
                setMode("register");
                setFailure(null);
              }}
              type="radio"
              value="register"
            />
            <label htmlFor={`${prefix}-mode-register`}>Create an account</label>
          </div>
        </fieldset>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={access.id("account.email")}>
            Email address
          </label>
          <input
            aria-describedby={access.describedBy("account.email")}
            aria-invalid={access.invalid("account.email")}
            autoComplete="email"
            className={styles.input}
            id={access.id("account.email")}
            name="email"
            onChange={(event) => {
              setEmail(event.target.value);
            }}
            type="email"
            value={email}
          />
          {access.error("account.email") === undefined ? null : (
            <p className={styles.error} id={`${access.id("account.email")}-error`}>
              {access.error("account.email")}
            </p>
          )}
        </div>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={access.id("account.password")}>
            Password
          </label>
          <input
            aria-describedby={access.describedBy("account.password")}
            aria-invalid={access.invalid("account.password")}
            autoComplete={mode === "register" ? "new-password" : "current-password"}
            className={styles.input}
            id={access.id("account.password")}
            name="password"
            onChange={(event) => {
              setPassword(event.target.value);
            }}
            type="password"
            value={password}
          />
          {access.error("account.password") === undefined ? null : (
            <p className={styles.error} id={`${access.id("account.password")}-error`}>
              {access.error("account.password")}
            </p>
          )}
        </div>
        <div className={styles.actions}>
          <button className={styles.button} disabled={pending} type="submit">
            {mode === "register" ? "Create account and continue" : "Sign in and continue"}
          </button>
        </div>
      </form>
    </>
  );

  return (
    <>
      <StepErrorSummary
        access={access}
        errors={errors}
        stepLabel="Account"
        summaryRef={summaryRef}
      />
      <p className={styles.instruction}>
        An account keeps your goal, your skill profile and one active journey between visits. This
        build is for synthetic practice data only: do not register with a real email address or
        enter anything about a real person.
      </p>
      {session !== null ? (
        signedInPanel()
      ) : status === "loading" ? (
        <p role="status">Checking whether you are already signed in…</p>
      ) : (
        anonymousPanel()
      )}
    </>
  );
}
