/**
 * The same-page register every evidence identifier cited on this page resolves to.
 *
 * The register exists so a coverage row's or the recommendation's evidence link has a target that
 * stays inside this page: this build publishes no evidence record page for either read, so a link to
 * a record would be a link to nothing. Each entry carries its identifier verbatim and the
 * requirement rows and recommendation that cite it; the page adds no judgement about what the
 * evidence proves. The anchors are positional, so an untrusted identifier is never interpolated into
 * an attribute value.
 */
import { useId } from "react";
import type { JSX } from "react";
import { evidenceAnchorId } from "./progressView";
import type { EvidenceUse } from "./progressView";
import styles from "./ProgressPage.module.css";

/** Props of the page's evidence register. */
export type EvidenceRegisterProps = {
  /** Every evidence identifier the page cites, once each, in first-seen order. */
  readonly uses: readonly EvidenceUse[];
  /** Anchor prefix of this page instance, so the register's entries and the citation links agree. */
  readonly prefix: string;
};

/**
 * Renders one citation entry's cited-by facts.
 *
 * The entry states which requirement rows cite the identifier and whether the recommendation does,
 * which are the documents' own references: no entry claims what the evidence demonstrates.
 * @param props Citation whose frames of reference are listed.
 * @returns The cited-by sentence and its list, or nothing when the citation has no citer.
 */
function CitedBy({ citation }: { readonly citation: EvidenceUse }): JSX.Element | null {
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
 * Renders the evidence identifiers this page cites as one addressable register.
 *
 * A page that cites no evidence renders a sentence rather than an empty region, so the absence is
 * stated instead of implied. The intro also states that these reads publish no rubric identifier,
 * which is why no link on this page points at a rubric.
 * @param props Citations of the page and this instance's anchor prefix.
 * @returns The labelled register region.
 */
export function EvidenceRegister({ uses, prefix }: EvidenceRegisterProps): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Evidence identifiers cited on this page
      </h2>
      <p className={styles.body}>
        Every evidence identifier the next action and the requirement rows cite, once each, with the
        rows and the recommendation that cite it. The links above and below point at these entries,
        so they stay inside this page. These reads publish no rubric identifier, so no link here
        points at a rubric, and no entry adds a judgement about what the evidence proves.
      </p>
      {uses.length === 0 ? (
        <p className={styles.none}>No evidence identifier is cited on this page.</p>
      ) : (
        <ul className={styles.registerList}>
          {uses.map((citation, index) => (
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
