# G5.03 — the golden backend journey and both deletions, through the mounted routes

This is the receipt for card **G5.03**. It records what
`backend/tests/invariants/test_i5_golden.py` proves about the three golden journeys **through the
routes `create_app` publishes**, plus the restart identity and both deletions.

Head: `927997f` (`i5-a`), clean tree at the start of the card. Updated by card **F-PATH-FILE-01**
(lane `i5-e`), which closes the F-I5-GOLDEN-01 limitation recorded in section 5: the path read now
files the version it derives, so no adapter call in this module writes a path row and the two
template journeys' progress refusals are now the plan's, not the path's.

The card's exit criterion is not "the engine can derive a path". It is that a learner with a role,
project or new-stack goal can state it, read the gap, read the path, survive a restart, and see a
deletion remove exactly what it promised — **over HTTP**. I5.12's suite walked the same three goals
through `compose_i2_i4`'s facade; every journey in the mounted section below is a `TestClient` call
with the session cookie and `X-CSRF-Token`.

## 1. The seven mounted tests

| Test | What it proves | Result |
| --- | --- | --- |
| `test_a_role_goal_completes_through_the_mounted_routes` | Registration → journey → profile → goal → one target removal → gap → path → plan generation and approval → one reviewed availability change → progress → export → download, all over HTTP | passed |
| `test_a_project_goal_reads_its_template_targets_gap_and_path_through_the_mounted_routes` | The reviewed project template's targets arrive labelled `project_template`; one gap item per target; the path covers exactly the non-evidenced items; the read filed that path as the journey's version 1; the progress read is refused because no approved plan exists | passed |
| `test_a_new_stack_goal_reads_its_template_targets_gap_and_path_through_the_mounted_routes` | The reviewed stack template's targets plus the one `learner_added` target reach the gap and the path; the read filed version 1; the progress read is refused for the plan reason alone | passed |
| `test_a_restart_returns_byte_identical_documents_for_every_goal` | A second `create_app` over the same migrated file, re-presenting the first session's cookie, answers the identical bytes for goal, gap and path of all three goals, and for the role journey's progress and filed export note | passed |
| `test_journey_deletion_removes_the_goal_and_the_path_and_keeps_the_profile` | The receipt is the route's answer; the goal, path and record rows are gone; every journey read is the unknown-journey refusal; the owner profile reads back byte-identical | passed |
| `test_account_deletion_removes_the_profile_and_leaves_the_shared_catalogue_unchanged` | The receipt names the account, states the profile count; profile, goal, journey and projection rows are gone; the shared catalogue is identical in rows and in bytes read by a second owner; the session stops authenticating | passed |
| `test_the_golden_documents_carry_no_private_or_provider_text` | No served goal, gap, path, progress or export note carries the learner's address, provider prompt/model provenance, an operation-run identifier, a credential shape, the learner's own profile or change note, or the advert's prose | passed |

Module total: **24 passed** (seventeen facade-level tests plus these seven), re-measured at the
F-PATH-FILE-01 head.

## 2. The three goals

| Goal | Stated over | Reaches | Stops at |
| --- | --- | --- | --- |
| role — "Backend platform engineer" over the advert `backend-01` | `POST /goal` with the journey's saved job snapshot; targets derived from the advert's reviewed requirements, then one employer target removed | goal, gap, path, approved plan, progress, export, download | — |
| project — `idempotent-write-endpoint` | `POST /goal` with the reviewed template slug | goal, gap, path (and the stored version it files) | the progress read (F-I5-ASSETS-01: no plan) |
| new-stack — `csharp-background-service` plus one learner-added `skill:api-idempotency` | `POST /goal` with the reviewed template slug, then `PUT /goal-targets` | goal, gap, path (and the stored version it files) | the progress read (F-I5-ASSETS-01: no plan) |

The role journey reaches the advert through the mounted routes rather than a seeded document:
`POST /inputs` captures the frozen `backend-01` advert and candidate texts, `POST /analyses` runs
the job, candidate and gap analysers, and `PUT /gap-review` confirms every finding. The goal layer
then derives from what those routes committed.

## 3. What each deletion removed

Both receipts were read from the deletion route's own answer and then proved with row counts.

**Journey deletion** (`DELETE /api/v1/journeys/{journey_id}`, expected version `1`, `confirmed`):

| Family | Rows |
| --- | --- |
| `journeys` | 1 |
| `goals` | 2 |
| `plan_documents` | 2 |
| `projections` | 4 (one `goal_gap`, two `skill_path`, one `path_progress`) |
| `records` | 38 |
| `operation_runs` / `operation_run_checkpoints` | 12 / 12 |
| `idempotency_keys` | 8 |
| `events`, `notebooks`, `lessons`, `passages`, `passage_fts`, `spend_ledger` | 0 |
| `skill_profiles` | **absent from the receipt**; the row count after the call is still `1` |

Afterwards: every row of the goal, journey, path and journey-scoped record families is `0`, each of
`/goal`, `/goal-gap`, `/path` and `/path/progress` answers the same `404` body an unknown journey
answers, and `GET /api/v1/skill-profile` returns the byte-identical document it returned before.

**Account deletion** (`DELETE /api/v1/account`, expected version `1`, `confirmed`):

| Family | Rows |
| --- | --- |
| `accounts` / `sessions` | 1 / 1 |
| `skill_profiles` | 1 |
| `journeys` | 1 |
| `goals` | 2 |
| `projections` | 4 |
| `records` | 38 |
| `plan_documents` | 2 |
| `operation_runs` / checkpoints / `idempotency_keys` | 12 / 12 / 8 |

Afterwards the profile, goal, journey and projection tables hold `0` rows, the shared catalogue holds
the same **45** `canonical_entries` it held before, and the catalogue reads answer the identical bytes
to a second, independent owner. The learner's own session answers `401`.

## 4. Restart verdict

**Byte-identical for every document compared.** The two applications are separate `create_app` calls
over the same migrated SQLite file, the first disposed before the second opens it; the second
re-presents the first session's cookie rather than signing in again. The comparison is over response
bytes, so each envelope's content hash, version and pins are compared with the document:

| Document | Role | Project | New stack |
| --- | --- | --- | --- |
| `GET .../goal` | identical | identical | identical |
| `GET .../goal-gap` | identical | identical | identical |
| `GET .../path` | identical | identical | identical |
| `GET .../path/progress` | identical | — | — |
| `GET .../export` (filed note) | identical | — | — |

The role journey's gap is captured **after** the approved plan, because approval links objectives to
gap items: the earlier read is the document the learner reviewed, and the settled one is the document
a restart must reproduce.

The export is compared as the **filed note** the download serves, not as a second render's answer:
the artefact's front matter records the instant the render ran, so two renders of one plan version
differ by `generated_at` alone. A second render at the same plan version files no second note, which
the test proves by counting the journey's `export` projection rows.

## 5. Limitations, restated

**F-I5-ASSETS-01 — a project or new-stack goal reaches no plan.** The committed prompt tree is
backend-role only: `planner/v1` records one response for one advert, `lesson-materialiser/v1` pins one
objective and one body, and the planner's rendered request carries no goal identifier at all — it
renders journey constraints, reviewed findings and the catalogue, never a goal version, type or
template slug. A per-goal proposal therefore cannot be selected. Those two journeys prove the goal,
the gap and the path and claim no plan; their progress read is refused, and the tests assert that
refusal rather than an empty document. `gameplay-01` is not included (L5.05 is parked).

**The path read files the version it derives (F-I5-GOLDEN-01, closed).** `GET .../path` runs
`derive_learning_path`, which now materialises what it derives: when the caller pins nothing and the
journey holds no stored version at those pins, the document is filed as the journey's first stored
path version, at version 1. A repeated read at the same pins answers that row unchanged — same
version, same bytes, no second row and no clock read — and a derivation at new pins is filed at
`current.version + 1`, so two rows never both declare version 1. A **pinned** read reviews a proposed
derivation rather than the current path and files nothing, a **refused** derivation (a gap item
outside the reviewed catalogue, a cyclic graph, a missing row) raises before any write, and the
injected commit clock is consulted only when a row is about to be written. The filing is
`LearningPathService.derive_and_file`; `PathChangeService.preview` still calls the pure `derive`, so a
preview writes nothing and the I5.06 invariants stay green.

What that changes for a learner: a fresh journey can read its path *and* holds a stored version, so
a first path change can be previewed and approved without any prior write, and the progress fold has
a path version to pin. No write in this module reaches an adapter by hand any more: the advert, its
analyses, its reviews, the goal, the gap, the path, the plan, the change, the progress read, the
export and both deletions are all route calls.

**What still bounds the progress read is the plan, not the path.** The fold reads the path version
and the approved plan in one transaction. The role journey approves a plan, applies one reviewed
availability change and reads progress at the stored successor; the project and new-stack journeys
hold no plan because the committed prompt tree cannot serve a per-goal proposal (F-I5-ASSETS-01), so
their progress read is still refused — but their path row now exists, and the tests assert it.

**F-I5-GOLDEN-03 — the facade's `generate_plan` registration is still unsatisfied.** The catalogue
registers `PlanGenerationResult` while the composed handler returns a bare `PlanVersion`, so the
mounted plan route calls the generator directly rather than dispatching the operation. The mounted
section drives the *route*, which is what a learner has, and the facade-level proof above keeps its
own stated workaround.

## 6. Acceptance

Every line was run from `backend/` (the last from the repository root), in the card's order, at this
head. The output is quoted as the commands printed it.

```text
$ PYTHONIOENCODING=utf-8 uv run pytest tests/invariants/test_i5_golden.py -q
21 passed, 1 warning in 9.46s
```

```text
$ PYTHONIOENCODING=utf-8 uv run python -m roleward.dev check-fixtures
{"command": "check-fixtures", "problems": [], "scenarios": 3, "status": "clean"}
```

```text
$ PYTHONIOENCODING=utf-8 uv run pytest -q -p no:randomly
3768 passed, 1 skipped, 4 deselected, 13 warnings in 193.25s (0:03:13)
```

The one skip is `tests/invariants/test_fixtures_frozen.py:453` — "this platform cannot create a
symbolic link for the test" — which is the documented Windows skip and not a card result. The four
deselections are the `live` marker the suite excludes by default.

```text
$ PYTHONIOENCODING=utf-8 uv run ruff check . && uv run ruff format --check .
All checks passed!
374 files already formatted
```

```text
$ PYTHONIOENCODING=utf-8 uv run mypy roleward
Success: no issues found in 181 source files
```

```text
$ npx --no-install pyright
0 errors, 0 warnings, 0 informations
```
