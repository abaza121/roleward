/**
 * Typed same-origin transport for one journey's private input routes (PRD US-02, US-03).
 *
 * Every path, payload member and error code comes from `generated.d.ts`, which `npm run gen:api`
 * writes from the committed `backend/openapi.json`: a route the server stops publishing, or a field
 * it renames, fails `npm run typecheck` here instead of reaching a page as `undefined`. The seven
 * calls below cover the contract's four input operations, and each derived shape is taken from its
 * generated operation type — the save body and the preview document directly, the rest from the
 * response the operation publishes — so this module restates no server rule.
 *
 * Four contracts hold for every call.
 *
 * **Same origin.** A request goes to the versioned path the contract publishes, with the `/api/v1`
 * prefix the path template already contains. The Vite dev proxy and the same-origin demo build both
 * serve that prefix, so no page builds a cross-origin URL and no request bypasses the session
 * cookie.
 *
 * **Session authority.** An unsafe call carries the session's `X-CSRF-Token` and, on a save, the
 * `Idempotency-Key` the route documents. Both are arguments on every call and are copied from the
 * caller's in-memory session view: this module reads no storage, no cookie and no URL, and it keeps
 * no module-level credential.
 *
 * **Enveloped responses.** A success is `{status: "complete", result}` and a failure is
 * `{status: "failed", result: OperationFailure}`. A documented failure becomes the shell's
 * `ApiError`, so a caller switches on the generated `ErrorCode` and on `retryable` rather than on
 * message text, and a body that is neither envelope becomes `INTERNAL` with a fixed message.
 *
 * **Nothing is retained.** The submitted text, the PDF bytes and the file object are arguments. They
 * are sent and forgotten; only the caller's component state holds a draft, which is why a refused
 * locator or document leaves everything the learner typed where it was.
 *
 * The PDF route publishes a binary body (`application/pdf`), which the shell's client has no raw-body
 * writer for, so `request` below repeats the client's envelope narrowing for these four routes. It
 * is deliberately the same check and the same `ApiError`, not a second error vocabulary.
 */
import { ApiError } from "./client";
import type { components, operations, paths } from "./generated";

/** One committed private input, exactly as the save route publishes it. */
export type SavedInput =
  operations["createJourneyInput"]["responses"][201]["content"]["application/json"]["result"];

/** One input's metadata as the list reports it: identity, kind, title, hash and version, no text. */
export type InputMetadata =
  operations["listJourneyInputs"]["responses"][200]["content"]["application/json"]["result"]["inputs"][number];

/** Payload of the input list, exactly as the route publishes it. */
type InputList =
  operations["listJourneyInputs"]["responses"][200]["content"]["application/json"]["result"];

/** One input read with its exact stored text, re-verified against the hash the snapshot recorded. */
export type StoredInput =
  operations["readJourneyInput"]["responses"][200]["content"]["application/json"]["result"];

/** The non-authoritative preview document: editable text, page locators and no identifier. */
export type SourcePreview =
  operations["previewJourneyInputPdf"]["responses"][200]["content"]["application/json"]["result"];

/** One save body, exactly as the save route publishes it. */
type InputSubmission =
  operations["createJourneyInput"]["requestBody"]["content"]["application/json"];

/** Preview provenance a confirmation echoes, exactly as the contract publishes it. */
type InputPreviewProvenance = components["schemas"]["PreviewProvenance"];

/** Path template parameter the generated document publishes for a journey segment. */
const JOURNEY_PARAM = "{journey_id}";

/** Path template parameter the generated document publishes for one input segment. */
const INPUT_PARAM = "{input_id}";

/** Media type the PDF preview route accepts; it refuses any other declared type. */
const PDF_MEDIA_TYPE = "application/pdf";

/** Path template of one journey's input collection. */
const INPUTS: Extract<keyof paths, `/api/v1/journeys/${string}`> =
  "/api/v1/journeys/{journey_id}/inputs";

/** Path template of one stored input. */
const INPUT: Extract<keyof paths, `/api/v1/journeys/${string}`> =
  "/api/v1/journeys/{journey_id}/inputs/{input_id}";

/** Path template of the PDF preview route. */
const PREVIEW: Extract<keyof paths, `/api/v1/journeys/${string}`> =
  "/api/v1/journeys/{journey_id}/inputs/pdf-preview";

/**
 * Documented source kind of one job advert (`job_text` in Engine Spec §3.2).
 *
 * The snapshot contract names the field but enumerates no values, so the value is the kind the
 * engine and its fixtures already use rather than a vocabulary invented here.
 */
const JOB_KIND = "job_text";

/** Documented source kind of the learner's own experience text (`candidate_text`). */
const EXPERIENCE_KIND = "candidate_text";

/** Display title of a job advert that was pasted in, recorded with the snapshot. */
const JOB_PASTE_TITLE = "Pasted job advert";

/** Display title of a job advert resolved from a locator, recorded with the snapshot. */
const JOB_URL_TITLE = "Job advert from a URL";

/** Display title of pasted experience, recorded with the snapshot. */
const EXPERIENCE_PASTE_TITLE = "Pasted experience";

/** Display title of experience confirmed from a PDF preview, recorded with the snapshot. */
const EXPERIENCE_PDF_TITLE = "Experience confirmed from a PDF preview";

/**
 * What a job advert applies to, as the snapshot records it.
 *
 * The intake controls do not ask for an applicability, and the record requires one, so this states
 * the one thing that is true of every job advert submitted from this journey page. It is not a
 * technology version and claims nothing about the advert's content.
 */
const JOB_APPLICABILITY = "the job this journey targets";

/** What a candidate text applies to, in the same sense as `JOB_APPLICABILITY`. */
const EXPERIENCE_APPLICABILITY = "the learner's own experience for this journey";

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
 * Sends one input request and returns the `result` of its success envelope.
 *
 * A failure envelope is turned into `ApiError` before the status is inspected, because the envelope
 * is the server's own authority on what went wrong: a 503 may be `SOURCE_UNAVAILABLE` and a 422 is
 * `INVALID_DOCUMENT` naming the refused field.
 * @param path Versioned path below `/api/v1`, built from a generated template.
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
 * Builds the versioned path of one journey's input routes.
 * @param template Path template from the generated document.
 * @param journeyId Server-issued journey identifier, encoded into the one path segment.
 * @returns The concrete path the request is sent to.
 */
function journeyPath(template: Extract<keyof paths, `/api/v1/journeys/${string}`>, journeyId: string): string {
  return template.replace(JOURNEY_PARAM, encodeURIComponent(journeyId));
}

/**
 * Builds the versioned path of one stored input.
 * @param journeyId Journey the input belongs to.
 * @param inputId Server-issued `source:<uuid7>` identifier, encoded into the one path segment.
 * @returns The concrete path the request is sent to.
 */
function inputPath(journeyId: string, inputId: string): string {
  return journeyPath(INPUT, journeyId).replace(INPUT_PARAM, encodeURIComponent(inputId));
}

/**
 * Builds the headers of one JSON save.
 * @param csrfToken Session token the unsafe route requires; never read from storage.
 * @param idempotencyKey Replay key the draft's content owns.
 * @returns Headers for one `POST` of a JSON body.
 */
function jsonWriteHeaders(csrfToken: string, idempotencyKey: string): Record<string, string> {
  return {
    Accept: "application/json",
    "Content-Type": "application/json",
    "X-CSRF-Token": csrfToken,
    "Idempotency-Key": idempotencyKey,
  };
}

/**
 * Saves one private text through the save route and returns its committed snapshot.
 *
 * A repeated call with the same key replays the first commit, and the same key with a different body
 * is the documented `IDEMPOTENCY_CONFLICT`; the caller owns which of the two it is asking for.
 * @param journeyId Journey the input belongs to, taken from the authenticated listing.
 * @param csrfToken Session token the unsafe route requires.
 * @param idempotencyKey Replay key the caller holds for this attempt.
 * @param submission The validated save body.
 * @returns The committed or replayed snapshot.
 * @throws ApiError With `UNAUTHENTICATED`, `ACCESS_DENIED`, `NOT_FOUND`,
 * `IDEMPOTENCY_CONFLICT`, `INVALID_DOCUMENT` or `POLICY_REJECTED`, or `INTERNAL` when the response
 * is unreadable. Nothing was stored for any of them.
 */
async function saveInput(
  journeyId: string,
  csrfToken: string,
  idempotencyKey: string,
  submission: InputSubmission,
): Promise<SavedInput> {
  const result = await request(journeyPath(INPUTS, journeyId), {
    method: "POST",
    headers: jsonWriteHeaders(csrfToken, idempotencyKey),
    body: JSON.stringify(submission),
  });
  // The envelope check proves the discriminant; the payload is the generated document, so the one
  // assertion is the deliberate narrowing at the network boundary, exactly as the shell client does.
  return result as SavedInput;
}

/**
 * Stores a pasted job advert for one journey.
 * @param options Journey, session token, replay key and the advert text as typed.
 * @returns The committed snapshot, whose title is shown as the saved result.
 * @throws ApiError As `saveInput`.
 */
export async function saveJobText(options: {
  journeyId: string;
  csrfToken: string;
  idempotencyKey: string;
  text: string;
}): Promise<SavedInput> {
  return saveInput(options.journeyId, options.csrfToken, options.idempotencyKey, {
    kind: JOB_KIND,
    title: JOB_PASTE_TITLE,
    applicability: JOB_APPLICABILITY,
    text: options.text,
  });
}

/**
 * Resolves a job advert locator through the server's bounded acquisition and stores its text.
 *
 * The locator has no grammar rule here: the acquisition port validates, canonicalises and refuses
 * it, and a refusal stores nothing, which is why the caller can offer the paste path unchanged.
 * @param options Journey, session token, replay key and the locator exactly as typed.
 * @returns The committed snapshot of the fetched text.
 * @throws ApiError With `NOT_FOUND` for a locator this build has no copy of, `POLICY_REJECTED` for
 * an unsupported or unsafe destination, `SOURCE_UNAVAILABLE` for a blocked page and
 * `INVALID_DOCUMENT` for an oversize one; also as `saveInput`.
 */
export async function saveJobUrl(options: {
  journeyId: string;
  csrfToken: string;
  idempotencyKey: string;
  url: string;
}): Promise<SavedInput> {
  return saveInput(options.journeyId, options.csrfToken, options.idempotencyKey, {
    kind: JOB_KIND,
    title: JOB_URL_TITLE,
    applicability: JOB_APPLICABILITY,
    url: options.url,
  });
}

/**
 * Stores the experience text the learner pasted in.
 * @param options Journey, session token, replay key and the experience text as typed.
 * @returns The committed snapshot.
 * @throws ApiError As `saveInput`.
 */
export async function saveCandidateText(options: {
  journeyId: string;
  csrfToken: string;
  idempotencyKey: string;
  text: string;
}): Promise<SavedInput> {
  return saveInput(options.journeyId, options.csrfToken, options.idempotencyKey, {
    kind: EXPERIENCE_KIND,
    title: EXPERIENCE_PASTE_TITLE,
    applicability: EXPERIENCE_APPLICABILITY,
    text: options.text,
  });
}

/**
 * Confirms one edited preview, saving its text and the provenance it came from.
 *
 * The provenance is echoed from the preview document the server returned, not from the editable
 * copy: the server hashes the confirmed text itself, so an edit is derived on the server and this
 * module cannot widen what is stored. The save carries a replay key because it is a commit.
 * @param options Journey, session token, replay key, the confirmed text and the preview it came from.
 * @returns The committed snapshot, which carries the preview lineage.
 * @throws ApiError As `saveInput`, plus every refusal the text rule can raise.
 */
export async function confirmCandidatePreview(options: {
  journeyId: string;
  csrfToken: string;
  idempotencyKey: string;
  text: string;
  preview: SourcePreview;
}): Promise<SavedInput> {
  const provenance: InputPreviewProvenance = {
    schema_version: 1,
    content_hash: options.preview.content_hash,
    page_count: options.preview.page_count,
    parser: options.preview.parser,
    pages: options.preview.pages,
  };
  return saveInput(options.journeyId, options.csrfToken, options.idempotencyKey, {
    kind: EXPERIENCE_KIND,
    title: EXPERIENCE_PDF_TITLE,
    applicability: EXPERIENCE_APPLICABILITY,
    text: options.text,
    preview: provenance,
  });
}

/**
 * Previews one private PDF for the journey and stores nothing.
 *
 * The bytes travel as the declared `application/pdf` body the route documents; the route and the
 * preview port apply the declared-type, signature, size, scan and parse gates in their order, and
 * an oversize body is refused before it is read whole.
 * @param options Journey, session token and the file the learner chose.
 * @returns The non-authoritative preview: text, page locators, parser and the hash to confirm.
 * @throws ApiError With `INVALID_DOCUMENT` for a document a gate refused, `POLICY_REJECTED` for a
 * rejected scan verdict or active content, `SOURCE_UNAVAILABLE` when the scan or parse could not
 * finish (`retryable` is set only for those two), `NOT_FOUND` for a journey the session cannot see,
 * `ACCESS_DENIED` for a rejected CSRF token, or `INTERNAL` for an unreadable response.
 */
export async function requestCandidatePdfPreview(options: {
  journeyId: string;
  csrfToken: string;
  file: File;
}): Promise<SourcePreview> {
  const result = await request(journeyPath(PREVIEW, options.journeyId), {
    method: "POST",
    headers: {
      Accept: "application/json",
      "Content-Type": PDF_MEDIA_TYPE,
      "X-CSRF-Token": options.csrfToken,
    },
    body: options.file,
  });
  return result as SourcePreview;
}

/**
 * Lists the inputs one journey holds, as metadata only.
 *
 * The route is the refresh path: it answers titles, kinds, hashes and versions and never the stored
 * text, so mounting a page cannot rebuild a preview or re-read private content.
 * @param journeyId Journey whose inputs are listed; a foreign or unknown one answers `NOT_FOUND`.
 * @returns One metadata entry per input, ordered by identifier; empty when the journey holds none.
 * @throws ApiError With `UNAUTHENTICATED` for an expired session, `NOT_FOUND` for a journey this
 * session cannot see, or `INTERNAL` for an unreadable response.
 */
export async function listJourneyInputs(journeyId: string): Promise<readonly InputMetadata[]> {
  const result = await request(journeyPath(INPUTS, journeyId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  return (result as InputList).inputs;
}

/**
 * Reads one input with its exact stored text, re-verified against the recorded hash.
 *
 * The text is read only when the learner asks for it: it is private content, and a list route that
 * carried it would put every saved document in one response.
 * @param options Journey the input belongs to and the identifier from the list.
 * @returns The input's metadata and its exact stored text.
 * @throws ApiError With `NOT_FOUND` for an identifier this session cannot see, which an unknown one
 * and another journey's one share, `UNAUTHENTICATED`, or `INTERNAL` for an unreadable response.
 */
export async function readJourneyInput(options: {
  journeyId: string;
  inputId: string;
}): Promise<StoredInput> {
  const result = await request(inputPath(options.journeyId, options.inputId), {
    method: "GET",
    headers: { Accept: "application/json" },
  });
  return result as StoredInput;
}
