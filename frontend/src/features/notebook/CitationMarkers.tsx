import type { JSX } from "react";
import { CitationAnchor } from "../../components/CitationAnchor";
import type { LessonCitation } from "../../api/sessions";
import type { CitedSource } from "./citationSource";
import { citationLocator, citationRecord } from "./citationSource";
import styles from "./NotebookPage.module.css";

/** Props of one answer's citation markers. */
export type CitationMarkersProps = {
  /** Every citation the answer declared, in the order the answer lists them. */
  readonly citations: readonly LessonCitation[];
  /** The lookup that names each citation's source from the two published records. */
  readonly sourceOf: (snapshotId: string) => CitedSource;
  /** Reads the stored passage for the citation the learner activated. */
  readonly onOpen: (citation: LessonCitation) => void;
};

/**
 * Renders one tutor answer's citation markers under the answer, never the passages they quote.
 *
 * A validated citation is the shared keyboard-reachable marker: activating it hands its own span to
 * the inspector, which reads the stored excerpt. A citation the server recorded as unsupported is
 * rendered in the shared unavailable state with its span identifier, because presenting a control
 * that cannot show evidence would suggest an excerpt that does not exist. Only published text is
 * printed beside each marker — the source title and the citation's display locator — and the
 * excerpt stays in the inspector.
 * @param props The answer's citations, the source lookup and the open action.
 * @returns The labelled marker list, or nothing when the answer cited nothing.
 */
export function CitationMarkers(props: CitationMarkersProps): JSX.Element | null {
  if (props.citations.length === 0) {
    return null;
  }
  return (
    <section className={styles.citations} aria-label="Sources cited by this answer">
      <ul className={styles.citationList}>
        {props.citations.map((citation, index) => {
          const source = props.sourceOf(citation.snapshot_id);
          // Only a citation the server validated can be opened: an unsupported one keeps the
          // shared unavailable state, with the identifier the answer declared.
          const record =
            citation.validation === "validated" ? citationRecord(citation, source) : null;
          return (
            <li className={styles.citationItem} key={citation.span_id}>
              <CitationAnchor
                citation={record}
                citationId={citation.span_id}
                marker={index + 1}
                onSelect={() => props.onOpen(citation)}
              />
              {/* The marker's text is published metadata; the excerpt is not part of it. */}
              <span className={styles.citationText}>
                {source.title} — {citationLocator(citation, source)}
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
