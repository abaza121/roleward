/**
 * The download action for the note a render filed.
 *
 * The control reads the download route rather than building a file from the preview, so the browser
 * receives the bytes the render committed, decoded as UTF-8, under the attachment filename the
 * server's own `Content-Disposition` header carries. The version asked for is the artefact's own
 * `plan_version`, not the page's optional pin: when the page rendered the journey's active version
 * it never knew the number, and the download must address the version that was actually filed.
 *
 * The panel leads the page, so the plan version and the served filename are shown beside the control
 * as a labelled pair rather than only inside a sentence: a reader who came to export reads what the
 * file is and what it will be called before activating anything. The copy names the file the way the
 * server names it — `journey-export-plan-v<version>.md`, built from that same plan version — because
 * a reader who is told the artefact is `obsidian.md` expects a file the response never declares.
 * `obsidian.md` is the destination name a reader may choose in their vault, so the panel states that
 * distinction rather than claiming the artefact is called that, and the control's accessible name
 * repeats the version the file is served under.
 *
 * A failed download is announced in this region and replaces nothing: the reader keeps the note
 * rendered below it, and the page states that no file was handed to the browser. Re-activating the
 * control is the only way a second attempt starts.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { JSX } from "react";
import { ApiError } from "../../api/client";
import type { ApiErrorCode } from "../../api/client";
import { readJourneyExportDownload } from "../../api/export";
import { LoadingState } from "../../components/LoadingState";
import { saveDownload } from "./saveDownload";
import styles from "./ExportPage.module.css";

/** Props of the download action. */
export type ExportDownloadProps = {
  /** Journey the filed note belongs to. */
  readonly journeyId: string;
  /** Approved plan version the render filed the note under, taken from the artefact itself. */
  readonly planVersion: number;
};

/** The states one download attempt can be in. */
type DownloadState =
  | {
      /** No download has been asked for yet. */
      readonly kind: "idle";
    }
  | {
      /** The note is being read from the download route. */
      readonly kind: "pending";
    }
  | {
      /** The note was handed to the browser under the server's own filename. */
      readonly kind: "done";
      /** Attachment filename the response declared. */
      readonly filename: string;
    }
  | {
      /** The note could not be read; the preview stays and nothing was saved. */
      readonly kind: "failed";
      /** Closed error code the refusal reported, or null when the request never arrived. */
      readonly code: ApiErrorCode | null;
    };

/**
 * Builds the attachment filename the export download route serves for one plan version.
 *
 * The name mirrors the server's own `Content-Disposition` value: a fixed `journey-export-plan-v`
 * prefix, the positive plan version and a `.md` suffix, so the page promises the reader exactly the
 * file the browser receives. It is derived from the version this panel addresses the route with, so
 * the promised name and the downloaded name cannot describe two different files.
 * @param planVersion Approved plan version whose note is downloaded.
 * @returns The served filename, for example `journey-export-plan-v7.md`.
 */
function servedFilename(planVersion: number): string {
  return `journey-export-plan-v${String(planVersion)}.md`;
}

/**
 * Renders the download control, its pending state and the announced outcome of one attempt.
 * @param props Journey and the plan version whose note is downloaded.
 * @returns The labelled download panel.
 */
export function ExportDownload({ journeyId, planVersion }: ExportDownloadProps): JSX.Element {
  const titleId = useId();
  const [state, setState] = useState<DownloadState>({ kind: "idle" });
  const attempt = useRef<AbortController | null>(null);
  const filename = servedFilename(planVersion);

  // A pending read is cancelled when the panel unmounts, so no answer is written into a gone tree.
  useEffect(
    () => () => {
      attempt.current?.abort();
    },
    [],
  );

  /**
   * Reads the filed note once and hands it to the browser under the server's filename.
   * @returns Nothing; the attempt's outcome becomes this panel's state.
   */
  const download = useCallback((): void => {
    const controller = new AbortController();
    attempt.current = controller;
    setState({ kind: "pending" });
    void readJourneyExportDownload({ journeyId, planVersion, signal: controller.signal })
      .then((note) => {
        saveDownload(note);
        setState({ kind: "done", filename: note.filename });
      })
      .catch((error: unknown) => {
        setState({ kind: "failed", code: error instanceof ApiError ? error.code : null });
      });
  }, [journeyId, planVersion]);

  return (
    <section className={`${styles.panel} ${styles.lead}`} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Download the note
      </h2>
      <p className={styles.body}>
        The download is the note this render filed, not a second rendering: the server sends it as{" "}
        <code>{filename}</code>, one Obsidian-importable Markdown note for this plan version that
        carries the eight curriculum sections, appendices A, B and C, the metadata-only source
        manifest and the anonymised master prompt. <code>obsidian.md</code> is the name you may save
        it as in a vault, not the name it is served with, so the browser saves the file under the
        served name and the note below stays as it is.
      </p>
      {/* The version and the served name are labelled values beside the control. The served name is
          prose here rather than a second code span: the panel already sets it in code in the copy
          and again in the announced outcome, which is the shape the browser suite asserts. */}
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Plan version</dt>
          <dd className={styles.factValue}>{planVersion}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Served filename</dt>
          <dd className={styles.factValue}>
            {filename}, the name the server&rsquo;s attachment header carries
          </dd>
        </div>
      </dl>
      <button
        className={styles.action}
        onClick={download}
        type="button"
        disabled={state.kind === "pending"}
      >
        Download the export note for plan version {planVersion}
      </button>
      {/* One of the three outcomes is rendered; the others render nothing at all. */}
      {state.kind === "pending" ? (
        <LoadingState label="Reading the note the render filed" />
      ) : null}
      {state.kind === "done" ? (
        <p className={styles.downloadStatus} role="status">
          The download started with the filename <code>{state.filename}</code>, the name the
          server&rsquo;s attachment header carries, decoded as UTF-8.
        </p>
      ) : null}
      {/* A failure is announced here; the note the page renders below is unchanged. */}
      {state.kind === "failed" ? (
        <div className={styles.alert} role="alert">
          <h3 className={styles.alertTitle}>The note could not be downloaded</h3>
          <p className={styles.body}>
            The server did not return a note this page can read, so no file was handed to your
            browser. The note rendered below is unchanged, and the export itself was not re-rendered
            or rewritten.
          </p>
          {state.code === null ? null : (
            <p className={styles.body}>
              Reported error code: <code>{state.code}</code>
            </p>
          )}
        </div>
      ) : null}
    </section>
  );
}
