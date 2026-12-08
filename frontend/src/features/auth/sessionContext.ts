/*
 * The session contract between the application root and every route: the state a signed-in visitor
 * is in, the operations that change it, and the two fixed sentences the sign-in page explains with.
 *
 * It lives in a module without JSX so the context, the hook and the types are exported without
 * splitting the provider across files.
 */
import { createContext, useContext, useEffect } from "react";
import type { ApiErrorCode, SessionView } from "../../api/client";

/**
 * The four states the shell's session view can be in.
 *
 * `failed` is deliberately distinct from `anonymous`: a network or server failure says nothing
 * about whether the visitor is signed in, so it must not be shown as a signed-out shell or send the
 * visitor to the sign-in page. Only a 401 from the session route means `anonymous`.
 */
export type SessionStatus = "loading" | "anonymous" | "authenticated" | "failed";

/** Credentials one sign-in or registration submits; the password is never stored anywhere. */
export type Credentials = {
  /** Address the account signs in with. */
  email: string;
  /** Submitted password, held only long enough to send it and cleared on unmount. */
  password: string;
};

/** The session services every route may use. */
export type SessionContextValue = {
  /** Current state of the session check or of the session the server accepted. */
  status: SessionStatus;
  /** The in-memory session view, present exactly while `status` is `authenticated`. */
  session: SessionView | null;
  /** Documented error code of a failed session check, or `null` when it did not fail. */
  failureCode: ApiErrorCode | null;
  /** One fixed sentence explaining why the reader is on the sign-in page, or `null`. */
  notice: string | null;
  /** Reads the session the browser's cookie resolves to, and holds it in memory. */
  signIn(credentials: Credentials): Promise<SessionView>;
  /** Registers an account, which also opens its first session. */
  register(credentials: Credentials): Promise<SessionView>;
  /** Ends the session on the server and clears the in-memory view. */
  signOut(): Promise<void>;
  /**
   * Starts the one session read, if it has not started yet.
   *
   * A guarded route calls this when it mounts, because that is the first address that needs to know
   * who the visitor is. A public page calls nothing: it renders no guard, mounts no shell and reads
   * no session view, so a first visit to `/` issues no request at all.
   */
  requestSessionCheck(): void;
  /** Repeats the session read after a failed check. */
  retrySessionCheck(): void;
  /** Clears a session the server has already refused, with an explanation on the sign-in page. */
  expireSession(): void;
};

/**
 * Text the sign-in page shows after a journey call was refused as unauthenticated.
 *
 * It is a fixed client sentence rather than server text, because it explains what the interface did
 * (cleared the session) and not only what the server answered.
 */
export const SESSION_EXPIRED_NOTICE = "Your session expired; sign in again.";

/**
 * Text the sign-in page shows when the sign-out request itself failed.
 *
 * The in-memory view is cleared either way, so the person is signed out of this tab; this sentence
 * says what is still uncertain instead of claiming the server deleted the session.
 */
export const SIGN_OUT_FAILED_NOTICE =
  "You were signed out of this browser, but the server could not confirm that the session was " +
  "deleted. It may stay valid until it expires.";

/** Context handle. It is `null` until a provider is mounted, so a missing provider fails loudly. */
export const SessionContext = createContext<SessionContextValue | null>(null);

/**
 * Reads the shell's session services from context.
 *
 * Reading the view is what starts the one read, so a component that renders a session-dependent
 * control — a guard, the workspace shell, a page that needs the request token — asks for it simply
 * by reading it. The request is a flag in the provider, so any number of consumers still produce
 * exactly one read per attempt, and a page that reads nothing never causes one.
 * @returns The session state and the operations that change it.
 * @throws Error If used outside `SessionProvider`, which would otherwise read as anonymous.
 */
export function useSession(): SessionContextValue {
  const value = useContext(SessionContext);
  if (value === null) {
    throw new Error("useSession must be used inside a SessionProvider.");
  }
  const { requestSessionCheck } = value;
  // The provider's function is stable, so this asks once per mount rather than once per render.
  useEffect(() => {
    requestSessionCheck();
  }, [requestSessionCheck]);
  return value;
}
