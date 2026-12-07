import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";
import type { JSX, ReactNode } from "react";
import {
  ApiError,
  getSession,
  registerAccount,
  signIn as requestSignIn,
  signOut as requestSignOut,
} from "../../api/client";
import type { ApiErrorCode, SessionView } from "../../api/client";
import { privateQueryKey } from "../../api/queryKeys";
import {
  SESSION_EXPIRED_NOTICE,
  SessionContext,
  SIGN_OUT_FAILED_NOTICE,
} from "./sessionContext";
import type { Credentials, SessionContextValue } from "./sessionContext";

/** One resolved state of the session check; the loading state carries no view. */
type SessionState =
  | { status: "loading"; session: null; failureCode: null }
  | { status: "anonymous"; session: null; failureCode: null }
  | { status: "authenticated"; session: SessionView; failureCode: null }
  | { status: "failed"; session: null; failureCode: ApiErrorCode | null };

/** The state every mount starts in, before the session route has answered. */
const INITIAL_STATE: SessionState = { status: "loading", session: null, failureCode: null };

/**
 * Reports whether a failed session read proves the visitor is signed out.
 *
 * Only the documented `UNAUTHENTICATED` (401) answers that question. Any other status — a 5xx, a
 * proxy's HTML error page, a dropped connection — leaves the question open, so it is reported as a
 * retryable failure and the shell keeps rendering instead of pretending to be signed out.
 * @param error Rejection reason of the session read, still unknown until narrowed here.
 * @returns True when the server refused the request as unauthenticated.
 */
function isUnauthenticated(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

/** Props of the session provider. */
export type SessionProviderProps = {
  /** The tree every route renders inside, including the router. */
  children: ReactNode;
};

/**
 * Holds the signed-in session in memory for the whole application.
 *
 * The provider never reads or writes browser storage: the session cookie is `HttpOnly` and this
 * view — owner, email, CSRF token and expiry — exists only in React state, so a reload restores it
 * by asking `GET /api/v1/auth/session` again. Two behaviours follow from that. A failed read is a
 * visible, retryable state rather than an empty shell, because a network failure is not a sign-out.
 * A write that the server answers with 401 clears the view and leaves one fixed sentence on the
 * sign-in page, so an expired session is explained instead of looking like a broken form.
 *
 * The read itself is lazy: it starts when a component reads the session view through `useSession`,
 * which every guard, the workspace shell and each page that needs the request token does, and not
 * when the provider mounts. No public page reads the view, so a first visit to `/` issues no
 * request and the shell stays in `loading` — a state no public page displays — until the visitor
 * opens `/app`.
 * @param props The tree to provide the session to.
 * @returns The context provider element.
 */
export function SessionProvider({ children }: SessionProviderProps): JSX.Element {
  const queryClient = useQueryClient();
  const [state, setState] = useState<SessionState>(INITIAL_STATE);
  const [notice, setNotice] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  // The read is lazy: a public page never asks who the visitor is, so it issues no request at all.
  const [checkRequested, setCheckRequested] = useState(false);
  const ownerId = state.session?.owner_id ?? null;

  // Scope eviction to the outgoing owner. The next owner uses distinct keys even before cleanup.
  useEffect(() => {
    if (ownerId === null) {
      return;
    }
    return () => {
      queryClient.removeQueries({ queryKey: privateQueryKey(ownerId) });
    };
  }, [ownerId, queryClient]);

  // One session read per attempt, and only once a guarded route has asked for it. The cleanup flag
  // keeps a slow response from writing state after the provider unmounted, and StrictMode's double
  // mount stays harmless because the read is a GET.
  useEffect(() => {
    if (!checkRequested) {
      return;
    }
    let active = true;
    getSession().then(
      (session) => {
        if (active) {
          setState({ status: "authenticated", session, failureCode: null });
        }
      },
      (error: unknown) => {
        if (!active) {
          return;
        }
        if (isUnauthenticated(error)) {
          setState({ status: "anonymous", session: null, failureCode: null });
          return;
        }
        setState({
          status: "failed",
          session: null,
          failureCode: error instanceof ApiError ? error.code : null,
        });
      },
    );
    return () => {
      active = false;
    };
  }, [attempt, checkRequested]);

  /**
   * Asks for the one session read, on behalf of a route that needs it.
   *
   * It is idempotent: the request is a flag, so a guarded route that mounts, remounts or renders
   * inside the shell still produces exactly one read per attempt. Nothing else changes state here,
   * so a route that never calls it — every public page — leaves the shell in `loading` and silent.
   */
  const requestSessionCheck = useCallback((): void => {
    setCheckRequested(true);
  }, []);

  const retrySessionCheck = useCallback((): void => {
    // The state is reset by the action rather than by the effect, so the effect only ever writes
    // state from a resolved request and a retry shows its waiting state immediately. A retry is
    // also the one other way to ask for the read, which keeps it working after a failed first one.
    setState(INITIAL_STATE);
    setCheckRequested(true);
    setAttempt((previous) => previous + 1);
  }, []);

  const signIn = useCallback(async (credentials: Credentials): Promise<SessionView> => {
    const session = await requestSignIn(credentials);
    setState({ status: "authenticated", session, failureCode: null });
    setNotice(null);
    return session;
  }, []);

  const register = useCallback(async (credentials: Credentials): Promise<SessionView> => {
    const session = await registerAccount(credentials);
    setState({ status: "authenticated", session, failureCode: null });
    setNotice(null);
    return session;
  }, []);

  const expireSession = useCallback((): void => {
    setState({ status: "anonymous", session: null, failureCode: null });
    setNotice(SESSION_EXPIRED_NOTICE);
  }, []);

  const signOut = useCallback(async (): Promise<void> => {
    const current = state.session;
    let failure: unknown = null;
    if (current !== null) {
      try {
        await requestSignOut(current.csrf_token);
      } catch (error: unknown) {
        failure = error;
      }
    }
    // The local view is cleared whatever the server answered: the person asked to sign out, and
    // keeping a token in memory after that request would be the worse failure. The notice says the
    // server could not confirm the deletion, so nothing claims more than it knows.
    setState({ status: "anonymous", session: null, failureCode: null });
    setNotice(failure === null ? null : SIGN_OUT_FAILED_NOTICE);
  }, [state.session]);

  const value = useMemo<SessionContextValue>(
    () => ({
      status: state.status,
      session: state.session,
      failureCode: state.failureCode,
      notice,
      signIn,
      register,
      signOut,
      requestSessionCheck,
      retrySessionCheck,
      expireSession,
    }),
    [
      state,
      notice,
      signIn,
      register,
      signOut,
      requestSessionCheck,
      retrySessionCheck,
      expireSession,
    ],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}
