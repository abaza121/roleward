"""Add the durable analysis work registry: one journey-scoped row per async unit of work.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-11

This revision is additive and forward-only. It creates one table, ``analysis_work_items``, and its
four documented indexes. No ``0001``–``0006`` revision file moves, no existing column is renamed,
dropped or backfilled, and no authoritative row is rewritten: a database that reaches this revision
keeps every value it already stored.

What the row is, and what it deliberately is not
------------------------------------------------
One row says which asynchronous unit of work belongs to one owner and journey, which child stage it
is, and which earlier attempt it continues. ``kind`` is the operation family (``job`` or
``review``);
``stage`` is the child step inside a parent (``job``, ``candidate``, ``gaps``) and stays NULL on the
parent itself; ``parent_work_item_id`` joins a child to its parent and ``retry_of_work_item_id``
points a retry at the attempt it continues. The two self-references are foreign keys, so neither can
name a row that does not exist: a parent deletion removes its children (``ON DELETE CASCADE``) while
deleting an attempt leaves its retries in place with the link cleared
(``ON DELETE SET NULL``), because a retry that outlived its predecessor is still work the learner is
owed an answer for.

No column holds request text, source text, prompt text, model output, a URL, a token or a provider
echo. The registry is a membership and progress record: the immutable pins, usage and provenance of
the attempt behind a row live in ``operation_runs`` (revision ``0004``), which ``run_id`` names.
That
is why a status read built from this table is safe to persist, log and return without a redaction
pass, and why the migration tests assert the column set instead of trusting the docstring.

``state`` and ``phase`` are two different questions. ``state`` is the closed outcome vocabulary
(``queued``, ``running``, ``complete``, ``partial``, ``needs_input``, ``failed``, ``interrupted``,
``pending``, ``skipped``); ``phase`` is the closed execution-marker vocabulary
(``queued``, ``loading_inputs``, ``requesting_model``, ``validating``, ``committing``, ``ready``),
NULL for a row that has published no marker. Both are CHECK-constrained, because a state or phase a
reader does not know would make a resume decision a guess.

Lease and retry fencing
-----------------------
``lease_token`` and ``lease_expires_at`` are nullable so a queued row holds no claim, and
``dispatch_started_at`` records when a provider call was durably marked. ``attempt_generation`` is
NOT NULL with a server default of ``0``, matching ``operation_runs.attempt_count``: a row written by
an earlier claim reads back as "no attempt taken" without a rewrite, and the increase is what fences
a stale claimant's write. ``revision`` is the row's optimistic version, NOT NULL with a server
default of ``1`` because a freshly appended row is always version one.

``reservation_id`` and ``reserved_cost_micros`` are the open spend hold a dispatch admission
records; the cost stays in integer micro-USD and NULL means "no hold", never zero.
``compatibility_digest`` is
the content-free digest that lets a later start join compatible in-flight work, and ``error_code``
carries only a closed ``ErrorCode`` value — never a message, a cause or a provider echo.

Every row is journey-scoped: both ``owner_id`` and ``journey_id`` are NOT NULL foreign keys that
cascade, so deleting a journey or an account removes the work recorded against it. ``run_id``
cascades too, because a work item whose attempt row is gone could not be resumed or reported.

Why these four indexes
----------------------
* ``(owner_id, journey_id, kind, created_at)`` serves the latest-by-kind recovery read a reload or a
  status poll performs inside one authorised scope.
* ``(state, lease_expires_at)`` is the queue-recovery read: the rows still open whose lease has
  lapsed. It is the same shape as ``ix_operation_runs_status_lease_expires_at``, for the same
  reason.
* ``(parent_work_item_id, stage)`` serves the child join: every child of one parent in stage order.
* ``(compatibility_digest)`` serves the reuse lookup that asks whether compatible work is already
  in flight. It is not unique: two live parents may legitimately share a digest, and the admission
  path decides which one is reusable.

Downgrade drops exactly the four indexes in reverse order and then the table, so a downgraded
database really is the ``0006`` schema again.
"""

from __future__ import annotations

from typing import Final

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic. Keep them literal: a revision is a historical record and
# must not change meaning when the metadata it was generated from moves on.
revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None

#: The closed `analysis_work_items.kind` vocabulary: the two analysis families the registry joins.
#:
#: Spelled as a literal SQL list rather than imported from the store, because a revision is a
#: historical record and must keep its own meaning after the store's vocabulary moves on.
WORK_ITEM_KINDS: Final[tuple[str, ...]] = ("job", "review")

#: The closed `stage` vocabulary: the child steps inside one asynchronous parent.
WORK_ITEM_STAGES: Final[tuple[str, ...]] = ("job", "candidate", "gaps")

#: The closed `state` vocabulary: what a reader, a retry and a status route may report.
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

#: The closed `phase` vocabulary: the execution marker a dispatch publishes as it advances.
WORK_ITEM_PHASES: Final[tuple[str, ...]] = (
    "queued",
    "loading_inputs",
    "requesting_model",
    "validating",
    "committing",
    "ready",
)

#: The four indexes, in creation order; the downgrade removes them in reverse.
WORK_ITEM_INDEXES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (
        "ix_analysis_work_items_owner_id_journey_id_kind_created_at",
        ("owner_id", "journey_id", "kind", "created_at"),
    ),
    ("ix_analysis_work_items_state_lease_expires_at", ("state", "lease_expires_at")),
    ("ix_analysis_work_items_parent_work_item_id_stage", ("parent_work_item_id", "stage")),
    ("ix_analysis_work_items_compatibility_digest", ("compatibility_digest",)),
)


def _sql_list(values: tuple[str, ...]) -> str:
    """Render a closed vocabulary as the quoted SQL list a `CHECK` states.

    Args:
        values: Closed vocabulary of this revision, for example `WORK_ITEM_STATES`.

    Returns:
        The values as quoted literals joined by commas. They are module constants rather than
        caller data, so nothing here is interpolated from outside this file and the rendered
        statement is fixed for this revision.
    """
    return ", ".join(f"'{value}'" for value in values)


def _create_analysis_work_items() -> None:
    """Create the journey-scoped work registry with its keys, checks and indexes.

    Returns:
        None. The table and its four documented indexes are created; no row is written.

    Notes:
        The column list is the settled shape of the card: identifiers, closed vocabularies, lease
        and retry fencing, the spend hold and two timestamps. No column is a content column, which
        is what keeps a status read free of request, source, prompt and provider text.
    """
    op.create_table(
        "analysis_work_items",
        # Application-issued `work:<uuid7>` identity; never a client value, so a client cannot name
        # the row a second request would collide with.
        sa.Column("work_item_id", sa.Text(), nullable=False),
        # Both scope columns are NOT NULL: every row is journey-scoped, so deleting a journey or an
        # account removes the work recorded against it (plan §6.5; ADR-011 D-18).
        sa.Column("owner_id", sa.Text(), nullable=False),
        sa.Column("journey_id", sa.Text(), nullable=False),
        # Operation family of this row: `job` or `review`.
        sa.Column("kind", sa.Text(), nullable=False),
        # Child step inside a parent (`job`, `candidate`, `gaps`), or NULL on the parent itself.
        sa.Column("stage", sa.Text(), nullable=True),
        # The parent this row is a step of, or NULL on a parent or a standalone run.
        sa.Column("parent_work_item_id", sa.Text(), nullable=True),
        # The attempt this row continues, or NULL for a first attempt.
        sa.Column("retry_of_work_item_id", sa.Text(), nullable=True),
        # The immutable pins, usage and provenance row this work commits through, or NULL while no
        # run has been reserved for it yet.
        sa.Column("run_id", sa.Text(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        # Execution marker, or NULL for a row that has published none.
        sa.Column("phase", sa.Text(), nullable=True),
        # Optimistic version of this row; a freshly appended row is always one.
        sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("1")),
        # The claim generation that fences a stale claimant's write, mirroring
        # `operation_runs.attempt_count`.
        sa.Column("attempt_generation", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("lease_token", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.Text(), nullable=True),
        sa.Column("dispatch_started_at", sa.Text(), nullable=True),
        # The open spend hold of an admitted dispatch; NULL is "no hold", never a zero cost.
        sa.Column("reservation_id", sa.Text(), nullable=True),
        sa.Column("reserved_cost_micros", sa.Integer(), nullable=True),
        # Content-free digest of the pins this work applies, so a later start can join compatible
        # work already in flight without re-deriving anything from request text.
        sa.Column("compatibility_digest", sa.Text(), nullable=True),
        # Closed `ErrorCode` value only: never a message, a cause or a provider response.
        sa.Column("error_code", sa.Text(), nullable=True),
        # Caller-supplied instants; no SQLite default, so no projection ever reads wall-clock time.
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("work_item_id"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        # A child never outlives its parent, and a retry outlives the attempt it continues: the link
        # is cleared rather than the retry being deleted with it.
        sa.ForeignKeyConstraint(
            ["parent_work_item_id"],
            ["analysis_work_items.work_item_id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["retry_of_work_item_id"],
            ["analysis_work_items.work_item_id"],
            ondelete="SET NULL",
        ),
        # The attempt itself cascades: a work item whose run row is gone could be neither resumed
        # nor reported.
        sa.ForeignKeyConstraint(["run_id"], ["operation_runs.run_id"], ondelete="CASCADE"),
        sa.CheckConstraint(f"kind IN ({_sql_list(WORK_ITEM_KINDS)})", name="kind_known"),
        sa.CheckConstraint(
            f"stage IS NULL OR stage IN ({_sql_list(WORK_ITEM_STAGES)})",
            name="stage_known",
        ),
        sa.CheckConstraint(f"state IN ({_sql_list(WORK_ITEM_STATES)})", name="state_known"),
        sa.CheckConstraint(
            f"phase IS NULL OR phase IN ({_sql_list(WORK_ITEM_PHASES)})",
            name="phase_known",
        ),
        sa.CheckConstraint("revision > 0", name="revision_positive"),
        sa.CheckConstraint("attempt_generation >= 0", name="attempt_generation_non_negative"),
        sa.CheckConstraint(
            "reserved_cost_micros IS NULL OR reserved_cost_micros >= 0",
            name="reserved_cost_non_negative",
        ),
    )
    for name, columns in WORK_ITEM_INDEXES:
        op.create_index(name, "analysis_work_items", list(columns))


def upgrade() -> None:
    """Create the analysis work registry and its four indexes."""
    _create_analysis_work_items()


def downgrade() -> None:
    """Remove the analysis work registry, dropping its indexes before the table."""
    # Reverse of `upgrade`: the indexes are dropped explicitly rather than left to the table drop,
    # so a downgraded database has exactly the objects `0006` created.
    for name, _ in reversed(WORK_ITEM_INDEXES):
        op.drop_index(name, table_name="analysis_work_items")
    op.drop_table("analysis_work_items")
