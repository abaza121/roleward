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
 *    from it, so none of them can open a later step or reveal the start action. The wording of the
 *    control that supplies that activation lives here too, so the page cannot offer a commit whose
 *    name leaves out which saved input it commits.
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

/** One step that commits a saved input, which is the pair the commit control is worded for. */
export type ReviewInputChoiceStepId = Exclude<ReviewInputStepId, "analysis">;

/** Visible wording of the control that commits the saved input the open step shows. */
export const REVIEW_INPUT_COMMIT_LABELS: Readonly<Record<ReviewInputChoiceStepId, string>> = {
  advert: "Use this advert",
  experience: "Use this experience",
};

/**
 * Writes the accessible name of one saved input's commit control.
 *
 * The visible wording stays the prefix of the whole name and the saved input's own title follows it, so
 * a journey that lists more than one advert or experience still gives every commit control a name
 * that says which snapshot activating it commits.
 * @param stepId Step whose panel renders the control.
 * @param title Title the saved-input list published for that input.
 * @returns The control's accessible name.
 */
export function reviewInputCommitName(stepId: ReviewInputChoiceStepId, title: string): string {
  return `${REVIEW_INPUT_COMMIT_LABELS[stepId]}: ${title}`;
}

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
 * @param totalSteps How many steps the surrounding flow lists, when it lists more than the three
 * saved-input steps; the default is the progression's own count.
 * @returns One sentence naming the open step and what activating it does.
 */
export function reviewInputStepSentence(
  steps: ReviewInputSteps,
  totalSteps: number = steps.steps.length,
): string {
  const position = `Step ${steps.currentPosition} of ${String(totalSteps)}`;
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

/*
 * The whole flow the shared rail walks: the three saved-input steps above, then the results.
 *
 * The rail needed a fourth step the saved-input progression does not have, and the page must not
 * count or map steps a second time, so this section derives the rail from the progression it already
 * rendered. Two rules it exists to keep.
 *
 * 1. **The Results step needs the run's own authorized document.** A finished status is not enough:
 *    the document on screen must have been read for the run the status named, at the two saved
 *    inputs and versions that run was started with. A document from an earlier attempt, another
 *    snapshot or a superseded selection therefore opens nothing, and the reader stays on Analysis
 *    with the read's own state (loading, failure and retry) beside them.
 * 2. **A stop keeps the reader on Analysis.** `partial`, `failed`, `needs_input` and `interrupted`
 *    are stated as themselves and never advance the rail, so a stopped analysis never looks like a
 *    finished one.
 */

/** The steps of the whole review flow, in the order the rail lists them. */
const REVIEW_FLOW_STEP_IDS = ["advert", "experience", "analysis", "results"] as const;

/** One step of the review flow: a saved-input step, the analysis, or its result. */
export type ReviewFlowStepId = (typeof REVIEW_FLOW_STEP_IDS)[number];

/** Rail label of each flow step, as the rail and the announcement name it. */
export const REVIEW_FLOW_STEP_LABELS: Readonly<Record<ReviewFlowStepId, string>> = {
  advert: "Advert",
  experience: "Experience",
  analysis: "Analysis",
  results: "Results",
};

/** The statuses of an analysis that ended without a result the flow may present. */
export type ReviewStopStatus = "partial" | "failed" | "needs_input" | "interrupted";

/** Every status a finished analysis may publish; `complete` is the only one with a result. */
export type ReviewTerminalStatus = "complete" | ReviewStopStatus;

/** The two saved inputs of one analysis, at the versions it read. */
export type ReviewInputPair = {
  /** `source:<uuid7>` identifier of the saved advert. */
  readonly advertId: string;
  /** Version of that saved advert snapshot. */
  readonly advertVersion: number;
  /** `source:<uuid7>` identifier of the saved experience text. */
  readonly experienceId: string;
  /** Version of that saved experience snapshot. */
  readonly experienceVersion: number;
};

/**
 * What the page knows about the analysis behind the current selection.
 *
 * `reading` is the state a finished analysis is in before its own document is on screen, which is
 * where a loading, failed or superseded read leaves it.
 */
export type ReviewRailResult =
  | { readonly kind: "pending" }
  | { readonly kind: "reading" }
  | { readonly kind: "stopped"; readonly status: ReviewStopStatus }
  | { readonly kind: "ready"; readonly runId: string };

/** The evidence one held result document must satisfy before the flow may open Results. */
export type ReviewResultEvidence = {
  /** Terminal status the analysis published, or null while it has published none. */
  readonly status: ReviewTerminalStatus | null;
  /** Run whose result that status named, or null when it named none. */
  readonly runId: string | null;
  /** Run the result document on screen was read for, or null when none is held. */
  readonly documentRunId: string | null;
  /** Whether that run was started with the two saved inputs and versions selected now. */
  readonly selectionCurrent: boolean;
};

/** One flow step, as the shared rail renders it. */
export type ReviewFlowStep = {
  /** Which step this is. */
  readonly id: ReviewFlowStepId;
  /** Position in the ordered list, counted from one. */
  readonly position: number;
  /** Rail label of the step. */
  readonly label: string;
  /** Whether the step is behind the reader, open, or still ahead of them. */
  readonly state: "complete" | "current" | "upcoming";
};

/** The flow the rail renders, with the two derivations it was built from. */
export type ReviewRail = {
  /** Every step of the flow, in the one order the rail lists. */
  readonly steps: readonly ReviewFlowStep[];
  /** The saved-input progression the first three steps restate. */
  readonly selection: ReviewInputSteps;
  /** What the analysis behind this selection produced. */
  readonly result: ReviewRailResult;
  /** Step the reader is on now. */
  readonly active: ReviewFlowStepId;
  /** Position of `active`, for the sentence the live region announces. */
  readonly activePosition: number;
};

/** The words each non-success status is stated in. */
const STOP_STATUS_WORDS: Readonly<Record<ReviewStopStatus, string>> = {
  partial: "stopped with a partial result",
  failed: "failed",
  needs_input: "needs your input",
  interrupted: "was interrupted",
};

/**
 * Reads what the analysis produced from the run's status and the document on screen.
 *
 * Only a completed run whose own document was read for the inputs it was started with authorizes
 * Results; every other combination is reported for what it is, so the rail never presents a foreign,
 * superseded or missing document as this analysis's result.
 * @param evidence Status, named run, readable document and whether the selection is the run's own.
 * @returns `ready` with the run identifier, `stopped` with the published status, `reading` for a
 * finished run without its own document, and `pending` before any terminal status.
 */
export function deriveReviewResult(evidence: ReviewResultEvidence): ReviewRailResult {
  if (evidence.status === null) {
    return { kind: "pending" };
  }
  if (evidence.status !== "complete") {
    return { kind: "stopped", status: evidence.status };
  }
  const runId = authorizedRunId(evidence);
  return runId === null ? { kind: "reading" } : { kind: "ready", runId };
}

/**
 * Reads the run whose result the document on screen is authorized to present.
 * @param evidence Status, named run, readable document and whether the selection is the run's own.
 * @returns The run identifier, or null when the document is not this run's authorized result.
 */
function authorizedRunId(evidence: ReviewResultEvidence): string | null {
  if (!evidence.selectionCurrent || evidence.runId === null) {
    return null;
  }
  return evidence.documentRunId === evidence.runId ? evidence.runId : null;
}

/**
 * Derives the four-step flow the shared rail renders.
 *
 * The active step comes from the saved-input progression unless the analysis produced its authorized
 * result: a reopened input step is where the reader stands, and the Results step opens only from the
 * Analysis step, so a stale document can never move the flow past an analysis that is still running
 * or stopped.
 * @param input The saved-input progression and what the analysis produced.
 * @returns The four steps in flow order, the active step and what it states.
 */
export function deriveReviewRail(input: {
  readonly selection: ReviewInputSteps;
  readonly result: ReviewRailResult;
}): ReviewRail {
  const { selection, result } = input;
  const active: ReviewFlowStepId =
    result.kind === "ready" && selection.current === "analysis" ? "results" : selection.current;
  const steps = REVIEW_FLOW_STEP_IDS.map(
    (id, index): ReviewFlowStep => ({
      id,
      position: index + 1,
      label: REVIEW_FLOW_STEP_LABELS[id],
      state: flowStepState(id, index, active, selection, result),
    }),
  );
  return {
    steps,
    selection,
    result,
    active,
    // The index is always within the four-step list, so the position is never a guess.
    activePosition: REVIEW_FLOW_STEP_IDS.indexOf(active) + 1,
  };
}

/**
 * Reads where one flow step stands.
 * @param id Which step this is.
 * @param index Its zero-based position in the flow.
 * @param active Step the reader is on now.
 * @param selection The saved-input progression, which states the first two steps.
 * @param result What the analysis produced, which states the last two.
 * @returns `current` for the active step, `complete` behind it, `upcoming` ahead of it.
 */
function flowStepState(
  id: ReviewFlowStepId,
  index: number,
  active: ReviewFlowStepId,
  selection: ReviewInputSteps,
  result: ReviewRailResult,
): ReviewFlowStep["state"] {
  // The active step wins over every other answer: the rail says where the reader is first.
  if (id === active) {
    return "current";
  }
  if (id === "results") {
    // Results is the last step, so it is only ever current or still ahead of the reader.
    return "upcoming";
  }
  if (id === "analysis") {
    return result.kind === "ready" ? "complete" : "upcoming";
  }
  // The saved-input steps report exactly the completion the progression derived for them.
  return selection.steps[index]?.state === "complete" ? "complete" : "upcoming";
}

/**
 * Writes the sentence the page's live region announces for the active flow step.
 *
 * It is derived from the same flow the rail lists, so the announcement's step count is the rail's
 * and it can never describe a step the rail is not showing. On the Analysis step it reports the
 * analysis's own state instead of promising a result a stopped or unread run does not have.
 * @param rail The derived flow.
 * @returns One sentence naming the active step and what it holds.
 */
export function reviewFlowStepSentence(rail: ReviewRail): string {
  const position = `Step ${String(rail.activePosition)} of ${String(rail.steps.length)}`;
  if (rail.active === "results") {
    return `${position}: the analysis finished. Read its requirements, gap mappings and decisions.`;
  }
  if (rail.active === "analysis") {
    if (rail.result.kind === "stopped") {
      const words = STOP_STATUS_WORDS[rail.result.status];
      return `${position}: the analysis ${words} and produced no result.`;
    }
    if (rail.result.kind === "reading") {
      return (
        `${position}: the analysis finished and its result for these inputs is not available yet.`
      );
    }
  }
  // The saved-input steps keep the progression's own sentences, stated at the flow's step count.
  return reviewInputStepSentence(rail.selection, rail.steps.length);
}
