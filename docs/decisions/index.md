# Decision log

This log records the decisions already confirmed in [plan §17](../../tasks/plan.md) so a reviewer can
see why the foundation is shaped this way. The architecture decision records (ADRs) here record the
context, decision, alternatives, consequences, status and revisit trigger of choices taken in the
implementation plan or directed by the owner. Specification conflicts found during planning are
listed below with their proposed resolution and current status.

**Governance change, 2026-12-06.** The owner directed the M5 goal-first scope (skill profile, goal
gap, learning path, progress check, onboarding rail and landing page) and instructed that the
specifications be amended for it. PRD, IDD, Engine Spec, LKRES, Technical Design and Delivery
Backlog therefore gain additive M5 requirements and rows under ADR-014–ADR-016; existing story,
test, milestone and requirement IDs are preserved on purpose. The earlier "specifications remain
unchanged" rule still governs every pre-M5 decision.

All six I0 ADRs were accepted at CP1 on 2026-12-04, where a human reviewed the layout, the pinned
versions and the green CI run. ADR-007 records H4's inventory and retention position: D-1 is accepted,
D-2 is answered in the sign-off checklist and D-3…D-7 remain open, so the no-real-data rule stays in
force. Local journey and account deletion and the journey export now exist from I2–I4 (`187c24e`,
`20479c5`, `04e5dfd`); deployed purge, backup expiry and a human-reviewed export remain unbuilt.

## ADRs

| ADR | Scope | Status | Summary |
|---|---|---|---|
| [ADR-001](ADR-001-repository-layout.md) | Repository layout and approval scope | `accepted` | `backend/` + `frontend/` monorepo; engine is `backend/roleward/engine` behind a CI-enforced import boundary; A–G approved now, H reviewed at the CP5 gate. |
| [ADR-002](ADR-002-persistence.md) | Persistence and migrations | `accepted` | SQLAlchemy 2.1.9 Core + Alembic 1.20.1 over SQLite WAL; metadata and migrations are the schema truth; one `BEGIN IMMEDIATE` commit path. |
| [ADR-003](ADR-003-toolchain-and-versions.md) | Toolchain, versions and fixture root | `accepted` | Python 3.14.3, React 19.3 / Vite 7.3 / TS 5.9, frozen lockfiles, `evaluations/` as the reviewed fixture root. |
| [ADR-004](ADR-004-identity-scope-versioning-errors.md) | Identity, scope, versioning, errors and retention | `accepted` | Hybrid canonical slugs + UUIDv7 instances, dev-only principal, typed error enum with no existence oracle, provisional retention. |
| [ADR-005](ADR-005-model-gateway-and-prompts.md) | Model gateway and prompts | `accepted` | Scripted OpenAI-compatible gateway, versioned prompt assets, one bounded repair, honest usage, no live spend. |
| [ADR-006](ADR-006-rendering-safety.md) | Rendering safety | `accepted` | `rehype-sanitize` allowlist, no raw HTML, URL scheme allowlist, inert Mermaid fence, no streaming announcement until S4-02. |
| [ADR-008](ADR-008-model-proposed-mapping-and-gap-classification.md) | Model-proposed mapping and gap classification | `accepted` | The LLM proposes canonical skill slugs and typed gap findings; the application validates spans, refs, catalog membership, basis truthfulness and coverage, persists proposals and keeps review authoritative. |
| ADR-007 | [Data inventory and retention defaults](ADR-007-data-inventory-and-retention.md) | `accepted` | Adopts the data inventory and confirms 90/30/14-day retention as approved policy; D-2 is answered and D-3…D-7 remain open. Local journey and account deletion (I4.07/I4.09) and the export (I4.06) now exist; deployed purge, backup expiry and a human-reviewed export remain outstanding. |
| [ADR-009](ADR-009-deterministic-planning-rubrics-evidence.md) | Deterministic planning, rubrics and evidence | `accepted` | The runtime schedules activities, freezes the rubric before the attempt and projects evidence deterministically from accepted evaluations and exposure; the model proposes only. |
| [ADR-010](ADR-010-provisional-streaming-validated-final.md) | Provisional streaming, validated final turn | `accepted` | SSE deltas are provisional and only the validated turn is persisted; a disconnect leaves an interrupted draft, and assistive technology hears only the final answer. |
| [ADR-011](ADR-011-derived-retrieval-deletion-search.md) | Derived retrieval, scoped deletion and search rights | `accepted` | FTS5 over authorised passages only, hard journey/account deletion with a hashed receipt, and a free allowlisted search path that is request-budgeted and citation-only. |
| [ADR-012](ADR-012-additive-identity-one-export-projection.md) | Additive identity and one export projection | `accepted` | No new identifier prefix; lessons and projections are keyed by existing identifiers, and the web roadmap and `obsidian.md` render from one deterministic plan document. |
| [ADR-013](ADR-013-live-provider-budget-prompt-optimization.md) | Deploy live provider, hard budget, measured optimization | `accepted` | A probed OpenAI-compatible adapter over `httpx`, an integer micro-USD ledger that refuses at $30, and deterministic prompt-variant scoring with no in-budget judge loop. |
| [ADR-014](ADR-014-goal-first-profile-gap-and-path.md) | Goal-first profile, graph gap and learning path | `proposed` | A goal is a role, project or new stack; targets carry a closed basis; self-reported levels are never evidence; the gap and path derive deterministically from a reviewed prerequisite graph; path changes need a preview and approval. |
| [ADR-015](ADR-015-onboarding-rail-and-skill-profile.md) | Step-rail onboarding and owner-scoped skill profile | `proposed` | A five-step rail with no Save button; the profile is committed at step 3 and the journey at step 5; no server-side draft in M5; the existing form stays the edit surface. |
| [ADR-016](ADR-016-public-landing-page.md) | Public landing page and route split | `proposed`, blocked on the owner's reference | `/` becomes a public, unauthenticated landing page; the workspace moves under `/app`; only provable claims, no tracking, accessible and secret-scan clean. |
| [ADR-017](ADR-017-relaxed-model-participation.md) | Relaxed model participation under unchanged claim rules | `proposed` | An `unknown` gap target gains a `validate` step, a `suspected` classification is reachable only from an inferred or unknown basis, an `assisted_validated` tier supports a labelled narrower `demonstrated`, and the planner context gains the objectives already taught; completion, assistance, silence and rubric freezing stay rules. |

ADR-005 and ADR-006 record confirmed positions from plan §7 and §9 that carry no `D-xx` identifier;
the ten numbered decisions map to the other four ADRs below.

ADR-007's own text still states that no export or deletion control exists. The I2–I4 journey export
and local journey/account deletion have since shipped (`04e5dfd`, `187c24e`, `20479c5`), which meets
its revisit trigger. ADR-007 is outside this reconciliation's allowlist, so the summary row above
records the current build state and its amendment is a follow-up rather than a silent rewrite.

## Confirmed decisions

| ID | Decision | Answer | Owning ADR | Summary |
|---|---|---|---|---|
| D-01 | Repository layout | Confirmed: `backend/` + `frontend/`, empty `src/` removed | [ADR-001](ADR-001-repository-layout.md) | Two application roots; engine stays a package inside `backend/roleward` with an enforced import boundary. |
| D-02 | Persistence | Confirmed: SQLAlchemy 2.1.9 + Alembic 1.20.1 | [ADR-002](ADR-002-persistence.md) | Core metadata and explicit selects, not the ORM identity map at I0; Alembic is the only migration path and `alembic check` gates CI. |
| D-03 | Python runtime | Confirmed: 3.14.3, fallback 3.13.5 if a core dependency fails in A2 | [ADR-003](ADR-003-toolchain-and-versions.md) | `uuid.uuid7` is available for instance IDs; the fallback is taken before code is written. |
| D-04 | Identifier strategy | Confirmed: option A, hybrid | [ADR-004](ADR-004-identity-scope-versioning-errors.md) | Immutable canonical slugs plus UUIDv7 instances; alias table and resolver in I1-03; temp IDs stay call-scoped. |
| D-05 | Auth | Confirmed: dev-only principal at I0; local argon2id + server-side session delivered in H1 | [ADR-004](ADR-004-identity-scope-versioning-errors.md) | No real personal data before H4/S6; production auth and hosting remain open. |
| D-06 | Error model | Confirmed: option A, plus `NOT_FOUND`, `IDEMPOTENCY_CONFLICT`, `INTERNAL` and `UNAUTHENTICATED` | [ADR-004](ADR-004-identity-scope-versioning-errors.md) | Typed `ErrorCode`, exception families, one `CODE_TO_STATUS` mapping; invisible records return the same 404 as missing ones. |
| D-07 | Frontend majors | Confirmed: React 19.3, Vite 7.3, TS 5.9 | [ADR-003](ADR-003-toolchain-and-versions.md) | Conservative majors at I0; re-evaluate Vite 8 and TS 7 after CP5. |
| D-08 | Fixture root | Confirmed: `evaluations/` for scenarios and annotations | [ADR-003](ADR-003-toolchain-and-versions.md) | `backend/tests/fixtures/` holds only unit-level JSON, keeping gold labels off the runtime path. |
| D-09 | Retention defaults | Confirmed as provisional pending legal review; inventory recorded in ADR-007 (proposed) | [ADR-004](ADR-004-identity-scope-versioning-errors.md), [ADR-007](ADR-007-data-inventory-and-retention.md) | Journey content 90 days after last activity, telemetry 30 days, backups 14 days, no provider retention assumed; obligations, not enforced behaviour, until legal review. |
| D-10 | Approval scope | Confirmed: approve A–G (I0) now; review again before H | [ADR-001](ADR-001-repository-layout.md) | CP5 is a hard go/no-go; no I1 implementation starts before it. |

## I1 decisions approved at CP7

The owner approved these on 2026-12-05 with a single GO on the CP7 recommendations, so they bind I1
implementation. The binding baseline is plan §5; the ADR-004/005 amendment recording the claim
versioning rule was added on 2026-12-05 with the grammar, without editing a specification. The
upload limits are policy for the synthetic slice only.

| Decision | Approved resolution | Consequence |
|---|---|---|
| F-03 claim identity | Option A: `claim:<uuid7>` as a v2 contract event; v1 grammar and stored rows stay readable; claims are typed, private, independently referable records | I1.07 adds the grammar, I1.10 publishes v2 with v1 retained; no `profile:` or `experience:` substitute, and no runtime fallback grammar |
| Input formats and safety | Option B: paste first, then private synthetic PDF scan/preview behind a replaceable parser and a fail-closed scanner | Limits are 128 KiB UTF-8 text, 10,000,000 PDF bytes, 20 pages and 5 s parse; general PDF acceptance and the operational scanner stay under S2-02/S6-04 |
| Extraction version identifiers | Option A: prompt, output schema, policy, resolved model and exact input versions pinned per run | I1.11/I1.12 bind the analyst assets and run record; a substantive change adds a new asset version with evidence |
| Ambiguous entities | Option A: return reuse / new / ambiguous / split with context, shortlist and reason, deferring uncertain matches | No auto-merge on lexical similarity; a new or competing sense stays a proposal pending review |
| Acquisition | Option A: fixture URL and frozen public-topic fixtures as I1 evidence; no live smoke scheduled | I5-02/E0, L1-01/02 and S2-07 keep live acquisition, search and provider acceptance |
| Candidate evidence semantics | Option A: keep the gap classification vocabulary and add a versioned typed basis with pinned refs | Transfer stays a hypothesis, omission is unknown, and no I4 evidence is instantiated to satisfy a mapping |
| Progress and recovery | Option A: bounded loopback fixture execution with persisted checkpoints and scoped status reads | The durable worker queue stays with S3-04 and streaming with S4-02 |

**Parser pin (I1.06, 2026-12-05).** Under the approved option B the local PDF parser is `pypdf 7.2.0`:
BSD-3-Clause, pure Python, `Requires-Python >=3.10`, no applicable runtime dependency on Python 3.14.3.
It parses locally and never executes active content; I1.09 disables its optional `jbig2dec` process
surface and enforces the byte, page and time ceilings itself. Replacing the pin is a new recorded
decision, not a silent bump.

**CP6 disposition.** The owner closed the synthetic security walkthrough as reviewed and approved. The
formal privacy sign-off stays open: D-1 is accepted, D-2 is answered, D-3…D-7 remain open, and the
synthetic-only rule applies through CP10.

**CP8 (2026-12-05).** The owner is the named seed reviewer and accepted the corrected seed; the
versioned export, synthetic analyst outputs and F-03 receipt passed. See the
[CP8 pack](../evidence/i1/cp8/README.md).

**Boundary-change test rule (2026-12-05).** A card that changes a boundary (a mount, a published
contract or a schema version) may update the direct assertions of the old boundary in the affected
tests, limited to those assertions. This keeps the negative test honest in the same commit without
widening the card's scope; any other test change still needs an explicit allowlist decision.

**CP9 input boundary (2026-12-05).** The owner approved two additive D-06 codes,
`PAYLOAD_TOO_LARGE` (413) and `UNSUPPORTED_MEDIA_TYPE` (415), routed through the central error mapper
instead of the route-local envelope. The live enum grows to 16 members; the committed
`schema/v1/ErrorCode.json` is rendered from an explicit frozen 14-value snapshot and stays
byte-identical, while the live vocabulary publishes as `schema/v2/ErrorCodeV2.json` so no v2 file
reuses a v1 name. The 503 publication and the lineage read surface are fix-forward items from the
input pre-review; the data inventory now covers the synthetic input flow and the audit log.

## I2–I4 decisions approved at CP11

The owner approved these on 2026-12-05 with the combined plan (plan §6.2, §6.3 and §15, answers
O-1…O-7). They bind I2–I4 implementation. ADR-009…ADR-013 record the reasoning; the table below maps
each decision to its record. No specification was edited to accommodate them.

| ID | Decision | Owning ADR | Consequence |
|---|---|---|---|
| D-11 | Runtime-owned scheduling | [ADR-009](ADR-009-deterministic-planning-rubrics-evidence.md) | The planner returns candidates; the runtime orders, packs and validates them, so T11–T13 are pure-function properties. |
| D-12 | Rubric frozen before the attempt | [ADR-009](ADR-009-deterministic-planning-rubrics-evidence.md) | The assessor maps to frozen criteria only; the runtime computes the aggregate and rejects an invented or missing criterion. |
| D-13 | Deterministic evidence projection | [ADR-009](ADR-009-deterministic-planning-rubrics-evidence.md) | `demonstrated` needs every required objective, independent and unassisted; assisted success is `practising`; conflict is `needs_review`; rebuild at a watermark, never average. |
| D-14 | Provisional streaming, validated final | [ADR-010](ADR-010-provisional-streaming-validated-final.md) | Only the validated turn is persisted; a disconnect stores an interrupted draft; polling remains a first-class fallback. |
| D-15 | Derived lexical retrieval | [ADR-011](ADR-011-derived-retrieval-deletion-search.md) | FTS5 indexes authorised passages only, scope-filtered before search and before context; rebuild compares content hash. |
| D-16 | No new identifier prefix | [ADR-012](ADR-012-additive-identity-one-export-projection.md) | Lessons key on `(activity_id, version)`; the frozen `InstanceId` grammar and v1 schema stay byte-identical. |
| D-17 | One export projection | [ADR-012](ADR-012-additive-identity-one-export-projection.md) | The web roadmap and `obsidian.md` render from the same deterministic plan document; books are metadata-only and prose is adapted in our own words. |
| D-18 | Journey-scoped hard deletion | [ADR-011](ADR-011-derived-retrieval-deletion-search.md) | One transaction removes derived rows and writes a hashed receipt; deployed purge and backup expiry stay open. |
| D-19 | Deploy live provider, DeepSeek V4.1 Flash | [ADR-013](ADR-013-live-provider-budget-prompt-optimization.md) | A probed OpenAI-compatible adapter over the pinned `httpx`; the amendment of 2026-12-08 makes `deepseek-ai/deepseek-v4.1-flash-1017` the live default and prices it at its own published rates. A model, price or compatibility mismatch is a finding and a stop. |
| D-20 | Hard $30 live budget | [ADR-013](ADR-013-live-provider-budget-prompt-optimization.md) | Integer micro-USD ledger, pre-call reserve, `BUDGET_EXCEEDED` refusal, unknown usage never zero. |
| D-21 | Measured, versioned prompt optimization | [ADR-013](ADR-013-live-provider-budget-prompt-optimization.md) | Deterministic scorers, a variant manifest and cost report, v1 assets readable, no model-as-judge loop. |
| D-22 | Local account deletion | [ADR-011](ADR-011-derived-retrieval-deletion-search.md) | Full local removal across journeys, credentials, sessions and derived data; deployed purge remains a limitation. |
| D-23 | Free live search, optional Brave | [ADR-011](ADR-011-derived-retrieval-deletion-search.md) | The free composite needs no key; Brave is optional and never required for the demo. |
| D-24 | Search is request-budgeted and rights-first | [ADR-011](ADR-011-derived-retrieval-deletion-search.md) | 9 queries, 10 results, 5 sources, 2 MiB and 30 s caps; citation-only excerpts with attribution and licence. |
| D-25 | AI proposes queries, runtime approves | [ADR-011](ADR-011-derived-retrieval-deletion-search.md) | A versioned planner proposes public-safe queries; the runtime validates, caps and dedupes, and never lets the model fetch a URL. |

### Owner amendments after CP11

| Date | Amendment | Record |
|---|---|---|
| 2026-12-06 | The prompt-optimization cycle is capped at **$5 USD** instead of the $30 stated in O-3. The milestone's shared live ledger cap stays $30 and remains the stop for every live call; only the optimization pass is narrowed. | [ADR-013](ADR-013-live-provider-budget-prompt-optimization.md) amendment; LIVE.04 runs `optimize-prompts --budget-usd 5` and the CP13 report states the cap and the actual spend. |
| 2026-12-06 | The **live completion ceiling is 32,768 tokens** (owner), because the pinned provider's reasoning channel consumes the whole budget at 16,384 and returns empty visible content. `MAX_EXTRACTION_OUTPUT_TOKENS` is raised from Engine Spec §4.4's 2,000 to that ceiling as a recorded deviation; the specification is not edited. Reasoning mode is unchanged (no `reasoning_effort` sent). | [ADR-013](ADR-013-live-provider-budget-prompt-optimization.md) amendment; LIVE.06 raises the constants, proves the endpoint accepts the request and re-runs the labelled set under a 100,000 µUSD allowance. |
| 2026-12-06 | The **three web contract seams are published additively** with owner approval: the PDF preview's four query parameters, `TutorTurnStreamFrame` (`text_delta` / `completed` / `error`) and a scoped `GET /journeys/{journey_id}/passages/{span_id}` through `LessonStore.stored_passage`. The existing routes keep their behaviour and wire bytes; the committed `backend/openapi.json` and `frontend/src/api/generated.d.ts` are regenerated by the project commands. Closes F-CONTRACT-01…03. | `f0ebc17` (merge `d16160a`); the seam is read from the regenerated OpenAPI document and client |
| 2026-12-06 | The **scripted corpus freezes exactly one rubric**: criteria remain on the `idempotent-write-design` activity alone. The scripted assessor holds one case per output schema, keyed by `(task, prompt_version, output_schema, call_index)` with no rubric dimension, so a page that opens any other assessed activity reaches the mounted assessment as `INVALID_MODEL_OUTPUT`. Activities, order, weeks, minutes, capacity, uncovered objectives and the eight-section document are unchanged. | `7d63273` (merge `d316b72`); closes F-WEB-11, and the notebook page's assessable-activity choice (`f4d9162`) follows from it |
| 2026-12-06 | **Pack preparation is idempotent with an explicit research-again** (owner option 1): reuse compares the request's own inputs — policy version, activity, objective id and version, exclusions, derived facet labels and passage resolvability — and `research_again: true` is the learner's explicit request to research instead of resume. Pack status, coverage and selected snapshots are reported beside the stored pack, not compared. Forcing research on an already-adequate pack bumps the pack version without a research run (F-WEB-15). | `c3531f6` (merge `84060a6`); `d8cb17f` sends the flag from the panel's explicit retry; closes F-WEB-13 |
| 2026-12-06 | **A limited pack is the learner's explicit acceptance** (the F-WEB-06 correction): the notebook stops at a limited state and materialises a lesson only after one explicit action, so `accept_limited_pack=True` follows the learner's decision and no lesson request is sent before it. | `70c1a4e` (merge `bcd6fc4`); found in review before the W.04 merge |
| 2026-12-06 | The live completion ceiling is **65,536 (2^16)**, a power of two larger than the 64,000-token datum that answered (owner). At 64,000 and 65,536 the large prompt returns `stop` with visible content, so the earlier empty answers were budget-bound. `MAX_EXTRACTION_OUTPUT_TOKENS` carries the same value as a recorded deviation from §4.4's 2,000; the specification is not edited. | [ADR-013](ADR-013-live-provider-budget-prompt-optimization.md) second amendment; the constants and their assertions carry 65,536 and both live datums are in the investigation record. |

**Gate record.** CP11 passed 2026-12-05 on the owner's signature after the baseline and lane
synchronisation were recorded. The I1 CP10 pass is the entry condition (O-1).

## Specification conflicts

These conflicts were found while planning and are recorded in plan §18. None of them is resolved by
editing a specification. The proposed resolution governs the build until a specification revision is
approved.

| ID | Conflict | Proposed resolution | Current status |
|---|---|---|---|
| X-01 | PRD duplicate IDs: `US-19`/`US-20` are P0 notebook stories in Epic D and also appear as deferred GitHub OAuth and code-execution items. | Treat Epic D `US-19`/`US-20` as authoritative, because LKRES and the backlog reference them; renumber the deferred items to US-21+ in a future PRD revision **with owner approval**. | `open` — Epic D stories are authoritative for now; the specification stays unedited. |
| X-02 | `I5-02` priority: Engine Spec §11 lists it as E1; the backlog splits `I5-02/E0` (live gateway, moved to phase 2) and `I5-02/E1` (A/B extension). | Follow the backlog for sequencing, since it is authoritative for sequencing, and record the split so it is not re-litigated. | `proposed` — applied to sequencing; the split is not yet recorded in a status file. |
| X-03 | Evidence policy at I0: IDD §12 puts it in I0, the backlog in `I4-02`; IDD also implies an I0 seed dataset while Engine Spec `I1-03` seeds canonical skills. | I0 defines evidence contracts, enums and a policy-version placeholder only; enforcement is `I4-02`. I0 fixtures carry an 8–12 skill annotation-only smoke seed; the reviewed 30–60 skill seed is `I1-03`. | `proposed` — applied as the I0 scope boundary for B3, D1–D3 and E1. |
| X-04 | Web-shell milestone: Technical Design §9 puts a minimal API route, React shell and CI in I0; the backlog allocates them to `S1-01`. | The same work is delivered in I0 and reported under `S1-01`, so the backlog stays the single accounting source. | `proposed` — the plan delivers it in I0 and accounts it under S1-01. |
| X-05 | Route prefix: PRD §7 shows `/api/journeys`; Technical Design §6 shows `/api/v1/journeys`. | The PRD labels its table illustrative, not frozen; use `/api/v1` and version the envelope. | `proposed` — `/api/v1` is the prefix for F1/F2 and G1. |

## Recorded clarifications

Two points from plan §18 are not conflicts but are worth recording next to the ADRs:

- `HAS_PREREQUISITE` is stored target→source but scheduled source→target (IDD §3.3). The contract and
  the scheduler must agree on that direction; B2 and B3 encode it.
- "Immutable" records are append-only **within** retention policy and must still be deletable (IDD
  §9). This is why ADR-004 keeps owner and journey columns on every private row and leaves the
  cascade delete, retention and ADR-007 to H4/S6.

## Sources

- [Implementation plan](../../tasks/plan.md) — §4, §6–§7, §9, §12, §17–§18.
- [Technical Design](../roleward-technical-design.md) — stack, layout, persistence, gateway, web
  workspace.
- [Intelligence Engine Specification](../job-readiness-platform-intelligence-engine-spec.md) —
  contracts, error envelope, milestones.
- [Intelligence Design](../job-readiness-platform-intelligence-design.md) — evidence policy,
  retention and deletion boundaries.

## Wave 5–7 close-out decisions (2026-12-06)

- **P.02 parked (owner: 2026-12-06).** `gameplay-01` cannot run through the loop because a scripted response resolves on `(task, prompt_version, output_schema, call_index)` with no scenario dimension, the model gateway is built without a scenario, and fixture research is pinned to the `i2-i4` corpus (F-GOLDEN-11). The owner keeps it for I5's L5.05 rather than changing the fixture framework now.
- **Corpus measured, not claimed.** P.01b computes recall@5 **19/19** over the nineteen questions that carry a supporting label and support precision **26/78** over every passage kept in a top five. The report states both, says the precision target is not met, and its figures are pinned by the test so drift fails the gate. The corpus equals the LKRES §10 size but is not the human-reviewed gold benchmark that spec describes.
- **Clock-bound fixtures are a defect class.** Nine API modules seeded a session at a fixed instant plus twelve hours, so the authenticated surface turned into 401s at 21:30Z (F-FIXTURE-01). Fixtures now use a non-rotting bound; a finite pin in a fixture is a defect, not a detail.

## I5 close-out decisions (2026-12-07)

The run's operational decisions live, with their full options and recommendations, in
`.orca/owner-questions.md` (gitignored). The ones that changed the repository or its contracts:

- **Q-I5-016 — two documents on one progress route.** The step fold and the US-14 report publish
  together at `GET .../path/progress`; the mounted `/progress` keeps its `NextActionReport` contract.
  A step state is never read as a skill state (D-29).
- **Q-I5-020/-023/-026 — client seams the ledger did not card.** `goalGap.ts`, `pathProgress.ts` and
  the reconciliation of `path.ts`, `progress.ts`, `goal.ts`, `goalGap.ts` and `skillProfile.ts` to the
  generated client were authorised as allowlist widenings, each with its test. The provisional fold
  read of `/progress` was removed because the fold is published where it is read.
- **Q-I5-021/-022 — notes are additive v4 and never evidence.** Two documents (`NotebookNoteVersion`,
  `NotebookNoteList`), three routes on the mounted notebook router, an 8 KiB bound and a test that a
  client-chosen note id creates nothing.
- **Q-I5-024/-028 — the skip write was a missing card.** `skipJourneyPathStep` appends one
  `path_step_skipped` event in the transaction that folds, answers the refreshed `ProgressCheck`, and
  is published by the mounted goal router, so it also republished both artefacts.
- **Q-I5-027 — one-click start does not consent for the learner.** The click generates and approves
  with `acknowledge_uncovered: false`; a draft that needs the acknowledgement lands on the plan page.
- **Q-I5-029 — the completion ceiling is an owner decision.** A 1,500-token default truncates this
  model family for some tasks; the live run used the raised 2^16 ceiling and the receipts record cost.
- **Q-I5-030/-031 — the first path version.** F-I5-GOLDEN-01 was parked with four measured
  constraints (import cycle, handler construction, preview writes, version-key collision) and then
  re-opened as F-PATH-FILE-01 with a settled design: the unpinned path read files the version it
  derives, a pinned read and a refusal file nothing, and versions are allocated at
  `current.version + 1`. The store protocol moved to `engine/ports/paths.py`.
- **L5.05/L5.06 parked (F-I5-ASSETS-01).** A project, new-stack or gameplay goal cannot be planned
  because the scripted adapter selects by call index and the planner's context carries no goal
  identifier. The product consequence is stated for CP14: the derived path is served, but such a
  goal has no plan.
- **ADR-014/015/016 stand unchanged.** No I5 card re-opened the goal-first contracts, the rail's
  consent boundaries or the public/guarded split.
