import { useId } from "react";
import type { JSX } from "react";
import { MarkdownView } from "../../components/MarkdownView";
import type { ReadinessCoverage, ReadinessItem, ReadinessPriority } from "../../api/readiness";
import { EvidenceLinks } from "./EvidenceLinks";
import type { CoverageGroup } from "./readinessView";
import styles from "./ReadinessPage.module.css";

/** Reader-facing title of each coverage group; the value itself stays the report's own word. */
const COVERAGE_TITLES: Readonly<Record<ReadinessCoverage, string>> = {
  adequate: "Adequate coverage",
  partial: "Partial coverage",
  missing: "Missing coverage",
};

/** What the report's own coverage value means, restated so the group label is not a bare token. */
const COVERAGE_MEANINGS: Readonly<Record<ReadinessCoverage, string>> = {
  adequate: "The report counts evidence that covers the requirement at its scope.",
  partial: "The report counts evidence that covers part of the requirement.",
  missing: "The report counts nothing that supports the requirement.",
};

/** Reader-facing label of each priority the contract publishes. */
const PRIORITY_LABELS: Readonly<Record<ReadinessPriority, string>> = {
  essential: "Essential",
  desirable: "Desirable",
  uncertain: "Uncertain",
};

/** Props of one coverage group. */
export type ReadinessGroupProps = {
  /** Coverage value, its rows and the count the report's own rows produce. */
  readonly group: CoverageGroup;
  /** Anchor of each evidence identifier inside this page, passed through to every row. */
  readonly anchors: ReadonlyMap<string, string>;
};

/** Props of one requirement row. */
type RequirementRowProps = {
  /** Row exactly as the report returned it. */
  readonly item: ReadinessItem;
  /** Anchor of each evidence identifier inside this page. */
  readonly anchors: ReadonlyMap<string, string>;
};

/**
 * Builds the count sentence of one group.
 *
 * The number is how many rows the report assigned to this coverage, so it is the report's own
 * arithmetic and never a ratio: no total, no denominator and no percentage appear beside it.
 * @param count Number of rows in the group.
 * @returns The count with its singular or plural noun.
 */
function requirementCount(count: number): string {
  return count === 1 ? "1 requirement" : `${String(count)} requirements`;
}

/**
 * Renders one requirement's review flag, or nothing when the report did not flag it.
 *
 * The flag is a paragraph of its own, never a changed coverage value: a flagged row keeps the
 * coverage the report gave it, which is why this component can only add a sentence and never move
 * the row to another group.
 * @param props Whether the report flagged the row.
 * @returns The review-flag paragraph, or null.
 */
function ReviewFlag({ needsReview }: { readonly needsReview: boolean }): JSX.Element | null {
  if (!needsReview) {
    return null;
  }
  return (
    <p className={styles.reviewFlag}>
      <strong>Needs review.</strong> The runtime flags the evidence behind this row as disputed. It
      stays in the coverage group the report assigned to it.
    </p>
  );
}

/**
 * Renders the reported priority and coverage of one row.
 *
 * Both values are shown exactly as the report carried them; the row is not reclassified here and
 * no priority is promoted to a requirement of the role.
 * @param props Row whose reported facts are shown.
 * @returns The definition list of the two facts.
 */
function ReportedFacts({ item }: { readonly item: ReadinessItem }): JSX.Element {
  return (
    <dl className={styles.facts}>
      <div className={styles.fact}>
        <dt className={styles.factTerm}>Priority</dt>
        <dd className={styles.factValue}>{PRIORITY_LABELS[item.priority]}</dd>
      </div>
      <div className={styles.fact}>
        <dt className={styles.factTerm}>Coverage</dt>
        <dd className={styles.factValue}>{COVERAGE_TITLES[item.coverage]}</dd>
      </div>
    </dl>
  );
}

/**
 * Renders the objective identifiers one row addresses.
 *
 * Objectives are identifiers only, as the document publishes them; this build has no objective
 * page, so they are text rather than links that would lead nowhere. An empty list is stated in
 * words instead of left as an empty element.
 * @param props Objective identifiers the row carries.
 * @returns The identifier list, or the sentence stating that none is recorded.
 */
function ObjectiveList({ objectiveIds }: { readonly objectiveIds: readonly string[] }): JSX.Element {
  if (objectiveIds.length === 0) {
    return <p className={styles.none}>No objective identifier is recorded for this requirement.</p>;
  }
  return (
    <ul className={styles.identifierList} aria-label="Objectives that address this requirement">
      {objectiveIds.map((objectiveId) => (
        <li className={styles.identifier} key={objectiveId}>
          <code>{objectiveId}</code>
        </li>
      ))}
    </ul>
  );
}

/**
 * Renders one requirement row: its identity, reported facts, evidence, objectives and reason.
 *
 * The report publishes a requirement identifier but no requirement wording, so the row is named by
 * that identifier; this component never writes a sentence the runtime did not return. The reason is
 * rendered through the application's sanitised Markdown pipeline exactly as it arrived, and the
 * evidence identifiers are listed as themselves, with an explicit sentence when there are none.
 * @param props The row and the anchors of the evidence it cites.
 * @returns The row as a list item.
 */
function RequirementRow({ item, anchors }: RequirementRowProps): JSX.Element {
  const headingId = useId();

  // Identity first: the identifier is the only naming the document publishes for this row.
  return (
    <li className={styles.row} aria-labelledby={headingId}>
      <h3 className={styles.rowTitle} id={headingId}>
        <code>{item.requirement_id}</code>
      </h3>
      <ReviewFlag needsReview={item.needs_review} />
      <ReportedFacts item={item} />
      {/* Each field keeps its own label, so an absent list reads as "none", never as a gap. */}
      <p className={styles.fieldLabel}>Evidence it carries</p>
      <EvidenceLinks
        anchors={anchors}
        emptyMessage="No evidence identifier is recorded for this requirement."
        evidenceIds={item.evidence_ids}
        label={`Evidence recorded for ${item.requirement_id}`}
      />
      <p className={styles.fieldLabel}>Objectives that address it</p>
      <ObjectiveList objectiveIds={item.objective_ids} />
      {/* The runtime's prose is the only explanation on the row; nothing is rewritten here. */}
      <p className={styles.fieldLabel}>Reason the runtime gives</p>
      <MarkdownView markdown={item.reason} />
    </li>
  );
}

/**
 * Renders one labelled coverage group with its count and every row it holds.
 *
 * The group is always rendered, including when the report carries no row for its coverage: hiding
 * an empty group would make a zero count invisible rather than stated. The count is the number of
 * rows the report itself assigned to this coverage, and the group's meaning sentence restates the
 * contract's definition of that value rather than explaining any individual requirement.
 * @param props The group and the evidence anchors its rows need.
 * @returns The labelled coverage group.
 */
export function ReadinessGroup({ group, anchors }: ReadinessGroupProps): JSX.Element {
  const titleId = useId();
  const { coverage, items } = group;

  return (
    <section className={styles.group} aria-labelledby={titleId}>
      <h2 className={styles.groupTitle} id={titleId}>
        {COVERAGE_TITLES[coverage]}
      </h2>
      <p className={styles.groupCount}>{requirementCount(items.length)}</p>
      <p className={styles.groupMeaning}>{COVERAGE_MEANINGS[coverage]}</p>
      {items.length === 0 ? (
        <p className={styles.none}>
          No requirement is reported with this coverage. The empty group stays visible so the
          report&apos;s zero count is stated rather than hidden.
        </p>
      ) : (
        <ul className={styles.rowList}>
          {items.map((item) => (
            <RequirementRow key={item.requirement_id} anchors={anchors} item={item} />
          ))}
        </ul>
      )}
    </section>
  );
}
