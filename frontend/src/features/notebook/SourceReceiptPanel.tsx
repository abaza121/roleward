import { useId } from "react";
import type { JSX } from "react";
import type { NotebookSourceReceipt } from "../../api/notebook";
import { LoadingState } from "../../components/LoadingState";
import { revisionSentence } from "./notebookSelection";
import type { SelectionChoice } from "./notebookSelection";
import { PanelFailure } from "./PanelFailure";
import { describeVisibility } from "./sourceVocabulary";
import type { NotebookReadState } from "./useNotebookSources";
import type { SourceSelectionState } from "./useSourceUpload";
import styles from "./SourceUpload.module.css";

/** Props of the committed private-source receipt and the selection control that follows it. */
export type SourceReceiptPanelProps = {
  /** The committed source the server described: metadata, hash, lineage and index only. */
  readonly receipt: NotebookSourceReceipt;
  /** The shared notebook read that lists, or does not yet list, the committed source. */
  readonly notebook: NotebookReadState;
  /** The stored choice for the committed source, or null when the read does not list it. */
  readonly listedChoice: SelectionChoice | null;
  /** The learner's own reason for the selection revision. */
  readonly reason: string;
  /** The state of the last selection revision this flow sent. */
  readonly selection: SourceSelectionState;
  /** True while a request this flow sent is in flight. */
  readonly busy: boolean;
  /** True while the shared notebook read is re-reading a committed change. */
  readonly notebookRefreshing: boolean;
  /** Records the learner's own reason for the selection revision. */
  readonly onReason: (reason: string) => void;
  /** Sends a revision that includes or excludes the committed source. */
  readonly onChoose: (choice: SelectionChoice) => void;
  /** Re-reads the notebook after a stale revision, keeping the learner's reason. */
  readonly onReload: () => void;
  /** Re-reads the notebook after a failed read. */
  readonly onRetryRead: () => void;
};

/**
 * Renders the committed source from its receipt and the one control this contract offers after it.
 *
 * The receipt carries no text, so nothing here can show the stored material: the title, locator,
 * hash, byte count, lineage and passage rebuild are the server's whole description. The selection
 * block then states the limitation the contract imposes — there is no delete route — and offers
 * inclusion and exclusion through the versioned notebook selection, which is the only operation
 * that changes which sources the notebook lists. A refusal keeps the receipt and the reason, and a
 * stale version keeps both until the learner explicitly re-reads the notebook.
 * @param props The receipt, the shared read, the learner's reason and the selection actions.
 * @returns The receipt facts and the include/exclude revision controls.
 */
export function SourceReceiptPanel({
  receipt,
  notebook,
  listedChoice,
  reason,
  selection,
  busy,
  notebookRefreshing,
  onReason,
  onChoose,
  onReload,
  onRetryRead,
}: SourceReceiptPanelProps): JSX.Element {
  const prefix = useId();
  const reasonId = `${prefix}-reason`;
  const visibility = describeVisibility(receipt.visibility);
  const stale = selection.kind === "stale" ? selection : null;
  // A stored choice is not a revision: the control that would re-commit it is disabled, as is
  // everything while the read is re-reading the version a previous revision produced.
  const controlsDisabled =
    busy || notebookRefreshing || reason.trim() === "" || stale !== null;
  const failure = selection.kind === "failed" ? selection.failure : null;

  return (
    <div className={styles.region}>
      <p className={styles.notice} role="status">
        The preview was confirmed and the source is stored as a journey-private snapshot. The
        receipt below is the server's description of what it committed.
      </p>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Title</dt>
          <dd className={styles.factValue}>{receipt.title}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Locator</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{receipt.locator}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Applies to</dt>
          <dd className={styles.factValue}>{receipt.applicability}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Snapshot kind</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{receipt.kind}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Scope</dt>
          <dd className={styles.factValue}>
            <span className={styles.badge} data-state={receipt.visibility}>
              {visibility.token}
            </span>{" "}
            {visibility.gloss}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Source</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>
            {receipt.source_id} at version {String(receipt.version)}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Content hash</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{receipt.content_hash}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Stored size</dt>
          <dd className={styles.factValue}>
            {String(receipt.byte_count)} UTF-8 bytes
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Committed</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{receipt.created_at}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Preview handle</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{receipt.preview_id}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Replayed</dt>
          <dd className={styles.factValue}>
            {receipt.replayed
              ? "yes — the server returned an earlier attempt's receipt"
              : "no — this receipt is the first commit"}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Lineage</dt>
          <dd className={styles.factValue}>
            {receipt.lineage.edited
              ? "the confirmed text was edited before it was previewed"
              : "the confirmed text was not edited after its preview"}{" "}
            ·{" "}
            {receipt.lineage.page_locators_retained
              ? "page locators were retained"
              : "no page locators were retained"}{" "}
            · preview hash{" "}
            <span className={styles.mono}>{receipt.lineage.preview_content_hash}</span>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Passage index</dt>
          <dd className={styles.factValue}>
            {String(receipt.index.source_count)} sources · {String(receipt.index.written)}{" "}
            written · {String(receipt.index.updated)} updated ·{" "}
            {String(receipt.index.unchanged)} unchanged ·{" "}
            {String(receipt.index.removed)} removed · current:{" "}
            {receipt.index.current ? "yes" : "no"}
          </dd>
        </div>
      </dl>
      <p className={styles.notice}>
        The receipt describes metadata, hash, lineage and the passage rebuild. It carries no stored
        text, and the notebook panel lists the source without its text.
      </p>

      <h4 className={styles.subtitle}>Notebook selection</h4>
      {notebook.kind === "loading" ? <LoadingState label="Loading the notebook selection" /> : null}
      {notebook.kind === "failed" ? (
        <PanelFailure
          failure={notebook.failure}
          onRetry={onRetryRead}
          retryLabel="Read the notebook again"
          title="The notebook could not be read"
        />
      ) : null}
      {notebook.kind === "ready" ? (
        <>
          <p className={styles.statusLine}>
            This revision asserts notebook version {String(notebook.document.version)}.{" "}
            {listedChoice === null
              ? "The read does not list this source yet, so the revision names it from the receipt's identifier."
              : `The notebook currently records this source as ${listedChoice}.`}
          </p>
          <div className={styles.field}>
            <label htmlFor={reasonId}>Why are you changing the selection?</label>
            <textarea
              className={styles.textarea}
              disabled={busy || stale !== null}
              id={reasonId}
              onChange={(event) => onReason(event.target.value)}
              rows={3}
              value={reason}
            />
            <p className={styles.hint}>
              The route requires your own reason; it is stored with the revision. An exclude is a
              selection change, not a deletion.
            </p>
          </div>
          <div className={styles.actions}>
            <button
              className={styles.button}
              disabled={controlsDisabled || listedChoice === "selected"}
              onClick={() => onChoose("selected")}
              type="button"
            >
              Include this source in the notebook
            </button>
            <button
              className={styles.button}
              disabled={controlsDisabled || listedChoice === "excluded"}
              onClick={() => onChoose("excluded")}
              type="button"
            >
              Exclude this source from the notebook
            </button>
          </div>
          <p className={styles.notice}>
            This contract has no delete route for a committed source. Excluding it is the only
            control here: the stored snapshot and its passages remain, and this flow never reports
            a deletion it did not perform.
          </p>
          {notebookRefreshing ? (
            <p className={styles.notice} role="status">
              Re-reading the notebook after the committed revision.
            </p>
          ) : null}
          {selection.kind === "committed" ? (
            <p className={styles.statusLine} role="status">
              {revisionSentence(
                selection.result.revision.previous_version ?? null,
                selection.result.revision.notebook_version,
              )}{" "}
              The notebook now selects{" "}
              {String(selection.result.notebook.selected_snapshot_ids.length)} and excludes{" "}
              {String(selection.result.notebook.excluded_snapshot_ids.length)} snapshots.
            </p>
          ) : null}
          {stale === null ? null : (
            <div className={styles.stale} role="alert">
              <p className={styles.statusLine}>
                The notebook moved on from the version this selection asserted. Your reason and this
                receipt are kept.
              </p>
              <p className={styles.statusLine}>
                This selection asserted notebook version{" "}
                {stale.expectedVersion === null ? "not reported" : String(stale.expectedVersion)}.
                The server holds notebook version{" "}
                {stale.actualVersion === null ? "not reported" : String(stale.actualVersion)}.
              </p>
              <p className={styles.statusLine}>{stale.message}</p>
              <button className={styles.button} onClick={onReload} type="button">
                Reload the notebook
              </button>
            </div>
          )}
          {failure === null ? null : (
            <PanelFailure
              failure={failure}
              title="The notebook selection could not be committed"
            />
          )}
        </>
      ) : null}
    </div>
  );
}
