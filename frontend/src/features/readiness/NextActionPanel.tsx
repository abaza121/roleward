import { useId } from "react";
import type { JSX } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import type { NextAction } from "../../api/readiness";
import { EvidenceLinks } from "./EvidenceLinks";
import styles from "./ReadinessPage.module.css";

/** Props of the recommendation region. */
export type NextActionPanelProps = {
  /** The one activity the runtime recommends, or null when the plan schedules nothing further. */
  readonly nextAction: NextAction | null;
  /** Anchor of each evidence identifier inside this page, passed through to the evidence list. */
  readonly anchors: ReadonlyMap<string, string>;
};

/**
 * Builds the effort sentence of one recommendation.
 *
 * The value is the activity's exact integer minutes as the report published it, with no estimate,
 * rounding or range added by the page.
 * @param minutes Whole minutes the activity commits the learner to.
 * @returns The effort with its singular or plural noun.
 */
function effort(minutes: number): string {
  return minutes === 1 ? "1 minute" : `${String(minutes)} minutes`;
}

/** Props of the scheduled recommendation body. */
type ScheduledActionProps = {
  /** The activity the runtime recommends, never null in this component. */
  readonly nextAction: NextAction;
  /** Anchor of each evidence identifier inside this page. */
  readonly anchors: ReadonlyMap<string, string>;
  /** Identifier of the region's heading, owned by the caller so one label names the region. */
  readonly titleId: string;
};

/**
 * Renders the recommendation the report carries: its title, effort, identifiers and reason.
 *
 * Every value is the recommendation's own; the reason goes through the sanitised Markdown pipeline
 * and the evidence identifiers link to the page's register. The activity identifier is shown as
 * text because this build publishes no activity page, and no control here starts the activity.
 * @param props The recommendation and the evidence anchors it needs.
 * @returns The labelled recommendation region.
 */
function ScheduledAction({ nextAction, anchors, titleId }: ScheduledActionProps): JSX.Element {
  // Title and effort come first, so the commitment is readable before the identifiers that follow.
  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Next action
      </h2>
      <h3 className={styles.actionTitle}>{nextAction.title}</h3>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Activity</dt>
          <dd className={styles.factValue}>
            <code>{nextAction.activity_id}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Time</dt>
          <dd className={styles.factValue}>{effort(nextAction.minutes)}</dd>
        </div>
      </dl>
      {/* The two identifier lists are the report's own references, each with an absent state. */}
      <p className={styles.fieldLabel}>Objectives it advances</p>
      {nextAction.objective_ids.length === 0 ? (
        <p className={styles.none}>No objective identifier is recorded for this activity.</p>
      ) : (
        <ul className={styles.identifierList} aria-label="Objectives this activity advances">
          {nextAction.objective_ids.map((objectiveId) => (
            <li className={styles.identifier} key={objectiveId}>
              <code>{objectiveId}</code>
            </li>
          ))}
        </ul>
      )}
      <p className={styles.fieldLabel}>Evidence that motivated it</p>
      <EvidenceLinks
        anchors={anchors}
        emptyMessage="No evidence identifier is recorded for this recommendation."
        evidenceIds={nextAction.evidence_ids}
        label="Evidence that motivated the next action"
      />
      <p className={styles.fieldLabel}>Reason the runtime gives</p>
      {/* The reason is the recommendation's own prose, rendered through the sanitised path. */}
      <MarkdownView markdown={nextAction.reason} />
    </section>
  );
}

/**
 * Renders the recommendation region, including the explicit state of no recommendation.
 *
 * The absent state says what the document states — the plan schedules nothing further — and
 * deliberately does not report it as readiness: an empty schedule and a demonstrated record are two
 * different facts, so the page keeps them apart instead of turning the first into the second.
 * @param props The recommendation, or null, and the evidence anchors it needs.
 * @returns The labelled recommendation region.
 */
export function NextActionPanel({ nextAction, anchors }: NextActionPanelProps): JSX.Element {
  const titleId = useId();

  if (nextAction === null) {
    return (
      <section className={styles.panel} aria-labelledby={titleId}>
        <h2 className={styles.panelTitle} id={titleId}>
          Next action
        </h2>
        <p className={styles.body}>The plan schedules nothing further.</p>
        <p className={styles.body}>
          No activity is recommended for this plan version. That is not a statement that you are
          ready: an empty schedule says nothing about what the stored records show.
        </p>
      </section>
    );
  }

  return <ScheduledAction anchors={anchors} nextAction={nextAction} titleId={titleId} />;
}
