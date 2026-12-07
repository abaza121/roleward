/*
 * Where a sign-in or registration returns to: the address a protected route recorded before it sent
 * the visitor to the form, validated so history state cannot navigate off the application.
 */
/**
 * Path a sign-in or registration returns to when the visitor arrived from nowhere in particular.
 *
 * The workspace lives under `/app` (ADR-016), and `/app/journey` is the first page a signed-in
 * learner finds useful, so it is where an account is most useful.
 */
const DEFAULT_RETURN_PATH = "/app/journey";

/**
 * Reads the address a protected route recorded before it redirected here.
 *
 * The router carries it in history state rather than the query string, so the address never leaves
 * the tab. The value is untrusted like any other input: only a same-origin absolute path is
 * accepted, because a value such as `//example.test` would navigate away from the application.
 * @param state History state of the sign-in or registration entry, still unknown.
 * @returns The path to return to, or the fallback when the state carries no usable path.
 */
export function returnPathFrom(state: unknown): string {
  if (typeof state !== "object" || state === null || !("from" in state)) {
    return DEFAULT_RETURN_PATH;
  }
  const from = state.from;
  if (typeof from !== "string" || !from.startsWith("/") || from.startsWith("//")) {
    return DEFAULT_RETURN_PATH;
  }
  return from;
}
