/**
 * The preparation-evidence region: requirement coverage counts from the readiness read.
 *
 * The region is separate from the next-action recommendation on purpose. Completion of an activity
 * and coverage of a requirement are two different facts, and the only numbers here are how many
 * requirement rows the readiness read assigned to each coverage value. No percentage, no
 * completed-activity count, no attempt count and no skill level is derived from either payload.
 *
 * The region owns its own announced states — pending, absent, refused and failed — so a readiness
 * failure never hides the recommendation the progress read already returned. A requirement the
 * readiness read flags for review stays visibly flagged inside the coverage group it was assigned
 * to; the flag is a sentence, never a moved row and never a merged state.
 */
import { useId } from "react";
import type { JSX } from "react";
import { LoadingState } from "../../components/LoadingState";
import type { ReadinessCoverage, ReadinessItem, ReadinessPriority } from "../../api/readiness";
import { EvidenceLinks } from "./EvidenceLinks";
import { coverageGroups } from "./progressView";
import type { CoverageGroup } from "./progressView";
import type { CoverageState } from "./useCoverageReport";
import styles from "./ProgressPage.module.css";

/** Reader-facing title of each coverage group; the value itself stays the report's own word. */
const COVERAGE_TITLES: Readonly<Record<ReadinessCoverage, string>> = {
  adequate: "Adequate coverage",
  partial: "Partial coverage",
  missing: "Missing coverage",
};

/** What the readiness read's own coverage value means, restated so a group label is not a bare token. */
const COVERAGE_MEANINGS: Readonly<Record<ReadinessCoverage, string>> = {
  adequate: "The read counts evidence that covers the requirement at its scope.",
  partial: "The read counts evidence that covers part of the requirement.",
  missing: "The read counts nothing that supports the requirement.",
};

/** Reader-facing label of each priority the contract publishes. */
const PRIORITY_LABELS: Readonly<Record<ReadinessPriority, string>> = {
  essential: "Essential",
  desirable: "Desirable",
  uncertain: "Uncertain",
};

/** Props of the preparation-evidence region. */
export type PreparationEvidenceProps = {
  /** State of the readiness read this page performed for its coverage counts. */
  readonly coverage: CoverageState;
  /** Anchor of each evidence identifier inside this page, passed through to every row. */
  readonly anchors: ReadonlyMap<string, string>;
  /** Starts one fresh coverage read, used by the region's own retry control. */
  readonly onRetry: () => void;
};

/**
 * Builds the count sentence of one group.
 *
 * The number is how many rows the readiness read assigned to that coverage, so it is the document's
 * own arithmetic and not a ratio: no total, no denominator and no percentage appear beside it.
 * @param count Number of rows the read assigned to the group.
 * @returns The count with its singular or plural noun.
 */
function requirementCount(count: number): string {
  return count === 1 ? "1 requirement" : `${String(count)} requirements`;
}

/**
 * Renders the review flag of one row, or nothing when the read did not flag it.
 *
 * The flag is a paragraph of its own, never a changed coverage value: a flagged row keeps the
 * coverage the read gave it, which is why this component can only add a sentence and never move the
 * row into another group.
 * @param props Whether the read flagged the row.
 * @returns The review-flag paragraph, or null.
 */
function ReviewFlag({ needsReview }: { readonly needsReview: boolean }): JSX.Element | null {
  if (!needsReview) {
    return null;
  }
  return (
    <p className={styles.reviewFlag}>
      <strong>Needs review.</strong> The runtime flags the evidence behind this row as disputed. The
      row stays in the coverage group the read assigned to it, and this page neither merges it into
      another group nor hides it.
    </p>
  );
}

/** Props of one requirement row. */
type RequirementRowProps = {
  /** Row exactly as the readiness read returned it. */
  readonly item: ReadinessItem;
  /** Anchor of each evidence identifier inside this page. */
  readonly anchors: ReadonlyMap<string, string>;
};

/**
 * Renders one requirement row: its identity, reported facts, review flag and evidence links.
 *
 * The readiness read publishes a requirement identifier but no requirement wording, so the row is
 * named by that identifier and this component writes no sentence the runtime did not return. The
 * runtime's reason and the objective identifiers are not repeated here: the readiness page renders
 * them in full, and this dashboard needs the rows only for the counts, the review flag and the
 * demonstrated evidence links.
 * @param props The row and the anchors of the evidence it cites.
 * @returns The row as a list item.
 */
function RequirementRow({ item, anchors }: RequirementRowProps): JSX.Element {
  const headingId = useId();

  // Identity first: the identifier is the only naming the document publishes for this row.
  return (
    <li className={styles.row} aria-labelledby={headingId}>
      <h4 className={styles.rowTitle} id={headingId}>
        <code>{item.requirement_id}</code>
      </h4>
      <ReviewFlag needsReview={item.needs_review} />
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
      {/* Each field keeps its own label, so an absent list reads as "none", never as a gap. */}
      <p className={styles.fieldLabel}>Evidence it carries</p>
      <EvidenceLinks
        anchors={anchors}
        emptyMessage="No evidence identifier is recorded for this requirement."
        evidenceIds={item.evidence_ids}
        label={`Evidence recorded for ${item.requirement_id}`}
      />
    </li>
  );
}

/** Props of one coverage group. */
type CoverageGroupSectionProps = {
  /** Coverage value, its rows and the count the read's own rows produce. */
  readonly group: CoverageGroup;
  /** Anchor of each evidence identifier inside this page. */
  readonly anchors: ReadonlyMap<string, string>;
};

/**
 * Renders one labelled coverage group with its count and every row it holds.
 *
 * The group is always rendered, including when the read carries no row for its coverage: hiding an
 * empty group would make its zero count invisible rather than stated. The count is the number of
 * rows the read itself assigned to this coverage, and the meaning sentence restates the contract's
 * definition of that value rather than explaining any individual requirement.
 * @param props The group and the evidence anchors its rows need.
 * @returns The labelled coverage group.
 */
function CoverageGroupSection({ group, anchors }: CoverageGroupSectionProps): JSX.Element {
  const titleId = useId();
  const { coverage, items } = group;

  return (
    <section className={styles.group} aria-labelledby={titleId}>
      <h3 className={styles.groupTitle} id={titleId}>
        {COVERAGE_TITLES[coverage]}
      </h3>
      <p className={styles.groupCount}>{requirementCount(items.length)}</p>
      <p className={styles.groupMeaning}>{COVERAGE_MEANINGS[coverage]}</p>
      {/* An empty group stays visible, because a hidden zero would read as no state at all. */}
      {items.length === 0 ? (
        <p className={styles.none}>
          No requirement is reported with this coverage. The empty group stays visible so the
          read&apos;s zero count is stated rather than hidden.
        </p>
      ) : (
        <ul className={styles.rowList}>
          {items.map((item) => (
            <RequirementRow anchors={anchors} item={item} key={item.requirement_id} />
          ))}
        </ul>
      )}
    </section>
  );
}

/** Props of the state body inside the preparation-evidence region. */
type CoverageBodyProps = {
  /** State of the readiness read. */
  readonly coverage: CoverageState;
  /** Anchor of each evidence identifier inside this page. */
  readonly anchors: ReadonlyMap<string, string>;
  /** Starts one fresh coverage read. */
  readonly onRetry: () => void;
};

/**
 * Renders exactly one state of the coverage read.
 *
 * Every state gets a region of its own: a pending read is announced, a report renders its groups, a
 * refusal and a failure are alerts with their own headings, and an absent plan is stated with a
 * retry control instead of an invented count. No branch leaves the region blank.
 * @param props The state, the evidence anchors and the retry action.
 * @returns The region body for that state.
 */
function CoverageBody({ coverage, anchors, onRetry }: CoverageBodyProps): JSX.Element {
  // One branch per state, and every branch returns something visible.
  switch (coverage.kind) {
    case "loading":
      return <LoadingState label="Reading the preparation evidence" />;
    case "ready":
      // The two pin facts are the readiness read's own; the groups below are its rows, in an
      // order the page never changes.
      return (
        <>
          <dl className={styles.facts}>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Readiness plan version</dt>
              <dd className={styles.factValue}>{coverage.report.plan_version}</dd>
            </div>
            <div className={styles.fact}>
              <dt className={styles.factTerm}>Readiness policy version</dt>
              <dd className={styles.factValue}>
                <code>{coverage.report.policy_version}</code>
              </dd>
            </div>
          </dl>
          {coverageGroups(coverage.report.items).map((group) => (
            <CoverageGroupSection anchors={anchors} group={group} key={group.coverage} />
          ))}
        </>
      );
    case "no_plan":
      // An absent report is stated as one, with a read offered; no group is invented for it.
      return (
        <>
          <p className={styles.body} role="status">
            The readiness read reports no approved plan version or no requirement row, so this page
            shows no coverage count. An absent coverage read is not a coverage state.
          </p>
          <button className={styles.retry} onClick={onRetry} type="button">
            Read the preparation evidence again
          </button>
        </>
      );
    case "refused":
      // A refusal needs a new session, so no retry control is offered for this region.
      return (
        <div className={styles.alert} role="alert">
          <h3 className={styles.alertTitle}>The preparation evidence was refused</h3>
          <p className={styles.body}>
            The server refused this session for the readiness read, so no coverage is shown. The
            next action above is what the progress read returned and is unchanged by this refusal;
            signing in again lets the coverage be read.
          </p>
        </div>
      );
    case "failed":
      // A retry is offered only when the server said the same request may succeed later.
      return (
        <div className={styles.alert} role="alert">
          <h3 className={styles.alertTitle}>The preparation evidence could not be read</h3>
          <p className={styles.body}>
            The server did not return a coverage report this page can show. Nothing has been
            substituted for it: the coverage groups are absent rather than empty or invented.
          </p>
          {coverage.failure.code === null ? null : (
            <p className={styles.body}>
              Reported error code: <code>{coverage.failure.code}</code>
            </p>
          )}
          {coverage.failure.retryable ? (
            <button className={styles.retry} onClick={onRetry} type="button">
              Read the preparation evidence again
            </button>
          ) : null}
        </div>
      );
  }
}

/**
 * Renders the labelled preparation-evidence region of the progress dashboard.
 *
 * The heading and intro name what the numbers are — requirement coverage counts from the readiness
 * read — so a reader cannot mistake them for progress, and the intro states that the readiness read
 * publishes no rubric identifier, which is why no row links to a rubric.
 * @param props Coverage state, evidence anchors and the retry action.
 * @returns The labelled preparation-evidence region.
 */
export function PreparationEvidence({
  coverage,
  anchors,
  onRetry,
}: PreparationEvidenceProps): JSX.Element {
  const titleId = useId();

  return (
    <section className={styles.panel} aria-labelledby={titleId}>
      <h2 className={styles.panelTitle} id={titleId}>
        Preparation evidence for requirements
      </h2>
      <p className={styles.body}>
        Requirement coverage counts from the readiness read for this plan version. Each group&rsquo;s
        count is how many requirement rows the runtime assigned to that coverage value, so the number
        is the read&rsquo;s own row arithmetic and not a progress figure. The readiness read
        publishes no rubric identifier for any row, so no row links to a rubric; a row&rsquo;s
        evidence identifiers link to this page&rsquo;s register instead.
      </p>
      <CoverageBody anchors={anchors} coverage={coverage} onRetry={onRetry} />
    </section>
  );
}
