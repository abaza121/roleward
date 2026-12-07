/**
 * The gap editor's own vocabulary: what one pending target edit is, and the sentences its controls
 * state in place.
 *
 * **The consequence of a removal is read from the target's `basis`.** Only `job_requirement` is an
 * employer's own ask (D-27), so only that basis can leave a requirement uncovered; a template target
 * is inferred preparation advice and a `learner_added` target is the learner's own wish. The control
 * therefore states one of five consequences, chosen by the basis the goal document published, rather
 * than one generic warning that would assert an employer requirement behind every target.
 *
 * **A target edit never touches evidence.** Adding or removing a target changes which skills the goal
 * asks for; it creates, changes and deletes no evidence record, and it removes no employer
 * requirement. The sentences below say both things, so a learner never reads a target edit as a
 * statement about the work they have already done.
 *
 * **Nothing here derives coverage.** The version number in these sentences comes from the goal
 * version the revision returned, and the requirement identifiers come from the target the learner
 * removed. No count of met needs, no percentage and no mastery claim is written here, because none is
 * in the documents this page reads.
 */
import type { Goal, GoalTarget, TargetBasis } from "../../api/goal";
import type { SkillCatalogEntry } from "../../api/skillProfile";

/** One target change the learner has chosen and the page has not yet committed. */
export type PendingEdit =
  | {
      /** The learner chose a canonical skill to add to the goal. */
      readonly kind: "add";
      /** The reviewed catalogue entry they chose, with the label the catalogue publishes. */
      readonly entry: SkillCatalogEntry;
    }
  | {
      /** The learner asked to remove one of the goal's own targets. */
      readonly kind: "remove";
      /** The target exactly as the goal version on screen published it, so its basis is known. */
      readonly target: GoalTarget;
    };

/**
 * How each non-employer basis is described when a removal is explained.
 *
 * The entries say what the target was, which is what makes "no employer requirement is left
 * uncovered" a claim the page can support rather than a guess.
 */
const BASIS_ORIGINS: Readonly<Record<Exclude<TargetBasis, "job_requirement">, string>> = {
  role_template: "reviewed preparation advice from a role template, not an employer requirement",
  project_template: "reviewed preparation advice from a project template, not an employer requirement",
  stack_template: "reviewed preparation advice from a stack template, not an employer requirement",
  learner_added: "your own addition from the reviewed catalogue, not an employer requirement",
};

/**
 * Writes the sentence one target's removal control states in place, before it is pressed.
 *
 * A `job_requirement` target names the requirement and its record version, because that is the record
 * that stays stored and uncovered; every other basis says what it is instead, so the page never
 * invents an employer requirement behind a template or learner-added target. Both cases state that no
 * evidence is deleted, which is the whole of what a target edit may claim.
 * @param target The goal target the control belongs to, exactly as the goal published it.
 * @returns One sentence describing what removing this target does and does not do.
 */
export function removalConsequence(target: GoalTarget): string {
  if (target.basis === "job_requirement") {
    const requirement =
      target.source_ref === null ? "the employer requirement behind it" : target.source_ref;
    const version =
      target.source_version === null ? "" : ` at version ${String(target.source_version)}`;
    return (
      `Removing this target leaves requirement ${requirement}${version} uncovered: the requirement ` +
      "record stays stored, this goal stops asking for the skill, and no evidence is deleted."
    );
  }
  return (
    `This target is ${BASIS_ORIGINS[target.basis]}, so removing it leaves no employer requirement ` +
    "uncovered and no evidence is deleted."
  );
}

/**
 * Writes the sentence the page states after one revision committed.
 *
 * The sentence is built from the version the route returned and from the target or skill the learner
 * changed, so it reports the document the server wrote rather than one this page predicted. A removal
 * of an employer target states that the requirement is still stored and is now uncovered by the goal;
 * it does not claim the gap still lists the skill, because the gap derives from the goal's targets and
 * the goal no longer has one.
 * @param edit The change that was committed.
 * @param goal The goal version the revision returned.
 * @returns One sentence stating what changed and what therefore survives.
 */
export function revisionStatement(edit: PendingEdit, goal: Goal): string {
  const version = String(goal.version);
  const count = String(goal.targets.length);
  const targets = goal.targets.length === 1 ? "target" : "targets";
  if (edit.kind === "add") {
    return (
      `Version ${version} asks for ${count} ${targets} and includes ${edit.entry.label} as your own ` +
      "addition, not an employer requirement. No evidence was added, changed or deleted."
    );
  }
  const removed = edit.target.skill_id;
  if (edit.target.basis === "job_requirement") {
    const requirement =
      edit.target.source_ref === null ? "the requirement behind it" : edit.target.source_ref;
    const recorded =
      edit.target.source_version === null
        ? ""
        : ` at version ${String(edit.target.source_version)}`;
    return (
      `Version ${version} no longer asks for ${removed}. No evidence was deleted: requirement ` +
      `${requirement}${recorded} is still stored, and it is now uncovered by this goal.`
    );
  }
  return (
    `Version ${version} no longer asks for ${removed}, and the goal now asks for ${count} ${targets}. ` +
    `No evidence was deleted: the removed target was ${BASIS_ORIGINS[edit.target.basis]}, so no ` +
    "employer requirement is left uncovered by it."
  );
}

/**
 * Names one pending edit for the region that holds it.
 * @param edit The change the learner has chosen and not yet committed.
 * @returns A short label naming the skill and what would happen to it.
 */
export function pendingLabel(edit: PendingEdit): string {
  return edit.kind === "add"
    ? `Add ${edit.entry.label} (${edit.entry.id})`
    : `Remove ${edit.target.skill_id}`;
}

/**
 * Reports whether a skill is already one of the goal's targets.
 *
 * A goal version carries each skill once, and a revision that repeated one would be refused, so the
 * page refuses it first and says why instead of sending a request it knows will fail.
 * @param goal The goal version on screen, whose targets the check reads.
 * @param skillId Canonical `skill:<slug>` identifier the learner chose.
 * @returns True when the goal already asks for that skill.
 */
export function isAlreadyTargeted(goal: Goal, skillId: string): boolean {
  return goal.targets.some((target) => target.skill_id === skillId);
}
