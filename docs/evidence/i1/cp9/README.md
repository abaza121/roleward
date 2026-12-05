# CP9 input-boundary pre-review — input to the owner gate

Reviewer: Orca read-only review worker (`task_6cd694eb6162`) on lane A.
Date: 2026-12-05. Base: `078b8d1`. No repository file was written by the review.

This is input to CP9, not the gate. It found two blockers, two concerns and several
lower-risk items; the fixes and owner decisions are tracked in the backlog.

---

# CP9 pre-review — I1 input boundary (read-only)

**Reviewer lane:** `C:/Users/abaza/orca/workspaces/roleward/oystercatcher`, branch
`abaza121/i1-20-intake-fields` at `ffc44be`, whose tree is identical to `milestone-I1` at `078b8d1`
(`git diff --stat milestone-I1..HEAD` is empty). Working tree left clean; no repository file was
created, modified or committed.
**Dependencies reviewed:** I1.04 (`3a48d8d`), I1.09 (`15288a2`), I1.17 (`60a07a0`), I1.19
(merge `139b50c`), I1.23 (`078b8d1`).
**Scope of this memo:** input only, as instructed. It is input to the owner's gate, not the gate.

## How the evidence was produced

| Evidence | Result |
|---|---|
| `pytest tests/api/test_i1_inputs.py tests/api/test_i1_input_registration.py` | 34 passed |
| `pytest tests/api/test_i1_intake_service.py tests/adapters/test_i1_pdf_preview.py tests/adapters/test_i1_pdf_runtime.py tests/api/test_openapi.py tests/api/test_error_mapping.py tests/security/test_telemetry.py tests/invariants/test_redaction.py` | 206 passed |
| `pytest tests/persistence/test_i1_sources.py tests/architecture/test_boundaries.py tests/contract/test_sources.py` | 44 passed |
| Pyright (LSP) on `api/routes/i1_inputs.py`, `api/i1_intake.py`, `adapters/pdf_preview.py` | 0 diagnostics |
| Live probe: `create_app` on a throwaway DB migrated to `0004`, real session/CSRF/journey routes, no dependency overrides | see the area notes |
| DB scan of the probe database: every column of every table searched for `%PDF-` and for the submitted synthetic text | no PDF bytes anywhere; text only in `records.payload` |
| `openapi-typescript 7.13.0 ../backend/openapi.json` to a temp file, diffed against `frontend/src/api/generated.d.ts` | byte-identical |

All tests ran offline with `PYTHONDONTWRITEBYTECODE=1` and `-p no:cacheprovider`; the probe database
and every temp artefact lived outside the repository and were deleted afterwards.

## Verdicts

| Area | Verdict |
|---|---|
| 1. Scope and existence | **pass** |
| 2. CSRF and replay | **pass** (one wording defect) |
| 3. Body bounds and 413/415 | **concern** |
| 4. Gate order and document safety | **pass** |
| 5. Preview and lineage | **concern** |
| 6. Data handling | **pass** |
| 7. Contract | **blocker** |
| 8. Privacy and deferral | **blocker** |

## 1. Scope and existence — pass

- The scope is built from the session and the path only: `journey_scope` returns
  `Scope(owner_id=<session owner>, journey_id=<path journey>)` (`api/routes/i1_inputs.py:539`), and
  every route depends on it. The owner never comes from a body, query or header.
- The journey guard runs before the media-type check and before a body byte on both unsafe routes:
  `i1_inputs.py:626` then `:636` (save), `:812` then `:822` (preview). The list and read routes guard
  at `:694` and inside `store.read(scope, …)` (`:745`), so existence is decided by the scoped
  statement, never by a second lookup.
- No identity member exists in the submission: `InputSubmissionRequest` is a `StrictModel`
  (`i1_inputs.py:302`) published with `additionalProperties: false`, and the published member set is
  pinned by `tests/api/test_i1_input_registration.py:731-733`. A body naming `journey_id` answers 422
  `{"field": "journey_id"}` (`tests/api/test_i1_inputs.py:1237`). The stored locator is derived by the
  route (`i1_inputs.py:1016`), so no submitted path, filename or URL becomes provenance.
- Foreign and unknown are byte-identical across the list, the read, the save and the preview:
  `tests/api/test_i1_input_registration.py:606` compares `.content` and every header except `date`
  for all four, and `tests/api/test_i1_inputs.py:944` additionally compares a valid, a malformed and
  an oversize body for the save route.
- Ordering claim re-proved live, because it is the one claim a passing suite could hide: with the
  session cookie cleared, `GET /api/v1/journeys/journey:not-a-uuid/inputs` and
  `GET …/journey:not-a-uuid/inputs/source:not-a-uuid` both answer `401 UNAUTHENTICATED`, so the
  session outranks path validation. With a valid session both answer `422 INVALID_DOCUMENT`.

## 2. CSRF and replay — pass

- CSRF is not optional per route: `require_session` refuses an unsafe method whose `X-CSRF-Token`
  does not match the session (`api/auth.py:1131-1133`), and every input route reaches it through
  `principal_scope`. Proven for both unsafe routes, with the session staying valid, at
  `tests/api/test_i1_inputs.py:919`, and again through the real application in the registration
  walkthrough (`tests/api/test_i1_input_registration.py:512`).
- One key per attempt, replay returns the stored snapshot, a changed body conflicts and nothing is
  partial: `tests/api/test_i1_inputs.py:1152`, plus the live probe's four `idempotency_keys` rows for
  exactly four committed writes. The key's bounds and character set are refused with `422
  {"field": "header.Idempotency-Key"}` (`:1175`).
- Stale versions are not reachable through this boundary: an input has no update route and one
  immutable version, so the property reduces to the store's `STALE_VERSION` and the second-version
  refusal already proved by I1.04 (`tests/persistence/test_i1_sources.py`, which passed here
  together with `tests/contract/test_sources.py` and `tests/architecture/test_boundaries.py`). I
  state it that way rather than claiming an HTTP stale-version test that does not exist.
- Defect (documentation, not behaviour): `TextSubmission` says the key is "unique per owner, journey
  and operation" (`api/i1_intake.py:269`), while ADR-004:167 and the store's lookup
  (`adapters/persistence/sqlite/commit.py:1025-1032`) scope it to `(owner_id, operation, key)`.
  Because the request hash includes the journey (`commit.py:993`), reusing one key on a second
  journey of the same owner answers `409 IDEMPOTENCY_CONFLICT` instead of replaying. H2 allows one
  active journey per owner, so this is theoretical today; the docstring is still wrong.

## 3. Body bounds and 413/415 — concern

What holds:

- Caps are `128 KiB + 4096` for the JSON envelope (`i1_inputs.py:189-192`) and exactly
  `MAX_PDF_BYTES` = 10,000,000 for an upload (`:196`), enforced by a `Content-Length` pre-check and
  while streaming, with the stream closed on refusal (`:883-910`).
- Over-cap bodies answer 413, a wrong declared media type answers 415 before the body is read, and
  both read no further (`tests/api/test_i1_inputs.py:1034`, `:1050` for a chunked body with no
  declared length, `:1088` for 415 beating 413, `:1120` for the PDF cap). Exactly the text ceiling is
  accepted (`:1077`) and exactly the PDF cap still reaches the port (`:1134`).

What is weak:

1. **One code, three statuses.** The gate refusals render `INVALID_DOCUMENT` with `413`/`415`
   (`i1_inputs.py:1216-1255`), while `CODE_TO_STATUS` gives that code exactly one row, `422`
   (`api/errors.py:149`), and the module claims one status per code (`errors.py:5-7`). The published
   document therefore lists three statuses for one code, and the envelope body cannot be used to
   derive the status. The deviation is recorded only in a module docstring (`i1_inputs.py:49-58`) and
   a test docstring (`tests/api/test_i1_input_registration.py:29-36`), not in ADR-004 D-06, which is
   where the plan §5 says the HTTP mapping lives.
2. **A second rendering path.** `_gate_refusal` builds the envelope, echoes the request identifier,
   sets `Cache-Control: no-store` and re-applies the security headers by hand instead of calling
   `failure_response` (`api/errors.py:256-301`). Today the copies agree for these two statuses — the
   missing `WWW-Authenticate` and `Retry-After` branches cannot apply — but any future header added to
   the central builder silently misses this path.
3. **The deferral now points at a closed door.** `i1_inputs.py:57` calls folding these into the
   mapping "a reviewable follow-up for `I1.23`, which publishes the contract". I1.23 published the
   contract without it, so the follow-up is now unowned.
4. **The documented text ceiling is unreachable for some legitimate text.** The 4 KiB allowance covers
   1 byte of escaping per 32 bytes of text. A text of exactly 131,072 newlines answers 413 while the
   same-size text of `a` answers 201 (live probe, both at the engine ceiling). The module states the
   trade-off honestly (`i1_inputs.py:185-188`), so this is a usability and clarity gap, not a hidden
   one: the `limit` a client receives is 135,168 while the engine's rule is 131,072.

Can CP9 accept them? The published statuses are real, documented per operation and carry the shared
envelope, so a client observes nothing undeclared in this area. I would accept them only with an
explicit owner decision: either two additive codes (for example `PAYLOAD_TOO_LARGE`,
`UNSUPPORTED_MEDIA_TYPE`) so `CODE_TO_STATUS` regains one status per code and `failure_response`
renders the refusal, or an ADR-004 amendment that records per-operation transport statuses and why
they are not in the table. Without one of those, D-06 reads as false for this boundary.

## 4. Gate order and document safety — pass

- The adapter applies the documented order and nothing else: declared type, signature, size, scan
  verdict, then parse (`adapters/pdf_preview.py:266-270`), matching the port's statement
  (`engine/ports/pdf_preview.py:16-30`).
- Fail-closed scanning is by identity, not equality, so a sloppy adapter returning the string
  `"clean"` still refuses (`engine/ports/pdf_preview.py:611`); an unregistered digest is `UNKNOWN`
  and refuses (`adapters/pdf_preview.py:143-160`). Each gate's precedence is pinned
  (`tests/adapters/test_i1_pdf_preview.py:767`, `:810`, `:827`, `:863`, `:878`), including that a
  non-clean verdict refuses before a parser is constructed
  (`tests/api/test_i1_inputs.py:1299`, `tests/api/test_i1_intake_service.py:1150`).
- Encrypted, active-content, malformed and image-only documents are refused with their own kinds
  (`adapters/pdf_preview.py:193-215`, `:321-364`); the page count is bounded before extraction
  (`:203-206`) and the time bound is checked before the loop and after every page (`:207-213`);
  extraction text is bounded at 128 KiB in the builder (`engine/ports/pdf_preview.py:725-731`).
- No external process: `PARSER_CONFIGURATION` sets `jbig2dec_binary=None` and is applied for the whole
  read (`adapters/pdf_preview.py:109`, `:197`), proved by
  `tests/adapters/test_i1_pdf_preview.py:1248`, with the module's imports and temp-file behaviour
  pinned at `:1269` and `:1290`.
- Honest limits remain honest: a single pathological page can overrun the 5 s bound inside the
  library, and the module says so instead of claiming process isolation (`ports/pdf_preview.py:60-66`).
  The active-content walk is a refuse-list, so an unrecognised annotation subtype still previews
  (`adapters/pdf_preview.py:315`); that is a stated policy choice, not an accident.

## 5. Preview and lineage — concern

What holds:

- A preview mints no identifier, writes nothing and returns `authoritative: false`
  (`api/i1_intake.py:332-355`), proved by row/run/key counts before and after
  (`tests/api/test_i1_inputs.py:1256`, `tests/api/test_i1_intake_service.py:1085`) and by the live
  probe, where the preview left no record, run or key behind.
- A confirmation saves a new immutable version 1 and derives lineage server-side: `edited` from the
  hash comparison and locator retention from the port's own reconstruction check
  (`api/i1_intake.py:1021-1044`, `:1080-1110`), so a forged locator is dropped rather than trusted
  (`tests/api/test_i1_intake_service.py:1245`), an edited text drops every stale locator (`:1169`) and
  an unedited one keeps them (`:1203`). A replay of an identical confirmation returns the stored
  lineage (`:1341`), which is sound because the request hash covers the whole stored record including
  lineage (`adapters/persistence/sqlite/commit.py:694-699`).
- Lineage persists: `CapturedPreviewLineage` is stored beside the text
  (`engine/contracts/sources.py:157-183`) and reads back through the engine
  (`tests/api/test_i1_intake_service.py:1273`, `:1314`).

What is weak:

- **The published read cannot report lineage.** `POST` returns `lineage` and `locator`
  (`IngestedSourceResult`, `openapi.json` schema), but `GET /api/v1/journeys/{journey_id}/inputs/{input_id}`
  returns neither (`StoredInputResult` = summary + `text` + `authoritative`; `i1_inputs.py:411-427`,
  `:1117-1140`). The live probe confirms the asymmetry: save result keys include `lineage` and
  `locator`, read keys do not.
- That contradicts the application service: "The derived lineage is stored beside the snapshot, so a
  reload reports the same preview hash, edited flag, capture date and retained-locator answer"
  (`api/i1_intake.py:67-69`). A reload through the published contract reports none of them.
- `captured_at` is always `None` on this path, by design and documented
  (`engine/contracts/sources.py:175-177`); the checklist's "capture date" therefore persists as null,
  and the plan's lineage claim should say so.
- Lineage is provenance over **text**, not over the document: the PDF bytes are deliberately not
  stored, so a confirmed text is bound to the preview hash the client echoed and to nothing about the
  upload itself. That is the right privacy trade-off, but the contract description should not read as
  document provenance.

## 6. Data handling — pass

- The audit record is a closed seven-field set — action, outcome, code, request id, journey, input,
  content hash (`i1_inputs.py:1392-1426`) — and the test proves the exact field set, that a scope
  refusal records no journey, and that no submitted text, preview text or fixture path appears
  (`tests/api/test_i1_inputs.py:1428`).
- Refusals are rebuilt from static messages (`i1_inputs.py:1177-1215`), and a typed failure is not
  logged with a traceback (`api/errors.py:333-350`; only the catch-all logs, `:412-420`), so the
  pypdf `__cause__` chain cannot carry document text into a log.
- No refusal body echoes content (`tests/api/test_i1_inputs.py:1484`); the adapter proves that for
  every kind, including no path, bytes, page text or scanner detail
  (`tests/adapters/test_i1_pdf_preview.py:1121`).
- The DB scan of a real probe database found no `%PDF-` in any column of any table, and the submitted
  synthetic text only in `records.payload` — the authoritative snapshot. No raw upload reaches
  storage, and there is no temp file to clean (`tests/adapters/test_i1_pdf_preview.py:1290`).
- Telemetry vocabulary is unchanged: the route adds no event and only records the typed code
  (`record_error_code`, `api/telemetry.py:471-482`), and `DOMAIN_EVENTS` is pinned against
  `TelemetryEvent` (`tests/security/test_telemetry.py:414`).

## 7. Contract — blocker

- Mounting and scoping are right: the router is included unconditionally (`api/app.py:318`), the four
  operations are published, and every environment serves them identically while only `dev` adds the
  fixture routes (`tests/api/test_i1_input_registration.py:671`).
- The document is regenerable and drift-gated: committed `openapi.json` equals a fresh export
  (`tests/api/test_openapi.py:66`), CI checks it and re-generates the client
  (`.github/workflows/ci.yml:81`, `:124-127`), and my regeneration of
  `frontend/src/api/generated.d.ts` from the committed document is byte-identical.
- Schemas carry no secret or private shape (the published input schemas are the route's own models,
  `FORBIDDEN_CONTRACT_TEXT` at `tests/api/test_i1_input_registration.py:150-158`), and every reference
  resolves (`:754-756`).
- **Blocker: the save route emits a 503 the contract does not declare.** `POST
  /api/v1/journeys/{journey_id}/inputs` documents `201, 401, 403, 404, 409, 413, 415, 422`
  (`i1_inputs.py:572-580`, `openapi.json`), but a refused fixture URL raises the acquisition failure
  (`i1_inputs.py:999`) whose `BLOCKED` kind maps to `SOURCE_UNAVAILABLE`
  (`engine/ports/source_acquisition.py:173`), answered as 503. The live probe returns
  `503 SOURCE_UNAVAILABLE` for `https://roles.example.test/postings/members-only`, and the suite
  asserts the same (`tests/api/test_i1_inputs.py:1401-1426`, `:1504-1505`). The consequence is in the
  generated client: `createJourneyInput` has no `503` member, so a typed caller cannot represent the
  paste-fallback refusal that PRD US-02 AC2 is built on. No component calls the operation yet, so
  nothing breaks today; the contract is still wrong.
- Note for the same fix: the preview route documents its 503 correctly (`i1_inputs.py:766-775`), so
  the omission is local to the save route.

## 8. Privacy and deferral — blocker

- Deletion is still explicitly deferred and correctly stated: the inventory's "Deletion does not
  exist" section names S6-03 and the S6/I4 controls (`docs/privacy/data-inventory.md:85-88`), and the
  route docstring repeats the deferral rather than implying a control exists
  (`i1_inputs.py:84-86`). No retention claim is made for the new flow — the inventory says
  "Not applicable" for it.
- **Blocker: the inventory does not describe the flow this boundary just created.** The document still
  presents itself as "Build: H1 accounts and sessions, H2 …, H3 …, H4 …, H5 local telemetry"
  (`docs/privacy/data-inventory.md:3-4`) and its row for "Job advert, CV, source pack, assessment,
  evidence and notes" still reads "Nothing. No route, table access or file handling accepts them …
  None … Not applicable" (`:49`). Both are now false: authenticated routes accept pasted job and CV
  text and private PDF uploads, and `records.payload` stores that text with no purge job, no deletion
  control and a provisional 90-day obligation nobody enforces. ADR-007's own revisit trigger — "a new
  data category, table, log field or processor appears" (`docs/decisions/ADR-007-data-inventory-and-retention.md:101`)
  — has been met and not acted on; the ADR still says "S2 (uploads) will add rows" (`:87`).
- The audit log is a new log field set that the inventory's operational-log row does not mention: that
  row promises "No bodies, headers, query strings or tokens" but not the journey identifier, input
  identifier and content hash this boundary now writes to `roleward.api.inputs.audit`. Under D-09 and
  the telemetry vocabulary, journey identifiers are deliberately kept out of telemetry; putting them
  in a log is a decision that has to be recorded, not inherited.
- The synthetic-only limit still holds and must be restated for the new flow: only the committed
  fixture PDF (`634d6c72…`) can reach a clean verdict, and the URL port resolves only its frozen
  `.test` locators, so no real CV can be previewed today. That is a property of the adapters, not of
  the inventory, and the inventory is where a privacy reviewer would look.

## Required before the owner signs CP9, ordered by risk

1. **Update the privacy record with the new category (area 8).** Add the private-text/PDF-preview row
   to `docs/privacy/data-inventory.md` (storage `records.payload`, preview writes nothing, no purge,
   no deletion, synthetic-only), correct the "Nothing/None" row and the "Build:" line, add the audit
   log's field set to the operational-log row, and record the revisit in ADR-007. Risk if skipped: a
   sign-off is given against an inventory that omits the first real personal-content flow.
2. **Publish the missing 503 on `createJourneyInput` (area 7).** Add the response with the preview
   route's wording, regenerate `openapi.json` and `frontend/src/api/generated.d.ts`, and add a test
   that every status a refusal path can answer is declared on the operation. Risk if skipped: the
   contract and the client are wrong about the exact path PRD US-02 AC2 depends on.
3. **Decide the 413/415 versus `INVALID_DOCUMENT`/422 deviation (area 3).** Either add two codes and
   route the gate refusals through `failure_response`, or amend ADR-004 D-06 to record per-operation
   transport statuses and why they sit outside `CODE_TO_STATUS`; delete the "follow-up for I1.23"
   note (`i1_inputs.py:57`) in the same change. Risk if skipped: D-06's single-mapping claim is false
   for the boundary the owner is signing, and the envelope's `code` no longer predicts the status.
4. **Decide the lineage surface (area 5).** Either add `lineage` (and the `locator` the read also
   omits) to `StoredInputResult`, or correct `api/i1_intake.py:67-69` and state that lineage is
   storage-only. Risk if skipped: a signed-off claim that a reload reports provenance that the
   published API cannot return.
5. **Record how the audit trail is delivered.** `roleward.api.inputs.audit` logs at INFO and needs an
   operator logging configuration; with the default root level (WARNING) the record is never emitted
   (measured: `isEnabledFor(INFO)` is false), and a refused upload leaves no database row at all. Say
   either that US-03 AC3's auditability depends on that configuration, or that it is not delivered by
   default. Risk if skipped: the acceptance claim rests on a test that sets the level.
6. **Bring `docs/backlog-status.md` up to date.** Its I1 table ends at I1.12 and the header still says
   "wave 4 is closed and wave 5 is authorised", so I1.17, I1.19 and I1.23 carry no recorded evidence
   even though they are merged on `milestone-I1`. The gate record cannot cite cards the ledger does
   not list.

## Lower-risk suggestions, separately

- Fix the stale docstrings in the reviewed module: "deliberately **unmounted**" (`i1_inputs.py:3-4`),
  "closed three-way vocabulary" against four members (`:294`), "`I1.23` publishes this description
  when it mounts the router" (`:458`), and the same unmounted claim in
  `tests/api/test_i1_inputs.py:5-6`. Also `InputAuditAction` says "the two requests that touch an
  upload" (`:281-291`) although `SAVE_INPUT` also covers a paste.
- Fix the idempotency wording in `api/i1_intake.py:269` to owner+operation, matching ADR-004:167.
- Consider raising `SUBMISSION_ENVELOPE_BYTES` or decoding against the declared length so a text at
  the 128 KiB ceiling with ordinary newlines is not refused; if not, say in the client's copy that the
  transport counts escaped bytes.
- Report the 131,072-byte text ceiling rather than the 135,168-byte transport cap when the body was
  within the transport allowance and the decoded text is what failed.
- Add a chunked-over-cap test for the PDF route; only the text route exercises the no-length path even
  though both share `_bounded_body`.
- Record the decision that a paste/upload locator is `paste:<journey>` / `upload:<journey>`
  (`i1_inputs.py:1016-1034`) — stable and retry-safe, but not unique per input, so it cannot identify
  a document on its own.
- Consider a per-owner throughput or concurrency bound on the upload and preview routes: the transport
  buffers up to 10 MB per request on the event loop and there is no budget besides the per-request cap.
- State in the contract that lineage proves text provenance, not that the confirmed text came from the
  document that was previewed.

## Could not verify offline

- Real-server behaviour for a body refused mid-stream (ASGI-direct TestClient here, uvicorn in a
  deployment), including whether a closed request stream is drained cleanly.
- Any operational URL transport and any operational scanner: only the frozen fixture adapters exist,
  and the plan's "explicit outstanding URL/PDF/provider acceptance" (`tasks/plan.md:865`) still needs
  its owner-facing statement for CP9.
- `pypdf 7.2.0` against adversarial documents beyond the fixtures: recursion, decompression and
  resource limits inside the library are not proved here, and the port does not claim them.
- Whether a deployed process actually delivers the audit and access logs: the repository configures no
  logging and documents no logging prerequisite.
- The browser intake controls' wiring to these routes: `frontend/src/features/intake/` is a component
  shell today and no code calls `createJourneyInput`, `previewJourneyInputPdf` or `listJourneyInputs`.
