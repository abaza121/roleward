import type { JSX } from "react";
import type { NotebookPreview } from "../../api/notebook";
import { describeVisibility } from "./sourceVocabulary";
import type { PreviewFreshness } from "./sourceUploadDraft";
import { freshnessNotice } from "./sourceUploadDraft";
import { PanelFailure } from "./PanelFailure";
import type { FailureInfo } from "./useNotebookSources";
import styles from "./SourceUpload.module.css";

/** Props of the explicit confirmation block. */
export type SourceConfirmPanelProps = {
  /** The preview the learner is confirming. */
  readonly preview: NotebookPreview;
  /** Whether the editor still holds the previewed text. */
  readonly freshness: PreviewFreshness;
  /** True while a request is in flight, which disables the confirmation. */
  readonly busy: boolean;
  /** The last confirmation refusal, or null when none was reported. */
  readonly failure: FailureInfo | null;
  /** Confirms the preview and commits the source. */
  readonly onConfirm: () => void;
};

/**
 * States exactly which document the confirmation stores, and offers the one commit action.
 *
 * Every value in the statement is the preview document's own: the title, locator, publisher and
 * applicability the server said it would record, plus the fixed journey-private scope the route
 * documents. The action is separate from the preview and disabled while the editor holds text the
 * server has not previewed, so a stale handle can never be confirmed. A refusal is announced
 * beside the preview it did not replace and the same action stays available for a retry.
 * @param props The preview, its freshness, the pending flag, the failure and the commit action.
 * @returns The confirmation statement and its one action.
 */
export function SourceConfirmPanel({
  preview,
  freshness,
  busy,
  failure,
  onConfirm,
}: SourceConfirmPanelProps): JSX.Element {
  const visibility = describeVisibility("journey_private");
  const notice = freshnessNotice(freshness);
  const confirmable = freshness === "fresh" && !busy;

  return (
    <div className={styles.region}>
      <p className={styles.statusLine}>
        Confirming stores <strong>{preview.title}</strong> from{" "}
        <span className={styles.mono}>{preview.locator}</span>, published by{" "}
        {preview.publisher ?? "no publisher"}, applying to {preview.applicability}, as a
        journey-private source:{" "}
        <span className={styles.badge} data-state={visibility.token}>
          {visibility.token}
        </span>{" "}
        — {visibility.gloss}.
      </p>
      <p className={styles.notice}>
        This action names only the preview handle and its hash. A retry of this preview presents the
        same replay key, so the server returns the first receipt instead of storing a second source;
        a changed preview mints a new key.
      </p>
      {notice === null ? null : (
        <p className={styles.notice} role="status">
          {notice}
        </p>
      )}
      {failure === null ? null : (
        <PanelFailure
          failure={failure}
          onRetry={confirmable ? onConfirm : undefined}
          retryLabel="Confirm this preview again"
          title="The source could not be confirmed"
        />
      )}
      <button
        className={styles.button}
        disabled={!confirmable}
        onClick={onConfirm}
        type="button"
      >
        Confirm and store this source
      </button>
    </div>
  );
}
