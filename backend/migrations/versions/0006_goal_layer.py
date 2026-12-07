"""Add the I5 goal layer: versioned goals, owner-scoped skill profiles and their pointers.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-06

This revision is additive and forward-only. It creates two versioned tables, appends two nullable
pointers to ``journeys`` and four defaulted count columns to ``deletion_receipts``, and states the
closed ``projections.kind`` vocabulary the derived path, progress and gap rows are written under. No
``0001``–``0005`` revision file moves, no column is renamed or dropped, and no authoritative row is
rewritten.

The two tables, and why each key is what it is:

``goals``
    The journey's goal, keyed by ``(journey_id, version)``. A goal is journey data — ADR-014 §1
    makes the journey, not the owner, the thing a goal aims at, and ``Scope`` supplies it at
    runtime — so the journey is the leading key column and the row disappears with its journey
    (plan §6.5; ADR-011 D-18). ``owner_id`` is stored beside it so a scoped query filters the owner
    without joining ``journeys``; it is a foreign key, never a payload value. The payload is the
    validated ``Goal`` document as embedded JSON because a goal version is always read whole and no
    query filters inside it (plan §7.2).

``skill_profiles``
    The learner's self-reported profile, keyed by ``(owner_id, version)`` and never by a journey.
    ADR-014 §3 and ADR-015 §3 make the profile the one durable onboarding record that outlives a
    single goal, so account deletion reaches it while journey deletion deliberately does not; a
    journey column here would delete the learner's answers with the goal they abandoned. The payload
    is the validated ``SkillProfileVersion`` document as embedded JSON, read whole for the same
    reason.

Both tables carry a ``version > 0`` check, and the version is part of the primary key: a new version
is an inserted row and a stored version is never edited, which is the "immutable version" rule the
contracts already state (ADR-004; plan §7.1). A replay that re-asserts a version it already stored
returns that row rather than writing a second one; that is the adapter's contract, not a constraint
this revision can express.

The additive changes:

``journeys.goal_version``/``journeys.skill_profile_version``
    The pointer to the current version of each versioned document, so a scoped read resolves "the
    current goal" without a second table and the pinned versions a path or gap names stay
    comparable with what is current. Both are nullable because a journey starts before either
    document exists, and every row written before this revision keeps NULL with no backfill.

``deletion_receipts.goal_count``/``skill_profile_count``/``path_count``/``progress_count``
    The journey or account deletion receipt already counts rows per store family in ``counts``;
    these four INTEGER columns are the additive count columns the I5 families record through, NOT
    NULL with a server default of ``0`` so a receipt written before this revision reads back as
    "none of that family was considered" without a rewrite. No payload column is added: a receipt
    counts and never carries content (ADR-011 D-18).

``projections.kind``
    The projection table is reused, not duplicated (plan §7.2): ``skill_path``, ``path_progress``
    and ``goal_gap`` are three more values of the same ``kind`` column the four I2–I4 families use.
    The closed vocabulary is now stated once as ``ck_projections_kind_known``; until this revision
    the column documented its families in a comment and the engine held one constant per family, so
    an invented kind was storable. SQLite can only add a table-level CHECK by recreating the table,
    and ``projections`` is derived state whose rows are rebuildable by construction, so the rebuild
    copies every row and adds the rule without touching an authoritative table. The four existing
    values remain valid, so no stored row can fail the new check. The rebuild is written out as
    fixed DDL rather than left to batch reflection, so the recreated table does not depend on the
    shape it happened to have when the rebuild ran.

No index is added. The two documented current-version reads —
``SELECT … WHERE journey_id = ? ORDER BY version DESC LIMIT 1`` and the owner-scoped profile
equivalent — are served by the primary key itself: the leading key column is the scope and the
trailing column is the version, so SQLite seeks the scope and walks the key backwards for one row.
``EXPLAIN QUERY PLAN`` on both statements reports a ``SEARCH`` on the primary key's own index
(``sqlite_autoindex_goals_1`` and ``sqlite_autoindex_skill_profiles_1``, both ``journey_id=?`` /
``owner_id=?``), so a second index would be a duplicate of a key that already exists.

Downgrade reverses exactly these steps: it removes the check, drops the four receipt columns and the
two journey pointers, then drops the two tables in reverse dependency order. ``DROP COLUMN`` is
native SQLite since 3.35 and leaves every other column, key and row of those tables untouched, so a
downgraded database really is the ``0005`` schema again.
"""

from __future__ import annotations

from typing import Final

import sqlalchemy as sa
from alembic import op

# Revision identifiers, used by Alembic. Keep them literal: a revision is a historical record and
# must not change meaning when the metadata it was generated from moves on.
revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | None = None
depends_on: str | None = None

#: The closed `projections.kind` vocabulary after this revision: the four I2–I4 families plus the
#: three I5 derived rows. It is spelled as a literal SQL list rather than imported, because a
#: revision is a historical record and must keep its own meaning after the metadata moves on.
PROJECTION_KINDS: Final[tuple[str, ...]] = (
    "skill_state",
    "readiness",
    "next_action",
    "export",
    "skill_path",
    "path_progress",
    "goal_gap",
)

#: Columns this revision appends to `journeys`, in the order the downgrade removes them.
JOURNEY_COLUMNS: Final[tuple[str, ...]] = ("goal_version", "skill_profile_version")

#: Columns this revision appends to `deletion_receipts`, in the order the downgrade removes them.
RECEIPT_COLUMNS: Final[tuple[str, ...]] = (
    "goal_count",
    "skill_profile_count",
    "path_count",
    "progress_count",
)


def _projection_kind_predicate() -> str:
    """Render the closed `projections.kind` predicate the check constraint states.

    Returns:
        A SQL `IN (...)` predicate listing `PROJECTION_KINDS` as quoted literals. The values are
        module constants rather than caller data, so nothing here is interpolated from outside this
        file and the rendered statement is fixed for this revision.
    """
    rendered = ", ".join(f"'{kind}'" for kind in PROJECTION_KINDS)
    return f"kind IN ({rendered})"


def _create_goals() -> None:
    """Create the journey-scoped, versioned goal keyed by `(journey_id, version)`.

    Returns:
        None. The table, its keys and its version check are created; no row is written.
    """
    op.create_table(
        "goals",
        # The journey is the scope of a goal (ADR-014 §1), so it leads the key and the row is
        # removed with its journey.
        sa.Column("journey_id", sa.Text(), nullable=False),
        # Monotonic version of this goal for this journey: a changed goal is a new version, never an
        # edit of the one a path or gap was derived from (plan §7.1).
        sa.Column("version", sa.Integer(), nullable=False),
        # The owner is copied onto the row so a scoped query filters it without joining `journeys`.
        # It is the scope the runtime authorised, never a payload value (plan §5).
        sa.Column("owner_id", sa.Text(), nullable=False),
        # The validated `Goal` document as embedded JSON: read whole, never queried through.
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("journey_id", "version"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        # Journey-owned content never outlives the journey it belongs to (plan §6.5; ADR-011).
        sa.ForeignKeyConstraint(["journey_id"], ["journeys.journey_id"], ondelete="CASCADE"),
        sa.CheckConstraint("version > 0", name="version_positive"),
    )


def _create_skill_profiles() -> None:
    """Create the owner-scoped, versioned skill profile keyed by `(owner_id, version)`.

    Returns:
        None. The table, its keys and its version check are created; no row is written.
    """
    op.create_table(
        "skill_profiles",
        # The owner is the scope of a profile: it outlives any single journey (ADR-015 §3), so this
        # table carries no journey column and a journey deletion never removes it.
        sa.Column("owner_id", sa.Text(), nullable=False),
        # Monotonic version of this profile for this owner, assigned by the commit that stored it.
        sa.Column("version", sa.Integer(), nullable=False),
        # The validated `SkillProfileVersion` document as embedded JSON: read whole, never queried
        # through, so it is embedded rather than normalised into a second table (plan §7.2).
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.PrimaryKeyConstraint("owner_id", "version"),
        sa.ForeignKeyConstraint(["owner_id"], ["owners.owner_id"]),
        sa.CheckConstraint("version > 0", name="version_positive"),
    )


def _add_journey_goal_pointers() -> None:
    """Append the journey's current goal and skill-profile pointers.

    Returns:
        None. Two nullable columns are added; existing rows keep NULL and need no backfill.
    """
    # Both pointers are nullable because a journey is created before a goal or a profile exists, and
    # `ADD COLUMN` leaves every earlier row readable with those facts genuinely absent.
    op.add_column("journeys", sa.Column("goal_version", sa.Integer(), nullable=True))
    op.add_column("journeys", sa.Column("skill_profile_version", sa.Integer(), nullable=True))


def _add_receipt_counts() -> None:
    """Append the four I5 count columns to the deletion receipt.

    Returns:
        None. Four NOT NULL columns with a `0` server default are added; no row is rewritten.
    """
    # NOT NULL with a server default is the one shape SQLite accepts for an added column that may
    # not be NULL: an earlier receipt reports zero for a family it never considered, which is the
    # truthful reading of a deletion that ran before those families existed.
    for column in RECEIPT_COLUMNS:
        op.add_column(
            "deletion_receipts",
            sa.Column(column, sa.Integer(), nullable=False, server_default=sa.text("0")),
        )


def _projections_ddl(*, with_kind_vocabulary: bool) -> str:
    """Render the `projections` table definition, with or without the closed `kind` check.

    Args:
        with_kind_vocabulary: True for the `0006` shape, False for the `0005` shape.

    Returns:
        The complete `CREATE TABLE` statement. The column definitions, primary key and foreign keys
        are written out exactly as `0005_i2_i4_derived` created them, so a rebuild changes the one
        check constraint and nothing else; the kind check is appended when it is asked for.

    Notes:
        The statement is a literal rather than `sa.Table` reflected from the database, because a
        reflected definition follows whatever shape the table currently has and the rebuild would
        then depend on the order it ran in. A fixed literal is what makes `0006` → `0005` → `0006`
        reproduce one schema byte for byte.
    """
    constraints = [
        'CONSTRAINT pk_projections PRIMARY KEY (owner_id, journey_id, kind, "key")',
        "CONSTRAINT fk_projections_owner_id_owners FOREIGN KEY(owner_id) "
        "REFERENCES owners (owner_id)",
        "CONSTRAINT fk_projections_journey_id_journeys FOREIGN KEY(journey_id) "
        "REFERENCES journeys (journey_id) ON DELETE CASCADE",
        "CONSTRAINT ck_projections_watermark_non_negative CHECK (watermark >= 0)",
    ]
    if with_kind_vocabulary:
        constraints.append(
            f"CONSTRAINT ck_projections_kind_known CHECK ({_projection_kind_predicate()})"
        )
    rendered = ",\n\t".join(constraints)
    return (
        "CREATE TABLE projections_0006 (\n\t"
        "owner_id TEXT NOT NULL,\n\t"
        "journey_id TEXT NOT NULL,\n\t"
        "kind TEXT NOT NULL,\n\t"
        '"key" TEXT NOT NULL,\n\t'
        "watermark INTEGER NOT NULL,\n\t"
        "payload JSON NOT NULL,\n\t"
        "content_hash TEXT NOT NULL,\n\t"
        "updated_at TEXT NOT NULL,\n\t"
        f"{rendered}\n"
        ")"
    )


def _replace_projections(*, with_kind_vocabulary: bool) -> None:
    """Rebuild `projections` as a whole table and copy every stored row onto it.

    Args:
        with_kind_vocabulary: True to add the closed `kind` check, False to leave it out.

    Returns:
        None. The table is recreated under a temporary name, filled from the old table, and the old
        table is dropped before the temporary one takes its name.

    Notes:
        SQLite cannot add or drop a table-level CHECK in place, so the table must be recreated.
        `projections` is derived, rebuildable state, which is what makes that affordable: the rows
        are copied rather than recomputed, and no authoritative table is rebuilt by this revision.
        The copy is the statement that would fail if a stored `kind` were outside the closed set, so
        such a row surfaces as a refused rebuild rather than as a silently dropped projection.
    """
    # 1. Build the new shape beside the old one, so the old table stays readable while it is copied.
    op.execute(_projections_ddl(with_kind_vocabulary=with_kind_vocabulary))
    # 2. Copy every row: the projection rows of every owner and journey, with their keys intact.
    op.execute(
        "INSERT INTO projections_0006 "
        "(owner_id, journey_id, kind, key, watermark, payload, content_hash, updated_at) "
        "SELECT owner_id, journey_id, kind, key, watermark, payload, content_hash, updated_at "
        "FROM projections"
    )
    # 3. Replace the old table, then give the rebuilt one the name the rest of the schema uses.
    op.execute("DROP TABLE projections")
    op.execute("ALTER TABLE projections_0006 RENAME TO projections")


def _constrain_projection_kinds() -> None:
    """State the closed `projections.kind` vocabulary as one named check constraint.

    Returns:
        None. The table is rebuilt with the constraint and every stored row copied onto it.
    """
    _replace_projections(with_kind_vocabulary=True)


def _remove_projection_kind_constraint() -> None:
    """Rebuild `projections` without the closed `kind` check, copying every stored row.

    Returns:
        None. The table is exactly the shape `0005_i2_i4_derived` created, rows preserved.
    """
    _replace_projections(with_kind_vocabulary=False)


def upgrade() -> None:
    """Create the I5 goal layer and append its pointers, counts and projection vocabulary."""
    # 1. The two versioned documents first: `goals` references `journeys` and `skill_profiles`
    #    references `owners`, both of which every earlier revision already created.
    _create_goals()
    _create_skill_profiles()

    # 2. The pointers and counts, so a failure in the derived-table rebuild below leaves the two
    #    new tables and the additive columns in place rather than half of each.
    _add_journey_goal_pointers()
    _add_receipt_counts()

    # 3. The closed projection vocabulary last: it recreates one derived table, so everything this
    #    revision creates is committed before that copy runs.
    _constrain_projection_kinds()


def downgrade() -> None:
    """Remove the projection vocabulary, the appended columns and the two new tables."""
    # Reverse of `upgrade`. The vocabulary goes first because removing it rebuilds the table, and
    # the appended columns of the other two tables are still untouched at that point.
    _remove_projection_kind_constraint()

    # `DROP COLUMN` leaves the rest of each table — keys, checks and rows — untouched, and a
    # downgraded database therefore really is the `0005` schema again.
    for column in reversed(RECEIPT_COLUMNS):
        op.drop_column("deletion_receipts", column)
    for column in reversed(JOURNEY_COLUMNS):
        op.drop_column("journeys", column)

    # The two tables last, in reverse dependency order: nothing references either of them.
    op.drop_table("skill_profiles")
    op.drop_table("goals")
