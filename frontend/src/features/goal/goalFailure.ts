/**
 * What one failed goal-page request reported, in the shape the page renders.
 *
 * A failure is never a bare string. The page switches on the closed code, on whether the server said
 * another attempt may succeed and on the two versions a stale refusal publishes, and it writes its
 * own sentence for the request that failed, so no response text reaches the reader. A value caught
 * from a request that never reached the server carries no code, and `null` states that absence
 * rather than inventing `INTERNAL`.
 *
 * The two version members exist because a `STALE_VERSION` refusal is the one conflict this page
 * recovers from, and the contract allowlists both versions in its details: showing them is what lets
 * the learner keep every edit and decide whether to read the stored goal again.
 */
import { ApiError, isNotFoundError } from "../../api/client";
import type { ApiErrorCode, ApiErrorDetails } from "../../api/client";

/** One failed request: its closed code, retryability and the versions a conflict named. */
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
 * Only the documented envelope's members are read. Anything else — a dropped connection, an HTML
 * error page from a proxy — has no code this page would show and is treated as retryable, because a
 * network fault is not evidence that the request cannot succeed.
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
 * Reports whether a failure is the stale-version refusal rather than another refusal.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns True when the server refused the write because the goal moved on.
 */
export function isStale(error: unknown): boolean {
  return error instanceof ApiError && error.code === "STALE_VERSION";
}

/**
 * Reports whether a failure means the session must be established again.
 *
 * Only the documented `UNAUTHENTICATED` answer proves the session is gone; another status leaves the
 * question open, so the page shows it as a retryable failure instead of treating a network fault as
 * a sign-out.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns True when the server refused the request as unauthenticated.
 */
export function isRefusal(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.code === "UNAUTHENTICATED");
}

/**
 * Reports whether a failure means this journey holds no goal to report on.
 *
 * An unknown journey and another account's journey answer identically, so the page states one
 * absence rather than guessing which it was.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @returns True for a documented `NOT_FOUND` failure or an unenveloped 404 response.
 */
export function isMissingRecord(error: unknown): boolean {
  return isNotFoundError(error);
}
