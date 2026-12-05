import type { JSX, RefObject } from "react";
import { JOURNEY_FIELDS, JOURNEY_FIELD_LABELS } from "./journeyConstraints";
import type { JourneyErrors, JourneyField } from "./journeyConstraints";
import styles from "./JourneyForm.module.css";

/** Props of the journey error summary. */
export type JourneyErrorSummaryProps = {
  /** One message per invalid field. */
  errors: JourneyErrors;
  /** Ref the form focuses when a submit is refused, so the summary is read before the fields. */
  summaryRef: RefObject<HTMLDivElement | null>;
  /** Identifier of the control one field name edits. */
  fieldId(field: JourneyField): string;
  /** Moves focus to the control of one field. */
  onSelect(field: JourneyField): void;
};

/**
 * Error summary of the constraint form.
 *
 * It is one `role="alert"` region listing every invalid field in document order, each entry a link
 * to the control that owns it, and it is programmatically focusable so a refused submit moves focus
 * here rather than leaving the reader on the button. The messages are the form's own text: no
 * server response is rendered in this region, and the link target is the control, so activating an
 * entry puts the caret where the fix belongs.
 * @param props Errors, the field identifiers and the focus operation.
 * @returns The summary, or nothing when no field is invalid.
 */
export function JourneyErrorSummary({
  errors,
  summaryRef,
  fieldId,
  onSelect,
}: JourneyErrorSummaryProps): JSX.Element | null {
  const entries = JOURNEY_FIELDS.flatMap((field) => {
    const message = errors[field];
    return message === undefined ? [] : [{ field, message }];
  });

  if (entries.length === 0) {
    return null;
  }

  return (
    <div className={styles.summary} role="alert" ref={summaryRef} tabIndex={-1}>
      <p className={styles.summaryTitle}>Your journey was not saved: check these fields</p>
      <ul className={styles.summaryList}>
        {entries.map((entry) => (
          <li key={entry.field}>
            <a
              className={styles.summaryLink}
              href={`#${fieldId(entry.field)}`}
              onClick={(event) => {
                event.preventDefault();
                onSelect(entry.field);
              }}
            >
              {JOURNEY_FIELD_LABELS[entry.field]}: {entry.message}
            </a>
          </li>
        ))}
      </ul>
    </div>
  );
}
