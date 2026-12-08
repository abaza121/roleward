import { useId } from "react";
import type { JSX } from "react";
import type { NotebookPreview } from "../../api/notebook";
import type { PreviewFreshness } from "./sourceUploadDraft";
import { freshnessNotice } from "./sourceUploadDraft";
import { describeMaterial } from "./sourceVocabulary";
import styles from "./SourceUpload.module.css";

/** Props of the editable private-source preview. */
export type SourcePreviewEditorProps = {
  /** The last preview the server returned. */
  readonly preview: NotebookPreview;
  /** The editable text seeded from that preview. */
  readonly text: string;
  /** Whether the editor still holds the previewed text. */
  readonly freshness: PreviewFreshness;
  /** True while a request is in flight, which disables the editor and both actions. */
  readonly busy: boolean;
  /** Records an edit without replacing the preview it came from. */
  readonly onText: (text: string) => void;
  /** Asks the server to preview the edited text as a second text preview. */
  readonly onPreviewEdit: () => void;
  /** Returns to the details form, keeping every typed value. */
  readonly onChangeDetails: () => void;
};

/**
 * Renders the preview the server returned, with the text the learner may still edit.
 *
 * The facts are the preview document's own values — never a second rendering of the request — so
 * the title, locator, publisher and applicability shown here are exactly what a confirmation will
 * state. The textarea is seeded with the previewed text; editing it does not change the stored
 * document, because an edit is a second preview. The confirmation that follows is therefore
 * disabled until the edit has been previewed again.
 * @param props The preview, the editor text, its freshness and the edit actions.
 * @returns The preview facts and the editable text.
 */
export function SourcePreviewEditor({
  preview,
  text,
  freshness,
  busy,
  onText,
  onPreviewEdit,
  onChangeDetails,
}: SourcePreviewEditorProps): JSX.Element {
  const prefix = useId();
  const textId = `${prefix}-preview-text`;
  const helpId = `${prefix}-preview-help`;
  const notice = freshnessNotice(freshness);
  const material = describeMaterial(preview.material);

  return (
    <div className={styles.preview}>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Material</dt>
          <dd className={styles.factValue}>
            <span className={styles.badge} data-state={preview.material}>
              {material.token}
            </span>{" "}
            {material.gloss}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Title</dt>
          <dd className={styles.factValue}>{preview.title}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Locator</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{preview.locator}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Publisher</dt>
          <dd className={styles.factValue}>
            {preview.publisher ?? "no publisher was published"}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Applies to</dt>
          <dd className={styles.factValue}>{preview.applicability}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Page count</dt>
          <dd className={styles.factValue}>
            {preview.material === "pdf" && preview.page_count !== null && preview.page_count !== undefined
              ? `${String(preview.page_count)} pages were parsed`
              : "the parser published no page count"}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Page locators</dt>
          <dd className={styles.factValue}>
            {preview.pages.length === 0
              ? "no page locators were published"
              : `${String(preview.pages.length)} page locators were published`}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Parser</dt>
          <dd className={styles.factValue}>{preview.parser ?? "no parser ran"}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Capture date</dt>
          <dd className={styles.factValue}>
            {preview.captured_at ?? "no capture date was published"}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Preview handle</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{preview.preview_id}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Content hash</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{preview.content_hash}</dd>
        </div>
      </dl>
      <div className={styles.field}>
        <label htmlFor={textId}>Text to store</label>
        <textarea
          aria-describedby={helpId}
          className={styles.textarea}
          disabled={busy}
          id={textId}
          onChange={(event) => onText(event.target.value)}
          rows={12}
          value={text}
        />
        <p className={styles.hint} id={helpId}>
          This is the text the server previewed. An edit does not change what would be stored:
          preview the edit and confirm the new preview handle, so the source is exactly the text on
          screen.
        </p>
      </div>
      {notice === null ? null : (
        <p className={styles.notice} role="status">
          {notice}
        </p>
      )}
      <div className={styles.actions}>
        <button
          className={styles.button}
          disabled={busy || freshness === "fresh"}
          onClick={onPreviewEdit}
          type="button"
        >
          Preview the edited text
        </button>
        <button
          className={styles.button}
          disabled={busy}
          onClick={onChangeDetails}
          type="button"
        >
          Change the details
        </button>
      </div>
    </div>
  );
}
