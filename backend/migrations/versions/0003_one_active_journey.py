"""Enforce one active journey per account.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-06

This revision is additive only: it creates one index on ``journeys`` and changes no table ``0001``
or ``0002`` created. A database migrated from ``0002`` and one migrated from empty reach the same
schema, and every existing row keeps its identifier.

PRD US-01 says a learner "can create one active journey"; H2 turns that into a database rule. The
index is *partial* — ``WHERE status = 'active'`` — because the journey lifecycle keeps history: an
archived or pending journey of the same owner must stay storable, and only the row a learner is
actively working on is unique. Wide indexes on ``(owner_id)`` alone would also have to be dropped
and recreated every time a journey changes status, which is exactly what a partial index avoids.

The index is the race backstop, not the rule's only enforcement. The application checks for an
existing active journey inside the same ``BEGIN IMMEDIATE`` transaction that writes the new one, so
the loser of two concurrent creates receives the documented ``POLICY_REJECTED`` rejection; if that
check were ever bypassed, this index refuses the second row instead of silently allowing two.

The name is written out in full rather than derived from the metadata convention. An unnamed
``Index`` takes the ``ix_`` prefix, and the constraint is a uniqueness rule; the explicit
``uq_journeys_one_active`` name is the one ``metadata.py`` declares, which is what keeps
``alembic check`` clean and lets a later batch rebuild name the index it drops.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic. Keep them literal: a revision is a historical record and
# must not change meaning when the metadata it was generated from moves on.
revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | None = None
depends_on: str | None = None

#: Name of the partial unique index, stated here and in `metadata.JOURNEYS`.
ONE_ACTIVE_JOURNEY_INDEX: str = "uq_journeys_one_active"

#: Stored status literal the index constrains. H2 writes journeys with this status; archive and
#: reactivation are later work, which is why the predicate is a value rather than a new column.
ACTIVE_JOURNEY_STATUS: str = "active"


def upgrade() -> None:
    """Create the partial unique index on the owner of an active journey."""
    # `sqlite_where` is the dialect-specific `WHERE` clause SQLAlchemy renders into the DDL. It is
    # passed to `Index` through Alembic's keyword arguments so the created index is byte-for-byte
    # the one `metadata.py` declares.
    op.create_index(
        ONE_ACTIVE_JOURNEY_INDEX,
        "journeys",
        ["owner_id"],
        unique=True,
        sqlite_where=sa.text(f"status = '{ACTIVE_JOURNEY_STATUS}'"),
    )


def downgrade() -> None:
    """Drop the index and leave the ``0002`` schema and every journey row intact."""
    # Only the index goes: the rows it constrained are authoritative journey records and their
    # projection, so a downgrade must not delete a learner's journey to restore the older schema.
    op.drop_index(ONE_ACTIVE_JOURNEY_INDEX, table_name="journeys")
