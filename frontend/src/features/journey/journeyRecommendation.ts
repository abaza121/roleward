/*
 * The recommendation the saved-journey view leads with, derived from the two reads it performs.
 *
 * Progress publishes the recommendation — activity identifier, title, planned minutes and the
 * runtime's reason — and nothing else this page needs. The activities read publishes the approved
 * plan's own record for that activity, which is the only place the stored activity type and the
 * rubric the plan froze are stated. Both reads are inputs here; this module never folds one into the
 * other and never derives an activity, a minute figure or a rubric reference from the plan document.
 *
 * The one decision that requires both reads is whether the recommendation can be opened in Notebook:
 * an activity the activities read proves assessable (`rubric_id` and `rubric_version` both present)
 * gets the exact launch, and every other outcome gets a stated status rather than a launch promise
 * the page has not checked. A pending read is not a failure, so it has its own state and no action.
 */
import type { PlanActivityEntry } from "../../api/plans";
import type { NextActionReport } from "../../api/progress";

/**
 * Labels the stored activity types are presented with.
 *
 * The wire type is unenumerated, so this map is a presentation choice only: an unrecognised value is
 * shown with its stored word rather than replaced with a label this module invented.
 */
const ACTIVITY_TYPE_LABELS: Readonly<Record<string, string>> = {
  reading: "Reading",
  exercise: "Exercise",
  practice: "Practice",
  quiz: "Quiz",
  project: "Project",
  review: "Review",
};

/** The display facts every recommendation state carries, taken from the report alone. */
export type RecommendationFacts = {
  /** Identifier the progress report recommended; the activities read is matched against it. */
  readonly activityId: string;
  /** Approved plan version the report was folded at, and the version a launch is pinned to. */
  readonly planVersion: number;
  /** Activity title as the report published it. */
  readonly title: string;
  /** Estimated minutes the plan schedules, never elapsed time. */
  readonly minutes: number;
  /** The runtime's reason, verbatim, for recommending this activity. */
  readonly reason: string;
};

/**
 * What the saved-journey view states about the next activity.
 *
 * `none` is the report's own answer that the plan schedules nothing to continue. The four remaining
 * states carry the recommendation's display facts; only `assessable` and `unassessable` add the
 * stored activity type, because only the activities read publishes it.
 */
export type RecommendationView =
  | { readonly kind: "none" }
  | ({ readonly kind: "pending" } & RecommendationFacts)
  | ({ readonly kind: "unverified" } & RecommendationFacts)
  | ({ readonly kind: "unassessable"; readonly activityType: string } & RecommendationFacts)
  | ({ readonly kind: "assessable"; readonly activityType: string } & RecommendationFacts);

/**
 * What the activities read has answered so far.
 *
 * The page reports its query as one of these three, so the decision below never reads a React Query
 * object and never treats a pending read as a failed one.
 */
export type ActivitiesReadState =
  | { readonly kind: "pending" }
  | { readonly kind: "failed" }
  | { readonly kind: "ready"; readonly activities: readonly PlanActivityEntry[] };

/**
 * Writes one stored activity type as the label a reader expects.
 *
 * An unrecognised type keeps its own stored word: the plan decides what an activity is, and this
 * module only decides how to spell a type it already knows.
 * @param activityType The stored, unenumerated activity type string.
 * @returns The label the recommendation card presents that type with.
 */
export function activityTypeLabel(activityType: string): string {
  return ACTIVITY_TYPE_LABELS[activityType] ?? activityType;
}

/**
 * Writes the planned effort line of one recommendation.
 *
 * Minutes are the plan's estimate and are always labelled as planned, so the line can never be read
 * as time spent. The activity type is appended only when a read published it: a recommendation
 * whose plan record is still unread states its minutes alone rather than guessing a type.
 * @param minutes Estimated minutes the plan schedules for the activity.
 * @param activityType The stored activity type, or null while no read has published one.
 * @returns The effort sentence, for example `50 min planned · Exercise`.
 */
export function plannedEffortLine(minutes: number, activityType: string | null): string {
  const planned = `${String(minutes)} min planned`;
  return activityType === null ? planned : `${planned} · ${activityTypeLabel(activityType)}`;
}

/**
 * Reports whether a published rubric reference names a rubric.
 *
 * The read publishes `null` for both members of an activity it froze no rubric for, and an empty
 * string would name nothing, so both are refused here rather than defaulted into a value the server
 * never published.
 * @param value Rubric identifier or version as the document carried it.
 * @returns True when the value may be named as the activity's frozen rubric.
 */
function isFrozenRubric(value: string | null | undefined): value is string {
  return typeof value === "string" && value.trim() !== "";
}

/**
 * Reports whether one scheduled activity carries the rubric its lesson would be judged against.
 *
 * Both members must be present: the read publishes them together, and an identifier without the
 * version beside it would name a rubric Notebook could not open.
 * @param activity One entry the activities read published.
 * @returns True when Notebook has an assessed lesson for the activity.
 */
function hasFrozenRubric(activity: PlanActivityEntry): boolean {
  return isFrozenRubric(activity.rubric_id) && isFrozenRubric(activity.rubric_version);
}

/**
 * Chooses the state the recommendation card renders.
 *
 * Identity is the report's `activity_id` matched against the activities read, compared with nothing
 * else: the entry's title, minutes and objectives are display facts and never decide which activity
 * was recommended. A report with no recommendation is the route's own answer, so it is `none`
 * rather than a failure. A pending activities read is `pending`; a failed one, or one whose document
 * does not schedule the recommended activity, is `unverified` — no launch is offered for an
 * activity this page could not check against the approved plan.
 * @param report The progress report the journey read returned.
 * @param activities What the activities read has answered for the report's own plan version.
 * @returns The recommendation view, with display facts copied from the reads and never derived.
 */
export function recommendationView(
  report: NextActionReport,
  activities: ActivitiesReadState,
): RecommendationView {
  const next = report.next_action ?? null;
  if (next === null) {
    // The route states that nothing in the approved plan is schedulable, which is not an error.
    return { kind: "none" };
  }

  const facts: RecommendationFacts = {
    activityId: next.activity_id,
    planVersion: report.plan_version,
    title: next.title,
    minutes: next.minutes,
    reason: next.reason,
  };

  // A read still in flight has answered nothing, so the card can neither verify nor refuse yet.
  if (activities.kind === "pending") {
    return { kind: "pending", ...facts };
  }
  if (activities.kind === "failed") {
    return { kind: "unverified", ...facts };
  }

  const scheduled = activities.activities.find(
    (entry) => entry.activity_id === facts.activityId,
  );
  // A document that no longer schedules the recommended activity is treated exactly like a failed
  // read: the recommendation cannot be proven against the plan the report named.
  if (scheduled === undefined) {
    return { kind: "unverified", ...facts };
  }

  return hasFrozenRubric(scheduled)
    ? { kind: "assessable", ...facts, activityType: scheduled.activity_type }
    : { kind: "unassessable", ...facts, activityType: scheduled.activity_type };
}
