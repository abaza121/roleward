/*
 * The per-step rules of the onboarding rail, as pure functions of the answers on the screen.
 *
 * Nothing here renders or fetches, which is what lets every rule be proved without a DOM and keeps a
 * step component from holding a second copy of one. The two bounds the journey contract already
 * publishes — the study weeks and the weekly capacity — are imported from the constraint form's own
 * module rather than restated, so the rail and the later edit surface cannot disagree about them.
 *
 * The availability answers are in minutes, which is the unit the journey contract freezes its
 * capacity in. That is why the weekly ceiling below is a minute count: it is the hour ceiling
 * converted once, here, instead of leaving a second hour rule alive in a step component.
 */
import {
  MAX_DURATION_WEEKS,
  MAX_HOURS_PER_WEEK,
  MIN_DURATION_WEEKS,
  MIN_HOURS_PER_WEEK,
} from "../journey/journeyConstraints";
import type { DraftAvailability, DraftGoal, DraftSkill } from "./onboardingDraft";
import type { AccountMode, OnboardingField } from "./onboardingTypes";

/** One validation message, bound to the field its summary entry links to. */
export type OnboardingError = {
  /** Field the message is about; the summary link and the control's `aria-describedby` use it. */
  readonly field: OnboardingField;
  /** Text the learner reads; it names the rule and never repeats a value. */
  readonly message: string;
};

/** Longest goal title the rail accepts; the goal contract's own ceiling. */
export const GOAL_TITLE_MAX = 200;

/** Longest goal outcome statement the rail accepts; the goal contract's own ceiling. */
export const GOAL_OUTCOME_MAX = 1000;

/** Minutes in one study hour; the journey contract states capacity in minutes. */
export const MINUTES_PER_HOUR = 60;

/** Fewest study hours a week the step accepts, which is the journey contract's own floor. */
export const MIN_WEEKLY_HOURS = MIN_HOURS_PER_WEEK;

/** Most study hours a week the step accepts, which is the journey contract's own ceiling. */
export const MAX_WEEKLY_HOURS = MAX_HOURS_PER_WEEK;

/** Fewest and most study weeks the step accepts, from the journey contract's own bounds. */
export const DURATION_WEEKS = { min: MIN_DURATION_WEEKS, max: MAX_DURATION_WEEKS } as const;

/** A whole number with an optional leading minus, so `3.5` and `3e+2` are refused, not rounded. */
const INTEGER_TEXT = /^-?\d+$/;

/**
 * Reads a control's text as a whole number.
 * @param value Text of the control.
 * @returns The integer, or `null` when the text is empty, fractional or not a plain number.
 */
function integerOf(value: string): number | null {
  const trimmed = value.trim();
  return INTEGER_TEXT.test(trimmed) ? Number(trimmed) : null;
}

/**
 * Validates the account step.
 *
 * Only emptiness is checked while the visitor is anonymous: the address shape and the password
 * policy belong to the server, and a refused request shows the server's own sentence. A signed-in
 * learner has nothing to answer, so the step passes without re-authenticating.
 * @param options Whether a session is already open, the chosen action and the typed credentials.
 * @returns One message per missing credential, or nothing when the step may advance.
 */
export function validateAccountStep(options: {
  readonly authenticated: boolean;
  readonly mode: AccountMode;
  readonly email: string;
  readonly password: string;
}): readonly OnboardingError[] {
  if (options.authenticated) {
    return [];
  }
  const errors: OnboardingError[] = [];
  if (options.email.trim() === "") {
    errors.push({ field: "account.email", message: "Enter your email address." });
  }
  if (options.password === "") {
    errors.push({
      field: "account.password",
      message: options.mode === "register" ? "Choose a password." : "Enter your password.",
    });
  }
  return errors;
}

/**
 * Validates the goal step: a closed type, a bounded title and a stated outcome.
 * @param goal The goal answers currently on the screen.
 * @returns One message per missing or over-long answer.
 */
export function validateGoalStep(goal: DraftGoal): readonly OnboardingError[] {
  const errors: OnboardingError[] = [];
  if (goal.type === null) {
    errors.push({
      field: "goal.type",
      message: "Choose the kind of goal you are preparing for.",
    });
  }
  const title = goal.title.trim();
  if (title === "") {
    errors.push({ field: "goal.title", message: "Enter a short title for your goal." });
  } else if (title.length > GOAL_TITLE_MAX) {
    errors.push({
      field: "goal.title",
      message: `Keep the title to ${String(GOAL_TITLE_MAX)} characters or fewer.`,
    });
  }
  const outcome = goal.outcome.trim();
  if (outcome === "") {
    errors.push({ field: "goal.outcome", message: "Say what reaching this goal looks like." });
  } else if (outcome.length > GOAL_OUTCOME_MAX) {
    errors.push({
      field: "goal.outcome",
      message: `Keep the outcome to ${String(GOAL_OUTCOME_MAX)} characters or fewer.`,
    });
  }
  return errors;
}

/**
 * Validates the skills step before the profile is committed.
 *
 * A selection is required and every selected skill needs the learner's own level. Nothing here
 * judges the level: `never` is as valid an answer as `regular_use`, because the value is a label
 * from the closed vocabulary and never a score.
 * @param skills Selected skills exactly as the step holds them.
 * @param labelOf Reads the human-readable label of one canonical skill identifier.
 * @returns One message per unanswerable selection, or nothing when the profile may be committed.
 */
export function validateSkillsStep(
  skills: readonly DraftSkill[],
  labelOf: (skillId: string) => string,
): readonly OnboardingError[] {
  if (skills.length === 0) {
    return [
      { field: "skills.selection", message: "Choose at least one skill from the reviewed list." },
    ];
  }
  return skills.flatMap((skill) =>
    skill.level === null
      ? [
          {
            field: `skills.${skill.skillId}.level` as const,
            message: `Choose the level you report for ${labelOf(skill.skillId)}.`,
          },
        ]
      : [],
  );
}

/**
 * Validates the availability step, which is the rail's contribution to the journey constraints.
 *
 * Zero and negative answers are refused, so is a fraction, and so is a number beyond the bound the
 * message states. The optional total cap is additionally refused below one week and above the
 * minutes the chosen weeks can hold, because a first-run ceiling that cannot bind is more likely a
 * mistyped number than a deliberate choice.
 * @param availability The availability answers currently on the screen.
 * @returns One message per implausible answer, in the order the controls appear.
 */
export function validateAvailabilityStep(
  availability: DraftAvailability,
): readonly OnboardingError[] {
  const errors: OnboardingError[] = [];

  const weeks = integerOf(availability.durationWeeks);
  if (availability.durationWeeks.trim() === "") {
    errors.push({
      field: "availability.durationWeeks",
      message: "Enter the number of study weeks.",
    });
  } else if (weeks === null) {
    errors.push({
      field: "availability.durationWeeks",
      message: "Enter the duration as a whole number of weeks.",
    });
  } else if (weeks < MIN_DURATION_WEEKS || weeks > MAX_DURATION_WEEKS) {
    errors.push({
      field: "availability.durationWeeks",
      message:
        `Enter between ${String(MIN_DURATION_WEEKS)} and ` +
        `${String(MAX_DURATION_WEEKS)} weeks.`,
    });
  }

  const hours = integerOf(availability.hoursPerWeek);
  if (availability.hoursPerWeek.trim() === "") {
    errors.push({ field: "availability.hoursPerWeek", message: "Enter your weekly study time." });
  } else if (hours === null) {
    errors.push({
      field: "availability.hoursPerWeek",
      message: "Enter your weekly hours as a whole number.",
    });
  } else if (hours < MIN_WEEKLY_HOURS || hours > MAX_WEEKLY_HOURS) {
    errors.push({
      field: "availability.hoursPerWeek",
      message:
        `Enter between ${String(MIN_WEEKLY_HOURS)} and ${String(MAX_WEEKLY_HOURS)} hours a week.`,
    });
  }

  if (availability.totalCapHours.trim() !== "") {
    const cap = integerOf(availability.totalCapHours);
    if (cap === null) {
      errors.push({
        field: "availability.totalCapHours",
        message: "Enter the total cap as whole hours, or leave it empty for no cap.",
      });
    } else if (hours !== null && hours >= MIN_WEEKLY_HOURS && cap < hours) {
      errors.push({
        field: "availability.totalCapHours",
        message:
          "The total cap must be at least one week of study time, " + `${String(hours)} hours.`,
      });
    } else if (
      weeks !== null &&
      hours !== null &&
      weeks >= MIN_DURATION_WEEKS &&
      cap > totalCapacityHours(weeks, hours)
    ) {
      errors.push({
        field: "availability.totalCapHours",
        message:
          `The total cap cannot exceed the ${String(totalCapacityHours(weeks, hours))} study ` +
          `hours these ${String(weeks)} weeks can hold.`,
      });
    }
  }

  return errors;
}

/**
 * Reads the study hours the validated availability answers add up to.
 *
 * The arithmetic is the journey route's own — one declared weekly capacity per study week — so the
 * total the rail shows is the capacity the server would freeze rather than a second calculation.
 * @param weeks Validated whole weeks.
 * @param hoursPerWeek Validated whole weekly hours.
 * @returns Total study hours the journey would span, before any cap applies.
 */
export function totalCapacityHours(weeks: number, hoursPerWeek: number): number {
  return weeks * hoursPerWeek;
}

/**
 * Reads the weekly capacity in minutes the journey route derives from declared hours.
 * @param hoursPerWeek Validated whole weekly hours.
 * @returns Minutes in one full study week, which is what the server stores per week.
 */
export function weekCapacityMinutes(hoursPerWeek: number): number {
  return hoursPerWeek * MINUTES_PER_HOUR;
}

/**
 * Reads the whole numbers of an availability answer that already passed validation.
 * @param availability Validated availability answers.
 * @returns The week count and the weekly hours.
 * @throws Error If the text is not a whole number, which means validation was skipped; that is a
 * defect in this module rather than a learner error, so it fails loudly.
 */
export function availabilityNumbers(availability: DraftAvailability): {
  weeks: number;
  hoursPerWeek: number;
} {
  const weeks = integerOf(availability.durationWeeks);
  const hoursPerWeek = integerOf(availability.hoursPerWeek);
  if (weeks === null || hoursPerWeek === null) {
    throw new Error("the availability answers were read before they were validated");
  }
  return { weeks, hoursPerWeek };
}
