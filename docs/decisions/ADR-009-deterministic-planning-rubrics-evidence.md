# ADR-009 — Deterministic planning, rubrics and evidence

- **Status:** accepted (owner approval, 2026-12-05; plan §6.2 D-11–D-13)
- **Related:** ADR-004 (identity and versioning), ADR-005 (gateway and prompts), ADR-008 (model
  proposes, application validates), plan §1.2, §7.3
- **Scope:** I2–I4 planning, teaching and evidence behaviour

## Context

Three parts of the milestone take a judgement that a language model is good at and turn it into state
that must be auditable: where study activities land in a schedule, what a rubric says before the
learner answers, and whether an attempt demonstrates anything. If any of those is model-owned, the
same inputs can produce a different authoritative record, a plan can silently overbook a learner's
week, a rubric can move after the answer is seen, and completion can be mistaken for mastery. The
I1 boundary already established the pattern — the model proposes, the application validates and
commits (ADR-008) — but planning, rubrics and projections are new surfaces with their own invariants
(PRD §5, Engine Spec §5.3, T11–T13, T19–T21).

## Decision

1. **The runtime owns the schedule (D-11).** The planner returns objectives and activity candidates
   with minutes, deliverables, prerequisites and rubric criteria. It never returns week or day
   assignments. The runtime topologically orders the candidates and greedily packs them into the
   learner's effective weekly minutes, deferring what does not fit and naming blocked dependants and
   uncovered essential objectives with reasons. `validate_schedule` remains the second gate, so a
   defect in the placement function cannot publish an invalid plan.
2. **The rubric is frozen before the attempt (D-12).** Criteria are proposed with the activity,
   validated (unique ids, observable evidence, at least one required criterion) and frozen when the
   lesson is materialised. An attempt pins lesson, pack, objective and rubric versions. The assessor
   maps a response to the frozen criteria only; it may not return an overall grade, a verdict about
   the person or a changed criterion. The runtime computes the aggregate and refuses a proposal that
   omits, duplicates or invents a criterion.
3. **Evidence is a deterministic projection (D-13).** Evidence is minted only from accepted
   evaluations or explicit exposure events. `demonstrated` requires every required objective at the
   stated scope with independent, unassisted evidence; assisted success is `practising`; documented
   or reading-only exposure is `familiar`; a material conflict is `needs_review`; absence is
   `unknown`. The projection is rebuilt at a watermark and never averaged. Completion, elapsed time
   and a model's opinion are not evidence.

## Consequences

- T11, T12, T13, T19, T20 and T21 become properties of pure functions and can be tested without a
  model call; the scripted planner is an input, not the authority.
- A plan that cannot fit the learner's minutes must say so (smaller coherent plan or explicit
  infeasibility) instead of overbooking.
- A learner can see the rubric before submitting, and no later refresh can change a prior judgement.
- The evidence projection needs a watermark and a rebuild path; a projection that cannot name the
  watermark it was built from is a defect.
- The model's surface area shrinks to proposals, which keeps the one-repair and redaction rules of
  ADR-005 sufficient.

## Alternatives rejected

- **Model-assigned weeks.** Rejected: unbounded overbooking, non-reproducible schedules and no way to
  prove T11–T13 from records.
- **Rubric authored at assessment time.** Rejected: it makes the rubric movable after the answer and
  silently rewards whatever the learner wrote.
- **Averaging evidence across attempts.** Rejected: an average hides an assisted success and can
  promote practice to demonstration, contradicting PRD §5.
- **Trusting a model-supplied overall grade.** Rejected: it is unauditable and makes the runtime's
  aggregate redundant.

## Amendment 2026-12-05 — supersession by a later independent result

The golden journey found that the fold treated an earlier judged `not_met` as a material contradiction
that froze the skill at `needs_review`, so a learner who failed, practised and then passed an
**independent, unassisted** attempt could never reach `demonstrated`. That reading was wrong: results at
different times are not conflicting evidence about the same moment.

The rule is now explicit. A later independent, unassisted evaluation that meets every required
criterion at the stated scope **supersedes** an earlier `not_met` for that objective. The earlier
attempt, its evaluation and its evidence stay at their original versions and remain readable; only their
effect on the current projection changes, and the retry is the support the projection names.

`needs_review` is reserved for genuine conflict: two judgements of the same attempt, results that claim
the same state at the same time, or a failure **after** the latest demonstration. An assisted retry
stays `practising`, a weaker later attempt changes neither state nor support, and a self-reported
contradiction still needs an explicit resolution.

Evidence: `ed4f194`, six tests across `tests/invariants/test_i4_evidence.py` and
`test_i4_disputes.py`.

## Revisit trigger

Revisit if a product requirement needs a schedule shape greedy packing cannot express (for example
hard learner-pinned weeks), if a rubric must change after freezing for a legitimate reason (that is a
new rubric version with recorded provenance, not an edit), or if a projection needs a source other
than accepted evaluations and exposure events.
