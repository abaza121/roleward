import { useId } from "react";
import type { JSX } from "react";
import type { SessionView } from "../../api/client";
import { PanelFailure } from "./PanelFailure";
import { SourceConfirmPanel } from "./SourceConfirmPanel";
import { SourceDetailsForm } from "./SourceDetailsForm";
import { SourceKindPicker } from "./SourceKindPicker";
import { SourcePreviewEditor } from "./SourcePreviewEditor";
import { SourceReceiptPanel } from "./SourceReceiptPanel";
import { useSourceUpload } from "./useSourceUpload";
import styles from "./SourceUpload.module.css";

/** Props of the private source upload flow. */
export type SourceUploadProps = {
  /** Journey the previews and the confirmation are scoped to, from the caller's authorised read. */
  readonly journeyId: string;
  /** The in-memory session view, or null when no session is presented. */
  readonly session: SessionView | null;
};

/**
 * The private source upload flow: compose, preview, edit, re-preview, confirm, then select.
 *
 * A preview stores nothing, so the first half of the flow only shows what the server would record;
 * the confirmation is a separate labelled action that names the title, locator, publisher,
 * applicability and journey-private scope being committed, and it can only name a preview whose
 * text is on screen. A refusal at any step keeps the learner's draft, the last preview and the
 * editor text exactly in place, and a committed source is described by its receipt — metadata,
 * hash, lineage and index only, never the stored text.
 *
 * The flow contributes one top-level heading and one heading per region so a page can nest it
 * under its own heading without skipping a level. Three entry points are offered: a pasted note,
 * a public page and an uploaded PDF. The PDF path sends the document as `application/pdf` with its
 * title, locator and applicability in the published preview query, shows the parsed pages, and
 * keeps the paste fallback for a scanned, encrypted, malformed or refused document, because the
 * runtime's typed refusal is the only authority on whether the text may be stored. Exclusion, the
 * only control the contract offers after a commit, goes through the versioned notebook selection
 * and never claims a deletion.
 * @param props Journey and the session view the host page holds.
 * @returns The flow, or the sentence announcing why no source can be added.
 */
export function SourceUpload(props: SourceUploadProps): JSX.Element {
  const model = useSourceUpload(props);
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const kindTitleId = `${prefix}-kind-title`;
  const detailsTitleId = `${prefix}-details-title`;
  const previewTitleId = `${prefix}-preview-title`;
  const confirmTitleId = `${prefix}-confirm-title`;
  const storedTitleId = `${prefix}-stored-title`;

  const header = (
    <div>
      <h2 className={styles.title} id={titleId}>
        Add a private source
      </h2>
      <p className={styles.lede}>
        Preview your own note or a public page, edit the preview, then confirm exactly the text on
        screen. A preview stores nothing; the confirmation commits one journey-private source, and
        the notebook selection is the only control this contract offers afterwards.
      </p>
    </div>
  );

  // Without a session there is no owner to scope a preview to, so the flow states why it is empty
  // rather than sending a request the server would refuse.
  if (props.session === null) {
    return (
      <section className={styles.panel} aria-labelledby={titleId}>
        {header}
        <p className={styles.notice} role="status">
          No session is presented, so this flow previews and stores no source. Sign in and open it
          again.
        </p>
      </section>
    );
  }

  const previewFailure = model.previewFailure;
  const retryPreview =
    previewFailure === null
      ? undefined
      : model.preview === null
        ? model.draft.mode === "url"
          ? model.previewUrl
          : model.draft.mode === "pdf"
            ? model.previewPdf
            : model.previewNote
        : model.previewEdit;
  // A refused page names a typed reason from the acquisition port, and a refused PDF names the
  // parser's or the media-type check's own code. Both switch to the text entry point and keep every
  // value the learner typed; neither substitutes a fabricated excerpt for the refused document.
  const urlRefused =
    previewFailure !== null && model.preview === null && model.draft.mode === "url";
  const pdfRefused =
    previewFailure !== null && model.preview === null && model.draft.mode === "pdf";

  return (
    <section className={styles.panel} aria-busy={model.busy} aria-labelledby={titleId}>
      {header}
      {model.pendingNotice === null ? null : (
        <p className={styles.notice} role="status">
          {model.pendingNotice}
        </p>
      )}

      {model.receipt === null ? (
        <>
          {model.preview === null ? (
            <>
              <section className={styles.region} aria-labelledby={kindTitleId}>
                <h3 className={styles.regionTitle} id={kindTitleId}>
                  Choose a source kind
                </h3>
                <SourceKindPicker
                  busy={model.busy}
                  mode={model.draft.mode}
                  onMode={model.setMode}
                />
              </section>

              <section className={styles.region} aria-labelledby={detailsTitleId}>
                <h3 className={styles.regionTitle} id={detailsTitleId}>
                  Source details
                </h3>
                <SourceDetailsForm
                  busy={model.busy}
                  draft={model.draft}
                  onPreviewNote={model.previewNote}
                  onPreviewPdf={model.previewPdf}
                  onPreviewUrl={model.previewUrl}
                  onUpdate={model.update}
                />
              </section>
            </>
          ) : null}

          <section className={styles.region} aria-labelledby={previewTitleId}>
            <h3 className={styles.regionTitle} id={previewTitleId}>
              Preview
            </h3>
            {/* A failure is announced beside the preview it did not replace, never instead of it. */}
            {previewFailure === null ? null : (
              <PanelFailure
                failure={previewFailure}
                onRetry={model.busy ? undefined : retryPreview}
                retryLabel={
                  model.preview === null
                    ? model.draft.mode === "url"
                      ? "Preview the page again"
                      : model.draft.mode === "pdf"
                        ? "Preview the PDF again"
                        : "Preview the note again"
                    : "Preview the edited text again"
                }
                title="The source could not be previewed"
              />
            )}
            {urlRefused ? (
              <button
                className={styles.button}
                disabled={model.busy}
                onClick={() => model.setMode("note")}
                type="button"
              >
                Paste a note instead
              </button>
            ) : null}
            {pdfRefused ? (
              <button
                className={styles.button}
                disabled={model.busy}
                onClick={() => model.setMode("note")}
                type="button"
              >
                Paste the text instead
              </button>
            ) : null}
            {model.preview === null ? (
              <p className={styles.notice}>
                No preview has been requested yet. Previewing normalises the material and returns
                its handle and hash without storing or indexing anything.
              </p>
            ) : (
              <SourcePreviewEditor
                busy={model.busy}
                freshness={model.freshness ?? "fresh"}
                onChangeDetails={model.changeDetails}
                onPreviewEdit={model.previewEdit}
                onText={model.setPreviewText}
                preview={model.preview}
                text={model.previewText}
              />
            )}
          </section>

          {model.preview === null ? null : (
            <section className={styles.region} aria-labelledby={confirmTitleId}>
              <h3 className={styles.regionTitle} id={confirmTitleId}>
                Confirm this source
              </h3>
              <SourceConfirmPanel
                busy={model.busy}
                failure={model.confirmFailure}
                freshness={model.freshness ?? "fresh"}
                onConfirm={model.confirm}
                preview={model.preview}
              />
            </section>
          )}
        </>
      ) : null}

      <section className={styles.region} aria-labelledby={storedTitleId}>
        <h3 className={styles.regionTitle} id={storedTitleId}>
          Stored source
        </h3>
        {model.receipt === null ? (
          <p className={styles.notice}>
            No source has been confirmed in this flow. Previewing stores nothing, and a confirmed
            source is described by its receipt rather than by a copy of its text.
          </p>
        ) : (
          <>
            <SourceReceiptPanel
              busy={model.busy}
              listedChoice={model.listedChoice}
              notebook={model.notebook}
              notebookRefreshing={model.notebookRefreshing}
              onChoose={model.chooseSource}
              onReason={model.setReason}
              onReload={model.reloadNotebook}
              onRetryRead={model.retryRead}
              reason={model.reason}
              receipt={model.receipt}
              selection={model.selection}
            />
            <button
              className={styles.button}
              disabled={model.busy}
              onClick={model.startOver}
              type="button"
            >
              Add another source
            </button>
          </>
        )}
      </section>
    </section>
  );
}
