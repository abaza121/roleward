import { useCallback, useId, useState } from "react";
import type { JSX, ReactNode } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import { AssessmentLink } from "./AssessmentLink";
import type { SessionLesson, SessionStart, TutorRubric } from "../../api/sessions";
import styles from "./LessonCard.module.css";

/** Props of the lesson card in the tutor column. */
export type LessonCardProps = {
  /** Journey the notebook was opened for, which the assessment action passes on. */
  readonly journeyId: string;
  /** The session start: the activity, lesson, pack pin, rubric and session the page holds. */
  readonly start: SessionStart;
  /** The lesson body, exercise and citations the session pinned. */
  readonly lesson: SessionLesson;
  /** The rubric the session started on, shown in full whenever the card is open. */
  readonly rubric: TutorRubric;
  /**
   * Whether the activity this lesson serves is assessable.
   *
   * The page teaches only an activity the plan froze a rubric for, so this decides the initial
   * state: an assessable activity opens the card, because its rubric belongs in front of the
   * learner before they write anything.
   */
  readonly assessable: boolean;
  /** The page's control that opens another plan activity, rendered beside the context line. */
  readonly activityControl: ReactNode;
};

/**
 * Renders the lesson as one card in the conversation: a context line, a collapsible body and the
 * one action into the assessment step.
 *
 * **The context line is always visible.** It names the activity, the lesson version, the objective
 * and the rubric the work is judged against, so a collapsed card still says which lesson the tutor
 * is teaching. The control that opens another plan activity sits beside it, which is why the page
 * hands it in as a slot rather than the card owning the selector.
 *
 * **Open by default when the activity is assessable.** The rubric is what the learner's work is
 * judged against, so a card that hid it until asked would put the criteria after the answer. The
 * learner may still collapse it: the toggle is a native button carrying `aria-expanded` and
 * `aria-controls`, and the sentence beside it states the state in words, so the disclosure never
 * relies on a glyph, a colour or the mere presence of content.
 *
 * **No inline citation markers and no lesson citation list.** The body is rendered as the server
 * wrote it, through the one sanitised pipeline, without the markers the notebook used to place in
 * it. The exact stored passage of every validated citation stays one click away in the rail's
 * citation list and in the inspector, and the tutor's own claim citations stay under each answer,
 * so nothing here hides evidence: it removes a second copy of it.
 * @param props Journey, the session start, the pinned lesson, its rubric, the flag and the slot.
 * @returns The lesson card with its context line, disclosure, body, exercise, rubric and action.
 */
export function LessonCard({
  journeyId,
  start,
  lesson,
  rubric,
  assessable,
  activityControl,
}: LessonCardProps): JSX.Element {
  const [expanded, setExpanded] = useState(assessable);
  const prefix = useId();
  const bodyId = `${prefix}-body`;
  const stateId = `${prefix}-state`;
  const bodyTitleId = `${prefix}-reading-title`;
  const exerciseTitleId = `${prefix}-exercise-title`;
  const rubricTitleId = `${prefix}-rubric-title`;

  /**
   * Toggles the card between open and collapsed.
   *
   * The new state reaches a screen reader through the sentence the toggle names with
   * `aria-describedby` as well as through `aria-expanded`, so a reader who cannot see the region
   * disappear still learns what happened.
   */
  const toggle = useCallback((): void => {
    setExpanded((current) => !current);
  }, []);

  return (
    <section aria-label="Lesson" className={styles.card}>
      <div className={styles.context}>
        {/* The context line: which activity is being taught, and the four published pins the
            lesson was materialised and judged against. Every value is the server's own, so a
            collapsed card still states exactly what the work is measured by. */}
        <p className={styles.contextLine}>
          <span className={styles.contextTerm}>Lesson context: </span>
          {start.activity.title}
        </p>
        <dl className={styles.facts}>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Lesson version</dt>
            <dd className={styles.factValue}>{String(lesson.version)}</dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Objective</dt>
            <dd className={styles.factValue}>
              <span className={styles.mono}>{lesson.objective_id}</span> at version{" "}
              {String(lesson.objective_version)}
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Pack</dt>
            <dd className={styles.factValue}>
              <span className={styles.mono}>{lesson.pack.pack_id}</span> at version{" "}
              {String(lesson.pack.version)}
            </dd>
          </div>
          <div className={styles.fact}>
            <dt className={styles.factTerm}>Rubric</dt>
            <dd className={styles.factValue}>
              <span className={styles.mono}>{rubric.id}</span> at version {rubric.version}
            </dd>
          </div>
        </dl>
        <div className={styles.actions}>
          <button
            aria-controls={bodyId}
            aria-describedby={stateId}
            aria-expanded={expanded}
            className={styles.toggle}
            onClick={toggle}
            type="button"
          >
            {expanded ? "Collapse the lesson" : "Expand the lesson"}
          </button>
          {activityControl}
        </div>
        <p className={styles.state} id={stateId} role="status">
          {expanded
            ? "The lesson body, its exercise and the whole rubric are showing."
            : "The lesson is collapsed. The body, its exercise and the rubric are hidden until you expand it."}
        </p>
      </div>

      {/* The body, the exercise and the rubric leave the document together with the card's toggle
          state, so collapsing removes them from the tab order instead of hiding them visually. */}
      {expanded ? (
        <div className={styles.body} id={bodyId}>
          <section className={styles.region} aria-labelledby={bodyTitleId}>
            <h2 className={styles.regionTitle} id={bodyTitleId}>
              Reading
            </h2>
            {/* The lesson's own Markdown through the one sanitised pipeline, with no markers. */}
            <MarkdownView markdown={lesson.body} />
          </section>

          <section className={styles.region} aria-labelledby={exerciseTitleId}>
            <h2 className={styles.regionTitle} id={exerciseTitleId}>
              Exercise
            </h2>
            <MarkdownView markdown={lesson.exercise} />
          </section>

          <section className={styles.region} aria-labelledby={rubricTitleId}>
            <h2 className={styles.regionTitle} id={rubricTitleId}>
              How the work will be judged
            </h2>
            {/* An empty rubric is a published state, not a missing region. */}
            {rubric.criteria.length === 0 ? (
              <p className={styles.notice}>
                The rubric published no criterion, so this page has nothing to show before you ask
                for help.
              </p>
            ) : (
              <ul className={styles.criteria}>
                {rubric.criteria.map((criterion, index) => (
                  <li className={styles.criterion} key={criterion.id}>
                    <h3 className={styles.criterionTitle}>
                      Criterion {index + 1}: {criterion.statement}
                    </h3>
                    <p className={styles.criterionFlags}>
                      <span className={styles.badge}>
                        {criterion.required ? "required" : "optional"}
                      </span>{" "}
                      <span className={styles.badge}>
                        {criterion.critical ? "critical" : "not critical"}
                      </span>
                    </p>
                    <p className={styles.statusLine}>
                      <span className={styles.factTerm}>Observable evidence: </span>
                      {criterion.observable_evidence}
                    </p>
                  </li>
                ))}
              </ul>
            )}
            {/* The page states what it does not claim: no judgement and no completion outcome. */}
            <p className={styles.notice}>
              Nothing on this page judges your work. The flags above and the server&rsquo;s later
              assessment are the only judgement, and finishing an activity is not an outcome by
              itself.
            </p>
          </section>

          {/* The one action into the assessment step, offered inside the lesson it belongs to. */}
          <AssessmentLink journeyId={journeyId} start={start} />
        </div>
      ) : null}
    </section>
  );
}
