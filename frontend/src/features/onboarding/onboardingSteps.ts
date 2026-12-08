/*
 * The five steps of the first-run onboarding rail, in the order the learner walks them.
 *
 * The order is data rather than control flow: the rail renders the list from this array, decides
 * which step is current by looking the identifier up here, and names the step in its polite
 * announcement from the same entry. One array therefore keeps the indicator, the navigation and the
 * announcement from disagreeing, and no surface restates a step label.
 */
import type { OnboardingStepId } from "./onboardingTypes";

/** One step of the rail: the identifier the draft stores and the label every surface shows. */
export type OnboardingStep = {
  /** Closed identifier; the draft stores this value, never an index. */
  readonly id: OnboardingStepId;
  /** Label of the step list, the step heading and the polite announcement. */
  readonly label: string;
};

/** Every step, in the order the rail presents them (ADR-015 §1). */
export const ONBOARDING_STEPS: readonly OnboardingStep[] = [
  { id: "account", label: "Account" },
  { id: "goal", label: "Goal" },
  { id: "skills", label: "Skills and experience" },
  { id: "availability", label: "Availability" },
  { id: "review", label: "Review" },
];

/**
 * Reports whether an untrusted value names a step of the rail.
 *
 * The draft reader proves the stored step with this before any other member is read, so an unknown
 * step discards the whole draft instead of restoring half of it.
 * @param value Value parsed from storage, still untrusted.
 * @returns True when the value is one of the five step identifiers.
 */
export function isOnboardingStepId(value: unknown): value is OnboardingStepId {
  return ONBOARDING_STEPS.some((step) => step.id === value);
}

/**
 * Reads the position of one step in the rail.
 * @param step Identifier of the step.
 * @returns Zero-based index, or `-1` for a value this rail does not publish.
 */
export function stepIndexOf(step: OnboardingStepId): number {
  return ONBOARDING_STEPS.findIndex((entry) => entry.id === step);
}

/**
 * Reads the label of one step.
 * @param step Identifier of the step.
 * @returns The published label, or the identifier itself if the step is not in the list.
 */
export function stepLabelOf(step: OnboardingStepId): string {
  const entry = ONBOARDING_STEPS[stepIndexOf(step)];
  return entry === undefined ? step : entry.label;
}

/**
 * Reads the heading identifiers of the five step panels.
 *
 * They are derived from each step's own position rather than written out again here, so a renamed or
 * reordered step cannot leave the review summary pointing at a heading that no longer exists.
 * @returns The heading identifier of each step.
 */
export function stepHeadingIds(): Readonly<Record<OnboardingStepId, string>> {
  return {
    account: `onboarding-step-${String(stepIndexOf("account"))}-heading`,
    goal: `onboarding-step-${String(stepIndexOf("goal"))}-heading`,
    skills: `onboarding-step-${String(stepIndexOf("skills"))}-heading`,
    availability: `onboarding-step-${String(stepIndexOf("availability"))}-heading`,
    review: `onboarding-step-${String(stepIndexOf("review"))}-heading`,
  };
}
