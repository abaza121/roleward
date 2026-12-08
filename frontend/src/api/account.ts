/**
 * Typed same-origin call for the account deletion (I4.09; plan §7.1–7.2).
 *
 * One operation, taken from `generated.d.ts`: `DELETE /api/v1/account` removes every journey of the
 * signed-in account with its full inventory, then the credential, every server-side session and the
 * receipts retained from earlier deletions, and answers with the hashed receipt written in the same
 * transaction.
 *
 * **The request is authoritative by its own members.** The account is the session's owner and never
 * a value in this body, the confirmation is the contract's constant `true`, and the expected version
 * is the account generation the caller derived from the journey summaries. This module sends no
 * owner, email, journey identifier or `Idempotency-Key`: the route publishes none of those, so a
 * retried deletion is a second request rather than a replay, and the receipt the server returns is
 * the only evidence this client reports.
 *
 * **Session authority.** The deletion is an unsafe write, so its `X-CSRF-Token` is passed in by the
 * caller from the in-memory session view. Nothing is read from `localStorage`, a cookie, a URL or a
 * module-level variable, and no token is remembered after the call.
 *
 * **Untrusted responses.** The body is parsed as `unknown` and the shared failure envelope is proved
 * before the payload is read. The members the receipt panel renders are then proved one by one, and
 * a payload that fails the check becomes `INTERNAL` with the client's fixed message instead of
 * reaching the page as `undefined`. The receipt is returned exactly as the server published it:
 * this module never adds, recomputes or repairs a count, an instant or a hash.
 */
import { ApiError } from "./client";
import type { components, paths } from "./generated";

/** Component schemas the generated document publishes for this operation. */
type Schemas = components["schemas"];

/** How many stored rows of one family the deletion removed. */
export type DeletionCount = Schemas["DeletionCount"];

/** The hashed receipt one account deletion leaves behind, with no private payload. */
export type DeletionReceipt = Schemas["DeletionReceipt"];

/** Path template the generated document publishes for the account route. */
const ACCOUNT_PATH: Extract<keyof paths, "/api/v1/account"> = "/api/v1/account";

/** Body template of one account deletion, exactly as the generated document publishes it. */
type AccountDeletionBody =
  paths["/api/v1/account"]["delete"]["requestBody"]["content"]["application/json"];

/** Arguments of one account deletion. */
export type DeleteAccountOptions = {
  /** Session token the route requires in `X-CSRF-Token`, taken from the in-memory session view. */
  readonly csrfToken: string;
  /** Account generation the caller derived from the journey versions it last read. */
  readonly expectedVersion: number;
};

/** One JSON object parsed from a response, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/**
 * Reports whether a parsed response is a non-null JSON object.
 * @param value Parsed response body, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reports whether a parsed document is the shared failure envelope.
 *
 * The check proves the members this module consumes — the discriminant and the error document's
 * code, message, details and retryable flag — rather than restating the generated schema.
 * @param document Parsed response body, still untrusted.
 * @returns True when the document is a failure envelope with a readable error document.
 */
function isFailureDocument(document: unknown): document is {
  status: "failed";
  result: Schemas["OperationFailure"];
} {
  if (!isRecord(document) || document.status !== "failed") {
    return false;
  }
  const result = document.result;
  return (
    isRecord(result) &&
    typeof result.code === "string" &&
    typeof result.message === "string" &&
    typeof result.details === "object" &&
    result.details !== null &&
    typeof result.retryable === "boolean"
  );
}

/**
 * Reports whether a parsed document is a success envelope carrying a result.
 * @param document Parsed response body, still untrusted.
 * @returns True when the status is `complete` and a result member is present.
 */
function isSuccessDocument(document: unknown): document is { status: "complete"; result: unknown } {
  return isRecord(document) && document.status === "complete" && Object.hasOwn(document, "result");
}

/**
 * Reports whether a member is a string with at least one character.
 * @param value Member of a parsed document, still untrusted.
 * @returns True when the value may be rendered as a non-empty label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether a member is one count of one stored family.
 *
 * `rows` may be zero: the receipt says a family was considered even when the journey never held a
 * row of it, so a zero is rendered rather than hidden.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as a receipt count.
 */
function isDeletionCount(value: unknown): value is DeletionCount {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.table) &&
    typeof value.rows === "number" &&
    Number.isInteger(value.rows) &&
    value.rows >= 0
  );
}

/**
 * Reports whether a parsed payload is the account receipt the route documents.
 *
 * The target must be `account` and the journey member absent or null, because the page publishes an
 * account receipt under the account path and a journey receipt would describe a deletion this
 * request did not make. The counts list must carry at least one entry and every entry must be a
 * readable count, so the evidence panel never prints a blank family.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be handed to the page as a deletion receipt.
 */
function isDeletionReceipt(value: unknown): value is DeletionReceipt {
  if (!isRecord(value) || value.schema_version !== 1) {
    return false;
  }
  const journeyId = value.journey_id;
  return (
    value.target === "account" &&
    (journeyId === undefined || journeyId === null) &&
    isNonEmptyString(value.deleted_at) &&
    isNonEmptyString(value.receipt_hash) &&
    Array.isArray(value.counts) &&
    value.counts.length > 0 &&
    value.counts.every((count: unknown) => isDeletionCount(count))
  );
}

/**
 * Reads the failure envelope of a non-ok response, or reports the response as unreadable.
 *
 * The body is read as JSON rather than as text, so a proxy's HTML error page never reaches a caller
 * as a message: a body that is not the envelope becomes `INTERNAL` with the client's fixed sentence.
 * @param response Non-ok response whose body still has to be read.
 * @returns The typed failure this module throws.
 */
async function failureOf(response: Response): Promise<ApiError> {
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    // A truncated or non-JSON body is not the envelope; the fixed message reports it below.
    document = undefined;
  }
  if (isFailureDocument(document)) {
    return new ApiError(response.status, document.result);
  }
  return ApiError.unreadable(response.status);
}

/**
 * Builds the request body of one account deletion.
 *
 * `confirmed` is the contract's constant `true`, and only the section's enabled destructive action
 * calls this module, so an unconfirmed request is never sent. `schema_version` is the envelope member
 * the route publishes and is passed explicitly rather than left to a default.
 * @param expectedVersion Account generation the caller derived from the journey versions it read.
 * @returns The body with no owner, email or journey member.
 */
function deletionBody(expectedVersion: number): AccountDeletionBody {
  return { confirmed: true, expected_version: expectedVersion, schema_version: 1 };
}

/**
 * Deletes the signed-in account and returns the receipt the transaction wrote.
 *
 * The caller is responsible for the two preconditions the contract states: an exact confirmation of
 * the account's own email address, and an account generation derived from the journey summaries.
 * Nothing is retried here and no replay key is sent; a retry is the caller's next explicit action.
 * @param options Session CSRF token and the derived account generation.
 * @returns The account receipt with one count per inventory family, the deletion instant and its hash.
 * @throws ApiError With `STALE_VERSION` (409) and both generations in the details when a journey
 * changed since the generation was read, `UNAUTHENTICATED` (401) without a session,
 * `ACCESS_DENIED` (403) for a rejected CSRF token, `NOT_FOUND` (404) for an account already removed,
 * and `INTERNAL` when the response is not a documented receipt.
 */
export async function deleteAccount(options: DeleteAccountOptions): Promise<DeletionReceipt> {
  // The one request: the session's token in the header, the derived generation and the constant
  // confirmation in the body, and no replay key, because the route publishes none.
  const response = await fetch(ACCOUNT_PATH, {
    method: "DELETE",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(deletionBody(options.expectedVersion)),
  });
  // The envelope decides what happened: a failure document is thrown before any payload is read.
  if (!response.ok) {
    throw await failureOf(response);
  }
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    // A body that is not JSON cannot be the success envelope; it is reported as unreadable.
    document = undefined;
  }
  if (!isSuccessDocument(document)) {
    throw ApiError.unreadable(response.status);
  }
  const payload = document.result;
  if (!isDeletionReceipt(payload)) {
    throw ApiError.unreadable(response.status);
  }
  return payload;
}
