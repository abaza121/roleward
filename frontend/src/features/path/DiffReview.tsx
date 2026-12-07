/**
 * The one diff review the product has, and the component P.07 adopts for its revision review.
 *
 * **One vocabulary, two callers.** A path change (US-28) and a plan revision (P.04/P.07) report the
 * same four things — what would be added, what would be removed, what would be reordered and the
 * minute delta — plus the records the change touches. This component renders that shape once, so a
 * reader who has reviewed one diff recognises the next and no feature grows a second, weaker wording
 * for the same facts (D-40). P.07 passes a plan revision's own added, removed and reordered
 * identifiers, its minute delta and the evidence and rubrics it affects; nothing else changes.
 *
 * **Presentational only.** Every prop is plain data and this component calls no API, reads no
 * session, keeps no state and re-sorts nothing: the order inside each section is the server's order,
 * because the server is the authority on what the diff is. It renders no percentage, no score and no
 * claim about mastery.
 *
 * **Nothing here implies deletion.** A removed step and an affected evidence record are reported as
 * what they are: the path no longer carries the step, and the evidence leaves this path's scope while
 * staying addressable with the work it proved. The copy states that plainly in both sections, because
 * a diff that reads as a deletion would misstate how the product keeps records (ADR-014 §8).
 *
 * **Every section says what it means.** Each section carries its own sentence explaining what the
 * entries are, and a section with no entry reads "none" rather than disappearing: an empty list is a
 * fact about the change, and a reader comparing two diffs must be able to see that a category was
 * empty rather than absent. No section is distinguished by colour alone.
 */
import { useId } from "react";
import type { JSX } from "react";
import styles from "./PathPage.module.css";

/**
 * Props of the one diff review.
 *
 * The members are the diff's own facts, so a caller passes the document it received — a path change
 * preview today, a plan revision review in P.07 — without translating it into a second shape.
 */
export type DiffReviewProps = {
  /** Identifiers the change would add, in the server's order, each once. */
  readonly added: readonly string[];
  /** Identifiers the change would stop carrying, in the server's order; nothing is deleted. */
  readonly removed: readonly string[];
  /** Identifiers that stay in place but change position, in the server's order. */
  readonly reordered: readonly string[];
  /** Net change in the rough minute budget, or null when the change does not alter it. */
  readonly minutesDelta: number | null;
  /** Evidence records the change puts out of scope, each once; all stay addressable. */
  readonly affectedEvidenceIds: readonly string[];
  /** Rubrics whose activity the change would re-place, each once. */
  readonly affectedRubricIds: readonly string[];
};

/** Props of one labelled section of the diff. */
type DiffSectionProps = {
  /** Heading identifier, minted from the review's own prefix so two reviews never share one. */
  readonly titleId: string;
  /** Short heading naming the category, for example `Steps added`. */
  readonly title: string;
  /** One sentence stating what the entries of this section are and what they mean. */
  readonly meaning: string;
  /** The entries, already in the order the server published them; may be empty. */
  readonly entries: readonly string[];
};

/**
 * Renders one category of the diff: its heading, what it means, and its entries or "none".
 * @param props Heading identifier, heading, meaning sentence and the entries.
 * @returns The labelled section.
 */
function DiffSection({ titleId, title, meaning, entries }: DiffSectionProps): JSX.Element {
  return (
    <section aria-labelledby={titleId} className={styles.diffSection}>
      <h4 className={styles.diffTitle} id={titleId}>
        {title}
      </h4>
      <p className={styles.diffMeaning}>{meaning}</p>
      {entries.length === 0 ? (
        <p className={styles.diffNone}>none</p>
      ) : (
        <ul className={styles.diffList}>
          {entries.map((entry) => (
            <li key={entry}>
              <span className={styles.identifier}>{entry}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

/**
 * Writes the sentence the minute delta is read with.
 *
 * A path step's minutes are the contract's rough hint and the plan's activities hold the schedule, so
 * the sentence names the delta as a hint rather than as a promise about time.
 * @param delta Net change in the rough minute budget, or null when the change does not alter it.
 * @returns One sentence naming the delta, or stating that none was computed.
 */
function deltaSentence(delta: number | null): string {
  if (delta === null) {
    return "This change does not alter the path's rough minute budget, so no delta was computed.";
  }
  if (delta === 0) {
    return "The path would carry the same rough minute budget as it does now: a net change of zero minutes.";
  }
  const magnitude = Math.abs(delta);
  const minutes = magnitude === 1 ? "1 minute" : `${String(magnitude)} minutes`;
  return delta < 0
    ? `The path would carry ${minutes} fewer in total across its steps.`
    : `The path would carry ${minutes} more in total across its steps.`;
}

/**
 * Renders one change as labelled sections: added, removed, reordered, the minute delta and the
 * evidence and rubrics it affects.
 *
 * The whole review is one labelled region with its own heading, and each category inside it is a
 * section with its own heading, so a screen reader can move between categories rather than reading
 * one long list. Nothing is rendered that implies deletion, and an empty category says "none".
 * @param props The diff's own facts, exactly as the server published them.
 * @returns The labelled diff review.
 */
export function DiffReview({
  added,
  removed,
  reordered,
  minutesDelta,
  affectedEvidenceIds,
  affectedRubricIds,
}: DiffReviewProps): JSX.Element {
  const prefix = useId();
  const headingId = `${prefix}-diff-title`;

  return (
    <section aria-labelledby={headingId} className={styles.diff}>
      <h3 className={styles.diffHeading} id={headingId}>
        What this change would do
      </h3>
      <p className={styles.body}>
        The difference the server computed for this change, in its own order. Reading it writes
        nothing: the change is applied only if you approve this preview.
      </p>
      <DiffSection
        entries={added}
        meaning="Steps this change would add to the path, so the work below them is scheduled around them."
        title="Steps added"
        titleId={`${prefix}-added`}
      />
      <DiffSection
        entries={removed}
        meaning={
          "Steps this path would stop carrying. Nothing recorded against them is deleted: the work " +
          "stays recorded and the evidence stays addressable."
        }
        title="Steps removed from the path"
        titleId={`${prefix}-removed`}
      />
      <DiffSection
        entries={reordered}
        meaning="Steps that stay in the path and change position, so their prerequisites now read differently."
        title="Steps reordered"
        titleId={`${prefix}-reordered`}
      />
      <section aria-labelledby={`${prefix}-minutes`} className={styles.diffSection}>
        <h4 className={styles.diffTitle} id={`${prefix}-minutes`}>
          Minutes
        </h4>
        <p className={styles.diffMeaning}>
          The net change in the path's rough minute budget. A step's minutes are a hint; your plan's
          activities hold the authoritative schedule.
        </p>
        <p className={styles.diffValue}>
          {minutesDelta === null ? "No delta computed" : `${String(minutesDelta)} minutes`}
        </p>
        <p className={styles.diffMeaning}>{deltaSentence(minutesDelta)}</p>
      </section>
      <DiffSection
        entries={affectedEvidenceIds}
        meaning={
          "Evidence records this change puts out of this path's scope. Nothing is deleted: each " +
          "record stays addressable and keeps the work it proved."
        }
        title="Evidence affected"
        titleId={`${prefix}-evidence`}
      />
      <DiffSection
        entries={affectedRubricIds}
        meaning="Rubrics whose activity the change would re-place. A rubric's wording is never changed by a path change."
        title="Rubrics affected"
        titleId={`${prefix}-rubrics`}
      />
    </section>
  );
}
