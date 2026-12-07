/**
 * The judgement of one attempt, rendered from the values the server published.
 *
 * The panel judges nothing itself. Each criterion result carries the outcome word the contract
 * defines, the criterion's own rationale and the exact response slice the judgement points at; the
 * four outcomes are rendered with distinct labels, distinct border treatments and their own meaning
 * sentence, so none of them is a colour-only signal. There is no percentage, no score, no pass or
 * fail headline and no hiring probability, because the contract publishes none of those and the
 * page may not invent one.
 *
 * The runtime aggregate is named but never presented as a verdict. It is one outcome computed from
 * the criterion results; this page states that it is not a grade, that one judged attempt cannot
 * establish competency, and that competency state comes from evidence and projections rather than
 * from this panel. The learner reads the per-criterion detail instead.
 *
 * **The feedback belongs to one attempt.** The notice states that this feedback is on this attempt
 * only and that a retry files a new attempt with its own identifier, so a retry can never read as an
 * edit of the judgement on screen. The provenance names the judgement and the attempt it was made
 * against as the filed record they already are.
 */
import { useId } from "react";
import type { JSX } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import styles from "./AssessmentPage.module.css";
import type { CriterionResult, Evaluation, RubricOutcome } from "../../api/assessment";
import type { AssessmentTarget } from "./assessmentTarget";

/** Props of the per-criterion result list. */
export type CriterionResultsProps = {
  /** One result per rubric criterion, exactly as the judgement published them. */
  readonly criterionResults: readonly CriterionResult[];
  /** The rubric the results were judged against, used to join each result to its criterion. */
  readonly rubric: AssessmentTarget["rubric"];
};

/** Props of the judgement panel. */
export type JudgementPanelProps = {
  /** The committed judgement. */
  readonly evaluation: Evaluation;
  /** The frozen rubric the judgement was made against. */
  readonly rubric: AssessmentTarget["rubric"];
};

/** Label of each closed outcome, distinct for every member. */
const OUTCOME_LABELS: Readonly<Record<RubricOutcome, string>> = {
  met: "Met",
  partially_met: "Partially met",
  not_met: "Not met",
  insufficient_evidence: "Insufficient evidence",
};

/** Meaning of each outcome in one sentence, so the label is never the only explanation. */
const OUTCOME_MEANINGS: Readonly<Record<RubricOutcome, string>> = {
  met: "The observable evidence this criterion asks for is present in your response.",
  partially_met:
    "Some of the evidence this criterion asks for is present, and the rationale says what is missing.",
  not_met: "The evidence this criterion asks for is not present in your response.",
  insufficient_evidence:
    "Your response does not contain enough for this criterion to be judged either way.",
};

/** Visual treatment of each outcome; the label and meaning carry the rest of the distinction. */
const OUTCOME_CLASSES: Readonly<Record<RubricOutcome, string>> = {
  met: styles.outcomeMet ?? "",
  partially_met: styles.outcomePartiallyMet ?? "",
  not_met: styles.outcomeNotMet ?? "",
  insufficient_evidence: styles.outcomeInsufficientEvidence ?? "",
};

/**
 * Renders every criterion result with its statement, outcome, rationale and response slice.
 * A result whose criterion identifier is not in the rubric this page holds is still shown, because
 * it is the server's value; the page states that it holds no statement for it instead of dropping
 * the result or inventing a criterion.
 * @param props The published results and the frozen rubric they are joined to.
 * @returns The ordered list of criterion results.
 */
export function CriterionResults({
  criterionResults,
  rubric,
}: CriterionResultsProps): JSX.Element {
  return (
    <ol className={styles.list}>
      {criterionResults.map((result) => {
        // Each result is joined to its criterion's own wording; a identifier the frozen rubric does
        // not carry keeps the published result and states that no statement is held for it.
        const criterion = rubric.criteria.find((entry) => entry.id === result.criterion_id);
        return (
          <li className={styles.criterion} key={result.criterion_id}>
            <h4 className={styles.criterionTitle}>
              {criterion === undefined
                ? `Criterion ${result.criterion_id}`
                : criterion.statement}
            </h4>
            {criterion === undefined ? (
              <p className={styles.criterionId}>
                This page holds no statement for criterion{" "}
                <code className={styles.code}>{result.criterion_id}</code>, so only the published
                result is shown.
              </p>
            ) : (
              <p className={styles.criterionId}>
                Criterion <code className={styles.code}>{criterion.id}</code>
              </p>
            )}
            <p>
              <span
                className={`${styles.outcomeBadge} ${OUTCOME_CLASSES[result.outcome]}`}
                data-outcome={result.outcome}
              >
                {OUTCOME_LABELS[result.outcome]}
              </span>
            </p>
            <p className={styles.outcomeMeaning}>{OUTCOME_MEANINGS[result.outcome]}</p>
            <p>
              <strong>Why.</strong> {result.rationale}
            </p>
            <figure className={styles.figure}>
              <figcaption className={styles.quoteCaption}>
                Your response, characters {result.response_excerpt.start} to{" "}
                {result.response_excerpt.end}, end excluded
              </figcaption>
              <blockquote className={styles.quote}>{result.response_excerpt.excerpt}</blockquote>
            </figure>
          </li>
        );
      })}
    </ol>
  );
}

/**
 * Renders one committed judgement: the notice, the feedback paragraph and every criterion result.
 * @param props The judgement and the rubric it was made against.
 * @returns The judgement region.
 */
export function JudgementPanel({ evaluation, rubric }: JudgementPanelProps): JSX.Element {
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const feedbackTitleId = `${prefix}-feedback`;
  const resultsTitleId = `${prefix}-results`;

  return (
    <section className={styles.section} aria-labelledby={titleId}>
      <h2 className={styles.sectionTitle} id={titleId}>
        The judgement of this attempt
      </h2>
      <div className={styles.judgementNotice} role="note">
        <p>
          This is one judged attempt against the frozen rubric above. It is not a grade, a score, a
          pass or fail headline and not a hiring probability, and it is not a statement that you are
          competent.
        </p>
        <p>
          A competency state comes from evidence and projections elsewhere in the journey, not from
          this page. The server also computed an aggregate outcome from these criterion results;
          this page deliberately does not present that aggregate as a grade or an overall verdict.
          The criterion results below are the whole judgement you can read here.
        </p>
        <p>
          This feedback is on this attempt only: a retry submits a new attempt with its own
          identifier, and this attempt and its judgement stay filed as separate records a retry
          never overwrites.
        </p>
      </div>
      <section aria-labelledby={feedbackTitleId}>
        <h3 className={styles.sectionTitle} id={feedbackTitleId}>
          What the assessment says
        </h3>
        <MarkdownView markdown={evaluation.feedback} />
      </section>
      <section aria-labelledby={resultsTitleId}>
        <h3 className={styles.sectionTitle} id={resultsTitleId}>
          Criterion results
        </h3>
        <CriterionResults criterionResults={evaluation.criterion_results} rubric={rubric} />
      </section>
      <section aria-labelledby={`${prefix}-provenance`}>
        <h3 className={styles.sectionTitle} id={`${prefix}-provenance`}>
          Where this judgement came from
        </h3>
        <dl className={styles.facts}>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Filed record</dt>
            <dd className={styles.factValue}>
              Judgement <code className={styles.code}>{evaluation.id}</code> on attempt{" "}
              <code className={styles.code}>{evaluation.attempt_id}</code>
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Model</dt>
            <dd className={styles.factValue}>
              <code className={styles.code}>{evaluation.provenance.model}</code>
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Prompt version</dt>
            <dd className={styles.factValue}>
              <code className={styles.code}>{evaluation.provenance.prompt_version}</code>
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Assessment run</dt>
            <dd className={styles.factValue}>
              <code className={styles.code}>{evaluation.provenance.run_id}</code>
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Judged at</dt>
            <dd className={styles.factValue}>{evaluation.evaluated_at}</dd>
          </div>
        </dl>
      </section>
    </section>
  );
}
