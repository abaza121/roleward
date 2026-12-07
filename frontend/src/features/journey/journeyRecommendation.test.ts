import { describe, expect, it } from "vitest";
import type { PlanActivitiesDocument, PlanActivityEntry } from "../../api/plans";
import type { NextActionReport } from "../../api/progress";
import {
  activityTypeLabel,
  plannedEffortLine,
  recommendationView,
} from "./journeyRecommendation";
import type { ActivitiesReadState } from "./journeyRecommendation";

/**
 * Unit tests for the recommendation decision.
 *
 * These cases prove the one rule the Journey page cannot get from a read alone: which activity the
 * report recommended is decided by its identifier, what the activity is comes from the plan's own
 * record, and every outcome that cannot be proven is stated rather than turned into a launch. The
 * fixtures are synthetic and no request is made.
 */

/** Identifier of the activity the report recommends. */
const ACTIVITY_ID = "activity:01a24276-7a00-7000-8000-000000000001";

/** Identifier of another activity the same plan schedules. */
const OTHER_ACTIVITY_ID = "activity:01a24276-7a00-7000-8000-000000000002";

/** Approved plan version both reads are pinned to. */
const PLAN_VERSION = 3;

/** The one recommendation the progress route publishes. */
function report(overrides: Partial<NextActionReport> = {}): NextActionReport {
  return {
    schema_version: 1,
    plan_id: "plan:01a24276-7900-7000-8000-000000000001",
    plan_version: PLAN_VERSION,
    watermark: 11,
    next_action: {
      schema_version: 1,
      activity_id: ACTIVITY_ID,
      title: "Review one stored passage before publishing",
      minutes: 50,
      reason: "It is the next schedulable activity for this objective, and it is not completed.",
      objective_ids: [],
      evidence_ids: [],
    },
    ...overrides,
  };
}

/**
 * Builds one scheduled activity as the activities read publishes it.
 * @param overrides Members to replace in the default entry.
 * @returns The plan's own record of one activity.
 */
function activityEntry(overrides: Partial<PlanActivityEntry> = {}): PlanActivityEntry {
  return {
    schema_version: 1,
    activity_id: ACTIVITY_ID,
    week: 1,
    title: "Review one stored passage before publishing",
    activity_type: "exercise",
    objective_ids: [],
    minutes: 50,
    deliverable: "One paragraph that names the passage it rests on.",
    depends_on: [],
    rationale: "It is the next schedulable activity.",
    rubric_id: "rubric:fixture-review",
    rubric_version: "rubric:v3",
    ...overrides,
  };
}

/**
 * Wraps one or more entries in the document the activities read returns.
 * @param activities The plan's scheduled activities, in plan order.
 * @returns The activities document.
 */
function activitiesDocument(
  ...activities: readonly PlanActivityEntry[]
): PlanActivitiesDocument {
  return {
    schema_version: 1,
    plan_id: "plan:01a24276-7900-7000-8000-000000000001",
    plan_version: PLAN_VERSION,
    activities: [...activities],
  };
}

/**
 * Builds the settled activities read one case passes to the decision.
 * @param activities The plan's scheduled activities, in plan order.
 * @returns The ready state of the activities read.
 */
function ready(...activities: readonly PlanActivityEntry[]): ActivitiesReadState {
  return { kind: "ready", activities: activitiesDocument(...activities).activities };
}

describe("recommendationView", () => {
  it("states an assessable activity with the report's facts and the plan's own type", () => {
    // Act
    const view = recommendationView(report(), ready(activityEntry()));

    // Assert: identity, minutes and reason came from the report; the type from the plan's record.
    expect(view).toEqual({
      kind: "assessable",
      activityId: ACTIVITY_ID,
      planVersion: PLAN_VERSION,
      title: "Review one stored passage before publishing",
      minutes: 50,
      reason: "It is the next schedulable activity for this objective, and it is not completed.",
      activityType: "exercise",
    });
  });

  it("keeps the plan record's minutes out of the recommendation's planned time", () => {
    // Arrange: the plan's entry states a different estimate from the report it belongs to.
    const view = recommendationView(report(), ready(activityEntry({ minutes: 999 })));

    // Assert: the planned time is the report's own figure, never a second read's.
    expect(view.kind).toBe("assessable");
    expect("minutes" in view ? view.minutes : null).toBe(50);
  });

  it("does not accept an activity the plan document does not schedule, even at the same title", () => {
    // Arrange: the entry repeats the recommended title but carries another identifier.
    const view = recommendationView(
      report(),
      ready(activityEntry({ activity_id: OTHER_ACTIVITY_ID })),
    );

    // Assert: identity is the identifier alone, so the recommendation is unverified.
    expect(view.kind).toBe("unverified");
    expect("activityType" in view).toBe(false);
  });

  it("states the reading outcome when the plan froze no rubric for the recommended activity", () => {
    // Arrange: a reading activity is published with both rubric members absent.
    const view = recommendationView(
      report(),
      ready(activityEntry({ activity_type: "reading", rubric_id: null, rubric_version: null })),
    );

    // Assert: the card can state the stored type and that no assessed lesson exists.
    expect(view.kind).toBe("unassessable");
    expect("activityType" in view ? view.activityType : null).toBe("reading");
  });

  it("treats a failed activities read as an unverified recommendation", () => {
    // Act
    const view = recommendationView(report(), { kind: "failed" });

    // Assert
    expect(view.kind).toBe("unverified");
  });

  it("states that verification is pending while the activities read is in flight", () => {
    // Act
    const view = recommendationView(report(), { kind: "pending" });

    // Assert: the report's facts are shown, and the decision claims no verdict yet.
    expect(view.kind).toBe("pending");
    expect("activityType" in view).toBe(false);
    expect("title" in view ? view.title : null).toBe(
      "Review one stored passage before publishing",
    );
  });

  it("states that nothing is scheduled when the report recommends no activity", () => {
    // Arrange: the route answered a report with no recommendation at all.
    const withoutRecommendation: NextActionReport = {
      schema_version: 1,
      plan_id: "plan:01a24276-7900-7000-8000-000000000001",
      plan_version: PLAN_VERSION,
      watermark: 11,
      next_action: null,
    };

    // Act
    const view = recommendationView(withoutRecommendation, ready(activityEntry()));

    // Assert
    expect(view).toEqual({ kind: "none" });
  });
});

describe("plannedEffortLine", () => {
  it("labels the report's minutes as planned and the plan's stored type beside them", () => {
    expect(plannedEffortLine(50, "exercise")).toBe("50 min planned · Exercise");
  });

  it("states the planned minutes alone while no read has published a type", () => {
    expect(plannedEffortLine(50, null)).toBe("50 min planned");
  });

  it("keeps an unrecognised stored type as its own word", () => {
    expect(activityTypeLabel("capstone")).toBe("capstone");
    expect(plannedEffortLine(20, "capstone")).toBe("20 min planned · capstone");
  });
});
