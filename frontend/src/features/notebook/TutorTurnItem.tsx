import type { JSX } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import type { AssistanceLevel, LessonCitation } from "../../api/sessions";
import type { CitedSource } from "./citationSource";
import { CitationMarkers } from "./CitationMarkers";
import type { ChatEntry } from "./useTutorConversation";
import styles from "./NotebookPage.module.css";

/** Props of one transcript entry. */
export type TutorTurnItemProps = {
  /** The entry to render: a learner message, a tutor answer, a draft or a refusal. */
  readonly entry: ChatEntry;
  /** The lookup that names each citation's source from the two published records. */
  readonly sourceOf: (snapshotId: string) => CitedSource;
  /** Reads the stored passage for the citation the learner activated. */
  readonly onOpenCitation: (citation: LessonCitation) => void;
  /** Puts a refused message back into the composer without sending it. */
  readonly onRestoreMessage: (text: string) => void;
};

/** The words each published assistance value is shown with. */
const ASSISTANCE_GLOSSES: Readonly<Record<AssistanceLevel, string>> = {
  unassisted: "written without a hint or the direct solution",
  hints: "written with a hint, and the hint view was recorded",
  direct_solution: "written with the direct solution, and its view was recorded",
  unknown: "the server published no assistance classification for this answer",
};

/**
 * Renders one transcript entry, with the role and turn index the session gave it.
 *
 * A learner's message is rendered as plain text, never as Markdown, because it is the learner's own
 * untrusted input. A tutor's answer is rendered through the sanitised Markdown pipeline and its
 * citations become markers under the answer; the passages stay in the inspector. An interrupted
 * draft is labelled as a draft and never presented as an answer, and a refused message keeps its own
 * text beside the typed failure with one control that restores it to the composer.
 * @param props The entry, the source lookup, the citation action and the restore action.
 * @returns The entry as one article.
 */
export function TutorTurnItem(props: TutorTurnItemProps): JSX.Element {
  const entry = props.entry;
  switch (entry.kind) {
    case "learner":
      return (
        <article className={styles.turn} aria-label={`Turn ${String(entry.index)}: your message`}>
          <p className={styles.turnRole}>
            Turn {String(entry.index)} · you
            {entry.restored ? " · restored from your session" : ""}
          </p>
          <p className={styles.learnerText}>{entry.text}</p>
        </article>
      );
    case "tutor":
      return (
        <article
          className={styles.turn}
          aria-label={`Turn ${String(entry.turn.index)}: tutor answer`}
        >
          <p className={styles.turnRole}>
            Turn {String(entry.turn.index)} · tutor
            {entry.restored ? " · restored from your session" : ""}
          </p>
          <MarkdownView markdown={entry.turn.text} />
          <p className={styles.statusLine}>
            Assistance: <span className={styles.badge}>{entry.turn.assistance}</span>{" "}
            {ASSISTANCE_GLOSSES[entry.turn.assistance]}
          </p>
          <CitationMarkers
            citations={entry.turn.citations}
            onOpen={props.onOpenCitation}
            sourceOf={props.sourceOf}
          />
        </article>
      );
    case "draft":
      return (
        <article className={styles.draft} aria-label="Interrupted draft">
          <p className={styles.turnRole}>
            Interrupted draft · {entry.draft.role === "tutor" ? "tutor" : "learner"}
            {entry.restored ? " · restored from your session" : ""}
          </p>
          <p className={styles.statusLine}>
            {entry.draft.interrupted
              ? "This text was retained when the answer stream was cut short. It was never validated, so it is not an answer and carries no citation."
              : "This draft was retained by the session. It was never validated."}
          </p>
          <p className={styles.learnerText}>{entry.draft.text}</p>
        </article>
      );
    case "refused":
      return (
        <article className={styles.refused} aria-label={`Turn ${String(entry.index)}: refused`}>
          <p className={styles.turnRole}>
            Turn {String(entry.index)} · your message · not committed
          </p>
          <p className={styles.learnerText}>{entry.text}</p>
          <p className={styles.statusLine}>
            {entry.failure.code === null ? null : (
              <>
                The server answered <span className={styles.mono}>{entry.failure.code}</span>.{" "}
              </>
            )}
            {entry.failure.message}
          </p>
          <button
            className={styles.button}
            onClick={() => props.onRestoreMessage(entry.text)}
            type="button"
          >
            Put this message back in the composer
          </button>
        </article>
      );
  }
}
