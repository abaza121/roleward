import type { JSX } from "react";
import type { LessonSourcePack, PackPreparation } from "../../api/notebook";
import { CoverageTable } from "./CoverageTable";
import { describePackStatus } from "./sourceVocabulary";
import styles from "./SourcesPanel.module.css";

/** Props of the pack-state region. */
export type PackReviewProps = {
  /** The preparation this view received; its pack is rendered exactly as the runtime returned it. */
  readonly preparation: PackPreparation;
};

/**
 * Renders one immutable pack: its state, the reasons it carries and the coverage it reached.
 *
 * The three statuses are three renderings, not one template with a different word: each carries
 * its own sentence, and the reasons and unresolved facets are always shown, either as the pack's
 * own lists or as an explicit sentence that the pack published none. That is what stops a complete
 * pack and a short one from looking alike. Nothing here decides readiness; the status, the reasons,
 * the unresolved facets and every facet state are rendered as the server sent them.
 * @param props The preparation whose pack this region displays.
 * @returns The pack-state region.
 */
export function PackReview({ preparation }: PackReviewProps): JSX.Element {
  const pack: LessonSourcePack = preparation.pack;
  const status = describePackStatus(pack.status);

  return (
    <>
      {/* The status is the badge's published token plus one sentence that only this state carries. */}
      <p className={styles.statusLine}>
        <span className={styles.badge} data-state={pack.status}>
          {status.token}
        </span>{" "}
        {status.sentence}
      </p>
      {pack.explanation === null || pack.explanation === undefined ? null : (
        <p className={styles.statusLine}>{pack.explanation}</p>
      )}
      <p className={styles.notice}>Reasons the pack carries:</p>
      {/* An empty list is stated as empty, so a complete pack cannot look short of a reason. */}
      {pack.reasons.length === 0 ? (
        <p className={styles.notice}>
          The pack carries no reason, which the runtime reports for a pack that has none to state.
        </p>
      ) : (
        <ul className={styles.list}>
          {pack.reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      <p className={styles.notice}>Facets the pack could not resolve:</p>
      {/* The same rule for the gaps: they are listed, or the pack is stated to have none. */}
      {pack.unresolved_facets.length === 0 ? (
        <p className={styles.notice}>The pack lists no unresolved facet.</p>
      ) : (
        <ul className={styles.list}>
          {pack.unresolved_facets.map((facet) => (
            <li key={facet}>{facet}</li>
          ))}
        </ul>
      )}
      <CoverageTable facets={pack.coverage.facets} label="Coverage the pack reports" />
      {/* The two lists the report carries beside its facets are rendered the same way. */}
      <p className={styles.notice}>Questions the selected material did not answer:</p>
      {pack.coverage.unresolved_questions.length === 0 ? (
        <p className={styles.notice}>The coverage report names no unresolved question.</p>
      ) : (
        <ul className={styles.list}>
          {pack.coverage.unresolved_questions.map((question) => (
            <li key={question}>{question}</li>
          ))}
        </ul>
      )}
      <p className={styles.notice}>Conflicts between the selected source versions:</p>
      {pack.coverage.version_conflicts.length === 0 ? (
        <p className={styles.notice}>The coverage report names no version conflict.</p>
      ) : (
        <ul className={styles.list}>
          {pack.coverage.version_conflicts.map((conflict) => (
            <li key={conflict}>{conflict}</li>
          ))}
        </ul>
      )}
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Pack</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>
            {pack.id} at version {pack.version}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Objective</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>
            {pack.objective_id} at version {pack.objective_version}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Selection policy</dt>
          <dd className={`${styles.factValue} ${styles.mono}`}>{pack.policy_version}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Selected snapshots</dt>
          <dd className={styles.factValue}>
            {pack.selected_snapshot_ids.length === 0
              ? "the pack selected no snapshot"
              : pack.selected_snapshot_ids.join(", ")}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Your exclusions</dt>
          <dd className={styles.factValue}>
            {pack.user_exclusions.length === 0
              ? "the pack records no exclusion of yours"
              : pack.user_exclusions.join(", ")}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Research runs behind this pack</dt>
          <dd className={styles.factValue}>
            {pack.research_run_ids.length === 0
              ? "no research run contributed to this pack"
              : pack.research_run_ids.join(", ")}
          </dd>
        </div>
      </dl>
    </>
  );
}
