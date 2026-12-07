/**
 * The plan page's opening region: the version being read, the commitment it declared and the
 * guidance the plan document publishes for the week it starts with.
 *
 * **A restatement, not a derivation.** Every value here is a field the server already published:
 * the version and its approval state from the summary, the week count, the scheduled minutes and the
 * first week's capacity from the same summary, and the weekly-roadmap section's narrative from the
 * document read. The panel computes no week from a date, derives no pace from the totals and states
 * no completion, score or readiness. A plan that scheduled nothing still says exactly that, because
 * the figure it prints is the record's own zero.
 *
 * **Absence is stated, never filled.** A version with no filed document, a document without a
 * weekly-roadmap section and a roadmap without a narrative each produce one sentence saying what the
 * read does not carry. Nothing here invents a "next activity": the plan page may not claim what the
 * scheduler will do next from a document that does not say it.
 */
import { useId } from "react";
import type { JSX } from "react";
import type { PlanVersionRead, PlanVersionSummary } from "../../api/plans";
import { APPROVAL_STATE_LABELS, minutes } from "./planLabels";
import { weeklyRoadmapSection } from "./planDocument";
import styles from "./PlanWeekPanel.module.css";

/** Sentence shown when the roadmap section is published but carries no narrative. */
const NARRATIVE_ABSENCE =
  "The weekly-roadmap section publishes no narrative, so none is written here. Its own table and " +
  "prerequisite order are shown under Weekly budget.";

/** Props of the week panel. */
export type PlanWeekPanelProps = {
  /** The displayed version's summary: the version, its state and the commitment it declared. */
  readonly summary: PlanVersionSummary;
  /** The document read for that version, which may carry the weekly roadmap. */
  readonly read: PlanVersionRead;
};

/**
 * Writes one week count as a reader expects to read it.
 * @param weekCount Number of study weeks the summary declares.
 * @returns The figure with its unit, singular when it is exactly one.
 */
function weeks(weekCount: number): string {
  return `${String(weekCount)} ${weekCount === 1 ? "week" : "weeks"}`;
}

/**
 * Writes the sentence restating the commitment the summary declared.
 *
 * The sentence prints the record's own week count, scheduled minutes and first week's capacity, so
 * it adds no pace and no per-week average the server did not publish. A record that declares no
 * capacity for its first week is stated as such rather than left out.
 * @param summary The displayed version's summary.
 * @returns The commitment sentence.
 */
function commitmentSentence(summary: PlanVersionSummary): string {
  const firstCapacity = summary.week_capacity_minutes[0] ?? null;
  const commitment =
    `This version spans ${weeks(summary.week_count)} and schedules ` +
    `${minutes(summary.scheduled_minutes)} in total.`;
  if (firstCapacity === null) {
    return (
      `${commitment} The record declares no capacity for week 1, so no capacity is stated here.`
    );
  }
  return `${commitment} Week 1 holds ${minutes(firstCapacity)}.`;
}

/**
 * Writes the sentence an absent weekly roadmap is reported with.
 * @param version The displayed version.
 * @param documentPresent Whether the read published a document at all.
 * @returns One sentence naming what the read does not carry.
 */
function roadmapAbsence(version: number, documentPresent: boolean): string {
  if (!documentPresent) {
    return (
      `No plan document is filed under version ${String(version)}, so it publishes no weekly-roadmap ` +
      "section and no guidance for the week it starts with is shown here."
    );
  }
  return (
    `The document filed under version ${String(version)} publishes no weekly-roadmap section, so no ` +
    "guidance for the week it starts with is shown here."
  );
}

/**
 * Renders the version on screen, the commitment it declared and the roadmap's own week guidance.
 * @param props The displayed summary and the document read for it.
 * @returns The opening region.
 */
export function PlanWeekPanel({ summary, read }: PlanWeekPanelProps): JSX.Element {
  const headingId = useId();
  // The contract publishes the document as optional *and* nullable, so one local settles both.
  const document = read.document ?? null;
  const roadmap = document === null ? null : weeklyRoadmapSection(document);
  const narrative = roadmap?.narrative ?? null;

  return (
    <section className={styles.panel} aria-labelledby={headingId}>
      <h2 className={styles.title} id={headingId}>
        Where this plan starts
      </h2>
      <p className={styles.state}>
        Version {summary.version} — {APPROVAL_STATE_LABELS[summary.approval_state]}.
      </p>
      <p className={styles.commitment}>{commitmentSentence(summary)}</p>
      {roadmap === null ? (
        <p className={styles.note}>{roadmapAbsence(summary.version, document !== null)}</p>
      ) : (
        <>
          <h3 className={styles.subtitle}>The week&apos;s guidance</h3>
          {narrative === null ? (
            <p className={styles.note}>{NARRATIVE_ABSENCE}</p>
          ) : (
            <p className={styles.narrative}>{narrative}</p>
          )}
        </>
      )}
    </section>
  );
}
