/**
 * What one failed assessment request reported, in the shape every page component renders.
 *
 * A failure is never a string on its own: the typed code is what a reader and the page switch on, a
 * safe sentence explains it, and `retryable` says whether another attempt may succeed. A value
 * caught from a request that never reached the server carries no code, so `null` states that
 * absence rather than inventing `INTERNAL`.
 */
import { ApiError } from "../../api/client";
import type { ApiErrorCode } from "../../api/client";

/** One failed request: its typed code, a safe sentence and whether it may pass later. */
export type FailureInfo = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** Sentence this page wrote, or the server's own safe message. */
  readonly message: string;
  /** Whether the server said the same request may succeed later. */
  readonly retryable: boolean;
};

/**
 * Turns one caught failure into the fact the page renders.
 *
 * Only the failure's typed code, retryability and safe message are read. A message from the server
 * is rendered as text and never as markup, and a value that is not an `ApiError` — a dropped
 * connection, a rejected fetch — gets the caller's own sentence so no foreign text is shown.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @param fallback Sentence this page wrote for the request that failed.
 * @returns The typed code, a safe sentence and whether another attempt may succeed.
 */
export function failureInfo(error: unknown, fallback: string): FailureInfo {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}
