/**
 * What one failed path-page request reported, in the shape the page renders.
 *
 * A failure is never a bare string: the page switches on the closed code, on whether the server said
 * another attempt may succeed and on the two versions a conflict publishes, and it writes its own
 * sentence for the request that failed, so no response text reaches the reader. A value caught from a
 * request that never reached the server carries no code, and `null` states that absence rather than
 * inventing `INTERNAL`.
 *
 * The module is the path feature's own, as `features/progress/failures.ts` is the progress page's,
 * because each feature reads only the facts its own panels render and a shared helper would have to
 * carry members one of them never shows.
 */
import { ApiError, isNotFoundError } from "../../api/client";
import type { ApiErrorCode, ApiErrorDetails } from "../../api/client";

/** One failed request: its closed code, retryability and either published version. */
export type ReadFailure = {
  /** Closed error code the failure reported, or null when the request never reached the server. */
  readonly code: ApiErrorCode | null;
  /** HTTP status the failure carried, or null when no response arrived. */
  readonly status: number | null;
  /** Whether the server said the same request may succeed later; false hides the retry control. */
  readonly retryable: boolean;
  /** Version the refused write asserted, when the failure published one. */
  readonly expectedVersion: number | null;
  /** Version the server held, when the failure published one. */
  readonly actualVersion: number | null;
};

/**
 * Reads one allowlisted detail as an integer.
 *
 * The details document is a map of string, number and boolean values, so a value is only a version
 * when it really is a whole number; anything else stays absent rather than being rendered.
 * @param details Details document of the failure, or an empty object.
 * @param key Allowlisted detail name, for example `expected_version`.
 * @returns The integer, or null when the detail is absent or of another type.
 */
function detailNumber(details: ApiErrorDetails, key: string): number | null {
  const value = details[key];
  return typeof value === "number" && Number.isInteger(value) ? value : null;
}

/**
 * Turns one caught failure into the facts the page renders.
 *
 * Only the documented envelope's members are read. Anything else — a dropped connection, an HTML error
 * page from a proxy — has no code this page would show and is treated as retryable, because a network
 * fault is not evidence that the request cannot succeed.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns The typed code, the status, retryability and either published version.
 */
export function failureFacts(error: unknown): ReadFailure {
  if (error instanceof ApiError) {
    return {
      code: error.code,
      status: error.status,
      retryable: error.retryable,
      expectedVersion: detailNumber(error.details, "expected_version"),
      actualVersion: detailNumber(error.details, "actual_version"),
    };
  }
  return { code: null, status: null, retryable: true, expectedVersion: null, actualVersion: null };
}

/**
 * Reports whether a failure means the session must be established again.
 *
 * Only the documented `UNAUTHENTICATED` answer proves the session is gone; another status leaves the
 * question open, so the page shows it as a retryable failure instead of treating a network fault as a
 * sign-out.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns True when the server refused the request as unauthenticated.
 */
export function isRefusal(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.code === "UNAUTHENTICATED");
}

/**
 * Reports whether a failure means this journey holds no reportable path or approved plan.
 *
 * The progress route answers an unknown journey, another account's journey and a journey with no
 * stored path or plan identically, so the page states one absence rather than guessing which it was.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns True for a documented `NOT_FOUND` failure or an unenveloped 404 response.
 */
export function isMissingRecord(error: unknown): boolean {
  return isNotFoundError(error);
}
