"""Create the I0 persistence baseline: owners, journeys, records, events and run state.

Revision ID: 0001
Revises: none
Create Date: 2026-12-04

This is the only revision at I0 and the schema ``alembic check`` compares against
``roleward.adapters.persistence.sqlite.metadata``. Constraint names are deliberately left to the
naming convention attached to the metadata (``pk_``, ``fk_``, ``uq_``, ``ck_``, ``ix_``): the CHECK
constraints pass just their intent (``version_positive``) because the convention prepends
``ck_<table>_``, while index names are written in full because ``create_index`` requires a name.
Named constraints are what lets a later revision rebuild a table in batch mode.

Tables are created in dependency order and dropped in reverse. Foreign keys are enabled on the
connection by the engine's pragma listener, so ``DROP TABLE`` on a parent would fail while a child
still references it; ``downgrade`` therefore drops the referencing tables first.

``alembic_version`` is not created here: Alembic owns that table and creates it before this revision
runs. ``0001`` is written as plain ``create_table`` calls rather than ``batch_alter_table`` because
there is no existing table to rebuild on an empty database; the batch behaviour that matters is
``render_as_batch=True`` in ``env.py``, which every future ``ALTER`` uses.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic. Keep them literal: a revision is a historical record and
# must not change meaning when the metadata it was generated from moves on.
revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create every table and index of the I0 schema baseline."""
    op.create_table(
        "owners",
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("owner_id"),
    )

    op.create_table(
        "journeys",
        sa.Column("journey_id", sa.Text(), nullable=False),
        # No ON DELETE CASCADE from owners: deletion order is owned by the S6-03 workflow, so an
        # owner with journeys cannot be removed by accident.
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("target_date", sa.Text(), nullable=True),
        sa.Column("hours_per_week", sa.Integer(), nullable=False),
        sa.Column("capacity_minutes", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("journey_id"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.CheckConstraint("hours_per_week > 0", name="hours_per_week_positive"),
        sa.CheckConstraint("version > 0", name="version_positive"),
    )
    op.create_index("ix_journeys_owner_id_status", "journeys", ["owner_id", "status"])

    op.create_table(
        "records",
        sa.Column("record_id", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("record_type", sa.Text(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("superseded_by", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("record_id", "version"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        # Journey deletion removes the journey's records; owner-scoped rows keep journey_id NULL.
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint("version > 0", name="version_positive"),
        sa.CheckConstraint("schema_version > 0", name="schema_version_positive"),
        sa.CheckConstraint(
            "superseded_by IS NULL OR superseded_by > version",
            name="superseded_by_after_version",
        ),
    )
    op.create_index(
        "ix_records_owner_id_journey_id_record_type",
        "records",
        ["owner_id", "journey_id", "record_type"],
    )

    op.create_table(
        "events",
        sa.Column("event_seq", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=True),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("aggregate_type", sa.Text(), nullable=False),
        sa.Column("aggregate_id", sa.Text(), nullable=False),
        sa.Column("aggregate_version", sa.Integer(), nullable=True),
        # Correlation with an operation run, not a foreign key: the journal is append-only and no
        # cascade may rewrite or null a correlation column.
        sa.Column("operation_run_id", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("occurred_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("event_seq"),
        sa.UniqueConstraint("event_id"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "aggregate_version IS NULL OR aggregate_version > 0",
            name="aggregate_version_positive",
        ),
        # AUTOINCREMENT keeps event_seq monotonic across deletes so a projection watermark can never
        # cover an event that later reused a freed rowid.
        sqlite_autoincrement=True,
    )
    op.create_index(
        "ix_events_owner_id_journey_id_event_seq",
        "events",
        ["owner_id", "journey_id", "event_seq"],
    )

    op.create_table(
        "operation_runs",
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("input_versions", sa.JSON(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("policy_version", sa.Text(), nullable=True),
        sa.Column("usage", sa.JSON(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("trace_ref", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("run_id"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "duration_ms IS NULL OR duration_ms >= 0", name="duration_ms_non_negative"
        ),
    )
    op.create_index("ix_operation_runs_owner_id_status", "operation_runs", ["owner_id", "status"])

    op.create_table(
        "idempotency_keys",
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("response_hash", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("owner_id", "operation", "key"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
    )


def downgrade() -> None:
    """Drop every table and index, returning the database to an empty schema."""
    # Reverse dependency order: a child table is dropped before the parent it references, because
    # foreign keys are enforced on this connection. Indexes are dropped with their table.
    op.drop_table("idempotency_keys")
    op.drop_table("operation_runs")
    op.drop_table("events")
    op.drop_table("records")
    op.drop_table("journeys")
    op.drop_table("owners")
