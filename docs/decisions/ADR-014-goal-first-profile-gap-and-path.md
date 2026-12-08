# ADR-014 — Goal-first skill profile, graph gap and learning path

- **Status:** proposed (requirements owner-directed 2026-12-06; design review at CP15 before M5
  dispatch)
- **Related:** ADR-004 (identity and versioning), ADR-008 (model-proposed, application-validated
  mapping), ADR-009 (deterministic planning, rubrics and evidence), ADR-012 (additive identity),
  IDD §3.2–§3.3, §5, §7.1; Engine Spec §3.1, §4.2, §9; PRD US-24–US-28
- **Scope:** the onboarding goal, the learner's skill profile, the goal gap, the learning path and
  the path progress check

## Context

The product currently enters through a **job advert**: a journey carries a job snapshot, the Job
Analyst extracts employer requirements, and the gap analysis and readiness report count those
requirements. The owner has asked for a goal-first entry instead: a learner states a goal — a role,
a project or a new stack — records skills, levels and experience, and sees the missing skills and a
learning path derived from the skill graph. Additional skills may be added or removed.

Two facts in the existing build decide the shape of this change.

1. **The graph exists as a contract but not as data.** `RelationV2` enforces typed endpoints,
   direction, basis and an acyclic prerequisite subgraph (B2, I1.14), and the scheduler already
   honours activity dependencies (I2.01). But the reviewed seed
   (`backend/roleward/engine/knowledge_seed.v1.json`) contains 45 entries and **no relation edges
   and no goal templates**. A path "starting from the skill graph" cannot be derived from the
   current seed; authoring and reviewing the edges and the goal templates is a blocking content
   task, not an implementation detail.
2. **Readiness is requirement-based, not goal-based.** `ReadinessReport` counts `Requirement`
   records in the journey's job snapshot. A project goal or a new-stack goal has no employer, so it
   has no requirements to count. Re-labelling template targets as requirements would fabricate
   employer provenance.

The evidence policy is also binding: `CandidateProfileVersion` deliberately records **no
proficiency** ("Nothing here records proficiency, and no field could"), and the PRD invariant says
activity completion never demonstrates competency. A learner-declared "level" must not become the
first exception.

## Decision

1. **Goal is a first-class, journey-owned target.** A goal has a closed type — `role`, `project` or
   `new_stack` — a short title and a target outcome. A `role` goal may reference a job snapshot and
   a reviewed profile; a `project` or `new_stack` goal does not require an advert at all. The one
   active journey per owner is unchanged.
2. **Every goal target carries a closed basis.** `job_requirement` (exact snapshot span),
   `role_template`, `project_template`, `stack_template` or `learner_added`. Only
   `job_requirement` is ever shown as an employer requirement. Template and learner targets are
   labelled inferred, exactly as an inferred requirement is today.
3. **The skill profile is owner-scoped, versioned and self-reported.** A `SkillProfileVersion`
   stores skills with a closed `SelfReportedLevel` (`never`, `basics`, `project_use`,
   `regular_use`), optional source-backed `Experience` references and the learner's corrections.
   A self-reported level sets the starting point and priority only: it never satisfies a
   prerequisite, never removes a path step and never appears as a projected skill state. It does
   not replace the source-backed `CandidateProfileVersion`: a role goal with a CV has both, and the
   gap labels a CV claim differently from a self-report.
4. **The gap is derived from the reviewed graph.** Goal targets plus their `HAS_PREREQUISITE`
   closure, minus accepted evidence **at the target's stated depth and scope**, produce missing,
   unknown, self-reported-unvalidated and evidenced skills. Narrow or partial evidence leaves the
   skill in the gap; a broad target is never satisfied by a narrow demonstration. The learner may
   add any canonical skill from the reviewed catalogue and remove any target; both actions are
   versioned and auditable. Removing a `job_requirement` target never deletes the requirement — the
   gap and readiness state that the employer requirement is now uncovered by the learner's choice.
5. **The path is deterministic and versioned.** It is a topological order over
   `HAS_PREREQUISITE` with step kinds `learn`, `practise`, `assess` and `validate`. A self-reported
   skill gets a `validate` step rather than a silent skip. The path is keyed by goal version, graph
   version, profile version and policy version; rebuilding at the same versions is identical. Plan
   activities link to path steps, so a schedule change does not rewrite the path and a path change
   does not delete evidence.
6. **The path stays a typed relation store, not a graph engine.** Traversal is ordinary
   deterministic code over persisted relations. I5-01's graph neighbourhood adapter and scoring
   remain the E1 retrieval experiment and are not a P0 dependency of this feature.
7. **Step progress is separate from skill state.** A step is `not_started`, `in_progress`, `done`,
   `skipped` or `blocked`. `done` is defined by the step kind: an activity completion for
   `learn`/`practise`, an accepted evaluation for `assess`, the targeted diagnostic or an
   unassisted assessment for `validate`, or an explicit unvalidated skip. No step state upgrades a skill; the skill projection is
   unchanged by this ADR.
8. **A path change is a preview, then an approval.** A changed goal, profile or availability yields
   added, removed and reordered steps, a time delta and the affected evidence and rubrics. Nothing
   is written until the learner approves; the original path, plan and evidence remain addressable.
9. **No invented canonical knowledge.** A goal whose target skill is not in the reviewed catalogue
   returns an explicit `not_covered` state with a review request. The model may propose targets
   (ADR-008) but only within the catalogue; it never mints a skill, a template or an edge.

## Consequences

- The blocker is content before code: the seed needs reviewed `HAS_PREREQUISITE` and
  `IS_SPECIALISATION_OF` edges for the 45 entries and a small set of reviewed goal templates across
  the three seeded domains. Until those exist, the goal gap can only be an empty or `not_covered`
  state, and shipping the screens first would demonstrate nothing.
- New additive records and operations are required (`SkillProfileVersion`, `Goal`, `GoalTarget`,
  `SkillPathVersion`, `ProgressCheck`; `save_skill_profile`, `set_goal`, `derive_goal_gap`,
  `edit_goal_targets`, `derive_learning_path`, `get_progress`, `preview_path_change`,
  `apply_path_change`). No existing v1 schema changes; the identifiers are composite or derived, so
  D-16's no-new-prefix rule still holds.
- The owner-scoped profile is a new deletion surface: account deletion removes it, and journey
  deletion deliberately does not, because the profile outlives one goal. That difference must be
  proved in the deletion tests rather than assumed.
- Readiness for a role goal with an advert keeps counting employer requirements. For a project or
  new-stack goal the gap report is the authoritative coverage view; a readiness-shaped report for
  goals without requirements is a separate, later contract decision.
- The export and progress views gain path data. The eight curriculum sections and the three
  appendices are unchanged.

## Alternatives rejected

- **Call the plan a learning path.** Rejected: the plan is a timed schedule, and its activity
  dependencies are proposal-local. It cannot answer "which skills are missing and in what order",
  and rescinding a plan would delete the path's meaning.
- **Skip self-reported skills.** Rejected: a self-report would silently become mastery, breaking the
  PRD's fundamental invariant and the IDD evidence policy.
- **Let the planner invent the graph.** Rejected: IDD §3.3 and ADR-008 require reviewed, acyclic,
  typed edges; an unreviewed model edge is exactly the destructive-merge risk the graph validator
  exists to prevent.
- **Store template targets as Requirements.** Rejected: it fabricates employer provenance and
  corrupts the readiness denominator.
- **Promote the E1 graph adapter to P0.** Rejected: a typed relation store answers these queries
  deterministically; the experiment must earn its place on measured evidence, not on a screenshot.

## Revisit trigger

Revisit if the goal templates need domains outside the three seeded families, if cross-goal profile
reuse requires a different scope, if the path cannot be expressed without a graph database, or if
the owner wants goals without a journey (multiple concurrent goals).
