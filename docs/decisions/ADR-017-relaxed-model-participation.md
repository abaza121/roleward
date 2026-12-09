# ADR-017 — Relaxed model participation under unchanged claim rules

- **Status:** proposed (owner direction, 2026-12-08; implementation lands on
  `milestone-relax-restrictions` after this record is reviewed)
- **Related:** ADR-008 (model-proposed mapping and gap classification), ADR-009 (deterministic
  planning, rubrics and evidence), ADR-014 (goal-first profile, gap and path), ADR-015 (onboarding
  rail and skill profile), PRD §5, IDD §5.1–§5.2, Engine Spec T04–T05/T19–T21
- **Scope:** what a language model may contribute to a gap classification, an evidence projection
  and a regenerated plan; not the runtime's authority over any of them

## Context

Roleward already lets a language model do the judging. The assessor is a model, it maps a
submission to frozen rubric criteria, and its accepted criterion-level judgement is what mints
evidence. The model does not decide *whether its own judgement counts*: the runtime computes the
aggregate, projects the skill state and refuses a proposal that omits, invents or duplicates a
criterion (ADR-009).

The rules that read as "no AI" are narrower than they look. Four of them are rules about *claims*,
and each closes a specific way of overstating what is known:

1. **Completion is not mastery.** Finishing an activity, spending time and a model's opinion are
   not evidence of competence.
2. **Assistance is not independence.** A hint, a worked solution or a self-report cannot be read as
   an unassisted demonstration.
3. **Silence is not absence.** A skill a CV never mentions is `unknown`, never a confirmed gap
   (IDD §5.1, T04).
4. **A rubric is not frozen after it is read.** Criteria are fixed before the attempt is visible, so
   a judgement cannot be rewritten around the answer actually submitted.

Those four stay, and this record does not weaken them. What they are being confused with is a
different set of costs the current rules impose, and those costs are real:

- an `unknown` goal-gap target costs the study chain the same as a proven gap, although a real CV
  most often says nothing at all about the skill and such a target is the case most likely to be
  already held;
- a self-report costs one skippable step, so the state that is *less* supported is cheaper to leave
  than the state that is merely *unresolved*;
- a model that suspects something — a plausible transfer, a likely omission — has no vocabulary in
  which to say so, so it either stays silent or overstates;
- assisted practice is a dead end: a learner who needed hints can never show that the objective was
  met, even where the criterion was genuinely met;
- a lesson already taught does not inform the next plan, so a regenerated plan re-teaches what an
  existing lesson already covered.

Relaxing those costs is compatible with the four claim rules, because none of the four is a rule
about what a model may notice. Each is a rule about what the repository may then assert.

## Decision

The four decisions below are recorded together because they share one boundary: the model may
contribute observations, verification requests and context, and the runtime keeps every state
change. Each decision is stated as what changes, what it preserves and what it refuses.

### 1. An `unknown` goal-gap target gains a `validate` step before the study chain

- **What changes.** A goal-gap target whose basis is `unknown` enters the path with a `validate`
  step ahead of the study chain. The step asks the learner to show the skill rather than to study
  it, and the target continues into study only if that check does not settle it.
- **What it preserves.** The step completes only on an unassisted, accepted pass. Until that pass
  exists the target is still `unknown`; a skipped, abandoned or failed validation leaves the original
  classification in place and falls through to study. Nothing is claimed without evidence, and
  `unknown` keeps meaning "nothing asserted" (IDD §5.1, T04).
- **What it refuses.** It refuses to treat the presence of a `validate` step as a claim: the step is
  an offer to produce evidence, not a finding, and it never yields `supported` on its own. It also
  refuses a lower bar than the study chain — the same frozen rubric and the same criterion
  requirements apply.

The asymmetry being removed is concrete: today an `unknown` target pays the full study cost while a
self-report pays one skippable step, even though `unknown` is both the most common state for a real
CV and the state most likely to be already held.

### 2. A `suspected` gap classification

- **What changes.** `GapClassification` gains a sixth member, `suspected`. It is reachable only from
  the `inferred_transfer` and `unknown` bases, and it classifies a requirement the model believes
  may be unmet without asserting that it is.
- **What it preserves.** The five existing classes keep their meaning and their basis matrix
  unchanged. `suspected` asserts nothing about coverage, so it is not evidence-backed, it cannot
  appear beside a documented or self-reported basis, and it cannot promote a skill state. The four
  existing classes and the basis/classification table remain the vocabulary of claims.
- **What it refuses.** It refuses to be read as a gap. `suspected` is a work queue — a request for
  verification, phrased in the product as something to check — and the target it names is verified
  or dismissed by an ordinary check, not by an inference. It also refuses to replace `unknown`:
  `unknown` stays available and stays the default when the model has nothing to go on.

### 3. An `assisted_validated` demonstration tier

- **What changes.** A hints-assisted attempt whose every required criterion was met becomes
  `assisted_validated`. It may support `demonstrated` at the scope the assessor stated, which the
  assisted tier never widens, labelled as assisted wherever that state is read.
- **What it preserves.** Independence remains the stronger claim: an unassisted pass still reaches
  the full scope, and an assisted result never widens the scope it was recorded at. The projection
  stays deterministic and stays rebuilt at a watermark (ADR-009); the runtime, not the model, decides
  which tier an accepted evaluation earns.
- **What it refuses.** It refuses two things outright. A record whose assistance level is a direct
  solution never reaches `demonstrated` at any scope, and a self-report never does. A hints-assisted
  record also cannot claim independence: the tier's name, its scope and its label carry the
  assistance, so "assisted" is never dropped downstream.

### 4. The planner prompt context gains the objectives already taught

- **What changes.** The planner's prompt context gains the objectives that existing lessons already
  covered, so a regenerated plan does not re-teach them. This is input to the proposal, not a
  schedule change.
- **What it preserves.** The runtime still owns the schedule (ADR-009): the model returns candidates
  and the runtime orders, packs and validates them. Nothing about the taught set is evidence, so the
  context cannot raise a skill state, cannot project a state and cannot substitute for an assessment.
- **What it refuses.** It refuses to let coverage become attainment. "Already taught" is not
  "already learned", so a covered objective is skipped as a repeat, never recorded as met, and the
  prompt context carries no skill state that the projection would otherwise have to mint.

## Consequences

- The engine gains a `validate` step kind, a sixth gap classification with its basis restriction, a
  fourth demonstration tier and a bounded planner context field. Each is a contract change with its
  own schema version, and each version event keeps the earlier document readable (ADR-008's
  precedent).
- The basis/classification table in `backend/roleward/engine/contracts/gap_analysis.py` adds
  `suspected` to its `inferred_transfer` and `unknown` entries and keeps every existing pairing, so the
  truthfulness gate stays the single place that decides which pairs are honest.
- The evidence projection keeps one rule set with one extra tier; `assisted_validated` is a tier of
  `demonstrated`, not a fifth skill state, which keeps IDD §5.2's state vocabulary intact.
- The planner context grows a field that is derived from existing lessons, so a stale or missing
  lesson set degrades to the current behaviour rather than to an invalid plan.
- A learner sees a cheaper path for an unresolved target and a verification request for a suspected
  one; the product copy has to make clear that neither is a claim, which is a UX obligation as well
  as a contract one.
- Prompts, output schemas and rubrics change, so they are versioned in-file with a change record
  (ADR-005), the fixtures gain synthetic coverage per decision, and every assertion is offline and
  deterministic.

## Alternatives rejected

- **A completed activity promoting a skill state.** Rejected: completion is not mastery, and it is
  the first of the four claim rules this record keeps. It would make time spent the measure.
- **Assisted success counted as independent demonstration.** Rejected: assistance is not
  independence. Decision 3 admits assisted success only as a labelled, narrower tier; the unlabelled
  reading stays refused.
- **A skill absent from a CV classified as a confirmed gap.** Rejected: silence is not absence
  (IDD §5.1, T04), and this is exactly what decision 2 replaces with a verification request.
- **A rubric generated or amended after the submitted answer is visible.** Rejected: it makes the
  rubric movable around the answer and silently rewards whatever was written. Decision 3 changes
  which tier a frozen-criterion result earns, not when the criteria exist.
- **Letting a model choose the basis its own proposal rests on.** Rejected: the basis is the claim's
  warrant, and a model that picks its own warrant can always pick a flattering one. The application
  keeps validating the basis against the pinned inputs, and a model-proposed basis is checked, never
  trusted (ADR-008).

## Status of the implementation

Decisions 1, 2, 3 and 4 are implemented end to end on `milestone-relax-restrictions`. Each paragraph
below states what the repository does now, checked against the code at the head of that branch, and
names the part of a decision that is deliberately not implemented where it belongs rather than
leaving a reader to infer it.

**Decision 1 is implemented on `milestone-relax-restrictions`.** `PATH_POLICY_VERSION` moves to
`path-policy/v2`, whose step table gives an `unknown` goal-gap target the leading `validate` step
before `learn`, `practise` and `assess`; `missing` keeps the study chain and `self_reported` keeps
its single `validate` step. The fold in `path_progress` completes that step only on an unassisted,
accepted pass or on an independent demonstration of the skill, so a skipped, abandoned or failed
validation leaves the target `unknown` and the study steps in place. A path stored under
`path-policy/v1` stays explainable as the table that version held.

**Decision 2 is implemented on `milestone-relax-restrictions`.** `GapClassification` gains
`suspected`, outside the evidence-backed set so `requires_candidate_evidence` stays False for it;
`GAP_BASIS_CLASSIFICATIONS` admits it from `inferred_transfer` and `unknown` only, so `documented`
and `self_reported` still cannot reach it; and `GAP_ANALYSIS_SCHEMA_VERSION` moves to 3, published in
`schema/v5/GapAnalysis.json`. The two documents that embed the five-member vocabulary,
`schema/v1/GapRecord.json` and `schema/v2/GapAnalysis.json`, are frozen at their published bytes
rather than re-rendered, and the version-1 record model refuses the sixth class so the frozen
document and the live code still agree. The vocabulary is reachable end to end: gap analyst prompt
`v2` enumerates all six classes, it is the version a live deployment loads and the version a run
records as its `prompt_version`, and the review view words a `suspected` class as a request for a
check rather than as a finding.

**Decision 3 is implemented on `milestone-relax-restrictions`.** The evidence record gains a closed
`DemonstrationTier` with `independent` and `assisted_validated`, defaulting to `independent`, and a
model validator refuses the assisted tier on any record whose assistance is not `hints`, whose
direction is not `supports`, or whose method is not already in `DEMONSTRATION_METHODS`. A direct
solution, a self-report, a CV export and a completion therefore cannot carry it;
`INDEPENDENT_ASSISTANCE_LEVELS` is unchanged, so an unlabelled hints record still cannot demonstrate.
`can_support_demonstration` is the only place that decides eligibility and `goal_gap._demonstrates`
reads it rather than restating an assistance rule, so the gap follows the same answer. The tier is
minted where every accepted evidence record is built: `_evidence_for_objective` asks
`demonstration_tier_for`, which returns `assisted_validated` only when the evaluation's own published
aggregate is `met`, the direction supports the claim, the attempt's assistance is `hints` and the
submitted method is one a rubric can judge, and `independent` in every other case. The aggregate is
the value the rubric fold already computed, so nothing is rescored. Acceptance changes no field: the
record keeps the scope the assessor stated, which the assisted tier never widens. The record's
published bytes change in `schema/v1/Evidence.json`, which is the recorded contract decision the
frozen v1 digest was revised for, and nothing scores a rubric, versions the policy or projects a
state differently. `openapi.json` and the generated client are byte-identical because no API document
carries the record. **What a decision does not implement:** no separate follow-up attempt is
scheduled after an assisted pass, so the stronger independent claim is available on request rather
than required; that scheduling belongs to the adaptive planner, not to this decision.

**Decision 4 is implemented on `milestone-relax-restrictions`.** Plan generation reads the journey's
materialised lessons through a journey-scoped lesson query (no new table or migration) and renders
the twenty most recent `taught_objectives` into the planner context, newest first, omitting the block
when the journey holds no lesson. Planner prompt `v5` gains that context field and one instruction
to propose a revision rather than a first pass, and it is the version the live task map selects. The
context is input to a proposal and nothing else: it is not evidence, it does not reach the evidence
fold and it cannot raise a skill state, and the runtime still orders, packs and validates the
schedule.

## Revisit trigger

Revisit if a decision here cannot be implemented without weakening one of the four claim rules; if
`assisted_validated` turns out to be read as independence anywhere in the product; if `suspected`
starts behaving as a gap rather than a work queue; if the `validate` step stops requiring an
unassisted pass; or if the planner's taught-objective context is used as evidence instead of as
context.
