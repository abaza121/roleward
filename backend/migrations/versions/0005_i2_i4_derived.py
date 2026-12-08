"""Add the I2–I4 derived, retrieval and accounting objects and the runner's scoped columns.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-05

This is the one additive revision plan §7.2 authorises for the combined milestone, and it is the
only revision that writes these shapes. It creates seven tables, one derived FTS5 index with its
three maintenance triggers, and eight indexes, and it appends four nullable-or-defaulted columns to
``journeys`` and four to ``operation_runs`` with ``ALTER TABLE ADD COLUMN``. No ``0001``–``0004``
table is rebuilt, no existing column changes type or nullability and no row is updated, so a
database migrated from empty and one migrated from ``0004`` reach the same schema while every
earlier row keeps its value.

The seven tables, and why each is here:

``lessons``
    The frozen lesson projection, keyed by ``(activity_id, version)``: the body and exercise the
    learner reads, the pack/objective/rubric versions it pins, its citation manifest and a content
    hash. It is a projection of records, so it is separate from them and rebuildable from the pack
    and objective versions it names (LKRES §3; ADR-012 D-16).

``plan_documents``
    The validated eight-section plan document, keyed by ``(plan_id, version)``, beside the frozen
    ``PlanVersion`` rather than inside it (plan §7.2): the Markdown text, the eight sections, the
    three appendices, the narratives and a content hash. ADR-012 makes this the one document the
    roadmap view and the export both render.

``notebooks``
    One row per journey: the selected plan version, selected and excluded snapshot identifiers, the
    active pack versions, note identifiers and an optimistic version. LKRES §3 keys the notebook by
    journey, and D-16 gives it no identifier prefix, so the journey is the primary key.

``passages`` + ``passage_fts``
    The derived passage chunks and the lexical index over them (ADR-011 D-15). ``passage_id`` is a
    stable ``span:<uuid7>`` value, ``(source_id, source_version, chunk_index)`` is unique so a
    rebuild reproduces the same boundaries, and the composite foreign key removes a passage when its
    stored source version is deleted. ``passage_fts`` is an FTS5 virtual table maintained by the
    three ``passages_fts_*`` triggers, so an insert, update or delete of a passage updates the index
    in the same transaction the passage row changes in — the index cannot drift from its rows, and a
    deletion leaves no retrieval behind. It is created as raw DDL because FTS5 has no Core table
    representation; ``migrations/env.py`` filters exactly these derived names from autogenerate.

``projections``
    Rebuildable journey views keyed by ``(owner_id, journey_id, kind, key)``: skill state, readiness
    cache, next-action cache and export cache, each with the ``events`` watermark it was built
    through, its payload, a content hash and its update time (plan §7.2; I4.03).

``deletion_receipts``
    The owner-scoped hashed receipt a journey or account deletion leaves behind (plan §7.2; ADR-011
    D-18). It stores the target, the deleted journey identifier, per-family row counts, the instant
    and the receipt's own digest, and no private payload, so it may outlive the content it
    describes. ``journey_id`` deliberately carries no foreign key: the journey it names is already
    gone when the receipt is written.

``spend_ledger``
    One row per live model call: owner/journey/run, model, input/output/cached token counts, integer
    ``cost_micro_usd``, the ``reported``/``estimated``/``unknown`` basis and the record time (plan
    §7.2; ADR-013; LIVE.02). It is the hard-cap source, so the amount is an integer and ``unknown``
    stays NULL rather than becoming zero. No prompt or response text is stored.

The additive columns:

``operation_runs.lease_owner``/``lease_expires_at``/``attempt_count``/``result_hash``
    State of the single-process durable runner (X.09): who holds the run and until when, how many
    claims it has taken, and the content hash of its validated result. ``attempt_count`` is NOT NULL
    with a server default of ``0``, so a run written before this revision reads back as "no attempt
    recorded yet" without a backfill; the other three stay NULL on old rows because those facts
    genuinely did not exist.

``journeys.active_plan_id``/``active_plan_version``/``profile_version``/``job_snapshot_id``
    The scoped read pointers the shell resolves: the approved plan a journey is working through, the
    reviewed profile baseline the plan was built from, and the ``source:<uuid7>`` job snapshot the
    journey is scoped to. All four are nullable so every journey written before this revision stays
    readable with no backfill.

Tutor turns and exposure events are deliberately absent: they stay append-only ``events`` payloads,
and a session record holds only the last-turn pointer and draft (plan §7.2), so this revision adds
no conversation table. No new identifier prefix is introduced and no frozen v1 schema byte changes.

Downgrade drops exactly what this revision created, in reverse dependency order: the triggers and
the FTS virtual table, then each new table, then the appended columns with ``ALTER TABLE DROP
COLUMN`` (native SQLite since 3.35). Dropping a column leaves the rest of its table — keys, checks
and rows — untouched, so a downgraded database really is the ``0004`` schema again and no
authoritative record is deleted to restore it. The FTS shadow tables are removed by SQLite when the
virtual table is dropped.
"""

from __future__ import annotations

from typing import Final

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic. Keep them literal: a revision is a historical record and
# must not change meaning when the metadata it was generated from moves on.
revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | None = None
depends_on: str | None = None

#: The derived lexical index over `passages`, and the name `alembic check` filters (env.py).
PASSAGE_FTS_TABLE: Final[str] = "passage_fts"

#: Trigger names that keep the FTS index equal to its authoritative rows. They live beside the
#: table in SQLite's namespace, so the drop order in `downgrade` is trigger first, table second.
PASSAGE_FTS_INSERT_TRIGGER: Final[str] = "trg_passages_fts_insert"
PASSAGE_FTS_DELETE_TRIGGER: Final[str] = "trg_passages_fts_delete"
PASSAGE_FTS_UPDATE_TRIGGER: Final[str] = "trg_passages_fts_update"

#: Columns this revision appends to `operation_runs`, in the order the downgrade removes them.
OPERATION_RUN_COLUMNS: Final[tuple[str, ...]] = (
    "lease_owner",
    "lease_expires_at",
    "attempt_count",
    "result_hash",
)

#: Columns this revision appends to `journeys`, in the order the downgrade removes them.
JOURNEY_COLUMNS: Final[tuple[str, ...]] = (
    "active_plan_id",
    "active_plan_version",
    "profile_version",
    "job_snapshot_id",
)


def _create_lessons() -> None:
    """Create the frozen lesson projection keyed by `(activity_id, version)`.

    Returns:
        None. The table and its one documented read index are created; no row is written.
    """
    op.create_table(
        "lessons",
        sa.Column("activity_id", sa.Text(), nullable=False),
        # Monotonic lesson version: a new pack, objective or rubric version is a new lesson version,
        # never an edit of this one (LKRES §3).
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=False),
        # The pinned versions the lesson froze. They are references, not foreign keys: the records
        # they name are keyed `(record_id, version)` and resolved by the materialisation commit,
        # and a constraint here would only add a cascade order to journey deletion.
        sa.Column("pack_id", sa.Text(), nullable=False),
        sa.Column("pack_version", sa.Integer(), nullable=False),
        sa.Column("objective_id", sa.Text(), nullable=False),
        sa.Column("objective_version", sa.Integer(), nullable=False),
        sa.Column("rubric_id", sa.Text(), nullable=False),
        # The rubric's own version is a free-form string (PRD §5 rule 1), not the record version.
        sa.Column("rubric_version", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("exercise", sa.Text(), nullable=False),
        # Claim-to-passage citations only; never the source text itself.
        sa.Column("citation_manifest", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("activity_id", "version"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        # Derived journey content never outlives the journey it belongs to (plan §6.5, ADR-011).
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint("version > 0", name="version_positive"),
        sa.CheckConstraint("pack_version > 0", name="pack_version_positive"),
        sa.CheckConstraint("objective_version > 0", name="objective_version_positive"),
    )
    op.create_index(
        "ix_lessons_owner_id_journey_id_activity_id_version",
        "lessons",
        ["owner_id", "journey_id", "activity_id", "version"],
    )


def _create_plan_documents() -> None:
    """Create the eight-section plan document keyed by `(plan_id, version)`.

    Returns:
        None. The table and its scoped read index are created; no row is written.
    """
    op.create_table(
        "plan_documents",
        sa.Column("plan_id", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=False),
        # The complete rendered document and the structured parts it was rendered from. Sections,
        # appendices and narratives are JSON because each is read whole with the document.
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column("sections", sa.JSON(), nullable=False),
        sa.Column("appendices", sa.JSON(), nullable=False),
        sa.Column("narratives", sa.JSON(), nullable=False),
        # SHA-256 of `markdown`, so a re-render is comparable and a changed text is detectable.
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("plan_id", "version"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint("version > 0", name="version_positive"),
    )
    op.create_index(
        "ix_plan_documents_owner_id_journey_id_plan_id_version",
        "plan_documents",
        ["owner_id", "journey_id", "plan_id", "version"],
    )


def _create_notebooks() -> None:
    """Create the one-per-journey notebook row with its plan pin and selection sets.

    Returns:
        None. The table and its owner-sweep index are created; no row is written.
    """
    op.create_table(
        "notebooks",
        sa.Column("journey_id", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        # Exact approved plan version the notebook is pinned to; a revision moves the notebook on.
        sa.Column("plan_id", sa.Text(), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        # Identifier sets and pack references, stored as JSON because a selection revision replaces
        # them as a whole and no query joins through them.
        sa.Column("selected_snapshot_ids", sa.JSON(), nullable=False),
        sa.Column("excluded_snapshot_ids", sa.JSON(), nullable=False),
        sa.Column("active_packs", sa.JSON(), nullable=False),
        sa.Column("note_ids", sa.JSON(), nullable=False),
        # Optimistic version of this selection revision, so a stale write is refused explicitly.
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("journey_id"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint("version > 0", name="version_positive"),
        sa.CheckConstraint("plan_version > 0", name="plan_version_positive"),
    )
    op.create_index("ix_notebooks_owner_id_journey_id", "notebooks", ["owner_id", "journey_id"])


def _create_passages() -> None:
    """Create the derived passage chunks and their unique deterministic-boundary rule.

    Returns:
        None. The table, the composite source foreign key, the unique chunk key and the scoped read
        index are created; no row is written.
    """
    op.create_table(
        "passages",
        # Stable `span:<uuid7>` identifier, allocated once and reused by every rebuild so a rebuild
        # is compared by content rather than by newly minted identifiers (ADR-011).
        sa.Column("passage_id", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        # Nullable exactly as `records.journey_id` is: a captured source may be owner-scoped.
        sa.Column("journey_id", sa.Text(), nullable=True),
        sa.Column("source_id", sa.Text(), nullable=False),
        sa.Column("source_version", sa.Integer(), nullable=False),
        # Zero-based chunk position inside the source version; part of the unique boundary key.
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        # Character offsets in the stored source text, so a citation quotes exactly this passage.
        sa.Column("span_start", sa.Integer(), nullable=False),
        sa.Column("span_end", sa.Integer(), nullable=False),
        sa.Column("locator", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("passage_id"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        # The passage belongs to one exact stored source version and is removed with it.
        sa.ForeignKeyConstraint(
            ["source_id", "source_version"],
            ["records.record_id", "records.version"],
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("source_version > 0", name="source_version_positive"),
        sa.CheckConstraint("chunk_index >= 0", name="chunk_index_non_negative"),
        sa.CheckConstraint(
            "span_start >= 0 AND span_end > span_start", name="span_offsets_ordered"
        ),
        # Deterministic chunk boundaries: one chunk index per source version, never two.
        sa.UniqueConstraint("source_id", "source_version", "chunk_index"),
    )
    op.create_index(
        "ix_passages_owner_id_journey_id_source_id",
        "passages",
        ["owner_id", "journey_id", "source_id"],
    )


def _create_passage_fts() -> None:
    """Create the FTS5 index over passages and the triggers that keep it equal to them.

    Returns:
        None. The virtual table and three triggers are created; the FTS index stays empty until a
        passage row is inserted, which the triggers index in the same transaction.

    Notes:
        FTS5 is compiled into the pinned CPython build (proven on the pinned interpreter by the
        migration tests), and the virtual table is created here rather than in the model so a
        database is never handed a passages table without the index its documented query path needs.
    """
    op.execute(
        f"CREATE VIRTUAL TABLE {PASSAGE_FTS_TABLE} "
        "USING fts5(passage_id UNINDEXED, text, tokenize = 'unicode61')"
    )
    # The three triggers make the index deletion-aware by construction: no writer has to remember a
    # second statement, and deleting a passage (directly or through a source or journey cascade)
    # removes its retrieval row in the same transaction.
    op.execute(
        f"""
        CREATE TRIGGER {PASSAGE_FTS_INSERT_TRIGGER} AFTER INSERT ON passages BEGIN
            INSERT INTO {PASSAGE_FTS_TABLE} (passage_id, text)
            VALUES (new.passage_id, new.text);
        END
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER {PASSAGE_FTS_DELETE_TRIGGER} AFTER DELETE ON passages BEGIN
            DELETE FROM {PASSAGE_FTS_TABLE} WHERE passage_id = old.passage_id;
        END
        """
    )
    op.execute(
        f"""
        CREATE TRIGGER {PASSAGE_FTS_UPDATE_TRIGGER} AFTER UPDATE OF text ON passages BEGIN
            DELETE FROM {PASSAGE_FTS_TABLE} WHERE passage_id = old.passage_id;
            INSERT INTO {PASSAGE_FTS_TABLE} (passage_id, text)
            VALUES (new.passage_id, new.text);
        END
        """
    )


def _create_projections() -> None:
    """Create the rebuildable journey projections keyed by owner, journey, kind and key.

    Returns:
        None. The table is created with its composite primary key; no row is written.
    """
    op.create_table(
        "projections",
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=False),
        # Projection family (`skill_state`, `readiness`, `next_action`, `export`) and the key inside
        # it. The vocabulary belongs to the contract, so no CHECK invents one here.
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        # `events.event_seq` this projection was built through; zero is a legitimate empty journal.
        sa.Column("watermark", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("owner_id", "journey_id", "kind", "key"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint("watermark >= 0", name="watermark_non_negative"),
    )


def _create_deletion_receipts() -> None:
    """Create the owner-scoped hashed deletion receipt with no private payload.

    Returns:
        None. The table and its journey-audit index are created; no row is written.
    """
    op.create_table(
        "deletion_receipts",
        sa.Column("owner_id", sa.Text(), nullable=False),
        # The receipt's own canonical digest is its identity, so no `receipt:` prefix is invented.
        sa.Column("receipt_hash", sa.Text(), nullable=False),
        # `journey` or `account`; the contract owns the vocabulary.
        sa.Column("target", sa.Text(), nullable=False),
        # Plain reference with no foreign key on purpose: the journey it names has already been
        # deleted when the receipt is written, and the receipt must survive that deletion.
        sa.Column("journey_id", sa.Text(), nullable=True),
        # Counts of rows removed per store family: table or record type plus a count, never content.
        sa.Column("counts", sa.JSON(), nullable=False),
        sa.Column("deleted_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("owner_id", "receipt_hash"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"], ondelete="CASCADE"),
    )
    op.create_index(
        "ix_deletion_receipts_owner_id_journey_id", "deletion_receipts", ["owner_id", "journey_id"]
    )


def _create_spend_ledger() -> None:
    """Create the live spend ledger that is the hard-cap source.

    Returns:
        None. The table and its two documented read indexes are created; no row is written.
    """
    op.create_table(
        "spend_ledger",
        # Monotonic across deletes (`AUTOINCREMENT`), so an audit order never reuses a freed rowid.
        sa.Column("ledger_seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=True),
        # One ledger row belongs to one operation run; deleting the run (or its journey) removes it.
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        # `reported`, `estimated` or `unknown`. The three-value vocabulary and the both-or-neither
        # rule between the basis and its figures belong to the contract, not to a CHECK here.
        sa.Column("basis", sa.Text(), nullable=False),
        # NULL means the provider reported no count; zero is a reported count of zero, never the
        # placeholder for unknown (Engine Spec §4.4; T30).
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cached_input_tokens", sa.Integer(), nullable=True),
        # Integer micro-USD: the cap is compared as an integer, so no float rounding can drift.
        sa.Column("cost_micro_usd", sa.Integer(), nullable=True),
        sa.Column("recorded_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("ledger_seq"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["operation_runs.run_id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0", name="input_tokens_non_negative"
        ),
        sa.CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0", name="output_tokens_non_negative"
        ),
        sa.CheckConstraint(
            "cached_input_tokens IS NULL OR cached_input_tokens >= 0",
            name="cached_input_tokens_non_negative",
        ),
        sa.CheckConstraint(
            "cost_micro_usd IS NULL OR cost_micro_usd >= 0", name="cost_micro_usd_non_negative"
        ),
    )
    op.create_index(
        "ix_spend_ledger_owner_id_recorded_at", "spend_ledger", ["owner_id", "recorded_at"]
    )
    op.create_index("ix_spend_ledger_run_id", "spend_ledger", ["run_id"])


def _add_run_runner_columns() -> None:
    """Append the durable runner's lease and attempt columns to `operation_runs`.

    Returns:
        None. Four columns and the recovery index are added; existing rows are not rewritten.
    """
    # `ADD COLUMN` is the one in-place schema change SQLite offers. An existing row keeps every
    # value and reports NULL for the three facts it never had; `attempt_count` reports 0 because a
    # run that predates the runner really has taken no claim.
    op.add_column("operation_runs", sa.Column("lease_owner", sa.Text(), nullable=True))
    op.add_column("operation_runs", sa.Column("lease_expires_at", sa.Text(), nullable=True))
    op.add_column(
        "operation_runs",
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("operation_runs", sa.Column("result_hash", sa.Text(), nullable=True))
    # The recovery read: the runs whose lease has lapsed, found by status and expiry.
    op.create_index(
        "ix_operation_runs_status_lease_expires_at",
        "operation_runs",
        ["status", "lease_expires_at"],
    )


def _add_journey_plan_pointers() -> None:
    """Append the journey's active plan, profile and job-snapshot pointers.

    Returns:
        None. Four nullable columns are added; existing rows keep NULL and need no backfill.
    """
    op.add_column("journeys", sa.Column("active_plan_id", sa.Text(), nullable=True))
    op.add_column("journeys", sa.Column("active_plan_version", sa.Integer(), nullable=True))
    op.add_column("journeys", sa.Column("profile_version", sa.Integer(), nullable=True))
    op.add_column("journeys", sa.Column("job_snapshot_id", sa.Text(), nullable=True))


def upgrade() -> None:
    """Create the I2–I4 objects and append the runner and journey pointer columns."""
    # 1. Derived plan, lesson and notebook projections. Created before the passage table only to
    #    keep the reading order of plan §7.2; none of the three references another.
    _create_lessons()
    _create_plan_documents()
    _create_notebooks()

    # 2. The derived passage index. `passages` follows `records` because its composite foreign key
    #    points at that table, and the FTS virtual table follows `passages` so the triggers it
    #    creates always name an existing table.
    _create_passages()
    _create_passage_fts()

    # 3. Derived views, deletion receipts and the spend ledger. `spend_ledger` follows
    #    `operation_runs`, which `0001` created.
    _create_projections()
    _create_deletion_receipts()
    _create_spend_ledger()

    # 4. The additive columns last, so a failure in any created object leaves the two existing
    #    tables exactly as `0004` wrote them.
    _add_run_runner_columns()
    _add_journey_plan_pointers()


def downgrade() -> None:
    """Drop every object this revision created and remove the appended columns."""
    # Reverse dependency order, and the appended columns before the tables they index: SQLite
    # refuses `DROP COLUMN` for a column an index covers, so the recovery index goes first.
    op.drop_index("ix_operation_runs_status_lease_expires_at", table_name="operation_runs")
    # `DROP COLUMN` is native SQLite since 3.35 and leaves the table's other columns, keys, checks
    # and rows untouched, so a downgraded database really is the `0004` schema again.
    op.drop_column("operation_runs", "result_hash")
    op.drop_column("operation_runs", "attempt_count")
    op.drop_column("operation_runs", "lease_expires_at")
    op.drop_column("operation_runs", "lease_owner")
    op.drop_column("journeys", "job_snapshot_id")
    op.drop_column("journeys", "profile_version")
    op.drop_column("journeys", "active_plan_version")
    op.drop_column("journeys", "active_plan_id")

    op.drop_index("ix_spend_ledger_run_id", table_name="spend_ledger")
    op.drop_index("ix_spend_ledger_owner_id_recorded_at", table_name="spend_ledger")
    op.drop_table("spend_ledger")
    op.drop_index("ix_deletion_receipts_owner_id_journey_id", table_name="deletion_receipts")
    op.drop_table("deletion_receipts")
    op.drop_table("projections")
    # Triggers go before the virtual table they write to, and both go before `passages`, which they
    # reference. Dropping the virtual table also removes FTS5's private shadow tables.
    op.execute(f"DROP TRIGGER {PASSAGE_FTS_UPDATE_TRIGGER}")
    op.execute(f"DROP TRIGGER {PASSAGE_FTS_DELETE_TRIGGER}")
    op.execute(f"DROP TRIGGER {PASSAGE_FTS_INSERT_TRIGGER}")
    op.execute(f"DROP TABLE {PASSAGE_FTS_TABLE}")
    op.drop_index("ix_passages_owner_id_journey_id_source_id", table_name="passages")
    op.drop_table("passages")
    op.drop_index("ix_notebooks_owner_id_journey_id", table_name="notebooks")
    op.drop_table("notebooks")
    op.drop_index(
        "ix_plan_documents_owner_id_journey_id_plan_id_version", table_name="plan_documents"
    )
    op.drop_table("plan_documents")
    op.drop_index("ix_lessons_owner_id_journey_id_activity_id_version", table_name="lessons")
    op.drop_table("lessons")
