import { useId } from "react";
import type { JSX } from "react";
import type { SourceUploadMode } from "./sourceUploadDraft";
import styles from "./SourceUpload.module.css";

/** Props of the private-source kind picker. */
export type SourceKindPickerProps = {
  /** The entry point currently on screen. */
  readonly mode: SourceUploadMode;
  /** True while a request is in flight, which disables every entry point. */
  readonly busy: boolean;
  /** Switches to the chosen implemented entry point. */
  readonly onMode: (mode: SourceUploadMode) => void;
};

/**
 * Renders the three private-source entry points the contract publishes.
 *
 * All three are native radios in one labelled fieldset, so a keyboard user reaches them with Tab
 * and changes them with the arrow keys. The PDF option sends the document as `application/pdf` and
 * its descriptive metadata in the route's published query string; nothing is uploaded until the
 * learner asks for a preview, and the preview route stores nothing either. The note states what each
 * entry point sends so the choice is made before a file leaves the browser.
 * @param props The current mode, the busy flag and the switch callback.
 * @returns The picker with the three labelled options.
 */
export function SourceKindPicker({ mode, busy, onMode }: SourceKindPickerProps): JSX.Element {
  const prefix = useId();
  const noteId = `${prefix}-note`;
  const urlId = `${prefix}-url`;
  const pdfId = `${prefix}-pdf`;
  const reasonId = `${prefix}-reason`;

  return (
    <>
      <fieldset aria-describedby={reasonId} className={styles.fieldset} disabled={busy}>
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
        <div className={styles.control}>
          <input
            checked={mode === "pdf"}
            id={pdfId}
            name={`${prefix}-kind`}
            onChange={() => onMode("pdf")}
            type="radio"
            value="pdf"
          />
          <label htmlFor={pdfId}>A PDF I upload</label>
        </div>
      </fieldset>
      <p className={styles.notice} id={reasonId}>
        A note is sent as text; a public page is resolved by the acquisition port; a PDF is sent as
        `application/pdf` with its title, locator and applicability in the preview query. No path
        stores anything before you confirm the parsed preview, and a scanned, encrypted or malformed
        PDF is refused with its typed code and the paste fallback.
      </p>
    </>
  );
}
