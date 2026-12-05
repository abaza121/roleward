"""Add the I1 ingestion records: single-version sources, the shared catalog and run provenance.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-05

This revision is additive only, with one deliberate exception that is still row-preserving: it
creates three tables and four indexes and it adds two nullable columns to ``operation_runs`` with
``ALTER TABLE ADD COLUMN``. No ``0001``–``0003`` table is rebuilt, no existing column changes type
or nullability and no row is updated, so a database migrated from ``0003`` and one migrated from
empty reach the same schema while every I0 row keeps the value it had.

The five objects, and why each is here (plan section 4 "SQLite", ADR-002, ADR-004 D-04):

``uq_records_source_single_version``
    A captured source has exactly one immutable snapshot version: a material change is a new
    ``source:<uuid7>`` identifier, never version 2 of the same one. The index is *partial* —
    ``WHERE record_type = 'source'`` — so only the D-04 ``source`` prefix is constrained and every
    versioned record type keeps its ordinary history. A full unique index on ``record_id`` would
    make a second version of a profile, plan or gap record impossible.

``canonical_entries``
    The reviewed shared vocabulary, versioned as a whole: the key is
    ``(canonical_id, catalog_version)`` so re-seeding appends a reviewed set instead of updating
    rows in place. It carries no owner/journey column because nothing in it is private, and a
    private submission may never write it.

``canonical_aliases``
    The D-04 alias table. Its key includes ``canonical_id``, so one normalised string may hold
    several candidates — the resolver has to be able to answer ``ambiguous`` and defer rather than
    auto-merge. The composite foreign key keeps an alias inside its own catalog version.

``operation_runs.output_schema_name``/``output_schema_version``
    Nullable identity of the versioned document an operation's output was validated against.
    Nullable so every run recorded before this revision stays readable without a backfill, and so an
    operation that returns no versioned document claims none. Both columns are added with
    ``ADD COLUMN``, which SQLite performs in place: the rows are not rewritten. That is also why the
    both-or-neither rule is not a table-level ``CHECK`` here — SQLite can only add one by rebuilding
    the table — and is enforced by the commit path instead.

``operation_run_checkpoints``
    Append-only resumable state per operation run, scoped by owner and journey exactly like the run
    it belongs to. The payload holds identifiers, counters and a step result, never raw upload
    bytes, source text or provider payloads.

Downgrade drops exactly what this revision created, in reverse dependency order. The two added
columns are dropped with ``ALTER TABLE DROP COLUMN``, which SQLite supports since 3.35 and which
leaves the rest of ``operation_runs`` — including its check constraint — untouched. Nothing here
deletes an authoritative record to restore the older schema.
"""

from __future__ import annotations

from typing import Final

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic. Keep them literal: a revision is a historical record and
# must not change meaning when the metadata it was generated from moves on.
revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None

#: Name of the partial unique index, stated here and in `metadata.RECORDS`.
SOURCE_SNAPSHOT_INDEX: str = "uq_records_source_single_version"

#: Stored record type the index constrains: the D-04 identifier prefix of a captured source
#: snapshot. It is a value rather than a new column, so the rule needs no schema of its own.
SOURCE_RECORD_TYPE: Final[str] = "source"

#: Columns this revision appends to `operation_runs`, in the order the upgrade adds them and the
#: downgrade removes them.
OUTPUT_SCHEMA_COLUMNS: Final[tuple[str, ...]] = ("output_schema_name", "output_schema_version")


def upgrade() -> None:
    """Create the I1 tables and indexes and add the nullable output-schema columns."""
    # 1. The single-version rule for captured sources. Created before the new tables because it
    #    constrains a table `0001` already created and would otherwise be the only pending object.
    op.create_index(
        SOURCE_SNAPSHOT_INDEX,
        "records",
        ["record_id"],
        unique=True,
        sqlite_where=sa.text(f"record_type = '{SOURCE_RECORD_TYPE}'"),
    )

    # 2. The reviewed shared catalog. Entries are created before aliases because the alias table's
    #    composite foreign key points at it, and foreign keys are enforced on this connection.
    op.create_table(
        "canonical_entries",
        sa.Column("canonical_id", sa.Text(), nullable=False),
        # Reviewed catalog version; part of the key, so a re-seed appends instead of overwriting.
        sa.Column("catalog_version", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("definition", sa.Text(), nullable=False),
        # Review state of this catalog version's row; the vocabulary belongs to the catalog
        # contract, so no CHECK invents one here (it would also need a rebuild to change).
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("provenance", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        # NULL while the row is still an unreviewed candidate.
        sa.Column("reviewed_at", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("canonical_id", "catalog_version"),
        sa.CheckConstraint("catalog_version > 0", name="catalog_version_positive"),
    )
    op.create_index(
        "ix_canonical_entries_catalog_version_kind",
        "canonical_entries",
        ["catalog_version", "kind"],
    )

    op.create_table(
        "canonical_aliases",
        # Stored already normalised (NFKC, ASCII lowercase, collapsed whitespace) by the seed
        # loader; the normalisation rule lives with the contract, not in a byte comparison here.
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("canonical_id", sa.Text(), nullable=False),
        sa.Column("catalog_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        # `canonical_id` is part of the key on purpose: one normalised string may hold several
        # candidates, which is what lets the resolver report ambiguity instead of merging meanings.
        sa.PrimaryKeyConstraint("alias", "canonical_id", "catalog_version"),
        sa.CheckConstraint("catalog_version > 0", name="catalog_version_positive"),
        # An alias may only name an entry of its own catalog version, and deleting a reviewed
        # entry removes its aliases with it.
        sa.ForeignKeyConstraint(
            ["canonical_id", "catalog_version"],
            [
                "canonical_entries.canonical_id",
                "canonical_entries.catalog_version",
            ],
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_canonical_aliases_canonical_id_catalog_version",
        "canonical_aliases",
        ["canonical_id", "catalog_version"],
    )

    # 3. Output-schema provenance. `ADD COLUMN` is the one in-place schema change SQLite offers:
    #    existing rows keep every value and report NULL for the two new columns, which is exactly
    #    what "a legacy run stays readable" means.
    op.add_column("operation_runs", sa.Column("output_schema_name", sa.Text(), nullable=True))
    op.add_column("operation_runs", sa.Column("output_schema_version", sa.Integer(), nullable=True))

    # 4. Resumable run state, scoped like the run it belongs to.
    op.create_table(
        "operation_run_checkpoints",
        sa.Column("run_id", sa.Text(), nullable=False),
        # One-based step order inside one run, so "the last valid checkpoint" is unambiguous.
        sa.Column("checkpoint_seq", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=True),
        # Operation step the checkpoint captured; without it a resumed attempt cannot know what the
        # stored payload already covers.
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("run_id", "checkpoint_seq"),
        # Deleting the run (or its journey) removes its checkpoints: derived state never outlives
        # the operation state it describes.
        sa.ForeignKeyConstraint(["run_id"], ["operation_runs.run_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint("checkpoint_seq > 0", name="checkpoint_seq_positive"),
    )
    op.create_index(
        "ix_operation_run_checkpoints_owner_id_journey_id_run_id",
        "operation_run_checkpoints",
        ["owner_id", "journey_id", "run_id"],
    )


def downgrade() -> None:
    """Drop every object this revision created and remove the two added columns."""
    # Reverse dependency order, and the columns last among the run-related objects: the checkpoint
    # table references `operation_runs`, so it goes before the table it points at keeps its shape.
    op.drop_index(
        "ix_operation_run_checkpoints_owner_id_journey_id_run_id",
        table_name="operation_run_checkpoints",
    )
    op.drop_table("operation_run_checkpoints")
    # `DROP COLUMN` is native SQLite since 3.35 and leaves the table's other columns, keys and check
    # constraints untouched, so a downgraded database really is the `0003` schema again.
    op.drop_column("operation_runs", "output_schema_version")
    op.drop_column("operation_runs", "output_schema_name")
    op.drop_index(
        "ix_canonical_aliases_canonical_id_catalog_version", table_name="canonical_aliases"
    )
    op.drop_table("canonical_aliases")
    op.drop_index("ix_canonical_entries_catalog_version_kind", table_name="canonical_entries")
    op.drop_table("canonical_entries")
    op.drop_index(SOURCE_SNAPSHOT_INDEX, table_name="records")
