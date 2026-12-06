/**
 * Pure view derivations for the readiness page: coverage groups and evidence citations.
 *
 * Everything here reads only the report's own fields. A group is the set of rows the server
 * assigned to one coverage value, so its count is arithmetic on the response rather than a second
 * judgement; a citation is the identifier a row carried, so the page never invents evidence. No
 * function sorts, ranks, scores or weights a row: the read is ordered by requirement identifier and
 * that order is preserved inside every group.
 */
import type { ReadinessCoverage, ReadinessItem, ReadinessReport } from "../../api/readiness";

/** The coverage values in the order the page presents them, so no group is ever omitted. */
export const COVERAGE_ORDER: readonly ReadinessCoverage[] = ["adequate", "partial", "missing"];

/** One coverage group: the rows the report assigned to that coverage value, in its own order. */
export type CoverageGroup = {
  /** Coverage value every row in this group carries. */
  readonly coverage: ReadinessCoverage;
  /** Rows the server assigned to this value; empty when the report carries none. */
  readonly items: readonly ReadinessItem[];
};

/**
 * Reports whether a row belongs to one coverage group.
 *
 * The predicate exists so the grouping pass has one comparison to document: membership is the
 * row's own `coverage` member, never the presence of evidence, the priority or the wording.
 * @param item Row of the readiness report.
 * @param coverage Coverage value of the group being built.
 * @returns True when the server assigned this row to that coverage.
 */
function belongsTo(item: ReadinessItem, coverage: ReadinessCoverage): boolean {
  return item.coverage === coverage;
}

/**
 * Groups the report's rows by the coverage value each one carries.
 *
 * Every coverage value the contract publishes gets a group, including the empty ones, because a
 * hidden group would read as "the server reported no state" rather than "the report carries no row
 * in this state". The order of rows inside a group is the server's own order, which the contract
 * fixes as the requirement identifier order.
 * @param items Rows of the readiness report.
 * @returns One group per coverage value, in the page's presentation order.
 */
export function groupItemsByCoverage(items: readonly ReadinessItem[]): readonly CoverageGroup[] {
  return COVERAGE_ORDER.map((coverage) => ({
    coverage,
    items: items.filter((item) => belongsTo(item, coverage)),
  }));
}

/** One evidence identifier the report cites, with the rows that cite it. */
export type EvidenceCitation = {
  /** Identifier exactly as the report carried it, shown and linked as that same string. */
  readonly evidenceId: string;
  /** Requirement identifiers whose rows carry this evidence, in the report's own order. */
  readonly requirementIds: readonly string[];
  /** Whether the report's next action also cites this evidence; false when no action is scheduled. */
  readonly citedByNextAction: boolean;
};

/** What one evidence identifier is cited by, while the register is being built. */
type CitationUse = {
  /** Requirement identifiers seen so far, each once. */
  readonly requirementIds: string[];
  /** Whether the next action cited this evidence. */
  citedByNextAction: boolean;
};

/**
 * Collects every evidence identifier the report cites, once each, in first-seen order.
 *
 * The rows are visited in the report's order and the next action last, so the register is a
 * deterministic restatement of the document instead of a new judgement about the evidence. An
 * identifier cited twice by the same row cannot occur, because the contract lists each record once.
 * @param report Report whose evidence identifiers are collected.
 * @returns One citation per unique identifier, or an empty list when the report cites none.
 */
export function evidenceCitations(report: ReadinessReport): readonly EvidenceCitation[] {
  const uses = new Map<string, CitationUse>();
  const citationUse = (evidenceId: string): CitationUse => {
    const existing = uses.get(evidenceId);
    if (existing !== undefined) {
      return existing;
    }
    const created: CitationUse = { requirementIds: [], citedByNextAction: false };
    uses.set(evidenceId, created);
    return created;
  };

  // First pass: every row, in the report's order, records the requirement it belongs to.
  for (const item of report.items) {
    for (const evidenceId of item.evidence_ids) {
      const citation = citationUse(evidenceId);
      if (!citation.requirementIds.includes(item.requirement_id)) {
        citation.requirementIds.push(item.requirement_id);
      }
    }
  }
  // Second pass: the one recommendation, marked as a citer rather than given a requirement row.
  const nextAction = report.next_action ?? null;
  if (nextAction !== null) {
    for (const evidenceId of nextAction.evidence_ids) {
      citationUse(evidenceId).citedByNextAction = true;
    }
  }

  return [...uses.entries()].map(([evidenceId, citation]) => ({
    evidenceId,
    requirementIds: citation.requirementIds,
    citedByNextAction: citation.citedByNextAction,
  }));
}

/**
 * Turns the identifier prefix into one that is safe inside an `id`, a fragment and a CSS selector.
 *
 * React's generated prefix contains punctuation that a CSS selector reads as syntax, so an anchor
 * written straight from it would be valid HTML and an invalid selector. Stripping everything but
 * letters, digits, hyphens and underscores keeps the value unique per page instance while making
 * every anchor reachable by a plain `#selector`.
 * @param prefix Prefix generated for this page instance.
 * @returns A prefix that may begin an HTML identifier and a CSS selector.
 */
export function anchorPrefix(prefix: string): string {
  return `readiness-${prefix.replace(/[^a-zA-Z0-9_-]/gu, "")}`;
}

/**
 * Builds the identifier of the register entry for one evidence citation.
 *
 * The anchor is positional rather than derived from the evidence identifier, because that
 * identifier is untrusted text and must not be interpolated into an attribute value.
 * @param prefix Anchor prefix of this page instance, from {@link anchorPrefix}.
 * @param index Zero-based position of the citation in the register.
 * @returns The identifier the register entry carries and the row's link points at.
 */
export function evidenceAnchorId(prefix: string, index: number): string {
  return `${prefix}-evidence-${String(index + 1)}`;
}
