# CP9 gap and provenance pre-review — input to the owner gate

Reviewer: Orca read-only review worker (`task_bdd6fb7dd0f9`) on lane A.
Date: 2026-12-05. Base: `2b20432` (before I1.30 mounted the routes). No repository file was written.

This is input to CP9, not the gate. Findings and fixes are tracked in the backlog.

---

# CP9 gap and provenance pre-review — memo to the coordinator

Reviewer: Orca read-only review worker, `task_bdd6fb7dd0f9`.
Lane A worktree `C:/Users/abaza/orca/workspaces/roleward/oystercatcher`, branch
`abaza121/i1-31-candidate-mappings`, tree identical to `milestone-I1` at `2b20432`
(`git diff --stat milestone-I1..HEAD` empty, `git status --short` empty before and after the review).
No repository file was created, modified or committed. Everything below ran offline; no network, no
credentials, no provider call.

Dependencies reviewed: I1.22 (`1e4feff`/merge `f5d20d9`), I1.24 (`045fcad`, `698a091`), I1.27
(`138965c`, `f77344f`), I1.28 (`f2a22d8`, `a03f873`), I1.31 (`a8d8c87`, `2b20432`). I1.23 was already
merged; I1.30 is **not** in the tree.

## Evidence actually run

| Evidence | Result |
|---|---|
| `pytest tests/invariants/test_i1_gap_analysis.py tests/contract/test_i1_gap_record.py -q` | 119 passed |
| `pytest tests/invariants/test_i1_review_versions.py -q` | 20 passed |
| `pytest tests/api/test_i1_review.py -q` | 17 passed |
| `pytest tests/api/test_i1_analysis.py tests/api/test_i1_analysis_service.py -q` | 46 passed |
| `pytest -q` (whole backend) | **1628 passed, 1 platform skip** (symlink test), 34 s |
| `pytest tests/invariants/test_i1_gap_analysis.py tests/invariants/test_i1_golden.py -q` | **ERROR: file not found** — `test_i1_golden.py` does not exist (I1.34) |
| `npx vitest run src/features/review/GapMappings.test.tsx src/features/review/RequirementsPanel.test.tsx` | 32 passed |
| `npm run typecheck` | clean |
| `python -m roleward.dev export-openapi --check`, `export-schemas --check` | clean |
| `npm run gen:api` then `git status` | byte-identical, tree still clean |
| LSP (Pyright, repo strict config) on `api/i1_review.py`, `api/routes/i1_review.py`, `engine/runtime/analysis_review.py`, `engine/runtime/gap_analysis.py`, `engine/contracts/gap_analysis.py` | 0 diagnostics |
| Probe 1: review route ordering (throwaway migrated DB, real session/CSRF rows, no dependency overrides) | see area 4 |
| Probe 2: contents of a completed status read | see area 3 |
| Probe 3: carry-forward label for a confirmed self-report | see area 2 |
| Probe 4: status document for a run interrupted between commits | see area 5 |

Probe databases and scripts lived under the OS temp directory and were never inside the repository.

## Verdicts

| Area | Verdict |
|---|---|
| 1. Basis honesty | **pass** |
| 2. Review versions | **pass, one concern** (carry-forward mislabels a confirmed self-report) |
| 3. Private provenance | **concern** (two inaccurate claims, one latent span-exactness hole) |
| 4. Authorization | **pass, two documentation/hardening concerns**; both recorded notes are not CP9 blockers |
| 5. Status semantics | **concern** |
| 6. Mounted contract | **pending** (I1.30 not landed) |
| 7. Frontend | **pass at component level**; browser/axe evidence belongs to I1.36 |
| 8. Operational limits | **recorded** below |
| Cross-cutting | **blocker for the CP9 "gap review over the API" claim**: nothing in the product mints a stored `gap:` record |

---

## 1. Basis honesty — pass

- Four bases are one closed, independent field: `engine/contracts/gap_analysis.py:96` (`GapBasis`),
  the class/classification matrix at `:143`, the mapping-edge table at `:170`. The matrix is
  enforced on the stored record (`:329` basis/classification, `:346` support, `:399` edge) and again
  on the runtime finding (`engine/runtime/gap_analysis.py:405`, `:425`, `:459`).
- No promotion is representable. A positive match needs a claim (`contracts/gap_analysis.py:357-371`);
  a documented basis needs a source (`:373-379`) and every source a cited claim rests on
  (`:608-616`); a self-report may carry no source (`:381-386`); a transfer may carry no accepted
  evidence and must cite `TRANSFERABLE_TO` (`:325-355`, `:399-425`). There is no `assessed` basis and
  no evidence link in the record at all (`:30-40`), so a gap cannot be dressed as I4 evidence.
- Transfer is a scoped hypothesis with "needs validation": `runtime/gap_analysis.py:179-181`
  (rationale: scoped hypothesis, not proof), `:198-201` (uncertainty: "needs validation"),
  `:1275-1320` (`transfer_scope` = the hypothesis condition, `evidence_refs=()`).
- Omission is unknown and never a confirmed gap: `:1321-1353` (no claim, source, evidence or span),
  `:441-457` (an unknown basis carrying support is refused). Accepted evidence only decorates a
  documented basis (`:1500-1521`) and never lifts a self-report or a transfer (`:459-500`).
- The `backend-01` shape holds: `tests/invariants/test_i1_gap_analysis.py:801` proves all four bases
  appear once with only their permitted classifications; `:934` proves the inferred API-idempotency
  requirement stays `unknown` with an **objective** recommendation; `:915` proves the synthetic
  "game networking" CV ability yields a scoped transfer to distributed systems with both passages
  (`"Owned the netcode for a squad-based shooter"` family of synthetic quotes); `:953` proves an
  explicit requirement nothing mentions is unknown, not a gap. The documented C# claim is the
  `documented`/`supported` row of `:801`.
- The labels are visible in the API document (`api/i1_analysis.py:1057-1071` basis + classification +
  transfer scope) and in the UI (area 7).

## 2. Review versions — pass, one concern

What holds:

- `confirm` only changes `review_status`; `correct` rewrites the candidate-side statement to
  `SELF_REPORTED` with self-reported claim refs and no source/scope/evidence; `remove` keeps content
  and sets `REJECTED` — `engine/runtime/analysis_review.py:757-776`, `:777-815`, `:941-990`.
- The requirement-to-skill mapping is not a review decision: a correction rewrites the edge to
  `MAPS_TO_SKILL` from the pinned requirement to the analysed skill (`:777-798`, `:898-916`), which
  keeps the resolver's mapping (I1.13) as the only owner of *which* skill.
- Atomicity: every read and derivation happens before the write (`:374-449`), then both record
  versions, supersession pointers, idempotency row and run row commit in one `BEGIN IMMEDIATE`
  (`adapters/persistence/sqlite/commit.py:792-868`). A stale profile version rolls the analysis
  version back: `tests/invariants/test_i1_review_versions.py:798`.
- Originals and older inputs stay readable, including after a restart:
  `tests/invariants/test_i1_review_versions.py:637`, `:956`; HTTP reload
  `tests/api/test_i1_review.py:1227`.
- Stale and racing writes commit nothing: `test_i1_review_versions.py:777`, `:915`; HTTP `409`
  `tests/api/test_i1_review.py:1086`. Versions are checked twice (pre-check
  `engine/runtime/analysis_review.py:531-606` and the commit's expected-version check).
- Replay returns the receipt and a changed body under the same key conflicts:
  `test_i1_review_versions.py:816`, `:841`; HTTP `test_i1_review.py:1102-1130`.
- Corrections remain `self_reported`: `test_i1_review_versions.py:655`, `:686`, `:710`.
- Carry-forward exists and is tested for confirmed/corrected/removed:
  `engine/runtime/analysis_review.py:1177-1210`; tests `:1160`, `:1222`, `:1256`.

Concern (not a blocker today, because nothing calls it — `carry_forward_reviews` has no caller under
`backend/roleward/`, only tests):

- `_decision_kind` decides "corrected" from the **basis**, not from the learner's intent
  (`engine/runtime/analysis_review.py:1256-1272`). A *confirmed* finding that the policy itself
  produced on the self-reported basis is therefore carried as `CORRECTED`. Probe 3, with a synthetic
  `SELF_REPORTED`/`ACCEPTED` record, returns `{"status":"accepted","basis":"self_reported",
  "carried_kind_for_confirm_of_self_report":"corrected"}`. That contradicts
  `CarriedDecisionKind.CORRECTED`/`CONFIRMED` (`:1071-1108`) and the module's "a confirmed mapping
  stays confirmed" (`:71-75`), and no test covers it. Fix before I1.33/I1.34 wire it: match on the
  `ProfileCorrection.kind` of the committed profile version, or rename the member and say it means
  "rests on the learner's own statement".

## 3. Private provenance — concern

What holds:

- The stored record pins exact versions and refs, never "latest": requirement id+version, claim
  id+version, source id+version, and the exact three-part mapping edge
  (`engine/contracts/gap_analysis.py:184-235`). Cross-record resolution is scoped and identical for
  unknown and foreign references (`:540-598`); a source pin must equal the supplied snapshot's
  version (`:600-606`); every source a cited claim rests on must be pinned by the analysis
  (`:608-616`).
- The reviewed analysis read carries no excerpt, prompt or provider body: `GapAnalysis` has no span
  field and `GapReviewReadResult` is the analysis plus its version and `is_current`
  (`api/i1_review.py:274-293`, `:389-418`).
- No mastery, proficiency, readiness or probability field exists in the record, the finding or the
  profile version: `engine/runtime/gap_analysis.py:321-327`, `engine/contracts/profile.py:116-141`,
  and a grep of the contract/runtime module finds the words only in prose that forbids them.

Concern A — an inaccurate "no private text" claim that I1.30 would publish:

- `routes/i1_analysis.py:520-527` states of the status read: "No job text, CV text, prompt or provider
  message is ever reported"; `api/i1_analysis.py:1089-1095` says the document has "no text" and "can
  never echo private text", and `:2511-2519` says "No failure message, prompt or excerpt can appear
  in it". But the status document carries `result`, the operation's own result document, for a
  completed run (`:2525-2533`, `:2546`). Probe 2 (fixture job run, learner's own session): the status
  read returned `requirements[0].spans[0] = {"start":739,"end":796,"excerpt":"Design reliable HTTP
  APIs that other teams can depend on."}` — a synthetic fixture sentence, but still authorised source
  text. The suite already knows: `tests/api/test_i1_analysis.py:1637-1659` excludes `result` from the
  needle assertion and says in a comment that the derived document "quotes the posting". This is
  authorised text in the caller's own scope, so it is a **truthfulness** defect in the contract, not
  a leak; it must be corrected (or `result` moved out) before `openapi.json` publishes the sentence.

Concern B — span exactness at the gap boundary is delegated to the caller (latent):

- `api/i1_analysis.py:2748-2795` copies `item.finding.span` into the policy input unchanged, and
  `engine/runtime/gap_analysis.py:931-948` only checks that the named snapshot was supplied. Nothing
  re-derives `stored_text[start:end] == excerpt` or compares the span's capture version. A caller
  could cite a fabricated passage and it would be retained (`test_i1_analysis_service.py:1675-1693`
  only asserts the caller's own excerpt comes back). No route exposes `analyse_gaps`, so this is not
  reachable today; it belongs to whoever wires it.

Note for the CP9 record: `GapAnalysis` has no `evidence_refs`, so the accepted-evidence lineage the
policy retains (`engine/runtime/gap_analysis.py:363`, `:1500-1521`) is not stored in the reviewed
record — deliberate per `contracts/gap_analysis.py:30-40`, worth stating so nobody assumes it.

## 4. Authorization — pass, two concerns; neither recorded note blocks CP9

What holds:

- Scope is built only from the session and the path (`api/routes/i1_review.py:156-171`, reused
  `principal_scope` for CSRF). The body has no identity or replay-key field
  (`api/i1_review.py:151-188`), and the published body schema's required set is pinned without
  `owner_id`/`journey_id`/`run_id`/`idempotency_key` (`tests/api/test_i1_review.py:1340-1352`).
- Scope is proved before any record access on every path: `api/i1_review.py:420-456` (payload,
  journey, then reads), `:389-418` (read), `routes/i1_analysis.py:492`, `:560`, `:617` (journey guard
  before body reads and before the service).
- Foreign and unknown denial is uniform: `tests/api/test_i1_review.py:1160`, `:1227`;
  `tests/invariants/test_i1_review_versions.py:863`.

Recorded note 1 — 422 before scope on unparseable JSON: **confirmed, not a blocker.**

Probe 1 (real review router, real session/CSRF rows):

| Request | Answer |
|---|---|
| `{not json`, own journey, valid session + CSRF | 422 `INVALID_DOCUMENT` `{"field":"body.1"}` |
| `{not json`, **foreign** journey, valid session + CSRF | 422, byte-identical |
| `{not json`, **no session** | 422, byte-identical |
| `{not json`, valid session, **no CSRF** | 422 |
| `{"kind":"confirm"}` (decodable, invalid), no session | 401 `UNAUTHENTICATED` |
| `{"kind":"confirm"}`, foreign journey, valid session | 422 |
| valid decision, foreign journey | 404 `NOT_FOUND` |
| valid decision, foreign mapping inside own journey | 409 `STALE_VERSION` `{"expected_version":1,"actual_version":0}` |
| valid decision, unknown mapping inside own journey | 409, byte-identical to the previous row |

So the rule is: a body that fails JSON decoding is refused 422 before the session/CSRF dependency
runs; a decodable body is refused 401/403 first. No store statement runs on the 422 path (the suite's
row-count assertions hold), so no data is accessed and nothing about ownership is disclosed. But
`api/routes/i1_review.py:41-49` states the opposite ("a request without a session is refused `401` …
before any field is checked"), so the sentence is wrong and should be corrected when the router is
published. Not a CP9 blocker.

Recorded note 2 — `STALE_VERSION` with stored version 0 for a foreign mapping inside an owned
journey: **confirmed, not a blocker.** The answer is byte-identical to a nonexistent mapping (table
above), produced by the scope-filtered read (`engine/runtime/analysis_review.py:557-579`), so it is
no existence oracle and no foreign row is read. Keep it, but say in the CP9 record that a foreign
mapping inside an owned journey is answered as stale rather than as missing.

Concern: the decision route has no transport body cap. It binds a declared model
(`api/routes/i1_review.py:218-249`) with no bounded read, unlike `MAX_START_BODY_BYTES`
(`routes/i1_analysis.py:142`) and the input routes; probe 1 sent a 1 MiB body that was buffered and
then refused only by the note's 128 KiB field bound (`engine/runtime/input_text.py:85`). Latent while
unmounted; add the bounded read before I1.30.

## 5. Status semantics — concern

- The closed status vocabulary has no `running`: `engine/contracts/enums.py:15-21`
  (`complete`, `needs_input`, `partial`, `failed`). `WorkflowStatus.RUNNING` is a different closed
  enum (`:24-33`) and is not what these reads report.
- An in-flight run is persisted as `needs_input` at pin time
  (`adapters/persistence/sqlite/analysis_runs.py:707`) and is read back as `needs_input` +
  `stage=inputs_pinned` + `resumable=true` (`tests/api/test_i1_analysis.py:1359`, `:1381`), which the
  route documents (`routes/i1_analysis.py:520-527`).
- Honest for the UI? Only if the client says what the member means here. `needs_input` is documented
  as "caller input required" (`enums.py:19`), while in this state nothing is required — the client
  must wait. There is no alternative member, so the overload is defensible only when stated; that is
  I1.33's copy and should be in the CP9 record.
- Honest for resume? Two mismatches:
  1. A **failed** run reports `resumable: true` (`analysis_runs.py:353-366`; asserted at
     `tests/api/test_i1_analysis.py:1606`), but a retry opens a **new** run id under the same key
     (`analysis_runs.py:427-434`; `tests/api/test_i1_analysis.py:1613` asserts
     `retried_run != STARTING_RUN_ID`). The flag describes the pinned inputs, not the run.
  2. Probe 4: a run interrupted between `analysis_committed` and `result_ready` renders as
     `{"status":"complete","stage":"analysis_committed","result":null,"resumable":false,
     "finished_at":set}` (`api/i1_analysis.py:2511-2549`), although a retry under the same key
     re-renders it (`analysis_runs.py:400-410`). A UI shows a finished run with no result and no
     recovery affordance; `requirements` would answer 422 `NO_RESULT_MESSAGE`.

Both are small and fixable; neither breaks the "no invented `running`" rule, which holds.

## 6. Mounted contract — pending

- `api/app.py:314-331` mounts health, auth, journeys, `i1_inputs`, the dev fixtures (dev only) and
  meta. Neither `routes/i1_analysis.py` nor `routes/i1_review.py` is included; both modules say so
  (`routes/i1_analysis.py:1-6`, `routes/i1_review.py:20-25`, `api/i1_review.py:8-9`).
- `backend/openapi.json` and `frontend/src/api/generated.d.ts` contain zero occurrences of
  `analyses` or `gap-review`; `backend/tests/api/test_i1_analysis_registration.py` does not exist.
- The gate is currently green only because nothing is published: `export-openapi --check`,
  `export-schemas --check` and `npm run gen:api` are clean and leave the tree unchanged. The five
  unpublished operations (`startJourneyAnalysis`, `readJourneyAnalysisStatus`,
  `readJourneyAnalysisRequirements`, `reviewJourneyGap`, `readJourneyGapReview`) are therefore
  un-drift-checked. CP9's checkpoint line "Mounted analysis/review OpenAPI/TS drift clean" **cannot
  be marked** until I1.30 lands; re-run `export-openapi --check`, `test_openapi.py`,
  `test_i1_analysis_registration.py` and `npm run gen:api && git diff --exit-code` after it does.

## 7. Frontend — pass at component level

- Basis and classification are explicit text, never derived: `GapMappings.tsx:260` (`Documented
  experience`, `Possible transfer (hypothesis)`, `Self-reported`, `Unknown`), `:274` (one sentence
  per basis stating documentation is not verification, a transfer needs validation, a self-report
  does not establish competence, an omission is unknown), `:292` (`Transferable, needs validation`
  among the five classes), rendered at `:466-501`.
- All spans, with snapshot, inclusive start, exclusive end and the exact excerpt, each behind a
  native button with `aria-expanded`/`aria-controls` over a region that always exists:
  `GapMappings.tsx:597-641`, `:656-694`; a withheld excerpt is stated rather than faked (`:601-614`);
  lineage (claim/source/evidence refs and the mapping edge) is behind its own control (`:698-735`).
- No score, mastery, readiness or probability field or computation exists in the component, and a
  test asserts their absence from the rendered text: `GapMappings.test.tsx:516-533`; the panel
  renders the rationale and the uncertainty without opening anything (`:737-777`).
- Requirements panel: priority and basis as reported, inference note, every supporting passage,
  partial-run notice, escaped text, no `dangerouslySetInnerHTML` and no Markdown pipeline:
  `RequirementsPanel.tsx:130`, `:265`, `:320`, `:377`, `:451`, `:567`; the duplicate-with-two-spans
  case is covered (`RequirementsPanel.test.tsx:157-165`).
- Pending for I1.36: real-browser keyboard and axe at desktop/mobile viewports, and any route/API
  wiring (I1.33). Neither component is imported outside `frontend/src/features/review/` (grep), and
  the component tests say so (`GapMappings.test.tsx:26-28`, `RequirementsPanel.test.tsx:26`).

## Cross-cutting blocker for the CP9 claim

The CP9 evidence package asks to "demonstrate fixture acquisition and version-pinned, authorized gap
review over the API". The review is version-pinned, authorized and atomic — but nothing in the
product produces the record it reviews:

- No product code constructs a `Requirement`, `CompetencyClaim`, `CandidateProfileVersion` or
  `GapAnalysis` record, and no product code calls `RecordStore.put`
  (`roleward/engine/ports/store.py:977`; grep of `backend/roleward/` finds only the dev CLI's probe
  profile). Only tests seed them (`tests/api/test_i1_review.py:515-550`).
- `analyse_gaps` classifies and returns a document; it stores nothing and writes no run row
  (`api/i1_analysis.py:1901-1957`, `engine/runtime/facade.py:123-169`), and the API start route can
  only request `job` or `candidate` (`routes/i1_analysis.py:239-252`).
- `review_analysis` only supersedes an existing `gap:` record (`analysis_review.py:531-579`,
  `:557-579`), and `engine/runtime/gap_analysis.py:15-21` says minting the stored record "stays with
  the composition card (I1.25)" — I1.25 returns documents only.

Consequences: CP9 can honestly be presented as "review mutation semantics proven over
fixture-seeded records"; it cannot be presented as a working gap-review journey. The same hole stops
I1.34's golden "review corrections … via the real app", and I1.34's allowlist is test files only, so
it cannot close it. The owner needs to decide: accept CP9 with that limitation written into the CP9
record and give the minting composition an ID, or hold CP9.

## Required fixes before CP9, in risk order

1. **Decide the missing gap-record producer** (cross-cutting blocker above). Assign a card that mints
   the requirement/claim/gap records from the analysis results (or explicitly accept the fixture-seed
   limitation and name the follow-up). Risk if skipped: the gate signs a claim the tree cannot
   perform, and I1.34 will hit the same wall.
2. **Correct the status-read contract text before I1.30 publishes it** (area 3, concern A):
   `routes/i1_analysis.py:520-527`, `api/i1_analysis.py:1089-1095`, `:2511-2519`; or stop returning
   the derived document from the status read. Risk if skipped: `openapi.json` asserts a property that
   a one-line probe falsifies.
3. **Correct the review route's body/session ordering sentence** (`api/routes/i1_review.py:41-49`)
   and state the observed rule (undecodable JSON → 422 before the session check; decodable → 401/403
   first). Risk if skipped: a published claim about the authorization order is false.
4. **Update `docs/privacy/data-inventory.md` for the analysis/review category** before I1.30 mounts
   it: the learner's correction note is private text stored in `records` through
   `CandidateProfileVersion.corrections` (`engine/contracts/profile.py:130-141`), and the "Source
   packs, assessments, evidence and notes — Nothing. No route, table access or file handling accepts
   them" row (`:53`) stops being true. The file's own rule (`:128-131`) requires the row in the same
   commit as the code. Risk if skipped: an inventory that omits the first learner-authored text.
5. **Fix the carry-forward label** for a confirmed self-reported finding (area 2 concern), or rename
   `CORRECTED` and document the semantics. Risk if skipped: a learner's confirmation is later
   displayed as a correction.
6. **Bring `docs/backlog-status.md` up to date.** The I1 table has no rows for I1.24, I1.25, I1.27,
   I1.28, I1.29 or I1.31, and I1.22 is still `running` with no commit (`:96`, `:123-125`). Risk if
   skipped: the CP9 record cites cards the ledger does not list.

## Lower-risk suggestions, separately

- Bound the review decision body (`MAX_REVIEW_BODY_BYTES` and a bounded read) as the start route does.
- Make `resumable` honest: a failed-run retry mints a new run, and a complete-but-unrendered run
  reports `resumable: false` while a retry does re-render it.
- `AnalyseGapsResult.analysis_run_id` names a run id no run row holds; either persist a run for the
  operation or drop the field before it is published.
- Re-derive `stored_text[start:end]` for every cited span at the gap boundary instead of trusting the
  caller's `SpanDocument`.
- Fix the stale idempotency wording at `api/i1_intake.py:269` (still "owner, journey and operation";
  the `commit` path keys on owner+operation+key,
  `adapters/persistence/sqlite/commit.py:1263-1272`).
  `api/i1_analysis.py:326` is correct for the run path and can stay.
- Record the decision that a correction's `corrected_at` is client-supplied and part of the replay
  hash (`api/i1_review.py:61-72`), so a retry that sends a fresh timestamp is `IDEMPOTENCY_CONFLICT`
  rather than a replay; say it in I1.32's client contract.
- State in the CP9 record that accepted-evidence references live only in the transient
  `GapFinding`/`GapFindingDocument`, not in the stored `GapAnalysis`.
- When I1.30 lands, remove the "deliberately unmounted" paragraphs (`routes/i1_analysis.py:1-6`,
  `routes/i1_review.py:20-25`, `api/i1_review.py:8-9`) in the same change.
- Rename `test_the_status_read_of_a_completed_run_carries_no_private_text`
  (`tests/api/test_i1_analysis.py:1637`) once its claim is corrected; today it asserts the opposite
  of its name for the `result` member.

## Operational limits for the CP9 record

1. **Real URL transport does not exist.** Only the frozen socket-free fixture adapter ships, and it
   resolves only reserved `.test` locators (`adapters/source_fixtures.py:1-35`, `:110-171`). Real
   fetch, redirects, DNS/private-address refusal, TLS and rate limits stay in I1-01/S2-01 with L1-01
   mechanics.
2. **No operational PDF scanning.** The scan gate is a digest allowlist of one synthetic fixture
   (`adapters/pdf_preview.py:85-99`); real malware scanning is S2-02 and deployed controls are S6-04.
   A single pathological page can still overrun the five-second bound inside `pypdf`.
3. **No live topic research or provider.** Only the fixture corpus and the scripted gateway exist
   (`adapters/topic_fixtures.py`, `adapters/llm/scripted.py`); registry, coverage, permissions and
   provider integration are L1-01/02 and S2-07, and the live gateway is I5-02/E0.
4. **No durable queue and no streaming.** The run executes in a threadpool inside the request; the
   queue is S3-04 and streaming S4-02.
5. **No deletion, export or enforced retention.** No purge job, no delete control, no export; every
   retention figure is provisional and unenforced (`docs/privacy/data-inventory.md:66-88`), and
   deletion is S6-03/I4.
6. **No real data.** Synthetic fixtures only until the sign-off checklist is complete; that
   constraint carries into the analysis/review surface.
7. **Open privacy items.** Provider terms and retention, account and operational-log retention, and
   D-3…D-7 remain open (ADR-007; `docs/decisions/index.md`).
8. **Surface verification still owed after CP9.** I1.30 mounting and publication, I1.33 page wiring,
   I1.34 golden end-to-end through the real app, I1.35 two-actor denial over the *mounted* routes
   (per-router tests exist; the mounted cross-boundary suite does not), I1.36 real-browser keyboard
   and axe. The CP9 plan rows that name `tests/invariants/test_i1_golden.py` cannot run today: the
   file does not exist and the command fails with "file or directory not found". Cite the two
   focused commands in the evidence table instead.
9. **Not proved by any evidence here:** provider-side retention, deployed log delivery, and real
   browser behaviour of the review screens.

## Could not verify offline

- Whether a future minting composition keeps the basis/lineage guarantees end to end — no such path
  exists to test.
- Real-server (uvicorn) behaviour of an undecodable or oversized body: whether the 422-before-session
  order still holds with a streaming server, and whether an unbounded body is drained or left for the
  timeout.
- Whether `needs_input` + `resumable` render sensibly in a real UI: no page is mounted.
- Browser keyboard, focus order, axe and screen-reader behaviour of `GapMappings` and
  `RequirementsPanel` (I1.36).
- Any live provider or search behaviour and its terms — no transport exists.
- Deployed retention or deletion behaviour — none is implemented.
