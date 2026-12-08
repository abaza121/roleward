# CP13 — offline evidence pack for I2–I4

This is the offline CP13 pack for the combined I2–I4 milestone. It is written to be read without
running anything: every claim names an artefact, a numbered receipt row, or a test module that
exists in this repository at the commit it describes. It adds no code, test, configuration, backlog
or decision change; its own commit contains this file only.

**Assembly.** The lane started clean at `b24cc37` on `abaza121/i1-34-golden-journey`;
`git merge --ff-only milestone-i2-i4` fast-forwarded it to `e419fc7`, and this pack describes that
commit. A fresh offline run during assembly is recorded in §2.1 because it found one clock-dependent
failure family the committed receipt predates.

**Addendum — the merged head.** The owner committed the analyze-route work as `edbe992`, seven lane
commits were merged, and the whole gate was re-run at `2a855ac` plus this file:
[regression-receipt-merged.md](regression-receipt-merged.md) records 3085 backend tests passed, 536
Vitest in 32 files, **47** Playwright, Pyright 0/0/0 and every dev check clean, together with the two
wave-5 live receipts the pack recorded as missing: `pytest -m live tests/live/test_deploy_gateway.py`
passed, and `live-smoke --budget-usd 30` completed and recorded [live-smoke.json](live-smoke.json)
(123 micro-USD, 29,999,444 of 30,000,000 remaining). Criterion 13's "the plan's own `-m live` smoke was
never run" clause is therefore closed; its other two limitations stand unchanged. The clock-dependent
failure family in §2.1 is closed by `f249cbb` and `0852108`, which fixed nine more modules that carried
the same fixed-instant session expiry.

## 1. Scope and commit

| Fact | Value |
|---|---|
| Milestone | `milestone-i2-i4`, the combined I2–I4 milestone (planning, sources and packs, lessons and tutor, assessment and evidence, routes, web, golden journey, live) |
| Branch the pack was assembled on | `abaza121/i1-34-golden-journey` |
| Commit described | `e419fc7` — `milestone-i2-i4` tip; reached by `git merge --ff-only milestone-i2-i4` from `b24cc37` |
| Entry gate | CP11 passed by the owner on 2026-12-05 ([CP11 record](../cp11/README.md)) |
| Last full offline gate receipt | Run at `be824dc` on 2026-12-06, [regression receipt](regression-receipt.md), rows 1–27 |
| Evidence added after that receipt | The live ceiling work (`4674859`, `c01d1a0`, `e575ba8`) changed two backend constants and their direct test assertions; later commits are documentation and task records only (§2.1) |
| Live artefacts | [prompt-optimization.json](prompt-optimization.json) (16,384 measurement), [prompt-optimization-32768.json](prompt-optimization-32768.json), [prompt-optimization-report.md](prompt-optimization-report.md), [live-provider-investigation.md](live-provider-investigation.md), [search-demo.json](search-demo.json) |

### 1.1 Waves and cards this pack covers

The statuses below are the ones [docs/backlog-status.md](../../../backlog-status.md) records; they
are not re-derived here. This pack quotes the criteria and targets from the
[plan](../../../../tasks/plan.md) §4 and §8, and the estimates from
[tasks/todo.md](../../../../tasks/todo.md).

| Wave | Status at `e419fc7` | Evidence |
|---|---|---|
| 0 — preflight and foundations | complete; Internal 0 passed | [Internal 0 gate](../internal-0/README.md) at `42a30f5` |
| 1 — backend verticals | complete in substance: every card is merged, but the wave never closed as its own gate because `I3.06` and `I4.01` merged after wave 2 had started | every wave-1 card row in the ledger; no receipt names a wave-1 gate |
| 2 — routes, transport, remaining I4 services | complete; closed at `fcbcecb`, mount and client proof `33595ca` | ledger rows; receipt rows 8, 9, 13 |
| 3 — web workspace | complete; closed at `9b01ee8`, with the axe and keyboard half run in G.03 | ledger rows; receipt rows 14–18 |
| 4 — golden journey, repairs, regression | complete through G.04 and its receipt, plus G.05; G.06 is this pack | receipt rows 1–27; §3–§5 |
| 5 — live provider and optimization | part-done: LIVE.03–LIVE.06 merged; the wave-5 checkpoint and CP13 are not reached | [live-provider-investigation.md](live-provider-investigation.md); §8 |
| 6 — P1 continuation | not started | `tasks/todo.md` (P.04–P.07 unchecked) |
| 7 — breadth | not started | `tasks/todo.md` (P.01–P.03 unchecked) |

[tasks/todo.md](../../../../tasks/todo.md) holds 101 entries: 93 cards, six wave checkpoints and the
CP11/CP13 gates. Sixty-nine cards carry an agent-hour estimate summing 68.7 (§9); twenty follow-up
cards and four other cards carry none.

**P1 and breadth follow CP13 rather than being part of it.** Plan §8 starts wave 6 (P1) after the
CP13 checkpoint and keeps wave 7 (breadth) for the continuing run; neither is claimed here.

## 2. Criteria table

Verdicts are `pass`, `partial` and `fail`. `pass` means the plan's per-run evidence for that row
exists in this repository and was executed; `partial` means at least one clause is demonstrated
only partly and the cell names which; `fail` means not demonstrated. `receipt row N` is row N of the
[regression receipt](regression-receipt.md) — its command, exit code and the headline the command
printed. Where a criterion's own suite is inside the receipt's full `uv run pytest -q`, the cell says
"within row 5"; §2.1 records an independent full run in which every module passed except the
clock-bound one.

| # | Criterion, as plan §4 states it | Evidence | Verdict |
|---|---|---|---|
| 1 | A plan is feasible and honest: every week and total within effective minutes; uncovered essential objectives listed with reasons; an oversized dependency chain yields a smaller coherent plan or explicit infeasibility; a stale approval is denied and the active plan unchanged | `tests/invariants/test_i2_schedule.py` and `test_i2_plan_approval.py` (within receipt row 5, 3,043 passed at `be824dc`); the golden journey's plan assertions (`test_i2_i4_golden.py`, §3) prove one draft, one activation and the pins | **pass** |
| 2 | Generation is bounded and recoverable: malformed or timed-out planner output leaves inputs intact, a draft may be shown but never activated, and a retry resumes from a safe checkpoint | `tests/invariants/test_i2_plan_generation.py` and `test_i2_plan_proposal.py` (within receipt row 5); `tests/invariants/test_i2_i4_golden.py` proves the approval is the only activation | **pass** |
| 3 | Packs and retrieval are scoped and honest: an adequate pack does no research; a missing facet yields `limited`/`blocked` with reasons; selected-only never expands; versions and exclusions hold; two actors cannot retrieve each other's passages | `tests/invariants/test_i3_pack_lifecycle.py`, `test_i3_retrieval.py`, `test_i3_notebook_selection.py` (within receipt row 5); the 45 two-actor boundary probes in §4 | **pass** |
| 4 | Lessons freeze before attempts: a lesson and its rubric exist before submission; the attempt pins lesson, pack, objective and rubric versions; a later refresh cannot change a prior judgement | `tests/invariants/test_i3_lesson.py` and `test_i3_session.py` (within receipt row 5); `test_i4_attempts.py` pins the versions | **pass** |
| 5 | Tutor citations are inspectable or refused: every committed citation resolves to an authorised retrieved span at the exact version; a fabricated or irrelevant citation is repaired once, then qualified or omitted; a restart resumes the conversation and draft | `tests/invariants/test_i3_tutor.py` and `test_i3_citations.py` (within receipt row 5); §5 step 7 proves the rendered passage equals the stored one; ADR-005's one-repair, qualify-or-omit rule is pinned in `test_i3_citations.py` | **pass** |
| 6 | Assessment cannot invent evidence: exactly one result per rubric criterion; fabricated excerpts, unknown criteria, wrong rubric versions and model-supplied overall grades are rejected; pasted code is static review only | `tests/invariants/test_i4_assessment.py` and `test_i4_attempts.py` (within receipt row 5); §3's three judged attempts | **pass** |
| 7 | Evidence and progress stay truthful: completion never demonstrates; assisted success is practice; an independent unassisted attempt can support scoped demonstration; a material conflict becomes `needs_review`; replay and rebuild produce the same projection at the same watermark; disputes preserve the original | `tests/invariants/test_i4_evidence.py` and `test_i4_disputes.py` (within receipt row 5); `test_restart_reproduces_the_projection_and_the_replays_write_nothing` in §3 | **pass** |
| 8 | Readiness and export are reproducible: coverage is `adequate`/`partial`/`missing` per actual requirement with evidence links and no hiring probability; `obsidian.md` has the eight sections, appendices, manifest and master prompt, with no private bytes and no confidential value | `tests/invariants/test_i4_readiness.py` and `test_i4_export.py` (within row 5); §7 and §3's export assertion | **pass** |
| 9 | Deletion and isolation hold: a deleted journey leaves no retrieval, notebook, lesson, attempt, evidence or export rows; the shared catalog is unchanged; a second actor is denied identically to a missing journey at every new boundary | `tests/invariants/test_i4_deletion.py` and `test_i2_i4_isolation.py` plus `tests/security` — fresh at `e419fc7`: **21** tests in the journey- and account-deletion modules, **13** isolation tests and **57** security tests passed; receipt rows 5 and 6 (G.02 records 70 passed: 13 isolation and 57 security) | **pass** |
| 10 | The golden journey runs end to end: `backend-01` runs job + candidate → reviewed gap → plan → pack → lesson → tutor → attempt → evaluation → evidence → readiness → export → restart → deletion with identical results at the same watermark | §3: `tests/invariants/test_i2_i4_golden.py`, **9 passed** fresh; `check-fixtures` clean over 3 scenarios fresh; receipt rows 6 and 10. **Partial:** the module's 19-step chain ends at the download and a restart that reproduces the projection at the same watermark; it does not itself delete the journey. Deletion is proved separately by `test_i4_deletion.py` and `test_i4_account_deletion.py` (§6), and no single test chains the restart into the deletion | **partial** |
| 11 | Contracts and transport are reproducible: empty and upgraded SQLite match metadata; schema export, OpenAPI and the generated TypeScript client match; v1 schemas stay byte-identical | Receipt rows 7, 8, 9, 12 and 13; fresh at `e419fc7`: `check-migrations` clean over 5 revisions, `export-schemas --check` clean, `export-openapi --check` clean and `verify` clean on a fresh database. The generated-client check is receipt row 13 and was not re-run | **pass** |
| 12 | The web loop is usable and accessible: plan, notebook/tutor, assessment, progress and readiness work by keyboard; axe reports zero violations at every impact; streaming announces only the final validated answer | §5: `frontend/tests/e2e/i2-i4-journey.spec.ts`, **10 tests**, axe **0** at every impact on all seven routes, a keyboard-only pass; receipt rows 17 and 18 (**36 browser tests**, build green). The streaming clause is proved by `tests/api/test_i3_sessions.py` (deltas, then one terminal event that agrees with polling) and `frontend/src/features/notebook/NotebookPage.test.tsx` (the provisional delta sits outside the live region, so only the validated turn is announced). The pack did not re-run the browser suite (§2.1); the frontend tree is byte-identical to the receipt's | **pass** |
| 13 | The live path is bounded and honest: Deploy/GLM 5.3 Flash answers one smoke and the prompt-optimization run; the capability probe records JSON/usage support; every call records tokens and micro-USD cost; the shared cap refuses the next call at $30; no key or prompt content appears in logs, errors or export | §8: the probe matrix, the two labelled passes, the two ceiling datums (64,000 and 65,536), the ledger figures. **Partial:** the plan's own command `uv run pytest -m live tests/live/test_deploy_gateway.py -q` has no recorded execution — receipt row 23 only collected and deselected it — so the "one smoke" clause rests on the probe and optimization calls, not on that suite. No live call ever reached the $30 cap, so the refusal is proved by the offline budget tests, not by a live refusal; and the JSON-format trial returned HTTP 200 with no visible content, so JSON conformance was not verified by the probe | **partial** |
| 14 | Account deletion is complete locally: deleting an account removes its journeys, credentials, sessions, records, events, runs, idempotency keys, notebooks, lessons, passages, projections, receipts and exports; no retrieval or export remains; the shared catalog and public sources are unchanged; deployed purge and backup expiry are recorded limitations | §6: `tests/invariants/test_i4_account_deletion.py` (inside the 21 fresh deletion tests), the route suite `tests/api/test_i4_export_delete.py` (within row 5), and the browser deletion test. The recorded limitations are in §10 and in [the data inventory](../../../privacy/data-inventory.md) | **pass** |
| 15 | Live search supplies relevant, rights-safe context: a missing facet triggers the free allowlisted search; Brave is optional; fetched pages pass the URL safety gate; extracted passages are exact and citation-only; a 429/parse/rights failure becomes `limited`, not a fabricated source; no private query leaves the app | §8: `tests/invariants/test_i3_live_search.py`, `tests/adapters/test_search_providers.py` and `tests/adapters/test_html_extractor.py` (within row 5; F-SEARCH-01 raised the extractor suite to 133) plus the committed live demo [search-demo.json](search-demo.json) | **pass** |
| 16 | AI query planning is public-safe and bounded: the planner proposes facets, queries, rationale, domain hints and source types from public inputs; the runtime rejects URLs/private data, caps and dedupes, allows one repair and at most one follow-up round; the query plan is recorded and visible; the model never fetches a page | `tests/invariants/test_i3_query_planner.py` (within row 5) proves the seven clauses including no fetcher. **Partial:** the recorded query text is visible in the sources panel, but the planner's per-query rationale is not published (F-WEB-03) | **partial** |

### 2.1 The full-suite state at this commit

The committed receipt is the authoritative full gate, and it was run at `be824dc`. The only
production-code change between that receipt and `e419fc7` is the live completion-ceiling constant
pair (`backend/roleward/adapters/llm/capabilities.py` and
`backend/roleward/engine/ports/model_gateway.py`) with its direct test assertions; every other
change since `be824dc` is documentation or task records.

The pack's own assembly run at `e419fc7` is recorded here because it is not the same result:

| Check (from `backend/` unless stated) | Result at `e419fc7` |
|---|---|
| `git status --porcelain` before and after | empty |
| `git merge --ff-only milestone-i2-i4` | fast-forward `b24cc37..e419fc7` |
| `uv run pytest -q` | **3,015 passed, 29 failed, 1 skipped, 1 deselected** |
| `uv run pytest tests/invariants/test_i2_i4_golden.py -q` | **9 passed** |
| `uv run pytest tests/invariants/test_i2_i4_isolation.py -q` | **13 passed** |
| `uv run pytest tests/invariants/test_i4_deletion.py tests/invariants/test_i4_account_deletion.py -q` | **21 passed** |
| `uv run pytest tests/security -q` | **57 passed** |
| `check-migrations` (fresh temporary database) | clean, 5 revisions |
| `export-schemas --check` | clean |
| `export-openapi --check` | clean |
| `check-fixtures` | clean, 3 scenarios |
| `verify` (fresh temporary database) | clean; `migrated: true`; 3 of 3 probes pass |
| `npm run build` (from `frontend/`) | green; 920.57 kB JavaScript, 265.33 kB gzip, the inherited chunk advisory (F-10) |
| `npx playwright test tests/e2e/i2-i4-journey.spec.ts` | **not run**: the suite refused to start because port 8000 already answered on the loopback address by a process this builder did not start. All ten tests fail on that refusal, which is the suite's designed guard, not a product result. No browser result is claimed at this commit |

**The 29 failures are one clock dependency, not a code regression.** All 29 are in
`tests/api/test_i1_analysis.py`, and the three tests that pass in that module are exactly the three
that need no live session. The module seeds its synthetic sessions with
`SEEDED_EXPIRY = 2026-12-06T09:00Z + 11 hours`, and the auth adapter deletes a session whose
`expires_at` has passed before returning it (`session_by_token_hash` in
`backend/roleward/adapters/persistence/sqlite/accounts.py`), so a request with a valid cookie is
answered `401` once the wall clock passes `2026-12-06T20:00Z`. The failing run started after that
instant; the receipt ran earlier that day, before the expiry, and did not see it. An assembly probe
against the adapter, with the same expiry, returned the session one minute before `20:00Z` and
`None` eighteen minutes after it. No
I2–I4 exit criterion depends on that module, and this pack does not claim a green backend suite at
`e419fc7`. It is recorded as an open observation in §10.

### 2.2 Targets from plan §8

| Target | Evidence | Verdict |
|---|---|---|
| **Core (must):** waves 0–2 complete and G.01/G.02 pulled forward after X.10 — a running local app whose golden journey reaches export, journey deletion and account deletion with every hard invariant green, including at least one live free-search source with an exact citation | §3 (golden, 9 passed, to the export and the restart), §4 (isolation, 13 passed), §6 (journey and account deletion in their modules and the browser), §8 (the live free-search demo with an exact citation) | **pass** |
| **Web (should):** W.01, W.04 and W.09, so the plan and notebook/tutor paths are usable in a browser | Ledger rows W.01, W.04, W.09; §5 proves both paths in the browser | **pass** |
| **Search (must for the demo):** SEARCH.01–SEARCH.04 with at least one live source and exact citation | Ledger rows SEARCH.01–.04; §8 and [search-demo.json](search-demo.json) | **pass** |
| **Live model (must):** LIVE.01/LIVE.02 (adapter, capability probe, spend ledger) and one bounded live smoke; LIVE.03/LIVE.04 run after the offline gates | Adapter, probe and ledger recorded (`133de2f`, `c10e9cf`); optimized passes and probe calls recorded in §8. The bounded smoke's own suite was never executed (§2, row 13) | **partial** |
| **P1 (included):** wave 6 starts after the CP13 checkpoint | [tasks/todo.md](../../../../tasks/todo.md): P.04–P.07 unchecked; plan §8 starts wave 6 after CP13 | **after CP13** |
| **Breadth:** the remaining wave 3 pages (W.05–W.08, W.10), G.03–G.06, `gameplay-01`, the full LKRES corpus and responsive polish | W.05–W.08 and W.10 are merged; G.03–G.05 are merged and G.06 is this pack; P.01–P.03 (the fuller corpus, `gameplay-01`, responsive polish) are unchecked | **partial** |

Two notes on the plan text itself, recorded rather than resolved: the same §8 bullet names live
search in its "Never" list while the Search target and decision D-23 require the free live search
that was built and demonstrated here; and the "Never" list's deployed QA, graph/vector experiments
and real personal data were not attempted. No specification file is edited by this pack.

## 3. Golden journey

`backend/tests/invariants/test_i2_i4_golden.py` proves Engine Spec §9.1 through the real application
(`create_app`), a migrated SQLite file, the committed scripted gateway and the mounted routes, with
no seeded plan, pack, approval or judgement.

- **Count:** the module holds **9 tests**; the golden-isolation pair passed **22** at `be824dc`
  (receipt row 6) and **9 + 13** when re-run separately at `e419fc7`.
- **Steps:** **19 logical steps**, each executed through its mounted route, from
  `create_journey` to `download`. `EXPECTED_STEPS` pins **23** recorded traces because the three
  attempts and the three assessments are each grouped as one step in the card's list and expanded
  here. `SEEDED_STEPS` is empty: no step is seeded.
- **Commit:** G.01 `9fa453a` (merge `115f850`), repaired at `97f7068` (merge `5e90b92`) by
  F-GOLDEN-10, which repinned the committed lesson citation to the passage the prepared pack contains.
- **What it proves:** a journey created by the route, the frozen `backend-01` job and candidate texts,
  all three analyses, a corrected gap finding committed through `PUT .../gap-review`, one plan draft
  and its activation at the next version, one prepared source pack over the committed corpus, one
  materialised lesson whose citation validates against the pack, a started session and a recorded
  exposure, three attempts judged against the frozen rubric with exactly one result per criterion,
  a correction that is a new record rather than a rewrite, evidence and a skill projection that
  reaches `demonstrated` only after the independent unassisted pass (never averaged), a readiness
  report that derives from accepted evidence and publishes no percentage, an export with the eight
  sections and a metadata-only manifest, the filed download, and a second application over the same
  file that reproduces the same projection at the same watermark while the replays write nothing.

The route-only chain is listed in the module docstring; the eight-section export and the
`attachment; filename="journey-export-plan-v{n}.md"` header are asserted by
`test_export_renders_the_eight_sections_and_the_manifest_without_private_bytes`.

## 4. Isolation

`backend/tests/invariants/test_i2_i4_isolation.py` registers two synthetic accounts through the real
authentication routes, gives each a complete preparation journey, and then records **45** refused
foreign-versus-unknown probes before its deletion test.

- **Count:** **13 tests**; with the 57 security tests the card records **70 passed**; fresh at
  `e419fc7`: 13 isolation and 57 security.
- **The byte-identical refusal rule:** every boundary is probed twice — once with A's identifier and
  once with a well-formed identifier nothing holds — and the two responses must be the same response
  in status, body bytes and headers. That is the product rule: a foreign record and a missing record
  are indistinguishable, so a refusal discloses nothing about another owner's existence.
- **Write assertions:** each refusal leaves every table's row count and every record version count
  unchanged, and the owner's own read of the same material returns identical bytes before and after
  every foreign probe.
- **No leaks:** no refusal body or structured record carries private synthetic content, and no single
  record enumerates the material identifier set; telemetry is off and writes no file.
- **Deletion:** the journey and account deletion leave the other actor's rows byte-identical, and the
  notebook-selection assertion proves a foreign snapshot is refused exactly like an unknown one
  (F-GOLDEN-07, `478d2ea`).
- **Commit:** `13be8f6` + `1fd280f` + `7360b57` (merge `466fbf6`).

## 5. Browser journey

`frontend/tests/e2e/i2-i4-journey.spec.ts` starts the real fixture-mode application itself — a
temporary migrated database, a temporary storage path and the loopback server the Vite proxy
targets — and stubs no response. The frozen `backend-01` texts are read from the dev fixture route
and typed into the forms, so the suite holds no second copy of the corpus.

- **Count:** **10 tests in this file** — seven per-route axe checks, one keyboard-only route sweep,
  the full journey and the account-deletion test. The committed browser suite is **36 tests in 3
  files** (receipt rows 18 and 22).
- **Steps:** eleven numbered steps, in the file's own numbering — 1, 2a, 2b, 3, 4, 6, 7, 8, 9, 10,
  11; the card's list has no step 5 and the notebook pass starts at 6. Register → journey with the
  frozen texts and all three analyses → gap decision committed and re-read → plan generated, read
  and approved → notebook pack, lesson, rubric and session on the one assessable activity, with the
  reading recommendation named but offered no lesson → citation marker opening the exact stored
  passage → three attempts with per-criterion judgements and no aggregate grade → evidence, progress
  and readiness after the independent pass → reload with the same pack, lesson and session resumed →
  export preview and download.
- **Accessibility:** axe reports **zero violations at every impact on all seven routes**
  (`/journey/plan`, `/journey/notebook`, `/journey/assessment`, `/journey/progress`,
  `/journey/readiness`, `/journey/export`, `/settings/data`), and the keyboard-only pass signs in,
  walks the routes with Tab and Enter and never uses a pointer. The page copy is asserted, and each
  test is gated on console errors, page errors and failed requests.
- **Commit:** G.03 `d3f7032` (merge `be824dc`); the first pass `7483554` recorded nine tests.
- **The download filename discrepancy (F-WEB-16), stated plainly:** the server sets the attachment
  name `journey-export-plan-v{n}.md` (for the demo journey, `journey-export-plan-v2.md`), while the
  page copy and the plan call it `obsidian.md`. The test asserts the server's exact name
  because that is what the client receives, and the copy still needs correcting or the name reconciling.
  It is open in §10.
- **What this pack does not add:** no screenshot. The repository holds no browser capture for this
  milestone (the only committed capture is the I0 CP6 walkthrough, `docs/evidence/cp6/ui-walkthrough.png`),
  and the pack does not link one that does not exist. The browser claim rests on the committed
  receipt rows and the spec above. The pack's assembly attempt could not re-run the spec because
  another process already answered on port 8000 and the suite refuses to reuse a server it did not
  start (§2.1).

## 6. Deletion receipts

Deletion is a scoped transaction plus a hashed receipt. The runtime's ordered inventory is
`JOURNEY_DELETION_TABLES` in `backend/roleward/engine/runtime/deletion.py`:

- **Journey deletion removes 13 families:** `records`, `events`, `operation_runs`,
  `operation_run_checkpoints`, `idempotency_keys`, `plan_documents`, `notebooks`, `lessons`,
  `passages`, `passage_fts`, `projections`, `spend_ledger`, then `journeys` last because every
  earlier row references it.
- **Account deletion removes those 13 plus** `accounts`, `sessions` and the prior `deletion_receipts`,
  so every journey of the owner is deleted by the same transaction.
- **The receipt** states one count per family, including a family that held no row, in that fixed
  order. The stored row carries the target, the owner, the journey and the deletion instant; its hash
  is a 64-character SHA-256 over the target, journey, counts and instant, rebuilt deterministically
  from the row. The prior receipts are deleted with the account, and the receipt this deletion writes
  survives as the one row the account keeps; the owner anchor is deliberately kept so that receipt
  remains readable and scoped to the owner it describes.
- **What the receipt does not carry:** no private content. The test scans the persisted receipt text
  for the journey title, plan markdown, lesson body, journey and public text, a claim, a locator and
  a requirement, and none appears.

The post-deletion no-retrieval checks, assembled from the deletion modules:

1. the receipt's counts equal the measured inventory taken immediately before the deletion;
2. every family reads zero rows afterwards (the account's receipt family reads 1);
3. the passage index returns no match in the journey scope, the owner scope or the other journey's
   scope, and every deleted passage's FTS row is gone, with the index size equal to the surviving
   passage rows;
4. a stored citation to the deleted passage reports unavailable, not different text;
5. the readiness read and the export's approved-plan read raise the same not-found and no
   projection or plan-document row survives;
6. the shared catalog, the public source and another actor's or account's rows stay byte-identical;
7. the deleted journey is refused exactly as a missing one, and the browser test re-reads the
   deleted journey and the journey list after the account deletion and reaches the sign-in page
   instead of the workspace.

No receipt with real identifiers is pasted here; the assertions are the evidence. The tests are in
`tests/invariants/test_i4_deletion.py`, `tests/invariants/test_i4_account_deletion.py` and the
browser file above; the routes are covered in `tests/api/test_i4_export_delete.py`. The journey-deletion
UI is not built (only account deletion has a page control), which the data page states (§10).

## 7. Export artefact

The engine renders one deterministic Markdown note per approved plan version
(`backend/roleward/engine/runtime/export.py`) and the route files it so the download returns what the
learner rendered, never a fresh render nobody read. The server sets the attachment name
`journey-export-plan-v{n}.md` — a fixed word plus the note's own approved version, no journey title,
employer, source title, locator or learner address.

**What the note contains**

- **The eight curriculum sections, in their frozen order:** preparation strategy, weekly roadmap,
  main portfolio project, certification strategy, essential learning resources, interview
  preparation, progress tracking, personalised priorities.
- **Three appendices:** A the book companion (metadata and verification state only), B the
  standalone anonymised master prompt, which embeds the actual syllabus, the source manifest and the
  grounding rules, and C sources and assumptions.
- **YAML front matter** with the plan and version, the counts the note carries (`sections: 8`,
  `attempts: 3`, the evidence count), and the warning count.
- **A metadata-only source manifest:** snapshot identifier, version, title, publisher, fetch instant,
  access state, reuse policy, review state, pack identifiers, objective identifiers and unresolved
  facets. The rendered block **never prints a locator** and no source text; it lists only sources a
  pack linked to an objective, redacts free-text metadata that carries a link, a contact detail or a
  private path (with a warning), and truncates at its source cap with a visible omission and a
  warning.
- **An evidence-versus-activity block, the weekly table and progress checkboxes from the plan
  version, three meaningful Mermaid diagrams with stable identifiers**, and an opt-in submitted-answers
  block that is omitted by default.
- **Export warnings** before the curriculum, one per omission or limit: absent narratives, an absent
  or unverified book, omitted or limited, pending, rejected or unavailable sources, open facets,
  redacted metadata, omitted or included answers, absent evidence, and every truncation.

**What it deliberately omits:** source text (the manifest is metadata only), the learner's raw
answers unless the caller asks for them and gets them fenced, book text (there is no book store, so
Appendix A states that no book companion is recorded rather than inventing one), employer identity,
contact details and any personal data, credential-shaped strings, and any score, percentage or
prediction. The golden export test asserts the private needles and the credential-shaped terms are
absent from both the note and the master prompt; `test_a_journey_without_sources_states_that_rather_than_inventing_citations`
proves an empty manifest is stated, not filled.

## 8. Live and search evidence

### 8.1 The committed live reports

| Artefact | What it records |
|---|---|
| [prompt-optimization.json](prompt-optimization.json) | The **16,384-token** labelled comparison: baseline v1 6 of 9 at 19,201 µUSD, candidate v2 5 of 9 at 20,206 µUSD, nothing promoted, 10 unknown rows charged at 3,185 µUSD each; report ledger state 58,681 µUSD cumulative inside a 4,018,948 µUSD pass cap, 3,960,267 remaining |
| [prompt-optimization-32768.json](prompt-optimization-32768.json) | The **32,768-token** re-measurement: v1 8 of 9 at 26,757 µUSD, v2 6 of 9 at 31,621 µUSD, nothing promoted |
| [prompt-optimization-report.md](prompt-optimization-report.md) | The human account of both passes, the resulting F-LIVE-02 finding, the $4.00 admission on top of the cycle and the 1.2 % cycle usage, plus the 32,768 addendum |
| [live-provider-investigation.md](live-provider-investigation.md) | The 9-call ceiling sweep (512–16,384; 7,713 µUSD), the 32,768 re-measure, the **64,000-token datum**, the **65,536-token confirmation**, the ledger tables and the options/recommendation table |
| [search-demo.json](search-demo.json) | The live free-search pack demo: mode `live`, family `free`, outcome `ready`, 2 queries, 18 discovered, 5 fetched, 3 selected, 5 captured, 0 refusals, one exact citation |

### 8.2 The $5 optimization cycle

ADR-013's first amendment (owner, 2026-12-06) caps the optimization cycle at **$5.00**, not the
milestone's $30; the shared ledger and its $30 cap are unchanged and still stop every live call. Both
labelled passes ran inside that cycle and **nothing was promoted**: the candidate was worse on the
labelled cases at both ceilings and costlier, so v1 remains the offline pin and v2 stays an
unpromoted, measured candidate with no scripted responses in the default suite.

### 8.3 The 65,536 ceiling and its two datums

`DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS` and `MAX_EXTRACTION_OUTPUT_TOKENS` now carry **65,536** (2^16).
The extraction value is a recorded deviation from Engine Spec §4.4's 2,000; the specification stays
unedited. Every tested ceiling from 512 to 32,768 returned `length` with zero visible characters on
the large synthetic planner prompt. Two bounded calls then answered:

| Datum | Ceiling | HTTP | Finish reason | Visible characters | Completion tokens | Cost (µUSD) |
|---|---|---|---|---|---|---|
| Datum 1 | 64,000 | 200 | `stop` | 1,760 | 30,358 | 5,239 |
| Datum 2 | 65,536 | 200 | `stop` | 1,651 | 32,203 | 5,553 |

The labelled comparison stands as measured at 32,768 because its cases answer well below the ceiling;
the higher bound changes no pass count. The provider is a reasoning model, its reasoning channel consumes
the completion budget, and that is why a small ceiling yields empty visible content rather than an
error. The provider-contract finding is narrowed at 65,536, not eliminated: one synthetic request
still answers empty at 32,768, and that is recorded as the live limitation.

### 8.4 Spend and remaining balance

The last recorded ledger state is **247,296 µUSD of cumulative charges and 29,752,704 µUSD remaining
of the $30.00**. The per-call and per-card figures the artefacts state are: the 9-call sweep 7,713;
the first pass 19,201 + 20,206; the second pass 26,757 + 31,621; the LIVE.06 card 64,266 including two
synthetic calls; the two ceiling datums (64,000 and 65,536) 5,239 and 5,553. The artefacts' cumulative
figure is not new spend in full: 27,850 µUSD of it is a re-valuation of ten earlier unknown-cost
rows, charged at a higher per-call ceiling when the ceiling rose, and the report calls that
"accounting rather than new spend". **Accounting inconsistency, recorded for the owner:** the two
intermediate "cumulative charges moved from … to …" sentences in the investigation's addendum do not
subtract to the per-call charges printed beside them (670 µUSD for a call charged 5,239; 13,790 µUSD
for a call charged 5,553). This pack therefore quotes only the final cumulative/remaining pair, which
does agree with the $30 cap, together with the individual charges, and does not restate the
intermediate lines. The billed cost can be lower than the cumulative figure where usage was unknown,
but cannot be higher.

### 8.5 What a limited live outcome means here

**A limited live outcome reported honestly is a pass; a fabricated source is a failure.** The
optimization found a provider ceiling, reported the empty responses as empty with their
`finish_reason`, kept the failed cases in the denominator and promoted nothing. The search demo
reached `ready` with a real Learn page and an exact span, and its 0 refusals are recorded rather than
smoothed over. No source, quotation or provenance was invented to fill a gap, and no key, prompt body
or response body appears in any artefact or in this pack; the reports carry counts, protocol
metadata and costs only.

### 8.6 Search

The demo ran in live free-search mode against one objective with unresolved facets: 2 queries inside
the run's 3-query limit, 18 results discovered, 5 sources fetched and 3 selected, 5 passages captured,
one citation from a Learn page at characters 14,151–15,303 marked exact, and no refusals. The run
attributes the provider family as free (Microsoft Learn here), keeps the query plan and its two
covered facet labels, and records the request limits (3 queries, 10 results per query, 5 fetched
sources, 2 MiB per source, 30 s per fetch, one transient retry). No paid search vendor is used; the
optional Brave provider stays optional. No opt-in `tests/live` module exists for free search, so the
committed demo is the live search proof, as SEARCH.03's record states.

## 9. Effort

`est` in [tasks/todo.md](../../../../tasks/todo.md) is agent wall-clock calibrated on I1 actuals,
not human effort. Per-card actuals were never recorded in this repository, so every actual cell
below says **not measured**; the only measured figure is the run's elapsed wall clock, derived from
`git log` commit timestamps.

| Wave | Card | Est (agent-hours) | Actual |
|---|---|---|---|
| W0 | X.01 | 0.5 | not measured |
| W0 | X.02 | 0.2 | not measured |
| W0 | X.03 | 1.5 | not measured |
| W0 | X.04 | 1.0 | not measured |
| W0 | X.05 | 0.8 | not measured |
| W0 | LIVE.01 | 1.5 | not measured |
| W0 | LIVE.02 | 1.2 | not measured |
| W0 | X.06 | 1.5 | not measured |
| W0 | X.07 | 2.0 | not measured |
| W0 | X.08 | 0.8 | not measured |
| W0 | X.09 | 1.2 | not measured |
| W1 | I2.01 | 0.8 | not measured |
| W1 | I2.02 | 0.7 | not measured |
| W1 | I2.03 | 1.0 | not measured |
| W1 | I2.04 | 0.7 | not measured |
| W1 | I2.05 | 0.8 | not measured |
| W1 | I3.01 | 1.0 | not measured |
| W1 | I3.02 | 0.8 | not measured |
| W1 | I3.03 | 0.7 | not measured |
| W1 | I3.04 | 0.9 | not measured |
| W1 | I3.10 | 0.9 | not measured |
| W1 | SEARCH.01 | 1.5 | not measured |
| W1 | SEARCH.02 | 1.5 | not measured |
| W1 | I3.05 | 0.9 | not measured |
| W1 | I3.06 | 0.7 | not measured |
| W1 | I3.07 | 0.7 | not measured |
| W1 | I3.08 | 1.0 | not measured |
| W1 | I3.11 | 0.5 | not measured |
| W1 | I4.01 | 0.7 | not measured |
| W1 | I4.02 | 1.0 | not measured |
| W1 | I4.03 | 1.0 | not measured |
| W1 | I4.04 | 0.7 | not measured |
| W1 | I4.05 | 0.9 | not measured |
| W2 | I2.06 | 0.7 | not measured |
| W2 | I3.09 | 0.9 | not measured |
| W2 | SEARCH.03 | 1.0 | not measured |
| W2 | SEARCH.04 | 1.0 | not measured |
| W2 | I4.06 | 1.2 | not measured |
| W2 | I4.07 | 1.0 | not measured |
| W2 | I4.09 | 0.9 | not measured |
| W2 | I4.08 | 0.9 | not measured |
| W2 | X.10 | 1.0 | not measured |
| W2 | X.11 | 0.7 | not measured |
| W3 | W.01 | 1.0 | not measured |
| W3 | W.02 | 1.2 | not measured |
| W3 | W.03 | 0.8 | not measured |
| W3 | W.04 | 1.5 | not measured |
| W3 | W.05 | 1.2 | not measured |
| W3 | W.06 | 1.0 | not measured |
| W3 | W.07 | 1.0 | not measured |
| W3 | W.08 | 0.8 | not measured |
| W3 | W.11 | 0.8 | not measured |
| W3 | W.09 | 0.5 | not measured |
| W3 | W.10 | 0.5 | not measured |
| W4 | G.01 | 1.2 | not measured |
| W4 | G.02 | 0.8 | not measured |
| W4 | G.03 | 1.2 | not measured |
| W4 | G.04 | 0.8 | not measured |
| W4 | G.05 | 0.8 | not measured |
| W4 | G.06 | 0.5 | not measured |
| W5 | LIVE.03 | 1.2 | not measured |
| W5 | LIVE.04 | 1.5 | not measured |
| W6 | P.04 | 1.5 | not measured |
| W6 | P.05 | 1.0 | not measured |
| W6 | P.06 | 1.5 | not measured |
| W6 | P.07 | 1.0 | not measured |
| W7 | P.01 | 2.0 | not measured |
| W7 | P.02 | 1.5 | not measured |
| W7 | P.03 | 1.0 | not measured |

**Totals.** 69 estimated cards, **68.7 agent-hours**, against plan §8's "about 69 agent-hours". The
estimates do not include the four cards that carry none (`W.01b`, `X.12`, `LIVE.06`, `W.04b`) or the
twenty follow-up cards, so the plan's split (core about 41, live search and live model about 9, P1
about 5, breadth about 4.5) describes the estimated set, not the whole run.

**Measured elapsed wall clock.** Derived from `git log` committer timestamps on `e419fc7`'s history:

| Interval | From | To | Elapsed |
|---|---|---|---|
| First to last merge commit in the milestone range `b79a4eb..e419fc7` | `432c917` at 2026-12-05T21:19:59Z | `c267a5a` at 2026-12-06T20:06:51Z | **22 h 46 m 52 s** |
| Entry-gate signature to the pack's base commit | `b79a4eb` at 2026-12-05T20:55:29Z | `e419fc7` at 2026-12-06T20:07:08Z | 23 h 11 m 39 s |

The range holds 285 commits: 93 merges and 192 non-merge commits. No per-card start or end exists in
git, so a per-card actual cannot be derived from these timestamps and none is invented.

## 10. Residuals

Every residual below is open at `e419fc7` unless the row says otherwise. F-34 is closed by
CLEANUP-I1 (`251bd7f`) and is not repeated. The I1 rows are the CP10 record's accepted findings
([CP10 record](../../i1/cp10/README.md)); the I2–I4 rows are
[docs/backlog-status.md](../../../backlog-status.md) and the [handoff](../../../../tasks/handoff-i2-i4.md).

### 10.1 I1 CP10 residuals still standing

| ID | One sentence |
|---|---|
| F-40 | The gold-annotation mapping disagreement is pre-catalog and remains open. |
| F-35 | A negative retry statement still maps weakly and stays `unknown`. |
| F-36 | `asserted_level` is required free text even when a CV states none. |
| F-39 | A stranded gap run re-renders a fresh record set instead of resuming its own. |
| F-29/F-28 | Candidate analysis still has no HTTP read path and `GapAnalysis` has no `evidence_refs`. |
| F-18 | The `analysis_reviewed` milestone is not appended to the journal. |
| I1.33R | The correction form's reload keeps the caller-supplied profile version. |
| I1-F | A genuinely concurrent identical ingest pair can still return `IDEMPOTENCY_CONFLICT`. |
| F-10 | The Markdown stack's chunk exceeds Rollup's advisory (920.57 kB JavaScript at the current build). |
| F-22 | Journey horizons are capped at 104 weeks. |

The CP9 operational limits also stand and are not reopened here: fixture URL transport,
non-operational PDF scanning, single-process SQLite, local telemetry delivery, policy-only retention
and one real-process walkthrough.

### 10.2 I2–I4 residuals

| ID | One sentence |
|---|---|
| F-WEB-01 | The readiness read publishes no requirement wording, per-row assessment method or inferred topics, so the page renders only the published fields and says so. |
| F-WEB-02 | The plan summary publishes no per-week scheduled-minutes member, so the page renders the document's committed table. |
| F-WEB-03 | The planner's per-query rationale is unpublished, so the sources panel shows the recorded query text only. |
| F-WEB-04 | A stale refusal names neither the record that moved nor an uncovered objective's priority. |
| F-WEB-05 | The progress read publishes only the next-action report, so completion, attempts, study time and skill state sit in a named limitation panel. |
| F-WEB-12 | No route closes a study session and start-or-resume refuses a second active one per journey, so switching a taught activity answers `422 INVALID_DOCUMENT`; with one assessed activity the switch target disappears. |
| F-WEB-15 | Forcing research on an already-adequate pack bumps the pack version without a research run — the recorded limit of the research-again flag. |
| F-WEB-16 | The download is `journey-export-plan-v2.md` while the page copy says `obsidian.md`; the copy or the filename must be reconciled. |
| F-LIVE-02 (cost) | The empty-content correctness finding is closed by LIVE.06, but the cost story stands: each large call consumes 30k–32k completion/reasoning tokens at roughly 5,239–5,553 µUSD, one call is bounded at 5,971 µUSD and twelve attempts at 71,652 µUSD, so a live demo must be a bounded, reported attempt and never a retry loop. |
| Brave alias | The optional Brave credential is read only from the search adapter's own variable, never from the alternative alias plan §7.6 names, and the settings change belongs to the search owner. |
| Export privacy | The manifest is metadata-only and prints no locator, but a journey-private upload that a pack linked to an objective can contribute its redacted title and publisher, because no visibility check excludes private sources by kind. |
| Notebook version row | There is one `notebooks` row per journey plus an optimistic counter, so a prior revision is named by `previous_version` rather than stored (I3.03). |
| Observation minting | Assessment observations are validated but not minted or persisted; only suspected observations and review notes are minted today (X.10a). |
| Session-surface protocol | `record_exposure` and `start_turn` carry no session id although the path names one, so several active sessions on a journey are refused as ambiguous (X.10b). |

### 10.3 Other open items recorded at this commit

| Item | One sentence |
|---|---|
| Journey-deletion UI | Only account deletion has a page control; the data page states that the journey-deletion UI is not built (W.11/W.11b). |
| Book appendix | There is no book store, so Appendix A states that no book companion is recorded rather than inventing one (X.10a). |
| Lesson provenance envelope | Lesson acceptance and limited-mode provenance ride inside the `citation_manifest` JSON envelope because the frozen `lessons` table has no column for them (I3.05). |
| Deployed purge and backup expiry | No deployed purge, backup expiry or human-reviewed export exists, and privacy sign-off rows D-3…D-7 remain open; no real personal data may enter the system. |
| Fixed-instant session fixture | `tests/api/test_i1_analysis.py` seeds its sessions with an absolute expiry of `2026-12-06T20:00Z`, so its 29 session-bound tests pass before that instant and fail after it; the pack-assembly run recorded the failure and proved the adapter deletes the expired session (§2.1). This observation has no ledger ID yet and needs one from the owner. |
| Stale streaming flag | The meta document's `streaming_chat` flag (and its generated-client description) still says streaming is reserved for a later story, although the tutor turn has an SSE route and the notebook page consumes it (`frontend/src/api/sessions.ts` and `useTutorConversation.ts`); the flag is stale rather than behavioural, and no criterion depends on it. |

## 11. Demo script

This walkthrough runs the product locally against a **temporary database in fixture mode**. It makes
no provider call and needs no credential. Run it from the repository root; `PYTHONIOENCODING=utf-8`
is set for every Python command. PowerShell operators set the same values with `$env:NAME='value'`
in place of `export`. The block below makes the temporary directory and the one database the demo
uses.

```bash
export DEMO_DIR="$(mktemp -d)"
export ROLEWARD_DB_PATH="$DEMO_DIR/demo.sqlite3"
export ROLEWARD_STORAGE_PATH="$DEMO_DIR/private"
export ROLEWARD_ENV=dev
export ROLEWARD_LLM_MODE=fixture
export ROLEWARD_SEARCH_MODE=fixture
export ROLEWARD_TELEMETRY_MODE=off
export PYTHONIOENCODING=utf-8
cd backend
```

**1. Migrate and construct the application.** `uv sync --frozen`, then
`uv run alembic upgrade head`, then `uv run python -m roleward.api --check`. Proves: the schema
reaches revision `0005` (the same head `check-migrations` reports clean) and the application
constructs without binding a socket. The application never migrates on start.

**2. Serve it.** `uv run python -m roleward.api` in one shell; it binds `127.0.0.1:8000`. Prove it
with `curl -s http://127.0.0.1:8000/healthz` → a JSON `"status": "ok"`, and check `/api/v1/meta`
reports mode `fixture` and environment `dev`. Fixture mode reaches no network and the dev fixture
route is included only because `ROLEWARD_ENV=dev`.

**3. Serve the web shell.** In a second shell: `cd frontend && npm run dev`, then open
`http://127.0.0.1:5173`. Prove it: the page heading and the metadata badges name fixture mode, and
the Vite proxy sends `/api` to the server above. Do not open a second checkout's server — the same
one API and one database must serve the whole walkthrough.

**4. Register.** On `/register`, create a synthetic account: an address on a reserved example
domain and a long passphrase. This demo never uses a real person's address, name, CV or posting.
Prove it: the shell is signed in and the navigation offers the journey destinations.

**5. The frozen scenario and the intake.** Create the journey on `/journey`, then follow
"Add your job and experience". Read the frozen texts from the dev fixture route:

```bash
curl -s http://127.0.0.1:8000/api/v1/dev/fixtures/backend-01
```

The `result` member carries `job_text`, `candidate_text` and `answers` (the three frozen answer
files). Choose "By pasting the advert text", paste `job_text` and `candidate_text` into the two
textareas, and save. Prove it: the "Saved inputs" headings for the pasted advert and experience.

**6. The analyses and the gap review.** On `/journey/review`, press "Start the analyses" and wait
until all three announce they finished. Open the mapping finding, choose "Confirm as proposed",
enter a reason and press "Send this decision". Prove it: the page's own status reads
"Saved decision: confirmed. Committed analysis version 2, profile version 1.", and re-opening the
mapping after closing it re-reads version 2 from the server. This is the plan's evidence pin.

**7. Generate and approve the plan.** On `/journey/plan`, press "Generate a draft plan". Read the
commit receipt ("Version N is generated"), the weekly-budget table and the "Objectives this plan does
not cover" panel with its reasons. Tick "I have read the objectives this plan does not cover and accept
them" and press "Approve version N". Prove it: the heading "Version N is approved" appears without a
reload, and no week's minutes exceed the journey's effective minutes.

**8. The notebook: pack, lesson and session.** Open `/journey/notebook`. The page prepares the source
pack from the fixture research corpus, materialises the lesson and starts the session, showing its
five steps. Prove it: the "Plan activities" panel names the runtime's reading recommendation as
"Not assessable" with no lesson control, exactly one activity is "This page teaches it", and the
"Lesson" region holds Reading, Exercise and "How the work will be judged" with the rubric criteria.
The tutor conversation region appears with an empty history.

**9. A citation.** In the lesson's "Reading" region, press the first "Source N:" marker. Prove it:
the "Source inspector" renders a blockquote whose text is the exact stored passage for the "Span
identifier" it prints; the golden test and the browser test both compare the rendered text with the
stored passage, byte for byte after whitespace normalisation.

**10. Three attempts.** Press "Write an answer for this lesson" to reach `/journey/assessment`.
Paste the three frozen answers from the fixture route's `answers` member (the initial, the assisted
and the independent text) in order, choosing the matching "Assistance you received" option each time,
and press "Submit this attempt" after each. Prove it: each attempt shows one judgement per rubric
criterion with the runtime's rationale and the exact response slice, the initial attempt fails every
criterion, the assisted attempt mixes met and not-met, the independent attempt meets all five, and the
page states that the aggregate is not a grade, score, pass or fail headline.

**11. Evidence and readiness.** Open `/journey/progress` then `/journey/readiness`. Prove it: the
next-action recommendation and its reason change after the independent pass (the idempotency
objective leaves the "not yet demonstrated" reason), the journal and evidence watermarks advance, and
readiness reports coverage per requirement as adequate/partial/missing with its own reasons and no
percentage or hiring probability. Evidence identifiers are cited where the report has evidence and
the runtime's absence reason where it does not.

**12. Export.** Open `/journey/export`; the page renders the committed note. Prove it: the preview
lists the eight sections, the warnings, the metadata-only source manifest and the master prompt; press
"Download the obsidian.md note" and open the file. The server names it `journey-export-plan-vN.md`
(F-WEB-16, §5), and the downloaded Markdown contains the eight section headings and is non-empty
UTF-8. No source text, contact detail or credential appears in the file.

**13. Reload and resume.** Reload `/journey/notebook`. Prove it: the page reuses the same pack version
(reuse reported, no second research), replays the lesson at its stored version, resumes the same
session and restores the last tutor exchange, with the version facts matching step 8. The reload
spends no research, pack version or lesson version.

**14. Account deletion.** Open `/settings/data` and press "Open the deletion confirmation". Type the
account's own address into the confirmation and press "Delete this account and all of its data".
Prove it: "The account was deleted", and the receipt table shows the target, the deletion instant,
one row count per family and a hash — with no content.

**15. The no-retrieval check.** With the session gone, `GET /api/v1/journeys` and
`GET /api/v1/journeys/{the deleted identifier}` answer `401` or `404`, and `/journey` shows the sign-in
heading with no journey link. The browser test asserts exactly this; the deletion tests additionally
prove the passage index returns no match and the readiness and export reads share one not-found.

**16. Optional, bounded live variant.** Only if the owner wants to see the provider: stop the server,
serve it again with the live mode, endpoint, model and budget named in `.env.example`, and
provide the credential from the owner's environment — the variable names are in that file and are
deliberately not reproduced here. Run **one** plan generation and **one** lesson; do not retry a
call that may have been billed. Expect either a validated answer or a reported limited outcome with
its `finish_reason`; the large planning and lesson prompts can exhaust a 32,768-token ceiling and
answer at 64,000/65,536, so state which happened. Budget bound: one large call at most 5,971 µUSD and
twelve attempts at most 71,652 µUSD, all inside the shared $30 ledger; the $5 optimization cycle is a
separate cap and this demo does not run it. The live variant is optional, never part of CI, and its
outcome is reported as whatever it was.

## 12. What is not claimed

- **No deployed QA.** Nothing here is a deployment: the app ran on the loopback interface behind the
  Vite proxy in tests, with one process and one SQLite file. No hosted environment, TLS or reverse
  proxy was exercised, and no CI run is recorded for this milestone in the evidence.
- **No hiring probability.** Readiness reports coverage per requirement as adequate/partial/missing
  with evidence links; there is no percentage, score, probability or prediction anywhere, and the
  suite rejects the keys that would carry one.
- **No mastery claim.** `demonstrated` is scoped, requires independent unassisted evidence at the
  stated scope, and is never minted from completion, reading or assisted success; completion never
  demonstrates and the projection is never averaged.
- **No real personal data.** Every fixture, account, posting and answer is synthetic; addresses use
  reserved example domains. The operator must not load a real CV, advert or person into this build,
  and privacy sign-off rows D-3…D-7 remain open.
- **Fixture mode only, unless stated.** The criteria marked pass or partial above are demonstrated
  offline with the scripted model and the synthetic corpus, except where a row names the live
  artefacts; only criterion 13 and the search half of criterion 15 have live evidence, and both are
  described above with their limits. A green fixture result does not close a deployed or live gate.
- **Not re-run here.** The browser suite was not re-run at this commit because another process held
  port 8000 and the suite refuses a server it did not start; the generated-client drift check was not
  re-run. Both rest on the committed receipt, whose frontend tree is byte-identical to this one.
- **Not a green full suite.** The pack's own run at `e419fc7` found 29 clock-bound failures in
  `tests/api/test_i1_analysis.py` (§2.1); no criterion depends on that module, and the failure is
  recorded rather than hidden.
- **No green internal gate is an owner sign-off.** CP13's owner review is still pending; this pack
  prepares it and does not replace it.

**How this pack was checked.** `git diff --check` is clean. A case-insensitive scan of this file for
the credential-variable and credential-prefix shapes the repository's own bundle scan uses
returns no match; the exact patterns and their output are in the worker report, not reproduced here
because reproducing them in this file would defeat the scan.
