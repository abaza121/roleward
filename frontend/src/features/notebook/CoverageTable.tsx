import type { JSX } from "react";
import type { CoverageFacet } from "../../api/notebook";
import { describeCoverageState } from "./sourceVocabulary";
import styles from "./SourcesPanel.module.css";

/** Props of one rendered coverage report. */
export type CoverageTableProps = {
  /** Facets of one coverage report, exactly as the server published them. */
  readonly facets: readonly CoverageFacet[];
  /** Caption naming which report this table is, for example `Coverage the pack reports`. */
  readonly label: string;
};

/**
 * Renders one coverage report as a table of facets, their states and their evidence passages.
 *
 * A report with no facet is stated as absent rather than drawn as an empty table, because an empty
 * table reads as "nothing to see" while the contract publishes at least one facet per objective.
 * Each facet's state is the published token beside the sentence that explains it, so a reader who
 * cannot tell two colours apart still learns which facet is covered and which is missing.
 * @param props The report's facets and the caption naming it.
 * @returns The table, or one sentence stating that the report names no facet.
 */
export function CoverageTable({ facets, label }: CoverageTableProps): JSX.Element {
  if (facets.length === 0) {
    return <p className={styles.notice}>{label} names no facet.</p>;
  }

  return (
    <table className={styles.table}>
      <caption className={styles.tableCaption}>{label}</caption>
      <thead>
        <tr>
          <th scope="col">Facet</th>
          <th scope="col">State</th>
          <th scope="col">Evidence passages</th>
        </tr>
      </thead>
      <tbody>
        {facets.map((facet) => {
          const state = describeCoverageState(facet.status);
          return (
            <tr key={facet.facet}>
              <td>{facet.facet}</td>
              <td>
                <span className={styles.badge} data-state={facet.status}>
                  {state.token}
                </span>{" "}
                {state.gloss}
              </td>
              <td>{facet.passage_ids.length === 0 ? "none" : facet.passage_ids.join(", ")}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
