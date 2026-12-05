# Data inventory and retention defaults

Status: draft for owner sign-off · Evidence for the proposed ADR-007 · Build: H1 accounts and
sessions, H2 journey create/read/resume, H3 form, H4 disclosure page, H5 local telemetry and the I1
input boundary (synthetic paste, fixture URL and PDF preview only).

This inventory records what the current build stores, where, for how long and whether the learner can
get it back or have it removed. It describes the code as it is, not the product this repository is
working towards, and it names the parts that do not exist yet instead of implying that they do.

It is not a privacy policy, a legal opinion or a record that a review happened. Every retention number
below is **provisional pending legal review**, nothing enforces any of them, and the deletion and
export controls planned for S6/I4 do not exist. **No real CV, job advert or learner data may enter
this system** until the [sign-off checklist](sign-off-checklist.md) is complete and those controls are
verified.

## How this inventory was derived

- Tables: `backend/roleward/adapters/persistence/sqlite/metadata.py` and the three revisions in
  `backend/migrations/versions/` (`0001_init`, `0002_accounts_and_sessions`, `0003_one_active_journey`).
- Credential and session handling: `backend/roleward/api/auth.py` and
  `backend/roleward/adapters/persistence/sqlite/accounts.py`.
- Log content: `backend/roleward/api/middleware.py` (request identifier and access log).
- Contract-defined journey shape and storage: `backend/roleward/engine/contracts/journey.py`,
  `backend/roleward/api/journeys.py`, `backend/roleward/api/routes/journeys.py` and revision `0003`.
  H2 creates, lists, reads and replaces one active journey per account; the commit path writes the
  authoritative `journey` record, the `journeys` read-model row, the operation run and the replay key.
- Telemetry: `backend/roleward/api/telemetry.py` defines the closed vocabulary and the local JSONL
  sink; `backend/roleward/api/middleware.py`, `errors.py`, `routes/auth.py` and `routes/journeys.py`
  are its only emitters. The sink is `off` by default and has no transport, scheduler or database
  table.
- Absences were checked, not assumed: `backend/roleward/adapters/llm/` contains a scripted adapter and
  no live transport, no remote analytics or telemetry transport exists, no purge or deletion job
  exists (a search for `purge` finds the retention helper and docstring notes that purges are later
  revisions), and no background worker exists.
- The dependency and retention positions are recorded in
  [ADR-002](../decisions/ADR-002-persistence.md) and
  [ADR-004](../decisions/ADR-004-identity-scope-versioning-errors.md) (D-05, D-09).

## Data categories

| Category | What is recorded | Purpose | Storage location | Retention | Export or delete today |
|---|---|---|---|---|---|
| Account | Email address (trimmed and lower-cased), Argon2id password hash, owner identifier and account creation time | Sign-in, and the owner the scoped rows hang off | SQLite file: `accounts`, with an anchor row in `owners` | No value is set for accounts. The row stays until an operator removes it by hand | No export. No delete |
| Session | SHA-256 hash of the opaque cookie token, CSRF token in clear, issue and expiry instants, owner identifier, session identifier | Keep one signed-in browser signed in server-side; check unsafe requests against the CSRF token | SQLite file: `sessions` | Expires twelve hours after issue. A logout deletes the row, and presenting an expired session deletes it then; a session that is never presented again stays until an operator removes it | No export. Signing out removes the current session row; there is no other deletion control |
| Journey read model | Journey identifier, owner, mode, status, title, target date, hours per week, per-week capacity minutes, update time and version, beside the authoritative `journey` record (id, constraints, creation time) | Create and resume the account's one active preparation journey; supply the constraints a plan version is validated against | SQLite file: `journeys` and `records`, written in one commit by `POST /api/v1/journeys` and `PATCH /api/v1/journeys/{id}` | No value is set for journeys. The journey-content default (90 days after last activity, provisional) is the intended bound, but no purge job enforces it and a journey stays until an operator removes it | No export. No deletion control; replacing the journey does not remove the prior record version |
| Versioned records, event journal, operation runs and replay keys | Record payloads with content hashes, journal events, operation state with model and prompt versions plus usage, and request/response hashes of replay keys | Authoritative versioned state, append-only history, operation provenance and an idempotent commit path | SQLite file: `records`, `events`, `operation_runs`, `idempotency_keys` | Journey-scoped records (including every journey version) fall under the 90-day journey default (provisional). Owner-scoped rows have no confirmed value. The event journal currently holds only synthetic rows from the developer verification command; journey create/update writes records, runs and replay keys, not events | No export. No delete |
| Operational request log | Request identifier, method, path, response status and duration in milliseconds. No bodies, headers, query strings or tokens | Diagnose failures and latency | Log stream of the server process, not the database | D-09 names no value for this stream, so none is asserted here. An open item for legal review | No access, export or delete through the product |
| Telemetry | Closed event name, UTC time, request identifier, method, matched route template, status, duration and, on a failure, the typed error code. No email, password, token, CSRF value, owner or journey identifier, title, query string, body or response body | Diagnose requests and the five fixed account/journey actions; never product profiling | Off by default. In local mode, `<storage path>/telemetry/events-YYYY-MM-DD.jsonl` on the server | 30-day value (provisional). `purge_expired` implements it as a callable helper; no scheduler calls it, so files stay until an operator removes them | No access, export or delete through the product; an operator removes files by hand |
| Private job/CV text (synthetic only) | Exact normalised UTF-8 text, its SHA-256 hash, source identifier and version, capture/commit metadata and preview lineage (preview hash, edited flag, locator retention, nullable capture date). No raw PDF bytes | Save the learner's authorised job or CV input for extraction and review | SQLite file: `records` (`record_type = source`, text in the payload), `operation_runs` and `idempotency_keys`; written by `POST /api/v1/journeys/{id}/inputs` and the PDF confirm path | The journey-content 90-day default (provisional) is the intended bound; no purge job exists, so a row stays until an operator removes it | No export or delete control. Deletion is S6-03 and remains deferred |
| PDF preview (transient, synthetic only) | Extracted page text held in request memory for the preview response. No PDF blob, file path or page bytes are stored | Show an editable preview before the learner confirms | Request memory only; a refused or unconfirmed preview writes nothing. A confirmed preview writes the private text row above | Not stored | Not applicable |
| Input audit log | Action, outcome, typed error code, request/journey/input identifiers and content hash. No text, filename, path, page content or scanner detail | Diagnose and audit input handling without retaining content | Server log stream (`roleward.api.inputs.audit`), not the database | No value assigned; open with the operational log retention item in D-09 | No access, export or delete through the product |
| Source packs, assessments, evidence and notes | Nothing. No route, table access or file handling accepts them | Future delivery phases (S2 onwards) | None | The journey-content default (90 days after last activity, provisional) is the intended bound once these categories exist | Not applicable |

Two clarifications matter for reading the table.

- The `owners` row is a principal anchor, not a second identity: it carries only an owner identifier
  and a creation time, and the account row references it.
- The password itself is never stored, logged, echoed or exported. The session cookie carries an
  opaque token whose hash is the only form in the database, so a database read cannot be replayed as
  a session. The CSRF token is stored in clear because the client must echo it back; it is not a
  sign-in credential.

## Retention: provisional obligations, not behaviour

D-09 fixed the following values as provisional pending legal review. Restating them here does not turn
them into approved policy, and only the telemetry helper enforces any of them; the rest are obligations
to implement.

| Obligation | Provisional value | What enforces it today |
|---|---|---|
| Journey content | 90 days after the last activity | Nothing. No purge job exists. |
| Telemetry | 30 days | `purge_expired` exists in the local sink and deletes event files older than 30 days, but no scheduler or startup action calls it. |
| Backups | 14 days | Nothing. The only documented backup is a manual `VACUUM INTO` command; there is no schedule and no expiry. |
| Provider retention | None assumed | Nothing. Fixture mode makes no provider call, and live mode has no transport. |

Three statements follow from that table.

1. Every number is **provisional pending legal review**. None is an approved retention policy.
2. **No purge job exists.** Nothing in this build deletes data on a timer, so expiry is a manual
   operator action and an expired session row stays in the file until it is either presented again,
   signed out or removed by hand.
3. The log stream and account rows are not covered by a confirmed value. Both are open items for the
   legal review rather than gaps this document silently fills.

## Deletion and export today

- **Export does not exist.** There is no download of an account, a journey or any other stored data.
- **Deletion does not exist.** There is no delete button, no account deletion and no journey deletion
  in the interface or the API. The schema's `ON DELETE CASCADE` from journeys to journey-scoped rows
  is declared but the deletion workflow that uses it arrives in S6-03 (backlog S6), together with the
  export and deletion controls in S6/I4.
- **Removal today is a manual arrangement.** A learner can send the operator a written request naming
  the account's email address. The operator removes the account row, its owner anchor, its session rows,
  any journey rows and any local telemetry files by hand from the server, and confirms in writing what
  was removed. A backup copy taken with `VACUUM INTO` is outside the running product and must be
  removed by the operator separately. This is an operator arrangement for the alpha, not a product
  feature.
- **What must change before real data.** Deletion must remove private payloads and their derived
  material (ADR-002 and the Technical Design §4), export must exist, and both must be verified rather
  than described. That verification is a checklist item, not a claim of this document.

## Provider processing

- **Fixture mode is the default and makes no provider call.** The scripted adapter answers from frozen
  synthetic responses, and the engine boundary test proves no transport module loads.
- **The settings carry a live mode, but this build has no live transport.** Live mode without a base
  URL and a model refuses to start, and an API key is held server-side as a secret that is never
  rendered, logged or exported. No operator configuration can make this build send a request to a
  provider today.
- **This is the future condition, not a current capability.** If a later milestone adds a live
  OpenAI-compatible transport and an operator configures it, the job advert, CV and prompt text of a
  request would be sent to that provider. The base URL and model are operator settings; the browser
  never chooses a destination and never holds the key.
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
  log field or processor makes a row change here. H2's journey routes and H5's local telemetry are
  already reflected.
- The retention decision belongs to ADR-007; this file supplies the inventory and the current
  behaviour that decision is written against.
- H3 added the form over H2's routes without changing what is stored; S2 adds upload rows; S6 adds the
  deletion and export rows once those controls exist. A future remote telemetry transport would add a
  processor row and reopen ADR-007.
