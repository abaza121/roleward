/*
 * The closed vocabulary the onboarding rail shares between its draft, its rules and its steps.
 *
 * It lives in one module without JSX so the draft reader, the validators and every step component
 * can name the same types without importing the component that renders them.
 */

/**
 * One step of the five-step rail.
 *
 * The identifier — not an index — is what the device draft stores, so inserting or reordering a
 * step later cannot resume a learner on a different one.
 */
export type OnboardingStepId = "account" | "goal" | "skills" | "availability" | "review";

/**
 * Which credential action the account step takes.
 *
 * `register` creates the account and opens its first session in one request, exactly as the
 * registration page does; `signin` opens a session for an account that already exists.
 */
export type AccountMode = "signin" | "register";

/**
 * One answer of one step, named the way the step's controls are named.
 *
 * The two skill members are keyed by the canonical skill identifier, so an error summary entry and
 * the control it links to agree without the summary knowing where in the list the skill sits.
 */
export type OnboardingField =
  | "account.email"
  | "account.password"
  | "goal.type"
  | "goal.title"
  | "goal.outcome"
  | "skills.selection"
  | `skills.${string}.level`
  | "availability.durationWeeks"
  | "availability.hoursPerWeek"
  | "availability.totalCapHours";
