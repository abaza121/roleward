/**
 * Unit tests for the notebook page's activity selection and its presentation labels.
 *
 * The page's component tests prove the three states a learner sees; this suite proves the rule
 * itself, including the branch the page cannot reach through its own controls — a learner's pick
 * that the plan read does not prove assessable. Every value is synthetic: identifiers are invented
 * and the entries are shaped as the activities read publishes them.
 */
import { describe, expect, it } from "vitest";
import type { PlanActivityEntry } from "../../api/plans";
import {
  activityTypeLabel,
  isAssessableActivity,
  isReadingActivity,
  minutesLabel,
  rubricReference,
  selectPlanActivity,
} from "./notebookActivities";

/** Activity that carries the rubric frozen for it. */
const ASSESSABLE_ID = "activity:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Activity the plan froze no rubric for, as a reading activity is published. */
const READING_ID = "activity:0190f3a0-1100-7000-8000-abcdefabcdef";

/** Second assessable activity, scheduled later in the plan's own order. */
const LATER_ID = "activity:0190f3a0-1200-7000-8000-abcdefabcdef";

/** An identifier the read never published. */
const UNKNOWN_ID = "activity:0190f3a0-1300-7000-8000-abcdefabcdef";

/**
 * Builds one scheduled activity as the read publishes it.
 * @param overrides Members to replace in the default assessable entry.
 * @returns The activity entry.
 */
function entry(overrides: Partial<PlanActivityEntry> = {}): PlanActivityEntry {
  return {
    schema_version: 1,
    activity_id: ASSESSABLE_ID,
    week: 1,
    title: "Synthetic activity",
    activity_type: "exercise",
    objective_ids: ["objective:0190f3a0-2000-7000-8000-abcdefabcdef"],
    minutes: 45,
    deliverable: "One paragraph.",
    depends_on: [],
    rationale: "It is the next schedulable activity.",
    rubric_id: "rubric:synthetic-recording",
    rubric_version: "rubric:v1",
    ...overrides,
  };
}

/** The reading activity, published without either member of a rubric. */
const READING: PlanActivityEntry = entry({
  activity_id: READING_ID,
  activity_type: "reading",
  rubric_id: null,
  rubric_version: null,
});

/** The assessable activity scheduled after the reading one. */
const ASSESSABLE: PlanActivityEntry = entry({});

/** The second assessable activity, scheduled after both. */
const LATER: PlanActivityEntry = entry({
  activity_id: LATER_ID,
  rubric_id: "rubric:synthetic-project",
  rubric_version: "rubric:v2",
});

describe("selectPlanActivity", () => {
  it("teaches the recommended activity when the read proves it assessable", () => {
    const chosen = selectPlanActivity({
      activities: [READING, ASSESSABLE, LATER],
      recommendationActivityId: ASSESSABLE_ID,
      preferredActivityId: null,
    });
    expect(chosen?.activity_id).toBe(ASSESSABLE_ID);
  });

  it("falls through to the first assessable activity in plan order", () => {
    // The runtime recommended a reading activity, which no lesson can be materialised for.
    const chosen = selectPlanActivity({
      activities: [READING, ASSESSABLE, LATER],
      recommendationActivityId: READING_ID,
      preferredActivityId: null,
    });
    expect(chosen?.activity_id).toBe(ASSESSABLE_ID);
  });

  it("honours the learner's pick when the read proves it assessable", () => {
    const chosen = selectPlanActivity({
      activities: [READING, ASSESSABLE, LATER],
      recommendationActivityId: ASSESSABLE_ID,
      preferredActivityId: LATER_ID,
    });
    expect(chosen?.activity_id).toBe(LATER_ID);
  });

  it("ignores a pick the read does not prove assessable", () => {
    // A reading activity and an identifier the read never published both fall through the rule.
    const readingPick = selectPlanActivity({
      activities: [READING, ASSESSABLE, LATER],
      recommendationActivityId: ASSESSABLE_ID,
      preferredActivityId: READING_ID,
    });
    expect(readingPick?.activity_id).toBe(ASSESSABLE_ID);

    const unknownPick = selectPlanActivity({
      activities: [READING, ASSESSABLE, LATER],
      recommendationActivityId: ASSESSABLE_ID,
      preferredActivityId: UNKNOWN_ID,
    });
    expect(unknownPick?.activity_id).toBe(ASSESSABLE_ID);
  });

  it("chooses nothing when no scheduled activity carries both rubric members", () => {
    const noRubric = selectPlanActivity({
      activities: [READING],
      recommendationActivityId: READING_ID,
      preferredActivityId: null,
    });
    expect(noRubric).toBeNull();

    // A half-published reference is not a rubric either: the version beside the identifier is
    // missing, so the page refuses the activity rather than naming a version the read did not.
    const halfRubric = selectPlanActivity({
      activities: [entry({ rubric_version: null })],
      recommendationActivityId: null,
      preferredActivityId: null,
    });
    expect(halfRubric).toBeNull();

    // Nor is a reference that names nothing.
    const emptyRubric = selectPlanActivity({
      activities: [entry({ rubric_id: "", rubric_version: "" })],
      recommendationActivityId: null,
      preferredActivityId: null,
    });
    expect(emptyRubric).toBeNull();
  });

  it("states the rubric the read published, and none for a reading activity", () => {
    expect(rubricReference(ASSESSABLE)).toEqual({
      id: "rubric:synthetic-recording",
      version: "rubric:v1",
    });
    expect(rubricReference(READING)).toBeNull();
    expect(isAssessableActivity(READING)).toBe(false);
    expect(isAssessableActivity(ASSESSABLE)).toBe(true);
  });
});

describe("activity presentation labels", () => {
  it("labels the stored types, and keeps an unknown type's own word", () => {
    expect(activityTypeLabel("reading")).toBe("Reading");
    expect(activityTypeLabel("project")).toBe("Project");
    expect(activityTypeLabel("capstone")).toBe("capstone");
    expect(isReadingActivity("reading")).toBe(true);
    expect(isReadingActivity("exercise")).toBe(false);
  });

  it("writes the effort with its unit, singular at one minute", () => {
    expect(minutesLabel(45)).toBe("45 minutes");
    expect(minutesLabel(1)).toBe("1 minute");
  });
});
