"""Add local accounts and server-side sessions for the H1 principal.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-06

This revision is additive only: it creates two tables and one index and changes nothing ``0001``
created. Every existing row keeps its identifier, so a database migrated from ``0001`` and one
migrated from empty reach the same schema.

``accounts`` hangs off ``owners`` instead of replacing it. The owner identifier stays the single
principal key every scoped table already carries, so a journey, record, event or run written before
authentication existed keeps the same owner, and the credential is the thing that is added.

``sessions`` references ``accounts`` rather than ``owners``: a session may only be opened for an
account, and deleting the account (or the owner it belongs to) removes its sessions instead of
leaving a live cookie pointing at a principal that no longer exists.

Both cascades are declared here rather than defaulted: SQLite enforces a foreign key only when the
connection asks it to (the engine's pragma listener does), and an ``ON DELETE CASCADE`` that the
migration omitted cannot be added by application code afterwards.

Constraint names follow the metadata's naming convention — ``pk_``, ``fk_``, ``uq_``, ``ck_``,
``ix_`` — because SQLite cannot ``ALTER``, so a later revision rebuilds a table in batch mode and an
unnamed constraint could not be dropped or preserved. A check constraint passes only its intent
and the convention prepends ``ck_<table>_``, exactly as ``0001`` does for ``version_positive``; the
index name is written out in full because ``create_index`` requires one.

Timestamps stay TEXT holding ISO-8601 UTC strings supplied by the caller's clock, as in ``0001``.
No SQLite default is used: a session's expiry must come from the authentication service, never from
the moment a row happened to be inserted.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic. Keep them literal: a revision is a historical record and
# must not change meaning when the metadata it was generated from moves on.
revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Create the account and session tables and the session-expiry index."""
    op.create_table(
        "accounts",
        sa.Column("owner_id", sa.Text(), nullable=False),
        # Trimmed and lowercase by the authentication service; the unique constraint is what makes
        # one account per address a database rule rather than an application check.
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("owner_id"),
        # The owner anchor survives every other migration; a credential without its principal could
        # authenticate an owner nothing else can see, so it goes with the owner.
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"], ondelete="CASCADE"),
        sa.UniqueConstraint("email"),
    )

    op.create_table(
        "sessions",
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("owner_id", sa.Text(), nullable=False),
        # Lowercase hex SHA-256 of the opaque cookie token; the token itself is never stored.
        sa.Column("token_hash", sa.Text(), nullable=False),
        # Stored in the clear on purpose: the owner of the session receives it in the session view
        # and must be able to compare it with the header it sends back.
        sa.Column("csrf_token", sa.Text(), nullable=False),
        sa.Column("issued_at", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("session_id"),
        sa.ForeignKeyConstraint(["owner_id"], ["accounts.owner_id"], ondelete="CASCADE"),
        sa.UniqueConstraint("token_hash"),
        sa.CheckConstraint("expires_at > issued_at", name="expires_at_after_issued_at"),
    )
    # Serves the expiry sweep: an expired session is deleted on lookup and by cleanup, both of which
    # filter on this column alone.
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"])


def downgrade() -> None:
    """Drop the two tables in reverse dependency order, leaving the ``0001`` schema intact."""
    # `sessions` references `accounts`, so the child is dropped first while foreign keys are on.
    op.drop_table("sessions")
    op.drop_table("accounts")
