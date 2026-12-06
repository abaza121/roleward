/**
 * Typed same-origin transport for one journey's notebook and the source pack its activity reads.
 *
 * Three operations, all taken from `generated.d.ts`: the notebook read
 * (`GET /api/v1/journeys/{journey_id}/notebook`), the selection revision
 * (`PUT /api/v1/journeys/{journey_id}/notebook/selection`) and pack preparation
 * (`POST /api/v1/journeys/{journey_id}/activities/{activity_id}/prepare`). Every path, request
 * member and result member is a generated type, so a field the server renames fails
 * `npm run typecheck` here instead of reaching a learner as `undefined`; this module hand-writes
 * no response shape, and the whole committed document is the operation's own `result`.
 *
 * **Two resources, two authorities.** The notebook read publishes the selection and one
 * metadata-only view per listed snapshot. The pack and the research run are published *only* by
 * preparation: the read carries neither, so a caller must not present a prepared pack as part of
 * the stored notebook, and this module never mints a pack from a read. `confirmNotebookSource` is
 * deliberately absent — the upload flow owns it, and this transport must not become a second
 * entry point to it.
 *
 * **Session authority.** An unsafe call carries the session's `X-CSRF-Token`. It is an argument on
 * every call and is copied from the caller's in-memory session view: this module reads no storage,
 * no cookie and no URL, and keeps no credential. Neither write takes an `Idempotency-Key`: the
 * pack route replays by reusing an adequate pack, and the selection route asserts the version it
 * replaces, so an idempotency header would name a receipt the routes do not document. The journey
 * and activity identifiers come from the caller's authorised read, never from a form field.
 *
 * **Conflicts are typed results, not exceptions.** The one conflict the selection route documents
 * is `STALE_VERSION`: it is returned as a member of `SelectionOutcome` carrying both versions, so
 * a panel can show the version it asserted beside the version the server holds and keep the
 * learner's draft. Every other refusal stays the shell's `ApiError`, which the caller switches on
 * by `code` and `retryable` rather than by message text.
 */
import { ApiError } from "./client";
import type { ApiErrorDetails } from "./client";
import type { components, operations, paths } from "./generated";

/** The notebook document `readJourneyNotebook` publishes: the record, its version and its sources. */
export type NotebookDocument =
  operations["readJourneyNotebook"]["responses"][200]["content"]["application/json"]["result"];

/** The stored notebook record: plan pin, selected and excluded snapshots, packs and note ids. */
export type LearningNotebook = NotebookDocument["notebook"];

/** One source the notebook lists, with the snapshot version a citation would name. */
export type NotebookSource = NotebookDocument["sources"][number];

/** One immutable source snapshot's metadata; the notebook and the pack publish the same schema. */
export type SourceSnapshot = NotebookSource["snapshot"];

/** The prepared or reused pack `prepareActivitySourcePack` publishes, with its sources and run. */
export type PackPreparation =
  operations["prepareActivitySourcePack"]["responses"][200]["content"]["application/json"]["result"];

/** The immutable, versioned source pack: its status, coverage, reasons and unresolved facets. */
export type LessonSourcePack = PackPreparation["pack"];

/** One source the preparation assessed or selected, with its reviewed evaluation. */
export type PackSource = PackPreparation["sources"][number];

/** One bounded research run; absent from a preparation that reused a pack and researched nothing. */
export type ResearchRun = NonNullable<PackPreparation["research_run"]>;

/** Facet-by-facet coverage of the objective by the passages a pack selected. */
export type CoverageReport = LessonSourcePack["coverage"];

/** One facet of that coverage report, with the closed state the server assigned it. */
export type CoverageFacet = CoverageReport["facets"][number];

/** The reviewed assessment of one pack source: authority, decision, relevance and reasons. */
export type SourceEvaluation = PackSource["evaluation"];

/** Closed pack status the runtime publishes: whether the pack may carry a lesson. */
export type PackStatus = LessonSourcePack["status"];

/** Closed coverage state of one objective facet, as the pack's report assigned it. */
export type CoverageState = CoverageFacet["status"];

/** The card vocabulary one evaluated pack source carries, derived from what the run proved. */
export type SourceCardState = PackSource["card"];

/** Closed scope of one source record: shareable or readable only inside one journey. */
export type SourceVisibility = SourceSnapshot["visibility"];

/** Which research seam one preparation used; `fixture` contacted nothing. */
export type PackSearchMode = PackPreparation["search_mode"];

/** One recoverable state a bounded research run ended in. */
export type ResearchErrorState = ResearchRun["error_states"][number];

/** Reviewed decision about one source. */
export type SourceDecision = SourceEvaluation["decision"];

/** Authority tier of one source, for ranking and not for trust. */
export type SourceAuthorityTier = SourceEvaluation["authority"];

/** Whether the snapshot's content could be read at all. */
export type SourceAccessState = SourceSnapshot["access_state"];

/** The limits one research run was given, as the run published them. */
export type ResearchBudget = NonNullable<ResearchRun["budget"]>;

/** Provider usage the run actually reported, or the unknown record when nothing was measured. */
export type ResearchUsage = NonNullable<ResearchRun["usage"]>;

/** The committed selection revision `updateJourneyNotebookSelection` publishes. */
export type NotebookSelectionResult =
  operations["updateJourneyNotebookSelection"]["responses"][200]["content"]["application/json"]["result"];

/** Body of the selection route, exactly as the contract publishes it. */
export type NotebookSelectionBody =
  operations["updateJourneyNotebookSelection"]["requestBody"]["content"]["application/json"];

/** Body of the preparation route, exactly as the contract publishes it. */
export type PackPrepareBody =
  operations["prepareActivitySourcePack"]["requestBody"]["content"]["application/json"];

/**
 * What one selection revision reported: a committed revision, or the one conflict the route types.
 *
 * A stale refusal keeps every value the learner entered, because nothing here rewrites or clears
 * them: the outcome is a value the panel renders beside the draft it still holds.
 */
export type SelectionOutcome =
  | {
      /** The revision committed; the result carries both versions and the stored selection. */
      readonly kind: "committed";
      /** The committed revision, the stored notebook it produced and the new version. */
      readonly result: NotebookSelectionResult;
    }
  | {
      /** The stored version moved on from the one this revision asserted; nothing was written. */
      readonly kind: "stale";
      /** Version the request asserted, as the failure reported it, or null without the detail. */
      readonly expectedVersion: number | null;
      /** Version the server holds, as the failure reported it, or null without the detail. */
      readonly actualVersion: number | null;
      /** The server's safe explanation, rendered as text and never as markup. */
      readonly message: string;
    };

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for an activity segment. */
const ACTIVITY_PARAM = "{activity_id}";

/** Path template of one journey's notebook read and selection collection. */
const NOTEBOOK_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/notebook`> =
  "/api/v1/journeys/{journey_id}/notebook";

/** Path template of one journey's selection revision. */
const SELECTION_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/notebook/selection`> =
  "/api/v1/journeys/{journey_id}/notebook/selection";

/** Path template of one activity's pack preparation. */
const PREPARE_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/activities/${string}/prepare`
> = "/api/v1/journeys/{journey_id}/activities/{activity_id}/prepare";

/** Allowlisted detail key that carries the version the failed revision asserted. */
const EXPECTED_VERSION_DETAIL = "expected_version";

/** Allowlisted detail key that carries the version the store holds. */
const ACTUAL_VERSION_DETAIL = "actual_version";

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
 * Reports whether a parsed response is the shared failure envelope.
 *
 * The check proves the members this module consumes — the discriminant and the error document's
 * code, message, details and retryable flag — rather than restating the generated schema.
 * @param document Parsed response body, still untrusted.
 * @returns True when the document is a failure envelope with a readable error document.
 */
function isFailureDocument(document: unknown): document is {
  status: "failed";
  result: components["schemas"]["OperationFailure"];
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
 * Reports whether a parsed response is a success envelope carrying a result.
 * @param document Parsed response body, still untrusted.
 * @returns True when `status` is `complete` and a `result` member is present.
 */
function isSuccessDocument(document: unknown): document is { status: "complete"; result: unknown } {
  return isRecord(document) && document.status === "complete" && Object.hasOwn(document, "result");
}

/**
 * Sends one notebook request and returns the `result` of its success envelope.
 *
 * A documented failure becomes `ApiError` before the status is inspected, because the envelope is
 * the server's own authority on what went wrong. The one conflict code the selection route types
 * is translated by the caller; a body that is neither envelope becomes `INTERNAL` with a fixed
 * message, so an HTML error page from a proxy is never rendered as a notebook document.
 * @param path Versioned path below the API base, built from a generated template.
 * @param init Method, headers and body of the request.
 * @returns The success envelope's result, still typed as `unknown` for the caller to narrow.
 * @throws ApiError For a documented failure envelope, an unenveloped non-ok response, or a body that
 * is not the documented success envelope.
 */
async function request(path: string, init: RequestInit): Promise<unknown> {
  const response = await fetch(path, init);
  let document: unknown;
  try {
    document = await response.json();
  } catch {
    // A truncated or non-JSON body is not the envelope; the checks below report it as unreadable.
    document = undefined;
  }
  if (isFailureDocument(document)) {
    throw new ApiError(response.status, document.result);
  }
  if (!response.ok) {
    throw ApiError.unreadable(response.status);
  }
  if (!isSuccessDocument(document)) {
    throw ApiError.unreadable(response.status);
  }
  return document.result;
}

/**
 * Builds the versioned path of one journey's notebook.
 * @param journeyId Server-issued journey identifier, encoded into the one path segment.
 * @returns The concrete path the request is sent to.
 */
function notebookPath(journeyId: string): string {
  return NOTEBOOK_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one journey's selection collection.
 * @param journeyId Journey whose selection is written.
 * @returns The concrete path the request is sent to.
 */
function selectionPath(journeyId: string): string {
  return SELECTION_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one activity's pack preparation.
 * @param journeyId Journey the activity belongs to.
 * @param activityId Activity the pack is prepared for, encoded into one path segment.
 * @returns The concrete path the request is sent to.
 */
function preparePath(journeyId: string, activityId: string): string {
  return PREPARE_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    ACTIVITY_PARAM,
    encodeURIComponent(activityId),
  );
}

/**
 * Reads one allowlisted version detail, refusing anything that is not a reported version.
 *
 * The engine reports `0` for the version a party does not have — a first revision asserts no
 * stored version — so zero is accepted here and interpreted by the caller rather than dropped.
 * @param details Allowlisted failure details, still untrusted.
 * @param key Detail key the failure is expected to carry.
 * @returns The reported version, or null when the failure carried no usable value for that key.
 */
function detailVersion(details: ApiErrorDetails, key: string): number | null {
  const value = details[key];
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0) {
    return null;
  }
  return value;
}

/**
 * Translates the one conflict code the selection route documents into its typed outcome.
 * @param error Failure the request reported.
 * @returns The typed stale outcome, or null for a failure that is not that conflict.
 */
function stale(error: ApiError): SelectionOutcome | null {
  if (error.status !== 409 || error.code !== "STALE_VERSION") {
    return null;
  }
  return {
    kind: "stale",
    expectedVersion: detailVersion(error.details, EXPECTED_VERSION_DETAIL),
    actualVersion: detailVersion(error.details, ACTUAL_VERSION_DETAIL),
    message: error.message,
  };
}

/**
 * Reads the journey's notebook: its selection, its version and one view per listed source.
 *
 * The read is a `GET`, so it is safe to repeat; the panel repeats it on an explicit reload and
 * after a committed revision, and never on its own while a draft is being edited.
 * @param journeyId Journey to read, from the caller's authorised scope.
 * @returns The stored notebook, the version a revision asserts and the sources it lists.
 * @throws ApiError With `NOT_FOUND` for a journey this session cannot see, `UNAUTHENTICATED` for an
 * expired session, `INVALID_DOCUMENT` for a stored row that no longer decodes, or `INTERNAL` for
 * an unreadable response.
 */
export async function readNotebook(journeyId: string): Promise<NotebookDocument> {
  const result = await request(notebookPath(journeyId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  // The envelope check proves the discriminant; the payload is the generated result document, so
  // this one assertion is the deliberate narrowing at the network boundary.
  return result as NotebookDocument;
}

/**
 * Prepares or reuses one immutable source pack for the activity the path names.
 *
 * The body states only the approved plan version and the objective from which the application
 * resolves the activity's rubric; the runtime decides readiness, coverage, the sources and whether
 * research was needed. Nothing here narrows that decision: the prepared pack is returned as sent.
 * @param options Journey and activity from the caller's scope, the pack request and the session
 * token the route requires in `X-CSRF-Token`.
 * @returns The prepared or reused pack, its assessed sources and the research run it spent.
 * @throws ApiError With `NOT_FOUND` for an activity or plan this session cannot see,
 * `UNAUTHENTICATED` for an expired session, `ACCESS_DENIED` for a rejected CSRF token,
 * `INVALID_DOCUMENT` for a request the route refuses, or `INTERNAL` for an unreadable response.
 */
export async function prepareSourcePack(options: {
  readonly journeyId: string;
  readonly activityId: string;
  readonly body: PackPrepareBody;
  readonly csrfToken: string;
}): Promise<PackPreparation> {
  const result = await request(preparePath(options.journeyId, options.activityId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated result document.
  return result as PackPreparation;
}

/**
 * Commits one versioned notebook selection revision at the version the caller last read.
 *
 * Selecting and excluding land in one commit, so no partial revision is observable, and a version
 * that moved on is the typed `stale` outcome with nothing written. The body is the complete
 * selection after the change: this module never sends a delta the server would have to merge.
 * @param options Journey whose selection is written, the complete revision body and the session
 * token the route requires in `X-CSRF-Token`.
 * @returns The committed revision, or the typed stale refusal when the notebook moved on.
 * @throws ApiError With `NOT_FOUND` for a source the journey cannot use, `UNAUTHENTICATED` for an
 * expired session, `ACCESS_DENIED` for a rejected CSRF token, `INVALID_DOCUMENT` for a revision
 * that changes nothing or contradicts itself, or `INTERNAL` for an unreadable response.
 */
export async function commitNotebookSelection(options: {
  readonly journeyId: string;
  readonly body: NotebookSelectionBody;
  readonly csrfToken: string;
}): Promise<SelectionOutcome> {
  let result: unknown;
  try {
    result = await request(selectionPath(options.journeyId), {
      method: "PUT",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": options.csrfToken,
      },
      body: JSON.stringify(options.body),
    });
  } catch (error) {
    const typed = error instanceof ApiError ? stale(error) : null;
    if (typed === null) {
      throw error;
    }
    return typed;
  }
  // The envelope check proves the discriminant; the payload is the generated result document.
  return { kind: "committed", result: result as NotebookSelectionResult };
}
