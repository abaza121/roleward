/**
 * The weekly budget region: the figures the summary publishes, and the capacity table the plan
 * document committed.
 *
 * **Two authorities, kept apart.** The summary publishes `week_count`, `scheduled_minutes`,
 * `week_capacity_minutes` and, when the journey declared one, `total_cap_minutes`, and it does not
 * publish per-week scheduled minutes at all. This region therefore never derives them: the per-week
 * table is the plan document's own rendering, read through the application's one sanitised Markdown
 * pipeline, and the summary's figures sit beside it. A page that re-parsed the table would be a
 * second, weaker authority on what the plan says.
 *
 * **The scheduler's rule is stated, and a contradiction is shown rather than hidden.** A plan is
 * refused before it is filed when a week would be scheduled over its capacity, so no week can be
 * over its own limit. A read that disagrees can still be proved wrong by the published figures —
 * minutes scheduled beyond the capacities that hold them; when that happens this region says so
 * instead of quietly rendering a table that contradicts the rule it just stated.
 */
import { Fragment, useId } from "react";
import type { JSX } from "react";
import type { PlanVersionRead, PlanVersionSummary } from "../../api/plans";
import { MarkdownView } from "../../components/MarkdownView";
import { budgetConflict, hasHardCap, weeklyRoadmapSection } from "./planDocument";
import type { BudgetConflict } from "./planDocument";
import { minutes } from "./planLabels";
import styles from "./PlanPage.module.css";

/** Props of the weekly budget region. */
export type PlanBudgetProps = {
  /** The displayed version's summary, whose figures are rendered exactly as published. */
  readonly summary: PlanVersionSummary;
  /** The document read for that version, which carries the plan's own weekly table. */
  readonly read: PlanVersionRead;
};

/**
 * Writes the sentence a contradicting read is explained with.
 * @param conflict The contradiction the published figures showed.
 * @returns One or two sentences naming the exact figures, without correcting either.
 */
function contradictionSentence(conflict: BudgetConflict): string {
  if (conflict.kind === "weekly_capacity") {
    return (
      `This version schedules ${minutes(conflict.scheduledMinutes)}, but the capacities it declares ` +
      `for its weeks add up to ${minutes(conflict.capacityMinutes)}. Because a plan is refused when ` +
      "any week would be scheduled over its own capacity, that total cannot be right for a plan " +
      "the scheduler accepted."
    );
  }
  return (
    `This version schedules ${minutes(conflict.scheduledMinutes)}, but the journey declared a hard ` +
    `total cap of ${minutes(conflict.capMinutes)}, and the planner refuses a plan that exceeds it.`
  );
}

/**
 * Renders the published weekly figures, the plan's own capacity table and its prerequisite order.
 * @param props The displayed summary and the document read for it.
 * @returns The weekly budget region.
 */
export function PlanBudget({ summary, read }: PlanBudgetProps): JSX.Element {
  const headingId = useId();
  const conflict = budgetConflict(summary);
  // The contract publishes the document as optional *and* nullable, so one local settles both.
  const document = read.document ?? null;
  const section = document === null ? null : weeklyRoadmapSection(document);

  return (
    <section className={styles.section} aria-labelledby={headingId}>
      <h2 className={styles.sectionTitle} id={headingId}>
        Weekly budget
      </h2>
      <dl className={styles.figures}>
        <dt>Weeks</dt>
        <dd>{summary.week_count}</dd>
        <dt>Scheduled minutes</dt>
        <dd>{summary.scheduled_minutes}</dd>
        {summary.week_capacity_minutes.map((capacity, index) => (
          <Fragment key={`capacity-${String(index)}`}>
            <dt>Week {index + 1} capacity</dt>
            <dd>{minutes(capacity)}</dd>
          </Fragment>
        ))}
        {hasHardCap(summary) ? (
          <>
            <dt>Hard total cap</dt>
            <dd>{minutes(summary.total_cap_minutes)}</dd>
          </>
        ) : null}
      </dl>
      <p className={styles.note}>
        These figures are the plan record&apos;s own: weeks, the minutes it schedules and the
        capacity it declared for each week. The scheduler refuses a plan that would schedule more
        minutes in a week than that week holds, so no week in the table below can be over its
        capacity, and this page never recomputes the table&apos;s numbers.
      </p>
      {conflict === null ? null : (
        <div className={styles.contradiction} role="alert">
          <h3 className={styles.contradictionTitle}>This read contradicts the plan&apos;s budget</h3>
          <p>{contradictionSentence(conflict)}</p>
          <p>
            The figures above and the table below are shown exactly as the server published them.
            Nothing here is corrected, rounded or hidden.
          </p>
        </div>
      )}
      {document === null ? (
        <div className={styles.notice} role="status">
          <p>
            No plan document is filed under version {summary.version}, so there is no weekly table
            to show for it. The version&apos;s figures above are what the server published.
          </p>
        </div>
      ) : section === null ? (
        <div className={styles.notice} role="status">
          <p>
            The document filed under version {summary.version} carries no weekly-roadmap section,
            so no weekly table is shown for it.
          </p>
        </div>
      ) : (
        <>
          <p className={styles.note}>
            The weekly roadmap the plan document committed for version {summary.version}: the
            capacity table, its totals, the prerequisite order and the work sequence, rendered
            through the application&apos;s sanitised Markdown pipeline.
          </p>
          <MarkdownView markdown={section.markdown} />
        </>
      )}
    </section>
  );
}
