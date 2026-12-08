/*
 * The commit rules the guided onboarding steps share.
 *
 * A step no longer waits for a Continue press to be taken seriously: a deliberate signal — activating
 * an option, pressing Enter in a field, or leaving a field for the rest of the page — commits the
 * answers and, when the step validates, moves the rail on. Two rules make that safe, and both live
 * here rather than in a step component, so the goal step and the availability step cannot disagree
 * about them.
 *
 * **One intent, one write.** The Enter that commits a field and the blur that follows it describe the
 * same answer, so they must not produce two writes or two moves. `AnswerCommitLedger` remembers the
 * answers already committed on the current step and refuses a second claim of the same signature; an
 * edit forgets the record, so the next signal is a new intent, and a step that was left and revisited
 * can be committed again.
 *
 * **What a signal means depends on the control.** A text area keeps its newlines, so its unmodified
 * Enter is text rather than a commit, and Ctrl or Command with Enter is the explicit "this step is
 * done" signal. A key pressed while an input method editor is composing belongs to the composition,
 * never to the rail.
 *
 * Nothing here renders, fetches or validates a step: the rail decides whether a committed answer lets
 * it advance, so these helpers stay provable without a DOM.
 */
import type { KeyboardEvent } from "react";
import type { OnboardingDraft } from "./onboardingDraft";

/**
 * What one deliberate signal asks the rail to do.
 *
 * The four gestures are named rather than folded into a boolean, because each one ends differently:
 *
 * - `activate` is a direct statement about one answer — an option clicked or activated with Enter or
 *   Space, or Enter pressed in a field that keeps no newlines. The rail moves on as soon as the step
 *   validates.
 * - `finish` is the explicit "this step is done" signal a text area offers with Ctrl or Command with
 *   Enter, so an incomplete step refuses it in words instead of waiting silently for more typing.
 * - `leave` is focus leaving a field: the answer is committed, and the rail moves on only once focus
 *   has left the step altogether.
 * - `traverse` is an arrow key moving a radio selection. The arrow states a value and nothing more,
 *   so it commits the value and never moves the rail.
 */
export type AnswerCommitIntent = "activate" | "finish" | "leave" | "traverse";

/** Read-only memory of the answers already committed on the current step. */
export type AnswerCommitLedger = {
  /**
   * Claims one set of answers for committing.
   * @param answers Draft holding the answers the signal is about.
   * @returns True when no signal has committed these exact answers since the last `forget`.
   */
  claim(answers: OnboardingDraft): boolean;
  /** Forgets every claim, because the answers or the current step changed. */
  forget(): void;
};

/**
 * Builds the ledger one mounted rail holds.
 *
 * The memory is a closure rather than module state, so two rails on one page cannot consume each
 * other's claims, and a remount starts with nothing committed — which is what keeps a restored draft
 * from being resubmitted on mount.
 * @returns A ledger that starts with nothing committed.
 */
export function createAnswerCommitLedger(): AnswerCommitLedger {
  let committed: string | null = null;
  return {
    claim: (answers) => {
      const signature = answerSignatureOf(answers);
      if (signature === committed) {
        return false;
      }
      committed = signature;
      return true;
    },
    forget: () => {
      committed = null;
    },
  };
}

/**
 * Reads the answers of one step as the text its commit is recognised by.
 *
 * Only the answers the current step collects are part of the signature: editing a later step must not
 * make an earlier step's committed answers look new, and the step identifier is included so the same
 * answer completed twice on different steps is two intents.
 * @param answers Draft to read.
 * @returns A signature that changes exactly when a committed answer changes.
 */
export function answerSignatureOf(answers: OnboardingDraft): string {
  switch (answers.step) {
    case "goal":
      return JSON.stringify([
        answers.step,
        answers.goal.type,
        answers.goal.title,
        answers.goal.outcome,
      ]);
    case "skills":
      return JSON.stringify([
        answers.step,
        answers.skills.map((skill) => [skill.skillId, skill.level, skill.references]),
      ]);
    case "availability":
      return JSON.stringify([
        answers.step,
        answers.availability.mode,
        answers.availability.durationWeeks,
        answers.availability.hoursPerWeek,
        answers.availability.totalCapHours,
      ]);
    case "account":
    case "review":
      // Neither step commits typed answers: the account step submits credentials through its own
      // action, and the review step's one action creates the journey.
      return answers.step;
  }
}

/**
 * Reports whether a key event belongs to an input method editor composition.
 *
 * A composition owns Enter and Space, so committing on them would cut a word the learner is still
 * composing. `229` is the key code Safari still reports for a key pressed inside a composition, which
 * is why `isComposing` alone is not enough.
 * @param event Key event from an answer control.
 * @returns True when the key belongs to a composition rather than to the rail.
 */
export function isComposingKey(event: KeyboardEvent<HTMLElement>): boolean {
  return event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229;
}

/**
 * Reads what one key press in an answer control asks the rail to do.
 *
 * @param event Key event from the control.
 * @param options Whether the control keeps newlines, which is true for a text area.
 * @returns The commit the press asks for, or `null` when the press belongs to typing.
 */
export function commitIntentFromKey(
  event: KeyboardEvent<HTMLElement>,
  options: { readonly multiline: boolean },
): AnswerCommitIntent | null {
  if (isComposingKey(event) || event.key !== "Enter") {
    return null;
  }
  if (event.ctrlKey || event.metaKey) {
    return "finish";
  }
  // An unmodified Enter in a text area is a newline the answer keeps; the rail waits for the
  // explicit signal or for focus to leave instead.
  return options.multiline ? null : "activate";
}

/**
 * Reports whether a key press moves a radio selection rather than activating the option that has it.
 *
 * A browser moves the checked radio on an arrow key and reports the move as a change, which is why a
 * traversal has to be recognised before the change arrives: passing over options to read them is not
 * a decision to leave the step.
 * @param event Key event from the option.
 * @returns True when the press is an arrow key traversal.
 */
export function isChoiceTraversalKey(event: KeyboardEvent<HTMLElement>): boolean {
  return event.key === "ArrowUp" || event.key === "ArrowDown" || event.key === "ArrowLeft" ||
    event.key === "ArrowRight";
}

/**
 * Reports whether a key press activates the option that currently has focus.
 *
 * A native radio activates on Space by itself; Enter is this rail's addition, and both are matched
 * here so the activation path is one rule rather than a special case per control.
 * @param event Key event from the option.
 * @returns True when the press is an activation of that option.
 */
export function isChoiceActivationKey(event: KeyboardEvent<HTMLElement>): boolean {
  if (isComposingKey(event)) {
    return false;
  }
  return event.key === "Enter" || event.key === " ";
}
