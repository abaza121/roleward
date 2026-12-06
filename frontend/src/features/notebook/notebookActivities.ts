/**
 * The plan's scheduled activities as the notebook page decides which one it can teach.
 *
 * The page cannot teach every activity the plan schedules: the lesson route refuses an activity the
 * plan generation froze no rubric for (`422 INVALID_DOCUMENT`), and a reading activity is one of
 * those by design. This module therefore reads the published rubric references and picks, in this
 * order, an activity that can be taught and judged:
 *
 * 1. the activity the learner explicitly opened, when it carries a rubric;
 * 2. the activity the runtime recommended next, when it carries one;
 * 3. the first activity in plan order that carries one;
 * 4. nothing, which the page announces instead of materialising a lesson for a reading activity.
 *
 * An activity's rubric identifier and version are the values the activities read published for it.
 * Nothing here constructs a rubric, defaults a version or reuses another activity's: when either
 * member is absent the activity is simply not assessable, which is why the plan read remains the
 * only authority on what can be taught. Activity order, type, week and minutes are likewise the
 * read's own values — this module only labels them for a reader.
 */
import type { PlanActivityEntry } from "../../api/plans";

/** A scheduled activity the read published with both members of the rubric frozen for it. */
export type AssessableActivity = PlanActivityEntry & {
  /** Rubric identifier the read published, never one this module made up. */
  readonly rubric_id: string;
  /** Rubric version the read published beside that identifier. */
  readonly rubric_version: string;
};

/** The rubric reference the activities read published for one scheduled activity. */
export type RubricReference = {
  /** Rubric identifier the read published, copied and never defaulted. */
  readonly id: string;
  /** Rubric version the read published beside it, copied and never defaulted. */
  readonly version: string;
};

/**
 * Writes the accessible name of the control that opens one activity.
 *
 * The name carries the activity's own title, so a list of these controls is distinguishable by the
 * activity it would open rather than by its position in the list.
 * @param title The stored activity title the read published.
 * @returns The label the control that opens this activity is named with.
 */
export function openActivityLabel(title: string): string {
  return `Open ${title}`;
}

/**
 * Reads the rubric reference one scheduled activity publishes, or null when it froze none.
 *
 * The two members are copied from the read as they are: an activity the plan generation froze no
 * rubric for is not given one here, which is what keeps a reading activity unteachable rather than
 * quietly judged against a neighbour's rubric.
 * @param activity One entry the activities read published.
 * @returns The reference the read published, or null when the activity carries no rubric.
 */
export function rubricReference(activity: PlanActivityEntry): RubricReference | null {
  if (!isAssessableActivity(activity)) {
    return null;
  }
  return { id: activity.rubric_id, version: activity.rubric_version };
}

/** Arguments of the one selection this page performs. */
export type ActivitySelectionOptions = {
  /** Every scheduled activity the read published, in its plan order. */
  readonly activities: readonly PlanActivityEntry[];
  /** Identifier the progress report recommended, or null when it recommended none. */
  readonly recommendationActivityId: string | null;
  /** Activity the learner explicitly opened, or null when the page chooses by the rule. */
  readonly preferredActivityId: string | null;
};

/** Labels the stored activity types are presented with; an unknown type keeps its own word. */
const ACTIVITY_TYPE_LABELS: Readonly<Record<string, string>> = {
  reading: "Reading",
  exercise: "Exercise",
  practice: "Practice",
  quiz: "Quiz",
  project: "Project",
  review: "Review",
};

/**
 * Reports whether a published rubric member names a rubric.
 *
 * The activities read publishes `null` for both members of an activity it froze no rubric for, and
 * an empty string would name nothing. Both are refused here rather than defaulted into a value the
 * server never published.
 * @param value Rubric identifier or version as the document carried it.
 * @returns True when the value may be named as the activity's rubric.
 */
function isFrozenRubric(value: string | null | undefined): value is string {
  return typeof value === "string" && value.trim() !== "";
}

/**
 * Reports whether one scheduled activity carries the rubric its lesson would be judged against.
 *
 * Both members must be present: the read publishes them together, and an identifier without the
 * version beside it would name a rubric the page could not honestly show.
 * @param activity One entry the activities read published.
 * @returns True when the activity may be taught and assessed.
 */
export function isAssessableActivity(activity: PlanActivityEntry): activity is AssessableActivity {
  return isFrozenRubric(activity.rubric_id) && isFrozenRubric(activity.rubric_version);
}

/**
 * Writes one stored activity type as the label a reader expects.
 *
 * The type is unenumerated on the wire, so an unrecognised value is shown as the stored word rather
 * than replaced with a label this page invented.
 * @param activityType The stored, unenumerated activity type string.
 * @returns The label the list presents that type with.
 */
export function activityTypeLabel(activityType: string): string {
  return ACTIVITY_TYPE_LABELS[activityType] ?? activityType;
}

/**
 * Reports whether one activity type is the plan's word for reading.
 * @param activityType The stored, unenumerated activity type string.
 * @returns True when the activity is a reading activity, which no lesson is materialised for.
 */
export function isReadingActivity(activityType: string): boolean {
  return activityType === "reading";
}

/**
 * Writes one minute figure with its unit, as the activity list states the effort.
 * @param minutes Whole minutes the plan scheduled, as the read published them.
 * @returns The figure with its unit, singular when it is exactly one.
 */
export function minutesLabel(minutes: number): string {
  return `${String(minutes)} ${minutes === 1 ? "minute" : "minutes"}`;
}

/**
 * Chooses the activity the page can teach from the plan's own schedule.
 *
 * The learner's explicit pick is honoured only when the read proves it assessable, so a pick this
 * page cannot teach falls through to the recommendation and then to plan order rather than
 * materialising a lesson the lesson route would refuse.
 * @param options The read's activities, the recommendation and the learner's pick.
 * @returns The chosen activity, or null when no scheduled activity carries a rubric.
 */
export function selectPlanActivity(
  options: ActivitySelectionOptions,
): AssessableActivity | null {
  // The rubric reference is the only evidence that an activity can be taught, so every candidate
  // is re-proved from the read rather than trusted because the learner or the report named it.
  const assessable = options.activities.filter(isAssessableActivity);

  // 1. The learner's own pick, when the read proves it assessable.
  const preferred =
    options.preferredActivityId === null
      ? undefined
      : assessable.find((entry) => entry.activity_id === options.preferredActivityId);
  if (preferred !== undefined) {
    return preferred;
  }

  // 2. The runtime's recommendation, when it is one of the activities that carries a rubric.
  const recommended =
    options.recommendationActivityId === null
      ? undefined
      : assessable.find((entry) => entry.activity_id === options.recommendationActivityId);
  if (recommended !== undefined) {
    return recommended;
  }

  // 3. The first activity in plan order that carries one, or 4. nothing at all.
  return assessable[0] ?? null;
}
