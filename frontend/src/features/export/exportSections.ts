/**
 * The eight named sections of the exported note, labelled and marked present or absent.
 *
 * The contract fixes both the order and the names of the sections (IDD §7.1; Engine Spec §12), so
 * the list a reader sees is built from `PLAN_SECTIONS` rather than from the sections a render
 * happened to carry. That is what lets an absent section be stated: the row exists because the
 * contract names it, and its marker says whether this artefact carries it.
 *
 * The labels are the contract's own names for the sections, written once here so the page and its
 * tests speak the same words. Nothing in this module counts, scores or ranks: presence is one
 * question per section, and no total of present sections is produced, because a total would read as
 * a completeness judgement that the client is not entitled to make.
 */
import { PLAN_SECTIONS } from "../../api/export";
import type { PlanSection, PlanSectionContent } from "../../api/export";

/** One row of the section list: the contract's name, its label and whether the render carried it. */
export type SectionPresence = {
  /** Section value the document publishes. */
  readonly section: PlanSection;
  /** Human label of that section, from the contract's own name for it. */
  readonly label: string;
  /** Whether this render's `sections` list carries the section. */
  readonly present: boolean;
};

/** Label of every section, keyed by the closed set the contract publishes. */
const SECTION_LABELS: Record<PlanSection, string> = {
  preparation_strategy: "Preparation strategy",
  weekly_roadmap: "Weekly roadmap",
  portfolio_project: "Main portfolio project",
  certification_strategy: "Certification strategy",
  essential_resources: "Essential learning resources",
  interview_preparation: "Interview preparation",
  progress_tracking: "Progress tracking",
  personalised_priorities: "Personalised priorities",
};

/**
 * Builds one row per named section, in the contract's order, from the sections a render returned.
 *
 * A section the payload lists twice still produces one row, because the row answers whether the
 * artefact carries it: the list has no second meaning to report.
 * @param sections Sections exactly as the render published them.
 * @returns Eight rows, one per named section, each marked present or absent.
 */
export function sectionPresence(sections: readonly PlanSectionContent[]): SectionPresence[] {
  return PLAN_SECTIONS.map((section) => ({
    section,
    label: SECTION_LABELS[section],
    present: sections.some((entry) => entry.section === section),
  }));
}
