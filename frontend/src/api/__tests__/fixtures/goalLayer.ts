/**
 * Synthetic documents for the goal-layer seam tests.
 *
 * Every value here is invented for these tests and every identifier is a placeholder: skill and
 * concept identifiers are descriptive slugs, the evidence, requirement, activity and rubric
 * identifiers are synthetic, and no document describes a real person, employer, posting or project.
 *
 * Each builder produces a document that satisfies the same member proofs the module under test
 * performs, so a payload the seam would reject can never be used to prove that it accepts one. A
 * document the tests expect to be refused is built by overriding exactly the member under test,
 * which is why the builders take a partial of the published type rather than free-form input.
 */
import type {
  Goal,
  GoalTarget,
  GoalTemplate,
  GoalTemplateCatalog,
  GoalTemplateTarget,
} from "../../goal";
import type { PathChangePreview, PathStep, SkillPathVersion } from "../../path";
import type { ProgressCheck, StepProgress } from "../../progress";
import type {
  ProfileSkill,
  SkillCatalog,
  SkillCatalogEntry,
  SkillProfileVersion,
} from "../../skillProfile";

/** Synthetic journey identifier the journey-scoped fixtures address. */
export const JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d623";

/** Synthetic CSRF token the write tests present; an obvious placeholder, not a credential. */
export const CSRF_TOKEN = "csrf-synthetic-token";

/** Canonical skill identifier of the profile fixture. */
export const TYPED_SKILL_ID = "skill:typed-language-systems";

/** Canonical skill identifier of the second profile fixture. */
export const REVIEWED_SKILL_ID = "skill:code-review";

/** Canonical skill the goal fixture requires from an employer requirement. */
export const REQUIRED_SKILL_ID = "skill:incremental-delivery";

/** Canonical skill the goal fixture adds from the reviewed catalogue. */
export const ADDED_SKILL_ID = "skill:test-design";

/** Synthetic employer requirement identifier the job-requirement target cites. */
export const REQUIREMENT_ID = "requirement:0190f410-0000-7000-8000-abcdefabcdef";

/** Synthetic evidence identifier the path-change preview reports as out of scope. */
export const EVIDENCE_ID = "evidence:0190f411-0000-7000-8000-abcdefabcdef";

/** Synthetic rubric identifier the path-change preview reports as re-placed. */
export const RUBRIC_ID = "rubric:test-design-rubric";

/** Synthetic experience identifier the profile fixture cites as support for one level. */
export const EXPERIENCE_ID = "experience:0190f412-0000-7000-8000-abcdefabcdef";

/** A well-formed lowercase SHA-256 the path fixture publishes as its content hash. */
export const CONTENT_HASH = "b".repeat(64);

/**
 * Builds one self-reported profile skill.
 * @param overrides Members to replace in the default skill.
 * @returns The profile skill document.
 */
export function profileSkill(overrides: Partial<ProfileSkill> = {}): ProfileSkill {
  return {
    schema_version: 1,
    skill_id: TYPED_SKILL_ID,
    level: "project_use",
    experience_ids: [EXPERIENCE_ID],
    note: "Self-taught over one synthetic side project.",
    ...overrides,
  };
}

/**
 * Builds one immutable profile version.
 * @param overrides Members to replace in the default version.
 * @returns The profile version document.
 */
export function skillProfileVersion(
  overrides: Partial<SkillProfileVersion> = {},
): SkillProfileVersion {
  return {
    schema_version: 1,
    version: 2,
    skills: [profileSkill(), profileSkill({ skill_id: REVIEWED_SKILL_ID, level: "basics" })],
    corrections: ["Moved code review from regular use to basics."],
    updated_at: "2026-12-06T09:30:00Z",
    ...overrides,
  };
}

/**
 * Builds one reviewed catalogue entry.
 * @param overrides Members to replace in the default entry.
 * @returns The catalogue entry document.
 */
export function skillCatalogEntry(
  overrides: Partial<SkillCatalogEntry> = {},
): SkillCatalogEntry {
  return {
    schema_version: 1,
    id: TYPED_SKILL_ID,
    label: "Typed language systems",
    definition: "Using a type system to make invalid states unrepresentable.",
    domain: "software-engineering",
    applicability: null,
    status: "accepted",
    ...overrides,
  };
}

/**
 * Builds one reviewed catalogue version.
 * @param overrides Members to replace in the default catalogue.
 * @returns The catalogue document.
 */
export function skillCatalog(overrides: Partial<SkillCatalog> = {}): SkillCatalog {
  return {
    schema_version: 1,
    document_version: 4,
    entries: [skillCatalogEntry(), skillCatalogEntry({ id: ADDED_SKILL_ID, label: "Test design" })],
    ...overrides,
  };
}

/**
 * Builds one goal target, by default an employer requirement with its pinned version.
 * @param overrides Members to replace in the default target.
 * @returns The goal target document.
 */
export function goalTarget(overrides: Partial<GoalTarget> = {}): GoalTarget {
  return {
    schema_version: 1,
    skill_id: REQUIRED_SKILL_ID,
    basis: "job_requirement",
    priority: "essential",
    depth: "apply",
    learner_action: null,
    source_ref: REQUIREMENT_ID,
    source_version: 3,
    ...overrides,
  };
}

/**
 * Builds one immutable goal version for a role goal.
 * @param overrides Members to replace in the default goal.
 * @returns The goal document.
 */
export function goalDocument(overrides: Partial<Goal> = {}): Goal {
  return {
    schema_version: 1,
    type: "role",
    title: "Backend engineer",
    outcome: "Ship one service with tests and a reviewed design note.",
    job_snapshot_ref: null,
    template_slug: null,
    template_version: null,
    graph_version: "knowledge-graph-v1",
    version: 2,
    targets: [
      goalTarget(),
      goalTarget({
        skill_id: ADDED_SKILL_ID,
        basis: "learner_added",
        priority: "desirable",
        depth: "understand",
        learner_action: "Write the test plan for one synthetic service.",
        source_ref: null,
        source_version: null,
      }),
    ],
    ...overrides,
  };
}

/**
 * Builds one template target.
 * @param overrides Members to replace in the default template target.
 * @returns The template target document.
 */
export function goalTemplateTarget(
  overrides: Partial<GoalTemplateTarget> = {},
): GoalTemplateTarget {
  return {
    schema_version: 1,
    skill_id: REQUIRED_SKILL_ID,
    priority: "essential",
    depth: "apply",
    rationale: "A project of this shape cannot be delivered without it.",
    ...overrides,
  };
}

/**
 * Builds one reviewed goal template.
 * @param overrides Members to replace in the default template.
 * @returns The template document.
 */
export function goalTemplate(overrides: Partial<GoalTemplate> = {}): GoalTemplate {
  return {
    schema_version: 1,
    slug: "backend-service-project",
    type: "project",
    title: "Build one small service",
    summary: "Prepare for a project that needs a service, its tests and its release notes.",
    document_version: 2,
    targets: [goalTemplateTarget()],
    ...overrides,
  };
}

/**
 * Builds one reviewed template catalogue.
 * @param overrides Members to replace in the default catalogue.
 * @returns The template catalogue document.
 */
export function goalTemplateCatalog(
  overrides: Partial<GoalTemplateCatalog> = {},
): GoalTemplateCatalog {
  return {
    schema_version: 1,
    document_version: 2,
    templates: [goalTemplate()],
    ...overrides,
  };
}

/**
 * Builds one path step, by default the first step of the fixture path.
 * @param overrides Members to replace in the default step.
 * @returns The path step document.
 */
export function pathStep(overrides: Partial<PathStep> = {}): PathStep {
  return {
    schema_version: 1,
    step_key: `${TYPED_SKILL_ID}:validate`,
    skill_id: TYPED_SKILL_ID,
    kind: "validate",
    prerequisite_step_keys: [],
    objective_ids: [],
    activity_id: null,
    minutes: null,
    ...overrides,
  };
}

/**
 * Builds one immutable path version: a validate step, then the learn and assess steps it gates.
 * @param overrides Members to replace in the default path.
 * @returns The path version document.
 */
export function skillPathVersion(overrides: Partial<SkillPathVersion> = {}): SkillPathVersion {
  return {
    schema_version: 1,
    version: 3,
    goal_version: 2,
    graph_version: "knowledge-graph-v1",
    profile_version: 2,
    policy_version: "path-policy/v1",
    steps: [
      pathStep(),
      pathStep({
        step_key: `${REQUIRED_SKILL_ID}:learn`,
        skill_id: REQUIRED_SKILL_ID,
        kind: "learn",
        prerequisite_step_keys: [`${TYPED_SKILL_ID}:validate`],
      }),
      pathStep({
        step_key: `${REQUIRED_SKILL_ID}:assess`,
        skill_id: REQUIRED_SKILL_ID,
        kind: "assess",
        prerequisite_step_keys: [`${REQUIRED_SKILL_ID}:learn`],
      }),
    ],
    content_hash: CONTENT_HASH,
    ...overrides,
  };
}

/**
 * Builds one change preview, by default the diff a shorter availability would make.
 * @param overrides Members to replace in the default preview.
 * @returns The change preview document.
 */
export function pathChangePreview(
  overrides: Partial<PathChangePreview> = {},
): PathChangePreview {
  return {
    schema_version: 1,
    expected_path_version: 3,
    added: [`${ADDED_SKILL_ID}:learn`],
    removed: [`${REQUIRED_SKILL_ID}:practise`],
    reordered: [`${REQUIRED_SKILL_ID}:assess`],
    minutes_delta: -45,
    affected_evidence_ids: [EVIDENCE_ID],
    affected_rubric_ids: [RUBRIC_ID],
    ...overrides,
  };
}

/**
 * Builds one recorded step state.
 * @param overrides Members to replace in the default entry.
 * @returns The step progress document.
 */
export function stepProgress(overrides: Partial<StepProgress> = {}): StepProgress {
  return {
    schema_version: 1,
    step_key: `${TYPED_SKILL_ID}:validate`,
    state: "done",
    reason: "Targeted diagnostic passed unassisted.",
    ...overrides,
  };
}

/**
 * Builds one progress fold, by default naming the second step as the next one.
 * @param overrides Members to replace in the default fold.
 * @returns The progress check document.
 */
export function progressCheck(overrides: Partial<ProgressCheck> = {}): ProgressCheck {
  return {
    schema_version: 1,
    path_version: 3,
    goal_version: 2,
    watermark: 42,
    steps: [
      stepProgress(),
      stepProgress({
        step_key: `${REQUIRED_SKILL_ID}:learn`,
        state: "blocked",
        reason: "The plan that schedules this step is not approved yet.",
      }),
    ],
    next_step: `${REQUIRED_SKILL_ID}:learn`,
    reason: "Its prerequisite is met and no earlier step is actionable.",
    ...overrides,
  };
}
