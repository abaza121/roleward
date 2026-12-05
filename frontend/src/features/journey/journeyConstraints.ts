/*
 * Pure logic of the journey constraint form: validation, the request bodies it produces and the
 * values a resumed journey is rebuilt from.
 *
 * Nothing here renders or fetches. Every rule the interface owns is a function of the form's text
 * and today's date, which is what lets the rules be proved without a DOM and keeps the components
 * that render the form from holding a second copy of one.
 */
import type {
  JourneyCreatePayload,
  JourneyDetail,
  JourneyMode,
  JourneyUpdatePayload,
} from "../../api/client";

/** Which of the two horizons the form is bound to. Exactly one is sent, never both. */
export type JourneyHorizon = "duration" | "target_date";

/**
 * The constraint form as the learner sees it: every value is the raw text of its control.
 *
 * Text is kept rather than numbers because a half-typed or emptied field has no numeric value, and
 * storing `0` or `NaN` there would either send a number nobody meant or hide the field's state from
 * validation. The conversion to the server's typed body happens once, in `toCreatePayload` and
 * `toUpdatePayload`, after validation has accepted every field.
 */
export type JourneyFormValues = {
  /** Preparation mode; a closed select, so it is always one of the two documented values. */
  mode: JourneyMode;
  /** Which horizon the learner chose. */
  horizon: JourneyHorizon;
  /** First study day, as `YYYY-MM-DD` from the date control. */
  startsOn: string;
  /** Number of study weeks, as text; read only while the horizon is `duration`. */
  durationWeeks: string;
  /** Deadline, as `YYYY-MM-DD`; read only while the horizon is `target_date`. */
  targetDate: string;
  /** Exact study minutes the learner can spend in a partial final week. */
  finalWeekCapacityMinutes: string;
  /** Weekly study hours, as text. */
  hoursPerWeek: string;
  /** Optional hard ceiling on total study hours, as text in hours; converted to minutes when sent. */
  totalCapHours: string;
};

/** One control of the constraint form, named after the value it edits. */
export type JourneyField =
  | "mode"
  | "horizon"
  | "startsOn"
  | "durationWeeks"
  | "targetDate"
  | "finalWeekCapacityMinutes"
  | "hoursPerWeek"
  | "totalCapHours";

/** One validation message per invalid field. */
export type JourneyErrors = Partial<Record<JourneyField, string>>;

/** The form's controls in document order, which is the order the error summary lists them in. */
export const JOURNEY_FIELDS: readonly JourneyField[] = [
  "mode",
  "startsOn",
  "horizon",
  "durationWeeks",
  "targetDate",
  "finalWeekCapacityMinutes",
  "hoursPerWeek",
  "totalCapHours",
];

/** Readable labels of the form's controls, in document order, used by the error summary. */
export const JOURNEY_FIELD_LABELS: Readonly<Record<JourneyField, string>> = {
  mode: "Preparation mode",
  startsOn: "Start date",
  horizon: "Horizon",
  durationWeeks: "Duration in weeks",
  targetDate: "Target date",
  finalWeekCapacityMinutes: "Final week capacity",
  hoursPerWeek: "Hours per week",
  totalCapHours: "Total study cap",
};

/** Shortest duration the form accepts, in study weeks. */
export const MIN_DURATION_WEEKS = 1;

/** Longest duration the form accepts, in study weeks. */
export const MAX_DURATION_WEEKS = 104;

/** Fewest weekly study hours the form accepts. */
export const MIN_HOURS_PER_WEEK = 1;

/** Most weekly study hours the form accepts; the server's own upper bound is the same value. */
export const MAX_HOURS_PER_WEEK = 80;

/** Minutes in one hour. The cap is entered in hours and stored in minutes. */
const MINUTES_PER_HOUR = 60;
/** Milliseconds in a UTC calendar day, independent of daylight saving. */
const MILLISECONDS_PER_DAY = 86_400_000;
/** Days in a full study week. */
const DAYS_PER_WEEK = 7;

/** Shape of a `YYYY-MM-DD` date, the only form a date control submits. */
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** A whole number with an optional leading minus, so `3.5` and `3e2` are refused rather than rounded. */
const INTEGER_TEXT = /^-?\d+$/;

/**
 * Pads a calendar part to two digits.
 * @param value Month, day, hour or minute number.
 * @returns The value as `00`–`99`.
 */
function pad(value: number): string {
  return String(value).padStart(2, "0");
}

/**
 * Reads one calendar day as text in the learner's own time zone.
 *
 * `toISOString` is deliberately not used: it converts to UTC, so in the evening west of Greenwich
 * it would produce tomorrow and label a start date "before today" that the learner chose today.
 * @param now The instant to read.
 * @returns The local calendar day as `YYYY-MM-DD`.
 */
export function todayIso(now: Date): string {
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/**
 * Parses a strict `YYYY-MM-DD` date.
 * @param value Date text from a control or the server.
 * @returns A UTC midnight instant for that calendar day, or `null` when the text is not a real date.
 */
function parseIsoDate(value: string): Date | null {
  const match = ISO_DATE.exec(value);
  if (match === null) {
    return null;
  }
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(Date.UTC(year, month - 1, day));
  const roundTrips =
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day;
  return roundTrips ? date : null;
}

/**
 * Measures a deadline in calendar days using UTC midnights.
 * @param start Start date from the form or the saved constraints.
 * @param target Deadline from the form or the saved constraints.
 * @returns Elapsed days, or zero if either date is missing or invalid.
 */
function studyDays(start: string, target: string): number {
  const first = parseIsoDate(start);
  const last = parseIsoDate(target);
  return first === null || last === null
    ? 0
    : (last.getTime() - first.getTime()) / MILLISECONDS_PER_DAY;
}

/**
 * Determines whether the form needs an explicit partial-week capacity.
 * @param values The current horizon and dates.
 * @returns True for a valid target date that falls between study-week boundaries.
 */
export function requiresFinalWeekCapacity(values: JourneyFormValues): boolean {
  const days = studyDays(values.startsOn, values.targetDate);
  return values.horizon === "target_date" && days > 0 && days % DAYS_PER_WEEK !== 0;
}

/**
 * Reads a control's text as a whole number.
 * @param value Text of the control.
 * @returns The integer, or `null` when the text is empty, fractional or not a plain number.
 */
function integerOf(value: string): number | null {
  const trimmed = value.trim();
  if (!INTEGER_TEXT.test(trimmed)) {
    return null;
  }
  return Number(trimmed);
}

/**
 * Reads an integer that validation has already accepted.
 * @param value Text of the control.
 * @returns The integer value.
 * @throws Error If the text is not an integer, which means a payload builder ran without its
 * validation; that is a defect in this module, not a user error, so it fails loudly.
 */
function requiredInteger(value: string): number {
  const parsed = integerOf(value);
  if (parsed === null) {
    throw new Error("the journey form was converted before it was validated");
  }
  return parsed;
}

/**
 * Builds the form a first-time visitor sees.
 *
 * Only the start date has a default, and it is today: a duration, a weekly budget and a cap are the
 * learner's own commitments, so the form leaves them empty rather than inventing a plan.
 * @param today Local calendar day as `YYYY-MM-DD`, already read from the clock.
 * @returns Empty form values with today's start date, the default mode and the duration horizon.
 */
export function defaultJourneyForm(today: string): JourneyFormValues {
  return {
    mode: "career_transition",
    horizon: "duration",
    startsOn: today,
    durationWeeks: "",
    targetDate: "",
    finalWeekCapacityMinutes: "",
    hoursPerWeek: "",
    totalCapHours: "",
  };
}

/**
 * Rebuilds the form from a saved journey.
 *
 * All fields come from the same saved revision, including the declared full-week hours.
 * @param journey Journey document returned by the detail route.
 * @returns Form values that reproduce the stored constraints.
 */
export function formFromJourney(journey: JourneyDetail): JourneyFormValues {
  const constraints = journey.constraints;
  const targetDate = constraints.target_date ?? null;
  const durationWeeks = constraints.duration_weeks ?? null;
  const totalCapMinutes = constraints.total_cap_minutes ?? null;
  return {
    mode: constraints.mode,
    horizon: targetDate === null ? "duration" : "target_date",
    startsOn: constraints.starts_on,
    durationWeeks: durationWeeks === null ? "" : String(durationWeeks),
    targetDate: targetDate ?? "",
    finalWeekCapacityMinutes: String(journey.final_week_capacity_minutes ?? ""),
    hoursPerWeek: String(journey.hours_per_week),
    totalCapHours:
      totalCapMinutes === null ? "" : String(totalCapMinutes / MINUTES_PER_HOUR),
  };
}

/**
 * Validates every rule the form owns.
 *
 * The rules mirror the server's contract where the form has to know them — positive integers, the
 * weekly-hours bound, exactly one horizon, a deadline after the start — and add the one the PRD
 * gives the interface: a date in the past cannot be newly selected. The saved start and target dates
 * are a deliberate exception: a resumed journey's own start date is in the past as soon as the next
 * day arrives, and rejecting it would make every later edit unsaveable. The exception is the exact
 * saved value, not a general permission for past dates. The email and password rules, and the
 * journey's derived capacity, stay on the server; nothing here re-derives them.
 * @param values Current text of every control.
 * @param today Local calendar day as `YYYY-MM-DD`; the boundary for "not before today".
 * @param saved Values the editor loaded for a resumed journey, or `null` for a new one. Only the
 *     exact saved date values are exempt from the past-date rule; any other past value is refused.
 * @returns One message per invalid field, keyed by the field the summary links to.
 */
export function validateJourneyForm(
  values: JourneyFormValues,
  today: string,
  saved: JourneyFormValues | null = null,
): JourneyErrors {
  const errors: JourneyErrors = {};

  const startsOnKnown = parseIsoDate(values.startsOn) !== null;
  if (values.startsOn.trim() === "") {
    errors.startsOn = "Enter the date your journey starts.";
  } else if (!startsOnKnown) {
    errors.startsOn = "Enter the start date as a real date, for example 2026-01-05.";
  } else if (values.startsOn < today && values.startsOn !== saved?.startsOn) {
    errors.startsOn = "The start date cannot be before today.";
  }

  if (values.horizon === "duration") {
    const weeks = integerOf(values.durationWeeks);
    if (values.durationWeeks.trim() === "") {
      errors.durationWeeks = "Enter the number of study weeks.";
    } else if (weeks === null) {
      errors.durationWeeks = "Enter the duration as a whole number of weeks.";
    } else if (weeks < MIN_DURATION_WEEKS || weeks > MAX_DURATION_WEEKS) {
      errors.durationWeeks =
        `Enter between ${String(MIN_DURATION_WEEKS)} and ` +
        `${String(MAX_DURATION_WEEKS)} weeks.`;
    }
  } else if (values.targetDate.trim() === "") {
    errors.targetDate = "Enter the date you are aiming for.";
  } else if (parseIsoDate(values.targetDate) === null) {
    errors.targetDate = "Enter the target date as a real date, for example 2026-03-02.";
  } else if (values.targetDate <= today && values.targetDate !== saved?.targetDate) {
    errors.targetDate = "The target date must be after today.";
  } else if (startsOnKnown && values.targetDate <= values.startsOn) {
    errors.targetDate = "The target date must be after the start date.";
  } else if (studyDays(values.startsOn, values.targetDate) > MAX_DURATION_WEEKS * DAYS_PER_WEEK) {
    errors.targetDate = `The target date must be within ${String(MAX_DURATION_WEEKS)} study weeks.`;
  }

  const hours = integerOf(values.hoursPerWeek);
  if (values.hoursPerWeek.trim() === "") {
    errors.hoursPerWeek = "Enter your weekly study hours.";
  } else if (hours === null) {
    errors.hoursPerWeek = "Enter your weekly hours as a whole number.";
  } else if (hours < MIN_HOURS_PER_WEEK || hours > MAX_HOURS_PER_WEEK) {
    errors.hoursPerWeek =
      `Enter between ${String(MIN_HOURS_PER_WEEK)} and ` +
      `${String(MAX_HOURS_PER_WEEK)} hours a week.`;
  }

  if (requiresFinalWeekCapacity(values) && errors.targetDate === undefined) {
    const minutes = integerOf(values.finalWeekCapacityMinutes);
    if (minutes === null || minutes < 0) {
      errors.finalWeekCapacityMinutes = "Enter the final week's study time in whole minutes.";
    } else if (hours !== null && hours >= MIN_HOURS_PER_WEEK && minutes > hours * MINUTES_PER_HOUR) {
      errors.finalWeekCapacityMinutes = "The final week cannot exceed your full-week study time.";
    }
  }

  if (values.totalCapHours.trim() !== "") {
    const cap = integerOf(values.totalCapHours);
    if (cap === null) {
      errors.totalCapHours =
        "Enter the cap as a whole number of hours, or leave it empty for no cap.";
    } else if (cap < 1) {
      errors.totalCapHours = "Enter a cap of at least 1 hour, or leave it empty for no cap.";
    }
  }

  return errors;
}

/**
 * Reports whether validation found anything to fix.
 * @param errors Result of `validateJourneyForm`.
 * @returns True when at least one field carries a message.
 */
export function hasJourneyErrors(errors: JourneyErrors): boolean {
  return Object.keys(errors).length > 0;
}

/**
 * Builds the horizon half of a request body.
 * @param values Validated form values.
 * @returns Exactly one of `duration_weeks` and `target_date` set, with the other `null`.
 */
function horizonPayload(values: JourneyFormValues): {
  duration_weeks: number | null;
  target_date: string | null;
} {
  if (values.horizon === "target_date") {
    return { duration_weeks: null, target_date: values.targetDate };
  }
  return { duration_weeks: requiredInteger(values.durationWeeks), target_date: null };
}

/**
 * Converts validated form values into the create body.
 *
 * The body carries the learner's US-04 answers and explicit capacity for any partial final week.
 * The server applies the mode's default title and resolves the owner from the session.
 * @param values Form values that passed `validateJourneyForm`.
 * @returns The create payload.
 */
export function toCreatePayload(values: JourneyFormValues): JourneyCreatePayload {
  const horizon = horizonPayload(values);
  return {
    mode: values.mode,
    starts_on: values.startsOn,
    duration_weeks: horizon.duration_weeks,
    target_date: horizon.target_date,
    final_week_capacity_minutes: requiresFinalWeekCapacity(values)
      ? requiredInteger(values.finalWeekCapacityMinutes)
      : null,
    hours_per_week: requiredInteger(values.hoursPerWeek),
    total_cap_minutes:
      values.totalCapHours.trim() === ""
        ? null
        : requiredInteger(values.totalCapHours) * MINUTES_PER_HOUR,
  };
}

/**
 * Converts validated form values into the replacement body.
 * @param values Form values that passed `validateJourneyForm`.
 * @param expectedVersion Version the client last read; a different stored version is a conflict.
 * @returns The update payload: the whole form plus the version it was read at.
 */
export function toUpdatePayload(
  values: JourneyFormValues,
  expectedVersion: number,
): JourneyUpdatePayload {
  return { ...toCreatePayload(values), expected_version: expectedVersion };
}

/**
 * Reduces the form to the text that decides whether it differs from what was saved.
 *
 * The signature is compared, never stored: it keeps a re-render, a space typed and removed, or a
 * switch to the other horizon with the same values from starting a save nobody asked for.
 * @param values Current form values.
 * @returns A stable string for the fields a save would send.
 */
export function journeySignature(values: JourneyFormValues): string {
  return JSON.stringify([
    values.mode,
    values.horizon,
    values.startsOn,
    values.durationWeeks.trim(),
    values.targetDate,
    requiresFinalWeekCapacity(values) ? values.finalWeekCapacityMinutes.trim() : "",
    values.hoursPerWeek.trim(),
    values.totalCapHours.trim(),
  ]);
}

/**
 * Formats an instant as the `HH:MM` a save-status line shows.
 * @param instant ISO-8601 instant the server reported, for example a journey's `updated_at`.
 * @returns Local `HH:MM`, or `null` when the text is not an instant this client can read.
 */
export function clockTime(instant: string): string | null {
  const date = new Date(instant);
  if (Number.isNaN(date.getTime())) {
    return null;
  }
  return `${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

/** How many study weeks a saved journey spans, and whether its final week is partial. */
export type SavedHorizon = {
  /** Number of entries in the stored per-week capacity. */
  weeks: number;
  /** True when the deadline ends between study-week boundaries. */
  partialFinalWeek: boolean;
};

/**
 * Reads the horizon the server derived for a saved journey.
 *
 * A deadline-bound journey stores one capacity entry per study week, and the last entry is the
 * partial final week when the deadline does not land on a week boundary. That count is server
 * output, so the resumed form displays it rather than reconstructing it from the dates.
 * @param journey Journey document returned by the detail route.
 * @returns The week count and whether the final week is partial.
 */
export function savedHorizon(journey: JourneyDetail): SavedHorizon {
  const constraints = journey.constraints;
  const days = studyDays(constraints.starts_on, constraints.target_date ?? "");
  return {
    weeks: constraints.week_capacity_minutes.length,
    partialFinalWeek: days > 0 && days % DAYS_PER_WEEK !== 0,
  };
}
