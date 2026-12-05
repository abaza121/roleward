# ADR-002 — Persistence

- **Status:** accepted (CP1, 2026-12-04)
- **Decisions:** D-02 (persistence stack and migration path)
- **Source:** [plan §6 and §17.1](../../tasks/plan.md), [Technical Design §4](../roleward-technical-design.md), [Engine Spec §3](../job-readiness-platform-intelligence-engine-spec.md)

## Context

The demo deployment is a single SQLite database in WAL mode, served by one process with bounded
write concurrency. It has to hold the Engine Spec's canonical record catalogue with owner and
journey scope, an append-only event journal, optimistic versions, idempotency records and durable
operation state. Transactions must be short, and a model or search call must never happen inside a
write transaction. Deletion must remain possible even though records are append-oriented: immutability
is append-only *within* retention policy, not an exemption from deletion (IDD §9).

The design pack left the exact library open: Technical Design §1 suggested "SQLAlchemy 2 and Alembic
(or a justified thin SQLite adapter with versioned migrations)". That choice is load-bearing because
the migration path is the only way the schema may change, and because SQLite needs table rebuilds for
`ALTER` statements, which makes constraint naming and batch mode part of the decision rather than an
implementation detail.

D-02 confirmed SQLAlchemy 2.1.9 with Alembic 1.20.1 and a sub-decision: SQLAlchemy **Core** metadata
and explicit selects, not the ORM identity map, at I0. ORM adoption becomes a later, measured
decision.

## Decision

**D-02 — SQLAlchemy 2.1.9 Core + Alembic 1.20.1, with Core metadata and explicit selects.**

### Engine and connection baseline

- SQLAlchemy Core over the stdlib `sqlite3` driver, synchronously: no async driver and no
  `greenlet` at I0.
- Engine factory:

```python
create_engine(
    "sqlite+pysqlite:///<path>",
    connect_args={"timeout": 5, "check_same_thread": False},
)
```

- Per-connection pragmas are applied in a `connect` event: `foreign_keys=ON`,
  `busy_timeout=5000`, `synchronous=NORMAL`, and `journal_mode=WAL` for file databases.
- Write commits open `BEGIN IMMEDIATE` in one explicit place in the store, so two writers cannot
  both read-then-write the same version; read-only work uses ordinary deferred transactions. A
  two-connection test (C4) proves exactly one of two concurrent writers with the same expected
  version commits.

### Schema and migrations

- SQLAlchemy `Table` metadata lives in `adapters/persistence/sqlite/metadata.py` and is the single
  source Alembic diffs against. Tables use the shared naming convention `pk_`, `fk_`, `uq_`, `ck_`,
  `ix_`, because batch migrations need named constraints.
- Alembic is the only migration path. Configuration is `backend/alembic.ini` with a synchronous
  `env.py` reading `ROLEWARD_DB_PATH`, `render_as_batch=True` and `compare_type=True`. Migrations
  are applied by a developer command, never automatically by the application at startup.
- `alembic check` gates CI: a metadata change without a revision fails the build.
- `migrations/manifest.json` records the SHA-256 of every revision file, and
  `roleward.dev check-migrations` plus a test fail if an applied revision is edited after release.
  Alembic itself tracks revision IDs, not file contents.
- Backup and restore is the documented `VACUUM INTO` command, not an automated job at I0.

### Table set in `0001_init`

| Table | Purpose |
|---|---|
| `alembic_version` | migration head, managed by Alembic and never written by application code |
| `owners` | demo principal anchor, replaced by real accounts in H1 |
| `journeys` | typed read model for the shell: mode, status, title, target date, hours per week, capacity minutes, updated time, version |
| `records` | versioned authoritative records keyed by `(record_id, version)`, with `record_type`, `schema_version`, owner and journey scope, canonical JSON payload, content hash, created time and `superseded_by` |
| `events` | append-only journal with autoincrement `event_seq`, unique `event_id`, scope, event type, aggregate identity and version, operation run, payload, occurred time |
| `operation_runs` | durable operation state: operation, scope, idempotency key, input versions, status, prompt/model/policy versions, usage, error code, timings, trace reference |
| `idempotency_keys` | replay guard keyed by `(owner_id, operation, key)` with request hash, run ID, response hash and created time |

Indexes serve the documented query paths: `journeys(owner_id,status)`,
`records(owner_id,journey_id,record_type)`, `events(owner_id,journey_id,event_seq)` and
`operation_runs(owner_id,status)`. The JSON payload is validated through its contract model on write
**and** on read; typed columns exist only where queries need them. FTS5 tables arrive with the source
library (L1-02), not in I0.

### Transaction and commit rules

- A commit is one SQLAlchemy transaction opened `BEGIN IMMEDIATE`, containing version checks, record
  inserts, event inserts, the idempotency row and the operation-run state change. One connection,
  one commit, no nested application transactions, no partial write.
- Provider and search calls happen outside any transaction. A test guard fails the build if a
  gateway call observes an open write transaction.
- A failed commit leaves the prior state intact, the operation run `failed`, and input records
  saved.
- `Projection.rebuild(scope, watermark)` reads only committed events at or below the watermark and
  is deterministic: same IDs, no wall clock, no randomness.
- `commit(scope, change_set, expected_versions, idempotency_key)` computes a request hash, replays
  the stored `CommitReceipt` for a matching key, raises `IDEMPOTENCY_CONFLICT` for a non-matching
  hash, raises `STALE_VERSION` before writing on any expected-version mismatch, and otherwise
  returns a receipt with `run_id`, committed record versions and event IDs. The semantics are
  recorded in ADR-004.

### Scope and deletion seams

- Every private row carries `owner_id`, and `journey_id` where journey-scoped, and every lookup is
  scope-filtered in SQL before results reach a model or a client.
- `0001_init` includes `ON DELETE CASCADE` from `journeys` to journey-scoped rows. A cascade delete
  is built in S6-03; no real data exists before the authorization and deletion controls in H4/S6 are
  verified.

## Alternatives considered

- **A thin hand-written `sqlite3` adapter with versioned SQL files.** This is the option Technical
  Design §1 allowed as a fallback. Rejected: `alembic check` catches metadata drift that a
  hand-rolled revision table cannot, batch mode handles SQLite table rebuilds, and named constraints
  make those rebuilds safe. The dependency cost is small against the risk of an ad-hoc migration
  path.
- **SQLAlchemy ORM with declarative models and a session/identity map.** Not adopted at I0: domain
  contracts are Pydantic models, the identity map adds stateful lazy-loading hazards, and explicit
  selects keep scope filtering and SQL visible in the store. Deferred as a measured decision, not
  permanently rejected.
- **Async SQLAlchemy with an async driver and `greenlet`.** Rejected at I0: one process and the
  synchronous stdlib driver are sufficient, and the async path adds dependencies and concurrency
  behaviour that nothing measures yet.
- **PostgreSQL or another server database at I0.** Rejected: demo scope, offline CI and WAL are
  sufficient; production database choice is a later decision, not part of the foundation.
- **In-memory SQLite for test databases.** Rejected: the behaviours under test are WAL, the busy
  timeout and file locking, none of which an in-memory database exercises. Tests use real files
  copied from one migrated template database.
- **Running migrations automatically at application startup.** Rejected: startup DDL hides ordering
  errors, and the plan requires one explicit migration path applied by a developer command.
- **Alembic's default non-batch migration mode.** Rejected: SQLite requires table rebuilds for
  `ALTER`, and unnamed constraints break those rebuilds.

## Consequences

- Schema changes always arrive as a new Alembic revision plus a checksum-manifest update; batch mode
  rebuilds tables, which is acceptable at demo scale and grows with table size.
- The engine never imports SQLAlchemy or `sqlite3`; the store adapter implements a port, preserving
  the ADR-001 boundary.
- Version checks, record inserts, events, idempotency and run state share one transaction path, so a
  partial commit cannot exist and replay is exact.
- Tests pay the cost of copying a migrated database file, and in return they exercise the same
  pragmas and locking as the demo deployment.
- Deferring the ORM means hand-written Core statements and mapping code. That is accepted for
  explicitness; adopting an ORM later requires a measured decision and a migration-free change of
  internals.
- FTS5, triggers and retention purges are not in `0001_init`; each needs its own revision and, where
  it touches retention, is governed by ADR-007 in H4.

## Status

`accepted` at CP1 on 2026-12-04 — the human review of layout, pinned versions and the green CI run. See [backlog status](../backlog-status.md).

Originally recorded from the confirmed decision in plan §17.1 and the persistence baseline in plan
§6. It binds C1 onward; C1 is where the engine factory, metadata and
`0001_init` are created.

## Revisit trigger

- Measured write contention, or a second process or worker, makes the single-writer `BEGIN IMMEDIATE`
  recipe insufficient; that reopens concurrency and possibly the server-database choice.
- ORM adoption is proposed after a measured pain: repetitive mapping, complex read models, or
  session-scoped tooling that Core cannot express cleanly.
- A table grows large enough that batch rebuilds or template-database copies dominate test or
  migration time.
- FTS5, retention purges or deletion execution (S6-03) need schema or trigger changes; they arrive as
  forward-only revisions and, where policy is involved, ADR-007 is the record.
- A server database or multi-process deployment is proposed; that needs a new ADR, not an edit here.
