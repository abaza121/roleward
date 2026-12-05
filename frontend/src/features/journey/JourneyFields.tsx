import type { JSX } from "react";
import {
  MAX_DURATION_WEEKS,
  MAX_HOURS_PER_WEEK,
  MIN_DURATION_WEEKS,
  MIN_HOURS_PER_WEEK,
  requiresFinalWeekCapacity,
} from "./journeyConstraints";
import type { JourneyErrors, JourneyField, JourneyFormValues } from "./journeyConstraints";
import styles from "./JourneyForm.module.css";

/** Identifier of each control, generated once by the form so its summary can link to them. */
export type JourneyFieldIds = Readonly<Record<JourneyField, string>>;

/** Props of the constraint form's controls. */
export type JourneyFieldsProps = {
  /** Current text of every control. */
  values: JourneyFormValues;
  /** Validation result for the current values. */
  errors: JourneyErrors;
  /** Whether validation messages are shown yet; a fresh form shows none until the first submit. */
  showErrors: boolean;
  /** Identifier of each control. */
  ids: JourneyFieldIds;
  /** Local calendar day, used as the earliest selectable start date. */
  today: string;
  /** Applies a change to one or more values. */
  onValueChange(update: Partial<JourneyFormValues>): void;
};

/**
 * Builds a `aria-describedby` value from the ids that are rendered for one control.
 * @param ids Identifiers of the hint and error elements that exist for the control.
 * @returns The space-separated attribute value, or `undefined` when nothing describes it.
 */
function describedBy(ids: readonly (string | undefined)[]): string | undefined {
  const present = ids.filter((id): id is string => id !== undefined);
  return present.length === 0 ? undefined : present.join(" ");
}

/**
 * Renders one field's message when validation is being shown and the field is invalid.
 * @param id Identifier of the message element, referenced by the control's `aria-describedby`.
 * @param message Message for the field, or `undefined` when it is valid.
 * @returns The message paragraph, or `null`.
 */
function errorText(id: string, message: string | undefined): JSX.Element | null {
  if (message === undefined) {
    return null;
  }
  return (
    <p className={styles.error} id={id}>
      {message}
    </p>
  );
}

/**
 * The US-04 constraint controls.
 *
 * Every control has a visible label, the horizon is a native fieldset so the two radios are
 * announced as one choice, and the numeric fields declare the same integer bounds the form
 * validates so a mobile keyboard offers digits. Validation messages appear only once the form is
 * showing them, and each one is tied to its control by `aria-describedby` and `aria-invalid`.
 * @param props Values, validation state, identifiers and the change handler.
 * @returns The field set of the constraint form.
 */
export function JourneyFields({
  values,
  errors,
  showErrors,
  ids,
  today,
  onValueChange,
}: JourneyFieldsProps): JSX.Element {
  const visible = showErrors ? errors : {};
  const startErrorId = `${ids.startsOn}-error`;
  const durationErrorId = `${ids.durationWeeks}-error`;
  const targetErrorId = `${ids.targetDate}-error`;
  const finalWeekErrorId = `${ids.finalWeekCapacityMinutes}-error`;
  const hoursErrorId = `${ids.hoursPerWeek}-error`;
  const capErrorId = `${ids.totalCapHours}-error`;
  const modeHintId = `${ids.mode}-hint`;
  const startsOnHintId = `${ids.startsOn}-hint`;
  const horizonHintId = `${ids.horizon}-hint`;
  const finalWeekHintId = `${ids.finalWeekCapacityMinutes}-hint`;
  const durationHintId = `${ids.durationWeeks}-hint`;
  const hoursHintId = `${ids.hoursPerWeek}-hint`;
  const capHintId = `${ids.totalCapHours}-hint`;

  return (
    <>
      <div className={styles.field}>
        <label className={styles.label} htmlFor={ids.mode}>
          Preparation mode
        </label>
        <select
          aria-describedby={modeHintId}
          className={styles.input}
          id={ids.mode}
          name="mode"
          onChange={(event) => {
            onValueChange({
              mode: event.target.value === "interview_sprint" ? "interview_sprint" : "career_transition",
            });
          }}
          value={values.mode}
        >
          <option value="career_transition">Career transition</option>
          <option value="interview_sprint">Interview sprint</option>
        </select>
        <p className={styles.hint} id={modeHintId}>
          A career transition is a longer programme; an interview sprint is a short rehearsal.
        </p>
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor={ids.startsOn}>
          Start date
        </label>
        <input
          aria-describedby={describedBy([
            startsOnHintId,
            visible.startsOn === undefined ? undefined : startErrorId,
          ])}
          aria-invalid={visible.startsOn !== undefined}
          className={styles.input}
          id={ids.startsOn}
          min={today}
          name="startsOn"
          onChange={(event) => {
            onValueChange({ startsOn: event.target.value });
          }}
          type="date"
          value={values.startsOn}
        />
        <p className={styles.hint} id={startsOnHintId}>
          Today or later. This is the first day of the first study week.
        </p>
        {errorText(startErrorId, visible.startsOn)}
      </div>

      <fieldset className={styles.fieldset}>
        <legend className={styles.legend}>Horizon</legend>
        <p className={styles.hint} id={horizonHintId}>
          End the journey after a number of weeks or on a target date. The server derives the study
          weeks, and only one of the two is sent.
        </p>
        <div className={styles.radioGroup}>
          <span className={styles.radio}>
            <input
              checked={values.horizon === "duration"}
              id={ids.horizon}
              name="horizon"
              onChange={() => {
                onValueChange({ horizon: "duration" });
              }}
              type="radio"
              value="duration"
            />
            <label htmlFor={ids.horizon}>End after a number of weeks</label>
          </span>
          <span className={styles.radio}>
            <input
              checked={values.horizon === "target_date"}
              id={`${ids.horizon}-target`}
              name="horizon"
              onChange={() => {
                onValueChange({ horizon: "target_date" });
              }}
              type="radio"
              value="target_date"
            />
            <label htmlFor={`${ids.horizon}-target`}>End on a target date</label>
          </span>
        </div>

        {values.horizon === "duration" ? (
          <div className={styles.field}>
            <label className={styles.label} htmlFor={ids.durationWeeks}>
              Duration (weeks)
            </label>
            <input
              aria-describedby={describedBy([
                durationHintId,
                visible.durationWeeks === undefined ? undefined : durationErrorId,
              ])}
              aria-invalid={visible.durationWeeks !== undefined}
              className={styles.input}
              id={ids.durationWeeks}
              inputMode="numeric"
              max={MAX_DURATION_WEEKS}
              min={MIN_DURATION_WEEKS}
              name="durationWeeks"
              onChange={(event) => {
                onValueChange({ durationWeeks: event.target.value });
              }}
              step={1}
              type="number"
              value={values.durationWeeks}
            />
            <p className={styles.hint} id={durationHintId}>
              A whole number of study weeks, from {MIN_DURATION_WEEKS} to {MAX_DURATION_WEEKS}.
            </p>
            {errorText(durationErrorId, visible.durationWeeks)}
          </div>
        ) : (
          <div className={styles.field}>
            <label className={styles.label} htmlFor={ids.targetDate}>
              Target date
            </label>
            <input
              aria-describedby={describedBy([
                visible.targetDate === undefined ? undefined : targetErrorId,
              ])}
              aria-invalid={visible.targetDate !== undefined}
              className={styles.input}
              id={ids.targetDate}
              name="targetDate"
              onChange={(event) => {
                onValueChange({ targetDate: event.target.value });
              }}
              type="date"
              value={values.targetDate}
            />
            {errorText(targetErrorId, visible.targetDate)}
          </div>
        )}
        {requiresFinalWeekCapacity(values) ? (
          <div className={styles.field}>
            <label className={styles.label} htmlFor={ids.finalWeekCapacityMinutes}>
              Final week capacity (minutes)
            </label>
            <input
              aria-describedby={describedBy([
                finalWeekHintId,
                visible.finalWeekCapacityMinutes === undefined ? undefined : finalWeekErrorId,
              ])}
              aria-invalid={visible.finalWeekCapacityMinutes !== undefined}
              className={styles.input}
              id={ids.finalWeekCapacityMinutes}
              inputMode="numeric"
              min={0}
              name="finalWeekCapacityMinutes"
              onChange={(event) => {
                onValueChange({ finalWeekCapacityMinutes: event.target.value });
              }}
              step={1}
              type="number"
              value={values.finalWeekCapacityMinutes}
            />
            <p className={styles.hint} id={finalWeekHintId}>
              Enter the minutes you can study before your deadline in the final week. Enter 0 if
              you cannot study that week.
            </p>
            {errorText(finalWeekErrorId, visible.finalWeekCapacityMinutes)}
          </div>
        ) : null}
      </fieldset>

      <div className={styles.field}>
        <label className={styles.label} htmlFor={ids.hoursPerWeek}>
          Hours per week
        </label>
        <input
          aria-describedby={describedBy([
            hoursHintId,
            visible.hoursPerWeek === undefined ? undefined : hoursErrorId,
          ])}
          aria-invalid={visible.hoursPerWeek !== undefined}
          className={styles.input}
          id={ids.hoursPerWeek}
          inputMode="numeric"
          max={MAX_HOURS_PER_WEEK}
          min={MIN_HOURS_PER_WEEK}
          name="hoursPerWeek"
          onChange={(event) => {
            onValueChange({ hoursPerWeek: event.target.value });
          }}
          step={1}
          type="number"
          value={values.hoursPerWeek}
        />
        <p className={styles.hint} id={hoursHintId}>
          The weekly time you can commit, from {MIN_HOURS_PER_WEEK} to {MAX_HOURS_PER_WEEK} hours. The
          server turns it into minutes for each study week.
        </p>
        {errorText(hoursErrorId, visible.hoursPerWeek)}
      </div>

      <div className={styles.field}>
        <label className={styles.label} htmlFor={ids.totalCapHours}>
          Total study cap (hours, optional)
        </label>
        <input
          aria-describedby={describedBy([
            capHintId,
            visible.totalCapHours === undefined ? undefined : capErrorId,
          ])}
          aria-invalid={visible.totalCapHours !== undefined}
          className={styles.input}
          id={ids.totalCapHours}
          inputMode="numeric"
          min={1}
          name="totalCapHours"
          onChange={(event) => {
            onValueChange({ totalCapHours: event.target.value });
          }}
          step={1}
          type="number"
          value={values.totalCapHours}
        />
        <p className={styles.hint} id={capHintId}>
          An optional hard ceiling on total study hours. Leave it empty for no cap. The value is
          converted to minutes when it is saved.
        </p>
        {errorText(capErrorId, visible.totalCapHours)}
      </div>
    </>
  );
}
