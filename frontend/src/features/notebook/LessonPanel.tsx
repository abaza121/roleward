import { useId, useMemo } from "react";
import type { JSX } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import type { CitationEntry, CitationRecord } from "../../components/CitationAnchor";
import type { LessonCitation, SessionLesson, TutorRubric } from "../../api/sessions";
import type { CitedSource } from "./citationSource";
import { citationRecord } from "./citationSource";
import styles from "./NotebookPage.module.css";

/** Props of the lesson region. */
export type LessonPanelProps = {
  /** The session's pinned lesson: body, exercise and the citations the server validated. */
  readonly lesson: SessionLesson;
  /** The rubric the session started on, with every criterion visible. */
  readonly rubric: TutorRubric;
  /** The lookup that names each citation's source from the two published records. */
  readonly sourceOf: (snapshotId: string) => CitedSource;
  /** Reads the stored passage for the citation the learner activated. */
  readonly onOpenCitation: (citation: LessonCitation) => void;
};

/**
 * Renders the frozen lesson, its exercise and the whole rubric before any help is requested.
 *
 * The body and the exercise are the server's own Markdown, rendered through the one sanitised
 * pipeline; this page never derives, edits or re-cites either. The rubric is printed in full —
 * statement, required and critical flags, and the observable evidence an assessor would point at —
 * so a criterion cannot appear after the learner has already asked for an answer. The region also
 * states that the page judges nothing: the rubric's flags and the server's later assessment are the
 * only judgement, and completion is not presented as an outcome.
 * @param props The pinned lesson, its rubric, the source lookup and the citation action.
 * @returns The lesson region with its exercise and rubric.
 */
export function LessonPanel(props: LessonPanelProps): JSX.Element {
  const { lesson, rubric, sourceOf, onOpenCitation } = props;
  const prefix = useId();
  const titleId = `${prefix}-title`;
  const bodyTitleId = `${prefix}-body-title`;
  const exerciseTitleId = `${prefix}-exercise-title`;
  const rubricTitleId = `${prefix}-rubric-title`;

  // The shared renderer receives the citations the lesson declares, each resolved to published
  // metadata only. The record objects are kept in a map so the selection handler can name the
  // citation whose record the marker handed back, without parsing the record's text.
  const { entries, byRecord } = useMemo(() => {
    const recordMap = new Map<CitationRecord, LessonCitation>();
    const list: CitationEntry[] = lesson.citations.map((citation) => {
      if (citation.validation !== "validated") {
        return { citationId: citation.span_id, citation: null };
      }
      const record = citationRecord(citation, sourceOf(citation.snapshot_id));
      recordMap.set(record, citation);
      return { citationId: citation.span_id, citation: record };
    });
    return { entries: list, byRecord: recordMap };
  }, [lesson.citations, sourceOf]);

  /**
   * Opens the inspector for the citation whose record a marker handed back.
   * @param record The record the shared marker passed to its selection handler.
   * @returns Nothing; the page's inspector renders the read on its next pass.
   */
  const select = (record: CitationRecord): void => {
    const citation = byRecord.get(record);
    if (citation !== undefined) {
      onOpenCitation(citation);
    }
  };

  return (
    <section className={styles.region} aria-labelledby={titleId}>
      <div className={styles.regionHeader}>
        <h2 className={styles.regionTitle} id={titleId}>
          Lesson
        </h2>
        <p className={styles.regionLede}>
          This is the version the session was started on. The rubric below is the one the session
          was started with, and it is visible before you ask for any help.
        </p>
      </div>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Lesson version</dt>
          <dd className={styles.factValue}>{String(props.lesson.version)}</dd>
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
            <span className={styles.mono}>{rubric.id}</span> at version{" "}
            {rubric.version}
          </dd>
        </div>
      </dl>

      <section className={styles.subregion} aria-labelledby={bodyTitleId}>
        <h3 className={styles.subtitle} id={bodyTitleId}>
          Reading
        </h3>
        <MarkdownView
          citations={entries}
          markdown={lesson.body}
          onCitationSelect={select}
        />
      </section>

      <section className={styles.subregion} aria-labelledby={exerciseTitleId}>
        <h3 className={styles.subtitle} id={exerciseTitleId}>
          Exercise
        </h3>
        <MarkdownView markdown={lesson.exercise} />
      </section>

      <section className={styles.subregion} aria-labelledby={rubricTitleId}>
        <h3 className={styles.subtitle} id={rubricTitleId}>
          How the work will be judged
        </h3>
        {/* An empty rubric is a published state, not a missing region. */}
        {rubric.criteria.length === 0 ? (
          <p className={styles.notice}>
            The rubric published no criterion, so this page has nothing to show before you ask for
            help.
          </p>
        ) : (
          <ul className={styles.criteria}>
            {rubric.criteria.map((criterion, index) => (
              <li className={styles.criterion} key={criterion.id}>
                <h4 className={styles.criterionTitle}>
                  Criterion {index + 1}: {criterion.statement}
                </h4>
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
          Nothing on this page judges your work. The flags above and the server's later assessment
          are the only judgement, and finishing an activity is not an outcome by itself.
        </p>
      </section>
    </section>
  );
}
