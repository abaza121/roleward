import type { JSX } from "react";
import styles from "./ReadinessPage.module.css";

/**
 * Props of one evidence identifier list.
 *
 * The list is rendered from the identifiers the report carried, so it never derives evidence from a
 * coverage state, a reason or a priority.
 */
export type EvidenceLinksProps = {
  /** Evidence identifiers exactly as the report carried them; empty when a row cites none. */
  readonly evidenceIds: readonly string[];
  /**
   * Anchor of each identifier inside this page, looked up rather than rebuilt.
   *
   * The page owns the register and its anchors, so the same identifier resolves to the same place
   * in every row that cites it.
   */
  readonly anchors: ReadonlyMap<string, string>;
  /** Accessible name of the list, naming the row or action the evidence belongs to. */
  readonly label: string;
  /** Sentence shown instead of a list when the report cites no evidence here. */
  readonly emptyMessage: string;
};

/**
 * Renders the evidence identifiers one row or recommendation carries.
 *
 * Each identifier is visible text and, when the page holds an anchor for it, a same-page link to
 * that identifier's entry in the report's evidence register. The link's target is a fragment, so
 * activating it never navigates away from the report and never reaches a route this build does not
 * publish. A missing anchor is rendered as plain text rather than as a link to nowhere, so the
 * identifier stays readable even then.
 *
 * An empty list is an explicit sentence instead of an empty list element: the absence of evidence
 * is stated in words, so no reader has to infer it from a missing element or a colour.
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
