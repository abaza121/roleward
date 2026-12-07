/*
 * The identifier and description bookkeeping every step of the rail shares.
 *
 * One factory builds the accessors from the rail's id prefix and the messages of the step on
 * screen, so a control's `id`, its `aria-invalid`, its `aria-describedby` and the error summary's
 * link all resolve to the same element without any step component re-deriving a name.
 */
import type { OnboardingError } from "./onboardingValidation";
import type { OnboardingField } from "./onboardingTypes";

/** Read-only access to the identifiers and messages of one step's answers. */
export type FieldAccess = {
  /**
   * Reads the element identifier of one answer.
   * @param field Answer the control edits.
   * @returns The identifier the control and the summary link both use.
   */
  id(field: OnboardingField): string;
  /**
   * Reads the message of one answer.
   * @param field Answer to read.
   * @returns The message, or `undefined` when the answer is valid.
   */
  error(field: OnboardingField): string | undefined;
  /**
   * Reports whether one answer is invalid, for `aria-invalid`.
   * @param field Answer to read.
   * @returns True when a message is present.
   */
  invalid(field: OnboardingField): boolean;
  /**
   * Reads the description identifiers of one control, for `aria-describedby`.
   * @param field Answer the control edits.
   * @param hints Extra identifiers of hint elements the control also describes itself with.
   * @returns A space-separated attribute value, or `undefined` when nothing describes the control.
   */
  describedBy(field: OnboardingField, hints?: readonly string[]): string | undefined;
};

/**
 * Turns one answer name into a fragment-safe identifier segment.
 *
 * A canonical skill identifier contains colons and dashes, which are legal in an `id` but awkward in
 * a selector, so everything outside `[A-Za-z0-9]` collapses to a single dash. The result is still
 * unique per answer because the skill identifier itself is unique within one list.
 * @param field Answer name to encode.
 * @returns The encoded segment.
 */
export function fieldSegment(field: OnboardingField): string {
  return field.replace(/[^A-Za-z0-9]+/g, "-");
}

/**
 * Builds the accessors for one step's answers.
 * @param prefix Identifier prefix that keeps two rails on one page apart.
 * @param errors Messages of the step on screen.
 * @returns The identifier and description accessors.
 */
export function createFieldAccess(
  prefix: string,
  errors: readonly OnboardingError[],
): FieldAccess {
  const id = (field: OnboardingField): string => `${prefix}-${fieldSegment(field)}`;
  const error = (field: OnboardingField): string | undefined =>
    errors.find((entry) => entry.field === field)?.message;
  return {
    id,
    error,
    invalid: (field) => error(field) !== undefined,
    describedBy: (field, hints = []) => {
      const present = hints.filter((entry) => entry !== "");
      if (error(field) !== undefined) {
        present.push(`${id(field)}-error`);
      }
      return present.length === 0 ? undefined : present.join(" ");
    },
  };
}
