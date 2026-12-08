/**
 * The recorded work and stored skill evidence the path-progress read publishes, as two sections.
 *
 * The component renders the report's own members and derives nothing that reads as a result: the
 * activity, attempt and evaluation counts stay separate integers, recorded learning minutes stay
 * recorded time, and the plan's planned minutes are labelled as an estimate rather than time spent.
 * No percentage, ratio, score, completion rate or readiness figure is computed, and the completed
 * and planned activity counts are never joined into a fraction.
 *
 * **A stored skill state is evidence, not mastery.** The component states that a completed activity
 * is not a skill state and that `demonstrated` means accepted evidence under the evidence policy;
 * `needs_review` stays its own state and is never folded into `demonstrated` or `not_assessed`. The
 * read publishes no display name for a skill, so each row is named by the identifier it carries and
 * this component invents none.
 *
 * **One owning view link.** This page shows no step state, so the one link opens the path page for
 * step-level detail instead of guessing a step state from a skill state or a count.
 *
 * The two watermarks belong to different reads. This component shows neither: the path-progress
 * read's own watermark is rendered by `ProgressPage` beside this summary, so a reader is never left
 * to infer that the summary was folded at the recommendation's journal watermark.
 */
import { useId } from "react";
import type { JSX, ReactNode } from "react";
import { Link } from "react-router";
import type { ProgressReport } from "../../api/pathProgress";
import { skillEvidenceGroups } from "./progressView";
import type { SkillEvidenceGroup } from "./progressView";
import styles from "./ProgressSummary.module.css";

/** Props of the recorded-progress summary. */
export type ProgressSummaryProps = {
  /** The path-progress read's US-14 report, exactly as the route published it. */
  readonly report: ProgressReport;
};

/** Address of the page that owns step-level detail. */
const PATH_PATH = "/app/journey/path";

/**
 * Writes one minute count with its noun.
 *
 * The value is the report's exact integer minutes with no rounding, range or estimate added; the
 * label beside it decides whether the value is recorded time or planned effort.
 * @param count Whole minutes the report carries.
 * @returns The count with its singular or plural noun.
 */
function minuteCount(count: number): string {
  return count === 1 ? "1 minute" : `${String(count)} minutes`;
}

/**
 * Writes how many evidence records one skill row names.
 *
 * The number is the length of the row's own identifier list, never a judgement about the evidence.
 * @param count Number of evidence identifiers the row carries.
 * @returns The count with its singular or plural noun.
 */
function evidenceRecords(count: number): string {
  return count === 1 ? "1 evidence record" : `${String(count)} evidence records`;
}

/** Props of one labelled fact in a definition list. */
type FactRowProps = {
  /** What the fact is called, in the page's own words. */
  readonly term: string;
  /** The value exactly as the report published it. */
  readonly children: ReactNode;
};

/**
 * Renders one term and value inside the section's definition list.
 * @param props The fact's label and its reported value.
 * @returns The fact as one term-and-value pair.
 */
function FactRow({ term, children }: FactRowProps): JSX.Element {
  return (
    <div className={styles.fact}>
      <dt className={styles.factTerm}>{term}</dt>
      <dd className={styles.factValue}>{children}</dd>
    </div>
  );
}

/** Props of one stored skill state group. */
type SkillGroupProps = {
  /** The state, its label and the rows the read assigned to it. */
  readonly group: SkillEvidenceGroup;
};

/**
 * Renders one stored skill state with its rows and their evidence identifiers.
 * @param props The group to render.
 * @returns The labelled group as a list item.
 */
function SkillGroup({ group }: SkillGroupProps): JSX.Element {
  return (
    <li className={styles.group}>
      <h4 className={styles.groupTitle}>
        {group.label}: {group.rows.length} {group.rows.length === 1 ? "skill" : "skills"}
      </h4>
      <ul className={styles.skillList}>
        {group.rows.map((row) => (
          <li className={styles.skillRow} key={`${row.skill_id}:${String(row.watermark)}`}>
            {/* The read publishes no display name, so the identifier is the row's own name. */}
            <p className={styles.skillId}>
              <code>{row.skill_id}</code>
            </p>
            <p className={styles.fieldLabel}>{evidenceRecords(row.evidence_ids.length)} named</p>
            {row.evidence_ids.length === 0 ? (
              <p className={styles.none}>This row names no evidence record.</p>
            ) : (
              <ul
                className={styles.evidenceList}
                aria-label={`Evidence records named for ${row.skill_id}`}
              >
                {row.evidence_ids.map((evidenceId) => (
                  <li className={styles.evidenceId} key={evidenceId}>
                    <code>{evidenceId}</code>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </li>
  );
}

/**
 * Renders the recorded work and the stored skill evidence as two labelled sections.
 *
 * Every value comes from the report. A zero count renders as a recorded zero with one status
 * sentence, because zero is a recorded answer and not an unavailable read; the read's own absent or
 * failed states are worded by the page around this component, which never renders in them.
 * @param props The path-progress read's report.
 * @returns The "What you did" and "What your evidence supports" sections, in that order.
 */
export function ProgressSummary({ report }: ProgressSummaryProps): JSX.Element {
  const didTitleId = useId();
  const evidenceTitleId = useId();
  const groups = skillEvidenceGroups(report.skills);
  // Both counts at zero is the report's own recorded answer that no work has landed yet.
  const noRecordedWork =
    report.counts.completed_activities === 0 && report.counts.attempts === 0;

  return (
    <>
      <section className={styles.section} aria-labelledby={didTitleId}>
        <h3 className={styles.sectionTitle} id={didTitleId}>
          What you did
        </h3>
        <p className={styles.body}>
          These are the path-progress read&apos;s own recorded facts for this journey. Each count is
          a count of stored rows and each minute value is recorded time, so nothing here is a rate
          or a share of the plan&apos;s budget.
        </p>
        <dl className={styles.facts}>
          <FactRow term="Activities completed">{report.counts.completed_activities}</FactRow>
          <FactRow term="Activities planned">{report.counts.planned_activities}</FactRow>
          <FactRow term="Attempts recorded">{report.counts.attempts}</FactRow>
          <FactRow term="Accepted evaluations">{report.counts.accepted_evaluations}</FactRow>
          <FactRow term="Recorded learning time">{minuteCount(report.learned_minutes)}</FactRow>
          <FactRow term="Planned effort (estimate)">{minuteCount(report.planned_minutes)}</FactRow>
        </dl>
        {/* A recorded zero is stated as the report's answer, never as an unavailable read. */}
        {noRecordedWork ? (
          <p className={styles.status} role="status">
            The report records no completed activity or attempt yet.
          </p>
        ) : null}
        <p className={styles.note}>
          Completed and planned activities are two separate recorded facts, not a fraction of one
          another. Planned effort is the approved plan&apos;s estimate for the path, not time spent,
          and it is not a completion measure.
        </p>
      </section>
      <section className={styles.section} aria-labelledby={evidenceTitleId}>
        <h3 className={styles.sectionTitle} id={evidenceTitleId}>
          What your evidence supports
        </h3>
        <p className={styles.body}>
          One row per stored skill state this read carries, in the order the contract publishes the
          states. The read publishes no display name for a skill, so each row is named by the
          identifier it carries, and the evidence records it names are listed as the identifiers the
          read reported.
        </p>
        <p className={styles.body}>
          A completed activity is not a skill state. Demonstrated means accepted evidence met the
          threshold the evidence policy sets; needs review is its own state rather than a weak
          demonstration; and a skill with no accepted evidence stays not assessed.
        </p>
        <dl className={styles.facts}>
          <FactRow term="Demonstrated">{report.demonstrated}</FactRow>
          <FactRow term="Needs review">{report.needs_review}</FactRow>
          <FactRow term="Not assessed">{report.not_assessed}</FactRow>
        </dl>
        <p className={styles.note}>
          Those three totals are the members the read publishes. Familiar and practising have no
          published total, so they are counted by the rows their own group carries.
        </p>
        {groups.length === 0 ? (
          <p className={styles.none}>
            No stored skill state is reported for this journey yet. An absent row is not a skill
            state, and this page reads none into an assessed or unassessed result.
          </p>
        ) : (
          <ul className={styles.groupList}>
            {groups.map((group) => (
              <SkillGroup group={group} key={group.state} />
            ))}
          </ul>
        )}
        <p className={styles.note}>
          Those identifiers are the read&apos;s own record references. This page publishes no
          evidence page for them, so they stay text rather than links.
        </p>
        <p className={styles.note}>
          This page shows no step state, so it cannot say which step is done. Open the path for
          step-level detail.
        </p>
        <p className={styles.pathLinkLine}>
          <Link className={styles.link} to={PATH_PATH}>
            Open the path
          </Link>
        </p>
      </section>
    </>
  );
}
