import type { JSX, RefObject } from "react";
import { useRef } from "react";
import type { GoalType } from "../../api/goal";
import { StepErrorSummary } from "./StepErrorSummary";
import type { DraftGoal } from "./onboardingDraft";
import type { AnswerCommitIntent } from "./onboardingAnswerCommit";
import {
  commitIntentFromKey,
  isChoiceActivationKey,
  isChoiceTraversalKey,
} from "./onboardingAnswerCommit";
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
  /**
   * Commits the answers a deliberate signal has finished with.
   *
   * The step reports the signal rather than deciding the outcome: the rail is the only holder of the
   * step order and of whether the answers it does not show are complete.
   */
  onCommit(goal: DraftGoal, intent: AnswerCommitIntent): void;
};

/**
 * The goal step: the closed goal type, a short title and the outcome that reaching it means.
 *
 * The step deliberately offers no upload and no address field. A role goal's job advert and CV are
 * added on the goal page immediately after this rail, because no journey exists yet for an input to
 * belong to: an upload here would either have nowhere to go or would create the journey early, which
 * ADR-015 §2 rules out. The step says so in plain text so the reader is not left looking for a
 * control that is missing.
 *
 * **The answers commit themselves.** Activating a goal type, pressing Enter in the title and leaving
 * either field are deliberate signals, and each one commits what is on the screen. The outcome is a
 * text area, so Enter there is a newline and Ctrl or Command with Enter is the signal that the step
 * is done. Nothing here validates or advances: the rail does, from the answers the signal carries.
 * @param props The goal answers, the step's messages, the change handler and the commit handler.
 * @returns The goal step.
 */
export function GoalStep({
  prefix,
  goal,
  showErrors,
  summaryRef,
  onChange,
  onCommit,
}: GoalStepProps): JSX.Element {
  const errors = showErrors ? validateGoalStep(goal) : [];
  const access = createFieldAccess(prefix, errors);
  const typeHintId = `${prefix}-goal-type-hint`;
  const advertNoteId = `${prefix}-goal-advert-note`;
  // A browser moves the checked radio during the arrow key's default action and reports that move as
  // a change, so the key that caused it has to be remembered until the change arrives: traversing
  // the options states a value but is not a decision to leave the step.
  const traversed = useRef(false);

  /**
   * Commits one goal kind as the answer to the type question.
   * @param type The goal kind the learner activated or traversed to.
   * @param intent What the signal asks for; a traversal commits the value and nothing more.
   */
  const commitType = (type: GoalType, intent: AnswerCommitIntent): void => {
    onCommit({ ...goal, type }, intent);
  };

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
                // Two signals can commit a choice and they are never both a new answer: a click that
                // changes the choice arrives as a change event, and a click that repeats the choice
                // it already has arrives as a click. Reading each for its own case keeps one
                // activation to one write, which is what the rail's commit ledger then enforces for
                // the Enter and blur that can follow.
                onClick={() => {
                  if (goal.type === type) {
                    commitType(type, "activate");
                  }
                }}
                onChange={() => {
                  // The arrow key that moved the selection has already been recorded, so the change
                  // it causes states the new value without leaving the step.
                  const traversing = traversed.current;
                  traversed.current = false;
                  commitType(type, traversing ? "traverse" : "activate");
                }}
                onKeyDown={(event) => {
                  if (isChoiceTraversalKey(event)) {
                    traversed.current = true;
                    return;
                  }
                  if (!isChoiceActivationKey(event)) {
                    return;
                  }
                  // Space activates a native radio by itself; handling both keys here keeps the
                  // activation rule in one place and stops the native click following this one.
                  event.preventDefault();
                  commitType(type, "activate");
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
            onBlur={() => {
              onCommit(goal, "leave");
            }}
            onChange={(event) => {
              onChange({ ...goal, title: event.target.value });
            }}
            onKeyDown={(event) => {
              const intent = commitIntentFromKey(event, { multiline: false });
              if (intent === null) {
                return;
              }
              event.preventDefault();
              onCommit(goal, intent);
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
            onBlur={() => {
              onCommit(goal, "leave");
            }}
            onChange={(event) => {
              onChange({ ...goal, outcome: event.target.value });
            }}
            onKeyDown={(event) => {
              // An unmodified Enter stays a newline in this answer; only the explicit finish
              // signal leaves the field, so the outcome keeps the line breaks the learner typed.
              const intent = commitIntentFromKey(event, { multiline: true });
              if (intent === null) {
                return;
              }
              event.preventDefault();
              onCommit(goal, intent);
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
