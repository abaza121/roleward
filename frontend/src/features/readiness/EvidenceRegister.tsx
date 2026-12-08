import { useId } from "react";
import type { JSX } from "react";
import { evidenceAnchorId } from "./readinessView";
import type { EvidenceCitation } from "./readinessView";
import styles from "./ReadinessPage.module.css";

/** Props of the report's evidence register. */
export type EvidenceRegisterProps = {
  /** Every evidence identifier the report cites, once each, in first-seen order. */
  readonly citations: readonly EvidenceCitation[];
  /** Anchor prefix of this page instance, so the register's entries and the row links agree. */
  readonly prefix: string;
};

/**
 * Renders one citation entry's cited-by facts.
 *
 * The entry states which requirements cite the identifier and whether the next action does, which
 * are the report's own references: no entry claims what the evidence proves.
 * @param props Citation whose frames of reference are listed.
 * @returns The cited-by sentence and its list, or nothing when the citation has no reference.
 */
function CitedBy({ citation }: { readonly citation: EvidenceCitation }): JSX.Element | null {
  if (citation.requirementIds.length === 0 && !citation.citedByNextAction) {
    return null;
  }
  return (
    <>
      <p className={styles.fieldLabel}>Cited by</p>
      <ul className={styles.citedByList}>
        {citation.requirementIds.map((requirementId) => (
          <li key={requirementId}>
            Requirement <code>{requirementId}</code>
          </li>
        ))}
        {citation.citedByNextAction ? <li>The next action</li> : null}
      </ul>
    </>
  );
}

/**
 * Renders the report's evidence identifiers as one addressable register.
 *
 * The register exists so a row's evidence link has a target that stays inside this page: this
 * build publishes no evidence detail route, so a link to a record would be a link to nothing. Each
 * entry carries its identifier verbatim and the requirements that cite it, and the anchors are
 * positional so an untrusted identifier is never interpolated into an attribute value.
 *
 * A report that cites no evidence at all renders a sentence rather than an empty region, so the
 * absence is stated instead of implied.
 * @param props Citations of the report and this page instance's anchor prefix.
 * @returns The labelled register region.
 */
export function EvidenceRegister({ citations, prefix }: EvidenceRegisterProps): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Evidence identifiers in this report
      </h2>
      <p className={styles.body}>
        Every evidence identifier the report cites, once each, with the requirement rows and the
        next action that cite it. The links in the rows and the recommendation point at these
        entries, so they stay inside this page; this build publishes no separate evidence record
        page. The register repeats the identifiers and adds no judgement about what they prove.
      </p>
      {citations.length === 0 ? (
        <p className={styles.none}>No evidence identifier is cited in this report.</p>
      ) : (
        <ul className={styles.registerList}>
          {citations.map((citation, index) => (
            <li
              className={styles.registerEntry}
              id={evidenceAnchorId(prefix, index)}
              key={citation.evidenceId}
            >
              <p className={styles.registerIdentifier}>
                <code>{citation.evidenceId}</code>
              </p>
              <CitedBy citation={citation} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
