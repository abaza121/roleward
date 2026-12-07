/*
 * The saved-journey view's one card: the activity the approved plan schedules next.
 *
 * The card renders a decision it is handed, not the reads behind it. `journeyRecommendation.ts`
 * decides which of the five states applies, and this module states it: the activity's own title,
 * the planned minutes, the report's reason and exactly one filled action. A launch into Notebook is
 * rendered only for an activity the activities read proved assessable, and the link is built by
 * `notebookLaunchPath` — the one producer — so the card cannot invent a second launch address.
 *
 * The card is the only place in this view that may claim what comes next, so nothing here counts
 * elapsed time, promises mastery or offers an approval: first start belongs to the `StartLearning`
 * card the page renders for a journey with no approved plan.
 */
import { useId } from "react";
import type { JSX } from "react";
import { Link } from "react-router";
import { notebookLaunchPath } from "../notebook/notebookLaunch";
import { plannedEffortLine } from "./journeyRecommendation";
import type { RecommendationView } from "./journeyRecommendation";
import styles from "./NextActivityCard.module.css";

/** Eyebrow that names the card's subject at both widths. */
const EYEBROW = "Next activity";

/** Sentence stating that the approved plan schedules nothing to continue. */
const NOTHING_SCHEDULED = "Your approved plan schedules no activity to continue.";

/** Sentence stating that the recommendation is being checked against the approved plan. */
const CHECKING = "Checking this activity against your approved plan.";

/** Sentence stating that the recommendation could not be checked against the approved plan. */
const UNVERIFIED = "This activity could not be verified against your approved plan.";

/** Sentence stating why a reading activity has no lesson to open. */
const NO_LESSON = "Notebook has no assessed lesson for this reading.";

/** Label of the one filled action for an activity Notebook can teach and assess. */
const CONTINUE_LABEL = "Continue learning";

/** Label of the one filled action when the activity's lesson cannot be opened. */
const PATH_LABEL = "Open your path";

/** Label of the quiet action that opens the plan page. */
const PLAN_LABEL = "Open your plan";

/** Label of the secondary action that opens the reading in Notebook without a lesson. */
const READ_LABEL = "Read it in Notebook";

/** Address of the plan page, which explains a plan and the activities it schedules. */
const PLAN_PATH = "/app/journey/plan";

/** Address of the path page, where a reading is opened and the order of work is explained. */
const PATH_PATH = "/app/journey/path";

/** Props of the recommendation card. */
export type NextActivityCardProps = {
  /** The state the page decided, with display facts copied from its two reads. */
  readonly recommendation: RecommendationView;
};

/**
 * Writes the state sentence of the recommendation, when it has one.
 *
 * Only the three states where Notebook cannot open an assessed lesson carry a sentence: a verified
 * activity needs no explanation, and the empty recommendation is stated by the card's body.
 * @param recommendation The state the card presents.
 * @returns The sentence to render, or null when the state needs none.
 */
function statusSentence(recommendation: RecommendationView): string | null {
  switch (recommendation.kind) {
    case "pending":
      return CHECKING;
    case "unverified":
      return UNVERIFIED;
    case "unassessable":
      return NO_LESSON;
    case "assessable":
    case "none":
      return null;
  }
}

/**
 * Builds the action row of one recommendation state.
 *
 * Exactly one filled action is ever produced. A launch is offered only from the states the
 * activities read settled: an assessable activity gets the exact launch as the primary action, an
 * unassessable one gets Path as the primary and the same launch as a quiet link, and no launch is
 * produced for an activity the page could not verify or is still checking.
 * @param recommendation The state the card presents.
 * @returns The action row, or null while no action may be offered yet.
 */
function actionsOf(recommendation: RecommendationView): JSX.Element | null {
  switch (recommendation.kind) {
    case "assessable":
      return (
        <Link
          className={styles.primary}
          to={notebookLaunchPath(recommendation.activityId, recommendation.planVersion)}
        >
          {CONTINUE_LABEL}
        </Link>
      );
    case "unassessable":
      return (
        <>
          <Link className={styles.primary} to={PATH_PATH}>
            {PATH_LABEL}
          </Link>
          <Link
            className={styles.secondary}
            to={notebookLaunchPath(recommendation.activityId, recommendation.planVersion)}
          >
            {READ_LABEL}
          </Link>
        </>
      );
    case "unverified":
    case "none":
      return (
        <Link className={styles.primary} to={PLAN_PATH}>
          {PLAN_LABEL}
        </Link>
      );
    case "pending":
      return null;
  }
}

/**
 * The next approved activity, or the honest state that stands in for it.
 *
 * The section is labelled by its own heading, so a screen reader announces the activity the card
 * states rather than the eyebrow. Display facts are rendered as reads published them: the reason
 * appears verbatim, the minutes are always labelled as planned, and the activity type appears only
 * when the activities read published one.
 * @param props The decided recommendation state.
 * @returns The card.
 */
export function NextActivityCard({ recommendation }: NextActivityCardProps): JSX.Element {
  const titleId = useId();
  const status = statusSentence(recommendation);
  const actions = actionsOf(recommendation);

  return (
    <section className={styles.card} aria-labelledby={titleId}>
      {recommendation.kind === "none" ? (
        <>
          <h2 className={styles.title} id={titleId}>
            {EYEBROW}
          </h2>
          <p className={styles.reason}>{NOTHING_SCHEDULED}</p>
        </>
      ) : (
        <>
          <p className={styles.eyebrow}>{EYEBROW}</p>
          <h2 className={styles.title} id={titleId}>
            {recommendation.title}
          </h2>
          <p className={styles.meta}>
            {plannedEffortLine(
              recommendation.minutes,
              // Only the two verified states carry the stored type; a card that has not read the
              // plan record states its planned minutes alone rather than guessing one.
              "activityType" in recommendation ? recommendation.activityType : null,
            )}
          </p>
          <p className={styles.reason}>{recommendation.reason}</p>
          {status === null ? null : <p className={styles.status}>{status}</p>}
        </>
      )}
      {actions === null ? null : <div className={styles.actions}>{actions}</div>}
    </section>
  );
}
