/**
 * Pure view derivations for the progress dashboard: coverage groups, skill evidence groups and
 * evidence citations.
 *
 * Everything here reads only the documents the page holds. A group is the set of rows a read
 * assigned to one value, so its count is arithmetic on the response rather than a second judgement;
 * a citation is an identifier one document carried, so the page never invents evidence. No function
 * sorts, ranks, weights or scores a row, and none derives a completion count, an attempt count or a
 * percentage — the payloads publish counts and minutes as separate members and this module keeps
 * each member separate.
 *
 * **A step state is not a skill state (D-29).** `SKILL_STATE_LABELS` names what the stored evidence
 * fold says about a skill, in the same words the Path page uses. The table is copied rather than
 * imported because a feature must not depend on another feature's view module; the two pages state
 * the same five labels by design, and `needs_review` keeps its own name in both.
 *
 * The anchor helpers repeat `features/readiness/readinessView` on purpose: the progress page owns
 * its own anchor namespace and must not depend on another feature's view module, and the two
 * functions are short derivations with no readiness rule in them.
 */
import type { NextAction } from "../../api/progress";
import type { SkillEvidenceRow, SkillState } from "../../api/pathProgress";
import { SKILL_STATES } from "../../api/pathProgress";
import type { ReadinessCoverage, ReadinessItem } from "../../api/readiness";

/** The coverage values in the order the page presents them, so no group is ever omitted. */
export const COVERAGE_ORDER: readonly ReadinessCoverage[] = ["adequate", "partial", "missing"];

/** One coverage group: the rows the readiness read assigned to that coverage value. */
export type CoverageGroup = {
  /** Coverage value every row in this group carries. */
  readonly coverage: ReadinessCoverage;
  /** Rows the server assigned to this value, in the report's own order; possibly empty. */
  readonly items: readonly ReadinessItem[];
};

/**
 * Groups the readiness report's rows by the coverage value each one carries.
 *
 * Every coverage value the contract publishes gets a group, including the empty ones, because a
 * hidden group would read as "the server reported no state" rather than "the report carries no row
 * in this state". Rows keep the server's own order, which the contract fixes as the requirement
 * identifier order.
 * @param items Rows of the readiness report.
 * @returns One group per coverage value, in the page's presentation order.
 */
export function coverageGroups(items: readonly ReadinessItem[]): readonly CoverageGroup[] {
  return COVERAGE_ORDER.map((coverage) => ({
    coverage,
    items: items.filter((item) => item.coverage === coverage),
  }));
}

/** One evidence identifier the page cites, with the rows and recommendation that cite it. */
export type EvidenceUse = {
  /** Identifier exactly as the document carried it, shown and linked as that same string. */
  readonly evidenceId: string;
  /** Requirement identifiers whose rows cite this evidence, in the report's own order. */
  readonly requirementIds: readonly string[];
  /** Whether the next-action recommendation also cites this evidence. */
  readonly citedByNextAction: boolean;
};

/** What one identifier is cited by while the register is being built. */
type UseRecord = {
  /** Requirement identifiers seen so far, each once. */
  readonly requirementIds: string[];
  /** Whether the recommendation cited this evidence. */
  citedByNextAction: boolean;
};

/**
 * Collects every evidence identifier the page cites, once each, in first-seen order.
 *
 * The requirement rows are visited first and the recommendation last, so the register is a
 * deterministic restatement of the documents rather than a new judgement about the evidence. The
 * contract lists each record once per row, and the duplicate check below keeps a repeated
 * identifier from producing two entries.
 * @param nextAction The recommendation the progress read returned, or null.
 * @param items Requirement rows the readiness read returned; empty when coverage is absent.
 * @returns One citation per unique identifier, or an empty list when nothing is cited.
 */
export function evidenceUses(
  nextAction: NextAction | null,
  items: readonly ReadinessItem[],
): readonly EvidenceUse[] {
  const uses = new Map<string, UseRecord>();
  const recordFor = (evidenceId: string): UseRecord => {
    const existing = uses.get(evidenceId);
    if (existing !== undefined) {
      return existing;
    }
    const created: UseRecord = { requirementIds: [], citedByNextAction: false };
    uses.set(evidenceId, created);
    return created;
  };

  // First pass: every requirement row, in the report's order, records the requirement it belongs to.
  for (const item of items) {
    for (const evidenceId of item.evidence_ids) {
      const record = recordFor(evidenceId);
      if (!record.requirementIds.includes(item.requirement_id)) {
        record.requirementIds.push(item.requirement_id);
      }
    }
  }
  // Second pass: the one recommendation, marked as a citer rather than given a requirement row.
  if (nextAction !== null) {
    for (const evidenceId of nextAction.evidence_ids) {
      recordFor(evidenceId).citedByNextAction = true;
    }
  }

  return [...uses.entries()].map(([evidenceId, record]) => ({
    evidenceId,
    requirementIds: record.requirementIds,
    citedByNextAction: record.citedByNextAction,
  }));
}

/** What each IDD §5.2 skill state means, in the words the Path page uses for it. */
export const SKILL_STATE_LABELS: Record<SkillState, string> = {
  demonstrated: "Demonstrated",
  practising: "Practising",
  familiar: "Familiar",
  needs_review: "Needs review",
  not_assessed: "Not assessed",
};

/** One stored skill state and the rows the path-progress read assigned to it. */
export type SkillEvidenceGroup = {
  /** State every row in this group carries. */
  readonly state: SkillState;
  /** Reader-facing label of that state, as the Path page words it. */
  readonly label: string;
  /** Rows the report assigned to this state, in the report's own order; never empty. */
  readonly rows: readonly SkillEvidenceRow[];
};

/**
 * Groups the path-progress report's skill rows by the stored state each one carries.
 *
 * The groups follow `SKILL_STATES`, the contract's own order, so the page never reorders a stronger
 * state above a weaker one by judgement. A state with no stored row is omitted: the read publishes
 * it with no row, and the summary counts the states it publishes totals for separately. Rows keep
 * the report's order, and `needs_review` is its own group rather than a weak `demonstrated`.
 * @param rows Stored skill rows of the US-14 report.
 * @returns One group per state that carries at least one row, in the contract's order.
 */
export function skillEvidenceGroups(
  rows: readonly SkillEvidenceRow[],
): readonly SkillEvidenceGroup[] {
  return SKILL_STATES.filter((state) => rows.some((row) => row.state === state)).map((state) => ({
    state,
    label: SKILL_STATE_LABELS[state],
    rows: rows.filter((row) => row.state === state),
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
  return `progress-${prefix.replace(/[^a-zA-Z0-9_-]/gu, "")}`;
}

/**
 * Builds the identifier of the register entry for one evidence citation.
 *
 * The anchor is positional rather than derived from the evidence identifier, because that
 * identifier is untrusted text and must not be interpolated into an attribute value.
 * @param prefix Anchor prefix of this page instance, from {@link anchorPrefix}.
 * @param index Zero-based position of the citation in the register.
 * @returns The identifier the register entry carries and every citation link points at.
 */
export function evidenceAnchorId(prefix: string, index: number): string {
  return `${prefix}-evidence-${String(index + 1)}`;
}
