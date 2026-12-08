import type { JSX, KeyboardEvent, RefObject } from "react";
import { StepErrorSummary } from "./StepErrorSummary";
import type { DraftAvailability } from "./onboardingDraft";
import type { AnswerCommitIntent } from "./onboardingAnswerCommit";
import { commitIntentFromKey } from "./onboardingAnswerCommit";
import { createFieldAccess } from "./onboardingFields";
import { JOURNEY_MODES, MODE_LABELS } from "./onboardingLabels";
import {
  DURATION_WEEKS,
  MAX_WEEKLY_HOURS,
  MIN_WEEKLY_HOURS,
  availabilityNumbers,
  totalCapacityHours,
  validateAvailabilityStep,
  weekCapacityMinutes,
} from "./onboardingValidation";
import styles from "./OnboardingRail.module.css";

/** Props of the availability step. */
export type AvailabilityStepProps = {
  /** Identifier prefix that keeps this rail's controls apart from any other on the page. */
  prefix: string;
  /** The availability answers currently held by the device draft. */
  availability: DraftAvailability;
  /** Whether the step has already refused to advance, which makes its messages visible. */
  showErrors: boolean;
  /** Ref the rail focuses when this step refuses to advance. */
  summaryRef: RefObject<HTMLDivElement | null>;
  /** Applies one change to the availability answers. */
  onChange(availability: DraftAvailability): void;
  /**
   * Commits the answers a deliberate signal has finished with.
   *
   * The step reports the signal rather than deciding the outcome: the rail holds the step order and
   * the rule that a pending write finishes before it moves on.
   */
  onCommit(availability: DraftAvailability, intent: AnswerCommitIntent): void;
};

/**
 * Reads the total study hours a valid answer spans, or `null` while the answer is incomplete.
 * @param availability The answers on the screen.
 * @returns The total hours, or `null` when any answer is missing or implausible.
 */
function readableTotal(availability: DraftAvailability): number | null {
  if (validateAvailabilityStep(availability).length > 0) {
    return null;
  }
  const { weeks, hoursPerWeek } = availabilityNumbers(availability);
  return totalCapacityHours(weeks, hoursPerWeek);
}

/**
 * The availability step: the journey constraints the rail collects before the review.
 *
 * Every answer is one the journey contract freezes at creation, so the bounds the step refuses are
 * the contract's own: whole weeks from one to 104 and whole study hours a week from one to 80, with
 * zero, negative, fractional and out-of-range answers refused and the limit stated in the message. The
 * optional total cap is additionally refused above the hours the chosen weeks can hold, because a
 * first-run ceiling that cannot bind is more likely a mistyped number than a deliberate choice.
 *
 * The total is shown as soon as the answers are complete, in both units that matter: the hours the
 * learner answered, and the per-week minutes the journey route derives from them. Reading it back is
 * how the learner checks the amount of work the numbers describe.
 *
 * **The answers commit themselves.** Choosing a preparation mode, pressing Enter in a number and
 * leaving a field each commit what is on the screen; nothing is rounded, truncated or committed per
 * keystroke, so a two-digit entry such as `12` reaches the draft as the learner typed it. The rail
 * decides whether the committed answers validate, which is why this step never advances itself.
 * @param props The availability answers, the step's messages, the change handler and the commit
 *   handler.
 * @returns The availability step.
 */
export function AvailabilityStep({
  prefix,
  availability,
  showErrors,
  summaryRef,
  onChange,
  onCommit,
}: AvailabilityStepProps): JSX.Element {
  const errors = showErrors ? validateAvailabilityStep(availability) : [];
  const access = createFieldAccess(prefix, errors);
  const total = readableTotal(availability);
  const modeId = `${prefix}-preparation-mode`;

  /**
   * Applies one member change to the availability answers.
   * @param update Members to replace.
   */
  const change = (update: Partial<DraftAvailability>): void => {
    onChange({ ...availability, ...update });
  };

  /**
   * Commits the answers on the screen after one deliberate key press.
   *
   * Only Enter is read here: these controls keep no newlines, so a modified or unmodified Enter is a
   * statement about the answer, and a key pressed inside an input method composition is not.
   * @param event Key event from the field.
   */
  const commitOnKey = (event: KeyboardEvent<HTMLInputElement>): void => {
    const intent = commitIntentFromKey(event, { multiline: false });
    if (intent === null) {
      return;
    }
    event.preventDefault();
    onCommit(availability, intent);
  };

  return (
    <>
      <StepErrorSummary
        access={access}
        errors={errors}
        stepLabel="Availability"
        summaryRef={summaryRef}
      />
      <p className={styles.instruction}>
        Say how much time you can give this preparation. These answers become your journey&apos;s time
        budget, and every later plan is held to them.
      </p>
      {/* A plain group rather than a `form`: Continue is the rail's own control, so there is no
          implicit submission to intercept and Enter in a number field cannot leave the step. */}
      <div className={styles.stack}>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={modeId}>
            How you are preparing
          </label>
          <select
            aria-describedby={`${modeId}-hint`}
            className={styles.select}
            id={modeId}
            name="mode"
            // A chosen mode is a deliberate activation, like a radio: it commits the answers and
            // lets the rail move on once the numbers beside it validate.
            onChange={(event) => {
              const chosen = JOURNEY_MODES.find((mode) => mode === event.target.value);
              if (chosen !== undefined) {
                onCommit({ ...availability, mode: chosen }, "activate");
              }
            }}
            value={availability.mode}
          >
            {JOURNEY_MODES.map((mode) => (
              <option key={mode} value={mode}>
                {MODE_LABELS[mode]}
              </option>
            ))}
          </select>
          <p className={styles.hint} id={`${modeId}-hint`}>
            A career transition is a longer programme; an interview sprint is a short rehearsal.
          </p>
        </div>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={access.id("availability.durationWeeks")}>
            Study weeks
          </label>
          <input
            aria-describedby={access.describedBy("availability.durationWeeks", [
              `${prefix}-duration-hint`,
            ])}
            aria-invalid={access.invalid("availability.durationWeeks")}
            className={styles.input}
            id={access.id("availability.durationWeeks")}
            inputMode="numeric"
            name="duration-weeks"
            onBlur={() => {
              onCommit(availability, "leave");
            }}
            onChange={(event) => {
              change({ durationWeeks: event.target.value });
            }}
            onKeyDown={commitOnKey}
            type="number"
            value={availability.durationWeeks}
          />
          <p className={styles.hint} id={`${prefix}-duration-hint`}>
            A whole number of weeks, from {DURATION_WEEKS.min} to {DURATION_WEEKS.max}.
          </p>
          {access.error("availability.durationWeeks") === undefined ? null : (
            <p className={styles.error} id={`${access.id("availability.durationWeeks")}-error`}>
              {access.error("availability.durationWeeks")}
            </p>
          )}
        </div>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={access.id("availability.hoursPerWeek")}>
            Study hours each week
          </label>
          <input
            aria-describedby={access.describedBy("availability.hoursPerWeek", [
              `${prefix}-hours-hint`,
            ])}
            aria-invalid={access.invalid("availability.hoursPerWeek")}
            className={styles.input}
            id={access.id("availability.hoursPerWeek")}
            inputMode="numeric"
            name="hours-per-week"
            onBlur={() => {
              onCommit(availability, "leave");
            }}
            onChange={(event) => {
              change({ hoursPerWeek: event.target.value });
            }}
            onKeyDown={commitOnKey}
            type="number"
            value={availability.hoursPerWeek}
          />
          <p className={styles.hint} id={`${prefix}-hours-hint`}>
            A whole number of hours, from {MIN_WEEKLY_HOURS} to {MAX_WEEKLY_HOURS}. These are hours
            you can actually keep to each week.
          </p>
          {access.error("availability.hoursPerWeek") === undefined ? null : (
            <p className={styles.error} id={`${access.id("availability.hoursPerWeek")}-error`}>
              {access.error("availability.hoursPerWeek")}
            </p>
          )}
        </div>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={access.id("availability.totalCapHours")}>
            Total study cap in hours (optional)
          </label>
          <input
            aria-describedby={access.describedBy("availability.totalCapHours", [
              `${prefix}-cap-hint`,
            ])}
            aria-invalid={access.invalid("availability.totalCapHours")}
            className={styles.input}
            id={access.id("availability.totalCapHours")}
            inputMode="numeric"
            name="total-cap-hours"
            onBlur={() => {
              onCommit(availability, "leave");
            }}
            onChange={(event) => {
              change({ totalCapHours: event.target.value });
            }}
            onKeyDown={commitOnKey}
            type="number"
            value={availability.totalCapHours}
          />
          <p className={styles.hint} id={`${prefix}-cap-hint`}>
            A hard ceiling on the whole journey, in hours. Leave it empty for no ceiling.
          </p>
          {access.error("availability.totalCapHours") === undefined ? null : (
            <p className={styles.error} id={`${access.id("availability.totalCapHours")}-error`}>
              {access.error("availability.totalCapHours")}
            </p>
          )}
        </div>
        {total === null ? null : (
          <p className={styles.notice} role="status">
            That is {String(total)} study hours in total:{" "}
            {String(weekCapacityMinutes(availabilityNumbers(availability).hoursPerWeek))} minutes a
            week for {String(availabilityNumbers(availability).weeks)} study weeks.
          </p>
        )}
      </div>
    </>
  );
}
