import type { JSX } from "react";
import type { PackPreparation } from "../../api/notebook";
import {
  describeAuthority,
  describeCard,
  describeDecision,
  describeVisibility,
  provenanceOf,
} from "./sourceVocabulary";
import styles from "./SourcesPanel.module.css";

/** Props of the assessed-source list. */
export type PackSourceListProps = {
  /** The preparation whose sources this list renders, exactly as the route returned them. */
  readonly preparation: PackPreparation;
};

/**
 * Renders every source the preparation assessed, with the provenance the published fields prove.
 *
 * The list is the pack's own account of what it saw: a source the pack selected, a source search
 * discovered without coverage, and a metadata-only card are all shown, because a panel that listed
 * only the selected sources would hide the material the runtime refused and the reason it gave.
 * Each entry states the card state, the authority and decision the review recorded, the retrieval
 * date, the scope and the origin the card, visibility and search mode establish — all read from
 * the response, none inferred.
 * @param props The preparation whose sources this list renders.
 * @returns The list, or one sentence stating that the preparation assessed no source.
 */
export function PackSourceList({ preparation }: PackSourceListProps): JSX.Element {
  // A preparation that assessed nothing is stated as such, not drawn as an empty list.
  if (preparation.sources.length === 0) {
    return (
      <p className={styles.notice}>
        The preparation assessed no source, so there is no evaluated material to list.
      </p>
    );
  }

  return (
    <ul className={styles.sourceList}>
      {preparation.sources.map((source) => {
        const snapshot = source.snapshot;
        const card = describeCard(source.card);
        const authority = describeAuthority(source.evaluation.authority);
        const decision = describeDecision(source.evaluation.decision);
        const visibility = describeVisibility(snapshot.visibility);
        // The origin is the one derivation in the list: the card says whether this run found the
        // source, and search mode says whether that run contacted the network.
        const provenance = provenanceOf(snapshot, source.card, preparation.search_mode);

        return (
          <li className={styles.source} key={snapshot.id}>
            <p className={styles.legend}>{snapshot.title}</p>
            <dl className={styles.facts}>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Card</dt>
                <dd className={styles.factValue}>
                  <span className={styles.badge} data-state={source.card}>
                    {card.token}
                  </span>{" "}
                  {card.gloss}
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Origin</dt>
                <dd className={styles.factValue}>{provenance.sentence}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Publisher</dt>
                <dd className={styles.factValue}>
                  {snapshot.publisher === null ? "no publisher was published" : snapshot.publisher}
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Snapshot kind</dt>
                <dd className={`${styles.factValue} ${styles.mono}`}>{snapshot.kind}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Scope</dt>
                <dd className={styles.factValue}>
                  <span className={styles.badge} data-state={snapshot.visibility}>
                    {visibility.token}
                  </span>{" "}
                  {visibility.gloss}
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Retrieved</dt>
                <dd className={`${styles.factValue} ${styles.mono}`}>{snapshot.fetched_at}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Authority</dt>
                <dd className={styles.factValue}>
                  <span className={styles.badge} data-state={source.evaluation.authority}>
                    {authority.token}
                  </span>{" "}
                  {authority.gloss}
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Review decision</dt>
                <dd className={styles.factValue}>
                  <span className={styles.badge} data-state={source.evaluation.decision}>
                    {decision.token}
                  </span>{" "}
                  {decision.gloss}
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Relevance</dt>
                <dd className={styles.factValue}>{source.evaluation.relevance}</dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Stored after preparation</dt>
                <dd className={styles.factValue}>
                  {source.stored ? "yes" : "no"}, so an excerpt{" "}
                  {source.excerpt_available ? "may be shown" : "may not be shown"}
                </dd>
              </div>
              <div className={styles.fact}>
                <dt className={styles.factTerm}>Evidence passages</dt>
                <dd className={styles.factValue}>
                  {source.coverage_passage_ids.length === 0
                    ? "no indexed passage of this source evidences a facet"
                    : source.coverage_passage_ids.join(", ")}
                </dd>
              </div>
            </dl>
            <p className={styles.notice}>Why the review decided this:</p>
            <ul className={styles.list}>
              {source.evaluation.reasons.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          </li>
        );
      })}
    </ul>
  );
}
