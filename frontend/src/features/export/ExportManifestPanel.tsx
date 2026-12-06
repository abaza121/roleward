/**
 * The metadata-only source manifest the note carries.
 *
 * One entry per source behind the export, showing what the manifest documents about the source
 * itself — its title, publisher, locator, snapshot version, fetch time, access state, reuse policy,
 * review decision and unresolved facets — and nothing of its content. The entry carries no passage
 * and no excerpt, so no source text is redistributed here; a reader who needs the passage follows
 * the locator to the source under its own access rules.
 *
 * The closed vocabulary is labelled in words rather than only in raw enum values, because a review
 * decision and a reuse policy change what a reader may do with the source. The labels are the
 * contract's own definitions of those values, and no entry is scored, sorted or counted.
 */
import { useId } from "react";
import type { JSX } from "react";
import type { SourceManifestEntry } from "../../api/export";
import styles from "./ExportPage.module.css";

/** Props of the manifest panel. */
export type ExportManifestPanelProps = {
  /** Manifest entries exactly as the render published them; empty when the render carried none. */
  readonly entries: readonly SourceManifestEntry[];
};

/** Label of each access state: whether the source's content could be read at all. */
const ACCESS_LABELS: Record<SourceManifestEntry["access_state"], string> = {
  available: "The content could be read",
  unavailable: "The content could not be read",
};

/** Label of each reuse policy: what may be stored and shown from the source. */
const REUSE_LABELS: Record<SourceManifestEntry["reuse_policy"], string> = {
  permitted: "Reuse permitted under its policy",
  metadata_only: "Metadata only; the export carries no source text",
};

/** Label of each review decision the manifest publishes for a snapshot. */
const REVIEW_LABELS: Record<SourceManifestEntry["review"], string> = {
  accepted: "Accepted as pack evidence",
  limited: "Accepted only with a stated limitation",
  rejected: "Rejected; the reasons stay on the evaluation",
  pending_review: "Pending review; not usable as evidence yet",
};

/**
 * Renders one manifest entry as a labelled block of its own facts.
 *
 * The entry's pack and objective identifiers are part of the manifest but are not printed here:
 * this panel answers what the source is and what may be done with it, and a row of identifiers
 * would say nothing about either.
 * @param props The entry to render.
 * @returns The entry's block inside the manifest list.
 */
function ManifestEntry({ entry }: { readonly entry: SourceManifestEntry }): JSX.Element {
  return (
    <li className={styles.manifestEntry}>
      <h3 className={styles.manifestTitle}>{entry.title}</h3>
      <dl className={styles.facts}>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Snapshot</dt>
          <dd className={styles.factValue}>
            <code>{entry.snapshot_id}</code>, version {entry.version}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Publisher</dt>
          {/* A source without a publisher says so; no publisher name is invented for it. */}
          <dd className={styles.factValue}>
            {entry.publisher ?? "The manifest records no publisher for this source"}
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Locator</dt>
          <dd className={styles.factValue}>
            <code>{entry.locator}</code>
          </dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Fetched</dt>
          <dd className={styles.factValue}>{entry.fetched_at}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Access</dt>
          <dd className={styles.factValue}>{ACCESS_LABELS[entry.access_state]}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Rights</dt>
          <dd className={styles.factValue}>{REUSE_LABELS[entry.reuse_policy]}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Review</dt>
          <dd className={styles.factValue}>{REVIEW_LABELS[entry.review]}</dd>
        </div>
        <div className={styles.fact}>
          <dt className={styles.factTerm}>Unresolved facets</dt>
          {/* An empty list is stated as resolved facets rather than left as a blank value. */}
          <dd className={styles.factValue}>
            {entry.unresolved_facets.length === 0
              ? "The pack resolved every facet it recorded for this source"
              : entry.unresolved_facets.join(", ")}
          </dd>
        </div>
      </dl>
    </li>
  );
}

/**
 * Lists the sources behind the note by metadata only.
 * @param props The render's own manifest entries.
 * @returns The labelled manifest panel.
 */
export function ExportManifestPanel({ entries }: ExportManifestPanelProps): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Sources behind this note, by metadata only
      </h2>
      <p className={styles.body}>
        The manifest names each source the export draws on and what may be done with it. It carries
        no passage and no excerpt: a reader who needs the wording follows the locator to the source.
      </p>
      {entries.length === 0 ? (
        <p className={styles.none}>The render carried no source manifest entry.</p>
      ) : (
        <ol className={styles.plainList}>
          {entries.map((entry) => (
            <ManifestEntry entry={entry} key={`${entry.snapshot_id}:${String(entry.version)}`} />
          ))}
        </ol>
      )}
    </section>
  );
}
