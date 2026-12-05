import { describe, expect, it } from "vitest";
import { journeyDetail } from "../../test/apiStubs";
import {
  clockTime,
  defaultJourneyForm,
  formFromJourney,
  journeySignature,
  savedHorizon,
  toCreatePayload,
  toUpdatePayload,
  todayIso,
  validateJourneyForm,
} from "./journeyConstraints";
import type { JourneyFormValues } from "./journeyConstraints";

/** The local calendar day every validation test treats as "today". */
const TODAY = "2026-12-04";

/** A complete, valid duration-bound form. */
const VALID: JourneyFormValues = {
  mode: "career_transition",
  horizon: "duration",
  startsOn: TODAY,
  durationWeeks: "6",
  targetDate: "",
  finalWeekCapacityMinutes: "",
  hoursPerWeek: "4",
  totalCapHours: "",
};

/**
 * Validates one change to the valid form.
 * @param update Members to replace before validating.
 * @returns The messages for the changed form.
 */
function errorsFor(update: Partial<JourneyFormValues>) {
  return validateJourneyForm({ ...VALID, ...update }, TODAY);
}

describe("defaultJourneyForm", () => {
  it("starts today with the duration horizon and no invented commitments", () => {
    // Arrange
    const today = "2026-12-04";

    // Act
    const values = defaultJourneyForm(today);

    // Assert: only the date is defaulted; a duration, budget and cap are the learner's own.
    expect(values).toEqual({
      mode: "career_transition",
      horizon: "duration",
      startsOn: today,
      durationWeeks: "",
      targetDate: "",
      finalWeekCapacityMinutes: "",
      hoursPerWeek: "",
      totalCapHours: "",
    });
  });
});

describe("todayIso", () => {
  it("reads the local calendar day instead of the UTC one", () => {
    // Arrange: 00:30 local time on 5 December is still 4 December in a UTC+1 zone.
    const now = new Date(2026, 11, 5, 0, 30);

    // Act
    const today = todayIso(now);

    // Assert
    expect(today).toBe("2026-12-05");
  });
});

describe("validateJourneyForm", () => {
  it("accepts a complete duration-bound form", () => {
    // Act
    const errors = errorsFor({});

    // Assert
    expect(errors).toEqual({});
  });

  it("requires a start date", () => {
    // Act
    const errors = errorsFor({ startsOn: "" });

    // Assert
    expect(errors.startsOn).toBe("Enter the date your journey starts.");
  });

  it("refuses a start date that is not a real calendar day", () => {
    // Act
    const errors = errorsFor({ startsOn: "2026-02-30" });

    // Assert
    expect(errors.startsOn).toBe("Enter the start date as a real date, for example 2026-01-05.");
  });

  it("refuses a start date before today, as PRD US-04 requires", () => {
    // Act
    const errors = errorsFor({ startsOn: "2026-12-03" });

    // Assert
    expect(errors.startsOn).toBe("The start date cannot be before today.");
  });

  it("accepts today as the start date", () => {
    // Act
    const errors = errorsFor({ startsOn: TODAY });

    // Assert
    expect(errors.startsOn).toBeUndefined();
  });

  it("keeps a saved start date that has since become past", () => {
    // Arrange: the next day makes a resumed journey's own start date historical.
    const saved = { ...VALID, startsOn: "2026-12-01" };

    // Act
    const errors = validateJourneyForm({ ...saved, hoursPerWeek: "5" }, TODAY, saved);

    // Assert
    expect(errors).toEqual({});
  });

  it("still refuses changing a resumed start date to another past day", () => {
    // Arrange
    const saved = { ...VALID, startsOn: "2026-12-01" };

    // Act
    const errors = validateJourneyForm({ ...saved, startsOn: "2026-12-02" }, TODAY, saved);

    // Assert
    expect(errors.startsOn).toBe("The start date cannot be before today.");
  });

  it("keeps a saved target date that has since become past", () => {
    // Arrange: both saved dates are historical, and the deadline was after the start.
    const saved = {
      ...VALID,
      startsOn: "2026-10-01",
      horizon: "target_date" as const,
      durationWeeks: "",
      targetDate: "2026-11-01",
      finalWeekCapacityMinutes: "45",
    };

    // Act
    const errors = validateJourneyForm(saved, TODAY, saved);

    // Assert
    expect(errors).toEqual({});
  });

  it("still refuses changing a resumed target date to another past day", () => {
    // Arrange
    const saved = {
      ...VALID,
      startsOn: "2026-10-01",
      horizon: "target_date" as const,
      durationWeeks: "",
      targetDate: "2026-11-01",
      finalWeekCapacityMinutes: "45",
    };

    // Act
    const errors = validateJourneyForm({ ...saved, targetDate: "2026-11-02" }, TODAY, saved);

    // Assert
    expect(errors.targetDate).toBe("The target date must be after today.");
  });

  it("requires a duration when the horizon is a duration", () => {
    // Act
    const errors = errorsFor({ durationWeeks: "" });

    // Assert
    expect(errors.durationWeeks).toBe("Enter the number of study weeks.");
  });

  it("refuses a fractional duration instead of rounding it", () => {
    // Act
    const errors = errorsFor({ durationWeeks: "3.5" });

    // Assert
    expect(errors.durationWeeks).toBe("Enter the duration as a whole number of weeks.");
  });

  it("refuses a duration outside one to 104 weeks", () => {
    // Act
    const tooShort = errorsFor({ durationWeeks: "0" });
    const tooLong = errorsFor({ durationWeeks: "105" });
    const longest = errorsFor({ durationWeeks: "104" });

    // Assert
    expect(tooShort.durationWeeks).toBe("Enter between 1 and 104 weeks.");
    expect(tooLong.durationWeeks).toBe("Enter between 1 and 104 weeks.");
    expect(longest.durationWeeks).toBeUndefined();
  });

  it("requires a target date when the horizon is a deadline", () => {
    // Act
    const errors = errorsFor({ horizon: "target_date", targetDate: "" });

    // Assert
    expect(errors.targetDate).toBe("Enter the date you are aiming for.");
    expect(errors.durationWeeks).toBeUndefined();
  });

  it("refuses a target date that is not after today", () => {
    // Act
    const errors = errorsFor({ horizon: "target_date", targetDate: TODAY });

    // Assert
    expect(errors.targetDate).toBe("The target date must be after today.");
  });

  it("refuses a target date that is not after the start date", () => {
    // Arrange: a future start, so the deadline is after today but not after the start.
    const errors = errorsFor({
      horizon: "target_date",
      startsOn: "2027-01-10",
      targetDate: "2027-01-05",
    });

    // Assert
    expect(errors.targetDate).toBe("The target date must be after the start date.");
  });

  it("accepts a deadline after both today and the start date", () => {
    // Act
    const errors = errorsFor({ horizon: "target_date", targetDate: "2027-02-01" });

    // Assert
    expect(errors.targetDate).toBeUndefined();
  });

  it("requires weekly hours", () => {
    // Act
    const errors = errorsFor({ hoursPerWeek: "" });

    // Assert
    expect(errors.hoursPerWeek).toBe("Enter your weekly study hours.");
  });

  it("refuses weekly hours outside one to 80", () => {
    // Act
    const zero = errorsFor({ hoursPerWeek: "0" });
    const tooMany = errorsFor({ hoursPerWeek: "81" });
    const most = errorsFor({ hoursPerWeek: "80" });
    const fractional = errorsFor({ hoursPerWeek: "2.5" });

    // Assert
    expect(zero.hoursPerWeek).toBe("Enter between 1 and 80 hours a week.");
    expect(tooMany.hoursPerWeek).toBe("Enter between 1 and 80 hours a week.");
    expect(most.hoursPerWeek).toBeUndefined();
    expect(fractional.hoursPerWeek).toBe("Enter your weekly hours as a whole number.");
  });

  it("leaves the optional total cap alone when it is empty", () => {
    // Act
    const errors = errorsFor({ totalCapHours: "" });

    // Assert
    expect(errors.totalCapHours).toBeUndefined();
  });

  it("refuses a cap that is not a positive whole number of hours", () => {
    // Act
    const zero = errorsFor({ totalCapHours: "0" });
    const fractional = errorsFor({ totalCapHours: "1.5" });
    const valid = errorsFor({ totalCapHours: "20" });

    // Assert
    expect(zero.totalCapHours).toBe("Enter a cap of at least 1 hour, or leave it empty for no cap.");
    expect(fractional.totalCapHours).toBe(
      "Enter the cap as a whole number of hours, or leave it empty for no cap.",
    );
    expect(valid.totalCapHours).toBeUndefined();
  });

  it("reports every invalid field at once so the summary can list them", () => {
    // Act
    const errors = validateJourneyForm(
      { ...VALID, startsOn: "", durationWeeks: "", hoursPerWeek: "" },
      TODAY,
    );

    // Assert
    expect(Object.keys(errors).sort()).toEqual(["durationWeeks", "hoursPerWeek", "startsOn"]);
  });
});

describe("toCreatePayload", () => {
  it("sends the chosen horizon and converts the cap from hours to minutes once", () => {
    // Act
    const payload = toCreatePayload({ ...VALID, totalCapHours: "20" });

    // Assert
    expect(payload).toEqual({
      mode: "career_transition",
      starts_on: TODAY,
      duration_weeks: 6,
      target_date: null,
      final_week_capacity_minutes: null,
      hours_per_week: 4,
      total_cap_minutes: 1200,
    });
  });

  it("sends no title, owner, journey, status or version member", () => {
    // Act
    const payload = toCreatePayload({
      ...VALID,
      horizon: "target_date",
      targetDate: "2027-02-01",
      finalWeekCapacityMinutes: "45",
    });

    // Assert: the route refuses those fields, and the scope comes from the session.
    expect(Object.keys(payload).sort()).toEqual([
      "duration_weeks",
      "final_week_capacity_minutes",
      "hours_per_week",
      "mode",
      "starts_on",
      "target_date",
      "total_cap_minutes",
    ]);
    expect(payload.duration_weeks).toBeNull();
    expect(payload.target_date).toBe("2027-02-01");
    expect(payload.final_week_capacity_minutes).toBe(45);
    expect(payload.total_cap_minutes).toBeNull();
  });
});

describe("toUpdatePayload", () => {
  it("adds the version the client last read", () => {
    // Act
    const payload = toUpdatePayload(VALID, 3);

    // Assert
    expect(payload.expected_version).toBe(3);
    expect(payload.duration_weeks).toBe(6);
  });
});

describe("formFromJourney", () => {
  it("rebuilds a duration-bound form from the stored constraints", () => {
    // Arrange
    const journey = journeyDetail({
      hours_per_week: 10,
      constraints: {
        schema_version: 1,
        mode: "interview_sprint",
        starts_on: "2027-01-04",
        duration_weeks: 3,
        target_date: null,
        week_capacity_minutes: [600, 600, 600],
        total_cap_minutes: 900,
      },
    });

    // Act
    const values = formFromJourney(journey);

    // Assert
    expect(values).toEqual({
      mode: "interview_sprint",
      horizon: "duration",
      startsOn: "2027-01-04",
      durationWeeks: "3",
      targetDate: "",
      finalWeekCapacityMinutes: "",
      hoursPerWeek: "10",
      totalCapHours: "15",
    });
  });

  it("resumes a short journey with its separate full-week hours and approved minutes", () => {
    // Arrange
    const journey = journeyDetail({
      hours_per_week: 5,
      final_week_capacity_minutes: 45,
      constraints: {
        schema_version: 1,
        mode: "career_transition",
        starts_on: "2027-01-04",
        duration_weeks: null,
        target_date: "2027-01-06",
        week_capacity_minutes: [45],
        total_cap_minutes: null,
      },
    });

    // Act
    const values = formFromJourney(journey);
    const horizon = savedHorizon(journey);

    // Assert: the deadline is the field the learner set; the week count is server output.
    expect(values.horizon).toBe("target_date");
    expect(values.targetDate).toBe("2027-01-06");
    expect(values.durationWeeks).toBe("");
    expect(values.hoursPerWeek).toBe("5");
    expect(values.finalWeekCapacityMinutes).toBe("45");
    expect(values.totalCapHours).toBe("");
    expect(horizon).toEqual({ weeks: 1, partialFinalWeek: true });
  });

  it("reports a full final week when the deadline lands on a week boundary", () => {
    // Arrange
    const journey = journeyDetail({
      constraints: {
        schema_version: 1,
        mode: "career_transition",
        starts_on: "2027-01-04",
        duration_weeks: null,
        target_date: "2027-02-01",
        week_capacity_minutes: [240, 240, 240, 240],
        total_cap_minutes: null,
      },
    });

    // Act
    const horizon = savedHorizon(journey);

    // Assert
    expect(horizon).toEqual({ weeks: 4, partialFinalWeek: false });
  });
});

describe("journeySignature", () => {
  it("ignores surrounding whitespace so retyping the same number is not a change", () => {
    // Act
    const padded = journeySignature({ ...VALID, durationWeeks: " 6 " });
    const plain = journeySignature(VALID);

    // Assert
    expect(padded).toBe(plain);
  });

  it("changes when a value a save would send changes", () => {
    // Act
    const before = journeySignature(VALID);
    const after = journeySignature({ ...VALID, hoursPerWeek: "5" });

    // Assert
    expect(after).not.toBe(before);
  });
});

describe("clockTime", () => {
  it("formats an instant as local HH:MM", () => {
    // Arrange: built in local time, so the expected value holds in every zone.
    const localAfternoon = new Date(2026, 11, 4, 14, 5);

    // Act
    const text = clockTime(localAfternoon.toISOString());

    // Assert
    expect(text).toBe("14:05");
  });

  it("reports an unreadable instant instead of inventing a time", () => {
    // Act
    const text = clockTime("not an instant");

    // Assert
    expect(text).toBeNull();
  });
});
