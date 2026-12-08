import { useId } from "react";
import type { JSX } from "react";
import { useMediaQuery } from "./useMediaQuery";
import styles from "./StepRail.module.css";

/**
 * The viewport query that selects the compact step label.
 *
 * It is the narrow side of the stylesheet's `min-width: 48rem` row rule, so the viewport that stacks
 * the rail is the one that gets the short labels. The variant changes text, and only a query read in
 * JavaScript can choose text: a media query alone can hide a label but not replace it.
 */
const COMPACT_RAIL_QUERY = "(max-width: 47.99rem)";

/** The glyph painted on a completed step; the word beside it carries the same meaning. */
const COMPLETED_MARK = "✓";

/**
 * The word a step's edit control paints when its accessible name names no action of its own.
 *
 * The visible text is otherwise the verb the control's own accessible name begins with, so the two
 * cannot disagree.
 */
const DEFAULT_EDIT_TEXT = "Edit";

/** Where one step stands in the flow. The value is also the item's `data-state`. */
export type StepRailState = "completed" | "current" | "upcoming";

/** One ordered step of a guided flow. */
export type StepRailStep = {
  /** Stable identifier compared with `activeStepId` and `completedStepIds`. */
  readonly id: string;
  /** Name of the step as the reader sees it, for example `Goal and role`. */
  readonly label: string;
  /**
   * Optional short form painted at 375 px, for example `Goal` instead of `Goal and role`.
   *
   * It replaces the label at that width, so it also becomes the step's accessible name there: the
   * name a screen reader reads is always the name the step shows. The order of the list and the
   * state words beside it never change with the viewport.
   */
  readonly compactLabel?: string;
  /**
   * Optional edit action for a step the reader has reached.
   *
   * The rail renders the control for a current or completed step only, because editing an answer
   * that does not exist yet gives the reader nothing to change.
   */
  readonly onEdit?: () => void;
};

/** Builds the accessible name of one step's edit control. */
export type StepRailEditLabel = (step: StepRailStep) => string;

/** Props of the shared step rail. */
export type StepRailProps = {
  /** Steps in flow order; this is the order the ordered list announces. */
  readonly steps: readonly StepRailStep[];
  /**
   * Identifier of the step the reader is on now.
   *
   * Exactly one step is current, and a completed step that is also the active one reports the
   * current state: the rail says where the reader is before it says what is behind them.
   */
  readonly activeStepId: string;
  /** Identifiers of the steps already answered; omitted means none are. */
  readonly completedStepIds?: readonly string[];
  /** Accessible name of the rail's navigation landmark, for example `Setup steps`. */
  readonly label: string;
  /**
   * Builds each edit control's accessible name; the default is `Edit <label>`.
   *
   * The word the control paints is the verb this name begins with, so the visible text is part of
   * the accessible name (WCAG 2.5.3) whatever wording a consumer supplies, and the step stays named
   * so two controls on one rail are never told apart only by position.
   */
  readonly editActionLabel?: StepRailEditLabel;
};

/**
 * Renders the ordered steps of one guided flow.
 *
 * It is presentation only: the rail navigates nowhere, holds no draft and announces nothing, so a
 * consumer keeps the state and decides what an edit action does. The semantics are carried by the
 * markup — an ordered list in flow order, `aria-current="step"` on the one active step, the number
 * or tick with the state words, and an `aria-labelledby` from each item to its own label and state —
 * so no state of a step is told apart from another by colour alone. Nothing scrolls sideways at
 * 375 px: the list wraps, labels break rather than widen the page, and the compact label keeps the
 * rows short. The narrower variant is also named in the markup as `data-compact`, so a stylesheet or
 * a test can tell which of the two label sets is on screen without measuring text. A step's edit
 * control paints the verb its own accessible name begins with, so the visible text a reader sees is
 * always part of the name assistive technology reads.
 * @param props Steps, the active and completed identifiers, and the rail's own name.
 * @returns A labelled navigation landmark holding the ordered step list.
 */
export function StepRail({
  steps,
  activeStepId,
  completedStepIds = [],
  label,
  editActionLabel,
}: StepRailProps): JSX.Element {
  const compact = useMediaQuery(COMPACT_RAIL_QUERY);
  const idPrefix = useId();
  const completed = new Set(completedStepIds);
  const editLabel = editActionLabel ?? defaultEditLabel;
  // One name per control, read twice: it labels the button and it states the visible word, so the
  // accessible name always contains the text a reader sees.
  const editNameOf = (step: StepRailStep): string => editLabel(step);

  return (
    <nav className={styles.rail} aria-label={label} data-compact={compact ? "true" : "false"}>
      <ol className={styles.list}>
        {steps.map((step, index) => {
          const state = stepState(step.id, activeStepId, completed);
          const words = stateWordsOf(state);
          const labelId = `${idPrefix}label${String(index)}`;
          const stateId = `${idPrefix}state${String(index)}`;

          return (
            <li
              key={step.id}
              className={styles.item}
              data-state={state}
              aria-current={state === "current" ? "step" : undefined}
              aria-labelledby={words === null ? labelId : `${labelId} ${stateId}`}
            >
              <span className={styles.marker} aria-hidden="true">
                {state === "completed" ? COMPLETED_MARK : String(index + 1)}
              </span>
              <span className={styles.label} id={labelId}>
                {labelOf(step, compact)}
              </span>
              {words === null ? null : (
                <span className={styles.state} id={stateId}>
                  {words}
                </span>
              )}
              {state === "upcoming" || step.onEdit === undefined ? null : (
                <button
                  type="button"
                  className={styles.edit}
                  onClick={step.onEdit}
                  aria-label={editNameOf(step)}
                >
                  {visibleEditTextOf(editNameOf(step))}
                </button>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

/**
 * Reads where one step stands in the flow.
 * @param stepId Identifier of the step being rendered.
 * @param activeStepId Identifier of the step the reader is on.
 * @param completedIds Identifiers of the steps already answered.
 * @returns `current` for the active step, `completed` for an answered one, `upcoming` otherwise.
 */
function stepState(
  stepId: string,
  activeStepId: string,
  completedIds: ReadonlySet<string>,
): StepRailState {
  // The active step wins over completion: the reader is here now, whatever is behind them.
  if (stepId === activeStepId) {
    return "current";
  }
  if (completedIds.has(stepId)) {
    return "completed";
  }
  return "upcoming";
}

/**
 * Reads the words that state one step's progress beside its label.
 * @param state Where the step stands in the flow.
 * @returns Visible words for a current or completed step, and nothing for one not reached yet.
 */
function stateWordsOf(state: StepRailState): string | null {
  if (state === "current") {
    return "Current step";
  }
  if (state === "completed") {
    return "Completed";
  }
  return null;
}

/**
 * Chooses the label to paint for one step.
 * @param step The step being rendered.
 * @param compact True when the viewport is the narrow one that asks for the short form.
 * @returns The compact label when it exists and the viewport is narrow, and the full label otherwise.
 */
function labelOf(step: StepRailStep, compact: boolean): string {
  if (compact && step.compactLabel !== undefined) {
    return step.compactLabel;
  }
  return step.label;
}

/**
 * Names a step's edit control after the step whose answer it edits.
 * @param step The step the control edits.
 * @returns The control's accessible name.
 */
function defaultEditLabel(step: StepRailStep): string {
  return `Edit ${step.label}`;
}

/**
 * Reads the word one edit control paints, from the control's own accessible name.
 *
 * WCAG 2.5.3 (label in name) requires a control's visible text to be part of its accessible name, so
 * the visible word is not a constant a caller's wording could contradict: it is the verb the name
 * begins with, which is the action the name promises a reader. The default wording therefore paints
 * `Edit`, and a caller that names the same action `Reopen the Advert step` paints `Reopen`.
 * @param name The control's accessible name.
 * @returns The word to paint; never empty, and always a prefix of the name.
 */
function visibleEditTextOf(name: string): string {
  const [verb] = name.trim().split(/\s+/u);
  return verb === undefined || verb === "" ? DEFAULT_EDIT_TEXT : verb;
}
