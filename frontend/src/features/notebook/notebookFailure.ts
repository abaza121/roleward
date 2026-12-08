/**
 * One caught failure, reduced to the facts this page's regions render.
 *
 * The shell throws one typed `ApiError` for every documented refusal, and anything else — a dropped
 * connection, a proxy's HTML page — is reported with the fallback sentence the caller wrote. A
 * caller switches on the closed code and the reported retryability, never on message text, and the
 * server's safe message is the only server text that reaches a reader.
 */
import { ApiError } from "../../api/client";
import type { FailureInfo } from "./useNotebookSources";

/**
 * Turns one caught value into the failure a region displays.
 * @param error Value caught from a request, still unknown until narrowed here.
 * @param fallback Sentence this page wrote for the request that failed.
 * @returns The typed code, a safe sentence and whether another attempt may succeed.
 */
export function toFailureInfo(error: unknown, fallback: string): FailureInfo {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, retryable: error.retryable };
  }
  return { code: null, message: fallback, retryable: true };
}
