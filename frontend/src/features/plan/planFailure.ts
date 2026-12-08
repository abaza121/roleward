/**
 * The one shape a plan page renders a failure in.
 *
 * Three facts are all a page needs: the closed code a caller switches on, a sentence that is safe
 * to render and says what happened, and whether the server said the same request may succeed later.
 * The sentence is this page's own copy when the request never reached the server, and the server's
 * own safe message when a failure envelope answered — never a message derived from response text
 * that was not a documented failure.
 */
import { ApiError } from "../../api/client";
import type { ApiErrorCode } from "../../api/client";

/** What one failed request reported: its typed code, a safe sentence and its retryability. */
export type FailureInfo = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** Explanation written by this page, or the server's own safe message. */
  readonly message: string;
  /** Whether the server said the same request may succeed later. */
  readonly retryable: boolean;
};

/**
 * Turns one caught failure into the fact a page renders.
 *
 * A documented failure envelope supplies the server's own safe message. Anything else — a dropped
 * connection, an HTML page from a proxy — carries no message this page would render, so the caller's
 * own sentence for that request is used and the failure is treated as retryable.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @param fallback Sentence this page wrote for the read or write that failed.
 * @returns The typed code, a safe sentence and whether another attempt may succeed.
 */
export function failureInfo(error: unknown, fallback: string): FailureInfo {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}

/**
 * Reports whether a failure ended the session.
 *
 * Only the documented `UNAUTHENTICATED` answer proves the session is gone; another status leaves
 * the question open, so a page shows it as a retryable failure instead of treating a network fault
 * as a sign-out.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns True when the server refused the request as unauthenticated.
 */
export function isSessionExpiry(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.code === "UNAUTHENTICATED");
}
