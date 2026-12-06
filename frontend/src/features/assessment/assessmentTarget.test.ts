/**
 * Target-validator tests.
 *
 * Every fixture is synthetic: invented identifiers, an invented rubric about explaining a technical
 * decision, and no real learner, employer or source. The tests prove the validator's contract rather
 * than its implementation: a valid state is rebuilt member by member, and every single malformed
 * member rejects the whole target so the page can never render a partly populated rubric or fill a
 * version with a default.
 */
import { describe, expect, it } from "vitest";
import { mismatchesWithMaterial, readAssessmentTarget } from "./assessmentTarget";
import type { AssessmentTarget } from "./assessmentTarget";

/** Synthetic journey identifier the fixtures scope. */
const JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Synthetic activity identifier the fixtures answer. */
const ACTIVITY_ID = "activity:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Synthetic session identifier, used only to prove that a null session is also accepted. */
const SESSION_ID = "session:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Synthetic pack identifier the fixtures pin. */
const PACK_ID = "pack:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Synthetic rubric identifier the fixtures judge against. */
const RUBRIC_ID = "rubric:explain-a-decision";

/** Rubric revision the fixtures freeze. */
const RUBRIC_VERSION = "2026-12-01.1";

/** Lesson version the fixtures freeze. */
const LESSON_VERSION = 3;

/** One valid criterion, with each flag in its own value so every member is proved. */
const CRITERION = {
  schema_version: 1,
  id: "rubric:state-the-goal",
  statement: "State the goal the decision serves.",
  observable_evidence: "One sentence naming the outcome the change is for.",
  required: true,
  critical: false,
} as const;

/** The valid target every case derives from, so one malformed member can be isolated. */
const TARGET = {
  journeyId: JOURNEY_ID,
  activityId: ACTIVITY_ID,
  sessionId: SESSION_ID,
  lessonVersion: LESSON_VERSION,
  pack: { packId: PACK_ID, version: 2 },
  rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION, criteria: [CRITERION] },
} as const;

/**
 * Builds one untrusted state from the valid target with a replacement for a top-level member.
 * @param overrides Members to replace; a `undefined` value removes the member.
 * @returns The untrusted state a router entry could carry.
 */
function stateWith(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return { ...TARGET, ...overrides };
}

describe("readAssessmentTarget", () => {
  it("rebuilds a valid target with every member it proved", () => {
    // Act
    const parsed: AssessmentTarget | null = readAssessmentTarget(stateWith());

    // Assert
    expect(parsed).toEqual({
      journeyId: JOURNEY_ID,
      activityId: ACTIVITY_ID,
      sessionId: SESSION_ID,
      lessonVersion: LESSON_VERSION,
      pack: { packId: PACK_ID, version: 2 },
      rubric: {
        id: RUBRIC_ID,
        version: RUBRIC_VERSION,
        criteria: [
          {
            schema_version: 1,
            id: CRITERION.id,
            statement: CRITERION.statement,
            observable_evidence: CRITERION.observable_evidence,
            required: true,
            critical: false,
          },
        ],
      },
    });
  });

  it("accepts a null session, which states that the lesson ran outside one", () => {
    // Act
    const parsed = readAssessmentTarget(stateWith({ sessionId: null }));

    // Assert
    expect(parsed?.sessionId).toBeNull();
    expect(parsed?.lessonVersion).toBe(LESSON_VERSION);
  });

  it("rejects a state that is not an object at all", () => {
    // Assert: a direct visit, a string and an array all fail as a whole.
    expect(readAssessmentTarget(undefined)).toBeNull();
    expect(readAssessmentTarget(null)).toBeNull();
    expect(readAssessmentTarget("journey:somewhere")).toBeNull();
    expect(readAssessmentTarget([TARGET])).toBeNull();
  });

  it("rejects a missing or empty scope identifier", () => {
    // Assert
    expect(readAssessmentTarget(stateWith({ journeyId: undefined }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ journeyId: "" }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ activityId: 42 }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ sessionId: 7 }))).toBeNull();
  });

  it("rejects a lesson version that is not a whole positive number", () => {
    // Assert: no default or coercion is applied to a version.
    expect(readAssessmentTarget(stateWith({ lessonVersion: 0 }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ lessonVersion: 1.5 }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ lessonVersion: "3" }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ lessonVersion: undefined }))).toBeNull();
  });

  it("rejects a pack without an identifier or a usable version", () => {
    // Assert
    expect(readAssessmentTarget(stateWith({ pack: null }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ pack: { packId: PACK_ID } }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ pack: { packId: "", version: 2 } }))).toBeNull();
    expect(readAssessmentTarget(stateWith({ pack: { packId: PACK_ID, version: 0 } }))).toBeNull();
  });

  it("rejects a rubric with no criterion, because nothing could be judged", () => {
    // Assert
    expect(
      readAssessmentTarget(
        stateWith({ rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION, criteria: [] } }),
      ),
    ).toBeNull();
    expect(
      readAssessmentTarget(stateWith({ rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION } })),
    ).toBeNull();
  });

  it("rejects a criterion whose statement, evidence or flags are absent", () => {
    // Assert: the flags are members of the record, not optional hints.
    const incomplete = { ...CRITERION, observable_evidence: "" };
    expect(
      readAssessmentTarget(
        stateWith({
          rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION, criteria: [incomplete] },
        }),
      ),
    ).toBeNull();
    const requiredMissing = { ...CRITERION, required: "true" };
    expect(
      readAssessmentTarget(
        stateWith({
          rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION, criteria: [requiredMissing] },
        }),
      ),
    ).toBeNull();
    const criticalMissing = { ...CRITERION, critical: undefined };
    expect(
      readAssessmentTarget(
        stateWith({
          rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION, criteria: [criticalMissing] },
        }),
      ),
    ).toBeNull();
  });

  it("rejects a rubric that repeats a criterion identifier", () => {
    // Assert: the judgement joins results to criteria by that identifier, so a duplicate is invalid.
    expect(
      readAssessmentTarget(
        stateWith({
          rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION, criteria: [CRITERION, CRITERION] },
        }),
      ),
    ).toBeNull();
  });
});

describe("mismatchesWithMaterial", () => {
  it("reports nothing when the stored record names the same frozen material", () => {
    // Arrange
    const target: AssessmentTarget = {
      journeyId: JOURNEY_ID,
      activityId: ACTIVITY_ID,
      sessionId: null,
      lessonVersion: LESSON_VERSION,
      pack: { packId: PACK_ID, version: 2 },
      rubric: {
        id: RUBRIC_ID,
        version: RUBRIC_VERSION,
        criteria: [
          {
            schema_version: 1,
            id: CRITERION.id,
            statement: CRITERION.statement,
            observable_evidence: CRITERION.observable_evidence,
            required: true,
            critical: false,
          },
        ],
      },
    };

    // Act
    const matches = mismatchesWithMaterial(target, {
      activityId: ACTIVITY_ID,
      lessonVersion: LESSON_VERSION,
      rubricId: RUBRIC_ID,
      rubricVersion: RUBRIC_VERSION,
    });

    // Assert
    expect(matches).toEqual([]);
  });

  it("reports each disagreeing fact with both values, in the order it renders them", () => {
    // Arrange
    const target: AssessmentTarget = {
      journeyId: JOURNEY_ID,
      activityId: ACTIVITY_ID,
      sessionId: null,
      lessonVersion: LESSON_VERSION,
      pack: { packId: PACK_ID, version: 2 },
      rubric: {
        id: RUBRIC_ID,
        version: RUBRIC_VERSION,
        criteria: [
          {
            schema_version: 1,
            id: CRITERION.id,
            statement: CRITERION.statement,
            observable_evidence: CRITERION.observable_evidence,
            required: true,
            critical: false,
          },
        ],
      },
    };

    // Act
    const matches = mismatchesWithMaterial(target, {
      activityId: "activity:another",
      lessonVersion: LESSON_VERSION + 1,
      rubricId: "rubric:another",
      rubricVersion: "2026-12-02.1",
    });

    // Assert
    expect(matches.map((match) => match.field)).toEqual([
      "activity",
      "lesson_version",
      "rubric_id",
      "rubric_version",
    ]);
    expect(matches[1]).toEqual({
      field: "lesson_version",
      label: "Lesson version",
      target: String(LESSON_VERSION),
      stored: String(LESSON_VERSION + 1),
    });
  });

  it("does not invent a difference when the stored record names no lesson version", () => {
    // Arrange
    const target: AssessmentTarget = {
      journeyId: JOURNEY_ID,
      activityId: ACTIVITY_ID,
      sessionId: null,
      lessonVersion: LESSON_VERSION,
      pack: { packId: PACK_ID, version: 2 },
      rubric: {
        id: RUBRIC_ID,
        version: RUBRIC_VERSION,
        criteria: [
          {
            schema_version: 1,
            id: CRITERION.id,
            statement: CRITERION.statement,
            observable_evidence: CRITERION.observable_evidence,
            required: true,
            critical: false,
          },
        ],
      },
    };

    // Act: a judgement publishes its activity and rubric but no lesson version.
    const matches = mismatchesWithMaterial(target, {
      activityId: ACTIVITY_ID,
      lessonVersion: null,
      rubricId: RUBRIC_ID,
      rubricVersion: RUBRIC_VERSION,
    });

    // Assert
    expect(matches).toEqual([]);
  });
});
