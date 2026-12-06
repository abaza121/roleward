/**
 * The words two plan regions put around the contract's own vocabulary.
 *
 * The approval states and the minute unit are the only pieces of wording more than one region
 * needs, so they live here rather than in a component file: a component module that also exported
 * plain values would break Fast Refresh, and a page that spelled the labels twice could show one
 * state two ways.
 */
import type { PlanVersionSummary } from "../../api/plans";

/** Labels of the two approval states, as the plan vocabulary defines them (US-09). */
export const APPROVAL_STATE_LABELS: Readonly<
  Record<PlanVersionSummary["approval_state"], string>
> = {
  proposed: "draft awaiting your decision",
  approved: "approved, the journey works through it",
};

/**
 * Writes one minute figure as a reader expects to read it.
 * @param value Whole minutes a plan record published.
 * @returns The figure with its unit, singular when it is exactly one.
 */
export function minutes(value: number): string {
  return `${String(value)} ${value === 1 ? "minute" : "minutes"}`;
}
