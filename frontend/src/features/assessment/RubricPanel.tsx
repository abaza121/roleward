/**
 * The rubric, shown in full before the learner types anything.
 *
 * Every criterion's statement, the observable evidence that satisfies it and both flags are
 * rendered, because the assessment is allowed to judge against exactly this rubric and nothing
 * else. A criterion the target did not carry cannot be invented here: the page renders the list it
 * validated, and a rubric with no criterion fails that validation before this component is reached.
 * Both flags are stated for every criterion, so "not critical" is visible rather than being an
 * absent marker a reader has to interpret.
 */
import { useId } from "react";
import type { JSX } from "react";
import styles from "./AssessmentPage.module.css";
import type { AssessmentTarget } from "./assessmentTarget";

/** Props of the rubric panel. */
export type RubricPanelProps = {
  /** The frozen rubric the target carried, with at least one criterion. */
  readonly rubric: AssessmentTarget["rubric"];
};

/**
 * Renders every rubric criterion with its evidence requirement and its flags.
 * @param props The frozen rubric to show.
 * @returns A labelled rubric region.
 */
export function RubricPanel({ rubric }: RubricPanelProps): JSX.Element {
  const prefix = useId();
  const headingId = `${prefix}-title`;

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        The rubric your response is judged against
      </h2>
      <p className={styles.body}>
        Every criterion is visible before you write. The assessment can judge only these{" "}
        {rubric.criteria.length === 1 ? "criterion" : `${rubric.criteria.length} criteria`} at
        rubric version <code className={styles.code}>{rubric.version}</code>; it cannot add one,
        replace one or judge a later revision of the rubric.
      </p>
      <ol className={styles.list}>
        {rubric.criteria.map((criterion) => (
          <li className={styles.criterion} key={criterion.id}>
            <h3 className={styles.criterionTitle}>{criterion.statement}</h3>
            <p className={styles.criterionId}>
              Criterion <code className={styles.code}>{criterion.id}</code>
            </p>
            <p className={styles.evidence}>
              <strong>Observable evidence.</strong> {criterion.observable_evidence}
            </p>
            <dl className={styles.flags}>
              <div className={styles.flag}>
                <dt className={styles.flagTerm}>Required</dt>
                <dd className={styles.flagValue}>
                  {criterion.required
                    ? "Yes: this criterion must be met."
                    : "No: this criterion is not required."}
                </dd>
              </div>
              <div className={styles.flag}>
                <dt className={styles.flagTerm}>Critical</dt>
                <dd className={styles.flagValue}>
                  {criterion.critical
                    ? "Yes: failing this criterion fails the whole assessment whatever else is met."
                    : "No: failing this criterion does not fail the whole assessment."}
                </dd>
              </div>
            </dl>
          </li>
        ))}
      </ol>
    </section>
  );
}
