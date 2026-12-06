/**
 * The notebook page's list of the plan's scheduled activities, and the one control that opens
 * another of them.
 *
 * The page bootstraps from an activity the plan read proved assessable, and this panel states
 * which one that is: the list is the read's own order, annotated with each activity's stored type,
 * week and effort, whether the plan froze a rubric for it, and whether the runtime recommended it.
 *
 * A reading activity is described as one and offers no lesson control, because the lesson route
 * refuses an activity with no frozen rubric. Only an assessable activity that is not already being
 * taught gets the control, and the control is disabled while a request is in flight so a second
 * chain cannot be started behind the first.
 *
 * Nothing here decides what is assessable: the rubric reference is read from the activities
 * document, and an activity without one is presented as unteachable rather than given a neighbour's.
 */
import { useId } from "react";
import type { JSX } from "react";
import type { PlanActivityEntry } from "../../api/plans";
import {
  activityTypeLabel,
  isReadingActivity,
  minutesLabel,
  openActivityLabel,
  rubricReference,
} from "./notebookActivities";
import type { PlanActivitiesView } from "./useNotebookBootstrap";
import styles from "./NotebookPage.module.css";

/** Props of the plan's activity list. */
export type PlanActivitiesPanelProps = {
  /** The activities read, the activity it chose and the one the runtime recommended. */
  readonly plan: PlanActivitiesView;
  /** True while the bootstrap waits on a request, so no second chain is started. */
  readonly busy: boolean;
  /** Opens the activity the learner picked; the bootstrap re-reads and re-runs the chain for it. */
  readonly onChoose: (activityId: string) => void;
};

/** Props of one row in the activity list. */
type ActivityRowProps = {
  /** One scheduled activity as the plan read published it. */
  readonly activity: PlanActivityEntry;
  /** The read, the chosen activity and the recommendation the row is annotated from. */
  readonly view: PlanActivitiesView;
  /** True while the bootstrap waits on a request. */
  readonly busy: boolean;
  /** Opens the activity the learner picked. */
  readonly onChoose: (activityId: string) => void;
};

/**
 * Renders one scheduled activity with its stored facts and the control that opens it.
 *
 * The row states the read's own title, type, week and minutes. A row the plan froze a rubric for
 * names that rubric identifier and version as the read published them; a row without one says it
 * cannot be taught, and a reading activity says it is one so the missing lesson control has a
 * stated reason rather than looking broken.
 * @param props The activity, the view it is presented in, the busy flag and the open action.
 * @returns One item of the activity list.
 */
function ActivityRow({ activity, view, busy, onChoose }: ActivityRowProps): JSX.Element {
  const chosen = view.chosen !== null && view.chosen.activity_id === activity.activity_id;
  const recommended = view.recommendedActivityId === activity.activity_id;
  const reference = rubricReference(activity);

  return (
    <li className={styles.activity}>
      <div className={styles.activityHeader}>
        <h3 className={styles.subtitle}>{activity.title}</h3>
        <span className={styles.badge}>{activityTypeLabel(activity.activity_type)}</span>
        {reference === null ? (
          <span className={styles.badge}>Not assessable</span>
        ) : (
          <span className={styles.badge}>Assessable</span>
        )}
        {chosen ? <span className={styles.badge}>This page teaches it</span> : null}
      </div>
      <p className={styles.hint}>
        Week {String(activity.week)} · {minutesLabel(activity.minutes)} · stored type{" "}
        <span className={styles.mono}>{activity.activity_type}</span>
      </p>
      {recommended ? (
        <p className={styles.statusLine}>The runtime recommended this activity next.</p>
      ) : null}
      {/* An activity with no rubric is stated as unteachable instead of being offered a lesson. */}
      {reference === null ? (
        <p className={styles.statusLine}>
          {isReadingActivity(activity.activity_type)
            ? "This is a reading activity: the plan froze no rubric for it, so this page materialises no lesson and offers no lesson control."
            : "The plan froze no rubric for this activity, so no lesson can be taught or judged for it."}
        </p>
      ) : (
        <p className={styles.statusLine}>
          The plan froze <span className={styles.mono}>{reference.id}</span> at version{" "}
          <span className={styles.mono}>{reference.version}</span> for this activity.
        </p>
      )}
      {/* The chain already teaches the chosen one, so only another assessable activity is offered. */}
      {reference !== null && !chosen ? (
        <button
          className={styles.button}
          disabled={busy}
          onClick={() => onChoose(activity.activity_id)}
          type="button"
        >
          {openActivityLabel(activity.title)}
        </button>
      ) : null}
      {chosen ? (
        <p className={styles.hint}>
          The pack, lesson and session below are this activity&rsquo;s, read for its own objective.
        </p>
      ) : null}
    </li>
  );
}

/**
 * Renders the plan's scheduled activities, the one this page teaches and the way to open another.
 *
 * The list is not a second source of truth: the order, titles, types, weeks, minutes and rubric
 * references are the activities document's own values, and the panel holds no state of its own.
 * @param props The read and chosen activity, the busy flag and the open action.
 * @returns The labelled plan-activities region.
 */
export function PlanActivitiesPanel({ plan, busy, onChoose }: PlanActivitiesPanelProps): JSX.Element {
  const titleId = useId();
  const count = plan.document.activities.length;

  return (
    <section className={styles.region} aria-labelledby={titleId}>
      <div className={styles.regionHeader}>
        <h2 className={styles.regionTitle} id={titleId}>
          Plan activities
        </h2>
        <p className={styles.regionLede}>
          The plan at version {String(plan.document.plan_version)} schedules {count}{" "}
          {count === 1 ? "activity" : "activities"} in its own order. This page teaches the activity
          marked, and only an activity the plan froze a rubric for can be taught and judged, so a
          reading activity is described as one and offers no lesson control.
        </p>
      </div>
      <ul className={styles.activityList}>
        {plan.document.activities.map((activity) => (
          <ActivityRow
            activity={activity}
            busy={busy}
            key={activity.activity_id}
            onChoose={onChoose}
            view={plan}
          />
        ))}
      </ul>
    </section>
  );
}
