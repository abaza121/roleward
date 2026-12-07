# Live analysis repair execution ledger

Owner-supplied plan: [`live-analysis-repair-plan.md`](live-analysis-repair-plan.md). This ledger maps
its five steps to cards worked **alongside** the learning-revamp run on the same branch, with the
same merge discipline. It does not replace the plan.

| Card | Plan step | Lane | Status |
| --- | --- | --- | --- |
| LAR-01 | 1 + 2 — corrected v3 analyst prompts with an offline regression | A `oystercatcher` | merged `9666823` → `737268c`; pin v3, v2 results readable, 156 + 101 tests |
| LAR-02 | 3 — classified repair diagnostics | D `comber` | merged `8cfee4b` → `bea18c7`; 74 + 659 tests, six closed categories, v2 examples classify as `span_bounds`, sensitive marker absent |
| LAR-03 | 4 — diagnosable, recoverable failed attempts | TBD | deferred: A05 retry + A06 recovery + B04 stage UI cover recovery; the failure-checkpoint and build-revision record waits for rollout identification |
| LAR-04 | 5 — full-flow verification and live smoke | TBD | deferred: needs the active build identified and an owner-approved live smoke |

## Evidence

- **LAR-01** (`9666823`, merged `737268c`): `analyse-job/v3` and `analyse-candidate/v3` ship
  worked examples whose spans quote a short synthetic source exactly (Unicode bullets, line breaks,
  a longer advert + career-transition CV). The regression proves the v2 examples are refused at the
  known fields, every v3 example validates and slices exactly, the manifest and scripted fixtures
  resolve at the new pin, and a stored v2 result still re-validates. `ANALYST_PROMPT_VERSION` is v3;
  the gap prompt stays v1.
- **LAR-02** (`8cfee4b`, merged `bea18c7`): the one permitted repair now names a closed category
  (`malformed_json`, `missing_field`, `span_bounds`, `basis_priority`, `skill_identifier`,
  `generic_schema`) built from the Pydantic error type and schema-declared location only. Both
  reproduced v2 examples classify as `span_bounds`; a planted marker stays out of the instruction,
  logs and error. Limitation for step 4: the category cannot yet travel in
  `ModelGatewayError.details` because `ERROR_DETAIL_KEYS` was outside the allowlist.
