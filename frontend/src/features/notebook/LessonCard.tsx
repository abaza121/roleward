import { useCallback, useId, useState } from "react";
import type { JSX, ReactNode } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import type { SessionLesson } from "../../api/sessions";
import styles from "./LessonCard.module.css";

/** Props of the lesson card in the tutor column. */
export type LessonCardProps = {
  /** The lesson body and exercise the session pinned. */
  readonly lesson: SessionLesson;
  /**
   * Whether the activity this lesson serves is assessable.
   *
   * The page teaches only an activity the plan froze a rubric for, so this decides the initial
   * state: an assessable activity opens the card, because its reading and exercise are the material
   * the learner works from and a card that hid them until asked would put work behind a control.
   */
  readonly assessable: boolean;
  /** The page's control that opens another plan activity, rendered beside the disclosure. */
  readonly activityControl: ReactNode;
};

/**
 * Renders the lesson as one card in the conversation: the disclosure control, the reading and the
 * exercise.
 *
 * **The card holds the work, not the provenance.** The activity's title, its planned minutes, the
 * task, the answer action and the whole rubric are the page header's, and the lesson's pins and
 * identifiers live in the header's one `Lesson details` disclosure, so nothing here repeats them.
 * The control that opens another plan activity sits beside the disclosure toggle, which is why the
 * page hands it in as a slot rather than the card owning the selector.
 *
 * **Open by default when the activity is assessable.** The reading and the exercise are what the
 * learner works from, so the card opens on them; the rubric is not part of this card and stays
 * visible in the page header whether the card is open or collapsed. The learner may still collapse
 * it: the toggle is a native button carrying `aria-expanded` and `aria-controls`, and the sentence
 * beside it states the state in words, so the disclosure never relies on a glyph, a colour or the
 * mere presence of content.
 *
 * **No inline citation markers and no lesson citation list.** The body is rendered as the server
 * wrote it, through the one sanitised pipeline, without the markers the notebook used to place in
 * it. The exact stored passage of every validated citation stays one click away in the rail's
 * citation list and in the inspector, and the tutor's own claim citations stay under each answer,
 * so nothing here hides evidence: it removes a second copy of it.
 * @param props The pinned lesson, the flag and the page's activity control.
 * @returns The lesson card with its controls, its reading and its exercise.
 */
export function LessonCard({
  lesson,
  assessable,
  activityControl,
}: LessonCardProps): JSX.Element {
  const [expanded, setExpanded] = useState(assessable);
  const prefix = useId();
  const bodyId = `${prefix}-body`;
  const stateId = `${prefix}-state`;
  const bodyTitleId = `${prefix}-reading-title`;
  const exerciseTitleId = `${prefix}-exercise-title`;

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
      <div className={styles.controls}>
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
            ? "The lesson's reading and exercise are showing."
            : "The lesson is collapsed. The reading and its exercise are hidden until you expand it."}
        </p>
      </div>

      {/* The reading and the exercise leave the document together with the card's toggle state, so
          collapsing removes them from the tab order instead of hiding them visually. The rubric is
          not here: the page header owns it and keeps it visible while this card is collapsed. */}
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
        </div>
      ) : null}
    </section>
  );
}
