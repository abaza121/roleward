/**
 * The contract-shaped fixture table behind the I5 browser journey.
 *
 * One stub answers the whole goal-layer surface the journey drives, so the run needs no backend, no
 * database, no provider and no port 8000: `page.route("**\/api/v1/**", …)` answers every request from
 * the documents below, and a request this table does not describe is recorded and failed rather than
 * answered with an empty body. Every document is built from the shape `src/api/*.ts` actually asks
 * for — the generated component schemas, the request bodies each seam sends and the guards each seam
 * proves before it returns — rather than from a remembered schema, so a fixture that drifts from the
 * contract fails the page's own validation instead of quietly rendering a blank row.
 *
 * **Identifiers, text and hashes are invented.** The three goals describe a practice project, a
 * documented review habit and a learning plan; the advert, the experience text, the sources and the
 * provider output are all synthetic, and no value here is a real advert, CV, person or model answer.
 * The content hashes are repeated digits and the passage identifiers name nothing.
 *
 * **One table, one state.** `createI5Server` builds the mutable state a test mutates — the goal
 * version, the path version, the pending stale refusal — and `dispatch` answers from it, so a test
 * that drives a write observes the read that follows it exactly as a server would answer.
 *
 * **Two goals are honest about their limit.** The role goal reaches a plan, a path and an approved
 * plan version. The project and new-stack goals answer their *goal* and *gap* pages with their
 * reviewed template's targets, and their *path* page with the explicit not-covered answer, because
 * the engine's planner cannot plan a project or new-stack goal yet (F-I5-ASSETS-01). Nothing here
 * invents a path for them, and no test in this suite claims the engine can plan one.
 *
 * **The notebook's notes read is answered from the start.** The `Your notes` panel reads
 * `GET /api/v1/journeys/{journey_id}/notes` when the notebook opens, so an empty listing is part of
 * this table rather than a request the console gate would have to excuse as an unstubbed 404.
 */
import type { Page, Route } from "@playwright/test";
import type { components } from "../../../src/api/generated";

/** Component schemas the generated document publishes, read as one alias. */
type Schemas = components["schemas"];

/** One JSON object parsed from a request body, before any member is trusted. */
type JsonObject = Record<string, unknown>;

/** Synthetic account the stub signs in; the reserved `.test` domain keeps the address invented. */
export const EMAIL = "goal.learner@example.test";

/** Synthetic passphrase the sign-in form is filled with. */
export const PASSWORD = "synthetic goal passphrase";

/** The session view the stubbed auth routes answer with. */
export const SESSION: Schemas["SessionResult"] = {
  schema_version: 1,
  owner_id: "owner:01a5b0c0-0000-7000-8000-0000000000aa",
  email: EMAIL,
  csrf_token: "csrf-synthetic-i5-token",
  expires_at: "2026-12-19T09:30:00Z",
};

/** The `/api/v1/meta` document, shaped as the route publishes it (no envelope). */
export const META: Schemas["MetaResponse"] = {
  schema_version: 1,
  build_id: "roleward/e2e",
  mode: "fixture",
  environment: "dev",
  feature_flags: {
    schema_version: 1,
    dev_fixtures: true,
    live_provider: false,
    streaming_chat: false,
  },
  contract: { schema_version: 1, contract_schema_version: 1, exported_models: [] },
  policies: {
    schema_version: 1,
    evidence_policy_version: "evidence-policy-v1",
    source_policy_version: "source-policy-v1",
  },
  prompts: { schema_version: 1, prompt_manifest_version: 1 },
};

/** The account's one journey, as the list route reports it. */
export const JOURNEY_ID = "journey:01a5b0c0-0000-7000-8000-000000000001";

/** Title of the journey, which is also the phrase the deletion confirmation asks for. */
export const JOURNEY_TITLE = "Fixture engineering practice";

/** The analysis run the role goal's advert analysis commits, which its status and result reads name. */
const JOB_RUN_ID = "run:01a5b0c0-1100-7000-8000-000000000001";

/** The journey summary the list route publishes. */
export const JOURNEY_SUMMARY: Schemas["JourneySummaryResult"] = {
  schema_version: 1,
  journey_id: JOURNEY_ID,
  title: JOURNEY_TITLE,
  status: "active",
  mode: "career_transition",
  target_date: null,
  hours_per_week: 6,
  capacity_minutes: [360, 360, 360, 360, 360, 360],
  updated_at: "2026-12-11T08:00:00Z",
  version: 1,
};

/** The same journey as the detail route publishes it. */
export const JOURNEY_DETAIL: Schemas["JourneyDetailResult"] = {
  schema_version: 1,
  journey_id: JOURNEY_ID,
  title: JOURNEY_TITLE,
  status: "active",
  hours_per_week: 6,
  final_week_capacity_minutes: null,
  constraints: {
    schema_version: 1,
    mode: "career_transition",
    starts_on: "2026-12-07",
    duration_weeks: 6,
    target_date: null,
    week_capacity_minutes: [360, 360, 360, 360, 360, 360],
    total_cap_minutes: null,
  },
  updated_at: "2026-12-11T08:00:00Z",
  version: 1,
};

/** The journey's saved advert snapshot, named by the role goal's provenance. */
export const JOB_SNAPSHOT_ID = "source:01a5b0c0-1000-7000-8000-000000000001";

/** The employer requirement the role goal's `job_requirement` target points at. */
export const REQUIREMENT_ID = "requirement:01a5b0c0-2000-7000-8000-000000000001";

/** Canonical skills the three goals and the path name, all invented. */
const SKILLS = {
  fixtures: "skill:deterministic-fixtures",
  review: "skill:test-evidence-review",
  templates: "skill:template-driven-goals",
  pipelines: "skill:fixture-pipelines",
  types: "skill:strict-typing",
  graph: "skill:prerequisite-graphs",
} as const;

/** One reviewed catalogue entry the onboarding rail and the gap editor offer. */
export type StubSkillEntry = Schemas["SkillCatalogEntry"];

/**
 * Builds one reviewed catalogue entry.
 * @param id Canonical identifier the catalogue publishes.
 * @param label Readable name the picker shows and searches.
 * @param definition Sentence the picker searches and shows beside the label.
 * @returns The catalogue entry, accepted for selection.
 */
function catalogEntry(id: string, label: string, definition: string): StubSkillEntry {
  return {
    schema_version: 1,
    id,
    label,
    definition,
    domain: "synthetic-engineering",
    applicability: "the practice project this journey targets",
    status: "accepted",
  };
}

/** The reviewed catalogue the rail's picker and the gap editor's combobox read. */
export const SKILL_CATALOG: Schemas["SkillCatalog"] = {
  schema_version: 1,
  document_version: 3,
  entries: [
    catalogEntry(SKILLS.fixtures, "Deterministic fixtures", "Building repeatable synthetic data for a check."),
    catalogEntry(SKILLS.review, "Test evidence review", "Reading stored evidence before publishing a result."),
    catalogEntry(SKILLS.templates, "Template-driven goals", "Aiming practice at a reviewed template's targets."),
    catalogEntry(SKILLS.pipelines, "Fixture pipelines", "Wiring a repeatable capture into a pipeline."),
    catalogEntry(SKILLS.types, "Strict typing", "Making a boundary prove its own document."),
    catalogEntry(SKILLS.graph, "Prerequisite graphs", "Ordering work from reviewed prerequisite edges."),
  ],
};

/** The profile version the rail's first save commits. */
export const PROFILE_VERSION: Schemas["SkillProfileVersion"] = {
  schema_version: 1,
  version: 1,
  skills: [
    { schema_version: 1, skill_id: SKILLS.fixtures, level: "project_use", experience_ids: [], note: null },
  ],
  corrections: [],
  updated_at: "2026-12-11T08:05:00Z",
};

/** One target of a reviewed template, as the goal editor's picker lists it. */
function templateTarget(
  skillId: string,
  priority: Schemas["RequirementPriority"],
  depth: string,
  rationale: string,
): Schemas["GoalTemplateTarget"] {
  return { schema_version: 1, skill_id: skillId, priority, depth, rationale };
}

/** The reviewed role template, offered while a role goal has no analysed advert. */
const ROLE_TEMPLATE: Schemas["GoalTemplate"] = {
  schema_version: 1,
  slug: "role-fixture-review",
  type: "role",
  title: "Reviewed role template: fixture review",
  summary: "Reviewed preparation advice for a role that reviews synthetic engineering evidence.",
  document_version: 2,
  targets: [
    templateTarget(SKILLS.review, "essential", "working depth", "The role reads stored evidence before publishing."),
    templateTarget(SKILLS.fixtures, "desirable", "working depth", "The role checks that a result is repeatable."),
  ],
};

/** The reviewed project template the project goal is built from. */
const PROJECT_TEMPLATE: Schemas["GoalTemplate"] = {
  schema_version: 1,
  slug: "project-fixture-harness",
  type: "project",
  title: "Reviewed project template: a fixture harness",
  summary: "A small harness that records one synthetic result and proves it can be repeated.",
  document_version: 4,
  targets: [
    templateTarget(SKILLS.pipelines, "essential", "working depth", "A harness needs one repeatable capture path."),
    templateTarget(SKILLS.types, "desirable", "working depth", "The harness boundary proves the document it accepts."),
  ],
};

/** The reviewed stack template the new-stack goal is built from. */
const STACK_TEMPLATE: Schemas["GoalTemplate"] = {
  schema_version: 1,
  slug: "stack-fixture-typing",
  type: "new_stack",
  title: "Reviewed stack template: strict typing",
  summary: "Learning one stack's strictness rules by applying them to a document full of unknowns.",
  document_version: 2,
  targets: [
    templateTarget(SKILLS.types, "essential", "working depth", "The stack's value is its boundary discipline."),
    templateTarget(SKILLS.graph, "uncertain", "overview", "Prerequisite ordering is the stack's harder half."),
  ],
};

/** The reviewed template catalogue the goal editor's picker reads. */
export const GOAL_TEMPLATES: Schemas["GoalTemplateCatalog"] = {
  schema_version: 1,
  document_version: 5,
  templates: [ROLE_TEMPLATE, PROJECT_TEMPLATE, STACK_TEMPLATE],
};

/** Goal type the server-side state holds; each test sets the one it drives. */
export type StubGoalType = Schemas["GoalType"];

/**
 * Builds one goal target.
 * @param overrides Members to replace in the default learner-added target.
 * @returns The goal target document.
 */
function goalTarget(overrides: Partial<Schemas["GoalTarget"]> & { skill_id: string }): Schemas["GoalTarget"] {
  return {
    schema_version: 1,
    basis: "learner_added",
    priority: "desirable",
    depth: "working depth",
    learner_action: null,
    source_ref: null,
    source_version: null,
    ...overrides,
  };
}

/** The role goal version the analysed advert produced: one employer requirement and one inferred row. */
export function roleGoal(version = 3): Schemas["Goal"] {
  return {
    schema_version: 1,
    type: "role",
    title: "Fixture review role",
    outcome: "Read stored evidence for one practice advert and publish a repeatable result.",
    job_snapshot_ref: JOB_SNAPSHOT_ID,
    template_slug: null,
    template_version: null,
    graph_version: "graph-v7",
    version,
    targets: [
      goalTarget({
        skill_id: SKILLS.fixtures,
        basis: "job_requirement",
        priority: "essential",
        depth: "working depth",
        source_ref: REQUIREMENT_ID,
        source_version: 2,
      }),
      goalTarget({
        skill_id: SKILLS.review,
        basis: "role_template",
        priority: "desirable",
        learner_action: "Review one stored passage before publishing the result.",
      }),
    ],
  };
}

/** The project goal version, built from the reviewed project template and pinned to its version. */
export function projectGoal(version = 2): Schemas["Goal"] {
  return {
    schema_version: 1,
    type: "project",
    title: "Fixture harness project",
    outcome: "Build one harness that records a synthetic result and can be run again.",
    job_snapshot_ref: null,
    template_slug: PROJECT_TEMPLATE.slug,
    template_version: PROJECT_TEMPLATE.document_version,
    graph_version: "graph-v7",
    version,
    targets: [
      goalTarget({
        skill_id: SKILLS.pipelines,
        basis: "project_template",
        priority: "essential",
        learner_action: "Wire one repeatable capture path.",
      }),
      goalTarget({
        skill_id: SKILLS.types,
        basis: "project_template",
        priority: "desirable",
        learner_action: null,
      }),
    ],
  };
}

/** The new-stack goal version, built from the reviewed stack template. */
export function newStackGoal(version = 2): Schemas["Goal"] {
  return {
    schema_version: 1,
    type: "new_stack",
    title: "Strict typing new stack",
    outcome: "Prove one document's members at a boundary instead of trusting the shape.",
    job_snapshot_ref: null,
    template_slug: STACK_TEMPLATE.slug,
    template_version: STACK_TEMPLATE.document_version,
    graph_version: "graph-v7",
    version,
    targets: [
      goalTarget({
        skill_id: SKILLS.types,
        basis: "stack_template",
        priority: "essential",
        learner_action: null,
      }),
      goalTarget({
        skill_id: SKILLS.graph,
        basis: "stack_template",
        priority: "uncertain",
        learner_action: null,
      }),
    ],
  };
}

/** Evidence identifier the demonstrated skill row cites. */
export const EVIDENCE_ID = "evidence:01a5b0c0-a000-7000-8000-000000000001";

/** One gap item, with its basis, its state and the reason the gap recorded. */
function gapItem(
  skillId: string,
  basis: Schemas["TargetBasis"],
  state: Schemas["GoalGapState"],
  reason: string,
  evidenceIds: readonly string[] = [],
): Schemas["GoalGapItem"] {
  return {
    schema_version: 1,
    skill_id: skillId,
    basis,
    state,
    evidence_ids: [...evidenceIds],
    objective_ids: [],
    reason,
  };
}

/**
 * Builds the gap the goal route's sibling read publishes for one goal version.
 *
 * The counts are derived from the items here rather than written twice, because the seam refuses a
 * document whose counts disagree with its own rows — a fixture that drifted would fail the page's
 * read instead of rendering.
 * @param goalVersion Goal version the gap is derived for.
 * @param items The rows the goal's targets produce.
 * @returns The gap document with counts that describe its own items.
 */
function gapOf(goalVersion: number, items: readonly Schemas["GoalGapItem"][]): Schemas["GoalGap"] {
  const counted = (state: Schemas["GoalGapState"]): number =>
    items.filter((item) => item.state === state).length;
  return {
    schema_version: 1,
    goal_version: goalVersion,
    graph_version: "graph-v7",
    profile_version: 1,
    policy_version: "evidence-policy-v1",
    watermark: 12,
    target_count: items.length,
    evidenced_count: counted("evidenced"),
    missing_count: counted("missing"),
    unknown_count: counted("unknown"),
    self_reported_count: counted("self_reported"),
    items: [...items],
  };
}

/**
 * Builds the role goal's gap: one evidenced employer requirement, one missing inferred target.
 * @param goalVersion Goal version the gap is derived for.
 * @returns The gap document.
 */
export function roleGap(goalVersion = 3): Schemas["GoalGap"] {
  return gapOf(goalVersion, [
    gapItem(
      SKILLS.fixtures,
      "job_requirement",
      "evidenced",
      "One accepted record covers this at the working depth the requirement asks for.",
      [EVIDENCE_ID],
    ),
    gapItem(
      SKILLS.review,
      "role_template",
      "missing",
      "The reviewed advice asks for a review habit, and no accepted work covers it yet.",
    ),
    gapItem(
      SKILLS.graph,
      "role_template",
      "unknown",
      "Nothing establishes either way: no accepted work and no claim of yours.",
    ),
    gapItem(
      SKILLS.pipelines,
      "learner_added",
      "self_reported",
      "You say you have this, and nothing has checked it. A claim is not evidence.",
    ),
  ]);
}

/**
 * Builds a template goal's gap: its two template targets, neither covered yet.
 * @param goalVersion Goal version the gap is derived for.
 * @param basis Basis the template targets carry.
 * @param items Rows the goal's own targets produce.
 * @returns The gap document.
 */
function templateGap(
  goalVersion: number,
  items: readonly Schemas["GoalGapItem"][],
): Schemas["GoalGap"] {
  return gapOf(goalVersion, items);
}

/** The project goal's gap: one missing template target and one unknown one. */
export function projectGap(goalVersion = 2): Schemas["GoalGap"] {
  return templateGap(goalVersion, [
    gapItem(SKILLS.pipelines, "project_template", "missing", "The template asks for one capture path; none is recorded."),
    gapItem(SKILLS.types, "project_template", "unknown", "No accepted work and no claim of yours establishes this either way."),
  ]);
}

/** The new-stack goal's gap: the same two states for the stack template's targets. */
export function newStackGap(goalVersion = 2): Schemas["GoalGap"] {
  return templateGap(goalVersion, [
    gapItem(SKILLS.types, "stack_template", "missing", "The template asks for a proven boundary; none is recorded."),
    gapItem(SKILLS.graph, "stack_template", "unknown", "Nothing establishes either way for this skill yet."),
  ]);
}

/** The explicit not-covered answer the goal read can publish instead of a goal document. */
export type NotCoveredAnswer = { state: "not_covered"; reason: string };

/**
 * The not-covered answer the two template goals' *path* read publishes.
 *
 * The reviewed content holds a plan for a role goal's requirements; it does not yet hold the
 * planning rules for a project or new-stack goal (F-I5-ASSETS-01), so the path route says so instead
 * of inventing steps. The page renders this as its own state, never as an error.
 */
export const NOT_COVERED_PATH: NotCoveredAnswer = {
  state: "not_covered",
  reason:
    "The reviewed content can plan a role goal's requirements, and the planning rules for a project " +
    "or new-stack goal are not reviewed yet, so no steps were derived for this goal.",
};

/** Path step keys the fixture path publishes, in its own deterministic order. */
export const STEP_KEYS = {
  learn: "step-learn-fixtures",
  practise: "step-practise-fixtures",
  assess: "step-assess-fixtures",
  validate: "step-validate-fixtures",
} as const;

/** Activity the progress report recommends and the notebook teaches. */
export const ACTIVITY_ID = "activity:01a5b0c0-4000-7000-8000-000000000001";

/** Objective the recommended activity serves. */
export const OBJECTIVE_ID = "objective:01a5b0c0-5000-7000-8000-000000000001";

/** Source pack the notebook's lesson is materialised from. */
export const PACK_ID = "pack:01a5b0c0-6000-7000-8000-000000000001";

/** Pack version the lesson and the session pin. */
export const PACK_VERSION = 1;

/** Lesson version the notebook materialises for the recommended activity. */
export const LESSON_VERSION = 2;

/** The study session the notebook starts. */
export const SESSION_ID = "session:01a5b0c0-7000-7000-8000-000000000001";

/** The frozen rubric the lesson's work is judged against. */
export const RUBRIC_ID = "rubric:fixture-review";

/** The rubric revision frozen before the learner wrote. */
export const RUBRIC_VERSION = "rubric:v3";

/** The attempt the submission commits. */
export const ATTEMPT_ID = "attempt:01a5b0c0-8000-7000-8000-000000000001";

/** The judgement the assessment commits. */
export const EVALUATION_ID = "evaluation:01a5b0c0-9000-7000-8000-000000000001";

/** The plan the journey's approved version belongs to. */
export const PLAN_ID = "plan:01a5b0c0-3000-7000-8000-000000000001";

/** The approved plan version the progress, path, notebook and export reads pin. */
export const PLAN_VERSION = 2;

/** Path version the path read publishes before a change is applied. */
export const PATH_VERSION = 1;

/** Path version an approved change commits. */
export const PATH_VERSION_APPLIED = 2;

/**
 * Builds one ordered path step.
 * @param stepKey Key the step is addressed by in the fold.
 * @param skillId Canonical skill the step teaches.
 * @param kind Kind of work the step asks for.
 * @param prerequisites Keys of the steps that come before it.
 * @param minutes Rough minute hint the contract publishes.
 * @returns The path step document.
 */
function pathStep(
  stepKey: string,
  skillId: string,
  kind: Schemas["StepKind"],
  prerequisites: readonly string[],
  minutes: number,
): Schemas["PathStep"] {
  return {
    schema_version: 1,
    step_key: stepKey,
    skill_id: skillId,
    kind,
    prerequisite_step_keys: [...prerequisites],
    objective_ids: [OBJECTIVE_ID],
    activity_id: kind === "validate" ? null : ACTIVITY_ID,
    minutes,
  };
}

/**
 * Builds one path version with its pinned versions and the content hash of its steps.
 * @param version Record version the path read publishes.
 * @returns The path version document.
 */
export function pathVersion(version = PATH_VERSION): Schemas["SkillPathVersion"] {
  return {
    schema_version: 1,
    version,
    goal_version: roleGoal().version,
    graph_version: "graph-v7",
    profile_version: 1,
    policy_version: "path-policy-v2",
    content_hash: version === PATH_VERSION ? "1".repeat(64) : "2".repeat(64),
    steps: [
      pathStep(STEP_KEYS.learn, SKILLS.fixtures, "learn", [], 40),
      pathStep(STEP_KEYS.practise, SKILLS.review, "practise", [STEP_KEYS.learn], 50),
      pathStep(STEP_KEYS.assess, SKILLS.review, "assess", [STEP_KEYS.practise], 60),
      pathStep(STEP_KEYS.validate, SKILLS.pipelines, "validate", [STEP_KEYS.assess], 30),
    ],
  };
}

/**
 * Builds the step fold and the US-14 report of one path version.
 *
 * The fold and the report are the two documents the page keeps apart: a step is `done` here while the
 * skill that step teaches is only `practising`, and a skill is `demonstrated` while the step that
 * teaches it is `in_progress`. That is the separation D-29 requires, and it is what the assessment
 * leg of the journey reads back.
 * @param pathVersionValue Path version the fold is recorded against.
 * @returns The two documents, unmerged.
 */
export function pathProgressBody(pathVersionValue = PATH_VERSION): Schemas["PathProgressResult"] {
  return {
    schema_version: 1,
    progress_check: {
      schema_version: 1,
      path_version: pathVersionValue,
      goal_version: roleGoal().version,
      watermark: 12,
      next_step: STEP_KEYS.practise,
      reason:
        "The practise step follows a completed learn step, and no accepted evidence covers the skill it practises yet.",
      steps: [
        {
          schema_version: 1,
          step_key: STEP_KEYS.learn,
          state: "done",
          reason: "The learn step's own reading was recorded.",
        },
        {
          schema_version: 1,
          step_key: STEP_KEYS.practise,
          state: "in_progress",
          reason: "Work on this step has begun and is not finished.",
        },
        { schema_version: 1, step_key: STEP_KEYS.assess, state: "not_started", reason: null },
        { schema_version: 1, step_key: STEP_KEYS.validate, state: "not_started", reason: null },
      ],
    },
    progress_report: {
      watermark: 12,
      plan_version: PLAN_VERSION,
      path_version: pathVersionValue,
      learned_minutes: 40,
      planned_minutes: 180,
      counts: {
        planned_activities: 4,
        completed_activities: 1,
        attempts: 1,
        accepted_evaluations: 1,
      },
      demonstrated: 1,
      needs_review: 0,
      not_assessed: 1,
      skills: [
        {
          skill_id: SKILLS.fixtures,
          state: "practising",
          evidence_ids: [],
          objective_ids: [OBJECTIVE_ID],
          watermark: 12,
        },
        {
          skill_id: SKILLS.review,
          state: "demonstrated",
          evidence_ids: [EVIDENCE_ID],
          objective_ids: [OBJECTIVE_ID],
          watermark: 12,
        },
        {
          skill_id: SKILLS.graph,
          state: "familiar",
          evidence_ids: [],
          objective_ids: [OBJECTIVE_ID],
          watermark: 12,
        },
        {
          skill_id: SKILLS.pipelines,
          state: "not_assessed",
          evidence_ids: [],
          objective_ids: [OBJECTIVE_ID],
          watermark: 12,
        },
      ],
    },
  };
}

/** The plan version summary the collection and version reads publish. */
export const PLAN_SUMMARY: Schemas["PlanVersionSummary"] = {
  schema_version: 1,
  plan_id: PLAN_ID,
  version: PLAN_VERSION,
  approval_state: "approved",
  week_count: 6,
  activity_count: 4,
  scheduled_minutes: 180,
  total_cap_minutes: null,
  week_capacity_minutes: [360, 360, 360, 360, 360, 360],
  input_versions: [
    { schema_version: 1, kind: "job", version: 1 },
    { schema_version: 1, kind: "profile", version: 1 },
  ],
  uncovered_objectives: [
    {
      schema_version: 1,
      objective_id: "objective:01a5b0c0-5100-7000-8000-000000000001",
      reason: "No reviewed activity covers this objective inside the declared weekly capacity.",
    },
  ],
};

/** The weekly-roadmap section's Markdown, which carries the plan's own capacity table. */
const WEEKLY_ROADMAP = [
  "## Weekly roadmap",
  "",
  "| Week | Focus | Minutes |",
  "| ---- | ----- | ------- |",
  "| 1 | Read the stored evidence | 40 |",
  "| 2 | Practise one review | 50 |",
  "| 3 | Answer the assessment | 60 |",
  "| 4 | Confirm the self-report | 30 |",
].join("\n");

/** The plan document's own Markdown, rendered through the page's sanitised pipeline. */
const PLAN_MARKDOWN = [
  "# Fixture engineering practice",
  "",
  "This plan is approved and the journey works through it.",
  "",
  WEEKLY_ROADMAP,
  "",
  "```text",
  "A long code line that must scroll inside its own box rather than widen the document at 375 px.",
  "```",
].join("\n");

/** The eight sections the plan document files, in the contract's own order. */
const PLAN_SECTIONS: readonly Schemas["PlanSection"][] = [
  "preparation_strategy",
  "weekly_roadmap",
  "portfolio_project",
  "certification_strategy",
  "essential_resources",
  "interview_preparation",
  "progress_tracking",
  "personalised_priorities",
];

/**
 * Builds the plan document filed under one version.
 * @returns The plan document with all eight sections and the weekly table among them.
 */
export function planDocument(): Schemas["PlanDocument"] {
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: PLAN_VERSION,
    content_hash: "3".repeat(64),
    markdown: PLAN_MARKDOWN,
    sections: PLAN_SECTIONS.map((section) => ({
      schema_version: 1,
      section,
      markdown: section === "weekly_roadmap" ? WEEKLY_ROADMAP : `## ${section}\n\nSynthetic section text.`,
      narrative: null,
    })),
    appendices: [
      { schema_version: 1, appendix: "book_companion", markdown: "## Appendix A\n\nSynthetic text." },
      { schema_version: 1, appendix: "master_prompt", markdown: "## Appendix B\n\nSynthetic text." },
      {
        schema_version: 1,
        appendix: "sources_and_assumptions",
        markdown: "## Appendix C\n\nSynthetic text.",
      },
    ],
  };
}

/** The plan's scheduled activities, each with the rubric the plan froze for it. */
export const PLAN_ACTIVITIES: Schemas["PlanActivitiesDocument"] = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  activities: [
    {
      schema_version: 1,
      activity_id: ACTIVITY_ID,
      week: 1,
      title: "Review one stored passage before publishing",
      activity_type: "exercise",
      objective_ids: [OBJECTIVE_ID],
      minutes: 50,
      deliverable: "One paragraph that names the passage it rests on.",
      depends_on: [],
      rationale: "It is the next schedulable activity for this objective.",
      rubric_id: RUBRIC_ID,
      rubric_version: RUBRIC_VERSION,
    },
    {
      schema_version: 1,
      activity_id: "activity:01a5b0c0-4100-7000-8000-000000000001",
      week: 1,
      title: "Read the reviewed evidence policy",
      activity_type: "reading",
      objective_ids: [OBJECTIVE_ID],
      minutes: 20,
      deliverable: "Nothing is handed in for it.",
      depends_on: [],
      rationale: "It prepares the exercise that follows it.",
      rubric_id: null,
      rubric_version: null,
    },
  ],
};

/** The recommendation the progress route publishes, pinned to the approved plan version. */
export const PROGRESS_REPORT: Schemas["NextActionReport"] = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  watermark: 12,
  next_action: {
    schema_version: 1,
    activity_id: ACTIVITY_ID,
    title: "Review one stored passage before publishing",
    minutes: 50,
    reason: "It is the next schedulable activity for this objective, and it is not completed.",
    objective_ids: [OBJECTIVE_ID],
    evidence_ids: [EVIDENCE_ID],
  },
};

/** The readiness report the progress page's coverage region reads. */
export const READINESS_REPORT: Schemas["ReadinessReport"] = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  policy_version: "readiness-policy-v1",
  watermark: 12,
  narration: null,
  next_action: PROGRESS_REPORT.next_action ?? null,
  items: [
    {
      schema_version: 1,
      requirement_id: REQUIREMENT_ID,
      priority: "essential",
      coverage: "adequate",
      evidence_ids: [EVIDENCE_ID],
      objective_ids: [OBJECTIVE_ID],
      needs_review: false,
      reason: "One accepted record covers this requirement at the depth it asks for.",
    },
  ],
};

/** The notebook document the notebook read publishes; it lists no private source. */
export const NOTEBOOK_DOCUMENT: Schemas["NotebookDocument"] = {
  schema_version: 1,
  version: 1,
  notebook: {
    schema_version: 1,
    journey_id: JOURNEY_ID,
    plan_id: PLAN_ID,
    plan_version: PLAN_VERSION,
    selected_snapshot_ids: [],
    excluded_snapshot_ids: [],
    active_packs: [],
    note_ids: [],
  },
  sources: [],
};

/** The frozen lesson the notebook materialises, with one validated citation. */
export const LESSON: Schemas["Lesson"] = {
  schema_version: 1,
  activity_id: ACTIVITY_ID,
  objective_id: OBJECTIVE_ID,
  objective_version: 1,
  version: LESSON_VERSION,
  pack: { schema_version: 1, pack_id: PACK_ID, version: PACK_VERSION },
  rubric_version: RUBRIC_VERSION,
  body:
    "## Reviewing stored evidence\n\nThe synthetic lesson explains how a record is kept and how a " +
    "passage is quoted from the stored index.",
  exercise:
    "Write one paragraph that states a synthetic outcome and names the passage it rests on.",
  citations: [],
};

/** The rubric the session starts on, with the two criteria the assessment judges against. */
export const RUBRIC: Schemas["Rubric"] = {
  schema_version: 1,
  id: RUBRIC_ID,
  version: RUBRIC_VERSION,
  activity_id: ACTIVITY_ID,
  criteria: [
    {
      schema_version: 1,
      id: "criterion:names-evidence",
      statement: "The paragraph names the passage its claim rests on.",
      observable_evidence: "The paragraph quotes or locates one stored passage.",
      required: true,
      critical: false,
    },
    {
      schema_version: 1,
      id: "criterion:states-limit",
      statement: "The paragraph states one limit of what the passage establishes.",
      observable_evidence: "The paragraph names a limit the passage itself establishes.",
      required: false,
      critical: false,
    },
  ],
};

/** The activity the session start publishes. */
export const ACTIVITY: Schemas["Activity"] = {
  schema_version: 1,
  id: ACTIVITY_ID,
  title: "Review one stored passage before publishing",
  activity_type: "exercise",
  deliverable: "One paragraph that names the passage it rests on.",
  depends_on: [],
  minutes: 50,
  objective_ids: [OBJECTIVE_ID],
  rationale: "It is the next schedulable activity for this objective.",
  resource_ids: [],
};

/** The pack preparation the notebook's prepare step commits. */
export const PACK_PREPARATION: Schemas["PackPreparationResult"] = {
  schema_version: 1,
  activity_id: ACTIVITY_ID,
  reused: false,
  researched: false,
  search_mode: "fixture",
  library_source_count: 1,
  research_run: null,
  pack: {
    schema_version: 1,
    id: PACK_ID,
    version: PACK_VERSION,
    activity_id: ACTIVITY_ID,
    objective_id: OBJECTIVE_ID,
    objective_version: 1,
    status: "ready",
    policy_version: "pack-policy-v1",
    reasons: [],
    unresolved_facets: [],
    user_exclusions: [],
    selected_snapshot_ids: [],
    research_run_ids: [],
    coverage: {
      schema_version: 1,
      facets: [],
      unresolved_questions: [],
      version_conflicts: [],
    },
    explanation: null,
  },
  sources: [],
};

/** The lesson materialisation the notebook's lesson step commits. */
export const LESSON_MATERIALISATION: Schemas["LessonMaterialisationResult"] = {
  schema_version: 1,
  lesson: LESSON,
  rubric_id: RUBRIC_ID,
  pack_status: "ready",
  limited_objective_ids: [],
  accepted_limited_pack: false,
  replayed: false,
  model_version: "scripted-fixture",
  prompt_version: "materialise-lesson/v2",
  usage: { schema_version: 1, unknown: true },
};

/** The session the start route opens, with no restored exchange. */
export const SESSION_START: Schemas["SessionStartResult"] = {
  schema_version: 1,
  activity: ACTIVITY,
  lesson: LESSON,
  latest_lesson_version: LESSON_VERSION,
  lesson_state: "current",
  rubric: RUBRIC,
  session: {
    schema_version: 1,
    id: SESSION_ID,
    activity_id: ACTIVITY_ID,
    lesson_version: LESSON_VERSION,
    pack: { schema_version: 1, pack_id: PACK_ID, version: PACK_VERSION },
    status: "active",
    last_turn: null,
    draft: null,
  },
  last_turn: null,
  resumed: false,
  resumption: "new",
  version: 1,
};

/** The response the learner writes in the assessment leg. */
export const ATTEMPT_RESPONSE =
  "The stored passage records the synthetic outcome, and it establishes only that one run of the " +
  "fixture succeeded.";

/** The stored attempt the submission commits, naming the material the lesson froze. */
export const ATTEMPT: Schemas["Attempt"] = {
  schema_version: 1,
  id: ATTEMPT_ID,
  activity_id: ACTIVITY_ID,
  session_id: SESSION_ID,
  attempt_number: 1,
  lesson_version: LESSON_VERSION,
  rubric_id: RUBRIC_ID,
  rubric_version: RUBRIC_VERSION,
  response: ATTEMPT_RESPONSE,
  assistance: "unassisted",
  submitted_at: "2026-12-11T09:10:00Z",
};

/** The submission receipt the attempt route commits. */
export const ATTEMPT_RESULT: Schemas["AttemptSubmissionResult"] = {
  schema_version: 1,
  attempt: ATTEMPT,
  method: "written_explanation",
  assistance: "none",
  replayed: false,
  run_id: "run:01a5b0c0-c100-7000-8000-000000000001",
};

/** The judgement the assessment route commits, one result per rubric criterion. */
export const EVALUATION: Schemas["Evaluation"] = {
  schema_version: 1,
  id: EVALUATION_ID,
  attempt_id: ATTEMPT_ID,
  activity_id: ACTIVITY_ID,
  rubric_id: RUBRIC_ID,
  rubric_version: RUBRIC_VERSION,
  aggregate: "met",
  feedback: "One judged attempt against the frozen rubric; it is not a grade or a competency claim.",
  evaluated_at: "2026-12-11T09:11:00Z",
  observation_ids: [],
  provenance: {
    schema_version: 1,
    run_id: "run:01a5b0c0-c200-7000-8000-000000000001",
    model: "scripted-fixture",
    prompt_version: "assess-attempt/v3",
  },
  criterion_results: [
    {
      schema_version: 1,
      criterion_id: "criterion:names-evidence",
      outcome: "met",
      rationale: "The paragraph names the stored passage its claim rests on.",
      response_excerpt: { schema_version: 1, start: 0, end: 24, excerpt: "The stored passage records the" },
    },
    {
      schema_version: 1,
      criterion_id: "criterion:states-limit",
      outcome: "partially_met",
      rationale: "A limit is stated, and the rationale says what it leaves open.",
      response_excerpt: { schema_version: 1, start: 56, end: 78, excerpt: "only that one run of the " },
    },
  ],
};

/** The assessment result the judgement route commits. */
export const ASSESSMENT_RESULT: Schemas["AttemptAssessmentResult"] = {
  schema_version: 1,
  evaluation: EVALUATION,
  run_id: "run:01a5b0c0-c200-7000-8000-000000000001",
};

/** The feedback read of the stored attempt, with its judgement and no filed review. */
export const ATTEMPT_FEEDBACK: Schemas["AttemptFeedback"] = {
  schema_version: 1,
  attempt: ATTEMPT,
  method: "written_explanation",
  assistance: "none",
  evaluation: EVALUATION,
  reviews: [],
};

/** The path-change preview the preview route publishes: one step fewer, 60 minutes fewer. */
export const PATH_CHANGE_PREVIEW: Schemas["PathChangePreview"] = {
  schema_version: 1,
  expected_path_version: PATH_VERSION,
  added: [],
  removed: [STEP_KEYS.validate],
  reordered: [],
  minutes_delta: -30,
  affected_evidence_ids: [EVIDENCE_ID],
  affected_rubric_ids: [RUBRIC_ID],
};

/** The Markdown the export render files and the download serves. */
export const EXPORT_MARKDOWN = [
  "# Journey export",
  "",
  "## 1. Preparation strategy",
  "Synthetic export text for one approved plan version.",
  "",
  "## 2. Weekly roadmap",
  WEEKLY_ROADMAP,
  "",
  "## 3. Main portfolio project",
  "Synthetic portfolio text.",
].join("\n");

/** The filename the download route serves the note under. */
export const EXPORT_FILENAME = `journey-export-plan-v${String(PLAN_VERSION)}.md`;

/**
 * Builds the export document one render files.
 * @returns The export document with its eight sections, its manifest and its one warning.
 */
export function exportDocument(): Schemas["JourneyExport"] {
  return {
    schema_version: 1,
    plan_id: PLAN_ID,
    plan_version: PLAN_VERSION,
    content_hash: "4".repeat(64),
    markdown: EXPORT_MARKDOWN,
    sections: PLAN_SECTIONS.map((section) => ({
      schema_version: 1,
      section,
      markdown: `## ${section}\n\nSynthetic export text.`,
      narrative: null,
    })),
    appendices: [
      {
        schema_version: 1,
        appendix: "book_companion",
        markdown: "## Appendix A: book companion\n\nSynthetic companion text.",
      },
      {
        schema_version: 1,
        appendix: "master_prompt",
        markdown: "## Appendix B: master prompt\n\nSynthetic prompt text.",
      },
      {
        schema_version: 1,
        appendix: "sources_and_assumptions",
        markdown: "## Appendix C: sources and assumptions\n\nSynthetic assumption text.",
      },
    ],
    source_manifest: [
      {
        schema_version: 1,
        snapshot_id: JOB_SNAPSHOT_ID,
        version: 1,
        title: "Pasted job advert (synthetic)",
        publisher: null,
        locator: `paste:${JOB_SNAPSHOT_ID}`,
        fetched_at: "2026-12-11T08:02:00Z",
        access_state: "available",
        reuse_policy: "metadata_only",
        review: "accepted",
        pack_ids: [PACK_ID],
        objective_ids: [OBJECTIVE_ID],
        unresolved_facets: [],
      },
    ],
    warnings: [
      {
        schema_version: 1,
        code: "SECTION_OMITTED",
        message: "One curriculum section carried no reviewed content for this version.",
      },
    ],
    master_prompt: {
      schema_version: 1,
      text: "A standalone anonymised prompt for this synthetic journey.",
      objective_ids: [OBJECTIVE_ID],
      source_snapshot_ids: [JOB_SNAPSHOT_ID],
    },
  };
}

/** The render result the export route commits. */
export const EXPORT_RESULT: Schemas["ExportRenderResult"] = {
  schema_version: 1,
  run_id: "run:01a5b0c0-c300-7000-8000-000000000001",
  replayed: false,
  export: exportDocument(),
};

/** The deletion receipt the journey deletion route returns. */
export const DELETION_RECEIPT: Schemas["DeletionReceipt"] = {
  schema_version: 1,
  target: "journey",
  journey_id: JOURNEY_ID,
  deleted_at: "2026-12-11T09:20:00Z",
  receipt_hash: "5".repeat(64),
  counts: [
    { schema_version: 1, table: "journeys", rows: 1 },
    { schema_version: 1, table: "goals", rows: 1 },
    { schema_version: 1, table: "skill_paths", rows: 1 },
    { schema_version: 1, table: "plans", rows: 1 },
  ],
};

/** Every request path this table answers, with the journey segment filled in. */
export const I5_PATHS = {
  meta: "/api/v1/meta",
  session: "/api/v1/auth/session",
  login: "/api/v1/auth/login",
  logout: "/api/v1/auth/logout",
  skills: "/api/v1/skills",
  skillProfile: "/api/v1/skill-profile",
  goalTemplates: "/api/v1/goal-templates",
  journeys: "/api/v1/journeys",
  journey: `/api/v1/journeys/${JOURNEY_ID}`,
  inputs: `/api/v1/journeys/${JOURNEY_ID}/inputs`,
  goal: `/api/v1/journeys/${JOURNEY_ID}/goal`,
  goalTargets: `/api/v1/journeys/${JOURNEY_ID}/goal-targets`,
  goalGap: `/api/v1/journeys/${JOURNEY_ID}/goal-gap`,
  path: `/api/v1/journeys/${JOURNEY_ID}/path`,
  pathPreview: `/api/v1/journeys/${JOURNEY_ID}/path/preview-change`,
  pathApply: `/api/v1/journeys/${JOURNEY_ID}/path/apply-change`,
  pathProgress: `/api/v1/journeys/${JOURNEY_ID}/path/progress`,
  plans: `/api/v1/journeys/${JOURNEY_ID}/plans`,
  plan: `/api/v1/journeys/${JOURNEY_ID}/plans/${String(PLAN_VERSION)}`,
  planActivities: `/api/v1/journeys/${JOURNEY_ID}/plans/${String(PLAN_VERSION)}/activities`,
  planApprove: `/api/v1/journeys/${JOURNEY_ID}/plans/${String(PLAN_VERSION)}/approve`,
  progress: `/api/v1/journeys/${JOURNEY_ID}/progress`,
  readiness: `/api/v1/journeys/${JOURNEY_ID}/readiness`,
  notebook: `/api/v1/journeys/${JOURNEY_ID}/notebook`,
  notes: `/api/v1/journeys/${JOURNEY_ID}/notes`,
  export: `/api/v1/journeys/${JOURNEY_ID}/export`,
  attempts: `/api/v1/journeys/${JOURNEY_ID}/attempts`,
  attemptAssessment: `/api/v1/journeys/${JOURNEY_ID}/attempts/${ATTEMPT_ID}/assessment`,
  attemptFeedback: `/api/v1/journeys/${JOURNEY_ID}/attempts/${ATTEMPT_ID}/feedback`,
} as const;

/**
 * The additive analysis-operation collection, which the build this table models predates.
 *
 * The client probes this route once when the goal page mounts and starts a durable job through it;
 * a build that predates the additive routes answers both with the contract's own scoped `404`, which
 * is exactly what makes the client fall back to the legacy synchronous analysis path.
 */
const OPERATIONS_PATH = `/api/v1/journeys/${JOURNEY_ID}/analysis-operations`;

/** One request the page sent, with the status the table answered it with. */
export type RecordedRequest = {
  /** Upper-case HTTP method. */
  readonly method: string;
  /** Decoded path below the API origin. */
  readonly path: string;
  /** Status the table answered with. */
  readonly status: number;
  /** Parsed JSON body, or undefined for a request that carried none. */
  readonly body: JsonObject | undefined;
};

/** The mutable state one test drives; every write updates it so the next read answers it. */
export type I5Server = {
  /** Whether the session route answers with a session or with the documented 401. */
  signedIn: boolean;
  /** Goal type the journey holds, which decides the goal, gap and path documents. */
  goalType: StubGoalType;
  /** Current goal version. */
  goalVersion: number;
  /** Whether the journey holds a goal at all. */
  hasGoal: boolean;
  /** Whether the journey holds a saved skill profile. */
  hasProfile: boolean;
  /** Current path version. */
  pathVersion: number;
  /** Whether the path read answers the explicit not-covered document. */
  pathNotCovered: boolean;
  /** Whether the journey still exists. */
  journeyExists: boolean;
  /** True when the next goal-targets revision must be refused as stale, once. */
  staleTargetsOnce: boolean;
  /** True when the next plan approval must be refused as stale, once. */
  staleApprovalOnce: boolean;
  /** Every request the table answered, in order, with its status. */
  answered: RecordedRequest[];
  /** Requests no branch described; asserted empty after every test. */
  unexpected: string[];
  /** Goal writes in order, so a test can assert on the body that left the browser. */
  goalWrites: RecordedRequest[];
  /** Goal-targets revisions in order. */
  targetRevisions: RecordedRequest[];
  /** Path preview and apply requests in order. */
  pathChanges: RecordedRequest[];
  /** Attempt submissions and their assessments in order. */
  assessmentCalls: RecordedRequest[];
  /** Export renders and downloads in order. */
  exportCalls: RecordedRequest[];
  /** Deletion requests in order. */
  deletionCalls: RecordedRequest[];
  /** Plan approvals in order. */
  approvals: RecordedRequest[];
};

/** Options one test passes when it builds its server. */
export type I5ServerOptions = {
  /** Whether the visitor starts signed in; the journey legs start signed in. */
  readonly signedIn?: boolean;
  /** Goal type the journey holds. */
  readonly goalType?: StubGoalType;
  /** Whether the journey holds a goal yet. */
  readonly hasGoal?: boolean;
  /**
   * Whether the path read answers the explicit not-covered document.
   *
   * A project or new-stack journey defaults to it, because the engine's planner cannot plan either
   * of those goal kinds yet (F-I5-ASSETS-01), and the fixture must not pretend otherwise.
   */
  readonly pathNotCovered?: boolean;
  /** Whether the journey exists at all, which the onboarding leg creates. */
  readonly journeyExists?: boolean;
  /** Whether the journey holds a saved skill profile. */
  readonly hasProfile?: boolean;
};

/**
 * Builds the state one test starts from.
 * @param options The state a test needs; every member defaults to a signed-in role journey.
 * @returns The mutable server state.
 */
export function createI5Server(options: I5ServerOptions = {}): I5Server {
  const goalType = options.goalType ?? "role";
  return {
    signedIn: options.signedIn ?? true,
    goalType,
    goalVersion: goalType === "role" ? 3 : 2,
    hasGoal: options.hasGoal ?? true,
    hasProfile: options.hasProfile ?? true,
    pathVersion: PATH_VERSION,
    pathNotCovered: options.pathNotCovered ?? goalType !== "role",    journeyExists: options.journeyExists ?? true,
    staleTargetsOnce: false,
    staleApprovalOnce: false,
    answered: [],
    unexpected: [],
    goalWrites: [],
    targetRevisions: [],
    pathChanges: [],
    assessmentCalls: [],
    exportCalls: [],
    deletionCalls: [],
    approvals: [],
  };
}

/**
 * Wraps a payload in the success envelope every operation route answers with.
 * @param result Payload the route documents.
 * @returns The enveloped document.
 */
function envelope(result: unknown): unknown {
  return { schema_version: 1, status: "complete", result };
}

/**
 * Builds the failure envelope one documented refusal is answered with.
 * @param code Closed error code the route publishes.
 * @param message Safe message the route publishes.
 * @param details Allowlisted structured facts, empty when the refusal carries none.
 * @param retryable Whether another attempt may succeed.
 * @returns The failure envelope document.
 */
function failure(
  code: Schemas["ErrorCode"],
  message: string,
  details: Schemas["OperationFailure"]["details"] = {},
  retryable = false,
): unknown {
  return {
    schema_version: 1,
    status: "failed",
    result: { schema_version: 1, code, message, details, retryable },
  };
}

/**
 * Reports whether a value is a non-null JSON object.
 * @param value Parsed request body, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reads one string member of a parsed request body, refusing anything else.
 * @param body Parsed request body.
 * @param key Member name the table reads.
 * @returns The string member.
 */
function stringOf(body: JsonObject, key: string): string {
  const value = body[key];
  if (typeof value !== "string") {
    throw new Error(`the request body member ${key} was not a string`);
  }
  return value;
}

/**
 * Reads the goal document the state currently holds, or null when it holds none.
 * @param server The mutable state.
 * @returns The current goal version for the journey's type.
 */
function currentGoal(server: I5Server): Schemas["Goal"] | null {
  if (!server.hasGoal) {
    return null;
  }
  switch (server.goalType) {
    case "role":
      return roleGoal(server.goalVersion);
    case "project":
      return projectGoal(server.goalVersion);
    case "new_stack":
      return newStackGoal(server.goalVersion);
  }
}

/**
 * Reads the gap document the state currently holds.
 * @param server The mutable state.
 * @returns The gap for the current goal version.
 */
function currentGap(server: I5Server): Schemas["GoalGap"] {
  switch (server.goalType) {
    case "role":
      return roleGap(server.goalVersion);
    case "project":
      return projectGap(server.goalVersion);
    case "new_stack":
      return newStackGap(server.goalVersion);
  }
}

/**
 * Builds the goal a commit writes from the body the page sent.
 *
 * Only the members the contract allows are copied: a role goal keeps its saved snapshot, a template
 * goal keeps the pair it pinned, and every target the earlier version held is carried forward.
 * @param server The mutable state.
 * @param body Parsed write body.
 * @param version Version the commit assigns.
 * @returns The committed goal document.
 */
function goalFromWrite(server: I5Server, body: JsonObject, version: number): Schemas["Goal"] {
  const previous = currentGoal(server)?.targets ?? [];
  const type = stringOf(body, "type");
  const base = {
    schema_version: 1 as const,
    title: stringOf(body, "title"),
    outcome: stringOf(body, "outcome"),
    graph_version: "graph-v7",
    version,
    targets: previous,
  };
  if (type === "role") {
    const snapshot = body["job_snapshot_ref"];
    return {
      ...base,
      type: "role",
      job_snapshot_ref: typeof snapshot === "string" ? snapshot : null,
      template_slug: null,
      template_version: null,
    };
  }
  const slug = stringOf(body, "template_slug");
  const templateVersion = body["template_version"];
  if (typeof templateVersion !== "number") {
    throw new Error("the template write carried no template version");
  }
  const template = GOAL_TEMPLATES.templates.find((entry) => entry.slug === slug);
  if (template === undefined) {
    throw new Error(`the write named a template the catalogue does not hold: ${slug}`);
  }
  return {
    ...base,
    type: template.type,
    job_snapshot_ref: null,
    template_slug: slug,
    template_version: templateVersion,
    targets:
      template.type === "project" ? projectGoal(version).targets : newStackGoal(version).targets,
  };
}

/**
 * Builds the goal a target revision commits from the body the page sent.
 *
 * An addition is a learner-added target: the reviewed entry is the one the page read, and the
 * priority and depth are the page's own choice of a reviewed value rather than an employer's. A
 * removal drops the target and leaves every other target in place.
 * @param server The mutable state.
 * @param body Parsed revision body.
 * @returns The committed goal document.
 */
function goalFromRevision(server: I5Server, body: JsonObject): Schemas["Goal"] {
  const current = currentGoal(server);
  if (current === null) {
    throw new Error("the revision arrived before a goal existed");
  }
  const add = Array.isArray(body["add"]) ? body["add"] : [];
  const remove = Array.isArray(body["remove"]) ? body["remove"] : [];
  const additions: Schemas["GoalTarget"][] = add.map((entry: unknown) => {
    if (!isRecord(entry)) {
      throw new Error("one revision addition was not an object");
    }
    return goalTarget({ skill_id: stringOf(entry, "skill_id"), basis: "learner_added" });
  });
  const removed = new Set(
    remove.flatMap((entry: unknown) => (typeof entry === "string" ? [entry] : [])),
  );
  const kept = current.targets.filter((target) => !removed.has(target.skill_id));
  return {
    ...current,
    version: server.goalVersion,
    targets: [...kept, ...additions],
  };
}

/**
 * Builds the path version an approved change commits.
 * @param server The mutable state.
 * @returns The new path version, one step shorter.
 */
function appliedPath(server: I5Server): Schemas["SkillPathVersion"] {
  const base = pathVersion(server.pathVersion);
  return { ...base, content_hash: "2".repeat(64) };
}

/** What one stubbed request is answered with. */
type Reply = {
  /** HTTP status the route answers with. */
  readonly status?: number;
  /** JSON body of the answer. */
  readonly json?: unknown;
  /** Raw body, used by the export download. */
  readonly body?: string;
  /** Response headers, used by the export download. */
  readonly headers?: Record<string, string>;
};

/**
 * Answers one intercepted request and records it.
 *
 * The status is recorded beside the method and path, which is what lets a suite fail on a 4xx or 5xx
 * the flow did not deliberately provoke instead of reading past it.
 * @param route The intercepted request.
 * @param server The mutable state.
 * @param method Upper-case HTTP method.
 * @param path Decoded request path.
 * @param reply The answer to fulfil with.
 */
async function answer(
  route: Route,
  server: I5Server,
  method: string,
  path: string,
  reply: Reply,
): Promise<void> {
  const status = reply.status ?? 200;
  server.answered.push({ method, path, status, body: jsonBodyOf(route) });
  await route.fulfill({
    status,
    ...(reply.json === undefined ? {} : { json: reply.json }),
    ...(reply.body === undefined ? {} : { body: reply.body }),
    ...(reply.headers === undefined ? {} : { headers: reply.headers }),
  });
}

/**
 * Parses one JSON request body, or reports that there was none.
 * @param route The intercepted request.
 * @returns The parsed body, or undefined for a request that carried none.
 */
function jsonBodyOf(route: Route): JsonObject | undefined {
  const text = route.request().postData();
  if (text === null || text.trim() === "") {
    return undefined;
  }
  try {
    const parsed: unknown = JSON.parse(text);
    return isRecord(parsed) ? parsed : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Reads the decoded path of one stubbed request.
 * @param route The intercepted request.
 * @returns The decoded pathname, for example `/api/v1/journeys/journey:.../goal`.
 */
function pathOf(route: Route): string {
  return decodeURIComponent(new URL(route.request().url()).pathname);
}

/**
 * Answers one intercepted request from the table.
 *
 * Every route the goal layer calls has a branch here; a request no branch describes is recorded in
 * `unexpected` and answered `501`, so a new read cannot quietly pass as an empty document.
 * @param route The intercepted request.
 * @param server The mutable state.
 */
export async function dispatch(route: Route, server: I5Server): Promise<void> {
  const method = route.request().method();
  const path = pathOf(route);

  if (method === "GET" && path === I5_PATHS.meta) {
    await answer(route, server, method, path, { json: META });
    return;
  }
  if (path === I5_PATHS.session) {
    await answer(
      route,
      server,
      method,
      path,
      server.signedIn
        ? { json: envelope(SESSION) }
        : {
            status: 401,
            json: failure("UNAUTHENTICATED", "Authentication is required."),
          },
    );
    return;
  }
  if (method === "POST" && path === I5_PATHS.login) {
    server.signedIn = true;
    await answer(route, server, method, path, { json: envelope(SESSION) });
    return;
  }
  if (method === "POST" && path === I5_PATHS.logout) {
    server.signedIn = false;
    await answer(route, server, method, path, {
      json: envelope({ schema_version: 1, logged_out: true }),
    });
    return;
  }
  if (method === "GET" && path === I5_PATHS.skills) {
    await answer(route, server, method, path, { json: envelope(SKILL_CATALOG) });
    return;
  }
  if (path === I5_PATHS.skillProfile) {
    if (method === "GET") {
      await answer(
        route,
        server,
        method,
        path,
        server.hasProfile
          ? { json: envelope(PROFILE_VERSION) }
          : { status: 404, json: failure("NOT_FOUND", "No skill profile is saved yet.") },
      );
      return;
    }
    if (method === "PUT") {
      server.hasProfile = true;
      await answer(route, server, method, path, { json: envelope(PROFILE_VERSION) });
      return;
    }
  }
  if (method === "GET" && path === I5_PATHS.goalTemplates) {
    await answer(route, server, method, path, { json: envelope(GOAL_TEMPLATES) });
    return;
  }
  if (path === I5_PATHS.journeys) {
    if (method === "GET") {
      await answer(route, server, method, path, {
        json: envelope({
          schema_version: 1,
          journeys: server.journeyExists ? [JOURNEY_SUMMARY] : [],
        }),
      });
      return;
    }
    if (method === "POST") {
      const body = jsonBodyOf(route);
      const title = body === undefined ? null : body["title"];
      const created: Schemas["JourneyDetailResult"] = {
        ...JOURNEY_DETAIL,
        title: typeof title === "string" ? title : JOURNEY_TITLE,
      };
      server.journeyExists = true;
      await answer(route, server, method, path, { status: 201, json: envelope(created) });
      return;
    }
  }
  if (path === I5_PATHS.journey) {
    if (method === "GET") {
      await answer(
        route,
        server,
        method,
        path,
        server.journeyExists
          ? { json: envelope(JOURNEY_DETAIL) }
          : { status: 404, json: failure("NOT_FOUND", "No journey with that identifier is visible.") },
      );
      return;
    }
    if (method === "DELETE") {
      server.deletionCalls.push({
        method,
        path,
        status: 200,
        body: jsonBodyOf(route),
      });
      server.journeyExists = false;
      await answer(route, server, method, path, { json: envelope(DELETION_RECEIPT) });
      return;
    }
  }
  if (method === "GET" && path === I5_PATHS.inputs) {
    await answer(route, server, method, path, {
      json: envelope({ schema_version: 1, inputs: [] }),
    });
    return;
  }
  if (method === "POST" && path === I5_PATHS.inputs) {
    // The role goal's own provenance controls save the advert and the experience text through the
    // journey's input route, so both saves are answered with the committed snapshot they name.
    const body = jsonBodyOf(route);
    const kind = body === undefined ? "job_text" : String(body["kind"] ?? "job_text");
    const title = body === undefined ? "Pasted job advert" : String(body["title"] ?? "Pasted input");
    await answer(route, server, method, path, {
      status: 201,
      json: envelope({
        schema_version: 1,
        source_id: JOB_SNAPSHOT_ID,
        version: 1,
        kind,
        title,
        locator: `paste:${JOB_SNAPSHOT_ID}`,
        applicability: "the job this journey targets",
        content_hash: "6".repeat(64),
        byte_count: 48,
        created_at: "2026-12-11T08:02:00Z",
        replayed: false,
      }),
    });
    return;
  }
  if (method === "POST" && path === `/api/v1/journeys/${JOURNEY_ID}/analyses`) {
    await answer(route, server, method, path, {
      status: 201,
      json: {
        schema_version: 1,
        status: "complete",
        operation: "analyse_job",
        run_id: JOB_RUN_ID,
        result: {
          schema_version: 1,
          replayed: false,
          source_id: JOB_SNAPSHOT_ID,
          source_version: 1,
          job_run_id: null,
          candidate_run_id: null,
        },
      },
    });
    return;
  }
  if (method === "GET" && path === `/api/v1/journeys/${JOURNEY_ID}/analyses/${JOB_RUN_ID}/status`) {
    await answer(route, server, method, path, {
      json: envelope({
        schema_version: 1,
        run_id: JOB_RUN_ID,
        operation: "analyse_job",
        status: "complete",
        inputs: [{ schema_version: 1, source_id: JOB_SNAPSHOT_ID, version: 1 }],
        checkpoints: 3,
        stage: "result_ready",
        resumable: false,
        result_available: true,
        started_at: "2026-12-11T08:03:00Z",
        finished_at: "2026-12-11T08:03:01Z",
      }),
    });
    return;
  }
  if (
    method === "GET" &&
    path === `/api/v1/journeys/${JOURNEY_ID}/analyses/${JOB_RUN_ID}/requirements`
  ) {
    await answer(route, server, method, path, {
      json: envelope({
        schema_version: 1,
        analysis_run_id: JOB_RUN_ID,
        source_id: JOB_SNAPSHOT_ID,
        source_version: 1,
        content_hash: "6".repeat(64),
        policy_version: "analysis-policy-v2",
        prompt_version: "analyse-job/v2",
        model: "scripted-fixture",
        output_schema_name: "analyse-job",
        output_schema_version: 2,
        repairs: 0,
        usage: { schema_version: 1, unknown: true },
        unknowns: [],
        replayed: false,
        duration_ms: 12,
        requirements: [
          {
            schema_version: 1,
            logical_key: "synthetic-requirement-1",
            text: "Build deterministic fixtures for every browser check.",
            priority: "essential",
            basis: "explicit",
            basis_note: null,
            uncertainty: null,
            spans: [],
          },
        ],
      }),
    });
    return;
  }
  if (path === I5_PATHS.goal) {
    if (method === "GET") {
      const goal = currentGoal(server);
      await answer(
        route,
        server,
        method,
        path,
        goal === null
          ? { status: 404, json: failure("NOT_FOUND", "This journey holds no goal yet.") }
          : { json: envelope(goal) },
      );
      return;
    }
    if (method === "POST") {
      const body = jsonBodyOf(route);
      if (body === undefined) {
        throw new Error("the goal write carried no body");
      }
      server.goalWrites.push({ method, path, status: 200, body });
      server.goalVersion += 1;
      const committed = goalFromWrite(server, body, server.goalVersion);
      server.goalType = committed.type;
      server.hasGoal = true;
      await answer(route, server, method, path, { json: envelope(committed) });
      return;
    }
  }
  if (method === "PUT" && path === I5_PATHS.goalTargets) {
    const body = jsonBodyOf(route);
    if (body === undefined) {
      throw new Error("the target revision carried no body");
    }
    server.targetRevisions.push({ method, path, status: 200, body });
    const asserted = typeof body["expected_version"] === "number" ? body["expected_version"] : 0;
    if (server.staleTargetsOnce) {
      // The store moved on between the page's read and this revision, which is the state the editor
      // must explain without writing anything.
      server.staleTargetsOnce = false;
      server.goalVersion = asserted + 1;
      await answer(route, server, method, path, {
        status: 409,
        json: failure(
          "STALE_VERSION",
          "The goal moved on from the version this revision was stated against.",
          { expected_version: asserted, actual_version: server.goalVersion },
        ),
      });
      return;
    }
    server.goalVersion = asserted + 1;
    await answer(route, server, method, path, {
      json: envelope(goalFromRevision(server, body)),
    });
    return;
  }
  if (method === "GET" && path === I5_PATHS.goalGap) {
    await answer(route, server, method, path, { json: envelope(currentGap(server)) });
    return;
  }
  if (method === "GET" && path === I5_PATHS.path) {
    await answer(
      route,
      server,
      method,
      path,
      server.pathNotCovered
        ? { json: envelope(NOT_COVERED_PATH) }
        : { json: envelope(pathVersion(server.pathVersion)) },
    );
    return;
  }
  if (method === "POST" && path === I5_PATHS.pathPreview) {
    const body = jsonBodyOf(route);
    server.pathChanges.push({ method, path, status: 200, body });
    await answer(route, server, method, path, {
      json: envelope({ ...PATH_CHANGE_PREVIEW, expected_path_version: server.pathVersion }),
    });
    return;
  }
  if (method === "POST" && path === I5_PATHS.pathApply) {
    const body = jsonBodyOf(route);
    server.pathChanges.push({ method, path, status: 200, body });
    server.pathVersion = PATH_VERSION_APPLIED;
    await answer(route, server, method, path, { json: envelope(appliedPath(server)) });
    return;
  }
  if (method === "GET" && path === I5_PATHS.pathProgress) {
    await answer(route, server, method, path, {
      json: envelope(pathProgressBody(server.pathVersion)),
    });
    return;
  }
  if (method === "GET" && path === I5_PATHS.plans) {
    await answer(route, server, method, path, {
      json: envelope({ schema_version: 1, plans: [PLAN_SUMMARY] }),
    });
    return;
  }
  if (method === "GET" && path === I5_PATHS.plan) {
    await answer(route, server, method, path, {
      json: envelope({ schema_version: 1, plan: PLAN_SUMMARY, document: planDocument() }),
    });
    return;
  }
  if (method === "GET" && path === I5_PATHS.planActivities) {
    await answer(route, server, method, path, { json: envelope(PLAN_ACTIVITIES) });
    return;
  }
  if (method === "POST" && path === I5_PATHS.planApprove) {
    const body = jsonBodyOf(route);
    server.approvals.push({ method, path, status: 200, body });
    await answer(route, server, method, path, {
      json: envelope({
        schema_version: 1,
        run_id: "run:01a5b0c0-c400-7000-8000-000000000001",
        plan_id: PLAN_ID,
        plan_version: PLAN_VERSION,
        previous_version: PLAN_VERSION,
        acknowledge_uncovered: true,
        replayed: false,
      }),
    });
    return;
  }
  if (method === "GET" && path === I5_PATHS.progress) {
    await answer(route, server, method, path, { json: envelope(PROGRESS_REPORT) });
    return;
  }
  if (method === "GET" && path === I5_PATHS.readiness) {
    await answer(route, server, method, path, { json: envelope(READINESS_REPORT) });
    return;
  }
  if (method === "GET" && path === I5_PATHS.notebook) {
    await answer(route, server, method, path, { json: envelope(NOTEBOOK_DOCUMENT) });
    return;
  }
  if (method === "GET" && path === I5_PATHS.notes) {
    // The `Your notes` panel reads the journey's notes when the notebook opens; an empty listing is
    // the honest answer for a journey that has written none, and it keeps the console gate honest.
    await answer(route, server, method, path, {
      json: envelope({ schema_version: 1, document_version: 1, notes: [] }),
    });
    return;
  }
  if (path.endsWith("/prepare") && method === "POST") {
    await answer(route, server, method, path, { json: envelope(PACK_PREPARATION) });
    return;
  }
  if (path.endsWith("/lessons") && method === "POST") {
    await answer(route, server, method, path, { json: envelope(LESSON_MATERIALISATION) });
    return;
  }
  if (method === "POST" && path === I5_PATHS.attempts) {
    server.assessmentCalls.push({ method, path, status: 201, body: jsonBodyOf(route) });
    await answer(route, server, method, path, { status: 201, json: envelope(ATTEMPT_RESULT) });
    return;
  }
  if (method === "POST" && path === I5_PATHS.attemptAssessment) {
    server.assessmentCalls.push({ method, path, status: 200, body: jsonBodyOf(route) });
    await answer(route, server, method, path, { json: envelope(ASSESSMENT_RESULT) });
    return;
  }
  if (method === "GET" && path === I5_PATHS.attemptFeedback) {
    await answer(route, server, method, path, { json: envelope(ATTEMPT_FEEDBACK) });
    return;
  }
  if (method === "POST" && path === I5_PATHS.export) {
    server.exportCalls.push({ method, path, status: 201, body: jsonBodyOf(route) });
    await answer(route, server, method, path, { status: 201, json: envelope(EXPORT_RESULT) });
    return;
  }
  if (method === "GET" && path === I5_PATHS.export) {
    server.exportCalls.push({ method, path, status: 200, body: undefined });
    await answer(route, server, method, path, {
      body: EXPORT_MARKDOWN,
      headers: {
        "Content-Type": "text/markdown; charset=utf-8",
        "Content-Disposition": `attachment; filename="${EXPORT_FILENAME}"`,
      },
    });
    return;
  }
  if (path === `/api/v1/journeys/${JOURNEY_ID}/sessions` && method === "POST") {
    await answer(route, server, method, path, { json: envelope(SESSION_START) });
    return;
  }

  if (path === OPERATIONS_PATH || path.startsWith(`${OPERATIONS_PATH}/`)) {
    // The additive analysis-operation routes are not part of the build these stubs model, so every
    // one of them answers the contract's scoped `404` for a record that is not there. That absence is
    // what makes the client's one-probe fallback run; it is a described answer, not an unexpected
    // request, and the console gate still fails on any answer the flow did not provoke.
    await answer(route, server, method, path, {
      status: 404,
      json: failure("NOT_FOUND", "The requested record is not available."),
    });
    return;
  }

  server.unexpected.push(`${method} ${path}`);
  await answer(route, server, method, path, {
    status: 501,
    json: failure("INTERNAL", "This fixture table does not answer that request."),
  });
}

/**
 * Installs the fixture table on one page.
 *
 * Every request under `/api/v1` is answered from the table, so the Vite proxy never reaches port
 * 8000 and no API process is started for this suite.
 * @param page The browser page under test.
 * @param server The mutable state the test drives.
 */
export async function installI5Routes(page: Page, server: I5Server): Promise<void> {
  await page.route("**/api/v1/**", (route) => dispatch(route, server));
}
