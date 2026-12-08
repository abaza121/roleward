/**
 * One evidence identifier list, rendered as same-page links into the page's register.
 *
 * The list is built from the identifiers a document carried, so it never derives evidence from a
 * coverage state, a reason or a priority. Each identifier is visible text and, when the page holds an
 * anchor for it, a fragment link to that identifier's register entry; a missing anchor stays plain
 * text rather than becoming a link to nowhere. An empty list is an explicit sentence, so the
 * absence is stated in words instead of inferred from a missing element or a colour.
 */
import type { JSX } from "react";
import styles from "./ProgressPage.module.css";

/** Props of one evidence identifier list. */
export type EvidenceLinksProps = {
  /** Evidence identifiers exactly as the document carried them; empty when nothing is cited. */
  readonly evidenceIds: readonly string[];
  /** Anchor of each identifier inside this page, looked up rather than rebuilt. */
  readonly anchors: ReadonlyMap<string, string>;
  /** Accessible name of the list, naming the row or recommendation the evidence belongs to. */
  readonly label: string;
  /** Sentence shown instead of a list when no identifier is recorded here. */
  readonly emptyMessage: string;
};

/**
 * Renders the evidence identifiers one row or recommendation carries.
 *
 * @param props Identifiers, their anchors, the list's name and the empty-state sentence.
 * @returns The identifier list, or the sentence stating that nothing is recorded.
 */
export function EvidenceLinks({
  evidenceIds,
  anchors,
  label,
  emptyMessage,
}: EvidenceLinksProps): JSX.Element {
  // An empty list is stated as a sentence, so the absence is never inferred from an empty element.
  if (evidenceIds.length === 0) {
    return <p className={styles.none}>{emptyMessage}</p>;
  }

  return (
    <ul className={styles.identifierList} aria-label={label}>
      {evidenceIds.map((evidenceId) => {
        const anchor = anchors.get(evidenceId);
        return (
          <li className={styles.identifier} key={evidenceId}>
            {anchor === undefined ? (
              // Without an anchor the identifier stays text rather than becoming a dead link.
              <code>{evidenceId}</code>
            ) : (
              <a className={styles.identifierLink} href={`#${anchor}`}>
                {evidenceId}
              </a>
            )}
          </li>
        );
      })}
    </ul>
  );
}
