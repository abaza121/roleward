/**
 * Typed same-origin calls for the journey data danger zone: delete one journey, delete one source.
 *
 * Two writes, both destructive and both one-attempt:
 *
 * * `deleteJourney` uses the operation `generated.d.ts` already publishes — `DELETE
 *   /api/v1/journeys/{journey_id}` — and returns the hashed receipt the transaction wrote. That
 *   operation is mounted today, so this seam needs no regeneration.
 * * `deleteSource` targets a path the backend **does not publish yet**. The provisional template
 *   below is named as W5.09a's to reconcile: that card mounts the source-delete route, regenerates
 *   `openapi.json` and `generated.d.ts`, and replaces the constant here with the generated path
 *   template. Until then a call to this seam answers `404` from the deployed server, which the
 *   danger zone reports as a refusal rather than as a successful deletion.
 *
 * Five contracts hold for both calls, mirroring `account.ts`.
 *
 * **The request is authoritative by its own members.** The journey comes from the path and the
 * authenticated session, never from the body; the source identifier comes from the path; the
 * confirmation is the contract's constant `true`; and the expected version is the version the caller
 * last read. No owner, email or replay key is sent, so a retried deletion is a second request rather
 * than a replay, and the receipt the server returns is the only evidence this client reports.
 *
 * **Session authority.** Both are unsafe writes, so the `X-CSRF-Token` is passed in by the caller
 * from the in-memory session view. Nothing is read from `localStorage`, a cookie, a URL or a
 * module-level variable, and no token is remembered after the call.
 *
 * **One attempt, no retry.** Neither call retries. A stale refusal is the caller's to resolve by
 * re-reading the version; this module never sends a second request on its own.
 *
 * **Untrusted responses.** Each body is parsed as `unknown` and the shared failure envelope is
 * proved before the payload is read. A payload that fails the check becomes `INTERNAL` with the
 * client's fixed message instead of reaching the page as `undefined`. The receipt is returned exactly
 * as the server published it: this module never adds, recomputes or repairs a count, an instant or a
 * hash.
 *
 * **Historical citations become honestly unavailable.** A source deletion removes retrieval
 * material, not what the learner proved. The source receipt states that in its own
 * `citations_available` member, which this module reports unchanged and never fabricates as `true`.
 */
import { ApiError } from "./client";
import type { components, paths } from "./generated";

/** Component schemas the generated document publishes for these operations. */
type Schemas = components["schemas"];

/** How many stored rows of one family a deletion removed. */
export type DeletionCount = Schemas["DeletionCount"];

/** The hashed receipt one journey deletion leaves behind, with no private payload. */
export type JourneyDeletionReceipt = Schemas["DeletionReceipt"];

/** Path template the generated document publishes for the journey route. */
const JOURNEY_PATH: Extract<keyof paths, "/api/v1/journeys/{journey_id}"> =
  "/api/v1/journeys/{journey_id}";

/**
 * Provisional path template of one source deletion.
 *
 * **W5.09a owns this value.** The backend route exists only on a router `create_app` does not mount,
 * so it is absent from `openapi.json` and therefore from `generated.d.ts`. The consequence is
 * deliberate and is what keeps the published client honest: this constant is the one place a caller
 * can see that the path is not yet part of the contract. When W5.09a mounts the route and
 * regenerates the client, this constant is replaced by the generated template and the
 * `Extract<keyof paths, ...>` annotation becomes available in its place.
 */
const SOURCE_DELETE_PATH_LABEL = "/api/v1/journeys/{journey_id}/sources/{source_id}";

/** Journey identifier segment of a built path. */
const JOURNEY_PARAM = "{journey_id}";

/** Source identifier segment of a built path. */
const SOURCE_PARAM = "{source_id}";

/** Body template of one journey deletion, exactly as the generated document publishes it. */
type JourneyDeletionBody =
  paths["/api/v1/journeys/{journey_id}"]["delete"]["requestBody"]["content"]["application/json"];

/**
 * Body of one source deletion.
 *
 * It is typed here rather than read from `generated.d.ts` for the same reason the path is a
 * constant: the operation is not published yet. It carries exactly the two members the deletion
 * contract uses elsewhere — the expected version and the constant confirmation — so it needs no
 * vocabulary of its own, and W5.09a replaces it with the generated body template.
 */
type SourceDeletionBody = {
  readonly confirmed: true;
  readonly expected_version: number;
  readonly schema_version: 1;
};

/** Arguments of one journey deletion. */
export type DeleteJourneyOptions = {
  /** Journey to delete, from the route the caller is looking at. */
  readonly journeyId: string;
  /** Session token the route requires in `X-CSRF-Token`, taken from the in-memory session view. */
  readonly csrfToken: string;
  /** Journey version the caller last read; a changed journey is refused as stale. */
  readonly expectedVersion: number;
};

/** Arguments of one source deletion. */
export type DeleteSourceOptions = {
  /** Journey the source belongs to, from the route the caller is looking at. */
  readonly journeyId: string;
  /** Source to delete, `source:<uuid7>`, from the journey's own metadata-only source list. */
  readonly sourceId: string;
  /** Session token the route requires in `X-CSRF-Token`, taken from the in-memory session view. */
  readonly csrfToken: string;
  /** Source version the caller last read; a changed source is refused as stale. */
  readonly expectedVersion: number;
};

/**
 * The content-free receipt one source deletion returns.
 *
 * A source deletion keeps every piece of evidence the learner proved, so its receipt reports two
 * row counts and states that historical citations are no longer available. The two count members and
 * the availability statement are the whole document: it has no field for a source title, a locator,
 * an excerpt or a passage, which is what makes it safe to keep and to render after the source is
 * gone.
 */
export type SourceDeletionReceipt = {
  /** The source identifier the deletion removed, so a caller confirms the target it asked for. */
  readonly source_id: string;
  /** Passage rows the transaction removed, including their lexical index rows. */
  readonly removed_passages: number;
  /** `records` row versions the transaction removed; a captured source has exactly one. */
  readonly removed_records: number;
  /** Always `false`: the passages a historical citation quoted are gone, so it cannot be resolved. */
  readonly citations_available: false;
  /** Schema version the document declares. */
  readonly schema_version: 1;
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
 * Reports whether a member is a non-negative integer row count.
 *
 * Zero is a truthful answer: a source with no indexed passage reports zero removed passages rather
 * than hiding the family, so the check accepts zero and refuses a negative, fractional or non-numeric
 * value.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as a row count.
 */
function isRowCount(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

/**
 * Reports whether a member is one count of one stored family.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as a receipt count.
 */
function isDeletionCount(value: unknown): value is DeletionCount {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.table) &&
    isRowCount(value.rows)
  );
}

/**
 * Reports whether a parsed payload is a journey receipt naming this journey.
 *
 * The target must be `journey` and the identifier must be the one the caller asked to delete, so a
 * page never publishes an account receipt, or another journey's receipt, under its own heading. The
 * counts list must carry at least one entry and every entry must be readable, so the evidence panel
 * never prints a blank family.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @param journeyId Journey the caller asked to delete.
 * @returns True when the value may be handed to the page as a journey deletion receipt.
 */
function isJourneyDeletionReceipt(
  value: unknown,
  journeyId: string,
): value is JourneyDeletionReceipt {
  if (!isRecord(value) || value.schema_version !== 1) {
    return false;
  }
  return (
    value.target === "journey" &&
    value.journey_id === journeyId &&
    isNonEmptyString(value.deleted_at) &&
    isNonEmptyString(value.receipt_hash) &&
    Array.isArray(value.counts) &&
    value.counts.length > 0 &&
    value.counts.every((count: unknown) => isDeletionCount(count))
  );
}

/**
 * Reports whether a parsed payload is the source receipt this route documents.
 *
 * `citations_available` must be the constant `false`: a receipt that claimed `true` would say the
 * passages a historical citation quoted are still resolvable, which the deletion made impossible.
 * The source identifier must echo the one the caller asked to remove.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @param sourceId Source the caller asked to delete.
 * @returns True when the value may be handed to the page as a source deletion receipt.
 */
function isSourceDeletionReceipt(
  value: unknown,
  sourceId: string,
): value is SourceDeletionReceipt {
  if (!isRecord(value) || value.schema_version !== 1) {
    return false;
  }
  return (
    value.source_id === sourceId &&
    isRowCount(value.removed_passages) &&
    isRowCount(value.removed_records) &&
    value.citations_available === false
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
 * Sends one deletion request and returns the raw `result` of its success envelope.
 *
 * The response is read once: a failure envelope becomes a typed `ApiError` before the status is
 * inspected, and a body that is not the success envelope becomes `INTERNAL`. The result is returned
 * as `unknown` so each caller proves the members it renders.
 * @param path Versioned path the deletion addresses.
 * @param body Confirmed deletion body.
 * @param csrfToken Session token the route requires in `X-CSRF-Token`.
 * @returns The success envelope's result, still untrusted.
 * @throws ApiError For a documented failure envelope or a body that is not the success envelope.
 */
async function requestDeletion(
  path: string,
  body: JourneyDeletionBody | SourceDeletionBody,
  csrfToken: string,
): Promise<unknown> {
  const response = await fetch(path, {
    method: "DELETE",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken,
    },
    body: JSON.stringify(body),
  });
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
  return document.result;
}

/**
 * Builds the path of one journey deletion.
 * @param journeyId Journey to delete.
 * @returns The versioned path with the identifier substituted.
 */
function journeyDeletionPath(journeyId: string): string {
  return JOURNEY_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the path of one source deletion from the provisional template.
 * @param journeyId Journey the source belongs to.
 * @param sourceId Source to delete.
 * @returns The versioned path with both identifiers substituted.
 */
function sourceDeletionPath(journeyId: string, sourceId: string): string {
  return SOURCE_DELETE_PATH_LABEL.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    SOURCE_PARAM,
    encodeURIComponent(sourceId),
  );
}

/**
 * Deletes one journey and returns the receipt its transaction wrote.
 *
 * The caller is responsible for the one precondition the contract states: the journey version it
 * last read. Nothing is retried and no replay key is sent; a retry is the caller's next explicit
 * action after re-reading the version.
 * @param options Journey to delete, the session's CSRF token and the expected version.
 * @returns The journey receipt with one count per inventory family, the deletion instant and its hash.
 * @throws ApiError With `STALE_VERSION` (409) and both versions in the details when the journey moved
 * since the version was read, `UNAUTHENTICATED` (401) without a session, `ACCESS_DENIED` (403) for a
 * rejected CSRF token, `NOT_FOUND` (404) for a journey this session cannot see, and `INTERNAL` when
 * the response is not a documented receipt.
 */
export async function deleteJourney(
  options: DeleteJourneyOptions,
): Promise<JourneyDeletionReceipt> {
  const result = await requestDeletion(
    journeyDeletionPath(options.journeyId),
    { confirmed: true, expected_version: options.expectedVersion, schema_version: 1 },
    options.csrfToken,
  );
  if (!isJourneyDeletionReceipt(result, options.journeyId)) {
    throw ApiError.unreadable(200);
  }
  return result;
}

/**
 * Deletes one source of one journey and returns its content-free receipt.
 *
 * The receipt states two row counts and that historical citations are no longer available; it says
 * nothing about the evidence the learner proved, because a source deletion removes retrieval
 * material and never an attempt or an evaluation.
 *
 * The path is provisional until W5.09a mounts the route, so a deployed server answers `404` and this
 * call surfaces that as a typed `NOT_FOUND` refusal rather than as a deletion.
 * @param options Journey, source, the session's CSRF token and the expected source version.
 * @returns The source receipt: the echoed identifier, two counts and `citations_available: false`.
 * @throws ApiError With `STALE_VERSION` (409) when the source moved since the version was read,
 * `NOT_FOUND` (404) for a source this session cannot see — which is also every answer until the
 * route is mounted — `UNAUTHENTICATED` (401), `ACCESS_DENIED` (403) for a rejected CSRF token, and
 * `INTERNAL` when the response is not a documented receipt.
 */
export async function deleteSource(
  options: DeleteSourceOptions,
): Promise<SourceDeletionReceipt> {
  const result = await requestDeletion(
    sourceDeletionPath(options.journeyId, options.sourceId),
    { confirmed: true, expected_version: options.expectedVersion, schema_version: 1 },
    options.csrfToken,
  );
  if (!isSourceDeletionReceipt(result, options.sourceId)) {
    throw ApiError.unreadable(200);
  }
  return result;
}
