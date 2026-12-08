/**
 * The learner's uncommitted private-source draft, and the request bodies one preview becomes.
 *
 * The draft holds exactly the values the learner typed: the source kind, a display title, a
 * private locator, a public address or a selected PDF document, what the material applies to, an
 * optional publisher and a pasted note. Nothing here decides whether a draft is acceptable — the
 * preview routes own the length, blank-value, file-type and content rules, and a refusal they send
 * is rendered as sent rather than pre-empted by a second copy of the rule here.
 *
 * Two derivations live here because both are about what the learner last saw rather than about the
 * transport. {@link previewFreshness} answers whether the text on screen is still the text the
 * last preview returned, and the body builders send the *preview's* metadata when an edit is
 * previewed again, so a second preview cannot quietly change the title, locator or applicability
 * the confirmation will state.
 */
import type {
  NotebookPdfPreviewQuery,
  NotebookPreview,
  NotebookSourceConfirmBody,
  NotebookTextPreviewBody,
  NotebookUrlPreviewBody,
} from "../../api/notebook";

/** The three implemented entry points; every preview route the contract publishes is reachable. */
export type SourceUploadMode = "note" | "url" | "pdf";

/**
 * Everything the learner has typed for one private source, before any preview is confirmed.
 *
 * `text` is the pasted note, `url` is the public address and `pdfFile` is the uploaded document;
 * all three are held even when another mode is chosen, so switching entry points while a refusal is
 * being read loses nothing the learner typed. `reason` is not part of this draft: a selection reason
 * belongs to the notebook revision, not to the previewed document.
 */
export type SourceUploadDraft = {
  /** Which implemented entry point is on screen. */
  readonly mode: SourceUploadMode;
  /** Display title the snapshot will record. */
  readonly title: string;
  /** Private paste or upload locator the document came from, used in `note` and `pdf` modes. */
  readonly locator: string;
  /** Public address the acquisition port resolves, used only in `url` mode. */
  readonly url: string;
  /** What the material applies to. */
  readonly applicability: string;
  /** Publisher or site name, or an empty string when the learner named none. */
  readonly publisher: string;
  /** The pasted note, exactly as typed. */
  readonly text: string;
  /** The PDF document the learner selected, or null before one is chosen. */
  readonly pdfFile: File | null;
};

/** The draft before the learner has typed anything; the note entry point is the default. */
export const EMPTY_SOURCE_UPLOAD_DRAFT: SourceUploadDraft = {
  mode: "note",
  title: "",
  locator: "",
  url: "",
  applicability: "",
  publisher: "",
  text: "",
  pdfFile: null,
};

/** Whether the preview text on screen still equals the text the server last returned. */
export type PreviewFreshness = "fresh" | "edited";

/**
 * Reads the publisher member one preview body should send.
 *
 * The contract's publisher is optional and, when present, must be non-blank; an empty text box
 * is therefore sent as `null` instead of as a value the route would refuse.
 * @param publisher Text exactly as the learner typed it, possibly only whitespace.
 * @returns The trimmed publisher, or null when the learner named none.
 */
function publisherField(publisher: string): string | null {
  const trimmed = publisher.trim();
  return trimmed === "" ? null : trimmed;
}

/**
 * Builds the body that previews the learner's pasted note.
 * @param draft The current draft, including the note text and its metadata.
 * @returns The typed pasted-note preview body.
 */
export function notePreviewBody(draft: SourceUploadDraft): NotebookTextPreviewBody {
  return {
    schema_version: 1,
    text: draft.text,
    title: draft.title,
    locator: draft.locator,
    applicability: draft.applicability,
    publisher: publisherField(draft.publisher),
  };
}

/**
 * Builds the body that previews the learner's public page.
 * @param draft The current draft, including the public address and its metadata.
 * @returns The typed URL preview body.
 */
export function urlPreviewBody(draft: SourceUploadDraft): NotebookUrlPreviewBody {
  return {
    schema_version: 1,
    url: draft.url,
    title: draft.title,
    applicability: draft.applicability,
    publisher: publisherField(draft.publisher),
  };
}

/**
 * Builds the published query one PDF preview is sent with.
 *
 * All four members are the route's own typed query. `locator`, `title` and `applicability` are
 * required by the contract, so they are sent exactly as typed and the route's refusal is announced
 * rather than pre-empted; the optional publisher is omitted when the learner named none, because an
 * empty value is not a value the route documents.
 * @param draft The current draft, including the upload locator and its metadata.
 * @returns The typed PDF preview query.
 */
export function pdfPreviewQuery(draft: SourceUploadDraft): NotebookPdfPreviewQuery {
  const publisher = publisherField(draft.publisher);
  return publisher === null
    ? { locator: draft.locator, title: draft.title, applicability: draft.applicability }
    : { locator: draft.locator, title: draft.title, applicability: draft.applicability, publisher };
}

/**
 * Builds the body that previews an edit of the document already previewed.
 *
 * An edit is a second text preview, never an edited confirmation. The metadata is taken from the
 * preview the learner saw, so the new handle describes the same title, locator, applicability and
 * publisher the confirmation will state; only the text changes.
 * @param preview The preview whose text the learner edited.
 * @param text The edited text exactly as it stands in the editor.
 * @returns The typed pasted-note preview body for the edit.
 */
export function editedPreviewBody(
  preview: NotebookPreview,
  text: string,
): NotebookTextPreviewBody {
  return {
    schema_version: 1,
    text,
    title: preview.title,
    locator: preview.locator,
    applicability: preview.applicability,
    publisher: preview.publisher ?? null,
  };
}

/**
 * Builds the body that confirms one preview.
 *
 * The body names only the process-local handle and echoes the previewed hash: the preview supplies
 * the content and provenance, so there is no field here that could change what was reviewed.
 * @param preview The preview the learner is confirming.
 * @returns The typed confirmation body.
 */
export function confirmationBody(preview: NotebookPreview): NotebookSourceConfirmBody {
  return {
    schema_version: 1,
    preview_id: preview.preview_id,
    content_hash: preview.content_hash,
  };
}

/**
 * Names the logical request one confirmation is.
 *
 * A retry of the same preview is the same request and presents the same replay key; a re-preview
 * returns a new handle and hash even for identical text, so a changed preview is a new request.
 * @param preview The preview a confirmation names.
 * @returns The signature the in-memory key ring is keyed by.
 */
export function confirmationSignature(preview: NotebookPreview): string {
  return `${preview.preview_id}:${preview.content_hash}`;
}

/**
 * Reports whether the edited text still equals the previewed text.
 * @param preview The preview on screen.
 * @param text The text currently in the editor.
 * @returns `fresh` when the editor holds the previewed text, otherwise `edited`.
 */
export function previewFreshness(preview: NotebookPreview, text: string): PreviewFreshness {
  return text === preview.text ? "fresh" : "edited";
}

/**
 * States what a confirmation is waiting for when the editor moved on from the preview.
 * @param freshness Whether the editor still holds the previewed text.
 * @returns The sentence the editor and the confirmation show, or null when the preview is fresh.
 */
export function freshnessNotice(freshness: PreviewFreshness): string | null {
  return freshness === "fresh"
    ? null
    : "The text was edited after the last preview. Preview the edit before confirming, so the " +
        "source that is stored is exactly the text on screen.";
}
