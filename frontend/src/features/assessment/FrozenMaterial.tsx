/**
 * The frozen facts of the stored attempt, shown with the judgement they belong to.
 *
 * A judgement is only meaningful against the material it was made against, so the attempt's own
 * lesson version, rubric record and rubric version are printed here with the evidence method and the
 * assistance classification the server derived. A later refresh that changed the lesson or the
 * rubric cannot then be mistaken for what this attempt was judged against.
 *
 * When the target the learner opened and the stored record disagree, both values are printed in a
 * table and the page refuses to submit against the stale target. Nothing is silently preferred: the
 * reader sees which value came from the lesson they opened and which one the server stored.
 */
import { useId } from "react";
import type { JSX } from "react";
import styles from "./AssessmentPage.module.css";
import type { AssistanceClassification, EvidenceMethod } from "../../api/assessment";
import type { MaterialMismatch } from "./assessmentTarget";

/** The stored attempt's frozen facts, as the page renders them beside a judgement. */
export type FrozenMaterialView = {
  /** One-based ordinal of the attempt the server stored. */
  readonly attemptNumber: number;
  /** Exact lesson version the stored attempt names. */
  readonly lessonVersion: number;
  /** Rubric record the attempt is judged against. */
  readonly rubricId: string;
  /** Exact rubric version the attempt is judged against. */
  readonly rubricVersion: string;
  /** Evidence method the server derived from the submitted text. */
  readonly method: EvidenceMethod;
  /** Assistance classification the stored level records. */
  readonly assistance: AssistanceClassification;
  /** Whether this attempt replayed a commit an earlier request made under the same key. */
  readonly replayed: boolean;
};

/** Props of the frozen attempt facts. */
export type FrozenMaterialProps = {
  /** The stored attempt's facts. */
  readonly material: FrozenMaterialView;
  /** Every disagreement with the target this page opened, empty when the material agrees. */
  readonly mismatches: readonly MaterialMismatch[];
};

/** Wording of each evidence method, kept short so the classification is never a bare value. */
const METHOD_LABELS: Readonly<Record<EvidenceMethod, string>> = {
  cv_linkedin_export: "CV or LinkedIn export: documented claims, not independently verified",
  candidate_correction: "Your own correction: self-report, never competence",
  written_explanation: "Written explanation: reasoning judged against the rubric",
  pasted_code: "Pasted code: reviewed statically, never executed",
  external_artefact_link: "External artefact link: unassessed until genuinely inspected",
  reading_or_lesson_completion: "Reading or lesson completion: exposure only",
  objective_test_or_human_review:
    "Objective test or human review: checked behaviour within that scope",
};

/** Wording of each assistance classification, so the stored value is never only a slug. */
const ASSISTANCE_LABELS: Readonly<Record<AssistanceClassification, string>> = {
  none: "None: the answer was recorded as unassisted",
  assisted: "Assisted: hints or partial guidance were recorded",
  reference: "Reference: a reference or direct solution was recorded",
};

/**
 * Renders the stored attempt's frozen facts and any disagreement with the opened target.
 * @param props Frozen attempt facts and the mismatches computed against the target.
 * @returns A region listing the frozen facts, and the disagreement table when there is one.
 */
export function FrozenMaterialFacts({ material, mismatches }: FrozenMaterialProps): JSX.Element {
  const prefix = useId();
  const headingId = `${prefix}-title`;
  const tableId = `${prefix}-mismatch`;

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        The material this attempt is frozen against
      </h2>
      {/* The attempt's own frozen facts: identity, lesson, rubric, method and classification. */}
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Stored attempt</dt>
          <dd className={styles.factValue}>Attempt {material.attemptNumber}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Lesson version</dt>
          <dd className={styles.factValue}>{material.lessonVersion}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Rubric</dt>
          <dd className={styles.factValue}>
            <code className={styles.code}>{material.rubricId}</code> at version{" "}
            {material.rubricVersion}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Evidence method</dt>
          <dd className={styles.factValue}>{METHOD_LABELS[material.method]}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Assistance classification</dt>
          <dd className={styles.factValue}>{ASSISTANCE_LABELS[material.assistance]}</dd>
        </div>
      </dl>
      {material.replayed ? (
        // A replay is stated explicitly so a learner never reads it as a second stored attempt.
        <p className={styles.hint}>
          This submission replayed the attempt an earlier request committed under the same replay key.
          No second attempt record was written.
        </p>
      ) : null}
      {mismatches.length === 0 ? null : (
        // Only a genuine disagreement produces the table; an agreeing record adds no noise.
        <div className={styles.mismatch} role="note" aria-labelledby={tableId}>
          <p className={styles.noticeTitle} id={tableId}>
            The stored record names different material than the target this page opened
          </p>
          <p>
            The target above is what the lesson passed to this page. The stored record below is what
            the server actually holds. This page will not submit against the stale target, and the
            stored attempt is left exactly as it was.
          </p>
          <table className={styles.table}>
            <caption className={styles.hint}>Frozen fact, target value and stored value</caption>
            <thead>
              <tr>
                <th scope="col">Frozen fact</th>
                <th scope="col">Target this page opened</th>
                <th scope="col">Stored record</th>
              </tr>
            </thead>
            <tbody>
              {mismatches.map((mismatch) => (
                <tr key={mismatch.field}>
                  <th scope="row">{mismatch.label}</th>
                  <td>{mismatch.target}</td>
                  <td>{mismatch.stored}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
