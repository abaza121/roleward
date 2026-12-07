/**
 * Typed same-origin transport for one journey's notebook, its private notes and the source pack its
 * activity reads.
 *
 * Nine operations, all taken from `generated.d.ts`: the notebook read
 * (`GET /api/v1/journeys/{journey_id}/notebook`), the selection revision
 * (`PUT /api/v1/journeys/{journey_id}/notebook/selection`), pack preparation
 * (`POST /api/v1/journeys/{journey_id}/activities/{activity_id}/prepare`), the three
 * private-source operations the upload flow owns — a pasted-note preview, a URL preview and one
 * confirmation — and the three private-note operations the notes panel owns: the listing
 * (`GET /api/v1/journeys/{journey_id}/notes`), a create (`POST …/notes`) and a versioned rewrite
 * (`PUT …/notes/{note_id}`). Every path, request member and result member is a generated type, so a
 * field the server renames fails `npm run typecheck` here instead of reaching a learner as
 * `undefined`; this module hand-writes no response shape, and the whole committed document is the
 * operation's own `result`.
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
 * **Conflicts are typed results, not exceptions.** The two conflicts the routes document are the
 * selection's and a note rewrite's: both are `STALE_VERSION`, returned as a member of
 * `SelectionOutcome` and of `NoteSaveOutcome` carrying both versions, so a panel can show the
 * version it asserted beside the version the server holds and keep the learner's draft. Every other
 * refusal stays the shell's `ApiError`, which the caller switches on by `code` and `retryable`
 * rather than by message text.
 *
 * **A note is private preparation text, never evidence.** The three note operations publish and
 * write the learner's own text with the version addressing it, and nothing here derives a skill, a
 * count or a judgement from a note: the listing is returned in the server's order, each entry's
 * `version` is the one a rewrite asserts, and this module mints no `note:<uuid7>` identifier — the
 * create body names none, so identity stays the server's. The listing is proved member by member
 * before a panel renders it, because a note's text is untrusted stored content.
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

/** The journey's private note listing `listJourneyNotes` publishes, newest first. */
export type NotebookNoteList =
  operations["listJourneyNotes"]["responses"][200]["content"]["application/json"]["result"];

/** One versioned private note, as the notes listing and both writes publish it. */
export type NotebookNoteVersion = NotebookNoteList["notes"][number];

/** Body of a note create and of a note rewrite, exactly as the contract publishes it. */
export type NotebookNoteBody =
  operations["createJourneyNote"]["requestBody"]["content"]["application/json"];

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

/**
 * What one note save reported: the stored note, or the one conflict the rewrite route types.
 *
 * A stale refusal keeps the learner's draft untouched, because nothing here rewrites or clears it:
 * the outcome is a value the panel renders beside the text the learner is still editing and the
 * version they read, so the panel can name both versions instead of retrying by itself.
 */
export type NoteSaveOutcome =
  | {
      /** The note was stored; the result carries its text, references and new version. */
      readonly kind: "saved";
      /** The stored note exactly as the route answered with it. */
      readonly note: NotebookNoteVersion;
    }
  | {
      /** The stored version moved on from the one this save asserted; nothing was written. */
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

/** Path template parameter the generated document publishes for a note segment. */
const NOTE_PARAM = "{note_id}";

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

/** Path template of one journey's private-note collection: the listing and the create. */
const NOTES_PATH: Extract<keyof paths, `/api/v1/journeys/${string}/notes`> =
  "/api/v1/journeys/{journey_id}/notes";

/** Path template of one stored private note: the versioned rewrite. */
const NOTE_PATH: Extract<
  keyof paths,
  `/api/v1/journeys/${string}/notes/${string}`
> = "/api/v1/journeys/{journey_id}/notes/{note_id}";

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
 * Builds the versioned path of one journey's private-note collection.
 * @param journeyId Journey whose notes are read or written.
 * @returns The concrete path the request is sent to.
 */
function notesPath(journeyId: string): string {
  return NOTES_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one stored private note.
 *
 * The note identifier is the server's, read from a listing entry; encoding it into its one segment
 * is the only thing this side does with it, so no identifier is ever assembled here.
 * @param journeyId Journey the note belongs to.
 * @param noteId `note:<uuid7>` identifier the listing published.
 * @returns The concrete path the request is sent to.
 */
function notePath(journeyId: string, noteId: string): string {
  return NOTE_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId)).replace(
    NOTE_PARAM,
    encodeURIComponent(noteId),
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
 * Translates the one conflict the note rewrite route documents into its typed outcome.
 * @param error Failure the request reported.
 * @returns The typed stale outcome, or null for a failure that is not that conflict.
 */
function staleNoteSave(error: ApiError): NoteSaveOutcome | null {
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

/**
 * Reports whether a parsed member is a non-empty identifier.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one identifier.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether a parsed member is a record version, the contract's positive-integer type.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value is an integer of at least one.
 */
function isRecordVersion(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1;
}

/**
 * Reads one optional reference a note carries: a published identifier, an explicit null, or absent.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True for `null`, `undefined` or a non-empty string.
 */
function isOptionalReference(value: unknown): value is string | null | undefined {
  return value === null || value === undefined || isNonEmptyString(value);
}

/**
 * Reports whether a parsed member carries every field of one versioned private note.
 *
 * The note's text is required and may be any string, including the whitespace the learner typed: a
 * note is stored exactly as written, and a blank one is refused by the write route rather than
 * silently dropped here. The optional references are proved as an identifier or an explicit null, so
 * a malformed one is a refusal rather than an empty label.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as one private note with its version.
 */
function isNoteVersion(value: unknown): value is NotebookNoteVersion {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.id) &&
    typeof value.text === "string" &&
    isRecordVersion(value.version) &&
    isOptionalReference(value.source_id) &&
    isOptionalReference(value.objective_id)
  );
}

/**
 * Reports whether a parsed payload is the journey's private note listing.
 * @param value Payload of the success envelope, still untrusted.
 * @returns True when the listing's document version proves and every entry is one note version.
 */
function isNoteList(value: unknown): value is NotebookNoteList {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isRecordVersion(value.document_version) &&
    Array.isArray(value.notes) &&
    value.notes.every((entry: unknown) => isNoteVersion(entry))
  );
}

/**
 * Reads the journey's private notes, newest first, in the order the server published them.
 *
 * The listing is one journey's own preparation text: it carries no skill, count or judgement, and
 * this module neither sorts nor folds it, because the store's commit instant is the order the
 * contract states and the client cannot re-derive it. A note the journey lost is simply absent.
 * @param journeyId Journey to read, from the caller's authorised scope.
 * @returns The versioned listing, each entry proved member by member before it reaches a panel.
 * @throws ApiError With `NOT_FOUND` for a journey this session cannot see, `UNAUTHENTICATED` for an
 * expired session, `INVALID_DOCUMENT` (422) for a stored note row that no longer decodes, or
 * `INTERNAL` for an unreadable response.
 */
export async function listJourneyNotes(journeyId: string): Promise<NotebookNoteList> {
  const result = await request(notesPath(journeyId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  // The payload is untrusted JSON, so the listing and every note in it are proved here.
  if (!isNoteList(result)) {
    throw ApiError.unreadable(200);
  }
  return result;
}

/**
 * Creates one private note and returns it with the version the commit produced.
 *
 * A create names no identifier and no version: the runtime mints the `note:<uuid7>` value and the
 * stored note starts at version 1, so neither is something this side may choose. The body carries
 * exactly the learner's text and, when the caller has them, the source and objective the note is
 * written against; nothing here trims, shortens or summarises the text.
 * @param options Journey the note is written inside, the create body, and the session token the
 * route requires in `X-CSRF-Token`.
 * @returns The created note, with the identifier the runtime minted and version 1.
 * @throws ApiError With `NOT_FOUND` for a journey this session cannot see, `UNAUTHENTICATED` for an
 * expired session, `ACCESS_DENIED` for a rejected CSRF token, `INVALID_DOCUMENT` for a blank or
 * over-long note, `UNKNOWN_REFERENCE` for a source or objective this journey does not hold,
 * `PAYLOAD_TOO_LARGE` (413) for an over-sized request, or `INTERNAL` for an unreadable response.
 */
export async function createJourneyNote(options: {
  readonly journeyId: string;
  readonly body: NotebookNoteBody;
  readonly csrfToken: string;
}): Promise<NotebookNoteVersion> {
  const result = await request(notesPath(options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": options.csrfToken,
    },
    body: JSON.stringify(options.body),
  });
  // The payload is untrusted JSON, so the one note document is proved before it is returned.
  if (!isNoteVersion(result)) {
    throw ApiError.unreadable(201);
  }
  return result;
}

/**
 * Rewrites one private note at the version the learner read, or reports the stale version.
 *
 * The identifier is the one a listing published and the version is the one the learner's copy
 * carried, so a concurrent rewrite is the typed `stale` outcome naming both versions rather than an
 * opaque refusal: nothing was written, and the outcome exists so a panel can keep the draft. The
 * body repeats the complete note — its text and its references — because the route replaces what it
 * stores rather than merging a delta.
 * @param options Journey and note the rewrite addresses, the rewrite body, and the session token the
 * route requires in `X-CSRF-Token`.
 * @returns The stored note with its new version, or the typed stale refusal.
 * @throws ApiError With `NOT_FOUND` for another journey's note or an unknown one, `UNAUTHENTICATED`
 * for an expired session, `ACCESS_DENIED` for a rejected CSRF token, `INVALID_DOCUMENT` for a blank
 * or over-long note, `UNKNOWN_REFERENCE` for a reference this journey does not hold,
 * `PAYLOAD_TOO_LARGE` (413) for an over-sized request, or `INTERNAL` for an unreadable response.
 */
export async function updateJourneyNote(options: {
  readonly journeyId: string;
  readonly noteId: string;
  readonly body: NotebookNoteBody;
  readonly csrfToken: string;
}): Promise<NoteSaveOutcome> {
  let result: unknown;
  try {
    result = await request(notePath(options.journeyId, options.noteId), {
      method: "PUT",
      headers: {
        Accept: "application/json",
        "Content-Type": "application/json",
        "X-CSRF-Token": options.csrfToken,
      },
      body: JSON.stringify(options.body),
    });
  } catch (error) {
    const typed = error instanceof ApiError ? staleNoteSave(error) : null;
    if (typed === null) {
      throw error;
    }
    return typed;
  }
  // The payload is untrusted JSON, so the stored note is proved before it is returned.
  if (!isNoteVersion(result)) {
    throw ApiError.unreadable(200);
  }
  return { kind: "saved", note: result };
}
