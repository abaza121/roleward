"""SQLAlchemy Core schema metadata: the single truth Alembic diffs against.

The tables here describe the seven-table baseline in plan section 6.2 and ADR-002, plus the two
tables revision ``0002`` adds for local authentication (H1). Alembic's ``env.py`` imports
:data:`METADATA` as ``target_metadata``, ``alembic check`` compares the live database with it, and
revisions ``0001_init`` and ``0002_accounts_and_sessions`` are the SQL that creates it, while
``0003_one_active_journey`` adds the partial unique index that keeps one active journey per
account and ``0004_i1_records`` adds the I1 ingestion objects: the single-version source index,
the reviewed canonical catalog with its aliases, the nullable operation output-schema provenance
and the scoped run checkpoint table. ``0005_i2_i4_derived`` adds the I2–I4 derived and accounting
objects: lessons, plan documents, notebooks, passages, projections, deletion receipts and the
spend ledger, plus the run lease/attempt columns and the journey's active plan pointers.
``0006_goal_layer`` adds the I5 goal layer: the journey-scoped, versioned ``goals`` table, the
owner-scoped, versioned ``skill_profiles`` table, the two journey pointers to their current
versions, the four I5 count columns on ``deletion_receipts`` and the closed ``projections.kind``
vocabulary the derived path, progress and gap rows are written under. ``0007_analysis_work_items``
adds the durable async membership registry: one journey-scoped ``analysis_work_items`` row per unit
of queued work, with its parent/child and retry links, its closed state and phase vocabularies, its
lease and attempt-generation fence and its open spend hold — and no content column of any kind. A
schema change therefore arrives as both a metadata edit and a new revision; a metadata change with
no revision fails CI.

Constraint naming
-----------------
:data:`NAMING_CONVENTION` is attached to the metadata, so every primary key, foreign key, unique
constraint, check constraint and index gets a deterministic name:

* ``pk_<table>`` for primary keys,
* ``fk_<table>_<column>_<referred table>`` for foreign keys,
* ``uq_<table>_<columns>`` for unique constraints,
* ``ck_<table>_<intent>`` for check constraints, whose name argument states the invariant,
* ``ix_<table>_<columns>`` for indexes.

The convention is not cosmetic. SQLite cannot ``ALTER`` a table, so Alembic's batch mode copies the
old table, creates a new one and renames it; an unnamed constraint cannot be referenced in the DDL
that rebuild performs, and SQLite would silently drop or duplicate it. Named constraints are what
make a later batch migration safe, which is why the four documented indexes also carry exactly the
names the convention derives (only ``Index(name=None, ...)`` does that, so the name and the columns
cannot drift apart).

Deliberate omissions
--------------------
``alembic_version`` is not declared here: Alembic creates and owns that table, application code
never writes it, and declaring it in the metadata would make ``0001_init`` try to create a table
that already exists before the first revision runs. The migration tests assert its shape instead.

``payload``/``capacity_minutes`` columns are SQLite ``JSON`` (stored as text). Canonical
serialisation, hashing and contract validation belong to the store layer (C2); the metadata only
declares the storage type. Retention purges remain a later revision (ADR-002 consequences).

The FTS5 index is deliberately absent from this metadata. ``passage_fts`` is a virtual table and
its ``passage_fts_*`` shadow tables are FTS5's private state, neither of which Core metadata can
declare faithfully; ``0005_i2_i4_derived`` creates them as raw DDL, and ``migrations/env.py``
filters exactly those names from autogenerate so ``alembic check`` still proves that this metadata
and the revision set agree. ``passages`` — the authoritative, scope-filtered rows the virtual
table indexes — is declared here.

Shared catalog versus private data
----------------------------------
``canonical_entries`` and ``canonical_aliases`` carry no owner or journey column because they are
not private data: they are the reviewed, shared vocabulary every learner resolves against (D-04,
plan section 4). They are written only by the reviewed seed loader, never by a private submission.
Every private row in this schema carries its scope, and ``operation_run_checkpoints`` follows the
same rule as the run it belongs to.

Every timestamp column is TEXT holding an ISO-8601 UTC string supplied by the caller's clock. SQLite
defaults are avoided on purpose: the projection rebuild must not read wall-clock time, and one
timestamp format in one place beats a mix of driver and database defaults.
"""

from __future__ import annotations

from typing import Final

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    text,
)

#: Deterministic constraint and index names; see the module docstring for why batch mode needs them.
NAMING_CONVENTION: Final[dict[str, str]] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

#: Authoritative Core metadata. Alembic diffs this and nothing else.
METADATA: Final[MetaData] = MetaData(naming_convention=NAMING_CONVENTION)

#: Principal anchor (table set, plan section 6.2). Every scoped row names its owner, and H1's
#: `accounts` row hangs off it, so one owner identifier is the only principal key in the schema.
OWNERS: Final[Table] = Table(
    "owners",
    METADATA,
    Column("owner_id", Text, primary_key=True),
    Column("created_at", Text, nullable=False),
    comment="Principal anchor; every scoped row names its owner.",
)

#: Local credential of one owner (H1, ADR-004 D-05).
#:
#: One row per person who may sign in: the owner the row hangs off, the email they sign in with and
#: the Argon2id hash of their password. The password itself is never stored, logged or exported, and
#: `uq_accounts_email` is what makes "one account per address" a database rule rather than a
#: check in application code. Deleting the owner removes the credential with it, because a
#: credential for a principal that no longer exists could still authenticate nobody.
ACCOUNTS: Final[Table] = Table(
    "accounts",
    METADATA,
    Column(
        "owner_id",
        Text,
        ForeignKey("owners.owner_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    # Stored trimmed and lowercase, so `learner@example.test` and `Learner@Example.Test` cannot both
    # exist and the unique constraint is the whole account-existence rule.
    Column("email", Text, nullable=False),
    Column("password_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    UniqueConstraint("email"),
    comment="Local principal credential: email plus an Argon2id password hash, one per owner.",
)

#: Server-side session of one account (H1).
#:
#: The cookie carries an opaque token; only its SHA-256 is stored, so a database read cannot be
#: replayed as a session. `csrf_token` is deliberately stored in the clear: the authenticated
#: session view returns it to the client that owns the session, and a hash could not be compared
#: with the `X-CSRF-Token` header the client sends back. `expires_at` is an absolute instant with no
#: sliding renewal, and its index serves the expiry sweep; the check constraint is what stops a row
#: whose expiry does not follow its issue time from ever being written.
SESSIONS: Final[Table] = Table(
    "sessions",
    METADATA,
    Column("session_id", Text, primary_key=True),
    Column(
        "owner_id",
        Text,
        ForeignKey("accounts.owner_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("token_hash", Text, nullable=False),
    Column("csrf_token", Text, nullable=False),
    Column("issued_at", Text, nullable=False),
    Column("expires_at", Text, nullable=False),
    UniqueConstraint("token_hash"),
    CheckConstraint("expires_at > issued_at", name="expires_at_after_issued_at"),
    Index(None, "expires_at"),
    comment="Server-side session: SHA-256 of the opaque cookie token, CSRF token and expiry.",
)

#: Typed read model for the application shell and the first journey story (S1).
JOURNEYS: Final[Table] = Table(
    "journeys",
    METADATA,
    Column("journey_id", Text, primary_key=True),
    # No ON DELETE CASCADE from owners: deleting an owner that still has journeys must fail loudly
    # and is sequenced by the deletion workflow in S6-03, not by an implicit cascade here.
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column("mode", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("target_date", Text, nullable=True),
    Column("hours_per_week", Integer, nullable=False),
    # Per-week minute budgets as a JSON array of integers; the scheduler's authoritative unit.
    Column("capacity_minutes", JSON, nullable=False),
    Column("updated_at", Text, nullable=False),
    Column("version", Integer, nullable=False),
    # Scoped read pointers the shell resolves without a second query (`active_plan_id` together with
    # `active_plan_version` is the approved plan the journey is working through, `profile_version`
    # is the reviewed profile baseline the plan was built from, and `job_snapshot_id` is the
    # `source:<uuid7>` snapshot the journey is scoped to). All four stay nullable because a journey
    # starts before any of them exists, and every row written before `0005_i2_i4_derived` keeps its
    # values with no backfill. `job_snapshot_id` is a plain reference rather than a foreign key: the
    # snapshot is a `records` row whose key is `(record_id, version)`, and a job snapshot is
    # identified by its captured source rather than a version of its own. Coherence rules (the plan
    # id and version are stated together, and `profile_version` is positive) belong to the commit
    # path, not to a table-level CHECK, because SQLite can only add one by rebuilding the table.
    Column("active_plan_id", Text, nullable=True),
    Column("active_plan_version", Integer, nullable=True),
    Column("profile_version", Integer, nullable=True),
    Column("job_snapshot_id", Text, nullable=True),
    # The I5 pointers to the current version of each versioned goal-layer document
    # (`0006_goal_layer`). They are plain integers rather than composite foreign keys into `goals`
    # and `skill_profiles`: both documents are keyed by their scope plus version, so a pointer adds
    # nothing a scoped read does not already prove, and a composite foreign key here would impose a
    # delete order on journey deletion for no constraint the adapters do not already get. Both stay
    # nullable because a journey is created before a goal or a profile exists, so every earlier row
    # reads back with those facts genuinely absent.
    Column("goal_version", Integer, nullable=True),
    Column("skill_profile_version", Integer, nullable=True),
    CheckConstraint("hours_per_week > 0", name="hours_per_week_positive"),
    CheckConstraint("version > 0", name="version_positive"),
    Index(None, "owner_id", "status"),
    # One active journey per account (H2). It is a *partial* unique index, so an archived or pending
    # journey never blocks the next one, and it is the race backstop behind the service's
    # in-transaction check: two concurrent creates cannot both commit an active row. The name is
    # written out rather than derived, because an unnamed Index would take the `ix_` convention and
    # the uniqueness is the rule this index states; `0003_one_active_journey` creates the same DDL.
    Index(
        "uq_journeys_one_active",
        "owner_id",
        unique=True,
        sqlite_where=text("status = 'active'"),
    ),
    comment="Journey read model: mode, status, budget and the optimistic version the shell sees.",
)

#: Versioned authoritative records; one row per committed version of one record.
RECORDS: Final[Table] = Table(
    "records",
    METADATA,
    Column("record_id", Text, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("record_type", Text, nullable=False),
    Column("schema_version", Integer, nullable=False),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    # Journey-scoped records disappear with their journey (plan section 6.5). Owner-scoped records
    # keep journey_id NULL and survive a journey delete.
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=True
    ),
    Column("payload", JSON, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    # Version number that supersedes this row, or NULL while it is current. Kept as a plain integer
    # instead of a self-referencing key: supersession is written as "insert the new version, then
    # point the old row forward" inside one commit, and a composite self-FK would impose an insert
    # and delete order that S6-03's whole-family deletion owns.
    Column("superseded_by", Integer, nullable=True),
    CheckConstraint("version > 0", name="version_positive"),
    CheckConstraint("schema_version > 0", name="schema_version_positive"),
    CheckConstraint(
        "superseded_by IS NULL OR superseded_by > version",
        name="superseded_by_after_version",
    ),
    Index(None, "owner_id", "journey_id", "record_type"),
    # A captured source has exactly one immutable snapshot version (D-04, Engine Spec §3.1
    # "immutable version"): a material change is a *new* `source:<uuid7>` identifier, never version
    # 2 of the same one, so "replace the content of this snapshot" cannot be expressed at all. The
    # predicate is what keeps the rule narrow: only rows whose record type is the D-04 `source`
    # prefix are constrained, and every versioned record type keeps its ordinary history. It is
    # stated on the identifier alone because a `source:<uuid7>` is issued globally unique; owner and
    # journey isolation is still enforced by every read and by the scope columns on the row. The
    # name is written out because the rule is a uniqueness statement, and it is the name
    # `0004_i1_records` creates.
    Index(
        "uq_records_source_single_version",
        "record_id",
        unique=True,
        sqlite_where=text("record_type = 'source'"),
    ),
    comment="Versioned authoritative records keyed by (record_id, version).",
)

#: One reviewed entry of the shared canonical catalog, versioned as a whole (D-04).
#:
#: This is the shared vocabulary a learner's private records resolve against (plan section 4,
#: ``engine/ports/knowledge_catalog``): skills, concepts, technologies and the other canonical
#: kinds. It carries no owner or journey column because nothing in it is private, and it is written
#: only by the reviewed seed loader — a private submission can never mint or rename an entry.
#:
#: A catalog version is a whole reviewed set, so the key is `(canonical_id, catalog_version)` and
#: the same slug legitimately appears once per version: re-seeding appends a new version instead of
#: updating rows in place, which is what keeps an earlier reviewed vocabulary auditable. A canonical
#: ID is created once and never renamed (ADR-004 D-04), so a later version repeats it with a new
#: label only when the label itself is the reviewed change.
CANONICAL_ENTRIES: Final[Table] = Table(
    "canonical_entries",
    METADATA,
    Column("canonical_id", Text, primary_key=True),
    Column("catalog_version", Integer, primary_key=True),
    # D-04 canonical kind, stated separately from the identifier so a lookup can filter by kind
    # without parsing slugs: `skill`, `concept`, `technology`, `role`, `objective` and so on.
    Column("kind", Text, nullable=False),
    Column("label", Text, nullable=False),
    Column("definition", Text, nullable=False),
    # Review state of this version's row: the vocabulary is the catalog contract's, not the
    # schema's, for the same reason `journeys.status` states no CHECK here.
    Column("status", Text, nullable=False),
    # Permitted provenance of the reviewed entry (source references or an authored note), or NULL
    # when the seed recorded none. JSON rather than a second table because it is read whole with
    # the entry and never queried through.
    Column("provenance", JSON, nullable=True),
    Column("created_at", Text, nullable=False),
    # When the named reviewer accepted this row, or NULL while it is still a candidate.
    Column("reviewed_at", Text, nullable=True),
    CheckConstraint("catalog_version > 0", name="catalog_version_positive"),
    # Serves the resolver's shortlist: the entries of one kind within one catalog version.
    Index(None, "catalog_version", "kind"),
    comment="Reviewed shared canonical vocabulary, one row per (canonical_id, catalog_version).",
)

#: One alias of one canonical entry within one catalog version (D-04).
#:
#: The alias is stored already normalised — NFKC, ASCII lowercase, inner whitespace collapsed — by
#: the seed loader, so `API Idempotency` and `api  idempotency` are one lookup key rather than two
#: spellings the resolver has to guess between. Normalisation itself stays in application code: a
#: CHECK could only compare bytes, and the one normalisation rule belongs in the one place that can
#: be tested against the contract.
#:
#: Several candidates for one normalised string are the *point* of this table, not a defect: the
#: resolver must be able to answer `ambiguous` with the shortlist and defer (T06), and auto-merging
#: two meanings of one label would be exactly the dishonest answer the specification forbids. So the
#: key is `(alias, canonical_id, catalog_version)` and never `(alias, catalog_version)` alone.
CANONICAL_ALIASES: Final[Table] = Table(
    "canonical_aliases",
    METADATA,
    Column("alias", Text, primary_key=True),
    Column("canonical_id", Text, primary_key=True),
    Column("catalog_version", Integer, primary_key=True),
    # Review state of this alias row (`candidate`, `approved`, `rejected`): the seed records what a
    # reviewer decided, so a rejected spelling stays visible as reviewed history.
    Column("status", Text, nullable=False),
    Column("note", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    CheckConstraint("catalog_version > 0", name="catalog_version_positive"),
    # An alias may only point at an entry of the same catalog version: deleting a reviewed entry
    # removes its aliases with it, and an alias can never name a vocabulary row that does not exist.
    ForeignKeyConstraint(
        ["canonical_id", "catalog_version"],
        ["canonical_entries.canonical_id", "canonical_entries.catalog_version"],
        ondelete="CASCADE",
    ),
    # Serves the reverse read: every alias of one canonical entry in one catalog version.
    Index(None, "canonical_id", "catalog_version"),
    comment="Normalised alias of one canonical entry; several candidates per alias are allowed.",
)

#: Append-only event journal; the projection rebuild reads it by scope and watermark.
EVENTS: Final[Table] = Table(
    "events",
    METADATA,
    Column("event_seq", Integer, primary_key=True, autoincrement=True),
    Column("event_id", Text, nullable=False),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=True
    ),
    Column("event_type", Text, nullable=False),
    Column("aggregate_type", Text, nullable=False),
    Column("aggregate_id", Text, nullable=False),
    # NULL for an event that is not a versioned aggregate change, such as a status signal.
    Column("aggregate_version", Integer, nullable=True),
    # Correlation only, not a foreign key: a run may be recorded before or after its events and the
    # journal must never be mutated by a cascade that nulls or rewrites a correlation column.
    Column("operation_run_id", Text, nullable=True),
    Column("payload", JSON, nullable=False),
    Column("occurred_at", Text, nullable=False),
    UniqueConstraint("event_id"),
    CheckConstraint(
        "aggregate_version IS NULL OR aggregate_version > 0",
        name="aggregate_version_positive",
    ),
    Index(None, "owner_id", "journey_id", "event_seq"),
    # AUTOINCREMENT keeps the sequence monotonic across deletes, so a watermark never covers a
    # later-inserted event that reused a freed rowid.
    sqlite_autoincrement=True,
    comment="Append-only journal: ordered by event_seq per owner/journey scope.",
)

#: Durable operation state and provider provenance for one facade operation.
OPERATION_RUNS: Final[Table] = Table(
    "operation_runs",
    METADATA,
    Column("run_id", Text, primary_key=True),
    Column("operation", Text, nullable=False),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=True
    ),
    Column("idempotency_key", Text, nullable=False),
    # Record id to accepted version mapping the operation read, so a replay is exactly comparable.
    Column("input_versions", JSON, nullable=False),
    Column("status", Text, nullable=False),
    Column("prompt_version", Text, nullable=True),
    Column("model", Text, nullable=True),
    Column("policy_version", Text, nullable=True),
    # Identity of the versioned document the operation's output was validated against, for example
    # (`analysis_record`, 2). Nullable on purpose and for two reasons: every run recorded before
    # `0004_i1_records` stays readable without a backfill, and an operation whose result is not a
    # versioned document has no output schema to claim — an invented `0` or an empty name would
    # assert validation that never happened. The both-or-neither rule is enforced by the commit
    # path (`OperationRun`) rather than by a table-level CHECK: SQLite can only add a CHECK by
    # rebuilding the table, and this revision must not rewrite the rows `0001`–`0003` wrote.
    Column("output_schema_name", Text, nullable=True),
    Column("output_schema_version", Integer, nullable=True),
    # Single-process durable runner state (X.09; plan §7.2). `lease_owner` names the process that
    # holds the run and `lease_expires_at` is the instant its claim lapses, so a crashed runner's
    # work becomes recoverable without a second coordination service. `attempt_count` counts the
    # claims the run has taken, so the bounded attempt policy is a stored fact rather than a
    # process's memory. It is NOT NULL with a server default so every run recorded before this
    # revision reads back as "no attempt recorded yet" without a row rewrite. `result_hash` is the
    # content hash of the validated result once one is committed, or NULL while the run has none.
    # No column is a foreign key: a lease owner is a process identity, not an owner row. No CHECK
    # guards `attempt_count`, because SQLite can only add one by rebuilding `operation_runs`; the
    # runner writes it non-negative and the bounded attempt policy refuses a run at the cap.
    Column("lease_owner", Text, nullable=True),
    Column("lease_expires_at", Text, nullable=True),
    Column("attempt_count", Integer, nullable=False, server_default=text("0")),
    Column("result_hash", Text, nullable=True),
    # Provider-reported usage, or NULL when the provider reported none: unknown is never zero.
    Column("usage", JSON, nullable=True),
    Column("error_code", Text, nullable=True),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text, nullable=True),
    Column("duration_ms", Integer, nullable=True),
    Column("trace_ref", Text, nullable=True),
    CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_ms_non_negative"),
    Index(None, "owner_id", "status"),
    # The runner's recovery read: the runs whose lease has lapsed, found by status and expiry.
    Index(None, "status", "lease_expires_at"),
    comment="Durable operation state: status, input versions, model provenance and timings.",
)

#: Last valid resumable state of one operation run, appended per completed step.
#:
#: An interrupted or unavailable operation keeps its saved input and its last valid checkpoint
#: (plan section 4), so the next attempt resumes from the last step that finished instead of
#: repeating model or search work. A checkpoint row is derived state about one run, never a second
#: copy of authoritative content: the payload holds identifiers, counters and the step result the
#: operation can rebuild from, and never raw PDF bytes, source text or provider payloads. Rows are
#: append-only and ordered by `checkpoint_seq`, so "the last valid checkpoint" is one indexed read
#: ordered by that column and an interrupted step simply has no row.
#:
#: The scope columns are written from the authorised call, exactly as on the run: a checkpoint of
#: another owner's run is invisible to every read, and deleting the journey removes its checkpoints
#: the same way it removes the runs themselves.
OPERATION_RUN_CHECKPOINTS: Final[Table] = Table(
    "operation_run_checkpoints",
    METADATA,
    Column(
        "run_id", Text, ForeignKey("operation_runs.run_id", ondelete="CASCADE"), primary_key=True
    ),
    Column("checkpoint_seq", Integer, primary_key=True),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=True
    ),
    # Operation step the checkpoint captured, for example `requirements_validated`: a payload with
    # no statement of the step it belongs to could not be resumed safely.
    Column("stage", Text, nullable=False),
    Column("payload", JSON, nullable=False),
    Column("created_at", Text, nullable=False),
    # One-based step ordering inside the run; zero or a negative value would make "the last valid
    # checkpoint" ambiguous.
    CheckConstraint("checkpoint_seq > 0", name="checkpoint_seq_positive"),
    # Serves the recovery path: the checkpoints of one run inside one authorised scope, newest last.
    Index(None, "owner_id", "journey_id", "run_id"),
    comment="Append-only run checkpoints: scope, step, resumable state and time.",
)

#: One frozen, materialised lesson for one activity version (I3.05; plan §7.2).
#:
#: A lesson is a projection, not a second authoritative copy: it is materialised from one frozen
#: source pack version and freezes the objective and rubric versions it was built against, so a
#: later pack, objective or rubric revision is a new lesson version rather than an edit (LKRES §3).
#: The key is `(activity_id, version)` because D-16 gives the lesson no identifier prefix of its
#: own.
#:
#: `pack_id`/`pack_version`, `objective_id`/`objective_version` and `rubric_id`/`rubric_version` are
#: pinned version references, not foreign keys. The records they name live in `records` under a
#: `(record_id, version)` key and are never hard-deleted on their own, so a constraint here would
#: add a cascade order to journey deletion without preventing anything: the materialisation service
#: resolves each pin inside the same commit, and a bad pin is refused there with a typed error.
#:
#: The body and exercise are stored as rendered Markdown text (the same text the learner reads) and
#: the citation manifest holds only the claim-to-passage references. `content_hash` is the SHA-256
#: of the stored body, exercise and manifest, so a rebuild is compared by content and a changed
#: lesson cannot hide behind the same version.
LESSONS: Final[Table] = Table(
    "lessons",
    METADATA,
    Column("activity_id", Text, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=False
    ),
    Column("pack_id", Text, nullable=False),
    Column("pack_version", Integer, nullable=False),
    Column("objective_id", Text, nullable=False),
    Column("objective_version", Integer, nullable=False),
    Column("rubric_id", Text, nullable=False),
    Column("rubric_version", Text, nullable=False),
    Column("body", Text, nullable=False),
    Column("exercise", Text, nullable=False),
    Column("citation_manifest", JSON, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    CheckConstraint("version > 0", name="version_positive"),
    CheckConstraint("pack_version > 0", name="pack_version_positive"),
    CheckConstraint("objective_version > 0", name="objective_version_positive"),
    # The documented read: the current lesson of one activity inside one authorised journey.
    Index(None, "owner_id", "journey_id", "activity_id", "version"),
    comment="Frozen lesson projection keyed by (activity_id, version) with its pinned versions.",
)

#: The validated eight-section projection of one plan version (I2.05; plan §7.2).
#:
#: Plan §7.2 keeps this separate from `PlanVersion` so the frozen plan record is not extended, and
#: ADR-012 makes it the one document the web roadmap and the export both render: the eight named
#: sections, the three appendices, the narratives and the complete Markdown text. `content_hash` is
#: the digest of that text, so a re-render is comparable and a changed document cannot be shown
#: under an approved version. The key mirrors `PlanVersion`'s `(plan_id, version)`.
PLAN_DOCUMENTS: Final[Table] = Table(
    "plan_documents",
    METADATA,
    Column("plan_id", Text, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=False
    ),
    Column("markdown", Text, nullable=False),
    # The eight named sections and the three appendices in their canonical order, plus the
    # narratives the planner produced; JSON because each is read whole with the document and never
    # queried through.
    Column("sections", JSON, nullable=False),
    Column("appendices", JSON, nullable=False),
    Column("narratives", JSON, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    CheckConstraint("version > 0", name="version_positive"),
    # The documented read: one document version inside one authorised journey.
    Index(None, "owner_id", "journey_id", "plan_id", "version"),
    comment="Eight-section plan document keyed by (plan_id, version), with narrative and hash.",
)

#: The one notebook of one journey: its selected plan version and source selections (I3.03).
#:
#: LKRES §3 defines the notebook as holding "selected plan version, source selections, active pack
#: references and notes", one per journey, and D-16 gives it no identifier prefix, so the journey is
#: the key. The version column is the optimistic-concurrency version of the selection, so a stale
#: write is refused rather than silently replacing another selection revision; the selection sets
#: are JSON because they are read and replaced as a whole and never joined against.
#:
#: Selected and excluded snapshot identifiers are disjoint by contract; the join rule lives in the
#: contract model rather than in a CHECK, which SQLite could only add by rebuilding the table.
NOTEBOOKS: Final[Table] = Table(
    "notebooks",
    METADATA,
    Column(
        "journey_id",
        Text,
        ForeignKey("journeys.journey_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column("plan_id", Text, nullable=False),
    Column("plan_version", Integer, nullable=False),
    Column("selected_snapshot_ids", JSON, nullable=False),
    Column("excluded_snapshot_ids", JSON, nullable=False),
    Column("active_packs", JSON, nullable=False),
    Column("note_ids", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Column("updated_at", Text, nullable=False),
    CheckConstraint("version > 0", name="version_positive"),
    CheckConstraint("plan_version > 0", name="plan_version_positive"),
    # The primary key already serves the one-notebook-per-journey read; this index serves the
    # owner sweep a deletion and an export run over every journey of one owner.
    Index(None, "owner_id", "journey_id"),
    comment="One notebook per journey: plan pin, source selections, active packs and version.",
)

#: One derived passage of one stored source version: the unit lexical retrieval indexes (I3.02).
#:
#: ADR-011 makes the passage index derived and disposable: it can be rebuilt from the authoritative
#: source records, and a rebuild is compared by content hash rather than by newly minted
#: identifiers. `passage_id` is therefore a stable `span:<uuid7>` value allocated once and reused
#: by every rebuild, and `(source_id, source_version, chunk_index)` is unique so deterministic
#: chunk boundaries cannot collide or be renumbered by a later rebuild.
#:
#: The composite foreign key is the deletion rule made structural: a passage belongs to the exact
#: stored source version it was cut from, and deleting that `records` row removes the passage. With
#: `ON DELETE CASCADE` a journey deletion removes records and passages in whichever order SQLite
#: visits them, and no orphan chunk can outlive its source. Owner and journey are copied onto the
#: row so a search filters scope before it ever touches the FTS index; `journey_id` stays nullable
#: for the same reason `records.journey_id` does, because a captured source may be owner-scoped.
PASSAGES: Final[Table] = Table(
    "passages",
    METADATA,
    Column("passage_id", Text, primary_key=True),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=True
    ),
    Column("source_id", Text, nullable=False),
    Column("source_version", Integer, nullable=False),
    # Zero-based position of this chunk inside its source version, which is what makes a rebuild
    # reproduce the same boundaries in the same order.
    Column("chunk_index", Integer, nullable=False),
    # Character offsets of this chunk in the stored source text, so a citation can quote exactly the
    # passage that was retrieved.
    Column("span_start", Integer, nullable=False),
    Column("span_end", Integer, nullable=False),
    Column("locator", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("created_at", Text, nullable=False),
    ForeignKeyConstraint(
        ["source_id", "source_version"],
        ["records.record_id", "records.version"],
        ondelete="CASCADE",
    ),
    CheckConstraint("source_version > 0", name="source_version_positive"),
    CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
    CheckConstraint("span_start >= 0 AND span_end > span_start", name="span_offsets_ordered"),
    # Deterministic chunk boundaries: one chunk index per source version, never two.
    UniqueConstraint("source_id", "source_version", "chunk_index"),
    # The documented rebuild and scoped-read path: every passage of one source inside one scope.
    Index(None, "owner_id", "journey_id", "source_id"),
    comment="Derived passage chunk of one stored source version; indexed by `passage_fts`.",
)

#: The closed `projections.kind` vocabulary: the four I2–I4 families and the three I5 derived rows.
#:
#: It is stated here because the column is a closed set, and a second, drifted copy of it in a
#: migration would let a row be stored under a kind nothing reads. `0006_goal_layer` adds
#: `skill_path`, `path_progress` and `goal_gap`; the earlier four keep their meaning, so no stored
#: row can fail the check the revision writes. Each family also has one engine constant naming its
#: value, and those constants are what the adapters import — this tuple is the database's copy of
#: the same closed set, not a second place an adapter reads its kind from.
PROJECTION_KINDS: Final[tuple[str, ...]] = (
    "skill_state",
    "readiness",
    "next_action",
    "export",
    "skill_path",
    "path_progress",
    "goal_gap",
)

#: The rendered `kind IN (...)` predicate the table's check constraint states.
#:
#: Rendered from `PROJECTION_KINDS` so the vocabulary is written once: a kind added to the tuple
#: appears in the constraint the metadata declares, and `alembic check` then reports the difference
#: from the revision until a revision adds it. The values are module constants, never caller data.
_PROJECTION_KIND_PREDICATE: Final[str] = (
    "kind IN (" + ", ".join(f"'{kind}'" for kind in PROJECTION_KINDS) + ")"
)

#: One rebuildable derived view of one journey, keyed by `(owner, journey, kind, key)` (I4.03, I5).
#:
#: Plan §7.2 lists the projection families this table holds: skill state, readiness cache,
#: next-action cache and export cache, plus the I5 derived path, step progress and goal gap. A row
#: is derived state with a watermark — the `events` sequence it was built through — so `verify` can
#: rebuild it and prove it is current, and a stale watermark is visible rather than served as if
#: fresh. The payload carries the rendered view and `content_hash` its digest, exactly as a record
#: does. The composite key is the plan's own key, and it serves both the single-projection read and
#: the "every projection of one journey" rebuild.
#:
#: `kind` is a closed set (`PROJECTION_KINDS`) enforced by `ck_projections_kind_known`: the I5 rows
#: are three more values of this one column rather than a second projection table, so one rebuild
#: reads every derived view of a journey. `0006_goal_layer` adds the constraint by recreating this
#: table, which is affordable because every row here is derived and rebuildable.
PROJECTIONS: Final[Table] = Table(
    "projections",
    METADATA,
    Column("owner_id", Text, ForeignKey("owners.owner_id"), primary_key=True),
    Column(
        "journey_id",
        Text,
        ForeignKey("journeys.journey_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("kind", Text, primary_key=True),
    Column("key", Text, primary_key=True),
    # `events.event_seq` the projection was built through; zero is a legitimate empty journal.
    Column("watermark", Integer, nullable=False),
    Column("payload", JSON, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    CheckConstraint("watermark >= 0", name="watermark_non_negative"),
    # The closed family list, checked by the database and not only by the adapter writing it.
    CheckConstraint(_PROJECTION_KIND_PREDICATE, name="kind_known"),
    comment="Derived journey view keyed by (owner_id, journey_id, kind, key) with its watermark.",
)

#: The hashed receipt one journey or account deletion leaves behind (I4.07; plan §7.2).
#:
#: A receipt states what was removed, how many rows per family, and when; `receipt_hash` is the
#: digest of exactly those contents, so a later reader can prove the counts were not edited. It
#: carries no private payload, which is why it may outlive the content it describes: `journey_id` is
#: a plain reference with **no foreign key on purpose**, because a journey deletion removes the
#: journey row and the receipt must survive it. The primary key is `(owner_id, receipt_hash)` — the
#: hash is the receipt's own identity, so no `receipt:` identifier prefix is invented (D-16). An
#: owner deletion removes its receipts through the owner foreign key, matching the data inventory's
#: "removed only with the account receipt chain".
DELETION_RECEIPTS: Final[Table] = Table(
    "deletion_receipts",
    METADATA,
    Column(
        "owner_id",
        Text,
        ForeignKey("owners.owner_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("receipt_hash", Text, primary_key=True),
    Column("target", Text, nullable=False),
    Column("journey_id", Text, nullable=True),
    Column("counts", JSON, nullable=False),
    Column("deleted_at", Text, nullable=False),
    # The four I5 families, counted beside the JSON `counts` inventory (`0006_goal_layer`). They are
    # INTEGER columns with a server default of `0`, so a receipt written before this revision reads
    # back as "the family held no row" without a rewrite, and a later query can compare a count
    # without decoding JSON. No payload column is added: a receipt counts rows and never content.
    # They are declared last because `ADD COLUMN` can only append: writing them here keeps the
    # metadata's column order the physical one, so a reflected row and a declared row agree.
    Column("goal_count", Integer, nullable=False, server_default=text("0")),
    Column("skill_profile_count", Integer, nullable=False, server_default=text("0")),
    Column("path_count", Integer, nullable=False, server_default=text("0")),
    Column("progress_count", Integer, nullable=False, server_default=text("0")),
    # The audit read: the receipts of one journey, and the receipts of one owner when the journey is
    # already gone (the owner prefix is the primary key).
    Index(None, "owner_id", "journey_id"),
    comment="Owner-scoped hashed deletion receipt; counts and digest only, never content.",
)

#: One immutable version of one journey's goal, with its basis-labelled targets (I5; ADR-014 §1).
#:
#: The journey is the scope of a goal, so `(journey_id, version)` is the key: a goal belongs to one
#: journey rather than to the owner as a whole, and a path or gap derived from version 2 keeps
#: reading version 2 after a later version is stored (ADR-004; plan §7.1). `owner_id` is copied onto
#: the row so a scoped read filters the owner without joining `journeys`; it is written from the
#: runtime's `Scope`, never from a payload value.
#:
#: The payload is the validated `Goal` document as embedded JSON because a version is read whole —
#: its type, title, outcome, pinned graph and template versions and its targets travel together and
#: no query filters on a field inside it. Normalising the targets into a second table would let one
#: goal version's targets be edited while its `version` stayed the same: that immutability rule is
#: exactly what this key states.
GOALS: Final[Table] = Table(
    "goals",
    METADATA,
    Column(
        "journey_id",
        Text,
        ForeignKey("journeys.journey_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("version", Integer, primary_key=True),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("created_at", Text, nullable=False),
    CheckConstraint("version > 0", name="version_positive"),
    comment="Immutable goal version keyed by (journey_id, version) with its JSON payload.",
)

#: One immutable version of one owner's self-reported skill profile (I5; ADR-015 §3).
#:
#: The owner is the scope and never a journey: ADR-014 §3 makes the profile the one durable
#: onboarding record that outlives a single goal, so account deletion reaches it while journey
#: deletion deliberately does not. That is why this table carries no `journey_id` column at all —
#: one would delete the learner's own answers with the goal they abandoned.
#:
#: `(owner_id, version)` is the key for the same immutability reason as `goals`: a correction
#: writes a new version rather than editing the one a plan, path or gap was derived from. The
#: payload is the validated `SkillProfileVersion` document as embedded JSON, because the document is
#: read whole and no query filters inside it.
SKILL_PROFILES: Final[Table] = Table(
    "skill_profiles",
    METADATA,
    Column("owner_id", Text, ForeignKey("owners.owner_id"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("payload", JSON, nullable=False),
    Column("created_at", Text, nullable=False),
    CheckConstraint("version > 0", name="version_positive"),
    comment="Immutable profile version keyed by (owner_id, version) with its JSON payload.",
)

#: The closed `analysis_work_items.kind` vocabulary: the two analysis families the registry joins.
WORK_ITEM_KINDS: Final[tuple[str, ...]] = ("job", "review")

#: The closed `analysis_work_items.stage` vocabulary: the child steps inside one async parent.
WORK_ITEM_STAGES: Final[tuple[str, ...]] = ("job", "candidate", "gaps")

#: The closed `analysis_work_items.state` vocabulary: what a status read, a retry and a worker
#: report.
WORK_ITEM_STATES: Final[tuple[str, ...]] = (
    "queued",
    "running",
    "complete",
    "partial",
    "needs_input",
    "failed",
    "interrupted",
    "pending",
    "skipped",
)

#: The closed `analysis_work_items.phase` vocabulary: the execution marker a dispatch publishes.
WORK_ITEM_PHASES: Final[tuple[str, ...]] = (
    "queued",
    "loading_inputs",
    "requesting_model",
    "validating",
    "committing",
    "ready",
)


def _closed_predicate(column: str, values: tuple[str, ...], *, nullable: bool = False) -> str:
    """Render one closed-vocabulary predicate for a check constraint.

    Args:
        column: Column the predicate names, for example `state`.
        values: Closed vocabulary the column accepts.
        nullable: True when the column may be NULL, which `stage` and `phase` may.

    Returns:
        A SQL `IN (...)` predicate listing the values as quoted literals. The values are module
        constants and the column name is written at this module's own call sites, so nothing here is
        interpolated from a caller and the rendered statement is fixed.
    """
    rendered = ", ".join(f"'{value}'" for value in values)
    return (
        f"{column} IS NULL OR {column} IN ({rendered})" if nullable else f"{column} IN ({rendered})"
    )


#: The durable async work registry: one journey-scoped membership row per unit of queued work (I0).
#:
#: The row says which asynchronous unit of work belongs to one owner and journey, which child stage
#: it is and which earlier attempt it continues; the attempt's immutable pins, usage and provenance
#: live in `operation_runs`, which `run_id` names. It therefore stores **no** request text, source
#: text, prompt text, model output, URL, token or provider echo: a status read built from this table
#: is safe to log, persist and return without a redaction pass, which is exactly the rule plan §4
#: and the IDD §9 keep for queue metadata.
#:
#: `kind` is the operation family, `stage` the child step and both are closed sets checked by the
#: database. `state` is the closed outcome vocabulary a reader reports; `phase` is the closed
#: execution marker a dispatch publishes, NULL while a row has published none. `parent_work_item_id`
#: and `retry_of_work_item_id` are self-referencing foreign keys, so a child cannot name a parent
#: that does not exist: deleting a parent removes its children, while deleting an attempt clears its
#: retries' link instead of removing work the learner is still owed.
#:
#: `lease_token`/`lease_expires_at` are NULL while nothing holds the row, and `attempt_generation` —
#: NOT NULL with a server default of `0`, mirroring `operation_runs.attempt_count` — is what fences
#: a stale claimant's write. `reservation_id`/`reserved_cost_micros` are the open spend hold of an
#: admitted dispatch in integer micro-USD, where NULL means "no hold" and never zero.
#: `compatibility_digest` is the content-free digest that lets a later start join compatible work
#: already in flight, and `error_code` holds a closed `ErrorCode` value only. Every row is
#: journey-scoped, so journey or account deletion removes the work recorded against it.
ANALYSIS_WORK_ITEMS: Final[Table] = Table(
    "analysis_work_items",
    METADATA,
    # Application-issued `work:<uuid7>` identity; never a client value, so a client cannot name the
    # row a second request would collide with.
    Column("work_item_id", Text, primary_key=True),
    Column("owner_id", Text, ForeignKey("owners.owner_id", ondelete="CASCADE"), nullable=False),
    # Both scope columns are NOT NULL: this registry holds no owner-scoped row, so the journey
    # deletion rule of plan §6.5 covers every row it stores.
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=False
    ),
    Column("kind", Text, nullable=False),
    # NULL on a parent; a child names the step it performs.
    Column("stage", Text, nullable=True),
    Column(
        "parent_work_item_id",
        Text,
        ForeignKey("analysis_work_items.work_item_id", ondelete="CASCADE"),
        nullable=True,
    ),
    # A retry outlives the attempt it continues, so its link is cleared rather than its row removed.
    Column(
        "retry_of_work_item_id",
        Text,
        ForeignKey("analysis_work_items.work_item_id", ondelete="SET NULL"),
        nullable=True,
    ),
    # The attempt's pin row, or NULL while no run has been reserved for this work.
    Column("run_id", Text, ForeignKey("operation_runs.run_id", ondelete="CASCADE"), nullable=True),
    Column("state", Text, nullable=False),
    Column("phase", Text, nullable=True),
    # The row's optimistic version; NOT NULL with a server default of `1`, because an appended row
    # is always version one and a row rewritten by a later claim is version two and above.
    Column("revision", Integer, nullable=False, server_default=text("1")),
    Column("attempt_generation", Integer, nullable=False, server_default=text("0")),
    Column("lease_token", Text, nullable=True),
    Column("lease_expires_at", Text, nullable=True),
    Column("dispatch_started_at", Text, nullable=True),
    # The open spend hold of an admitted dispatch: an identifier and integer micro-USD, where NULL
    # is "no hold" and never a zero cost.
    Column("reservation_id", Text, nullable=True),
    Column("reserved_cost_micros", Integer, nullable=True),
    Column("compatibility_digest", Text, nullable=True),
    Column("error_code", Text, nullable=True),
    # Caller-supplied instants, so no read of this table ever depends on wall-clock time.
    Column("created_at", Text, nullable=False),
    Column("updated_at", Text, nullable=False),
    CheckConstraint(_closed_predicate("kind", WORK_ITEM_KINDS), name="kind_known"),
    CheckConstraint(
        _closed_predicate("stage", WORK_ITEM_STAGES, nullable=True), name="stage_known"
    ),
    CheckConstraint(_closed_predicate("state", WORK_ITEM_STATES), name="state_known"),
    CheckConstraint(
        _closed_predicate("phase", WORK_ITEM_PHASES, nullable=True), name="phase_known"
    ),
    CheckConstraint("revision > 0", name="revision_positive"),
    CheckConstraint("attempt_generation >= 0", name="attempt_generation_non_negative"),
    CheckConstraint(
        "reserved_cost_micros IS NULL OR reserved_cost_micros >= 0",
        name="reserved_cost_non_negative",
    ),
    # The latest-by-kind recovery read: one scope, one family, newest last.
    Index(None, "owner_id", "journey_id", "kind", "created_at"),
    # The queue-recovery read: the rows still open whose lease has lapsed.
    Index(None, "state", "lease_expires_at"),
    # The child join: every child of one parent, in stage order.
    Index(None, "parent_work_item_id", "stage"),
    # The reuse lookup. Deliberately not unique: two live parents may share a digest, and admission
    # decides which one is reusable.
    Index(None, "compatibility_digest"),
    comment="Journey-scoped async work membership: kind, stage, state, lease, hold; never content.",
)

#: One ledger row for one live model call; the hard-cap source of the live budget (LIVE.02).
#:
#: Plan §7.2 fixes the columns: owner/journey/run, model, input/output/cached tokens, integer
#: `cost_micro_usd`, the reported/estimated/unknown basis and the record time. Nothing else is
#: stored — no prompt, response, endpoint or credential — so the ledger can be read, reported and
#: exported without leaking content (IDD §9; ADR-013). A token count and the cost stay nullable
#: because `unknown` is never recorded as zero; the CHECK constraints only refuse a negative figure,
#: and the three-value basis vocabulary belongs to the contract rather than to a CHECK here.
#:
#: `ledger_seq` is monotonic across deletes (`AUTOINCREMENT`) so an audit never reuses an order. The
#: run foreign key cascades: a journey deletion removes its runs and their spend rows with them, and
#: a spend row can never name a run that does not exist. The cap query sums `cost_micro_usd` for one
#: owner, which the `(owner_id, recorded_at)` index serves; a run's own spend is read by `run_id`.
SPEND_LEDGER: Final[Table] = Table(
    "spend_ledger",
    METADATA,
    Column("ledger_seq", Integer, primary_key=True, autoincrement=True),
    Column("owner_id", Text, ForeignKey("owners.owner_id"), nullable=False),
    Column(
        "journey_id", Text, ForeignKey("journeys.journey_id", ondelete="CASCADE"), nullable=True
    ),
    Column("run_id", Text, ForeignKey("operation_runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("model", Text, nullable=False),
    # `reported`, `estimated` or `unknown`; the contract owns the vocabulary and the both-or-neither
    # rule between the basis and its figures.
    Column("basis", Text, nullable=False),
    Column("input_tokens", Integer, nullable=True),
    Column("output_tokens", Integer, nullable=True),
    Column("cached_input_tokens", Integer, nullable=True),
    # Integer micro-USD, never a float: the cap is compared as an integer, so no rounding may drift.
    Column("cost_micro_usd", Integer, nullable=True),
    Column("recorded_at", Text, nullable=False),
    CheckConstraint("input_tokens IS NULL OR input_tokens >= 0", name="input_tokens_non_negative"),
    CheckConstraint(
        "output_tokens IS NULL OR output_tokens >= 0", name="output_tokens_non_negative"
    ),
    CheckConstraint(
        "cached_input_tokens IS NULL OR cached_input_tokens >= 0",
        name="cached_input_tokens_non_negative",
    ),
    CheckConstraint(
        "cost_micro_usd IS NULL OR cost_micro_usd >= 0", name="cost_micro_usd_non_negative"
    ),
    Index(None, "owner_id", "recorded_at"),
    Index(None, "run_id"),
    sqlite_autoincrement=True,
    comment="Live model spend per owner/journey/run: tokens, integer micro-USD and basis.",
)

#: Replay guard keyed by owner, operation and caller-supplied key.
IDEMPOTENCY_KEYS: Final[Table] = Table(
    "idempotency_keys",
    METADATA,
    Column("owner_id", Text, ForeignKey("owners.owner_id"), primary_key=True),
    Column("operation", Text, primary_key=True),
    Column("key", Text, primary_key=True),
    Column("request_hash", Text, nullable=False),
    Column("run_id", Text, nullable=False),
    Column("response_hash", Text, nullable=True),
    Column("created_at", Text, nullable=False),
    comment="Replay guard: a stored receipt is returned when the request hash matches.",
)
