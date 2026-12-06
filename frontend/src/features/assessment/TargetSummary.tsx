/**
 * The frozen material the assessment page was opened with, rendered as facts.
 *
 * The section names every version the lesson passed: the journey and activity it scopes, the pack
 * revision the lesson was materialised from, the lesson version the learner worked through and the
 * rubric record and revision their work will be judged against. Nothing here is looked up or
 * refreshed — the values are the target itself — so a later lesson or pack refresh cannot be
 * mistaken for the material this attempt is frozen against.
 */
import { useId } from "react";
import type { JSX } from "react";
import styles from "./AssessmentPage.module.css";
import type { AssessmentTarget } from "./assessmentTarget";

/** Props of the frozen material summary. */
export type TargetSummaryProps = {
  /** The validated target the router entry carried. */
  readonly target: AssessmentTarget;
};

/**
 * Renders the frozen journey, pack, lesson and rubric versions as a labelled region.
 * @param props The frozen target to name.
 * @returns A region listing each frozen fact with its value.
 */
export function TargetSummary({ target }: TargetSummaryProps): JSX.Element {
  const headingId = useId();

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        The frozen material this attempt is judged against
      </h2>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Journey</dt>
          <dd className={styles.factValue}>
            <code className={styles.code}>{target.journeyId}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Activity</dt>
          <dd className={styles.factValue}>
            <code className={styles.code}>{target.activityId}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Source pack</dt>
          <dd className={styles.factValue}>
            <code className={styles.code}>{target.pack.packId}</code> at version{" "}
            {target.pack.version}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Lesson version</dt>
          <dd className={styles.factValue}>{target.lessonVersion}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Rubric</dt>
          <dd className={styles.factValue}>
            <code className={styles.code}>{target.rubric.id}</code> at version{" "}
            {target.rubric.version}
          </dd>
        </div>
      </dl>
      <p className={styles.hint}>
        These are the versions the lesson opened with. A later refresh creates new versions and
        cannot change what this page submits or what the stored attempt is judged against.
      </p>
    </section>
  );
}
