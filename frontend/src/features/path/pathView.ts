/**
 * The derivations the path page renders, kept out of the component.
 *
 * Everything here is a label or a join of two documents the server published; nothing counts, ranks,
 * promotes or scores. Three rules shape the module.
 *
 * **A step state is joined, never inferred.** `stepRows` matches each ordered `PathStep` with the
 * fold entry that carries its own `step_key`, and a step the fold does not report keeps a null
 * state. The page then says the fold reports nothing for that step rather than guessing `not_started`
 * from an absence, so a `done` step can never appear because a lookup failed.
 *
 * **A step state is not a skill state (D-29).** The two vocabularies are separate tables of labels
 * here and are never translated into one another: `STEP_STATE_LABELS` names what happened to a step
 * of the path, `SKILL_STATE_LABELS` names what the stored evidence fold says about a skill.
 *
 * **`needs_review` keeps its own name.** It is its own group with its own note, so a page cannot
 * render it as a weak `demonstrated` and cannot fold it into `not_assessed`.
 */
import type { PathStep, SkillPathVersion, StepKind } from "../../api/path";
import type { ProgressCheck, StepProgress, StepState } from "../../api/progress";
import type { SkillEvidenceRow, SkillState } from "../../api/pathProgress";
import { SKILL_STATES } from "../../api/pathProgress";

/** What each step kind asks the learner to do, as the page labels it. */
export const STEP_KIND_LABELS: Record<StepKind, string> = {
  learn: "Learn",
  practise: "Practise",
  assess: "Assess",
  validate: "Validate",
};

/** What each step kind asks for, in one line, so a kind label is never just a word. */
export const STEP_KIND_NOTES: Record<StepKind, string> = {
  learn: "Study the skill for the first time.",
  practise: "Apply the skill in an exercise or a project.",
  assess: "Demonstrate the skill against a rubric, so an accepted evaluation can record evidence.",
  validate:
    "Confirm a skill you reported knowing. A self-report is never evidence, so it gets this step " +
    "rather than a silent skip.",
};

/** The closed step states, named as the step's own state rather than the skill's. */
export const STEP_STATE_LABELS: Record<StepState, string> = {
  not_started: "Not started",
  in_progress: "In progress",
  done: "Done",
  skipped: "Skipped",
  blocked: "Blocked",
};

/**
 * What each step state means, so `done` is read as the step's own completion rule.
 *
 * `done` is defined by the step's kind and never promotes the skill the step teaches; a `skipped`
 * step is an explicit, unvalidated skip; a `blocked` step is waiting on something the fold names.
 */
export const STEP_STATE_NOTES: Record<StepState, string> = {
  not_started: "You have not opened this step.",
  in_progress: "Work on this step has begun and is not finished.",
  done: "This step's own completion rule was met. That is not a skill state.",
  skipped: "You chose to skip this step; it stays recorded as an explicit, unvalidated skip.",
  blocked: "Something prevents work on this step, and the fold states what.",
};

/** The five IDD §5.2 skill states, strongest first; the seam's own order decides it. */
export const SKILL_STATE_ORDER: readonly SkillState[] = SKILL_STATES;

/** What each IDD §5.2 state means, in the words the page uses for it. */
export const SKILL_STATE_LABELS: Record<SkillState, string> = {
  demonstrated: "Demonstrated",
  practising: "Practising",
  familiar: "Familiar",
  needs_review: "Needs review",
  not_assessed: "Not assessed",
};

/** What each skill state rests on, so no state is a bare word on the page. */
export const SKILL_STATE_NOTES: Record<SkillState, string> = {
  demonstrated:
    "A rubric threshold was met, and this row names the evidence records that proved it.",
  practising: "Work is recorded, and nothing has demonstrated the skill at the depth it needs yet.",
  familiar: "The stored fold recorded familiarity. Familiarity is not a demonstration.",
  needs_review:
    "The recorded evidence disagreed, so this is its own state: it is not demonstrated, and it is " +
    "not folded into not assessed.",
  not_assessed: "No accepted evidence reaches this skill, so nothing is demonstrated.",
};

/**
 * The reason a skip carries when the learner typed none.
 *
 * The engine reports a skipped step with a reason and refuses a silent one, so a skip always states
 * something. This sentence is the client's own, says exactly what happened, and never claims the
 * learner gave a reason they did not give.
 */
export const FIXED_SKIP_REASON = "The learner skipped this step without stating a reason.";

/** Longest reason the progress contract accepts, mirrored so a control never sends a refused text. */
export const SKIP_REASON_MAX_LENGTH = 500;

/** One step of the path joined with the state the fold recorded for it. */
export type StepRow = {
  /** One-based position of the step in the path's deterministic order. */
  readonly position: number;
  /** The step exactly as the path version published it. */
  readonly step: PathStep;
  /** The fold's entry for this step key, or null when the fold reports none. */
  readonly progress: StepProgress | null;
};

/**
 * Joins one path version's ordered steps with the fold's recorded states.
 *
 * The join is by step key, never by position, so a reorder cannot attach one step's state to
 * another. A step the fold does not report keeps a null entry: the page then says the fold reports
 * nothing for it instead of inventing a state.
 * @param path Path version whose steps are rendered, in its own order.
 * @param fold The step fold, or null before it has been read.
 * @returns One row per path step, in path order.
 */
export function stepRows(
  path: SkillPathVersion,
  fold: ProgressCheck | null,
): readonly StepRow[] {
  return path.steps.map((step, index) => ({
    position: index + 1,
    step,
    progress: fold === null ? null : (fold.steps.find((entry) => entry.step_key === step.step_key) ?? null),
  }));
}

/**
 * Reads the key of the step the fold names next, or null when it names none.
 * @param fold The step fold, or null before it has been read.
 * @returns The next step key, or null.
 */
export function nextStepKey(fold: ProgressCheck | null): string | null {
  return fold === null ? null : fold.next_step;
}

/**
 * Reads the fold's own sentence for why the next step is that one, or why none is named.
 * @param fold The step fold, or null before it has been read.
 * @returns The reason, or null when the fold published none.
 */
export function nextStepReason(fold: ProgressCheck | null): string | null {
  return fold === null ? null : fold.reason;
}

/**
 * Reports whether one step may be skipped from this page.
 *
 * Only a `validate` step carries the control: skipping a validation leaves the skill unvalidated and
 * visible, which the page states, whereas skipping study or assessment work would hide work the plan
 * schedules. A step already skipped has nothing left to record, and a done step needs no skip.
 * @param row Step row as the page rendered it.
 * @returns True when the skip control belongs on this row.
 */
export function canSkipStep(row: StepRow): boolean {
  if (row.step.kind !== "validate") {
    return false;
  }
  const state = row.progress === null ? null : row.progress.state;
  return state !== "skipped" && state !== "done";
}

/**
 * Turns one typed reason into the reason a skip records.
 *
 * The learner's own words are trimmed and sent unchanged; when they typed nothing the module's fixed
 * sentence travels instead, because a skip always states a reason and the page never invents one on
 * the learner's behalf.
 * @param stated What the learner typed, exactly as the control holds it.
 * @returns The reason the skip records.
 */
export function skipReasonFor(stated: string): string {
  const trimmed = stated.trim();
  return trimmed === "" ? FIXED_SKIP_REASON : trimmed.slice(0, SKIP_REASON_MAX_LENGTH);
}

/** One state's skill rows, with the words that explain the state. */
export type SkillGroup = {
  /** IDD §5.2 state every row of this group reports. */
  readonly state: SkillState;
  /** Label of the state, for example `Needs review`. */
  readonly label: string;
  /** One line stating what the state rests on. */
  readonly note: string;
  /** The stored rows in this state, in the report's own order. */
  readonly rows: readonly SkillEvidenceRow[];
};

/**
 * Groups the report's skill rows by their stored state, strongest state first.
 *
 * The report already orders its rows by skill identifier, and this keeps that order inside a group.
 * States with no row are omitted rather than rendered as an empty heading, and the report's own three
 * totals are shown beside the groups, so nothing here recounts anything.
 * @param rows Stored skill rows exactly as the report published them.
 * @returns One group per state that carries at least one row.
 */
export function skillGroups(rows: readonly SkillEvidenceRow[]): readonly SkillGroup[] {
  return SKILL_STATE_ORDER.filter((state) => rows.some((row) => row.state === state)).map(
    (state) => ({
      state,
      label: SKILL_STATE_LABELS[state],
      note: SKILL_STATE_NOTES[state],
      rows: rows.filter((row) => row.state === state),
    }),
  );
}

/** One evidence record cited by the rows on screen. */
export type CitedEvidence = {
  /** `evidence:<uuid7>` identifier the report named. */
  readonly evidenceId: string;
  /** Skills whose demonstrated row cites this record, in the report's order. */
  readonly skillIds: readonly string[];
};

/**
 * Builds the evidence register from the demonstrated rows the report published.
 *
 * Only a `demonstrated` row may cite evidence, so a row in any other state contributes nothing even
 * if a document carried identifiers for it. The register is derived from the rows on screen rather
 * than remembered, so a link always has a target on this page.
 * @param rows Stored skill rows exactly as the report published them.
 * @returns One entry per cited record, in the order the report first names it.
 */
export function citedEvidence(rows: readonly SkillEvidenceRow[]): readonly CitedEvidence[] {
  const order: string[] = [];
  const byEvidence = new Map<string, string[]>();
  for (const row of rows) {
    if (row.state !== "demonstrated") {
      continue;
    }
    for (const evidenceId of row.evidence_ids) {
      const skills = byEvidence.get(evidenceId);
      if (skills === undefined) {
        order.push(evidenceId);
        byEvidence.set(evidenceId, [row.skill_id]);
        continue;
      }
      if (!skills.includes(row.skill_id)) {
        skills.push(row.skill_id);
      }
    }
  }
  return order.map((evidenceId) => ({
    evidenceId,
    skillIds: byEvidence.get(evidenceId) ?? [],
  }));
}

/**
 * Builds the fragment identifier one evidence register entry is addressable by.
 *
 * The page's own `useId` prefix keeps two mounts from minting the same identifier, and the evidence
 * identifier is encoded so a record identifier with punctuation still yields one fragment.
 * @param prefix Identifier prefix of the page instance.
 * @param evidenceId `evidence:<uuid7>` identifier the report named.
 * @returns The fragment identifier of that register entry.
 */
export function evidenceAnchorId(prefix: string, evidenceId: string): string {
  return `${prefix}-evidence-${encodeURIComponent(evidenceId)}`;
}
