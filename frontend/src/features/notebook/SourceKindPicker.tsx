import { useId } from "react";
import type { JSX } from "react";
import type { SourceUploadMode } from "./sourceUploadDraft";
import styles from "./SourceUpload.module.css";

/** Props of the private-source kind picker. */
export type SourceKindPickerProps = {
  /** The entry point currently on screen. */
  readonly mode: SourceUploadMode;
  /** True while a request is in flight, which disables both entry points. */
  readonly busy: boolean;
  /** Switches to the chosen implemented entry point. */
  readonly onMode: (mode: SourceUploadMode) => void;
};

/**
 * Renders the three private-source entry points, two implemented and one honestly blocked.
 *
 * The pasted-note and public-page options are native radios in one labelled fieldset, so a
 * keyboard user reaches them with Tab and changes them with the arrow keys. The PDF control is an
 * announced unavailable action rather than a hidden feature: it stays focusable, names the recorded
 * contract defect that blocks it (F-CONTRACT-01), and sits beside an enabled paste fallback. The
 * PDF route is never called from here — the exported OpenAPI declares none of the metadata query
 * parameters it requires, so a typed client cannot build the request.
 * @param props The current mode, the busy flag and the switch callback.
 * @returns The picker and the disabled PDF control with its reason.
 */
export function SourceKindPicker({ mode, busy, onMode }: SourceKindPickerProps): JSX.Element {
  const prefix = useId();
  const noteId = `${prefix}-note`;
  const urlId = `${prefix}-url`;
  const pdfReasonId = `${prefix}-pdf-reason`;

  return (
    <>
      <fieldset className={styles.fieldset} disabled={busy}>
        <legend className={styles.legend}>Where does the source come from?</legend>
        <div className={styles.control}>
          <input
            checked={mode === "note"}
            id={noteId}
            name={`${prefix}-kind`}
            onChange={() => onMode("note")}
            type="radio"
            value="note"
          />
          <label htmlFor={noteId}>A note I paste</label>
        </div>
        <div className={styles.control}>
          <input
            checked={mode === "url"}
            id={urlId}
            name={`${prefix}-kind`}
            onChange={() => onMode("url")}
            type="radio"
            value="url"
          />
          <label htmlFor={urlId}>A public page address</label>
        </div>
      </fieldset>
      {/* The PDF route exists in the contract, but its required metadata query members do not. */}
      <div className={styles.blocked}>
        <h4 className={styles.subtitle}>PDF upload</h4>
        <button
          aria-describedby={pdfReasonId}
          aria-disabled="true"
          className={styles.button}
          type="button"
        >
          Upload a PDF
        </button>
        <p className={styles.notice} id={pdfReasonId}>
          PDF upload is unavailable: the exported OpenAPI does not declare the preview route&rsquo;s
          required metadata query parameters, so a typed client cannot call it without hand-writing
          names the contract does not publish (F-CONTRACT-01).
        </p>
        <button
          className={styles.button}
          disabled={busy}
          onClick={() => onMode("note")}
          type="button"
        >
          Paste a note instead
        </button>
      </div>
    </>
  );
}
