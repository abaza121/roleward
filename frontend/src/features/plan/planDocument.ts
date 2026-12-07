/**
 * Pure readers over the plan documents the plan routes publish.
 *
 * Two questions a page must answer without measuring anything itself:
 *
 * **Which section is the weekly roadmap?** The document names its eight sections in a closed
 * vocabulary, and the weekly-roadmap section carries the plan's own capacity table. This module
 * selects that section *by name* from the committed document. It does not parse the Markdown back
 * into numbers, because the summary publishes the totals the table's figures are summed from and
 * a second parse would be a second, weaker authority on what the plan says.
 *
 * **Does the read agree with the rule the scheduler enforces?** A plan that schedules more minutes
 * in a week than that week holds is refused before it is filed, so the four structural figures can
 * be compared for the one contradiction that would prove a week was over its capacity. The
 * comparison uses the summary's own totals — per-week scheduled minutes are not published
 * structurally — and it never derives a per-week breakdown.
 *
 * **How is a section named?** The eight section values are a closed vocabulary, so their reader-
 * facing labels and their frozen order are published here, and a region that lists sections reads
 * them from this module instead of spelling its own copy.
 */
import type { PlanDocument, PlanSectionContent, PlanVersionSummary } from "../../api/plans";

/** Identifier of the document section that carries the weekly roadmap. */
const ROADMAP_SECTION = "weekly_roadmap";

/**
 * Labels of the eight named sections, keyed by the closed vocabulary the contract publishes.
 *
 * The labels are written here rather than in a component module because a plain value beside a
 * component breaks Fast Refresh, and because the region and its tests can then read the same words.
 */
export const PLAN_SECTION_LABELS: Readonly<
  Record<PlanSectionContent["section"], string>
> = {
  preparation_strategy: "Preparation strategy",
  weekly_roadmap: "Weekly roadmap",
  portfolio_project: "Main portfolio project",
  certification_strategy: "Certification strategy",
  essential_resources: "Essential learning resources",
  interview_preparation: "Interview preparation",
  progress_tracking: "Progress tracking",
  personalised_priorities: "Personalised priorities",
};

/** The eight named sections in the order the contract fixes, which is the document's own order. */
export const PLAN_SECTION_ORDER: readonly PlanSectionContent["section"][] = [
  "preparation_strategy",
  "weekly_roadmap",
  "portfolio_project",
  "certification_strategy",
  "essential_resources",
  "interview_preparation",
  "progress_tracking",
  "personalised_priorities",
];

/** One exact version of one plan lineage: the two values the version read is addressed with. */
export type PlanVersionChoice = {
  /** `plan:<uuid7>` identifier of the lineage the version belongs to. */
  readonly planId: string;
  /** Positive record version of the plan. */
  readonly version: number;
};

/**
 * Selects the weekly-roadmap section of the stored document.
 *
 * The document's section list is the committed projection, so this returns the exact Markdown the
 * version was filed with, including the plan's own totals sentence, prerequisite order and work
 * sequence.
 * @param document The stored document of one plan version.
 * @returns The weekly-roadmap section, or null when the document does not carry one.
 */
export function weeklyRoadmapSection(document: PlanDocument): PlanSectionContent | null {
  return document.sections.find((entry) => entry.section === ROADMAP_SECTION) ?? null;
}

/**
 * Reports whether a summary declares a hard total ceiling, narrowing the member when it does.
 *
 * The contract publishes the member as optional *and* nullable, so one check settles both: a caller
 * that renders a cap sees a number and never has to fall back to a value the plan did not publish.
 * @param summary One plan version's summary.
 * @returns True when the journey declared a hard cap, with `total_cap_minutes` narrowed to a number.
 */
export function hasHardCap(
  summary: PlanVersionSummary,
): summary is PlanVersionSummary & { total_cap_minutes: number } {
  return summary.total_cap_minutes !== null && summary.total_cap_minutes !== undefined;
}

/**
 * Sums the declared capacity of every week, in plan order.
 * @param summary One plan version's summary.
 * @returns The total minutes the plan's weeks can hold.
 */
export function declaredCapacityMinutes(summary: PlanVersionSummary): number {
  return summary.week_capacity_minutes.reduce((total, minutes) => total + minutes, 0);
}

/**
 * One contradiction between a read's totals and the rule the scheduler enforced before filing.
 *
 * `weekly_capacity` is the case that would prove a week was over its own capacity, because a plan
 * whose weeks are each within their capacity cannot schedule more minutes in total than the
 * capacities add up to. `hard_cap` is the journey's own ceiling being exceeded, which the planner
 * also refuses.
 */
export type BudgetConflict =
  | {
      /** Scheduled minutes exceed the sum of the weeks' declared capacities. */
      readonly kind: "weekly_capacity";
      /** Minutes the plan schedules, as the summary published them. */
      readonly scheduledMinutes: number;
      /** Minutes the weeks add up to, summed from the published capacities. */
      readonly capacityMinutes: number;
    }
  | {
      /** Scheduled minutes exceed the hard total cap the journey declared. */
      readonly kind: "hard_cap";
      /** Minutes the plan schedules, as the summary published them. */
      readonly scheduledMinutes: number;
      /** The declared hard cap, as the summary published it. */
      readonly capMinutes: number;
    };

/**
 * Reports the one contradiction a plan summary could show against the scheduler's own rule.
 * @param summary One plan version's summary.
 * @returns The conflict, or null when the totals agree with the capacities the plan recorded.
 */
export function budgetConflict(summary: PlanVersionSummary): BudgetConflict | null {
  const capacityMinutes = declaredCapacityMinutes(summary);
  if (summary.scheduled_minutes > capacityMinutes) {
    return {
      kind: "weekly_capacity",
      scheduledMinutes: summary.scheduled_minutes,
      capacityMinutes,
    };
  }
  if (
    summary.total_cap_minutes !== null &&
    summary.total_cap_minutes !== undefined &&
    summary.scheduled_minutes > summary.total_cap_minutes
  ) {
    return {
      kind: "hard_cap",
      scheduledMinutes: summary.scheduled_minutes,
      capMinutes: summary.total_cap_minutes,
    };
  }
  return null;
}

/**
 * Chooses the version a page opens when the learner has not opened one.
 *
 * A draft is what a learner reviews and approves, so the newest draft wins; when the journey holds
 * no draft, the newest version overall is shown. The order the collection arrived in breaks a tie,
 * so the same state always opens the same version.
 * @param versions The summaries the collection read returned, in the server's order.
 * @returns The version to open, or null when the journey holds no plan version.
 */
export function defaultChoice(
  versions: readonly PlanVersionSummary[],
): PlanVersionChoice | null {
  const drafts = versions.filter((entry) => entry.approval_state === "proposed");
  const candidates = drafts.length > 0 ? drafts : versions;
  let best: PlanVersionSummary | null = null;
  for (const entry of candidates) {
    if (best === null || entry.version > best.version) {
      best = entry;
    }
  }
  return best === null ? null : { planId: best.plan_id, version: best.version };
}

/**
 * Finds the summary one choice names.
 *
 * The plan identifier and the version are both matched: a journey may hold more than one plan
 * lineage, so the same version number can exist twice, and a page that matched on the version alone
 * would show another lineage's figures under the lineage the learner opened.
 * @param versions The summaries the collection read returned.
 * @param choice The version the page is displaying, or null before anything is selected.
 * @returns The matching summary, or null when the selection is no longer in the collection.
 */
export function summaryOf(
  versions: readonly PlanVersionSummary[],
  choice: PlanVersionChoice | null,
): PlanVersionSummary | null {
  if (choice === null) {
    return null;
  }
  return (
    versions.find(
      (entry) => entry.plan_id === choice.planId && entry.version === choice.version,
    ) ?? null
  );
}

/**
 * Reports whether a selection is still one of the collection's versions.
 *
 * A reload can drop the version a page was displaying, and the page then falls back to the default
 * choice instead of addressing a version the server no longer lists.
 * @param versions The summaries the collection read returned.
 * @param choice The version the page is displaying.
 * @returns True when the collection still holds that lineage and version.
 */
export function choiceExists(
  versions: readonly PlanVersionSummary[],
  choice: PlanVersionChoice,
): boolean {
  return summaryOf(versions, choice) !== null;
}
