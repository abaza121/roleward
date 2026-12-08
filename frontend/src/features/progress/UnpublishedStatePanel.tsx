/**
 * The panel that names what this dashboard cannot show, and why it claims nothing more.
 *
 * The dashboard card asked for activity completion, attempt history, study time and skill states.
 * The frozen contract publishes none of them for this page's reads, so the panel states each
 * expectation as absent rather than estimating it, and it states in the page's own words that
 * readiness is preparation evidence, not a hiring prediction or a mastery claim.
 *
 * The panel is deliberately not an alert and carries no danger styling: a missing capability is not
 * an error, and the reader is not being warned about anything. It is one labelled region with its
 * claims as text, so nothing here depends on colour or on a symbol.
 */
import { useId } from "react";
import type { JSX } from "react";
import styles from "./ProgressPage.module.css";

/** One dashboard expectation the frozen contract does not publish, with what that means here. */
type UnpublishedFact = {
  /** Name of the expectation, rendered as the list item's leading phrase. */
  readonly label: string;
  /** What the page does instead, written as one sentence. */
  readonly detail: string;
};

/** Every dashboard expectation this build's reads cannot answer, stated once each. */
const UNPUBLISHED_FACTS: readonly UnpublishedFact[] = [
  {
    label: "Activity completion",
    detail:
      "Neither read this page performs publishes which activities of a plan are finished, so no " +
      "completed-activity count appears here.",
  },
  {
    label: "Attempt history",
    detail:
      "The dashboard's read publishes no attempts. The assessment read publishes the submissions of " +
      "one activity the learner opens, not a journey-wide history, so no attempt count or attempt " +
      "history appears here.",
  },
  {
    label: "Study time",
    detail: "Neither read publishes minutes studied, so no study-time total appears here.",
  },
  {
    label: "Skill state",
    detail:
      "Neither read publishes a skill or mastery record, so no skill level appears here and none is " +
      "inferred from the coverage states.",
  },
];

/**
 * Renders the labelled limitation panel of the progress dashboard.
 *
 * The heading names the panel plainly, the intro states that the missing facts are not published
 * rather than withheld, and the closing sentence states what readiness coverage is and is not.
 * @returns The labelled limitation region.
 */
export function UnpublishedStatePanel(): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        What this dashboard cannot show
      </h2>
      <p className={styles.body}>
        This dashboard was expected to report four things this build&rsquo;s contract does not
        publish for either of its reads, so it shows none of them and estimates none of them from
        what it does receive.
      </p>
      {/* Each expectation is named in text, so the absence is stated rather than implied. */}
      <ul className={styles.unpublishedList}>
        {UNPUBLISHED_FACTS.map((fact) => (
          <li className={styles.unpublishedItem} key={fact.label}>
            <strong>{fact.label}.</strong> {fact.detail}
          </li>
        ))}
      </ul>
      <p className={styles.body}>
        Where this page shows it, readiness coverage is preparation evidence derived from stored
        records. It is not a hiring prediction, and it is not a claim that you have mastered anything.
      </p>
    </section>
  );
}
