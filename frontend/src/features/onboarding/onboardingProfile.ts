/*
 * The one write the onboarding rail performs on the owner-scoped skill profile.
 *
 * It is pure and lives outside the step component so the body can be proved without a DOM, and so the
 * component module stays a Fast Refresh boundary.
 */
import type { ProfileSkill } from "../../api/skillProfile";
import type { DraftSkill } from "./onboardingDraft";

/**
 * Builds the profile body's skill rows from the step's draft selection.
 *
 * The experience references the learner typed are deliberately not sent: the profile contract holds
 * canonical `experience:<uuid7>` identifiers of saved experience records, and the rail runs before the
 * journey — and therefore before any experience record — exists. The references stay device-local,
 * and the review step shows them as what the learner said rather than as accepted evidence.
 * @param skills Selected skills with their self-reported levels.
 * @returns One profile skill per selection, with no experience claims.
 * @throws Error If a selection has no level, which means validation was skipped; that is a defect in
 * the rail rather than a learner error, so it fails loudly instead of inventing a level.
 */
export function profileSkillsOf(skills: readonly DraftSkill[]): readonly ProfileSkill[] {
  return skills.map((skill) => {
    if (skill.level === null) {
      throw new Error("the skill profile was built before every level was answered");
    }
    return {
      schema_version: 1,
      skill_id: skill.skillId,
      level: skill.level,
      experience_ids: [],
      note: null,
    };
  });
}
