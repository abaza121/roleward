import { useId, useState } from "react";
import type { JSX } from "react";
import styles from "./IntakeFields.module.css";

/**
 * Editable, non-authoritative preview of the text extracted from one candidate PDF.
 *
 * The component is the presentational half of the I1.09/I1.19 preview path: it receives the preview
 * document the service returned through typed fixture props and reports the text the learner
 * confirmed through one callback. It performs no request, reads nothing from storage and writes
 * nothing: a preview is not a saved source (ADR-004), and only the page that owns the request can
 * turn a confirmation into a snapshot. I1.26 replaces the fixture props with the generated client's
 * `SourcePreviewResult` and keeps this contract.
 *
 * Three rules hold the preview honest.
 *
 * **Explicit confirmation.** Showing the extracted text saves nothing. The text becomes a source
 * only when the learner activates the labelled `Save this text` button, which reports the text and
 * the preview provenance the server compares against its own hash. Nothing confirms on keystroke,
 * on focus change or on unmount.
 *
 * **Editing drops the page hint.** The page locators address the extracted text exactly. Once the
 * learner changes a character they no longer address it, so the hint says so and the server will
 * store the edited text without locators; this component reports the preview's own provenance
 * unchanged and lets the server derive `edited` from the hash, because a client cannot be trusted
 * to declare that a locator is still valid.
 *
 * **Text is text.** The extracted excerpt is rendered in a `textarea` value, never as markup, so a
 * PDF that carries HTML or a script tag shows those characters instead of executing them.
 */

/**
 * One page's slice of the preview text, in the offset convention I1.09 fixed for source spans.
 *
 * `start` is a zero-based code-point index that is included and `end` is the index after the page's
 * last character, so `text.slice(start, end)` is the page's own text. The backend reports exactly
 * this; the hint displays it one-based, because a reader counting characters starts at one.
 */
export type PreviewPageHint = {
  /** One-based page number in the document, as a reader shows it. */
  readonly pageNumber: number;
  /** Zero-based code-point offset of the page's first character. */
  readonly start: number;
  /** Zero-based code-point offset after the page's last character. */
  readonly end: number;
};

/**
 * The preview document the fixture service returns, matching the I1.19 preview result.
 *
 * The value is deliberately not a snapshot: it has no source identifier and nothing about it is
 * stored. `contentHash` is the SHA-256 of `text` in the server's ingest space, which is what a
 * confirmation echoes back so the server can tell an edited text from an unchanged one.
 */
export type PdfPreviewDocument = {
  /** Extracted text with line endings normalised once, exactly as the service will compare it. */
  readonly text: string;
  /** One locator per page that carried text, in page order; a page with no text has none. */
  readonly pages: readonly PreviewPageHint[];
  /** Pages the parser reported, including pages without extractable text. */
  readonly pageCount: number;
  /** Parser identity the preview reports, for example `pypdf 7.2.0`. */
  readonly parser: string;
  /** SHA-256 of `text`, the hash a confirmation is compared against. */
  readonly contentHash: string;
};

/**
 * What a confirmation reports: the text the learner left in place and the preview it came from.
 *
 * The provenance is echoed, not asserted. The server hashes `text` itself and stores the locators
 * only when they still reconstruct it, so this value cannot widen what is saved.
 */
export type PreviewConfirmation = {
  /** The confirmed text, edited or unchanged, exactly as the preview shows it. */
  readonly text: string;
  /** Preview hash the text was confirmed from. */
  readonly contentHash: string;
  /** Pages the preview reported. */
  readonly pageCount: number;
  /** Parser identity the preview reported. */
  readonly parser: string;
  /** Page locators the preview reported, in page order. */
  readonly pages: readonly PreviewPageHint[];
};

/** Props of the PDF preview. */
export type PdfPreviewProps = {
  /** Non-authoritative preview the service returned; nothing about it is saved until confirmed. */
  preview: PdfPreviewDocument;
  /** Reports the text the learner confirmed, with the preview provenance it came from. */
  onConfirm(confirmation: PreviewConfirmation): void;
  /** Discards this preview only; the chosen file and every other value stay as they are. */
  onCancel(): void;
};

/** Note shown with an unedited preview, telling the reader what the page hint is for. */
const UNEDITED_NOTE =
  "If you save the text unchanged, these page hints travel with it, so a later citation can name " +
  "the page it came from.";

/** Note shown once the text differs from the extraction, because the locators no longer apply. */
const EDITED_NOTE =
  "You have edited the text, so the page hints no longer apply and will not be saved with it.";

/**
 * Describes the pages and locators of an unedited preview.
 *
 * The count is the parser's own page count, so a partly scanned document is described honestly:
 * pages without text are counted but carry no locator. Offsets are displayed one-based while the
 * stored values stay zero-based, and the label says "characters" rather than "offsets" because that
 * is what the reader is looking at.
 * @param preview Preview document whose pages are being described.
 * @returns One sentence naming the page count, the page hints and the parser.
 */
function describePageHint(preview: PdfPreviewDocument): string {
  const pageWord = preview.pageCount === 1 ? "page" : "pages";
  const counted =
    preview.pages.length === preview.pageCount
      ? `The PDF has ${String(preview.pageCount)} ${pageWord}`
      : `The PDF has ${String(preview.pageCount)} ${pageWord}, and ${String(preview.pages.length)} ` +
        "carried extractable text";
  if (preview.pages.length === 0) {
    return `${counted}. This text has no page hints.`;
  }
  const hints = preview.pages
    .map(
      (page) =>
        `page ${String(page.pageNumber)} covers characters ${String(page.start + 1)}–${String(
          page.end,
        )}`,
    )
    .join("; ");
  return `${counted}: ${hints}. Extracted by ${preview.parser}.`;
}

/**
 * The editable preview of one candidate PDF, with an explicit confirmation.
 *
 * The region has an accessible name, its hint is tied to both the region and the text area, and the
 * confirmation and cancellation are ordinary buttons, so a keyboard reaches them without a pointer
 * and a screen reader announces "Preview of the extracted text, region" before the controls. The
 * confirmation is disabled while the text is empty and is described by the note and the empty-text
 * message, so a disabled button is never an unexplained dead end.
 * @param props Preview document, confirmation callback and cancellation callback.
 * @returns The named preview region with its text area and actions.
 */
export function PdfPreview({ preview, onConfirm, onCancel }: PdfPreviewProps): JSX.Element {
  // The edit buffer starts from the extraction. The parent keys this component by the preview's
  // content hash, so a different preview cannot inherit an earlier document's edits.
  const [text, setText] = useState(preview.text);

  const prefix = useId();
  const titleId = `${prefix}-title`;
  const hintId = `${prefix}-page-hint`;
  const textId = `${prefix}-text`;
  const saveNoteId = `${prefix}-save-note`;
  const emptyId = `${prefix}-empty`;

  const edited = text !== preview.text;
  const empty = text.trim() === "";

  /**
   * Reports the text the learner left in place, with the provenance it was previewed from.
   *
   * The preview's own hash is sent even after an edit: the server hashes the confirmed text itself,
   * and a mismatched hash is how it derives "edited", so a client-computed hash would be redundant
   * and could only disagree.
   */
  const confirm = (): void => {
    onConfirm({
      text,
      contentHash: preview.contentHash,
      pageCount: preview.pageCount,
      parser: preview.parser,
      pages: preview.pages,
    });
  };

  return (
    <section aria-describedby={hintId} aria-labelledby={titleId} className={styles.preview}>
      <h3 className={styles.previewTitle} id={titleId}>
        Preview of the extracted text
      </h3>
      <p className={edited ? styles.previewEdited : styles.hint} id={hintId}>
        {edited ? EDITED_NOTE : `${describePageHint(preview)} ${UNEDITED_NOTE}`}
      </p>

      <div className={styles.field}>
        <label className={styles.label} htmlFor={textId}>
          Extracted text (editable)
        </label>
        <textarea
          aria-describedby={hintId}
          className={styles.previewText}
          id={textId}
          onChange={(event) => {
            setText(event.target.value);
          }}
          rows={10}
          value={text}
        />
      </div>

      {empty ? (
        <p className={styles.error} id={emptyId}>
          Add the text you want to save. An empty text is refused, so nothing would be saved.
        </p>
      ) : null}

      <div className={styles.actions}>
        <button
          aria-describedby={empty ? `${saveNoteId} ${emptyId}` : saveNoteId}
          className={styles.button}
          disabled={empty}
          onClick={confirm}
          type="button"
        >
          Save this text
        </button>
        <button className={styles.secondaryButton} onClick={onCancel} type="button">
          Cancel preview
        </button>
      </div>
      <p className={styles.hint} id={saveNoteId}>
        Nothing is saved until you choose Save this text. Cancelling discards this preview only:
        your chosen file and your other text stay as they are.
      </p>
    </section>
  );
}
