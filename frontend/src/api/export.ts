/**
 * Typed same-origin calls for one journey's portable export (I4.06; Engine Spec §12).
 *
 * Two operations, both taken from `generated.d.ts`:
 *
 * **Render.** `POST /api/v1/journeys/{journey_id}/export` renders one approved plan version as the
 * `obsidian.md` artefact and files it under its version. It is a write of derived state: the request
 * carries the session's `X-CSRF-Token` and a caller's `Idempotency-Key`, so a retried render returns
 * what the first attempt committed instead of rendering and filing a second artefact.
 *
 * **Download.** `GET /api/v1/journeys/{journey_id}/export?plan_version=` answers the note a render
 * filed, as UTF-8 Markdown with the server's own attachment filename. The body is the file itself
 * rather than a JSON envelope, because that is what an import into Obsidian consumes.
 *
 * **The render is the artefact.** Nothing here re-renders, recomputes or repairs the document: the
 * Markdown, the eight sections, the appendices, the metadata-only manifest, the master prompt, the
 * warnings and the content hash are returned exactly as the server published them, and the download
 * returns the bytes a render committed.
 *
 * **Untrusted payloads.** The render response is parsed as `unknown` and the shared failure envelope
 * is proved before the payload is read, exactly as `api/client.ts` does at its own boundary. The
 * members this client hands to a component are then proved one by one, because a document missing
 * one of them would otherwise reach a renderer as `undefined` and print a blank row. A payload that
 * fails the check is reported as `INTERNAL` with the client's fixed message, never as a foreign
 * value. The download proves its media type, its attachment filename and its bytes in the same
 * spirit: a declared non-UTF-8 charset, a missing filename, an invalid byte sequence or an empty
 * body is refused instead of being decoded into something that looks like a note.
 *
 * **Session authority.** The render echoes the CSRF token the caller holds in memory and presents
 * the replay key the caller minted; this module reads no storage, mints no key, remembers no
 * credential and stores neither the Markdown nor its filename.
 */
import { ApiError } from "./client";
import type { components, paths } from "./generated";

/** One named section of the note, from the contract's frozen order (IDD §7.1; Engine Spec §12). */
export type PlanSection = components["schemas"]["PlanSection"];

/** One rendered section: which of the eight it is, its Markdown and the planner's optional note. */
export type PlanSectionContent = components["schemas"]["PlanSectionContent"];

/** One of the three named appendices the note carries (IDD §7.1). */
export type PlanAppendix = components["schemas"]["PlanAppendix"];

/** One rendered appendix: which of the three it is and its Markdown. */
export type PlanAppendixContent = components["schemas"]["PlanAppendixContent"];

/** One source behind the note, described by metadata only and carrying no passage text (LKRES §8). */
export type SourceManifestEntry = components["schemas"]["SourceManifestEntry"];

/** One non-fatal warning a renderer raised, with its code and the message it published. */
export type ExportWarning = components["schemas"]["Warning"];

/** Appendix B's anonymised, copy-ready tutor prompt, with the identifiers it names. */
export type MasterPrompt = components["schemas"]["MasterPrompt"];

/** The export document the engine returns: Markdown, its parts, its manifest and its warnings. */
export type JourneyExport = components["schemas"]["JourneyExport"];

/** What one render committed: the document, the run that filed it and whether this call replayed. */
export type ExportRenderResult = components["schemas"]["ExportRenderResult"];

/** The eight sections in the order the contract fixes, used to test a payload and to label the page. */
export const PLAN_SECTIONS: readonly PlanSection[] = [
  "preparation_strategy",
  "weekly_roadmap",
  "portfolio_project",
  "certification_strategy",
  "essential_resources",
  "interview_preparation",
  "progress_tracking",
  "personalised_priorities",
];

/** The three appendices in the order the contract fixes (IDD §7.1). */
const PLAN_APPENDICES: readonly PlanAppendix[] = [
  "book_companion",
  "master_prompt",
  "sources_and_assumptions",
];

/** The two access states a manifest entry publishes. */
const ACCESS_STATES: readonly SourceManifestEntry["access_state"][] = ["available", "unavailable"];

/** The two reuse policies a manifest entry publishes. */
const REUSE_POLICIES: readonly SourceManifestEntry["reuse_policy"][] = [
  "permitted",
  "metadata_only",
];

/** The four review decisions a manifest entry publishes. */
const REVIEW_DECISIONS: readonly SourceManifestEntry["review"][] = [
  "accepted",
  "limited",
  "rejected",
  "pending_review",
];

/** Path template the generated document publishes for both export routes. */
const EXPORT_PATH: Extract<keyof paths, "/api/v1/journeys/{journey_id}/export"> =
  "/api/v1/journeys/{journey_id}/export";

/** Placeholder the rendered path replaces with the encoded journey identifier. */
const JOURNEY_PARAM = "{journey_id}";

/** Media type the download documents; the artefact is UTF-8 Markdown, never a binary blob. */
const EXPORT_MEDIA_TYPE = "text/markdown";

/** Charset the download documents, and the only one this client decodes the bytes with. */
const EXPORT_CHARSET = "utf-8";

/** Body template of one render, exactly as the generated document publishes it. */
type RenderRequestBody =
  paths["/api/v1/journeys/{journey_id}/export"]["post"]["requestBody"]["content"]["application/json"];

/** Arguments of one export render. */
export type ExportRenderOptions = {
  /** Journey identifier the caller already read from the account's own journey list. */
  readonly journeyId: string;
  /** Exact approved plan version to render, or null for the journey's active version. */
  readonly planVersion: number | null;
  /** The session's CSRF token, taken from the caller's in-memory session view. */
  readonly csrfToken: string;
  /** Replay key the caller minted for this request; the same request retried presents it again. */
  readonly idempotencyKey: string;
  /** Abort signal the render is cancelled with when the caller unmounts or changes arguments. */
  readonly signal?: AbortSignal;
};

/** Arguments of one download of the note a render filed. */
export type ExportDownloadOptions = {
  /** Journey identifier the render was made for. */
  readonly journeyId: string;
  /** Exact approved plan version whose note is read, or null for the journey's active one. */
  readonly planVersion: number | null;
  /** Abort signal the download is cancelled with when the caller unmounts. */
  readonly signal?: AbortSignal;
};

/** The note one download returns, with the server's own attachment filename. */
export type ExportDownload = {
  /** Attachment filename the server's `Content-Disposition` header carries, for example a `.md` name. */
  readonly filename: string;
  /** The complete note, decoded as UTF-8 from the response bytes. */
  readonly markdown: string;
};

/** One JSON object parsed from a response, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/** One parsed render response: the status a failure is reported with and the untrusted payload. */
type ParsedResponse = {
  /** HTTP status the response carried. */
  readonly status: number;
  /** `result` member of the success envelope, still untrusted until its members are proved. */
  readonly payload: unknown;
};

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
 * Reports whether a parsed document is a success envelope carrying a result.
 * @param document Parsed response body, still untrusted.
 * @returns True when `status` is `complete` and a `result` member is present.
 */
function isSuccessDocument(document: unknown): document is { status: "complete"; result: unknown } {
  return isRecord(document) && document.status === "complete" && Object.hasOwn(document, "result");
}

/**
 * Reports whether a member is a string with at least one character.
 * @param value Member of a parsed document.
 * @returns True when the value may be rendered as a non-empty label.
 */
function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

/**
 * Reports whether a member is a list of non-empty strings.
 * @param value Member of a parsed document.
 * @returns True when the value is an array whose every element is a non-empty string.
 */
function isIdentifierList(value: unknown): value is string[] {
  return Array.isArray(value) && value.every((entry: unknown) => isNonEmptyString(entry));
}

/**
 * Reports whether a member is a record version, the contract's closed positive-integer type.
 * @param value Member of a parsed document.
 * @returns True when the value is an integer of at least one.
 */
function isRecordVersion(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 1;
}

/**
 * Reports whether a member is one of the eight named sections.
 * @param value Member of a parsed document.
 * @returns True for a value of the contract's closed `PlanSection` set.
 */
function isPlanSection(value: unknown): value is PlanSection {
  return PLAN_SECTIONS.some((section) => section === value);
}

/**
 * Reports whether a member is one of the three named appendices.
 * @param value Member of a parsed document.
 * @returns True for a value of the contract's closed `PlanAppendix` set.
 */
function isPlanAppendix(value: unknown): value is PlanAppendix {
  return PLAN_APPENDICES.some((appendix) => appendix === value);
}

/**
 * Reports whether one member is a value of a closed contract set.
 * @param values Every value the contract publishes for that member.
 * @param value Member of a parsed document, still untrusted.
 * @returns True when the value is one of the closed set's members.
 */
function isOneOf<T>(values: readonly T[], value: unknown): value is T {
  return values.some((candidate) => candidate === value);
}

/**
 * Reports whether a member carries every field of one rendered section the page names.
 *
 * `narrative` is optional in the contract, so an absent or null value is accepted; a value of
 * another type is not, because the page would otherwise render a non-text value as a body.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as a section.
 */
function isPlanSectionContent(value: unknown): value is PlanSectionContent {
  if (!isRecord(value) || value.schema_version !== 1) {
    return false;
  }
  const narrative = value.narrative;
  return (
    isPlanSection(value.section) &&
    typeof value.markdown === "string" &&
    (narrative === undefined || narrative === null || typeof narrative === "string")
  );
}

/**
 * Reports whether a member carries every field of one rendered appendix.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be handed to a caller as an appendix.
 */
function isPlanAppendixContent(value: unknown): value is PlanAppendixContent {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isPlanAppendix(value.appendix) &&
    typeof value.markdown === "string"
  );
}

/**
 * Reports whether a member carries every field of the anonymised master prompt.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be handed to a caller as the prompt.
 */
function isMasterPrompt(value: unknown): value is MasterPrompt {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.text) &&
    isIdentifierList(value.objective_ids) &&
    isIdentifierList(value.source_snapshot_ids)
  );
}

/**
 * Reports whether a member carries every field of one source manifest entry the page renders.
 *
 * The entry is metadata only — identity, title, publisher, locator, version, fetch time, access
 * state, reuse policy, review decision and its identifier lists — and this check adds no field to
 * it, so a passage or answer text cannot become part of the artefact through this module.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be rendered as a manifest entry.
 */
function isSourceManifestEntry(value: unknown): value is SourceManifestEntry {
  // Every member the manifest panel prints is proved, and the identifier lists the panel does not
  // print are proved too, so the value handed on has the shape the generated type promises.
  if (!isRecord(value) || value.schema_version !== 1) {
    return false;
  }
  const publisher = value.publisher;
  return (
    isNonEmptyString(value.snapshot_id) &&
    isRecordVersion(value.version) &&
    isNonEmptyString(value.title) &&
    isNonEmptyString(value.locator) &&
    isNonEmptyString(value.fetched_at) &&
    isOneOf(ACCESS_STATES, value.access_state) &&
    isOneOf(REUSE_POLICIES, value.reuse_policy) &&
    isOneOf(REVIEW_DECISIONS, value.review) &&
    (publisher === undefined || publisher === null || isNonEmptyString(publisher)) &&
    isIdentifierList(value.pack_ids) &&
    isIdentifierList(value.objective_ids) &&
    isIdentifierList(value.unresolved_facets)
  );
}

/**
 * Reports whether a member carries a warning's code and message verbatim.
 * @param value Member of a parsed payload, still untrusted.
 * @returns True when the value may be listed as a warning.
 */
function isWarning(value: unknown): value is ExportWarning {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.code) &&
    isNonEmptyString(value.message)
  );
}

/**
 * Reports whether a parsed payload carries every member of the export document.
 *
 * `sections`, `appendices`, `source_manifest` and `warnings` may be empty lists, because the
 * contract publishes their lengths rather than this client's expectations: an export that dropped a
 * section, a source or a warning is reported by the page as it is, not repaired here.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when the value may be handed to a component as the export document.
 */
function isJourneyExport(value: unknown): value is JourneyExport {
  // The lists may be short or empty: the document reports what the renderer produced, and this
  // client repairs nothing, so only each element's own shape is proved.
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.plan_id) &&
    isRecordVersion(value.plan_version) &&
    isNonEmptyString(value.markdown) &&
    isNonEmptyString(value.content_hash) &&
    Array.isArray(value.sections) &&
    value.sections.every((section: unknown) => isPlanSectionContent(section)) &&
    Array.isArray(value.appendices) &&
    value.appendices.every((appendix: unknown) => isPlanAppendixContent(appendix)) &&
    Array.isArray(value.source_manifest) &&
    value.source_manifest.every((entry: unknown) => isSourceManifestEntry(entry)) &&
    Array.isArray(value.warnings) &&
    value.warnings.every((warning: unknown) => isWarning(warning)) &&
    isMasterPrompt(value.master_prompt)
  );
}

/**
 * Reports whether a parsed payload is the render result the envelope documents.
 * @param value Parsed payload of the success envelope, still untrusted.
 * @returns True when run, replay flag and export document are all readable.
 */
function isExportRenderResult(value: unknown): value is ExportRenderResult {
  return (
    isRecord(value) &&
    value.schema_version === 1 &&
    isNonEmptyString(value.run_id) &&
    typeof value.replayed === "boolean" &&
    isJourneyExport(value.export)
  );
}

/**
 * Reads the failure envelope of a non-ok response, or reports the response as unreadable.
 *
 * The body is read as JSON rather than as text, so a proxy's HTML error page never reaches a caller
 * as a message: a body that is not the envelope becomes `INTERNAL` with the client's fixed sentence.
 * @param response Non-ok response whose body still has to be read.
 * @returns The typed failure this client throws.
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
 * Sends the render request and returns the untrusted payload of its success envelope.
 *
 * A failure envelope becomes the shell's `ApiError` before the payload is read, so a caller switches
 * on the generated code and on `retryable` rather than on message text.
 * @param path Concrete versioned path of the render, below `/api/v1`.
 * @param body The render body: one optional plan version and nothing else.
 * @param init Per-request credentials, headers and the abort signal.
 * @returns The HTTP status and the still-untrusted payload of the success envelope.
 * @throws ApiError For a documented failure envelope, or for a body that is not one.
 */
async function requestRender(
  path: string,
  body: RenderRequestBody,
  init: { csrfToken: string; idempotencyKey: string; signal?: AbortSignal },
): Promise<ParsedResponse> {
  // The request carries the session's token and the caller's replay key; the body names only the
  // version the page chose to render, and never a record or an owner.
  const response = await fetch(path, {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": init.csrfToken,
      "Idempotency-Key": init.idempotencyKey,
    },
    body: JSON.stringify(body),
    signal: init.signal,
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
  return { status: response.status, payload: document.result };
}

/**
 * Builds the concrete path of one journey's export route, with no query string.
 *
 * The render posts to this path and states its plan version in the body; the query parameter
 * belongs to the download, so the two operations never share a URL by accident.
 * @param journeyId Journey the export belongs to.
 * @returns The same-origin path of the render and its base for the download.
 */
function journeyExportPath(journeyId: string): string {
  return EXPORT_PATH.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the concrete path of one journey's export download.
 *
 * The journey identifier is URL-encoded into its one segment, and the plan version is appended only
 * when the caller pins one: an absent parameter reads the journey's active approved version, and
 * sending an invented version would download a version the caller never saw render.
 * @param journeyId Journey the export belongs to.
 * @param planVersion Exact version to address, or null for the journey's active one.
 * @returns The same-origin path the request is sent to.
 */
function exportPath(journeyId: string, planVersion: number | null): string {
  const base = journeyExportPath(journeyId);
  return planVersion === null ? base : `${base}?plan_version=${String(planVersion)}`;
}

/**
 * Renders one approved plan version and returns the artefact the run committed.
 *
 * The request is the whole write: the caller's replay key travels in `Idempotency-Key`, so a retry
 * of the same request presents it again and the server answers with what it already filed. A
 * refused version, a stale document and an oversized note are typed refusals; none of them returns a
 * partial document, and this function returns whatever the server did answer rather than inventing a
 * substitute for a missing member.
 * @param options Journey, the version pin, the session's CSRF token and the caller's replay key.
 * @returns The committed export document with its run and replay flag.
 * @throws ApiError With `NOT_FOUND` (404) for a journey, version or record the scope cannot see,
 * `STALE_VERSION` or `IDEMPOTENCY_CONFLICT` (409) for a moved-on version or a reused key,
 * `PAYLOAD_TOO_LARGE` (413) for an export over its byte budget or a body over its cap,
 * `POLICY_REJECTED` (422) for a version that is not approved, `UNAUTHENTICATED` (401) without a
 * session, `ACCESS_DENIED` (403) for a rejected CSRF token, and `INTERNAL` for an unreadable answer.
 */
export async function renderJourneyExport(
  options: ExportRenderOptions,
): Promise<ExportRenderResult> {
  const parsed = await requestRender(
    journeyExportPath(options.journeyId),
    renderBody(options.planVersion),
    options,
  );
  if (!isExportRenderResult(parsed.payload)) {
    throw ApiError.unreadable(parsed.status);
  }
  return parsed.payload;
}

/**
 * Builds the render body for one plan version.
 *
 * `include_submitted_answers` is omitted rather than sent as `false`: the route publishes it as a
 * constant false and refuses any other value, so the request states only what the page chose.
 * @param planVersion Exact version to render, or null for the journey's active one.
 * @returns The request body, with no owner, journey, plan or replay member.
 */
function renderBody(planVersion: number | null): RenderRequestBody {
  return planVersion === null ? {} : { plan_version: planVersion };
}

/**
 * Splits a `Content-Type` header into its lower-cased type and its charset parameter.
 * @param header The header value, or null when the response carried none.
 * @returns The type and charset, or null when the header names no type.
 */
function mediaTypeOf(header: string | null): { type: string; charset: string | null } | null {
  // A response that names no media type tells a reader nothing about what the bytes are.
  if (header === null) {
    return null;
  }
  // The type is everything before the first `;`; the parameters follow it, one per segment.
  const [rawType, ...parameters] = header.split(";");
  const type = (rawType ?? "").trim().toLowerCase();
  if (type.length === 0) {
    return null;
  }
  // A charset is the only parameter this client acts on: a quoted value is unquoted and lower-cased
  // so `UTF-8` and `"utf-8"` are read as the same label rather than as a mismatch.
  let charset: string | null = null;
  for (const parameter of parameters) {
    const [name, value] = parameter.split("=");
    if ((name ?? "").trim().toLowerCase() === "charset") {
      charset = (value ?? "").trim().replace(/^"|"$/g, "").toLowerCase();
    }
  }
  return { type, charset };
}

/**
 * Reads the attachment filename a `Content-Disposition` header carries.
 *
 * The name is returned exactly as the server wrote it, never renamed or sanitised into another file
 * name: a header that names a path separator or a control character is refused, because handing
 * such a value to the browser would place the file outside the folder the reader chose.
 * @param header The header value, or null when the response carried none.
 * @returns The filename, or null when the header is not an attachment carrying a usable name.
 */
function attachmentFilename(header: string | null): string | null {
  // Without a disposition the server named no file, so there is no name this client may keep.
  if (header === null) {
    return null;
  }
  // Only an `attachment` disposition is a file the browser saves rather than a document it shows.
  const separator = header.indexOf(";");
  if (separator < 0 || header.slice(0, separator).trim().toLowerCase() !== "attachment") {
    return null;
  }
  // Both the quoted and the bare-token spelling of `filename` are read; `filename*` does not match,
  // so an encoded name is refused rather than guessed at.
  const match = /filename\s*=\s*(?:"([^"]*)"|([^;\s]*))/i.exec(header.slice(separator + 1));
  const filename = (match?.[1] ?? match?.[2] ?? "").trim();
  // A blank name, a path separator or a control character is refused: the browser would otherwise
  // save outside the folder the reader chose, and the page never renames a server's file.
  if (filename.length === 0 || /[/\\\p{Cc}]/u.test(filename)) {
    return null;
  }
  return filename;
}

/**
 * Decodes one ok download response into its note and attachment filename.
 *
 * The media type must be `text/markdown`, the charset must be absent or UTF-8, and the bytes are
 * decoded strictly: a sequence that is not valid UTF-8 is refused rather than decoded into text that
 * looks like a note. An empty body is refused for the same reason the route never answers an empty
 * file — a reader cannot tell it from a complete export.
 * @param response Ok response whose body is the artefact itself.
 * @returns The note decoded as UTF-8 and the filename the server named it with.
 * @throws ApiError With `INTERNAL` when the type, charset, name, bytes or length are unusable.
 */
async function downloadFrom(response: Response): Promise<ExportDownload> {
  // Steps: prove the declared type and charset, read the attachment name, then decode the bytes
  // strictly and refuse an empty body.
  // The response must declare the media type and charset the download contract publishes.
  const mediaType = mediaTypeOf(response.headers.get("Content-Type"));
  if (
    mediaType === null ||
    mediaType.type !== EXPORT_MEDIA_TYPE ||
    (mediaType.charset !== null && mediaType.charset !== EXPORT_CHARSET)
  ) {
    throw ApiError.unreadable(response.status);
  }
  // The name comes from the header the server wrote; without one there is nothing to save it as.
  const filename = attachmentFilename(response.headers.get("Content-Disposition"));
  if (filename === null) {
    throw ApiError.unreadable(response.status);
  }
  // Strict decoding: a byte sequence that is not UTF-8 is a refusal, never a repaired file.
  let markdown: string;
  try {
    const bytes = await response.arrayBuffer();
    markdown = new TextDecoder(EXPORT_CHARSET, { fatal: true }).decode(bytes);
  } catch {
    // A truncated body, an aborted read or a byte sequence that is not UTF-8 is not the note.
    throw ApiError.unreadable(response.status);
  }
  // An empty body cannot be told apart from a complete export, so it is refused like a missing one.
  if (markdown.length === 0) {
    throw ApiError.unreadable(response.status);
  }
  return { filename, markdown };
}

/**
 * Downloads the note a render filed for one plan version.
 *
 * The response is the artefact rather than an envelope, so the two cases are separated before the
 * body is read: a non-ok response is decoded as the failure envelope, and an ok one is decoded as the
 * note. The filename travels back with the text, so the caller saves the file under the server's own
 * name instead of one this client would have to invent.
 * @param options Journey, the version whose note is read and the abort signal.
 * @returns The note as UTF-8 Markdown and the attachment filename it was served with.
 * @throws ApiError With `NOT_FOUND` (404) when no note is filed for that version or the version is
 * not visible to the session — a download before any render is answered that way, never as an empty
 * file — `UNAUTHENTICATED` (401) without a session, `INVALID_DOCUMENT` (422) when the stored note no
 * longer decodes, and `INTERNAL` for an answer this client cannot read.
 */
export async function readJourneyExportDownload(
  options: ExportDownloadOptions,
): Promise<ExportDownload> {
  const response = await fetch(exportPath(options.journeyId, options.planVersion), {
    method: "GET",
    headers: { Accept: EXPORT_MEDIA_TYPE },
    signal: options.signal,
  });
  if (!response.ok) {
    throw await failureOf(response);
  }
  return downloadFrom(response);
}
