"""SQLAlchemy Core schema metadata: the single truth Alembic diffs against.

The tables here describe the seven-table baseline in plan section 6.2 and ADR-002, plus the two
tables revision ``0002`` adds for local authentication (H1). Alembic's ``env.py`` imports
:data:`METADATA` as ``target_metadata``, ``alembic check`` compares the live database with it, and
revisions ``0001_init`` and ``0002_accounts_and_sessions`` are the SQL that creates it, while
``0003_one_active_journey`` adds the partial unique index that keeps one active journey per
account. A schema change therefore arrives as both a metadata edit and a new revision; a metadata
change with no revision fails CI.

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
declares the storage type. FTS5 tables, triggers and retention purges are later revisions
(ADR-002 consequences).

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
    comment="Demo principal anchor; every scoped row names its owner.",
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
    comment="Versioned authoritative records keyed by (record_id, version).",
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
    # Provider-reported usage, or NULL when the provider reported none: unknown is never zero.
    Column("usage", JSON, nullable=True),
    Column("error_code", Text, nullable=True),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text, nullable=True),
    Column("duration_ms", Integer, nullable=True),
    Column("trace_ref", Text, nullable=True),
    CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="duration_ms_non_negative"),
    Index(None, "owner_id", "status"),
    comment="Durable operation state: status, input versions, model provenance and timings.",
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
