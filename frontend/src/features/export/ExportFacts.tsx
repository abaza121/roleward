/**
 * The identity of the artefact this render committed.
 *
 * The panel shows the values the document carries about itself: the plan it renders, the approved
 * version, the run that filed it and the content fingerprint the server computed from the Markdown.
 * Each value is printed as the render published it, so a later change to the plan or to the note is
 * visible rather than silent.
 *
 * The fingerprint is presented for what it is — a hash that identifies this Markdown — and not as a
 * quality, progress or readiness measure. The replay flag is presented as what happened to this
 * request: a replayed answer returned what an earlier identical render committed, so nothing was
 * rendered or filed a second time.
 */
import { useId } from "react";
import type { JSX } from "react";
import type { ExportRenderResult } from "../../api/export";
import styles from "./ExportPage.module.css";

/** Props of the artefact identity panel. */
export type ExportFactsProps = {
  /** The render result whose document identity is shown. */
  readonly result: ExportRenderResult;
};

/**
 * Renders the plan, version, run and fingerprint the artefact carries.
 * @param props The render result to describe.
 * @returns The labelled facts panel.
 */
export function ExportFacts({ result }: ExportFactsProps): JSX.Element {
  const titleId = useId();
  const artefact = result.export;

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        The artefact this render filed
      </h2>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Plan</dt>
          <dd className={styles.factValue}>
            <code>{artefact.plan_id}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Plan version</dt>
          <dd className={styles.factValue}>{artefact.plan_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Run</dt>
          <dd className={styles.factValue}>
            <code>{result.run_id}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Content fingerprint</dt>
          <dd className={styles.factValue}>
            <code>{artefact.content_hash}</code>
          </dd>
        </div>
      </dl>
      <p className={styles.body}>
        The fingerprint is the SHA-256 the server computed from this Markdown, so a changed note is
        detectable. It identifies the artefact and says nothing about its quality or its coverage.
      </p>
      {/* What this call did is stated as what happened to the request, not as a quality signal. */}
      <p className={styles.body}>
        {result.replayed
          ? "This request replayed the artefact its key already committed: nothing was rendered or filed again."
          : "This request rendered and filed the note under this plan version."}
      </p>
    </section>
  );
}
