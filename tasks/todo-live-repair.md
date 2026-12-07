# Live analysis repair execution ledger

Owner-supplied plan: [`live-analysis-repair-plan.md`](live-analysis-repair-plan.md). This ledger maps
its five steps to cards worked **alongside** the learning-revamp run on the same branch, with the
same merge discipline. It does not replace the plan.

| Card | Plan step | Lane | Status |
| --- | --- | --- | --- |
| LAR-01 | 1 + 2 — corrected v3 analyst prompts with an offline regression | A `oystercatcher` | dispatched (`ctx_bf7296ebc937`) |
| LAR-02 | 3 — classified repair diagnostics | D `comber` | merged `8cfee4b` → `bea18c7`; 74 + 659 tests, six closed categories, v2 examples classify as `span_bounds`, sensitive marker absent |
| LAR-03 | 4 — diagnosable, recoverable failed attempts | TBD | queued behind A06 |
| LAR-04 | 5 — full-flow verification and live smoke | TBD | after 1–4 and the wave gate |

## Evidence

- **LAR-02** (`8cfee4b`, merged `bea18c7`): the one permitted repair now names a closed category
  (`malformed_json`, `missing_field`, `span_bounds`, `basis_priority`, `skill_identifier`,
  `generic_schema`) built from the Pydantic error type and schema-declared location only. Both
  reproduced v2 examples classify as `span_bounds`; a planted marker stays out of the instruction,
  logs and error. Limitation for step 4: the category cannot yet travel in
  `ModelGatewayError.details` because `ERROR_DETAIL_KEYS` was outside the allowlist.
