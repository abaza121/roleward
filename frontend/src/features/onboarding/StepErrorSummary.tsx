import type { JSX, MouseEvent, RefObject } from "react";
import type { FieldAccess } from "./onboardingFields";
import type { OnboardingError } from "./onboardingValidation";
import type { OnboardingField } from "./onboardingTypes";
import styles from "./OnboardingRail.module.css";

/** Props of one step's error summary. */
export type StepErrorSummaryProps = {
  /** Messages of the step that just failed, in the order its controls appear. */
  errors: readonly OnboardingError[];
  /** Identifier and description accessors of the step. */
  access: FieldAccess;
  /** Ref the rail focuses when a step refuses to advance. */
  summaryRef: RefObject<HTMLDivElement | null>;
  /** Accessible name of the summary's heading, so it says which step refused. */
  stepLabel: string;
};

/**
 * The one error summary a step shows when it refuses to advance.
 *
 * It is a single `role="alert"` region whose entries are links to the controls that own them, and it
 * is programmatically focusable so the rail can move focus here instead of leaving the reader on
 * Continue with no explanation. Every message is the rail's own text: no server response is
 * rendered here, and the link target is the control, so activating an entry puts the caret where the
 * fix belongs.
 * @param props The step's messages, its accessors and the focus target.
 * @returns The summary element.
 */
export function StepErrorSummary({
  errors,
  access,
  summaryRef,
  stepLabel,
}: StepErrorSummaryProps): JSX.Element | null {
  if (errors.length === 0) {
    return null;
  }

  /**
   * Moves focus to the control one message is about.
   *
   * The fragment link stays on the anchor so it still works without script, and focusing the element
   * as well means a browser that only scrolls to the fragment still hands the caret over.
   * @param event Activation of one summary entry.
   * @param field Answer the entry is about.
   */
  const focusField = (event: MouseEvent<HTMLAnchorElement>, field: OnboardingField): void => {
    event.preventDefault();
    document.getElementById(access.id(field))?.focus();
  };

  return (
    <div className={styles.summary} role="alert" ref={summaryRef} tabIndex={-1}>
      <p className={styles.summaryTitle}>{stepLabel} needs an answer before you continue</p>
      <ul className={styles.summaryList}>
        {errors.map((entry) => (
          <li key={entry.field}>
            <a
              className={styles.summaryLink}
              href={`#${access.id(entry.field)}`}
              onClick={(event) => {
                focusField(event, entry.field);
              }}
            >
              {entry.message}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}
