/**
 * The goal page's own vocabulary, draft rules and grouping helpers.
 *
 * Everything in this module is presentation logic over documents the API seams publish: it labels
 * the closed vocabularies, validates the three answers a goal states, and groups a gap by the basis
 * of the requirement behind each row and then by its coverage state. It derives no coverage, no
 * count, no percentage and no target: a target comes from the goal document and a state from the
 * gap document, and a value that is not in those documents does not exist here.
 *
 * **A basis is what says which claim a target is.** Only `job_requirement` is an employer
 * requirement; the three template bases and `learner_added` are inferred or learner-supplied (D-27).
 * The labels below say so in words rather than in a colour or an icon, so a target's provenance
 * survives a monochrome screen and a screen reader alike.
 *
 * **No invented target.** When a role goal's advert has no completed analysis, the page offers the
 * targets of a reviewed role template and states that the requirement basis is absent. Those targets
 * belong to the template, not to the goal, so the grouping function never receives them as goal
 * targets and no code path can present one as an employer requirement.
 */
import type { Goal, GoalTarget, TargetBasis } from "../../api/goal";
import type { GoalGap, GoalGapItem, GoalGapState } from "../../api/goalGap";
import { GOAL_GAP_STATES, TARGET_BASES } from "../../api/goalGap";
import type { GoalTemplate, GoalTemplateTarget } from "../../api/goal";
import { GOAL_TYPES } from "../onboarding/onboardingLabels";
import type { GoalType } from "../../api/goal";

/** Longest goal title the goal contract accepts. */
export const GOAL_TITLE_MAX = 200;

/** Longest goal outcome statement the goal contract accepts. */
export const GOAL_OUTCOME_MAX = 1000;

/** How each closed goal type is offered on this page, in the rail's own words. */
export const GOAL_TYPE_LABELS: Readonly<Record<GoalType, string>> = {
  role: "A role I am preparing for",
  project: "A project I want to build",
  new_stack: "A technology stack I want to learn",
};

/** The goal types the page offers, in the order the rail offers them. */
export const GOAL_TYPE_CHOICES: readonly GoalType[] = GOAL_TYPES;

/**
 * What each target basis means, said as the claim it allows.
 *
 * The `job_requirement` entry names an employer; every other entry says the target is inferred or
 * the learner's own addition, which is the distinction D-27 requires the interface to keep.
 */
export const BASIS_LABELS: Readonly<Record<TargetBasis, string>> = {
  job_requirement: "Employer requirement",
  role_template: "Inferred from a reviewed role template",
  project_template: "Inferred from a reviewed project template",
  stack_template: "Inferred from a reviewed stack template",
  learner_added: "Added by you from the reviewed catalogue",
};

/** One sentence per basis, explaining what the interface may therefore claim. */
export const BASIS_NOTES: Readonly<Record<TargetBasis, string>> = {
  job_requirement:
    "This came from a requirement of the advert you saved, so it is the employer's own ask.",
  role_template: "This is reviewed preparation advice, not something an employer asked for.",
  project_template: "This is reviewed preparation advice, not something an employer asked for.",
  stack_template: "This is reviewed preparation advice, not something an employer asked for.",
  learner_added: "You added this target yourself; it is neither employer-stated nor a template's.",
};

/** What each coverage state means, in the contract's own terms. */
export const STATE_LABELS: Readonly<Record<GoalGapState, string>> = {
  evidenced: "Evidenced by accepted work",
  missing: "Missing",
  unknown: "Unknown",
  self_reported: "Self-reported claim, not validated",
};

/** One sentence per coverage state, so a row never relies on its label alone. */
export const STATE_NOTES: Readonly<Record<GoalGapState, string>> = {
  evidenced:
    "Accepted work covers this at the depth the target asks for. This is the only state that means " +
    "the goal's need is met.",
  missing:
    "The goal needs this and no accepted work covers it at the depth the target asks for. Narrow or " +
    "partial work leaves it here.",
  unknown:
    "Nothing establishes either way yet: no accepted work and no claim of yours. An omission is not " +
    "a confirmed gap.",
  self_reported:
    "You say you have this, and nothing has checked it. A claim is not evidence, so it is reported " +
    "on its own and never as coverage.",
};

/** One answer the goal editor holds; the page's only editable state. */
export type GoalDraft = {
  /** Closed goal kind, or null before the learner chooses one. */
  readonly type: GoalType | null;
  /** Short title, as typed. */
  readonly title: string;
  /** What reaching the goal looks like, as typed. */
  readonly outcome: string;
  /** Reviewed template a project or new-stack goal is built from, or null before one is chosen. */
  readonly templateSlug: string | null;
  /** The journey's saved job snapshot the goal derives its requirements from, or null. */
  readonly jobSnapshotRef: string | null;
};

/** The draft a page starts from when the journey has stated no goal yet. */
export const EMPTY_DRAFT: GoalDraft = {
  type: null,
  title: "",
  outcome: "",
  templateSlug: null,
  jobSnapshotRef: null,
};

/** One control of the goal editor, named the way the summaries link to it. */
export type GoalField = "type" | "title" | "outcome" | "template";

/** How each control is named in an error summary entry. */
export const GOAL_FIELD_LABELS: Readonly<Record<GoalField, string>> = {
  type: "Goal type",
  title: "Short title",
  outcome: "What reaching it looks like",
  template: "Reviewed template",
};

/** One message the editor shows for one control. */
export type GoalDraftError = {
  /** Control the message is about. */
  readonly field: GoalField;
  /** What the reader must answer, in this page's own words. */
  readonly message: string;
};

/**
 * Reads the draft the editor starts from for one stored goal.
 *
 * A goal's provenance is part of the document, so the editor opens with the template or the saved
 * advert the goal already names instead of asking for it again.
 * @param goal The journey's current goal version, or null when it has none.
 * @returns The draft the editor holds on mount.
 */
export function draftFromGoal(goal: Goal | null): GoalDraft {
  if (goal === null) {
    return EMPTY_DRAFT;
  }
  return {
    type: goal.type,
    title: goal.title,
    outcome: goal.outcome,
    templateSlug: goal.template_slug,
    jobSnapshotRef: goal.job_snapshot_ref,
  };
}

/**
 * Validates the three answers a goal states, and the template a template goal needs.
 *
 * The messages are this page's own text, mirroring the rail's goal step; the bounds are the goal
 * contract's own ceilings, so a value the server would refuse is refused before the request.
 * @param draft The answers currently on screen.
 * @param templates Reviewed templates the picker offers, so a template goal is never saved bare.
 * @returns One message per answer that is missing or out of bounds, in control order.
 */
export function validateDraft(
  draft: GoalDraft,
  templates: readonly GoalTemplate[],
): readonly GoalDraftError[] {
  const errors: GoalDraftError[] = [];
  if (draft.type === null) {
    errors.push({ field: "type", message: "Choose the kind of goal you are preparing for." });
  }
  const title = draft.title.trim();
  if (title === "") {
    errors.push({ field: "title", message: "Enter a short title for your goal." });
  } else if (title.length > GOAL_TITLE_MAX) {
    errors.push({
      field: "title",
      message: `Keep the title to ${String(GOAL_TITLE_MAX)} characters or fewer.`,
    });
  }
  const outcome = draft.outcome.trim();
  if (outcome === "") {
    errors.push({ field: "outcome", message: "Say what reaching this goal looks like." });
  } else if (outcome.length > GOAL_OUTCOME_MAX) {
    errors.push({
      field: "outcome",
      message: `Keep the outcome to ${String(GOAL_OUTCOME_MAX)} characters or fewer.`,
    });
  }
  // A project or new-stack goal has no advert, so its targets resolve only from a reviewed template;
  // saving one without a template would state a goal whose targets the server cannot derive.
  if (
    (draft.type === "project" || draft.type === "new_stack") &&
    !templates.some((template) => template.slug === draft.templateSlug && template.type === draft.type)
  ) {
    errors.push({
      field: "template",
      message: "Choose one of the reviewed templates for this kind of goal.",
    });
  }
  return errors;
}

/** One coverage state inside one basis group, with the rows the gap reported for it. */
export type GapStateGroup = {
  /** Closed coverage state these rows share. */
  readonly state: GoalGapState;
  /** What the state means, so the group is never only a heading. */
  readonly note: string;
  /** The rows, each naming one skill. */
  readonly items: readonly GoalGapItem[];
};

/** One basis group: the requirement provenance its rows share. */
export type GapBasisGroup = {
  /** Where the requirement behind these rows came from. */
  readonly basis: TargetBasis;
  /** What that basis allows the page to claim. */
  readonly label: string;
  /** What the basis means, in one sentence. */
  readonly note: string;
  /** The state groups present under this basis, in the contract's state order. */
  readonly states: readonly GapStateGroup[];
};

/**
 * Groups the gap's items by basis and then by state.
 *
 * The order is the contract's own: bases in `TARGET_BASES` order and states in `GOAL_GAP_STATES`
 * order, so two renders of the same document list the same rows in the same places. A basis or state
 * with no rows is omitted rather than rendered empty, and nothing is merged: a `self_reported` row
 * never stands in for an `evidenced` one.
 * @param gap The gap document the read returned, or null before one was read.
 * @returns The non-empty basis groups, each holding its non-empty state groups.
 */
export function groupGap(gap: GoalGap | null): readonly GapBasisGroup[] {
  if (gap === null) {
    return [];
  }
  return TARGET_BASES.flatMap((basis) => {
    const ofBasis = gap.items.filter((item) => item.basis === basis);
    if (ofBasis.length === 0) {
      return [];
    }
    const states = GOAL_GAP_STATES.flatMap((state) => {
      const items = ofBasis.filter((item) => item.state === state);
      return items.length === 0
        ? []
        : [{ state, note: STATE_NOTES[state], items } satisfies GapStateGroup];
    });
    return [{ basis, label: BASIS_LABELS[basis], note: BASIS_NOTES[basis], states }];
  });
}

/**
 * Reads the requirement a gap row's skill came from, when a goal target names one.
 *
 * The gap document carries the basis and the evidence but not the requirement identifier, so the
 * requirement is read from the goal's own target for that skill. A target whose `source_ref` is null
 * has no requirement behind it, and the page then says so instead of inventing one.
 * @param item One gap row.
 * @param targets The goal's targets, exactly as the goal route published them.
 * @returns The goal target that carries the requirement, or null when none does.
 */
export function requirementFor(
  item: GoalGapItem,
  targets: readonly GoalTarget[],
): GoalTarget | null {
  const target = targets.find((candidate) => candidate.skill_id === item.skill_id);
  return target !== undefined && target.source_ref !== null ? target : null;
}

/** The targets of one reviewed template, labelled as the page presents them. */
export type TemplateTargetView = {
  /** Canonical skill the template asks for. */
  readonly skillId: string;
  /** Essential, desirable or uncertain, as the template states it. */
  readonly priority: string;
  /** Depth the template asks for, as it states it. */
  readonly depth: string;
  /** Why the template asks for it, in the template's own words. */
  readonly rationale: string;
};

/**
 * Reads one template's targets into the shape the page lists.
 *
 * The values are copied, never re-derived: a template target has no basis of its own, because the
 * basis belongs to the goal that names the template, and the page states which case it is showing.
 * @param template The reviewed template, or null when none is selected.
 * @returns The template's targets, or an empty list when no template is selected.
 */
export function templateTargets(
  template: GoalTemplate | null,
): readonly TemplateTargetView[] {
  return (template?.targets ?? []).map((target: GoalTemplateTarget) => ({
    skillId: target.skill_id,
    priority: target.priority,
    depth: target.depth,
    rationale: target.rationale,
  }));
}

/**
 * Reports whether a goal's targets include any employer requirement.
 * @param goal The goal document, or null when the journey has none.
 * @returns True when at least one target carries the `job_requirement` basis.
 */
export function hasRequirementTargets(goal: Goal | null): boolean {
  return (goal?.targets ?? []).some((target) => target.basis === "job_requirement");
}

/**
 * Builds the anchor identifier one evidence row is addressed by.
 *
 * The identifier is minted from the evidence identifier itself, so two rows citing one record land
 * on the same entry, and the prefix keeps this page's anchors apart from any other region's.
 * @param prefix Page-level prefix, from the caller's `useId`.
 * @param evidenceId `evidence:<uuid7>` identifier a row cites.
 * @returns The fragment identifier of this page's entry for that record.
 */
export function evidenceAnchorId(prefix: string, evidenceId: string): string {
  return `${prefix}-evidence-${evidenceId.replace(/[^a-z0-9]+/giu, "-")}`;
}

/**
 * Counts the goals' target rows per basis, for the summary beside the target list.
 * @param targets The goal's targets, exactly as published.
 * @returns One entry per basis present, in the contract's basis order.
 */
export function targetBasisGroups(
  targets: readonly GoalTarget[],
): readonly { basis: TargetBasis; targets: readonly GoalTarget[] }[] {
  return TARGET_BASES.flatMap((basis) => {
    const ofBasis = targets.filter((target) => target.basis === basis);
    return ofBasis.length === 0 ? [] : [{ basis, targets: ofBasis }];
  });
}
