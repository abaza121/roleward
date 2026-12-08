import { useId } from "react";
import type { JSX } from "react";
import type { SourceUploadDraft } from "./sourceUploadDraft";
import styles from "./SourceUpload.module.css";

/** Props of the private-source details form. */
export type SourceDetailsFormProps = {
  /** The learner's typed source details. */
  readonly draft: SourceUploadDraft;
  /** True while a preview or confirmation is in flight, which disables the controls. */
  readonly busy: boolean;
  /** Replaces the typed details without touching the entry point. */
  readonly onUpdate: (patch: Partial<Omit<SourceUploadDraft, "mode">>) => void;
  /** Asks the server to preview the pasted note. */
  readonly onPreviewNote: () => void;
  /** Asks the server to preview the public page. */
  readonly onPreviewUrl: () => void;
  /** Asks the server to preview the selected PDF document. */
  readonly onPreviewPdf: () => void;
};

/** Label of the submit control one entry point shows. */
const SUBMIT_LABELS: Readonly<Record<SourceUploadDraft["mode"], string>> = {
  note: "Preview the note",
  url: "Preview the page",
  pdf: "Preview the PDF",
};

/**
 * Renders the labelled fields one private source is described with, and the preview action.
 *
 * No field is marked required and nothing is pre-validated here. The preview routes own the
 * blank-value, length, media-type and content rules, so a malformed pasted value, an over-long body
 * or a document the parser refuses reaches the server and its published code is announced instead
 * of being replaced by a client guess. The form submits with Enter as well as with the button, every
 * field is a native labelled control, and the file input carries the document to the PDF preview
 * only when the learner activates it.
 * @param props The draft, the busy flag, the field callback and the three preview actions.
 * @returns The details form for the entry point the draft names.
 */
export function SourceDetailsForm({
  draft,
  busy,
  onUpdate,
  onPreviewNote,
  onPreviewUrl,
  onPreviewPdf,
}: SourceDetailsFormProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const locatorId = `${prefix}-locator`;
  const urlId = `${prefix}-url`;
  const applicabilityId = `${prefix}-applicability`;
  const publisherId = `${prefix}-publisher`;
  const textId = `${prefix}-text`;
  const fileId = `${prefix}-pdf`;
  const noteHelpId = `${prefix}-note-help`;
  const fileHelpId = `${prefix}-pdf-help`;

  /**
   * Sends the preview action the current entry point names.
   * @returns Nothing; the hook renders the pending preview on the next pass.
   */
  const submit = (): void => {
    if (draft.mode === "note") {
      onPreviewNote();
      return;
    }
    if (draft.mode === "pdf") {
      onPreviewPdf();
      return;
    }
    onPreviewUrl();
  };

  const file = draft.pdfFile;

  return (
    <form
      className={styles.form}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <div className={styles.field}>
        <label htmlFor={titleId}>Title</label>
        <input
          autoComplete="off"
          className={styles.input}
          disabled={busy}
          id={titleId}
          onChange={(event) => onUpdate({ title: event.target.value })}
          type="text"
          value={draft.title}
        />
      </div>
      {draft.mode === "url" ? (
        <div className={styles.field}>
          <label htmlFor={urlId}>Page address</label>
          <input
            autoComplete="url"
            className={styles.input}
            disabled={busy}
            id={urlId}
            onChange={(event) => onUpdate({ url: event.target.value })}
            type="text"
            value={draft.url}
          />
          <p className={styles.hint}>
            The address is resolved by the acquisition port. A locator the port refuses is shown
            with its typed reason and stores nothing.
          </p>
        </div>
      ) : (
        <div className={styles.field}>
          <label htmlFor={locatorId}>Private locator</label>
          <input
            autoComplete="off"
            className={styles.input}
            disabled={busy}
            id={locatorId}
            onChange={(event) => onUpdate({ locator: event.target.value })}
            type="text"
            value={draft.locator}
          />
          <p className={styles.hint}>
            {draft.mode === "pdf"
              ? "Where the document came from, for example an upload handle or its file name. It travels in the preview query and is recorded with the source; it is never a public address."
              : "Where the note came from, for example note:reading. It is recorded with the source and is never a public address."}
          </p>
        </div>
      )}
      <div className={styles.field}>
        <label htmlFor={applicabilityId}>Applies to</label>
        <input
          autoComplete="off"
          className={styles.input}
          disabled={busy}
          id={applicabilityId}
          onChange={(event) => onUpdate({ applicability: event.target.value })}
          type="text"
          value={draft.applicability}
        />
      </div>
      <div className={styles.field}>
        <label htmlFor={publisherId}>Publisher (optional)</label>
        <input
          autoComplete="off"
          className={styles.input}
          disabled={busy}
          id={publisherId}
          onChange={(event) => onUpdate({ publisher: event.target.value })}
          type="text"
          value={draft.publisher}
        />
      </div>
      {draft.mode === "pdf" ? (
        <div className={styles.field}>
          <label htmlFor={fileId}>PDF document</label>
          <input
            accept="application/pdf"
            aria-describedby={fileHelpId}
            className={styles.input}
            disabled={busy}
            id={fileId}
            onChange={(event) => onUpdate({ pdfFile: event.target.files?.[0] ?? null })}
            type="file"
          />
          <p className={styles.hint} id={fileHelpId}>
            {file === null
              ? "No document is selected, so no preview can be requested."
              : `${file.name} is sent as application/pdf when you ask for the preview; nothing is sent before that.`}
          </p>
        </div>
      ) : null}
      {draft.mode === "note" ? (
        <div className={styles.field}>
          <label htmlFor={textId}>Note text</label>
          <textarea
            aria-describedby={noteHelpId}
            className={styles.textarea}
            disabled={busy}
            id={textId}
            onChange={(event) => onUpdate({ text: event.target.value })}
            rows={10}
            value={draft.text}
          />
          <p className={styles.hint} id={noteHelpId}>
            Previewing normalises this text without storing it. You can edit the preview before you
            confirm what is stored.
          </p>
        </div>
      ) : null}
      <button className={styles.button} disabled={busy} type="submit">
        {SUBMIT_LABELS[draft.mode]}
      </button>
    </form>
  );
}
