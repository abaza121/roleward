import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent, JSX } from "react";
import { ApiError } from "../../api/client";
import type { Credentials } from "./sessionContext";
import styles from "./AuthPage.module.css";

/** The two credential fields this form checks on its own. */
type CredentialField = "email" | "password";

/** Both credential fields, in the order the error summary lists them. */
const CREDENTIAL_FIELDS: readonly CredentialField[] = ["email", "password"];

/** One of the two credentials forms, which differ in copy and autofill hints only. */
export type CredentialsFormMode = "signin" | "register";

/** Props of the credential form. */
export type CredentialsFormProps = {
  /** Whether the form signs an existing account in or registers a new one. */
  mode: CredentialsFormMode;
  /** Performs the request; it rejects with `ApiError` for a documented failure. */
  submit(credentials: Credentials): Promise<void>;
};

/** Copy that differs between the two modes. */
type CredentialsCopy = {
  /** Text of the submit button while it is idle. */
  submit: string;
  /** Text of the submit button while the request is in flight. */
  busy: string;
  /** Autofill hint the browser may act on. */
  passwordAutocomplete: string;
  /** Hint shown under the password field; the length rule belongs to the server. */
  passwordHint: string | null;
  /** Field-specific message for an empty password. */
  passwordRequired: string;
};

/** The copy both forms use; the password hint names the server's policy without re-implementing it. */
const COPY: Record<CredentialsFormMode, CredentialsCopy> = {
  signin: {
    submit: "Sign in",
    busy: "Signing in…",
    passwordAutocomplete: "current-password",
    passwordHint: null,
    passwordRequired: "Enter your password.",
  },
  register: {
    submit: "Create account",
    busy: "Creating your account…",
    passwordAutocomplete: "new-password",
    passwordHint:
      "Use at least 12 characters and at most 128. Spaces and Unicode are allowed; the password " +
      "is stored only as a hash.",
    passwordRequired: "Choose a password.",
  },
};

/** A failure shown beside the form: the server's safe message and an optional client hint. */
type CredentialsFailure = {
  /** Text the server published for the failure, or a fixed client sentence without a response. */
  message: string;
  /** Actionable sentence this form adds for the failure kind, or `null` when it adds none. */
  hint: string | null;
};

/**
 * Turns a rejection into the text this form renders.
 *
 * The message is the server's own allowlisted failure text, never a serialised body. A 401 from
 * sign-in is deliberately generic — the server answers an unknown address and a wrong password
 * identically — so the client adds one actionable sentence without claiming which was wrong.
 * @param error Rejection reason of the submit handler, still unknown until narrowed here.
 * @returns The message to render and an optional hint, both fixed or server-published text.
 */
function describeFailure(error: unknown): CredentialsFailure {
  if (!(error instanceof ApiError)) {
    return {
      message: "The request could not be completed. Check your connection and try again.",
      hint: null,
    };
  }
  return {
    message: error.message,
    hint:
      error.status === 401
        ? "Check the email address and password, then try again."
        : null,
  };
}

/**
 * Checks the two fields this form owns.
 *
 * The email shape and the password policy belong to the server and are not restated here: a
 * rejected registration shows the server's own message. Only emptiness is checked, because an
 * empty submission otherwise costs a round trip and produces a less useful error.
 * @param email Submitted email text.
 * @param password Submitted password, untrimmed.
 * @param mode Whether this is a sign-in or a registration.
 * @returns One message per invalid field; empty when both are present.
 */
function validate(
  email: string,
  password: string,
  mode: CredentialsFormMode,
): Partial<Record<CredentialField, string>> {
  const errors: Partial<Record<CredentialField, string>> = {};
  if (email.trim() === "") {
    errors.email = "Enter your email address.";
  }
  if (password === "") {
    errors.password = COPY[mode].passwordRequired;
  }
  return errors;
}

/**
 * Builds a `aria-describedby` value from the ids that are currently rendered.
 * @param ids Identifiers of the hint and error elements that exist for one control.
 * @returns The space-separated attribute value, or `undefined` when there is nothing to describe.
 */
function describedBy(ids: readonly (string | undefined)[]): string | undefined {
  const present = ids.filter((id): id is string => id !== undefined);
  return present.length === 0 ? undefined : present.join(" ");
}

/**
 * Email and password form shared by the sign-in and registration pages.
 *
 * Validation is announced the way the journey form announces it: one `role="alert"` summary whose
 * entries link to the invalid controls, focus moved to the summary, and `aria-invalid` plus
 * `aria-describedby` on each control. The password lives in component state only for the duration
 * of the mount; it is never written to storage, a URL or a log, and the failure text can only be
 * the server's published message or a fixed sentence.
 * @param props Form mode and the request to perform on submit.
 * @returns The credential form.
 */
export function CredentialsForm({ mode, submit }: CredentialsFormProps): JSX.Element {
  const copy = COPY[mode];
  const prefix = useId();
  const emailId = `${prefix}-email`;
  const passwordId = `${prefix}-password`;
  const passwordHintId = `${prefix}-password-hint`;
  const summaryId = `${prefix}-summary`;

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showErrors, setShowErrors] = useState(false);
  const [focusRequest, setFocusRequest] = useState(0);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<CredentialsFailure | null>(null);

  const summaryRef = useRef<HTMLDivElement>(null);
  const fieldRefs = useRef<Partial<Record<CredentialField, HTMLInputElement | null>>>({});

  const errors = validate(email, password, mode);
  // Messages and invalid marks appear only once the form is showing them: a fresh form must not
  // describe a control with an error element that is not rendered.
  const visible = showErrors ? errors : {};
  const invalidFields = CREDENTIAL_FIELDS.filter((field) => errors[field] !== undefined);
  const hasErrors = invalidFields.length > 0;
  const showSummary = showErrors && hasErrors;

  // Focus moves after the render that inserts the summary, so the element exists when it is
  // focused. Without this, a submit would move focus to nothing and the user would stay on the
  // button with no idea which field failed.
  useEffect(() => {
    if (focusRequest > 0) {
      summaryRef.current?.focus();
    }
  }, [focusRequest]);

  /**
   * Moves focus to one invalid control from the error summary.
   * @param event Activation of one summary entry.
   * @param field Field whose control should receive focus.
   */
  const selectField = (event: FormEvent<HTMLAnchorElement>, field: CredentialField): void => {
    event.preventDefault();
    fieldRefs.current[field]?.focus();
  };

  /**
   * Validates locally and, when the fields are present, performs the request.
   * @param event Submission of the form.
   */
  const handleSubmit = (event: FormEvent<HTMLFormElement>): void => {
    event.preventDefault();
    setShowErrors(true);
    if (hasErrors) {
      setFocusRequest((previous) => previous + 1);
      return;
    }
    setFailure(null);
    setPending(true);
    submit({ email, password })
      .catch((error: unknown) => {
        setFailure(describeFailure(error));
      })
      .finally(() => {
        setPending(false);
      });
  };

  return (
    <>
      {failure === null ? null : (
        <div className={styles.failure} role="alert">
          <p>{failure.message}</p>
          {failure.hint === null ? null : <p>{failure.hint}</p>}
        </div>
      )}
      {showSummary ? (
        <div className={styles.summary} id={summaryId} role="alert" ref={summaryRef} tabIndex={-1}>
          <p className={styles.summaryTitle}>Your details could not be submitted</p>
          <ul className={styles.summaryList}>
            {invalidFields.map((field) => (
              <li key={field}>
                <a
                  className={styles.summaryLink}
                  href={`#${field === "email" ? emailId : passwordId}`}
                  onClick={(event) => {
                    selectField(event, field);
                  }}
                >
                  {errors[field]}
                </a>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <form className={styles.form} onSubmit={handleSubmit} aria-busy={pending} noValidate>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={emailId}>
            Email address
          </label>
          <input
            aria-describedby={describedBy([
              visible.email === undefined ? undefined : `${emailId}-error`,
            ])}
            aria-invalid={visible.email !== undefined}
            autoComplete="email"
            className={styles.input}
            id={emailId}
            name="email"
            onChange={(event) => {
              setEmail(event.target.value);
            }}
            ref={(element) => {
              fieldRefs.current.email = element;
            }}
            type="email"
            value={email}
          />
          {visible.email === undefined ? null : (
            <p className={styles.error} id={`${emailId}-error`}>
              {visible.email}
            </p>
          )}
        </div>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={passwordId}>
            Password
          </label>
          {copy.passwordHint === null ? null : (
            <p className={styles.hint} id={passwordHintId}>
              {copy.passwordHint}
            </p>
          )}
          <input
            aria-describedby={describedBy([
              copy.passwordHint === null ? undefined : passwordHintId,
              visible.password === undefined ? undefined : `${passwordId}-error`,
            ])}
            aria-invalid={visible.password !== undefined}
            autoComplete={copy.passwordAutocomplete}
            className={styles.input}
            id={passwordId}
            name="password"
            onChange={(event) => {
              setPassword(event.target.value);
            }}
            ref={(element) => {
              fieldRefs.current.password = element;
            }}
            type="password"
            value={password}
          />
          {visible.password === undefined ? null : (
            <p className={styles.error} id={`${passwordId}-error`}>
              {visible.password}
            </p>
          )}
        </div>
        <div className={styles.actions}>
          <button className={styles.button} disabled={pending} type="submit">
            {pending ? copy.busy : copy.submit}
          </button>
        </div>
      </form>
    </>
  );
}
