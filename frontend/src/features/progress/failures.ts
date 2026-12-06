/**
 * What one failed read reported, in the shape both progress-page reads render.
 *
 * A failure is never a string on its own. The page switches on the closed code and on `retryable`,
 * and writes its own sentence for the request that failed, so no response text reaches the reader.
 * A value caught from a request that never reached the server carries no code, so `null` states
 * that absence rather than inventing `INTERNAL`.
 *
 * Two classification helpers sit beside the facts because both reads answer the same question: a
 * refused session is not retryable from this page, and a missing approved plan is not a defect.
 */
import { ApiError, isNotFoundError } from "../../api/client";
import type { ApiErrorCode } from "../../api/client";

/** One failed read: its closed code, or null when no documented envelope answered. */
export type ReadFailure = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** Whether the server said the same request may succeed later; false hides the retry control. */
  readonly retryable: boolean;
};

/**
 * Turns one caught failure into the two facts the page renders.
 *
 * Only the documented envelope's code and retryability are read. Anything else — a dropped
 * connection, an HTML page from a proxy — has no code this page would show and is treated as
 * retryable, because a network fault is not evidence that the request cannot succeed.
 * @param error Value caught from a read, still unknown until narrowed here.
 * @returns The typed code and whether another read may succeed.
 */
export function failureFacts(error: unknown): ReadFailure {
  if (error instanceof ApiError) {
    return { code: error.code, retryable: error.retryable };
  }
  return { code: null, retryable: true };
}

/**
 * Reports whether a failure means the session must be established again.
 *
 * Only the documented `UNAUTHENTICATED` answer proves the session is gone; another status leaves
 * the question open, so a page shows it as a retryable read failure instead of treating a network
 * fault as a sign-out.
 * @param error Value caught from a read, still unknown until narrowed here.
 * @returns True when the server refused the request as unauthenticated.
 */
export function isRefusal(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.code === "UNAUTHENTICATED");
}

/**
 * Reports whether a failure means no approved plan version is reportable.
 *
 * The journey route answers an unknown or another account's identifier identically, so "not yours"
 * and "does not exist" reach the page as one state; the page states that no approved plan was
 * reported and never calls that absence readiness.
 * @param error Value caught from a read, still unknown until narrowed here.
 * @returns True for a documented `NOT_FOUND` failure or an unenveloped 404 response.
 */
export function isMissingRecord(error: unknown): boolean {
  return isNotFoundError(error);
}
