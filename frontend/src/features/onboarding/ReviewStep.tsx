import type { JSX } from "react";
import type { DraftAvailability, DraftGoal, DraftSkill } from "./onboardingDraft";
import type { ReviewStage } from "./onboardingJourney";
import { GOAL_TYPE_LABELS, MODE_LABELS } from "./onboardingLabels";
import { stepHeadingIds, stepLabelOf } from "./onboardingSteps";
import type { OnboardingStepId } from "./onboardingTypes";
import styles from "./OnboardingRail.module.css";

/** What the review step shows and what its one action is currently doing. */
export type ReviewStepProps = {
  /** The signed-in address the review reports. */
  accountEmail: string;
  /** The goal answers the review summarises. */
  goal: DraftGoal;
  /** The selected skills the review summarises. */
  skills: readonly DraftSkill[];
  /** The availability answers the review summarises. */
  availability: DraftAvailability;
  /** Reads the human-readable label of one canonical skill identifier. */
  labelOf: (skillId: string) => string;
  /** What creating the journey is currently doing. */
  stage: ReviewStage;
  /** Returns the rail to the step that owns one section, with every answer intact. */
  onEdit(step: OnboardingStepId): void;
  /** Creates the journey; the only action on this step that writes to the server. */
  onCreate(): void;
};

/**
 * Reads the label of the chosen goal type.
 * @param goal The goal answers the review summarises.
 * @returns The chosen type's label, or a statement that it was not chosen.
 */
function goalTypeLabel(goal: DraftGoal): string {
  return goal.type === null ? "Not chosen" : GOAL_TYPE_LABELS[goal.type];
}

/**
 * Turns the availability answers into one sentence.
 *
 * The arithmetic is the same one the availability step showed — one weekly capacity per study week —
 * so the review repeats the figures the learner already confirmed instead of computing a second
 * version of them.
 * @param availability The availability answers the review summarises.
 * @returns The sentence, or `null` when the answers cannot be read as whole numbers.
 */
function describeAvailability(availability: DraftAvailability): string | null {
  const weeks = Number(availability.durationWeeks.trim());
  const hoursPerWeek = Number(availability.hoursPerWeek.trim());
  if (!Number.isInteger(weeks) || !Number.isInteger(hoursPerWeek)) {
    return null;
  }
  const cap =
    availability.totalCapHours.trim() === ""
      ? "no total ceiling"
      : `a ceiling of ${availability.totalCapHours.trim()} study hours in total`;
  return (
    `${MODE_LABELS[availability.mode]}: ${String(hoursPerWeek)} hours a week for ` +
    `${String(weeks)} study weeks, ${String(weeks * hoursPerWeek)} study hours in total, and ${cap}.`
  );
}

/**
 * The review step: a read-only summary of the four steps before one explicit create.
 *
 * Every section carries an Edit action that returns the rail to the step owning it, with the answers
 * still held by the device draft — so a change made from here loses nothing that was answered later,
 * and returning forwards again replays the same answers.
 *
 * **Every section heading is an `h3`.** The step heading the rail renders above this panel is an
 * `h2`, and `aria-labelledby` ties each section to its own heading, so the sections are the third
 * level of the page's outline and nothing between the two is skipped.
 *
 * There is exactly one action that writes: `Create journey`. It is the only place the rail commits a
 * journey, it disables itself while the request is in flight so a double submission cannot create
 * two, and nothing on this step generates or activates a plan. The skill profile was already
 * committed at step 3 and is deliberately not written again here.
 * @param props The four summaries, the create state and the two actions.
 * @returns The review step.
 */
export function ReviewStep({
  accountEmail,
  goal,
  skills,
  availability,
  labelOf,
  stage,
  onEdit,
  onCreate,
}: ReviewStepProps): JSX.Element {
  const availabilitySentence = describeAvailability(availability);
  const headings = stepHeadingIds();

  /**
   * Renders the Edit action of one section.
   * @param step Step the action returns to.
   * @param name Section name the action edits, in a sentence the button reads naturally in.
   * @returns The button that returns to that step.
   */
  const editAction = (step: OnboardingStepId, name: string): JSX.Element => (
    <button
      className={styles.secondaryButton}
      onClick={() => {
        onEdit(step);
      }}
      type="button"
    >
      Edit {name}
    </button>
  );

  return (
    <>
      <p className={styles.instruction}>
        This is everything your journey will be created from. Nothing is generated yet: no plan, no
        lesson and no learning path. You can change any answer before you create it.
      </p>
      <section aria-labelledby={headings.goal} className={styles.summarySection}>
        <h3 className={styles.summaryHeading} id={headings.goal}>
          {stepLabelOf("goal")}
        </h3>
        <dl className={styles.reviewList}>
          <dt>Kind</dt>
          <dd>{goalTypeLabel(goal)}</dd>
          <dt>Title</dt>
          <dd>{goal.title.trim() === "" ? "Not given" : goal.title.trim()}</dd>
          <dt>Outcome</dt>
          <dd>{goal.outcome.trim() === "" ? "Not given" : goal.outcome.trim()}</dd>
        </dl>
        <p className={styles.summaryNote}>
          {goal.type === "role"
            ? "Your job advert and CV are added on the goal page straight after this rail, once " +
              "the journey exists. Nothing is uploaded from here."
            : "This goal needs no advert; its targets come from the reviewed templates."}{" "}
          The goal itself is saved on that same page, so nothing here has written it yet.
        </p>
        {editAction("goal", "your goal")}
      </section>
      <section aria-labelledby={headings.skills} className={styles.summarySection}>
        <h3 className={styles.summaryHeading} id={headings.skills}>
          {stepLabelOf("skills")}
        </h3>
        <p>
          {skills.length === 1
            ? "1 target skill was chosen."
            : `${String(skills.length)} target skills were chosen.`}
        </p>
        {skills.length === 0 ? (
          <p className={styles.summaryNote}>No skill was chosen.</p>
        ) : (
          <ul className={styles.reviewList}>
            {skills.map((skill) => (
              <li key={skill.skillId}>
                {labelOf(skill.skillId)} —{" "}
                {skill.level === null ? "no level chosen" : `self-reported, ${skill.level}`}
                {skill.references.length === 0
                  ? ""
                  : `; experience you noted on this device: ${skill.references.join(", ")}`}
              </li>
            ))}
          </ul>
        )}
        <p className={styles.summaryNote}>
          Every level above is self-reported. The skill profile was saved when you left this step; a
          self-report is never evidence, and the experience notes stay on this device.
        </p>
        {editAction("skills", "your skills")}
      </section>
      <section aria-labelledby={headings.availability} className={styles.summarySection}>
        <h3 className={styles.summaryHeading} id={headings.availability}>
          {stepLabelOf("availability")}
        </h3>
        <p>
          {availabilitySentence ??
            "Your time budget is incomplete. Go back to answer it before you create the journey."}
        </p>
        {editAction("availability", "your availability")}
      </section>
      <section aria-labelledby={headings.account} className={styles.summarySection}>
        <h3 className={styles.summaryHeading} id={headings.account}>
          {stepLabelOf("account")}
        </h3>
        <p>Signed in as {accountEmail}.</p>
        <p className={styles.summaryNote}>
          Changing which account reviews this journey means signing out of this one, so this section
          is stated rather than edited here.
        </p>
        {editAction("account", "your account")}
      </section>
      {stage.kind === "failed" ? (
        <div className={styles.alert} role="alert">
          <p className={styles.alertTitle}>Your journey was not created</p>
          <p>{stage.message}</p>
          <p>Every answer above is still here. Choose Create journey to send it again.</p>
        </div>
      ) : null}
      <div className={styles.actions}>
        <button
          className={styles.button}
          disabled={stage.kind === "creating"}
          onClick={onCreate}
          type="button"
        >
          {stage.kind === "creating" ? "Creating your journey…" : "Create journey"}
        </button>
      </div>
      {stage.kind === "creating" ? (
        <p className={styles.stepState} role="status">
          Creating your journey. Nothing has been generated yet.
        </p>
      ) : null}
    </>
  );
}
