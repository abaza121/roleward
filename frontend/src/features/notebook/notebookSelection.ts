/**
 * The learner's uncommitted notebook selection, and the revision it becomes.
 *
 * The notebook read lists only the snapshots the stored selection holds, and each listed view
 * states `selected` and `excluded` as the record has them. A learner's edit is therefore a *pick*
 * per listed snapshot, held beside the stored selection rather than in place of it: a source the
 * learner has not touched adopts whatever the record now says, which is what makes an explicit
 * reload after a stale refusal show the server's newer selection while the learner's own picks
 * survive it.
 *
 * The revision this module builds is the complete selection after the change, with the plan pin
 * and the version the read returned — the two members the server compares before it writes. Nothing
 * here decides whether a pack is ready, which snapshot is acceptable evidence or what reason is
 * adequate; the server owns all three, and a refusal it sends is rendered as sent.
 */
import type { LearningNotebook, NotebookSelectionBody, NotebookSource } from "../../api/notebook";

/** The two states a learner may choose for one listed snapshot; the record stores one of them. */
export type SelectionChoice = "selected" | "excluded";

/**
 * The learner's uncommitted edit: one pick per snapshot they touched, and their own reason.
 *
 * The reason is the learner's words, not a generated clause: the revision stores "one paragraph
 * the learner can read", so a client that wrote it for them would record a decision nobody made.
 */
export type SelectionDraft = {
  /** Picks keyed by snapshot identifier; a snapshot with no entry follows the stored record. */
  readonly picks: ReadonlyMap<string, SelectionChoice>;
  /** The learner's reason for the change, exactly as typed and never trimmed here. */
  readonly reason: string;
};

/** The draft before the learner has touched anything. */
export const EMPTY_DRAFT: SelectionDraft = { picks: new Map(), reason: "" };

/** One listed snapshot's state as this draft would commit it. */
export type SelectionEntry = {
  /** `source:<uuid7>` identifier of the listed snapshot. */
  readonly snapshotId: string;
  /** The choice this draft commits, or null when neither the draft nor the read states one. */
  readonly choice: SelectionChoice | null;
};

/** The complete selection a revision would send, with the facts the panel reports about it. */
export type SelectionSummary = {
  /** One entry per listed snapshot, in the notebook read's selected-then-excluded order. */
  readonly entries: readonly SelectionEntry[];
  /** Every snapshot the revision selects, each once. */
  readonly selected: readonly string[];
  /** Every snapshot the revision excludes, each once. */
  readonly excluded: readonly string[];
  /** Listed snapshots neither list would name, which a revision must not silently drop. */
  readonly unrecorded: readonly string[];
  /** True when the revision names a different selection than the stored notebook holds. */
  readonly changed: boolean;
};

/**
 * Reads the state a listed source view publishes.
 *
 * The contract's read answers `excluded: not selected`, so both true or both false would be a
 * value the server does not produce. It is still handled: a source the read records in neither
 * list is reported as unrecorded instead of being quietly committed as an exclusion.
 * @param source One source the notebook read returned.
 * @returns The published choice, or null when the view names neither list.
 */
function baseChoice(source: NotebookSource): SelectionChoice | null {
  if (source.selected) {
    return "selected";
  }
  if (source.excluded) {
    return "excluded";
  }
  return null;
}

/**
 * Reads the choice this draft would commit for one listed source.
 * @param source One source the notebook read returned.
 * @param draft The learner's current draft.
 * @returns The learner's pick when they made one, otherwise the state the record publishes.
 */
function choiceOf(source: NotebookSource, draft: SelectionDraft): SelectionChoice | null {
  return draft.picks.get(source.snapshot.id) ?? baseChoice(source);
}

/**
 * Builds a draft with one snapshot's choice replaced.
 * @param draft The learner's current draft.
 * @param snapshotId Snapshot the learner changed.
 * @param choice The state they chose for it.
 * @returns A new draft; the previous map is never mutated, so React sees the change.
 */
export function withPick(
  draft: SelectionDraft,
  snapshotId: string,
  choice: SelectionChoice,
): SelectionDraft {
  const picks = new Map(draft.picks);
  picks.set(snapshotId, choice);
  return { picks, reason: draft.reason };
}

/**
 * Builds a draft with the learner's reason replaced.
 * @param draft The learner's current draft.
 * @param reason The text they typed, exactly as typed.
 * @returns A new draft with the same picks.
 */
export function withReason(draft: SelectionDraft, reason: string): SelectionDraft {
  return { picks: draft.picks, reason };
}

/**
 * Reports whether two identifier lists name the same set.
 *
 * The server compares membership — each snapshot once, disjoint across the two lists — so order is
 * not part of the revision and a reordered list is not a change this panel should send.
 * @param left One list of snapshot identifiers.
 * @param right The other list.
 * @returns True when both lists hold the same members.
 */
function sameMembers(left: readonly string[], right: readonly string[]): boolean {
  if (left.length !== right.length) {
    return false;
  }
  const members = new Set(left);
  return right.every((member) => members.has(member));
}

/**
 * Builds the complete selection a revision would send, and whether it differs from the record.
 * @param sources Every source the notebook read returned.
 * @param notebook The stored notebook record the revision is stated against.
 * @param draft The learner's current draft.
 * @returns The entries, both identifier lists, the unrecorded sources and the change flag.
 */
export function summarise(
  sources: readonly NotebookSource[],
  notebook: LearningNotebook,
  draft: SelectionDraft,
): SelectionSummary {
  const entries: SelectionEntry[] = sources.map((source) => ({
    snapshotId: source.snapshot.id,
    choice: choiceOf(source, draft),
  }));
  const selected = entries
    .filter((entry) => entry.choice === "selected")
    .map((entry) => entry.snapshotId);
  const excluded = entries
    .filter((entry) => entry.choice === "excluded")
    .map((entry) => entry.snapshotId);
  const unrecorded = entries
    .filter((entry) => entry.choice === null)
    .map((entry) => entry.snapshotId);
  return {
    entries,
    selected,
    excluded,
    unrecorded,
    changed:
      !sameMembers(selected, notebook.selected_snapshot_ids) ||
      !sameMembers(excluded, notebook.excluded_snapshot_ids),
  };
}

/**
 * Builds the revision body for one draft at one expected version.
 *
 * Every member comes from the read or from the learner: the plan pin is the notebook's own, the
 * version is the one the caller asserts, and the lists come from {@link summarise}. The reason is
 * trimmed because the route's minimum length is measured after stripping whitespace, so a reason
 * of spaces would be refused only after the request had been sent.
 * @param summary The selection this revision would commit.
 * @param notebook The stored notebook record the revision is stated against.
 * @param expectedVersion Notebook version the caller last read.
 * @param reason The learner's reason for the change.
 * @returns The typed request body the selection route documents.
 */
export function selectionBody(
  summary: SelectionSummary,
  notebook: LearningNotebook,
  expectedVersion: number,
  reason: string,
): NotebookSelectionBody {
  return {
    schema_version: 1,
    plan_id: notebook.plan_id,
    plan_version: notebook.plan_version,
    reason: reason.trim(),
    expected_notebook_version: expectedVersion,
    selected_snapshot_ids: [...summary.selected],
    excluded_snapshot_ids: [...summary.excluded],
  };
}

/**
 * Names the change a committed revision made, from the two versions it reports.
 *
 * The panel states both versions rather than only the new one, because a revision is a change to
 * a selection the learner read and the previous version is what identifies it.
 * @param previousVersion Version the committed revision replaced, or null for the first revision.
 * @param notebookVersion Version the committed revision produced.
 * @returns A sentence naming both versions.
 */
export function revisionSentence(
  previousVersion: number | null,
  notebookVersion: number,
): string {
  if (previousVersion === null) {
    return `The selection was recorded as notebook version ${String(notebookVersion)}, the first revision.`;
  }
  return `The selection moved from notebook version ${String(previousVersion)} to ${String(notebookVersion)}.`;
}
