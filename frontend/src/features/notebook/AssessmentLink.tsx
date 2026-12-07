/**
 * The notebook's one explicit action into the assessed answer.
 *
 * The assessment page reads its frozen target from the router entry the lesson writes, and only
 * this page holds that target, so without this action the assessment step is reachable only by a
 * direct visit. The action is offered in the page's ready state alone — once the lesson, the pack,
 * the rubric and the session are known — and it is absent while anything is still unread, while a
 * pack is blocked, and while a limited pack waits for the learner's decision.
 *
 * **One shape, one reader.** The candidate is assembled from the session start's own documents and
 * then read by the assessment page's exported validator, so the state carried is exactly the shape
 * that page accepts. A candidate the validator rejects — a rubric with no criterion, a version that
 * is not a whole number — renders no action at all rather than a target the other end would refuse.
 *
 * **Nothing is persisted.** No browser storage, no query parameter and no module-level variable
 * carries the target: the router entry's `state` is the only copy, and a reload of the assessment
 * route falls back to that page's own honest "open this from the lesson" state.
 */
import { useId } from "react";
import type { JSX } from "react";
import { Link } from "react-router";
import type { SessionStart } from "../../api/sessions";
import type { AssessmentTarget } from "../assessment/assessmentTarget";
import { readAssessmentTarget } from "../assessment/assessmentTarget";
import styles from "./NotebookPage.module.css";

/** Address the assessment step will be mounted at once the shell wires that route. */
const ASSESSMENT_PATH = "/app/journey/assessment";

/** What the action says it opens, so the destination is named before a click. */
const ACTION_LABEL = "Write an answer for this lesson";

/** Props of the notebook's assessment action. */
export type AssessmentLinkProps = {
  /** Journey the notebook was opened for, from the caller's authorised read. */
  readonly journeyId: string;
  /** The session start's response: the activity, lesson, rubric and session the bootstrap holds. */
  readonly start: SessionStart;
};

/**
 * Offers the action that opens the assessment step with the frozen target it validates.
 *
 * The target's members are taken from the session start the bootstrap already holds and are never
 * re-read from a route: the activity the session answers, the session identifier, the lesson
 * version and pack pins the lesson was materialised from, and the rubric version frozen before the
 * learner wrote. The rubric's criteria are passed as the record published them, and the validator
 * constructs the target member by member, so no unchecked value reaches the other page.
 * @param props Journey identifier and the session start the bootstrap settled on.
 * @returns The labelled assessment region with its one link, or nothing when the target is
 *   incomplete.
 */
export function AssessmentLink({ journeyId, start }: AssessmentLinkProps): JSX.Element | null {
  const titleId = useId();

  // Every member comes from documents the bootstrap already holds: the activity the session
  // answers, the session identifier, the lesson version and pack pins, and the rubric record.
  const candidate: unknown = {
    journeyId,
    activityId: start.activity.id,
    sessionId: start.session.id,
    lessonVersion: start.lesson.version,
    pack: {
      packId: start.lesson.pack.pack_id,
      version: start.lesson.pack.version,
    },
    rubric: {
      id: start.rubric.id,
      version: start.rubric.version,
      criteria: start.rubric.criteria,
    },
  };
  // The assessment page's own validator reads the candidate, so a target it rejects is not offered
  // here: an incomplete lesson, session or rubric produces no action instead of a refused target.
  const target: AssessmentTarget | null = readAssessmentTarget(candidate);
  if (target === null) {
    return null;
  }

  return (
    <section className={styles.region} aria-labelledby={titleId}>
      <h2 className={styles.regionTitle} id={titleId}>
        Assessment
      </h2>
      <p className={styles.regionLede}>
        Your answer is judged against the lesson version, the pack and the rubric this session
        started on. The link below opens the assessment step with exactly those frozen versions;
        nothing about them is stored on this page, so a reload asks you to open it from here again.
      </p>
      <p className={styles.statusLine}>
        <Link className={styles.assessmentLink} state={target} to={ASSESSMENT_PATH}>
          {ACTION_LABEL}
        </Link>
      </p>
    </section>
  );
}
