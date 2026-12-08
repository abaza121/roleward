# Live prompt-optimisation evaluation set

This directory is the labelled, held-back evaluation set for the prompt-optimisation harness
(`backend/roleward/dev/optimize.py`, plan §7.4, LIVE.03). It is data plus one manifest: the harness
reads it, and no runtime module reads it at request time.

It exists so prompt variants are compared by deterministic counts instead of opinion. Every case
names a task, a label, the exact request document the gateway is called with and the expectations a
scorer checks, and every expectation is a literal in a committed file. No expectation is computed
by a model, and no scorer asks a model to rank or judge anything (ADR-013 decision 3).

## Layout

```text
evaluations/live/
  README.md                    # this document
  manifest.json                # set version, corpus, variant manifest and case index
  cases/<label>.json           # one labelled case: task, scorer, request document, expectations
  responses/<label>.json       # the response each case was recorded with
```

`manifest.json` is closed: `set_version`, `description`, `corpus`, `variants` and `cases`. The
`variants` list is the variant manifest the run compares, each entry the contract's `PromptVariant`
(`version`, `label`, `description`), and every version and label appears once. The `cases` list
names each case file once, relative to this directory with forward slashes.

## What a case holds

| Field | Meaning |
| --- | --- |
| `case` | Set-unique label, also the name of the recorded response file. |
| `task` | `planner`, `lesson-materialiser`, `tutor` or `assessor`. |
| `scorer` | The one property this case's response is scored on. |
| `input` | The exact request document the harness passes to the gateway as context text. |
| `pack` | The frozen source pack a citation case resolves against, when it scores one. |
| `schedule` | Week capacities a planner case is scheduled against, when it scores feasibility. |
| `criteria` | Frozen rubric criteria an assessor case must answer exactly once each. |

Every case is synthetic and is built from the frozen `i2-i4` seed corpus
([`../scenarios/i2-i4`](../scenarios/i2-i4)): a pack-pinned case names a pack the corpus holds, and
its request document renders at least one of that pack's stored passages with the citation manifest's
own identifiers, snapshot and JSON-quoted excerpt. No real CV, job advert, learner or employer text
appears anywhere in this directory, and no case quotes a real specification.

## Cases and their properties

| Case | Task | Scorer | What the scorer proves |
| --- | --- | --- | --- |
| `planner-schedule` | planner | `schedule_feasibility` | The engine's deterministic placement schedules every proposed activity inside the declared 150-minute weeks, and the scheduled minutes equal the proposed minutes. |
| `planner-schema` | planner | `schema_validity` | The proposal parses as `PlanProposal`, its one strict output model. |
| `lesson-schema` | lesson materialiser | `schema_validity` | A limited-pack lesson that cites nothing parses as `Lesson`. |
| `lesson-references` | lesson materialiser | `reference_exactness` | The citation's pack, snapshot, span, locator and claim offsets all resolve to a stored span of pack 2 and text the request rendered. |
| `lesson-citations` | lesson materialiser | `citation_support` | Every lesson citation's validation state is `validated` and resolves to a stored span. |
| `tutor-schema` | tutor | `schema_validity` | A source-limited answer parses as `TutorProposal`. |
| `tutor-citations` | tutor | `citation_support` | Every tutor claim resolves to a stored span and addresses non-empty answer text, which is the state the runtime mints for it. |
| `assessor-schema` | assessor | `schema_validity` | An assisted-attempt judgement parses as `AssessorProposal`. |
| `assessor-criteria` | assessor | `criterion_coverage` | The judgement answers exactly one result per frozen rubric criterion: two results, no extra, none missing, none repeated. |

The sixth scorer, `budget_honesty`, is a property of a variant rather than of a case: the harness
compares a variant's reported spend with the shared ledger's own delta after every variant. No case
may declare it.

## The recorded responses

`responses/<label>.json` is the response each case was recorded with, and it is validated as the
task's contract when it is replayed. It stands in for provider output: the offline path answers
through the same `ModelGateway` seam the live adapter implements, so the harness, the scorers and
the budget arithmetic are exercised without a socket, a key or a provider account.

A recording is not a gold label and it is not evidence that a prompt is good. It is one response
the harness scores; LIVE.04 runs the same cases against the provider with the owner's $5.00
optimization cap and records what the model returns. When a recording is replaced, replace it in
the same change that records where it came from, exactly as `../README.md` requires for any frozen
fixture, and keep the case's expectations unchanged so the comparison stays honest.

## Scoring and counting

Each case is scored from one generator call with a completion ceiling of Deploy's documented
16,384 tokens. The engine's 2,000-token extraction ceiling is not enough for a reasoning model
answering a whole plan: the live diagnostic of the pinned model spent that budget on its reasoning
channel and returned `finish_reason=length` with empty visible content. The larger ceiling bounds the
worst case the ledger reserves and does not spend money by itself; actual cost is the provider's
reported usage, and an unknown row is charged the per-call ceiling in micro-USD.

Each case contributes one pass or one fail with a closed reason: `passed`, `schema_invalid`,
`reference_unresolved`, `schedule_infeasible`, `citation_unsupported`, `criterion_mismatch`,
`spend_mismatch` or `provider_failure`. `provider_failure` is a live-only outcome: the gateway
failed before it produced a document, so the case counts as a fail, its possibly billed call is
charged as an unknown row and the rest of the comparison still runs. The report counts cases and
passes per variant and records the ledger's micro-USD delta, never a percentage and never a model
judgement.

## Adding a case

Add the case file, its recording and the case path in `manifest.json` in one change. A new case must
name a scorer and carry the expectation that scorer reads, and a citation case must pin a pack the
frozen corpus holds and render one of its stored passages in the request document. A case that cannot
be resolved is refused by the loader instead of being scored around.
