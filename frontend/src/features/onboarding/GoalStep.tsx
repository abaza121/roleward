import type { JSX, RefObject } from "react";
import { StepErrorSummary } from "./StepErrorSummary";
import type { DraftGoal } from "./onboardingDraft";
import { createFieldAccess } from "./onboardingFields";
import { GOAL_TYPES, GOAL_TYPE_LABELS } from "./onboardingLabels";
import { GOAL_OUTCOME_MAX, GOAL_TITLE_MAX, validateGoalStep } from "./onboardingValidation";
import styles from "./OnboardingRail.module.css";

/** Props of the goal step. */
export type GoalStepProps = {
  /** Identifier prefix that keeps this rail's controls apart from any other on the page. */
  prefix: string;
  /** The goal answers currently held by the device draft. */
  goal: DraftGoal;
  /** Whether the step has already refused to advance, which makes its messages visible. */
  showErrors: boolean;
  /** Ref the rail focuses when this step refuses to advance. */
  summaryRef: RefObject<HTMLDivElement | null>;
  /** Applies one change to the goal answers. */
  onChange(goal: DraftGoal): void;
};

/**
 * The goal step: the closed goal type, a short title and the outcome that reaching it means.
 *
 * The step deliberately offers no upload and no address field. A role goal's job advert and CV are
 * added on the goal page immediately after this rail, because no journey exists yet for an input to
 * belong to: an upload here would either have nowhere to go or would create the journey early, which
 * ADR-015 §2 rules out. The step says so in plain text so the reader is not left looking for a
 * control that is missing.
 * @param props The goal answers, the step's messages and the change handler.
 * @returns The goal step.
 */
export function GoalStep({
  prefix,
  goal,
  showErrors,
  summaryRef,
  onChange,
}: GoalStepProps): JSX.Element {
  const errors = showErrors ? validateGoalStep(goal) : [];
  const access = createFieldAccess(prefix, errors);
  const typeHintId = `${prefix}-goal-type-hint`;
  const advertNoteId = `${prefix}-goal-advert-note`;

  return (
    <>
      <StepErrorSummary access={access} errors={errors} stepLabel="Goal" summaryRef={summaryRef} />
      <p className={styles.instruction}>
        Say what you are preparing for. A role, a project and a new stack are all valid goals; the
        kind decides how the preparation is aimed, not how hard it is.
      </p>
      {/* A plain group rather than a `form`: Continue is the rail's own control, so there is no
          implicit submission to intercept and Enter in a text field cannot leave the step. */}
      <div className={styles.stack}>
        <fieldset
          aria-describedby={`${typeHintId} ${advertNoteId}`}
          className={styles.fieldset}
        >
          <legend className={styles.legend}>What kind of goal is this?</legend>
          <p className={styles.hint} id={typeHintId}>
            A role goal can use a job advert later. A project or new-stack goal is built from a
            reviewed template and needs no advert.
          </p>
          {GOAL_TYPES.map((type, index) => (
            <div className={styles.checkboxRow} key={type}>
              <input
                aria-describedby={access.describedBy("goal.type")}
                aria-invalid={access.invalid("goal.type")}
                checked={goal.type === type}
                className={styles.checkbox}
                // The first radio carries the field's own identifier, so the summary's link to
                // `goal.type` resolves to a control the reader can answer.
                id={index === 0 ? access.id("goal.type") : `${access.id("goal.type")}-${type}`}
                name="goal-type"
                onChange={() => {
                  onChange({ ...goal, type });
                }}
                type="radio"
                value={type}
              />
              <label
                htmlFor={index === 0 ? access.id("goal.type") : `${access.id("goal.type")}-${type}`}
              >
                {GOAL_TYPE_LABELS[type]}
              </label>
            </div>
          ))}
          {access.error("goal.type") === undefined ? null : (
            <p className={styles.error} id={`${access.id("goal.type")}-error`}>
              {access.error("goal.type")}
            </p>
          )}
        </fieldset>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={access.id("goal.title")}>
            Short title
          </label>
          <input
            aria-describedby={access.describedBy("goal.title")}
            aria-invalid={access.invalid("goal.title")}
            className={styles.input}
            id={access.id("goal.title")}
            maxLength={GOAL_TITLE_MAX}
            name="goal-title"
            onChange={(event) => {
              onChange({ ...goal, title: event.target.value });
            }}
            type="text"
            value={goal.title}
          />
          {access.error("goal.title") === undefined ? null : (
            <p className={styles.error} id={`${access.id("goal.title")}-error`}>
              {access.error("goal.title")}
            </p>
          )}
        </div>
        <div className={styles.field}>
          <label className={styles.label} htmlFor={access.id("goal.outcome")}>
            What reaching it looks like
          </label>
          <textarea
            aria-describedby={access.describedBy("goal.outcome")}
            aria-invalid={access.invalid("goal.outcome")}
            className={styles.textarea}
            id={access.id("goal.outcome")}
            maxLength={GOAL_OUTCOME_MAX}
            name="goal-outcome"
            onChange={(event) => {
              onChange({ ...goal, outcome: event.target.value });
            }}
            rows={4}
            value={goal.outcome}
          />
          {access.error("goal.outcome") === undefined ? null : (
            <p className={styles.error} id={`${access.id("goal.outcome")}-error`}>
              {access.error("goal.outcome")}
            </p>
          )}
        </div>
        <p className={styles.hint} id={advertNoteId}>
          {goal.type === "role"
            ? "The job advert and your CV are added on the goal page straight after this rail. " +
              "Nothing is uploaded here, because your journey does not exist yet."
            : "No advert or CV is needed for this kind of goal. Your target skills are the next step."}
        </p>
      </div>
    </>
  );
}
