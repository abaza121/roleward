# Roleward inference execution checklist

Use the [implementation plan](plan-infer.md) for requirements, frozen interface shapes and rollout decisions. All cards are open proposals. Each card represents one focused session, with S for roughly 1–2 files and M for roughly 3–5 files. Where generated artifacts accompany a card, integrate them in the dedicated artifact card. Estimates are planning ranges for focused work with local verification, excluding shared integration and provider wait.

## Dispatch and verification

- First ready cards are `INF-A01`, `INF-B01`, `INF-C01`, `INF-D01` and `INF-E01`. Each has no implementation prerequisite. Use separate worktrees from a common approved head and keep run reports outside other worktrees. If the next card needs a pending handoff, implement its local tests against the published shape or pull the next dependency-free card within the lane. Merge in dependency order and rerun the acceptance path after rebasing or merging.
- The integrator captures the baseline revision and existing test failures, allocates migration order off current Alembic head and serialises shared artifact generation. Preserve any unrelated work. Avoid new dependencies. For backend and frontend testing, use the applicable repository skill. [Backend testing](../.agents/skills/backend-testing/SKILL.md) · [Frontend testing](../.agents/skills/frontend-testing/SKILL.md)
- Run listed `uv` commands from `backend/` and listed `npm` commands from `frontend/`. `tests/...` paths in commands are backend paths. New filenames in the cards identify planned files. Test transport is scripted, public research uses frozen fixtures and each lane provisions a disposable migrated SQLite database for persistence/integration. A card is checked only after its acceptance evidence is recorded on integrated code. Record card, commit, commands, exit codes, counts, known skips and remaining limits. Use the repository commit-message convention.
- **Backend gate** runs `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy roleward`, `uv run python -m roleward.dev check-migrations`, `uv run python -m roleward.dev export-schemas --check`, `uv run python -m roleward.dev export-openapi --check` and `uv run python -m roleward.dev check-fixtures`. Run strict Pyright from the repo root with the available pinned runner and record the invocation. Run `uv run alembic upgrade head`, `uv run alembic check` and `uv run python -m roleward.dev verify --db <disposable-db>` against disposable databases when persistence changes.
- **Frontend gate** runs `npm run typecheck`, `npm run lint`, `npm run test -- --run` and `npm run build`. Run `npm run gen:api` and require zero generated diff once both schema artifacts are integrated. Run `npm run test:e2e` with the project's Chromium fixture in the integrated environment. Use CI where local Chromium is unavailable. [CI commands](../.github/workflows/ci.yml) · [Frontend scripts](../frontend/package.json)

## Lane A — Durable analysis

- [ ] **INF-A01 · Add durable work membership** · M · 1–2h · Dependencies none
  Implement the additive work-item registry and persistence types that distinguish async parent, child and retry records from existing analysis runs. Reuse the lease/attempt columns on `operation_runs` and the current SQLite transaction helper.
  - **Acceptance** All previously valid rows remain readable on fresh and upgraded databases. New work items are scoped, indexable and cascade on applicable deletion. No request content or private text is stored in queue metadata.
  - **Verify** `uv run pytest tests/persistence/test_migrations.py tests/persistence/test_infer_work_items.py -q` and `uv run python -m roleward.dev check-migrations`.
  - **Likely files** Next revision in `backend/migrations/versions/`, `backend/migrations/manifest.json`, SQLite `metadata.py`, new SQLite `analysis_work_items.py` and `backend/tests/persistence/test_infer_work_items.py`.

- [ ] **INF-A02 · Reserve one run per replay intent** · M · 1–2h · Dependencies INF-A01
  Scope and resolve a saved advert and, for Review, a captured candidate version, against the authorised journey. Pin immutable inputs and enqueue in one transaction. Resolve an existing key before looking up fresh versions. Persist replay aliases for compatible in-flight work under the same scope.
  - **Acceptance** Concurrent duplicate starts return one handle and changed intent under a key conflicts. A retry of a dropped acknowledgement still resolves its original pins after an input/catalog update. Foreign, invalid-kind and deleted inputs never reach the queue.
  - **Verify** `uv run pytest tests/persistence/test_infer_work_items.py tests/api/test_infer_admission.py tests/api/test_i1_analysis_service.py -q`.
  - **Likely files** `api/analysis.py`, new `api/analysis_operations.py`, SQLite `analysis_work_items.py` and the focused tests under `backend/tests/`.

- [ ] **INF-A03 · Expose a queued job over HTTP** · M · 1–2h · Dependencies INF-A02
  Mount additive start and read operations including latest-by-kind recovery. Use a controlled worker callback in tests. Leave the original synchronous endpoints wired to their existing contract.
  - **Acceptance** A latched provider proves `202` and readable `queued`/`running` status arrive before generation completes. `Location`, `no-store`, CSRF and scoped not-found behavior are tested. Status contains closed metadata and never source or model text.
  - **Verify** `uv run pytest tests/api/test_infer_operations.py tests/api/test_i1_analysis.py tests/api/test_i1_analysis_registration.py -q`.
  - **Likely files** New `api/routes/analysis_operations.py`, `api/analysis_operations.py`, `api/app.py`, `tests/api/test_infer_operations.py`.

- [ ] **INF-A04 · Execute and recover a queued job** · M · 1.5–2h · Dependencies INF-A03
  Wire one bounded worker via app lifespan. Atomically claim/renew, dispatch pinned work and report phases at actual execution boundaries. Reuse the existing typed extraction and commit paths with an active lease-generation check.
  - **Acceptance** Two claimants produce at most one active dispatch. Unsent work recovers after restart, an `analysis_committed` checkpoint renders without a new model call, and an old claimant cannot publish after lease loss or deletion. Polling stays responsive during scripted inference.
  - **Verify** `uv run pytest tests/persistence/test_infer_work_items.py tests/api/test_infer_worker.py tests/api/test_i1_analysis_service.py tests/api/test_i4_export_delete.py -q`.
  - **Likely files** New `api/analysis_worker.py`, `api/app.py`, `api/analysis.py`, SQLite `analysis_runs.py`, `tests/api/test_infer_worker.py`.

- [ ] **INF-A08 · Reserve spend for overlapping dispatches** · M · 1–2h · Dependencies INF-A02
  Make admission atomically count ledger spend and open reservations for the same configured budget. Use the work item's reservation metadata and the existing ledger policy; expose an injectable admission/settlement port for the worker and Review strategy.
  - **Acceptance** Two contenders cannot both spend the final allocation. A one-call remainder falls back to serial, undispatched cancellation releases its allocation, settlement is idempotent, and an expired dispatched call can conservatively settle as unknown. No network is needed. A live budget scope that cannot honour aggregate holds stays serial.
  - **Verify** `uv run pytest tests/persistence/test_infer_reservations.py tests/invariants/test_live_budget.py tests/security/test_i2_i4_budgets.py -q`.
  - **Likely files** SQLite `analysis_work_items.py`, `adapters/persistence/spend.py`, new `tests/persistence/test_infer_reservations.py` and a small admission service.

- [ ] **INF-A05 · Retry interrupted work explicitly** · M · 1–2h · Dependencies INF-A04, INF-A08
  Persist a budget admission and dispatch marker before the provider call. On expiry with an unresolved dispatch, release the execution lease while retaining a conservative ledger disposition. Expose an idempotent explicit retry and link the new attempt to the previous operation.
  - **Acceptance** Timeout or restart after dispatch reads `interrupted` with unknown usage handling. Reload/status polling initiates no provider call. Retry reserves budget, can adopt a compatible committed child and refuses a stale/deleted input. Duplicate retry presses create one attempt.
  - **Verify** `uv run pytest tests/api/test_infer_worker.py tests/api/test_infer_operations.py tests/invariants/test_live_budget.py tests/security/test_i2_i4_budgets.py -q`.
  - **Likely files** `api/analysis_worker.py`, `api/analysis_operations.py`, `api/routes/analysis_operations.py`, `tests/api/test_infer_operations.py`, `tests/api/test_infer_worker.py`.

- [ ] **INF-A06 · Run the durable Review operation** · M · 1.5–2h · Dependencies INF-A05, INF-D05
  Wire D's serial/two-task strategy and compatibility resolver to durable parent/child storage. Persist child state and resumable parent joins. The application looks up committed child IDs for the gap start and binds it to the same review scope.
  - **Acceptance** Offline Review commits job, candidate and gap in serial and bounded two-way modes. A failed/partial child prevents gap, and a restart after one completed child or after gap commit recovers without redoing that result. The normal app remains serial until promotion.
  - **Verify** `uv run pytest tests/api/test_infer_review.py tests/api/test_infer_worker.py tests/api/test_i1_analysis.py tests/api/test_i1_review.py -q`.
  - **Likely files** `api/analysis_operations.py`, `api/analysis_worker.py`, `api/settings.py`, `tests/api/test_infer_review.py`, `tests/api/test_infer_worker.py`.

- [ ] **INF-A07 · Publish the additive API schema** · S · 0.5–1h · Dependencies INF-A06
  Export the checked-in OpenAPI artifact. Compare existing `/analyses` operations and generated constraints against the baseline. Publish the real fixture summary for B's client integration.
  - **Acceptance** New operation IDs, shapes, error/empty states and route precedence match the frozen contract. Legacy request, response and detail schemas remain compatible.
  - **Verify** `uv run python -m roleward.dev export-openapi --check` and `uv run pytest tests/api/test_openapi.py tests/api/test_infer_operations.py -q`.
  - **Likely files** `backend/openapi.json`, `backend/tests/api/test_openapi.py`.

## Lane B — Progress UI

- [ ] **INF-B01 · Model the visible progress states** · M · 0.75–1.5h · Dependencies none
  Build fixtures from the plan and a pure client state model for local start, durable progress, reconnecting, result loading and terminal states. Include fixtures for existing inferred targets and committed requirements.
  - **Acceptance** Synthetic stage sequences cover partial and skip transitions, out-of-order replies, immediate pending feedback and result loading. The model cannot turn an incomplete operation or status fetch failure into a completed result.
  - **Verify** `npm run test -- --run src/features/analysis/analysisProgress.test.ts`.
  - **Likely files** New `frontend/src/features/analysis/analysisProgress.ts`, companion test and `analysisOperationFixtures.ts`.

- [ ] **INF-B02 · Implement a reconnecting status client** · M · 1–2h · Dependencies INF-B01
  Add shared analysis transport and polling with backoff, injectable fetch/clock, aborts, input matching and durable latest-by-kind reattachment. Use fixture shapes as the temporary boundary until generated types are available.
  - **Acceptance** A stale poll, route change or switched input cannot overwrite the current status. A temporary failure backs off and rereads; repeated clicks reuse one in-flight request and key. A terminal operation reads its committed result using the existing detail path.
  - **Verify** `npm run test -- --run src/features/analysis/analysisOperationClient.test.ts src/features/analysis/analysisProgress.test.ts`.
  - **Likely files** New `frontend/src/features/analysis/analysisOperationClient.ts`, companion test and the shared status model.

- [ ] **INF-B03 · Show Goal advert progress** · M · 1–2h · Dependencies INF-B02
  Use the shared client and an indeterminate accessible status component in `RoleIntake`. Resume a matching operation and render committed requirements after their result read. Keep the saved advert and truthful template targets usable after recoverable failure.
  - **Acceptance** A delayed fixture announces progress before any result and keeps the chosen input. Reload reattaches to the same advert, the user can reach the requirements and a status timeout offers reread. Live-region updates avoid repetitive announcements and honour reduced-motion settings.
  - **Verify** `npm run test -- --run src/features/goal/GoalPage.test.tsx src/features/analysis/analysisProgress.test.ts` and `npm run typecheck`.
  - **Likely files** `frontend/src/features/goal/RoleIntake.tsx`, `GoalPage.test.tsx`, new shared `AnalysisProgress.tsx` and its CSS module.

- [ ] **INF-B04 · Show Review progress by step** · M · 1–2h · Dependencies INF-B03
  Replace browser sequencing in the new path with one Review operation and server-provided child stages. Read finished requirements and gaps from existing detail routes. Keep the current correction/review path and accessible controls.
  - **Acceptance** Simultaneously running job/candidate and a queued gap are represented accurately. A failed child shows the applicable retry state without suggesting gap completion. Refresh/retry recovers the pinned selection and existing result actions work.
  - **Verify** `npm run test -- --run src/features/review/AnalysisReviewPage.test.tsx src/features/analysis/analysisOperationClient.test.ts`.
  - **Likely files** `frontend/src/features/review/AnalysisReviewPage.tsx`, `AnalysisReviewPage.test.tsx`, shared analysis progress component and reducer.

- [ ] **INF-B05 · Bind progress to generated API types** · S · 0.75–1.5h · Dependencies INF-A07, INF-B04
  Generate client types and replace temporary fixture-only transport types. Consume only closed status codes. Keep the narrowing and last known status behavior for unexpected or missing data.
  - **Acceptance** Both screens use actual route contracts and test fixtures agree with generated types. The old browser serial chain never runs alongside an accepted async operation.
  - **Verify** `npm run gen:api`, `npm run typecheck`, and `npm run test -- --run src/features/analysis`.
  - **Likely files** `frontend/src/api/generated.d.ts`, shared `analysisOperationClient.ts` and its fixture module.

- [ ] **INF-B06 · Verify progress through the browser** · M · 1–2h · Dependencies INF-B05
  Exercise the same-origin browser path at desktop and mobile sizes with a paused scripted provider, a slow final result read and a recoverable fault. Use the existing fixture server and accessibility check pattern.
  - **Acceptance** Both screens show progress before the provider finishes. Refresh and double activation produce one dispatch. Foreign-run data is never rendered, result/lead text remains inspectable, and key progress/retry actions work by keyboard on mobile and desktop.
  - **Verify** `npm run test:e2e -- tests/e2e/infer-progress.spec.ts` and the frontend gate. Exercise the configured proxy or record the integrated CI receipt for this path.
  - **Likely files** New `frontend/tests/e2e/infer-progress.spec.ts`, the Playwright API fixture, shared analysis fixture and focused accessibility assertions.

## Lane C — Inference benchmark

- [ ] **INF-C01 · Label paired analysis cases** · M · 1–2h · Dependencies none
  Add a synthetic manifest referencing frozen job/CV scenarios and gold labels. Include short, long, sparse, ambiguous, contradictory and wrong-scope model proposals. Distinguish held-out cases from cases used to tune output.
  - **Acceptance** Gold labels identify required skills, expected evidence categories, acceptable exact span/citation alternatives and genuine unknowns. Case IDs and versions are stable and each case resolves without network or learner data.
  - **Verify** `uv run python -m roleward.dev check-fixtures` and `uv run pytest tests/invariants/test_infer_cases.py -q`.
  - **Likely files** New `evaluations/inference/analysis-manifest.json`, analysis expectations and fixture tests under `backend/tests/invariants/`.

- [ ] **INF-C02 · Record phase timings offline** · M · 1–2h · Dependencies INF-C01
  Define a monotonic, injectable timing collector and shared report shape. Support operation label, variant, phases, validated outcome, known/unknown usage, cost disposition and counts with closed reason codes. Publish examples for E.
  - **Acceptance** A fake clock proves phase units, missing TTFT semantics, sample count and matched timing arithmetic. Failed runs remain report rows. Report payload contains no prompts, source content, private identifiers or reasoning text.
  - **Verify** `uv run pytest tests/invariants/test_infer_report.py tests/security/test_telemetry.py -q`.
  - **Likely files** New `dev/inference_report.py`, `tests/invariants/test_infer_report.py`, `evaluations/inference/README.md`.

- [ ] **INF-C03 · Measure visible provider TTFT** · M · 1.5–2h · Dependencies INF-C02
  Add a streaming diagnostic adapter through the existing gateway boundary. Separate probe, request, first answer delta and terminal usage. Keep partial bytes out of authoritative results and report only closed timing/usage metadata. Confirm the baseline buffered transport remains available.
  - **Acceptance** Mock SSE exercises empty/role-only events, reasoning-only chunks, first content, missing usage, timeout, non-SSE responses and invalid final output. Unavailable TTFT is explicit. Token presence can never satisfy schema or commit validation.
  - **Verify** `uv run pytest tests/adapters/test_infer_diagnostics.py tests/adapters/test_live_gateway.py tests/security/test_telemetry.py -q`.
  - **Likely files** `adapters/llm/live.py`, new `adapters/llm/inference_diagnostics.py`, `tests/adapters/test_infer_diagnostics.py`.

- [ ] **INF-C04 · Add a scripted benchmark entry point** · M · 1–2h · Dependencies INF-C02
  Add `roleward.dev benchmark-inference` using the existing developer CLI, case loader and paired comparison/scoring pattern. Parameterise run strategy and single-task transport. Run offline by default with deterministic delays and an isolated report path.
  - **Acceptance** A baseline/variant replay emits stable redacted rows, supports analysis and general stage adapters and has no model-as-judge path. Every variant exercises normal validation or records failure. A simulated gain is labelled scripted.
  - **Verify** `uv run python -m roleward.dev benchmark-inference --help`, `uv run python -m roleward.dev benchmark-inference --scenario analysis --mode scripted`, and `uv run pytest tests/invariants/test_infer_benchmark.py tests/invariants/test_prompt_optimization.py -q`.
  - **Likely files** `dev/cli.py`, new `dev/benchmark_inference.py`, `tests/invariants/test_infer_benchmark.py`.

- [ ] **INF-C05 · Compare reasoning effort within one budget** · M · 1–2h · Dependencies INF-C03, INF-C04
  Add the provider-gated `low` profile for extraction experiments. Keep the same input/prompt/ceiling and log the actual request policy, probe mode and usage availability. Route calls through a shared opt-in budget reservation and stop when calls, time or spend reach the cap.
  - **Acceptance** Mock transport confirms default omits the field and low sends it only to a profile with documented and verified support. Repair and timeout are admitted and accounted conservatively. An unsupported setting, missing approval or missing budget causes zero generation calls.
  - **Verify** `uv run pytest tests/adapters/test_infer_diagnostics.py tests/invariants/test_infer_benchmark.py tests/invariants/test_live_budget.py -q`.
  - **Likely files** `dev/benchmark_inference.py`, `adapters/llm/inference_diagnostics.py`, `tests/adapters/test_infer_diagnostics.py`, `tests/invariants/test_infer_benchmark.py`.

- [ ] **INF-C06 · Score complete-result comparisons** · M · 1–2h · Dependencies INF-C05, INF-D04
  Compare serial/two-way and buffered/diagnostic variants with disclosed transport. Include report eligibility for the optional compact-proposal experiment. Compute paired successful-result latency and report all-attempt completion for the same cases. Record what baseline data is needed to set the promotion threshold.
  - **Acceptance** A faster variant with worse quality, lower complete rate, missing budget evidence or too few tail observations is ineligible for promotion. Cost, timeout/429 rate, sample count and cold versus warm timings remain inspectable.
  - **Verify** `uv run python -m roleward.dev benchmark-inference --scenario analysis --mode scripted` and `uv run pytest tests/invariants/test_infer_benchmark.py tests/invariants/test_infer_report.py -q`.
  - **Likely files** `dev/benchmark_inference.py`, `dev/inference_report.py`, their invariant tests.

- [ ] **INF-C07 · Record the live measurement disposition** · S · 0.5–1h excluding provider wait · Dependencies INF-C06, INF-A06
  Publish the reproducible offline benchmark receipt and live run instructions. If live approval and caps exist, run the paired synthetic baseline and eligible variants on the integrated path. Otherwise record `unmeasured` with the specific reason, current default and exact follow-up command. This card completes in either case.
  - **Acceptance** The receipt states commands, fixture and configuration IDs, sample counts, exclusions, quality, latency and cost fields where measured. Any promotion proposal names its evidence and required operator/ADR decision. Scripted data cannot activate a live configuration.
  - **Verify** Rerun the scripted command. For opted-in calls, reconcile the report against the existing ledger and inspect redacted output before recording a live result.
  - **Likely files** `evaluations/inference/README.md`, new `docs/evidence/inference/analysis-comparison.md`.

## Lane D — Scope and splitting

- [ ] **INF-D01 · Pin eligible skill and evidence references** · M · 1–2h · Dependencies none
  Add a transport-free, typed scope view built from existing reviewed requirement/skill mappings, selected objective IDs, authorised citation candidates and versioned source refs. Reuse existing structures and validators. A pure fixture drives A and E's expected boundary.
  - **Acceptance** Stable ordering and exact keys are deterministic across input order. Aliases resolve only within the reviewed version. The scope view expresses legitimate prerequisites and valid multiple sources, and refuses foreign/wrong-version IDs.
  - **Verify** `uv run pytest tests/invariants/test_infer_scope.py tests/invariants/test_i1_gap_analysis.py tests/invariants/test_i3_citations.py -q`.
  - **Likely files** New `engine/runtime/inference_scope.py`, `tests/invariants/test_infer_scope.py`, reused engine types if needed.

- [ ] **INF-D02 · Enforce gap scope at proposal validation** · M · 1–2h · Dependencies INF-D01
  Apply the allowlist to gap analysis and reuse its existing exact coverage and evidence checks. Keep legitimate extraction discoveries reachable through their own authorised inputs and reviewed resolution.
  - **Acceptance** Extra or substituted requirement/skill pairs, unverified transfer, wrong-source or wrong-version references fail without a committed finding. Missing evidence remains unknown. Original extraction and reviewed-gap happy paths pass unchanged.
  - **Verify** `uv run pytest tests/invariants/test_infer_scope.py tests/invariants/test_i1_gap_analysis.py tests/invariants/test_i1_job_extraction.py tests/invariants/test_i1_candidate_extraction.py -q`.
  - **Likely files** `engine/runtime/gap_analysis.py`, `engine/runtime/inference_scope.py`, focused scope and gap tests.

- [ ] **INF-D03 · Build work signatures for compatible reuse** · M · 1–2h · Dependencies INF-D01
  Derive a stable compatibility digest from the plan's pins and publish a pure eligibility decision. Separate operation replay from reuse eligibility and include deleted/withdrawn source state in the authoritative read.
  - **Acceptance** Exact authorised pins match. Source/catalog/prompt/policy/model/scope/version differences and revoked sources fail safe. A partial or failed result cannot satisfy a gap dependency.
  - **Verify** `uv run pytest tests/invariants/test_infer_reuse.py tests/invariants/test_journey_replay.py tests/invariants/test_i1_isolation.py -q`.
  - **Likely files** New `engine/runtime/analysis_reuse.py`, `tests/invariants/test_infer_reuse.py`, `engine/runtime/inference_scope.py`.

- [ ] **INF-D04 · Compare serial and two-way extraction** · M · 1–2h · Dependencies INF-D02
  Implement a small typed dependency strategy using an injected child executor. Run advert and CV with a shared catalog, only start gaps from two qualifying committed outcomes and publish observer stages. Require an admission callback to acquire aggregate budget before simultaneous dispatch.
  - **Acceptance** A scripted latch proves real overlap, concurrency up to two and gap ordering. Failure/partial outcome reports the sibling disposition and provides a serial option. Budget/rate-limit simulation verifies the fallback and no third simultaneous call.
  - **Verify** `uv run pytest tests/invariants/test_infer_split.py tests/invariants/test_i1_gap_analysis.py tests/invariants/test_live_budget.py -q`.
  - **Likely files** New `engine/runtime/analysis_split.py`, `tests/invariants/test_infer_split.py`, typed callback definitions in the same module.

- [ ] **INF-D05 · Resume from committed child work** · M · 0.75–1.5h · Dependencies INF-D03, INF-D04
  Add recovery inputs to the strategy. Select compatible, current authorised children before dispatch. New steps consume their original durable result IDs. Publish the executor handoff for A's review operation.
  - **Acceptance** Recovered runs invoke only the missing work, preserve child history, and require a new authorised child for stale or deleted pins. Repeat execution of the same committed dependency set stays stable when model output varies.
  - **Verify** `uv run pytest tests/invariants/test_infer_split.py tests/invariants/test_infer_reuse.py tests/invariants/test_journey_replay.py -q`.
  - **Likely files** `engine/runtime/analysis_split.py`, `engine/runtime/analysis_reuse.py`, focused split/reuse tests.

- [ ] **INF-D06 · Prepare compact extraction proposals** · M · 1–2h · Dependencies INF-D02, INF-C01
  Prototype one versioned compact response experiment for the extraction hotspot using stable references and derived fields. Use one extraction kind per invocation. Deliver a candidate fixture and measured-vs-scripted disposition. Include a section-split design and a cross-section regression case so later runtime slicing can be benchmarked if the hotspot warrants it.
  - **Acceptance** The same strict mapper can rebuild equivalent validated evidence from the compact proposal or return an explicit failure. No candidate prompt replaces the current prompt pin. The report counts coverage, exact spans, unresolved evidence and savings under the same cost envelope.
  - **Verify** `uv run pytest tests/invariants/test_infer_compact.py tests/invariants/test_i1_job_extraction.py tests/invariants/test_i1_candidate_extraction.py -q` and `uv run python -m roleward.dev check-fixtures`.
  - **Likely files** One experimental versioned prompt plus its fixture under `backend/roleward/prompts/`, prompt manifest, new compact mapper/test.

## Lane E — Research and generation

- [ ] **INF-E01 · Map reproducible research and generation stages** · M · 1–2h · Dependencies none
  Prepare frozen scenarios and adapters for catalog/research, source pack, one lesson and one curriculum draft. Include an accepted pack, an existing reusable pack, a source-limited case and known prerequisite/availability boundaries. Script timestamps until C's report contract lands.
  - **Acceptance** All stages run with bundled corpus and scripted ports, each records an observable outcome and fixture IDs pin objective, source versions, budget and expected limitations.
  - **Verify** `uv run pytest tests/invariants/test_infer_learning_cases.py tests/invariants/test_i1_fixture_research.py tests/invariants/test_i3_pack_lifecycle.py -q`.
  - **Likely files** New `evaluations/inference/learning-manifest.json`, learning expectations, `tests/invariants/test_infer_learning_cases.py`, fixture adapter.

- [ ] **INF-E02 · Label scope and citation parity for generation** · M · 1–2h · Dependencies INF-E01
  Prepare adversarial samples for unrelated skills, unreviewed prerequisites, excluded passages, wrong pack versions, valid alternatives and revoked citations. Exercise existing lesson/planning validation and scoped reference lookup with fixture manifests.
  - **Acceptance** Tests describe allowed objective and prerequisite references and exact applicable citation spans. Valid alternatives survive ranking and equivalent-evidence tie-breaks repeat. Unsupported claims produce the existing limited/failure outcome.
  - **Verify** `uv run pytest tests/invariants/test_infer_learning_cases.py tests/invariants/test_i3_lesson.py tests/invariants/test_i3_citations.py tests/invariants/test_i2_plan_proposal.py -q`.
  - **Likely files** Learning labels, `tests/invariants/test_infer_learning_scope.py`, existing fixture corpus references.

- [ ] **INF-E03 · Benchmark bounded public research** · M · 1–2h · Dependencies INF-E02, INF-C02
  Compare serial and bounded parallel fixture fetches within the existing acquisition port, after catalog and eligible pack reuse. Keep one aggregate budget with a bounded number of reservations, deduplicate before allocation and publish sorted outcomes. Use C's stage collector via injection.
  - **Acceptance** Public-safe terms come from the allowed facets. Both variants share caps and produce equal supported results/limitations for the same frozen inputs. A stalled source or exhausted budget reports a limited outcome. The experiment never requires a network credential.
  - **Verify** `uv run pytest tests/invariants/test_infer_research.py tests/invariants/test_i1_fixture_research.py tests/invariants/test_i3_query_planner.py -q`.
  - **Likely files** New `dev/inference_research.py`, `tests/invariants/test_infer_research.py`, learning fixtures. Keep experimental selection outside the production adapter default.

- [ ] **INF-E04 · Benchmark pack-to-lesson generation** · M · 1–2h · Dependencies INF-E03, INF-D01
  Compare existing on-demand materialisation with independently scheduled objectives in the fixture harness. Pass pinned, authorised source manifests and scoped references through normal lesson validation. Instrument reused, ready, limited and blocked pack decisions.
  - **Acceptance** The harness can overlap eligible activities and always respects the source decision before each lesson. Ineligible skill targets and excluded or out-of-scope references fail validation. Equivalent evidence can retain the same supporting citations. An eligible reused pack avoids research and preserves valid citations and limitations within shared limits.
  - **Verify** `uv run pytest tests/invariants/test_infer_lessons.py tests/invariants/test_infer_learning_scope.py tests/invariants/test_i3_pack_lifecycle.py tests/invariants/test_i3_lesson.py -q`.
  - **Likely files** New `dev/inference_lessons.py`, planned lesson and scope invariant tests, targeted runtime scope adapter where needed.

- [ ] **INF-E05 · Benchmark curriculum draft partitions** · M · 1–2h · Dependencies INF-E04
  Compare a whole draft with bounded proposals partitioned by approved objective groups. Merge by stable objective IDs, verify exact coverage/dependency closure and use the current deterministic scheduler and export projector for the final draft. Keep the comparator fixture-only unless separately admitted.
  - **Acceptance** Both arms enforce prerequisite, time, objective and resource constraints. A missing group reports incomplete scope rather than a complete curriculum. The eight sections, book companion, anonymised standalone prompt and Obsidian output still pass their invariants.
  - **Verify** `uv run pytest tests/invariants/test_infer_curriculum.py tests/invariants/test_i2_plan_generation.py tests/invariants/test_i2_plan_projection.py tests/invariants/test_i4_export.py -q`.
  - **Likely files** New `dev/inference_curriculum.py`, `tests/invariants/test_infer_curriculum.py`, learning fixture manifest/expectations.

- [ ] **INF-E06 · Publish transfer benchmark evidence** · M · 0.75–1.5h · Dependencies INF-E05, INF-C04
  Compose the research, lesson and curriculum adapters into C's benchmark runner using the shared registration seam. Publish the fixture command, report and recommended next experiment or measured reason to hold.
  - **Acceptance** One offline learning command emits distinct acquisition, pack, lesson, draft, scheduling and validation observations. It proves bounded parallel dependencies, supported citations, explicit limits and unchanged validated outputs for equivalent evidence. It records scripted and unmeasured-live dispositions separately.
  - **Verify** `uv run python -m roleward.dev benchmark-inference --scenario learning --mode scripted` and `uv run pytest tests/invariants/test_infer_research.py tests/invariants/test_infer_lessons.py tests/invariants/test_infer_curriculum.py -q`.
  - **Likely files** New `dev/inference_learning.py`, experiment registration module in coordination with C, `docs/evidence/inference/learning-comparison.md`.

## Integration checkpoints

- [x] **CP-INFER-0 · Confirm the baseline and seams** · After INF-A02, INF-B02, INF-C02, INF-D02 and INF-E02
  Verify the plan is approved before implementation dispatch. Record revision, local runtime/build commands, migration head and pre-existing failures. Confirm fixture request/response shapes, learner status semantics and timing/report examples agree. Run each lane's focused tests. Publish any contract correction in both documents and shared fixtures before final wiring.

  **Recorded 2026-12-07 (internal gate, not an owner signoff).** All five prerequisites are merged:
  INF-A02 `b81a6c7`, INF-B02 `fbbec36`, INF-C02 `6bf38c3`, INF-D02 `0a21af7`, INF-E02 `13984db`.
  Migration head `0007`; `check-migrations`, `export-openapi --check` and `export-schemas --check`
  clean at `ccfd59d`; pyright **0 errors** after `80f01c1`, mypy 191 files, ruff and format clean;
  `check-fixtures` clean with three scenarios. Focused receipts: admission 64 + 10, client 22, report
  22, scope/gap 169, scope parity 105, learning cases 57, research 86, lesson 55, split 123. The seams
  agree: the admission's summary carries `schema_version`, `run_id`, `kind`, `state`, `revision`,
  `updated_at`, `inputs`, `steps`, `retryable` and nullable `error_code`; the client's narrowing matches
  it; the report's phase names match the diagnostic observation, with `request_to_first_delta` `None`
  for a buffered call, never zero. One correction is published rather than deferred: A02's alias join is
  deliberately narrower than `analysis_reuse.compatibility_digest`, so **INF-A06 must reconcile the two
  digests** instead of adding a third.

- [x] **CP-INFER-1 · Demonstrate offline learner progress** · After INF-A05, INF-B04, INF-C04, INF-D04 and INF-E03
  Exercise the queued job end-to-end and Review through the fixed contract fixture. Observe real server progress during delayed inference, a disconnect followed by reattachment, timeout/unknown usage, retry and invalid output. Record backend focused checks, screen tests and one captured scripted benchmark report. Final production Review wiring is verified at CP-INFER-2.

  **Recorded 2026-12-07 (internal gate, not an owner signoff), integration head `3cde2b8`.** All five
  prerequisites are merged: A05 `8c11adc` (+ repairs `63a9920`, in flight `A05R2`), B04 `fb23652`,
  C04 `8bdd57e`, D04 `3b41784`, E03 `13984db`. Backend receipts: worker/operations 90 passed, review
  and strategy 85 + 94 passed, `tests/api` 693 passed (plus the A05R2 ledger repair in flight).
  Screens and browser: B04's page tests, B05's 890-unit suite, and `infer-progress.spec.ts` 12/12 at
  375×812 and 1280×800 (progress before the final read, refresh/reattach with no second dispatch,
  double activation one start, one reread after a recoverable fault, foreign-run refusal, failed
  candidate retry with the gap skipped, axe/focus/reduced motion). Scripted benchmark:
  `docs/evidence/inference/analysis-comparison.md` (6 completed, 0 failed, 0 spent, p95 withheld as
  `sample_too_small`). Invalid output and timeout/unknown usage: A05's interrupted/retry tests and
  LAR-02's closed repair categories. Layer note: every browser document is fixture-backed, so this
  proves the contract and the client, not a live provider or a mounted production Review; that final
  wiring is verified at CP-INFER-2.

- [x] **CP-INFER-2 · Verify the joined application** · After INF-A07, INF-B06, INF-C06, INF-D06 and INF-E05
  Run backend and frontend gates, schema regeneration with no diff and the E2E browser check. Exercise the actual Review route over the proxy. Verify scoped state, source deletion, replay, bounded concurrency and gap stop conditions. Compare before/after legacy API contract and validate exact spans, skill scope and pinned references. Record scripted benchmark gains as synthetic checks.

  **Recorded 2026-12-07 (internal gate, not an owner signoff), integration head `7bd9659`.** All five
  prerequisites are merged: A07 `01df60d`, B06 `fdea649`, C06 `ff97b24`, D06 `9c58c30`, E05
  `bb65792`. Backend: 4155 passed, 1 platform skip, 4 deselected; ruff/format clean, mypy 200 files,
  pyright 0; `check-migrations` at 0007, `export-schemas`/`export-openapi` clean, `check-fixtures`
  3 scenarios, `verify --db` clean (migration, stale version, double replay). Frontend: typecheck,
  lint and build exit 0; 890 vitest; `gen:api` leaves no diff. Browser: the serial
  `CI=1 npm run test:e2e` is **121 passed** (2.8m) after the legacy-fixture repair (`7bd9659`), with
  the i2-i4 suite running the real application and its worker and asserting the durable three-step
  review; `infer-progress` 12/12. Legacy contract: A07's frozen `/analyses` digest is equal at the
  `7ea38f5` baseline and at this head. Scripted gains: `analysis-comparison.md` (6 completed, 0
  failed, 0 spent) and `learning-comparison.md` (8 observations over 6 kinds). No live analysis
  comparison exists; CP-INFER-3 records it as `unmeasured`.
  Run backend and frontend gates, schema regeneration with no diff and the E2E browser check. Exercise the actual Review route over the proxy. Verify scoped state, source deletion, replay, bounded concurrency and gap stop conditions. Compare before/after legacy API contract and validate exact spans, skill scope and pinned references. Record scripted benchmark gains as synthetic checks.

- [x] **CP-INFER-3 · Close the offline scope and document rollout** · After INF-C07, INF-E06 and CP-INFER-2
  Run both scripted benchmark commands on the integration head. Reconcile receipts to exact test outcomes and live disposition. Document settings, compatibility, recovery and rollback, scoped skill/citation behavior, known limits, and defer or promote each experimental variant with evidence. Update the pertinent ADR/backlog status without rewriting old milestones. Rerun impacted gates after any integration correction. Complete the offline implementation with a verified default configuration even when the live comparison is unmeasured.

  **Recorded 2026-12-07 (internal gate, not an owner signoff), integration head `86996d0`.**
  `docs/evidence/inference/offline-scope.md` records the delivered scope, compatibility and recovery,
  the settings and defaults (worker off, two-way off, v3 analyst pin), the variant dispositions
  (keep buffered default; defer streaming, low reasoning, two-way and compact; ship v3 prompts and
  the worker code behind its off switch), rollout/rollback, and the known limits (no live analysis
  comparison, fixture-backed browser, `scope_is_serial`/cached-token accounting, the agent Deploy
  401, deferred live-repair steps 4–5). `docs/backlog-status.md` gained one change-log row; no
  earlier milestone was rewritten. Both scripted commands run on the head: analysis 6 rows,
  learning 5 rows, exit 0; the live prompt experiment (`33,889` micro-USD of the owner's
  `2,000,000`) is adjacent evidence, explicitly not a promotion. The offline default configuration
  is verified by CP-INFER-2's gates; the live comparison stays `unmeasured`.
  Run both scripted benchmark commands on the integration head. Reconcile receipts to exact test outcomes and live disposition. Document settings, compatibility, recovery and rollback, scoped skill/citation behavior, known limits, and defer or promote each experimental variant with evidence. Update the pertinent ADR/backlog status without rewriting old milestones. Rerun impacted gates after any integration correction. Complete the offline implementation with a verified default configuration even when the live comparison is unmeasured.
