# Data inventory and retention defaults

Status: draft for owner sign-off · Evidence for the proposed ADR-007 · Build: H1 accounts and
sessions, H2 journey create/read/resume, H3 form, H4 disclosure page, H5 local telemetry, the I1 input
boundary (synthetic paste, fixture URL and PDF preview only) and the I2–I4 milestone (revision `0005`:
plans, lessons, notebooks, passages/FTS5, projections, deletion receipts and the spend ledger, with the
journey export, local journey/account deletion and an opt-in live provider).

This inventory records what the current build stores, where, for how long and whether the learner can
get it back or have it removed. It describes the code as it is, not the product this repository is
working towards, and it names the parts that do not exist yet instead of implying that they do.

It is not a privacy policy, a legal opinion or a record that a review happened. Every retention number
below is **provisional pending legal review**, and the three windows are applied only by one explicit
operator command, `python -m roleward.dev purge-retention`, which nothing schedules; the deployed
scheduling planned for S6 does not exist. Local journey and account deletion and the journey export
exist from I2–I4 and are verified by tests, which is narrower than the deployed controls the sign-off
rows still require. **No real CV, job advert or learner data may enter this system** until the
[sign-off checklist](sign-off-checklist.md) is complete and those controls are verified.

## How this inventory was derived

- Tables: `backend/roleward/adapters/persistence/sqlite/metadata.py` and the seven revisions in
  `backend/migrations/versions/` (`0001_init`, `0002_accounts_and_sessions`,
  `0003_one_active_journey`, `0004_i1_records`, `0005_i2_i4_derived`, `0006_goal_layer`,
  `0007_analysis_work_items`). `0005` adds `lessons`, `plan_documents`, `notebooks`,
  `passages`/`passage_fts`, `projections`, `deletion_receipts` and `spend_ledger` plus the runner and
  journey pointer columns; `0006` adds `goals` and `skill_profiles` with the projection-kind check;
  `0007` adds `analysis_work_items` and its indexes.
- Credential and session handling: `backend/roleward/api/auth.py` and
  `backend/roleward/adapters/persistence/sqlite/accounts.py`.
- Log content: `backend/roleward/api/middleware.py` (request identifier and access log).
- Contract-defined journey shape and storage: `backend/roleward/engine/contracts/journey.py`,
  `backend/roleward/api/journeys.py`, `backend/roleward/api/routes/journeys.py` and revisions `0003`
  and `0005`. H2 creates, lists, reads and replaces one active journey per account; the commit path
  writes the authoritative `journey` record, the `journeys` read-model row, the operation run and the
  replay key, and `0005` adds the active-plan, profile and job-snapshot pointers.
- I2–I4 storage and removal: the adapters under `backend/roleward/adapters/persistence/` (`notebook`,
  `passages`, `lessons`, `plans`, `sessions`, `assessment`, `evaluations`, `projections`, `exports`,
  `memory`, `spend` and `deletion`), `backend/roleward/engine/runtime/notebook.py` (packs, retrieval,
  private admission, live search), `evidence.py`, `readiness.py`, `export.py` and `deletion.py`. The
  deletion inventory and receipt counts are fixed by `JOURNEY_DELETION_TABLES` in `deletion.py`.
- Telemetry: `backend/roleward/api/telemetry.py` defines the closed vocabulary and the local JSONL
  sink; `backend/roleward/api/middleware.py`, `errors.py`, `routes/auth.py` and `routes/journeys.py`
  are its only emitters. The sink is `off` by default and has no transport, scheduler or database
  table.
- Absences were checked, not assumed: no remote analytics or telemetry transport exists, no purge or
  backup runs on a schedule because both are explicit operator commands, and there is no deployed
  deletion control. The live provider transport exists only behind `ROLEWARD_LLM_MODE=live` with an
  operator key (LIVE.01); fixture mode is the default and makes no provider call. The search URL-hash
  cache is an in-process structure with a bounded window and entry count, not a stored table.
- The dependency and retention positions are recorded in
  [ADR-002](../decisions/ADR-002-persistence.md) and
  [ADR-004](../decisions/ADR-004-identity-scope-versioning-errors.md) (D-05, D-09).

## Data categories

The server operator can read every row below in the SQLite file and the storage path; there is no
encryption at rest and no operator app. Rows whose "Who can read it" cell names the authenticated
owner are also returned through the scoped `/api/v1` routes and to nobody else. The browser receives
only what those routes return; it never holds a database credential or a model key. `journey_id` NULL
is how public or owner-scoped sources stay outside a journey deletion.

| Category | What is recorded | Purpose | Storage location | Who can read it | Retention | Export or delete today |
|---|---|---|---|---|---|---|
| Account | Email address (trimmed and lower-cased), Argon2id password hash, owner identifier and account creation time | Sign-in, and the owner the scoped rows hang off | SQLite file: `accounts`, with an anchor row in `owners` | The service compares the email at sign-in and never returns it; the operator reading the file; the browser holds only the session cookie | No value is set for accounts. The row stays until it is deleted or removed by hand | Account deletion removes the credential, sessions and every journey in one transaction and returns a hashed receipt (I4.09); there is no account export |
| Session | SHA-256 hash of the opaque cookie token, CSRF token in clear, issue and expiry instants, owner identifier, session identifier | Keep one signed-in browser signed in server-side; check unsafe requests against the CSRF token | SQLite file: `sessions` | The signed-in browser presents the opaque token, the service compares its hash; the operator reading the file | Expires twelve hours after issue. A logout deletes the row, and presenting an expired session deletes it then; a session that is never presented again stays until account deletion or manual removal | Signing out removes the current session row; account deletion removes every session (I4.09) |
| Journey read model | Journey identifier, owner, mode, status, title, target date, hours per week, per-week capacity minutes, update time and version, beside the authoritative `journey` record (id, constraints, creation time) and the active plan, profile and job-snapshot pointers `0005` added | Create and resume the account's one active preparation journey; supply the constraints a plan version is validated against | SQLite file: `journeys` and `records`, written in one commit by `POST /api/v1/journeys` and `PATCH /api/v1/journeys/{id}` | The authenticated owner through the scoped journey routes; the operator | No value is set for journeys. The journey-content default (90 days after last activity, provisional) is the intended bound, and `python -m roleward.dev purge-retention` enforces it as a manual, dry-run-capable command; no scheduler calls it | Journey deletion removes the row and its derived inventory in one transaction (I4.07); account deletion removes every journey; there is no journey export |
| Versioned records, event journal, operation runs and replay keys | Record payloads with content hashes, journal events, operation state with model and prompt versions plus usage, and request/response hashes of replay keys | Authoritative versioned state, append-only history, operation provenance and an idempotent commit path | SQLite file: `records`, `events`, `operation_runs`, `operation_run_checkpoints`, `idempotency_keys` | The authenticated owner through the scoped routes that publish the record; the operator | Journey-scoped records fall under the 90-day journey default (provisional); owner-scoped rows have no confirmed value | Journey and account deletion remove every journey-owned record version, event, run, checkpoint and replay key; owner-scoped rows with no journey stay |
| Skill profile (M5, owner-scoped) | Canonical skill identifiers, a closed self-reported level per skill, optional source-backed experience references, the learner's corrections, a version and an update time. No evidence record, no assessed state and no free-form psychological profile | Set the starting point and priority for a goal, and feed the validation step in the path | SQLite file: the record store (`record_type = skill_profile`), owner-scoped with no journey; the M5 migration adds whatever row the implementation needs | The authenticated owner through the profile route; the operator | D-09 sets no value for account-scoped rows; the profile is retained until account deletion | Account deletion removes it in the same transaction as the credentials and journeys; journey deletion deliberately leaves it, because it outlives one goal; there is no profile export, and only the derived plan/path labels are exported |
| Goal, goal targets, path and progress (M5) | Goal type (role/project/new stack), title and target outcome; target skills with basis, priority, depth and the learner's add/remove revision; the versioned path steps and their state; the derived progress projection | Derive and explain the gap, the learning path and the next step for every goal type | SQLite file: `records` (`goal`, target revisions), `projections` (`path`, `progress`), and the M5 migration's path tables | The authenticated owner through the goal, gap, path and progress routes; the operator | Journey-content default (90 days after last activity, provisional); the path and progress are derived and rebuildable at pinned versions | Journey and account deletion remove the goal, targets, path and progress; a removed target never deletes an employer requirement or evidence; the export carries the goal, gap summary and path with every self-report labelled, never raw profile content |
| Plan versions and plan documents | The frozen `PlanVersion` (objectives, activities, prerequisites, weekly minutes and approval state), the activity, objective and rubric records it references, and the rendered `PlanDocument`: Markdown, the eight sections, three appendices, validated narratives and a content hash. Appendix B is the standalone master prompt assembled from records and names no owner, journey or plan identifier | Present and export one deterministic plan; freeze the material an attempt is judged against | SQLite file: `records` (`plan`, `activity`, `objective`, `rubric`), `plan_documents`; the pointers on `journeys` | The authenticated owner through the plan and export routes; the operator | Journey-content default (90 days after last activity, provisional) | Journey and account deletion remove the versions and the document; the export note carries the rendered plan and appendices, never raw record payloads |
| Source packs, snapshots and passages | A `pack:<uuid7>` version naming the activity and objective versions, the authorised snapshots, coverage facets, unresolved reasons and its `ready`/`limited`/`blocked` status; each captured snapshot holds exact normalised text, SHA-256, locator, version, access and reuse state and research provenance (provider, query, rank, title, canonical URL, licence). The derived index holds chunk text, offsets, locator and FTS5 rows for authorised passages only | Find, cite and retrieve authorised evidence for a lesson and a turn | SQLite file: `records` (`pack`, `source`), `passages`, `passage_fts`; the search URL-hash cache is in-process memory only | The authenticated owner through the notebook, citation and source-card routes; the operator; a live provider receives no candidate, CV, note or answer field | Journey-content default (provisional); passages are derived and rebuildable at the same boundaries | Journey and account deletion remove packs, passages and their FTS rows in one transaction; a source with `journey_id` NULL (a public or owner-scoped source) stays byte-identical; the export carries only the metadata-only manifest |
| Notebook selection and private uploads | One `notebooks` row per journey: selected plan version, selected and excluded snapshot identifiers, active pack versions, note identifiers and an optimistic version. A private upload is a `source` record of kind `notebook_upload` with journey-private visibility, available and permitted state and preview lineage; its eligible passages are indexed only after confirmation, and an unconfirmed preview writes nothing | Keep the learner's chosen sources and admit their own material | SQLite file: `notebooks`, `records` (`source`, `note`), `passages` | The authenticated owner through the notebook routes; the operator; a private source is never shared, public or sent to search | Journey-content default (provisional) | Journey and account deletion remove the notebook, the uploads and their passages; an excluded source leaves future retrieval while its historical citation becomes honestly unavailable; `DELETE /api/v1/journeys/{id}/sources/{source_id}` deletes one source's payload, passages and FTS rows without touching evidence (B5.04), and an excluded source remains the reversible control |
| Private notebook notes (I5) | One versioned `note:<uuid7>` per note: the learner's own text, an optional source reference, an optional objective reference and the stored version. Bounded at 8 KiB; no timestamp is stored in the note itself, and the notebook row appends the note identifier. The record is structurally not evidence: it carries no method, assistance or claim-direction field | Private preparation text the learner keeps beside an activity; never used for extraction into a claim, a judgement or an evidence record | SQLite file: `records` (`record_type = note`), the note id in `notebooks` | The authenticated owner through the three notes routes; the operator; nothing is sent to a provider | Journey-content default (provisional); removed with the journey | Journey and account deletion remove the note and its notebook reference; there is no note export and no note-as-evidence path |
| Lessons and frozen rubrics | One immutable `lessons` row per `(activity_id, version)`: body, exercise, pinned pack, objective and rubric versions, citation manifest (including limited-mode acceptance provenance) and content hash. The frozen criteria are `rubric` records and the objective version is an `objective` record | Deliver the exercise and the rubric an attempt is judged against, without letting a later refresh change a prior attempt | SQLite file: `lessons`, `records` (`rubric`, `objective`, `activity`) | The authenticated owner through the lesson and session routes; the operator | Journey-content default (provisional); an identical pin set is reused and a refresh creates a new version | Journey and account deletion remove the lessons and rubrics; a prior version is never edited, and lesson bodies are not exported |
| Study sessions | One `session:<uuid7>` record: lesson pin, latest committed-turn pointer, interrupted draft and status | Resume the same activity with its last exchange and draft after a reload | SQLite file: `records` (`session`), `events` (the committed turn) | The authenticated owner through the session routes; the operator | Journey-content default (provisional) | Journey and account deletion remove the session, its turns and its draft |
| Tutor turns and provisional streams | Committed learner and tutor turns and exposure events are append-only `events` rows carrying the validated answer, citation manifest, assistance state and time; the interrupted draft is a field of the session record; SSE deltas are provisional request-memory text | Conversation history, honest exposure and resumability without persisting an unvalidated answer | SQLite file: `events`, `records` (session draft) | The authenticated owner through the tutor and session routes; the operator | Journey-content default (provisional); append-only within retention and still deletable | Journey and account deletion remove the turns and the draft; provisional deltas disappear with the response and were never stored |
| Attempts, evaluations and reviews | An immutable `attempt:<uuid7>` record with the bounded response text, attempt ordinal, assistance and pinned lesson and rubric versions; one `evaluation:<uuid7>` per judgement with per-criterion results, exact response excerpts, rationale and the runtime aggregate; a learner review, dispute or resolution is an `observation` record. A validated observation is minted inside the assessment commit with its evidence and attempt references (I5.09); it can resolve and never changes a skill state | Judge the attempt against the frozen rubric, keep history and let the learner dispute it | SQLite file: `records` (`attempt`, `evaluation`, `observation`) | The authenticated owner through the assessment and progress routes; the operator | Journey-content default (provisional); older attempts are never mutated | Journey and account deletion remove every version; history survives within the journey and is never edited in place; not exported |
| Evidence and skill projections | One `Evidence` record per accepted evaluation (method, assistance, rubric version, attempt, scope and objective), suspected `observation` records, and the derived `projections` row of kind `skill_state` with folded state, payload, hash and journal watermark | Deterministic evidence and a non-averaged skill view | SQLite file: `records` (`evidence`, `observation`), `projections` | The authenticated owner through the progress and readiness routes; the operator | Rebuilt at a watermark; journey-content default (provisional) | Journey and account deletion remove evidence and the projection; a rebuild reproduces the same payload, hash and watermark |
| Readiness and next-action reports | `projections` rows of kind `readiness` and `next_action`, keyed by plan version: per-requirement coverage states and counts, review flags, evidence and objective identifiers and the deterministic recommendation. No percentage, score or hiring probability | Show preparation coverage and one next action with its reason | SQLite file: `projections` | The authenticated owner through the readiness and progress routes; the operator | Rebuilt at a watermark; journey-content default (provisional) | Journey and account deletion remove the rows; not exported |
| Journey exports | One `projections` row of kind `export`, keyed by the approved plan version: plan pin, the complete rendered Markdown (eight sections, three appendices and the metadata-only source manifest: snapshot id and version, title, publisher, fetched date, access and verification state, reuse licence, objective and pack links and unresolved facets) and its SHA-256. The manifest never prints a locator; the export admits no source text, excerpt, file path or book prose, and the mounted route never requests submitted answers | Let the learner download one deterministic Obsidian note | SQLite file: `projections`; the download is served to the browser and not written to the storage path | The authenticated owner through the export route and download; the operator | Journey-content default (provisional) | Journey and account deletion remove the note; a different render under the same approved version is refused `STALE_VERSION` rather than overwritten; the manifest is metadata-only by contract |
| Deletion receipts | The target, the deleted journey identifier (NULL for an account), one count per store family, the deletion instant and the receipt hash. No title, payload, excerpt or further identifier | Prove a deletion happened without retaining what was deleted | SQLite file: `deletion_receipts` | The caller receives it in the deletion response; there is no listing route; the operator can read the row | Retained past the content it describes; D-09 sets no value. A journey receipt stays until an account deletion; an account deletion removes prior receipts and writes its own | Removed by a later account deletion; not exported |
| Live model spend | Owner, journey and run identifiers, model, input, output and cached token counts, integer `cost_micro_usd` with its `reported`, `estimated` or `unknown` basis, and the record time. No prompt or response text and no key | Enforce the $30 hard cap and report real spend | SQLite file: `spend_ledger`; the CP13 reports in `docs/evidence/i2/cp13/` carry aggregate counts and costs only | The operator and the ledger command; no product read route | Accounting record; D-09 sets no value; removed with its journey or account scope | Journey and account deletion remove the rows; the evidence reports keep aggregates, not prompt text |
| Live model request content (synthetic only) | The prompt, the pinned inputs and the response held in request memory for one call; the validated result and its run provenance are stored as records and rows. The operator key is a server-side `SecretStr` read from the environment and never stored | Produce a live answer when an operator opts in | Request memory; `records` and `operation_runs` for the validated result; the configured provider receives the request | The server process and, in live mode, the configured provider; never the browser, telemetry or a log | The provider may retain what it receives; no provider retention is assumed (ADR-013) | Only the validated result is stored and it is removed with the journey or account; no key or prompt text is stored |
| Live search provenance and cache | In the pack payload: provider family, public query, rank, title, canonical URL, fetch outcome, access and licence state and a citation-only excerpt; the URL-hash cache holds provider JSON in process memory keyed by a SHA-256 digest of the URL, with a bounded window and entry count | Find current public context for a missing facet and cite it exactly | SQLite file: `records` (`pack`), `passages`; the cache is in-process memory only and is not persisted | The authenticated owner through the notebook source cards; the operator | Journey-content default (provisional) for the plan and excerpts; the cache is derived and rebuildable | Journey and account deletion remove the provenance and excerpts; the cache ends with the process; the export carries only the metadata manifest, never a quote or a copied page |
| Operational request log | Request identifier, method, path, response status and duration in milliseconds. No bodies, headers, query strings or tokens | Diagnose failures and latency | Log stream of the server process, not the database | The operator only | D-09 names no value for this stream, so none is asserted here. An open item for legal review | No access, export or delete through the product |
| Telemetry | Closed event name, UTC time, request identifier, method, matched route template, status, duration and, on a failure, the typed error code. No email, password, token, CSRF value, owner or journey identifier, title, query string, body or response body | Diagnose requests and the fixed account and journey actions; never product profiling | Off by default. In local mode, `<storage path>/telemetry/events-YYYY-MM-DD.jsonl` on the server | The operator only | 30-day value (provisional). `purge_expired` implements it and `purge-retention` calls it as a manual command with a dry run; no scheduler calls it, so files stay until an operator removes them | No access, export or delete through the product; an operator removes files by hand |
| Private job/CV text (synthetic only) | Exact normalised UTF-8 text, its SHA-256 hash, source identifier and version, capture/commit metadata and preview lineage (preview hash, edited flag, locator retention, nullable capture date). No raw PDF bytes | Save the learner's authorised job or CV input for extraction and review | SQLite file: `records` (`record_type = source`, text in the payload), `operation_runs` and `idempotency_keys`; written by `POST /api/v1/journeys/{id}/inputs` and the PDF confirm path | The authenticated owner through the scoped status, requirements and gaps reads (there is no raw-text read path, F-29); the operator | The journey-content 90-day default (provisional) is the intended bound; `python -m roleward.dev purge-retention` applies it when an operator runs it, and nothing schedules that run | Journey and account deletion remove the row in one transaction (I4.07/I4.09); there is no raw-text export |
| PDF preview (transient, synthetic only) | Extracted page text held in request memory for the preview response. No PDF blob, file path or page bytes are stored | Show an editable preview before the learner confirms | Request memory only; a refused or unconfirmed preview writes nothing. A confirmed preview writes the private text row above | The requesting owner for that response only; not stored | Not stored | Not applicable |
| Input audit log | Action, outcome, typed error code, request, journey and input identifiers and content hash. No text, filename, path, page content or scanner detail | Diagnose and audit input handling without retaining content | Server log stream (`roleward.api.inputs.audit`), not the database | The operator only | No value assigned; open with the operational log retention item in D-09 | No access, export or delete through the product |

Two clarifications matter for reading the table.

- The `owners` row is a principal anchor, not a second identity: it carries only an owner identifier
  and a creation time, and the account row references it.
- The password itself is never stored, logged, echoed or exported. The session cookie carries an
  opaque token whose hash is the only form in the database, so a database read cannot be replayed as
  a session. The CSRF token is stored in clear because the client must echo it back; it is not a
  sign-in credential.

## Retention: provisional values, operator-run

D-09 fixed the following values as provisional pending legal review. Restating them here does not turn
them into approved policy, and none is applied automatically: the three windows are implemented in one
explicit operator command, `python -m roleward.dev purge-retention`, which nothing schedules.

| Obligation | Provisional value | What enforces it today |
|---|---|---|
| Journey content | 90 days after the last activity | `python -m roleward.dev purge-retention` deletes a journey past the window through the product's own deletion path; nothing schedules the command. |
| Telemetry | 30 days | `purge_expired` in the local sink deletes event files older than 30 days and `purge-retention` calls it; no scheduler or startup action does, so files stay until an operator runs the command. |
| Backups | 14 days | Backups are created by `python -m roleward.dev backup`, kept at most 14 days by the purge that applies this window, and a restore must be verified with `--restore-drill`; nothing schedules either command. |
| Provider retention | None assumed | Nothing. Fixture mode makes no provider call; the opt-in live mode is implemented and was used for synthetic cases under the owner's ledger (LIVE.04/LIVE.05), so no provider-retention guarantee is relied on. |

Three statements follow from that table, and a fourth covers the families D-09 does not name.

1. Every number is **provisional pending legal review**. None is an approved retention policy.
2. **No purge is scheduled.** Nothing in this build deletes data on a timer: `purge-retention` applies
   all three windows when an operator runs it, so expiry is a manual operator action and an expired
   session row stays in the file until it is either presented again, signed out or removed by hand.
3. The log stream and account rows are not covered by a confirmed value. Both are open items for the
   legal review rather than gaps this document silently fills.
4. The spend ledger and deletion receipts have no set retention value either. A receipt outlives the
   content it describes until a later account deletion removes it; the spend ledger is removed with
   the journey or account scope it names. Neither is exported.

## Deletion and export today

- **Export exists for one approved plan.** `POST /api/v1/journeys/{journey_id}/export` renders and
  files the deterministic note, and `GET /api/v1/journeys/{journey_id}/export?plan_version=N`
  downloads the filed bytes as `text/markdown; charset=utf-8` with a filename built only from the plan
  version. The source manifest is metadata-only: snapshot id and version, title, publisher, fetched
  date, access and verification state, reuse licence, objective and pack links and unresolved facets.
  It never prints a locator (a private file path or the employer's posting URL), source text and
  excerpts are not representable, and free-text metadata passes a redaction guard. A source no pack
  linked to an objective is omitted with a warning, which is how a CV or job-text snapshot stays out.
  A journey-private upload a pack did link to an objective is objective-linked, so its redacted title
  and publisher can appear; no visibility check excludes it by kind, and that is the recorded
  export-privacy dependency. The page states what the render omits (W.08; F-WEB-16 records that the
  download name and the page's `obsidian.md` wording disagree).
- **Local deletion exists and is transactional.** `DELETE /journeys/{id}` and `DELETE /api/v1/account`
  require the expected version, CSRF and an explicit confirmation; one `BEGIN IMMEDIATE` transaction
  removes the journey or every journey of the owner with its derived inventory, then writes a hashed
  receipt with per-family counts (I4.07/I4.09). The M5 skill profile is owner-scoped: journey deletion
  leaves it, and account deletion must remove it in the same transaction. The tests prove a stale
  version writes nothing, an injected failure rolls the inventory back, no retrieval or FTS row
  survives, and a foreign actor receives the same missing response before and after deletion.
- **What deletion does not reach.** The shared catalog, public or owner-scoped sources with
  `journey_id` NULL, backups taken with `VACUUM INTO`, the operational log stream and any local
  telemetry files stay. The M5 skill profile is owner-scoped and is removed by account deletion, not
  by journey deletion. The purge and backup expiry exist only as the operator-run `purge-retention`
  command, so a scheduled deployment of them and a human-reviewed export remain unbuilt, and a
  learner's request still needs the operator's manual arrangement for those copies.
- **Removal today is still a manual arrangement for recent backups.** A learner can send the operator
  a written request naming the account's email address. The operator removes any backup copy inside
  the 14-day window and any local telemetry files by hand and confirms in writing what was removed; a
  run of `purge-retention` removes the older copies and telemetry files, and nothing schedules it.
  This is an operator arrangement for the alpha, not a product feature.
- **What must change before real data.** The purge and backup expiry must be scheduled and deployed, a
  human must review one export, and the open sign-off rows D-3…D-7 must be answered. That verification
  is a checklist item, not a claim of this document.

## I2–I4 processing

The I2–I4 categories are the rows above: revision `0005` created their tables, and the mounted routes
read and write them under owner and journey scope. Three properties matter for a privacy reader.

- **Pack preparation sends no private field to any provider.** The research-query proposal carries
  public query text, facets and target technology only; a live search provider receives the public
  query, and the lesson materialiser sees only the permitted public passages and the frozen objective
  and rubric, never a candidate, CV, note, answer or private upload field. Live tutor and assessment
  calls do carry the learner's own turn or answer, which is why the synthetic-only rule applies to
  live mode until sign-off.
- **The export is metadata only.** Its source manifest prints snapshot id and version, title,
  publisher, fetched date, access and verification state, reuse licence, objective and pack links and
  unresolved facets — never a locator, source text, excerpt, file path or book prose — and the mounted
  route never requests submitted answers. Sources no pack linked to an objective are omitted with a
  warning. A journey-private upload that a pack did link to an objective is objective-linked, so its
  redacted title and publisher can appear; that visibility gap is the recorded export-privacy
  dependency, not a claim that the note is always free of private metadata.
- **Live processing is opt-in and operator-configured.** `ROLEWARD_LLM_MODE=live` is never set by the
  product's own tests or CI, and the live search path is a separate provider seam with its own request
  budget. The browser never chooses a destination and never holds a key. A live request can carry the
  learner's job advert, CV, answer or prompt text to the configured provider; that is why no real data
  may be entered before the sign-off checklist is complete, and why the live path is bounded by the
  $30 ledger and the search request caps rather than left to operator discipline.

## Provider processing

- **Fixture mode is the default and makes no provider call.** The scripted adapter answers from frozen
  synthetic responses, and the engine boundary test proves no transport module loads.
- **Live mode exists and is opt-in.** `ROLEWARD_LLM_MODE=live` selects an OpenAI-compatible Chat
  Completions transport over the pinned `httpx` (LIVE.01), with an operator base URL and model and a
  `SecretStr` key read from the environment. The capability probe records what the endpoint accepts;
  the key is never rendered, logged or exported. Live calls for synthetic evidence ran under the
  owner's ledger and are recorded in the [prompt-optimization report](../evidence/i2/cp13/prompt-optimization-report.md)
  and the [completion-ceiling investigation](../evidence/i2/cp13/live-provider-investigation.md).
- **A live request would carry the learner's content to the provider.** The job advert, CV, answers
  and prompt text of a live request are sent to the configured provider. The base URL and model are
  operator settings; the browser never chooses a destination and never holds the key. This is why the
  synthetic-only rule applies to live mode too until sign-off.
- **No provider retention is assumed.** Nothing here depends on a provider deleting what it receives,
  and the provider's own terms are an item on the sign-off checklist.
- **Telemetry never leaves the machine.** The only sink is a local JSONL file; there is no remote
  analytics transport, SDK or endpoint, and the closed record has no field that could carry request
  content.

## What may not enter the system yet

No real CV, job advert, assessment answer, evidence record or other personal data about a real person
may be entered until every line of the [sign-off checklist](sign-off-checklist.md) is checked. The
synthetic fixtures under `evaluations/` and the test fixtures are the only content this build is
designed to hold, and they are marked synthetic.

## Keeping this inventory true

- The inventory changes in the same commit as the code it describes: a new table, column, route,
  log field or processor makes a row change here. H2's journey routes, H5's local telemetry and the
  I2–I4 revision `0005` are reflected.
- The retention decision belongs to ADR-007; this file supplies the inventory and the current
  behaviour that decision is written against.
- H3 added the form over H2's routes without changing what is stored; S2 added upload rows; I2–I4
  added the plan, lesson, notebook, passage, session, attempt, evaluation, projection, export,
  receipt and spend rows. A future remote telemetry transport or a schedule for the purge would add
  or change a row and reopen ADR-007.
