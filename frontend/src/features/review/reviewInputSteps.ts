/*
 * The saved-input progression the Review page walks before an analysis may be started.
 *
 * The page used to show both saved-input lists and the start control at once, so the newest saved
 * input it defaulted to looked exactly like a choice the learner had made. This module is the
 * derivation the page consumes instead: three ordered steps, one of them open, and the two commit
 * flags a caller renders from. It is a pure function of what the learner activated and what the
 * journey still lists, so it holds no state, sends no request and can be mapped onto a shared rail
 * without being restated.
 *
 * Four rules this module exists to keep.
 *
 * 1. **Only an activation commits.** The identifiers the learner activated are the whole input to the
 *    derivation. The newest saved input, a hydrated value, focus, Back and a re-render are all absent
 *    from it, so none of them can open a later step or reveal the start action.
 * 2. **The server's list decides validity.** An activated identifier counts only while the journey
 *    still lists that saved input. A blank, stale or restored value therefore commits nothing and can
 *    never reach the analysis step, which is what keeps a start from naming a source the server no
 *    longer holds.
 * 3. **Reopening is not a reset.** The step the learner opened is honoured up to the furthest step
 *    their activations committed, so reopening an input keeps its selection and keeps the action that
 *    follows it available, while Back cannot unlock a step whose input was never activated.
 * 4. **Choosing is not starting.** The analysis step states that both saved inputs are chosen. It
 *    starts nothing: the page's own explicit start control stays the only dispatch, so the scope,
 *    stage dependencies, retry and result validation of an analysis are untouched by this module.
 */

/** The steps the review opens before an analysis runs, in the order it opens them. */
const REVIEW_INPUT_STEP_IDS = ["advert", "experience", "analysis"] as const;

/** One step of the saved-input progression. */
export type ReviewInputStepId = (typeof REVIEW_INPUT_STEP_IDS)[number];

/** Short label of each step, as a rail, a panel heading or an announcement names it. */
export const REVIEW_INPUT_STEP_LABELS: Readonly<Record<ReviewInputStepId, string>> = {
  advert: "Job advert",
  experience: "Experience",
  analysis: "Analysis",
};

/** What the learner has done so far, as the page can state it without asking the server. */
export type ReviewInputSelection = {
  /** `source:<uuid7>` identifiers of the saved job adverts the journey currently lists. */
  readonly savedAdvertIds: readonly string[];
  /** `source:<uuid7>` identifiers of the saved experience texts the journey currently lists. */
  readonly savedExperienceIds: readonly string[];
  /** Advert the learner activated, or null before any activation. */
  readonly activatedAdvertId: string | null;
  /** Experience the learner activated, or null before any activation. */
  readonly activatedExperienceId: string | null;
  /** Step the learner last opened; honoured only up to the furthest committed step. */
  readonly openStepId: ReviewInputStepId;
};

/** One derived step of the progression. */
export type ReviewInputStep = {
  /** Which step this is. */
  readonly id: ReviewInputStepId;
  /** Position in the ordered list, counted from one. */
  readonly position: number;
  /** Short label the page renders for the step. */
  readonly label: string;
  /** Whether the step is behind the learner, open, or still ahead of them. */
  readonly state: "complete" | "current" | "upcoming";
};

/** The progression the page renders, derived from one selection. */
export type ReviewInputSteps = {
  /** Every step, in the one order the page and a rail both use. */
  readonly steps: readonly ReviewInputStep[];
  /** Step whose panel is open, which is the only one the page renders in full. */
  readonly current: ReviewInputStepId;
  /** Position of `current`, for the sentence the live region announces. */
  readonly currentPosition: number;
  /** Whether an activated advert the journey still lists is chosen. */
  readonly advertCommitted: boolean;
  /** Whether both activated inputs are chosen, which is the only state a start may come from. */
  readonly experienceCommitted: boolean;
};

/**
 * Reports whether an activated identifier is one the journey still lists.
 *
 * The saved-input list is the server's answer, so this is the whole validity test: an empty string,
 * a value from an earlier list and an identifier that was never saved all fail it.
 * @param activatedId Identifier the learner activated, or null before any activation.
 * @param savedIds Identifiers the journey's saved-input list currently carries.
 * @returns True when the activation names a saved input the journey still holds.
 */
function isListed(activatedId: string | null, savedIds: readonly string[]): boolean {
  return activatedId !== null && activatedId !== "" && savedIds.includes(activatedId);
}

/**
 * Derives the three-step progression from what the learner activated.
 *
 * The furthest committed step is decided first, because it is the bound every other answer follows
 * from: an advert activation that survives the saved list opens Experience, both activating opens
 * the analysis step, and nothing else opens anything.
 * @param selection Activated identifiers, the saved identifiers the journey lists, and the step the
 * learner last opened.
 * @returns The ordered steps, the open step and the two commit flags.
 */
export function deriveReviewInputSteps(selection: ReviewInputSelection): ReviewInputSteps {
  const advertCommitted = isListed(selection.activatedAdvertId, selection.savedAdvertIds);
  const experienceCommitted =
    advertCommitted && isListed(selection.activatedExperienceId, selection.savedExperienceIds);
  // Index of the furthest step the activations committed. The analysis step sits at index two, so
  // reaching it requires both activations to name saved inputs the journey still lists.
  const furthestIndex = experienceCommitted ? 2 : advertCommitted ? 1 : 0;
  // A reopened step is honoured only when it is not beyond that point; an unknown or out-of-range
  // value falls back to the furthest committed step rather than opening anything.
  const openIndex = REVIEW_INPUT_STEP_IDS.indexOf(selection.openStepId);
  const currentIndex = openIndex >= 0 && openIndex <= furthestIndex ? openIndex : furthestIndex;
  // Which step's own input is already chosen, in the same order as the steps. The analysis step has
  // no commit of its own: it is where the learner's start belongs, not a saved input.
  const committed: readonly boolean[] = [advertCommitted, experienceCommitted, false];
  const steps = REVIEW_INPUT_STEP_IDS.map((id, index) => ({
    id,
    position: index + 1,
    label: REVIEW_INPUT_STEP_LABELS[id],
    // A step is complete once its own input is chosen, even while an earlier step is open again, so
    // reopening an input shows the work behind it as done rather than as still ahead of the learner.
    state:
      index === currentIndex ? "current" : committed[index] === true ? "complete" : "upcoming",
  })) satisfies readonly ReviewInputStep[];
  return {
    steps,
    current: REVIEW_INPUT_STEP_IDS[currentIndex] ?? REVIEW_INPUT_STEP_IDS[0],
    currentPosition: currentIndex + 1,
    advertCommitted,
    experienceCommitted,
  };
}

/**
 * Writes the sentence the page's live region announces for the open step.
 *
 * It is derived from the same progression the panels render, so the announcement cannot describe a
 * step the page is not showing, and it says that choosing is not starting on the one step where a
 * learner might expect otherwise.
 * @param steps The derived progression.
 * @returns One sentence naming the open step and what activating it does.
 */
export function reviewInputStepSentence(steps: ReviewInputSteps): string {
  const position = `Step ${steps.currentPosition} of ${steps.steps.length}`;
  switch (steps.current) {
    case "advert":
      return `${position}: choose the saved job advert this analysis reads.`;
    case "experience":
      return `${position}: choose the saved experience the analysis reads.`;
    case "analysis":
      return (
        `${position}: both saved inputs are chosen. Nothing is analysed until you activate the ` +
        "start control."
      );
  }
}
