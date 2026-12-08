/**
 * Typed same-origin transport for one journey's notebook and the source pack its activity reads.
 *
 * Six operations, all taken from `generated.d.ts`: the notebook read
 * (`GET /api/v1/journeys/{journey_id}/notebook`), the selection revision
 * (`PUT /api/v1/journeys/{journey_id}/notebook/selection`), pack preparation
 * (`POST /api/v1/journeys/{journey_id}/activities/{activity_id}/prepare`) and the three
 * private-source operations the upload flow owns — a pasted-note preview, a URL preview and one
 * confirmation. Every path, request member and result member is a generated type, so a field the
 * server renames fails `npm run typecheck` here instead of reaching a learner as `undefined`; this
 * module hand-writes no response shape, and the whole committed document is the operation's own
 * `result`.
 *
 * **Two resources, two authorities.** The notebook read publishes the selection and one
 * metadata-only view per listed snapshot. The pack and the research run are published *only* by
 * preparation: the read carries neither, so a caller must not present a prepared pack as part of
 * the stored notebook, and this module never mints a pack from a read.
 *
 * **Preview stores nothing; confirmation names only a handle.** The preview routes return the text
 * the learner edits, its hash and a process-local handle, and write no record. A confirmation
 * names the handle, echoes the previewed hash and carries one replay key, so the stored content is
 * always the content the learner reviewed. Three preview paths are published: a pasted note, a
 * public page, and an uploaded PDF whose descriptive metadata travels in the typed query string
 * (X.12 published all four query members) while the document bytes are the body. The PDF route's
 * metadata lives in the query, which the route documents as deliberately absent from the access
 * log, so a private locator and title are not recorded there.
 *
 * **Session authority.** An unsafe call carries the session's `X-CSRF-Token`. It is an argument on
 * every call and is copied from the caller's in-memory session view: this module reads no storage,
 * no cookie and no URL, and keeps no credential. The previews and the pack and selection writes
 * take no `Idempotency-Key`: previewing stores nothing, the pack route replays by reusing an
 * adequate pack, and the selection route asserts the version it replaces. Only the confirmation
 * takes one, from the caller, because that route documents a replay receipt. The journey and
 * activity identifiers come from the caller's authorised read, never from a form field.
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

/** The editable private-source preview every preview route publishes, with its handle and hash. */
export type NotebookPreview =
  operations["previewNotebookTextSource"]["responses"][200]["content"]["application/json"]["result"];

/** Query members the PDF preview route publishes; three are required and the publisher is optional. */
export type NotebookPdfPreviewQuery =
  operations["previewNotebookPdfSource"]["parameters"]["query"];

/** Which intake path produced one preview: pasted text, an extracted PDF or a fetched page. */
export type NotebookMaterial = components["schemas"]["NotebookMaterial"];

/** One committed private source, described by metadata, hash, lineage and its passage rebuild. */
export type NotebookSourceReceipt =
  operations["confirmNotebookSource"]["responses"][201]["content"]["application/json"]["result"];

/** Body of the pasted-note preview route, exactly as the contract publishes it. */
export type NotebookTextPreviewBody =
  operations["previewNotebookTextSource"]["requestBody"]["content"]["application/json"];

/** Body of the URL preview route, exactly as the contract publishes it. */
export type NotebookUrlPreviewBody =
  operations["previewNotebookUrlSource"]["requestBody"]["content"]["application/json"];

/** Body of the confirmation route: the preview handle and the echoed content hash only. */
export type NotebookSourceConfirmBody =
  operations["confirmNotebookSource"]["requestBody"]["content"]["application/json"];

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

/** Path template of the pasted-note preview route. */
const TEXT_PREVIEW_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/notebook/sources/preview/text`
> = "/api/v1/journeys/{journey_id}/notebook/sources/preview/text";

/** Path template of the URL preview route. */
const URL_PREVIEW_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/notebook/sources/preview/url`
> = "/api/v1/journeys/{journey_id}/notebook/sources/preview/url";

/** Path template of the PDF preview route. */
const PDF_PREVIEW_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/notebook/sources/preview/pdf`
> = "/api/v1/journeys/{journey_id}/notebook/sources/preview/pdf";

/** Path template of the confirmation route for one journey's private sources. */
const CONFIRM_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/notebook/sources`
> = "/api/v1/journeys/{journey_id}/notebook/sources";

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
 * Builds the versioned path of one journey's pasted-note preview.
 * @param journeyId Journey the preview is issued inside.
 * @returns The concrete path the request is sent to.
 */
function textPreviewPath(journeyId: string): string {
  return TEXT_PREVIEW_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one journey's URL preview.
 * @param journeyId Journey the preview is issued inside.
 * @returns The concrete path the request is sent to.
 */
function urlPreviewPath(journeyId: string): string {
  return URL_PREVIEW_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one journey's PDF preview, with its published metadata query.
 *
 * The four members are copied from the caller's typed query and encoded by `URLSearchParams`, so a
 * title with a space or an ampersand reaches the route exactly as it was typed. The optional
 * publisher is appended only when the caller has one: sending an empty value is not a value the
 * route documents.
 * @param journeyId Journey the preview is issued inside.
 * @param query Locator, title, applicability and the optional publisher.
 * @returns The concrete path and query the request is sent to.
 */
function pdfPreviewPath(journeyId: string, query: NotebookPdfPreviewQuery): string {
  const base = PDF_PREVIEW_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
  const parameters = new URLSearchParams();
  parameters.set("locator", query.locator);
  parameters.set("title", query.title);
  parameters.set("applicability", query.applicability);
  if (query.publisher !== undefined) {
    parameters.set("publisher", query.publisher);
  }
  return `${base}?${parameters.toString()}`;
}

/**
 * Builds the versioned path of one journey's private-source confirmation.
 * @param journeyId Journey the source is committed inside.
 * @returns The concrete path the request is sent to.
 */
function confirmPath(journeyId: string): string {
  return CONFIRM_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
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
 *
 * **Resume by default, research only on request.** The route reuses an adequate pack whatever its
 * status, so a caller that wants the same material back omits the member; only the caller's
 * explicit research action adds `research_again: true`, which makes the runtime skip reuse and
 * start a new run. The flag is never invented here: an absent or false argument leaves the body
 * exactly as the caller built it.
 * @param options Journey and activity from the caller's scope, the pack request, the caller's
 * explicit research request when it has one, and the session token the route requires in
 * `X-CSRF-Token`.
 * @returns The prepared or reused pack, its assessed sources and the research run it spent.
 * @throws ApiError With `NOT_FOUND` for an activity or plan this session cannot see,
 * `UNAUTHENTICATED` for an expired session, `ACCESS_DENIED` for a rejected CSRF token,
 * `INVALID_DOCUMENT` for a request the route refuses, or `INTERNAL` for an unreadable response.
 */
export async function prepareSourcePack(options: {
  readonly journeyId: string;
  readonly activityId: string;
  readonly body: PackPrepareBody;
  readonly researchAgain?: boolean;
  readonly csrfToken: string;
}): Promise<PackPreparation> {
  // Only an explicit `true` asks for research; omitting the member is the route's documented
  // resume, so a bootstrap prepare never spends research budget by accident.
  const body: PackPrepareBody =
    options.researchAgain === true ? { ...options.body, research_again: true } : options.body;
  const result = await request(preparePath(options.journeyId, options.activityId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(body),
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

/**
 * Previews one pasted or edited note without storing or indexing it.
 *
 * The preview is a write only in the transport sense: it mints a process-local handle and holds the
 * normalised text for one confirmation. The response carries the text the learner edits, its hash
 * and the metadata the snapshot will record, so a client confirms what it displays rather than a
 * second copy of the request.
 * @param options Journey the preview is issued inside, the note and its metadata, and the session
 * token the route requires in `X-CSRF-Token`.
 * @returns The editable preview with its handle, normalised text, hash and metadata.
 * @throws ApiError With `NOT_FOUND` for a journey this session cannot see, `UNAUTHENTICATED` for an
 * expired session, `ACCESS_DENIED` for a rejected CSRF token, `INVALID_DOCUMENT` for text or
 * metadata the contract refuses, `PAYLOAD_TOO_LARGE` for an over-long body, or `INTERNAL` for an
 * unreadable response.
 */
export async function previewNotebookTextSource(options: {
  readonly journeyId: string;
  readonly body: NotebookTextPreviewBody;
  readonly csrfToken: string;
}): Promise<NotebookPreview> {
  const result = await request(textPreviewPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated preview document.
  return result as NotebookPreview;
}

/**
 * Previews one uploaded PDF document, storing nothing.
 *
 * The bytes travel as `application/pdf` and the descriptive metadata in the published query
 * string, which the route documents as deliberately absent from the access log. The response is
 * the parsed, editable text with its page locators, parser identity and hash, so a scanned,
 * encrypted or malformed document is refused here with its typed code and nothing is stored; the
 * caller keeps its paste fallback. Nothing in this module decides whether a PDF is acceptable.
 * @param options Journey the preview is issued inside, the uploaded bytes, the published metadata
 * query and the session token the route requires in `X-CSRF-Token`.
 * @returns The editable preview of the extracted text, with its handle and hash.
 * @throws ApiError With `SOURCE_UNAVAILABLE` (503) for a document the PDF extraction port refused,
 * `NOT_FOUND` for a journey this session cannot see, `UNAUTHENTICATED` for an expired session,
 * `ACCESS_DENIED` for a rejected CSRF token, `PAYLOAD_TOO_LARGE` for an over-long body,
 * `UNSUPPORTED_MEDIA_TYPE` for a body that is not a PDF, `INVALID_DOCUMENT` for metadata or a document
 * the contract refuses, or `INTERNAL` for an unreadable response.
 */
export async function previewNotebookPdfSource(options: {
  readonly journeyId: string;
  readonly file: Blob;
  readonly query: NotebookPdfPreviewQuery;
  readonly csrfToken: string;
}): Promise<NotebookPreview> {
  const result = await request(pdfPreviewPath(options.journeyId, options.query), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/pdf",
      "X-CSRF-Token": options.csrfToken,
    },
    body: options.file,
  });
  // The envelope check proves the discriminant; the payload is the generated preview document.
  return result as NotebookPreview;
}

/**
 * Previews one public page through the fixture acquisition port, storing nothing.
 *
 * A locator the port refuses is returned as the shell's `ApiError` with the port's own typed code
 * and safe message; nothing has been stored either way, so the caller can offer a paste instead.
 * @param options Journey the preview is issued inside, the locator and its metadata, and the
 * session token the route requires in `X-CSRF-Token`.
 * @returns The editable preview of the resolved page, with its canonical locator and capture date.
 * @throws ApiError With `SOURCE_UNAVAILABLE` (503) for a locator the acquisition port refused,
 * `NOT_FOUND` for a journey this session cannot see, `UNAUTHENTICATED` for an expired session,
 * `ACCESS_DENIED` for a rejected CSRF token, `INVALID_DOCUMENT` for the text rule's refusal,
 * `PAYLOAD_TOO_LARGE` for an over-long body, or `INTERNAL` for an unreadable response.
 */
export async function previewNotebookUrlSource(options: {
  readonly journeyId: string;
  readonly body: NotebookUrlPreviewBody;
  readonly csrfToken: string;
}): Promise<NotebookPreview> {
  const result = await request(urlPreviewPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated preview document.
  return result as NotebookPreview;
}

/**
 * Confirms exactly one preview and commits it as a journey-private notebook source.
 *
 * The body carries no text, title or locator: the preview supplies content and provenance, so a
 * confirmation cannot change what the learner reviewed. The replay key is the caller's and is
 * reused for a retry of the same preview; a changed preview is a different logical request.
 * @param options Journey the source is committed inside, the preview handle and echoed hash, the
 * session token the route requires in `X-CSRF-Token`, and the replay key the route requires in
 * `Idempotency-Key`.
 * @returns The committed source's metadata, hash, lineage and the passage rebuild that ran.
 * @throws ApiError With `NOT_FOUND` for an unknown preview, `IDEMPOTENCY_CONFLICT` (409) when the
 * key already committed a different request, `INVALID_DOCUMENT` when the echoed hash does not
 * describe the preview, `UNAUTHENTICATED` for an expired session, `ACCESS_DENIED` for a rejected
 * CSRF token, or `INTERNAL` for an unreadable response.
 */
export async function confirmNotebookSource(options: {
  readonly journeyId: string;
  readonly body: NotebookSourceConfirmBody;
  readonly csrfToken: string;
  readonly idempotencyKey: string;
}): Promise<NotebookSourceReceipt> {
  const result = await request(confirmPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
      "Idempotency-Key": options.idempotencyKey,
    },
    body: JSON.stringify(options.body),
  });
  // The envelope check proves the discriminant; the payload is the generated receipt document.
  return result as NotebookSourceReceipt;
}
