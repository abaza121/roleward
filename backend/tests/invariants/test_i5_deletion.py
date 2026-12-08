"""I5: account and journey deletion cover the owner profile, the goal and the derived path.

Each test pins one clause of the delivery card, and each name states the behaviour rather than the
function it calls.

* **The account covers both new families.** Account deletion removes every `goals` row of the
  owner's journeys and every `skill_profiles` row of the owner, in the one transaction that already
  removed the journeys, so no self-reported profile survives the deletion controls.
* **The receipt states the new families.** The four columns `0006_goal_layer` appended carry the
  measured counts, a family with no row states `0`, and the hash still describes the counts.
* **A journey takes its goal and leaves the profile.** Journey deletion removes the journey's goal
  and its derived path and progress projections; the owner-scoped profile has no journey column and
  is neither counted nor removed by it.
* **A neighbour journey is untouched.** The second journey's goal, projections and the owner's
  profile stay byte for byte when the first journey is deleted.
* **A foreign account is denied identically.** An owner whose profile is someone else's and an owner
  that does not exist raise the same argument-less failure, and no profile is removed either way.
* **A refusal writes nothing at all.** A stale account version raises `STALE_VERSION` and writes no
  receipt; an injected driver failure after the profile was removed rolls the whole transaction
  back.
* **A restart resurrects nothing.** A fresh engine over the same file observes no profile and no
  goal of the deleted account.
* **A receipt is evidence, not content.** It carries counts, an instant and a hash, and repeats no
  goal title, profile answer or path label.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys, the busy timeout and the cascades behave exactly as the demo
deployment does. No model is constructed and the session's network guard blocks any attempt to
reach one.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
import sqlalchemy as sa
from sqlalchemy import ColumnElement, Engine, Table, func, insert, select
from starlette.requests import Request

from roleward.adapters.persistence.deletion import (
    AccountDeletionFailure,
    SqliteJourneyDeletionStore,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    DELETION_RECEIPTS,
    GOALS,
    JOURNEYS,
    OWNERS,
    PROJECTIONS,
    SKILL_PROFILES,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.api.errors import failure_response
from roleward.engine.contracts.deletion import DeletionCount, DeletionReceipt, DeletionTarget
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, NotFoundFailure, canonical_json_bytes
from roleward.engine.runtime.deletion import (
    ACCOUNT_DELETION_TABLES,
    JOURNEY_DELETION_TABLES,
    AccountDeletionStore,
    JourneyDeletionStore,
    delete_account,
    delete_journey,
)
from roleward.engine.runtime.errors import RolewardError

#: The account under deletion, a second account that owns a profile of its own, a third account that
#: holds no credential at all and an owner identifier that never existed.
OWNER: Final[str] = "owner:i5-deletion"
OTHER_OWNER: Final[str] = "owner:i5-deletion-other"
STRANGER_OWNER: Final[str] = "owner:i5-deletion-stranger"
MISSING_OWNER: Final[str] = "owner:i5-deletion-missing"

#: Two journeys of the account under deletion and one journey of the other account.
JOURNEY_ALPHA: Final[str] = "journey:0190f3a0-5000-7000-8000-00000000a501"
JOURNEY_BETA: Final[str] = "journey:0190f3a0-5000-7000-8000-00000000a502"
JOURNEY_OTHER: Final[str] = "journey:0190f3a0-5000-7000-8000-00000000a503"

#: Journey versions: alpha is at two, so the account generation a caller must send is two.
ALPHA_VERSION: Final[int] = 2
BETA_VERSION: Final[int] = 1
ACCOUNT_GENERATION: Final[int] = 2
STALE_GENERATION: Final[int] = 1

#: Goal versions per journey: alpha keeps two immutable versions, beta and the other journey one.
ALPHA_GOAL_VERSIONS: Final[tuple[int, ...]] = (1, 2)
BETA_GOAL_VERSION: Final[int] = 1
OTHER_GOAL_VERSION: Final[int] = 1

#: Profile versions of each account: two for the account under deletion, one for the other account.
OWNER_PROFILE_VERSIONS: Final[tuple[int, ...]] = (1, 2)
OTHER_PROFILE_VERSION: Final[int] = 1

#: Synthetic addresses; `example.test` is reserved and never a real person's address.
EMAIL_OWNER: Final[str] = "i5-deletion@example.test"
EMAIL_OTHER: Final[str] = "i5-deletion-other@example.test"

#: Fixed instants, so a receipt and every stored column are reproducible across a rerun.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()
OLD_RECEIPT_TIME: Final[datetime] = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)

#: The projection kinds the goal layer derives: the path, its step progress and the goal gap.
PATH_KIND: Final[str] = "skill_path"
PROGRESS_KIND: Final[str] = "path_progress"
GAP_KIND: Final[str] = "goal_gap"

#: Private strings seeded into the goal, the profile and the path, none of which may reach a
#: receipt.
GOAL_TITLE: Final[str] = "Synthetic goal title that no deletion receipt may repeat"
PROFILE_TEXT: Final[str] = "Synthetic self-reported level text no receipt may repeat"
PATH_LABEL: Final[str] = "Synthetic derived path label that no receipt may repeat"
PROGRESS_LABEL: Final[str] = "Synthetic step progress label no receipt may repeat"
GAP_LABEL: Final[str] = "Synthetic goal gap summary that no receipt may repeat"

#: A minimal ASGI scope with a fixed correlation identifier, so two rendered failures compare.
_REQUEST_SCOPE: Final[dict[str, object]] = {
    "type": "http",
    "method": "DELETE",
    "path": "/api/v1/account",
    "headers": [],
    "state": {"request_id": "request:i5-deletion-fixed"},
}


@dataclass(frozen=True, slots=True)
class Scenario:
    """The counts a probe compares before and after one deletion.

    Attributes:
        goals: Goal rows the account holds across both of its journeys.
        profiles: Skill-profile versions the account holds.
        projections: Derived path, progress and gap rows the account holds.
    """

    goals: int
    profiles: int
    projections: int


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def scenario(engine: Engine) -> Scenario:
    """Seed the accounts, their journeys, goals, profiles and derived projections.

    Args:
        engine: This test's engine.

    Returns:
        The measured counts of the three I5 families the account under deletion holds.
    """
    return _seed(engine)


def _scope(owner_id: str, journey_id: str | None) -> Scope:
    """Build one authorisation scope for a synthetic principal.

    Args:
        owner_id: Owner the caller is authorised for.
        journey_id: Journey the caller is authorised for, or `None` for an owner scope.

    Returns:
        The scope every adapter method takes first.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _insert_owner_and_account(engine: Engine, owner_id: str, *, email: str) -> None:
    """Insert one owner anchor and its credential row.

    Args:
        engine: This test's engine.
        owner_id: Principal identifier to insert.
        email: Synthetic address the credential signs in with.
    """
    with write_transaction(engine) as connection:
        connection.execute(sa.insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=owner_id,
                email=email,
                password_hash="synthetic-not-a-password-hash",
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_journey(
    engine: Engine,
    *,
    journey_id: str,
    owner_id: str,
    version: int,
    goal_version: int | None,
    skill_profile_version: int | None,
    status: str = "active",
) -> None:
    """Insert one synthetic journey row with its goal and profile pointers.

    Args:
        engine: This test's engine.
        journey_id: Journey identifier.
        owner_id: Owner the journey belongs to.
        version: Optimistic version the row reports.
        goal_version: Current goal version the journey points at, or `None`.
        skill_profile_version: Current profile version the journey points at, or `None`.
        status: Journey status; only one `active` row may exist per owner.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="career_transition",
                status=status,
                title="Synthetic I5 deletion journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=FIXED_TIMESTAMP,
                version=version,
                active_plan_id=None,
                active_plan_version=None,
                profile_version=1,
                goal_version=goal_version,
                skill_profile_version=skill_profile_version,
            )
        )


def _insert_goal(engine: Engine, journey_id: str, owner_id: str, version: int) -> None:
    """Insert one immutable goal version of a synthetic journey.

    Args:
        engine: This test's engine.
        journey_id: Journey the goal belongs to.
        owner_id: Owner copied onto the row so a scoped read needs no join.
        version: Goal version to store; it is part of the key.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(GOALS).values(
                journey_id=journey_id,
                version=version,
                owner_id=owner_id,
                payload={
                    "schema_version": 1,
                    "type": "role",
                    "title": GOAL_TITLE,
                    "target_outcome": PROFILE_TEXT,
                },
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_profile(engine: Engine, owner_id: str, version: int) -> None:
    """Insert one immutable skill-profile version of a synthetic owner.

    Args:
        engine: This test's engine.
        owner_id: Owner the profile belongs to; it carries no journey column.
        version: Profile version to store; it is part of the key.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(SKILL_PROFILES).values(
                owner_id=owner_id,
                version=version,
                payload={
                    "schema_version": 1,
                    "version": version,
                    "answers": [{"skill_id": "skill:i5-deletion", "note": PROFILE_TEXT}],
                },
                created_at=FIXED_TIMESTAMP,
            )
        )


def _insert_projection(
    engine: Engine, *, owner_id: str, journey_id: str, kind: str, key: str, label: str
) -> None:
    """Insert one derived projection row of the goal layer.

    Args:
        engine: This test's engine.
        owner_id: Owner the row is scoped to.
        journey_id: Journey the row is scoped to.
        kind: Projection family, one of the goal layer's three kinds.
        key: Key inside the family.
        label: Synthetic label the row carries, which no receipt may repeat.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(PROJECTIONS).values(
                owner_id=owner_id,
                journey_id=journey_id,
                kind=kind,
                key=key,
                watermark=1,
                payload={"label": label, "kind": kind},
                content_hash="c" * 64,
                updated_at=FIXED_TIMESTAMP,
            )
        )


def _insert_receipt(engine: Engine, owner_id: str) -> str:
    """Insert one receipt written before the deletion, in the shape `0005` could write.

    Args:
        engine: This test's engine.
        owner_id: Owner the receipt is scoped to.

    Returns:
        The hash of the seeded receipt, so a test can prove it survived or was removed.
    """
    counts = tuple(DeletionCount(table=name, rows=0) for name in JOURNEY_DELETION_TABLES)
    receipt = DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=JOURNEY_ALPHA,
        counts=counts,
        deleted_at=OLD_RECEIPT_TIME,
    )
    with write_transaction(engine) as connection:
        connection.execute(
            insert(DELETION_RECEIPTS).values(
                owner_id=owner_id,
                receipt_hash=receipt.receipt_hash,
                target=receipt.target.value,
                journey_id=receipt.journey_id,
                counts=[count.model_dump(mode="json") for count in receipt.counts],
                deleted_at=receipt.deleted_at.isoformat(),
            )
        )
    return receipt.receipt_hash


def _seed(engine: Engine) -> Scenario:
    """Seed every family this card extends, including a second account's own profile and goal.

    Args:
        engine: This test's engine.

    Returns:
        The goal, profile and projection counts of the account under deletion.
    """
    _insert_owner_and_account(engine, OWNER, email=EMAIL_OWNER)
    _insert_owner_and_account(engine, OTHER_OWNER, email=EMAIL_OTHER)
    # The stranger anchor exists but holds no credential row: an account with nothing to delete.
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=STRANGER_OWNER, created_at=FIXED_TIMESTAMP)
        )
    _insert_journey(
        engine,
        journey_id=JOURNEY_ALPHA,
        owner_id=OWNER,
        version=ALPHA_VERSION,
        goal_version=ALPHA_GOAL_VERSIONS[-1],
        skill_profile_version=OWNER_PROFILE_VERSIONS[-1],
    )
    _insert_journey(
        engine,
        journey_id=JOURNEY_BETA,
        owner_id=OWNER,
        version=BETA_VERSION,
        goal_version=BETA_GOAL_VERSION,
        skill_profile_version=OWNER_PROFILE_VERSIONS[-1],
        status="paused",
    )
    _insert_journey(
        engine,
        journey_id=JOURNEY_OTHER,
        owner_id=OTHER_OWNER,
        version=1,
        goal_version=OTHER_GOAL_VERSION,
        skill_profile_version=OTHER_PROFILE_VERSION,
    )
    for version in ALPHA_GOAL_VERSIONS:
        _insert_goal(engine, JOURNEY_ALPHA, OWNER, version)
    _insert_goal(engine, JOURNEY_BETA, OWNER, BETA_GOAL_VERSION)
    _insert_goal(engine, JOURNEY_OTHER, OTHER_OWNER, OTHER_GOAL_VERSION)
    for version in OWNER_PROFILE_VERSIONS:
        _insert_profile(engine, OWNER, version)
    _insert_profile(engine, OTHER_OWNER, OTHER_PROFILE_VERSION)
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_ALPHA,
        kind=PATH_KIND,
        key="goal@2",
        label=PATH_LABEL,
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_ALPHA,
        kind=PROGRESS_KIND,
        key="path@1",
        label=PROGRESS_LABEL,
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_ALPHA,
        kind=GAP_KIND,
        key="goal@2",
        label=GAP_LABEL,
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_BETA,
        kind=PATH_KIND,
        key="goal@1",
        label=PATH_LABEL,
    )
    _insert_projection(
        engine,
        owner_id=OWNER,
        journey_id=JOURNEY_BETA,
        kind=PROGRESS_KIND,
        key="path@1",
        label=PROGRESS_LABEL,
    )
    _insert_projection(
        engine,
        owner_id=OTHER_OWNER,
        journey_id=JOURNEY_OTHER,
        kind=PATH_KIND,
        key="goal@1",
        label=PATH_LABEL,
    )
    _insert_receipt(engine, OWNER)
    _insert_receipt(engine, OTHER_OWNER)
    return Scenario(
        goals=len(ALPHA_GOAL_VERSIONS) + 1,
        profiles=len(OWNER_PROFILE_VERSIONS),
        projections=5,
    )


def _count_owner(engine: Engine, table: Table, owner_id: str) -> int:
    """Count one owner's rows of a family outside the adapter.

    Args:
        engine: This test's engine.
        table: Table whose rows are counted.
        owner_id: Owner the rows are scoped to.

    Returns:
        The number of owned rows.
    """
    with read_transaction(engine) as connection:
        statement = select(func.count()).select_from(table).where(table.c.owner_id == owner_id)
        return int(connection.execute(statement).scalar_one())


def _count_journey(engine: Engine, table: Table, journey_id: str) -> int:
    """Count one journey's rows of a family outside the adapter.

    Args:
        engine: This test's engine.
        table: Table whose rows are counted.
        journey_id: Journey the rows are scoped to.

    Returns:
        The number of scoped rows.
    """
    with read_transaction(engine) as connection:
        statement = select(func.count()).select_from(table).where(table.c.journey_id == journey_id)
        return int(connection.execute(statement).scalar_one())


def _count_projection_kind(engine: Engine, journey_id: str, kind: str) -> int:
    """Count one journey's projections of one kind outside the adapter.

    Args:
        engine: This test's engine.
        journey_id: Journey the rows are scoped to.
        kind: Projection family to count.

    Returns:
        The number of matching projection rows.
    """
    with read_transaction(engine) as connection:
        statement = (
            select(func.count())
            .select_from(PROJECTIONS)
            .where(PROJECTIONS.c.journey_id == journey_id, PROJECTIONS.c.kind == kind)
        )
        return int(connection.execute(statement).scalar_one())


def _rows(engine: Engine, table: Table, *predicates: ColumnElement[bool]) -> tuple[bytes, ...]:
    """Read rows outside the adapter and serialise each canonically, for a byte comparison.

    Args:
        engine: This test's engine.
        table: Table whose rows are read.
        predicates: SQLAlchemy predicates selecting the rows.

    Returns:
        One canonical JSON byte string per row, sorted so row order cannot make two identical
        rowsets differ.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(select(table).where(*predicates)).mappings().all()
    return tuple(sorted(canonical_json_bytes(dict(row)) for row in rows))


def _receipt_rows(engine: Engine, owner_id: str) -> tuple[Mapping[str, object], ...]:
    """Read every stored receipt of one owner, ordered by hash.

    Args:
        engine: This test's engine.
        owner_id: Owner the receipts are scoped to.

    Returns:
        The receipt columns as plain mappings, including the four I5 count columns.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(DELETION_RECEIPTS)
                .where(DELETION_RECEIPTS.c.owner_id == owner_id)
                .order_by(DELETION_RECEIPTS.c.receipt_hash)
            )
            .mappings()
            .all()
        )
    return tuple(dict(row) for row in rows)


def _serialised(error: RolewardError) -> bytes:
    """Render one failure as the canonical bytes two failures must match to be indistinguishable.

    Args:
        error: Failure a scoped probe raised.

    Returns:
        The canonical JSON of its code, message, details and retryability.
    """
    return canonical_json_bytes(
        {
            "code": error.code.value,
            "message": error.message,
            "details": dict(error.details),
            "retryable": error.retryable,
        }
    )


def _failure_surface(error: RolewardError) -> tuple[int, bytes, dict[str, str]]:
    """Render one typed failure through the API's single failure renderer.

    Args:
        error: Failure to render; its message and details are already safe by construction.

    Returns:
        The HTTP status, the exact response body bytes and the response headers, which is what a
        client observes and what two identical denials must agree on.
    """
    request = Request(dict(_REQUEST_SCOPE))
    response = failure_response(error, request)
    return (response.status_code, cast(bytes, response.body), dict(response.headers))


def _delete_account(
    engine: Engine, scope: Scope, expected_version: int, deleted_at: datetime
) -> DeletionReceipt:
    """Invoke the runtime account deletion over the real SQLite adapter.

    Args:
        engine: This test's engine.
        scope: Owner authorisation.
        expected_version: Account generation the caller last saw.
        deleted_at: Commit instant supplied by the caller's clock.

    Returns:
        The receipt the adapter wrote.
    """
    store: AccountDeletionStore = SqliteJourneyDeletionStore(engine)
    return delete_account(scope, expected_version, store=store, deleted_at=deleted_at)


def _delete_journey(
    engine: Engine, scope: Scope, expected_version: int, deleted_at: datetime
) -> DeletionReceipt:
    """Invoke the runtime journey deletion over the real SQLite adapter.

    Args:
        engine: This test's engine.
        scope: Owner and journey authorisation.
        expected_version: Journey version the caller last saw.
        deleted_at: Commit instant supplied by the caller's clock.

    Returns:
        The receipt the adapter wrote.
    """
    store: JourneyDeletionStore = SqliteJourneyDeletionStore(engine)
    return delete_journey(scope, expected_version, store=store, deleted_at=deleted_at)


def test_account_deletion_removes_every_goal_profile_and_path_projection(
    engine: Engine, scenario: Scenario
) -> None:
    """No goal, profile version or derived path row of the account survives its deletion."""
    assert _count_owner(engine, GOALS, OWNER) == scenario.goals
    assert _count_owner(engine, SKILL_PROFILES, OWNER) == scenario.profiles
    assert _count_owner(engine, PROJECTIONS, OWNER) == scenario.projections

    _delete_account(engine, _scope(OWNER, None), ACCOUNT_GENERATION, FIXED_TIME)

    assert _count_owner(engine, GOALS, OWNER) == 0
    assert _count_owner(engine, SKILL_PROFILES, OWNER) == 0
    assert _count_owner(engine, PROJECTIONS, OWNER) == 0
    for journey_id in (JOURNEY_ALPHA, JOURNEY_BETA):
        assert _count_journey(engine, GOALS, journey_id) == 0
        assert _count_projection_kind(engine, journey_id, PATH_KIND) == 0
        assert _count_projection_kind(engine, journey_id, PROGRESS_KIND) == 0
        assert _count_projection_kind(engine, journey_id, GAP_KIND) == 0
    # The other account's profile, goal and path are not the deleted account's data.
    assert _count_owner(engine, SKILL_PROFILES, OTHER_OWNER) == OTHER_PROFILE_VERSION
    assert _count_journey(engine, GOALS, JOURNEY_OTHER) == OTHER_GOAL_VERSION
    assert _count_projection_kind(engine, JOURNEY_OTHER, PATH_KIND) == 1


def test_the_account_receipt_counts_each_new_family_and_hashes_those_counts(
    engine: Engine, scenario: Scenario
) -> None:
    """The receipt states the measured goal, profile and path counts and hashes those values."""
    receipt = _delete_account(engine, _scope(OWNER, None), ACCOUNT_GENERATION, FIXED_TIME)
    rows = _receipt_rows(engine, OWNER)

    assert len(rows) == 1, "the receipt retained before this deletion was removed with it"
    row = rows[0]
    counts = {count.table: count.rows for count in receipt.counts}
    assert counts["goals"] == scenario.goals
    assert counts["skill_profiles"] == scenario.profiles
    assert counts["projections"] == scenario.projections
    # The four I5 columns are the measured counts, never a constant, and a family with no row
    # would state 0 rather than an absent value.
    assert row["goal_count"] == scenario.goals
    assert row["skill_profile_count"] == scenario.profiles
    assert row["path_count"] == 2
    assert row["progress_count"] == 2
    assert all(isinstance(row[column], int) for column in _COUNT_COLUMNS)
    stored = tuple(
        DeletionCount.model_validate(entry) for entry in cast(list[object], row["counts"])
    )
    assert tuple(count.table for count in stored) == ACCOUNT_DELETION_TABLES
    rebuilt = DeletionReceipt.build(
        target=DeletionTarget.ACCOUNT,
        journey_id=None,
        counts=stored,
        deleted_at=datetime.fromisoformat(str(row["deleted_at"])),
    )
    assert rebuilt.receipt_hash == row["receipt_hash"] == receipt.receipt_hash
    assert len(str(row["receipt_hash"])) == 64


def test_journey_deletion_removes_the_journey_goal_and_keeps_the_owner_profile(
    engine: Engine, scenario: Scenario
) -> None:
    """A journey takes its goal and derived path; the owner's profile outlives the journey."""
    receipt = _delete_journey(engine, _scope(OWNER, JOURNEY_ALPHA), ALPHA_VERSION, FIXED_TIME)

    assert _count_journey(engine, GOALS, JOURNEY_ALPHA) == 0
    assert _count_projection_kind(engine, JOURNEY_ALPHA, PATH_KIND) == 0
    assert _count_projection_kind(engine, JOURNEY_ALPHA, PROGRESS_KIND) == 0
    # The profile is owner-scoped: a journey deletion neither counts nor removes it.
    assert _count_owner(engine, SKILL_PROFILES, OWNER) == scenario.profiles
    counts = {count.table: count.rows for count in receipt.counts}
    assert counts["goals"] == len(ALPHA_GOAL_VERSIONS)
    assert "skill_profiles" not in counts
    assert tuple(count.table for count in receipt.counts) == JOURNEY_DELETION_TABLES
    written = [
        item
        for item in _receipt_rows(engine, OWNER)
        if item["receipt_hash"] == receipt.receipt_hash
    ]
    assert len(written) == 1
    stored = written[0]
    assert stored["goal_count"] == len(ALPHA_GOAL_VERSIONS)
    # A journey deletion never removed a profile, so it must not claim to have removed one.
    assert stored["skill_profile_count"] == 0
    assert stored["path_count"] == 1
    assert stored["progress_count"] == 1


def test_journey_deletion_leaves_a_second_journeys_goal_and_profile_untouched(
    engine: Engine, scenario: Scenario
) -> None:
    """The neighbouring journey's goal, path rows and the owner's profile stay byte for byte."""
    before_beta_goal = _rows(engine, GOALS, GOALS.c.journey_id == JOURNEY_BETA)
    before_beta_projections = _rows(engine, PROJECTIONS, PROJECTIONS.c.journey_id == JOURNEY_BETA)
    before_profiles = _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER)
    assert before_beta_goal and before_beta_projections and before_profiles

    _delete_journey(engine, _scope(OWNER, JOURNEY_ALPHA), ALPHA_VERSION, FIXED_TIME)

    assert _rows(engine, GOALS, GOALS.c.journey_id == JOURNEY_BETA) == before_beta_goal
    assert (
        _rows(engine, PROJECTIONS, PROJECTIONS.c.journey_id == JOURNEY_BETA)
        == before_beta_projections
    )
    assert _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER) == before_profiles
    assert _count_journey(engine, GOALS, JOURNEY_BETA) == BETA_GOAL_VERSION
    assert _count_owner(engine, SKILL_PROFILES, OWNER) == scenario.profiles


def test_a_foreign_profile_and_a_missing_profile_get_the_identical_denial(
    engine: Engine, scenario: Scenario
) -> None:
    """An owner whose profile belongs to someone else and a missing owner are one answer."""
    store = SqliteJourneyDeletionStore(engine)
    before_owner = _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER)
    before_other = _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OTHER_OWNER)

    # The stranger holds no credential, so its deletion is refused before anything is measured or
    # written; the account that does own the profile is only reachable through its own scope.
    with pytest.raises(NotFoundFailure) as stranger:
        store.delete_account(_scope(STRANGER_OWNER, None), 1, deleted_at=FIXED_TIME)
    with pytest.raises(NotFoundFailure) as missing:
        store.delete_account(_scope(MISSING_OWNER, None), 1, deleted_at=FIXED_TIME)
    assert _serialised(stranger.value) == _serialised(missing.value)
    assert _failure_surface(stranger.value) == _failure_surface(missing.value)
    # A journey-scoped attempt at another owner's journey is refused identically too, so no probe
    # can use the profile or the goal to tell a foreign row from a missing one.
    with pytest.raises(NotFoundFailure) as foreign_journey:
        store.delete_journey(
            _scope(STRANGER_OWNER, JOURNEY_ALPHA), ALPHA_VERSION, deleted_at=FIXED_TIME
        )
    with pytest.raises(NotFoundFailure) as missing_journey:
        store.delete_journey(
            _scope(STRANGER_OWNER, "journey:0190f3a0-5000-7000-8000-00000000afff"),
            ALPHA_VERSION,
            deleted_at=FIXED_TIME,
        )
    assert _failure_surface(foreign_journey.value) == _failure_surface(missing_journey.value)
    assert _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER) == before_owner
    assert _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OTHER_OWNER) == before_other
    assert _count_owner(engine, SKILL_PROFILES, OWNER) == scenario.profiles


def test_a_stale_account_version_writes_no_receipt_and_removes_nothing(
    engine: Engine, scenario: Scenario
) -> None:
    """A changed account generation is refused with both versions; no row and no receipt changes."""
    before_receipts = _receipt_rows(engine, OWNER)
    before_goals = _rows(engine, GOALS, GOALS.c.owner_id == OWNER)
    before_profiles = _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER)
    before_projections = _rows(engine, PROJECTIONS, PROJECTIONS.c.owner_id == OWNER)

    with pytest.raises(ConflictFailure) as caught:
        _delete_account(engine, _scope(OWNER, None), STALE_GENERATION, FIXED_TIME)

    assert caught.value.code is ErrorCode.STALE_VERSION
    assert dict(caught.value.details) == {
        "expected_version": STALE_GENERATION,
        "actual_version": ACCOUNT_GENERATION,
    }
    assert _receipt_rows(engine, OWNER) == before_receipts
    assert _rows(engine, GOALS, GOALS.c.owner_id == OWNER) == before_goals
    assert _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER) == before_profiles
    assert _rows(engine, PROJECTIONS, PROJECTIONS.c.owner_id == OWNER) == before_projections
    assert _count_owner(engine, GOALS, OWNER) == scenario.goals


def test_an_injected_failure_after_the_profile_rolls_the_account_deletion_back(
    engine: Engine, scenario: Scenario
) -> None:
    """A driver refusal at the credential returns every removed profile, goal and path row."""
    before_receipts = _receipt_rows(engine, OWNER)
    before_goals = _rows(engine, GOALS, GOALS.c.owner_id == OWNER)
    before_profiles = _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER)
    before_projections = _rows(engine, PROJECTIONS, PROJECTIONS.c.owner_id == OWNER)
    # The profile is removed before the credential, so a refusal there proves the profile delete was
    # inside the same transaction and was undone with everything else.
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TRIGGER trg_i5_deletion_abort BEFORE DELETE ON accounts BEGIN "
            "SELECT RAISE(ABORT, 'injected account deletion failure'); END"
        )
    try:
        with pytest.raises(AccountDeletionFailure) as caught:
            _delete_account(engine, _scope(OWNER, None), ACCOUNT_GENERATION, FIXED_TIME)
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql("DROP TRIGGER trg_i5_deletion_abort")

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details) == {}
    assert _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OWNER) == before_profiles
    assert _rows(engine, GOALS, GOALS.c.owner_id == OWNER) == before_goals
    assert _rows(engine, PROJECTIONS, PROJECTIONS.c.owner_id == OWNER) == before_projections
    assert _receipt_rows(engine, OWNER) == before_receipts
    assert _count_owner(engine, SKILL_PROFILES, OWNER) == scenario.profiles


def test_a_restart_over_the_same_file_resurrects_no_profile_or_goal(
    engine: Engine, scenario: Scenario, migrated_db_path: Path
) -> None:
    """A fresh engine on the same file observes no profile, goal or path row of the account."""
    _delete_account(engine, _scope(OWNER, None), ACCOUNT_GENERATION, FIXED_TIME)
    other_profiles = _rows(engine, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OTHER_OWNER)

    engine.dispose()
    reopened = create_sqlite_engine(migrated_db_path)
    try:
        assert _count_owner(reopened, SKILL_PROFILES, OWNER) == 0
        assert _count_owner(reopened, GOALS, OWNER) == 0
        assert _count_owner(reopened, PROJECTIONS, OWNER) == 0
        assert _count_journey(reopened, GOALS, JOURNEY_ALPHA) == 0
        assert _count_journey(reopened, GOALS, JOURNEY_BETA) == 0
        # The other account's profile reads back unchanged, so the file kept what it should.
        assert _rows(reopened, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == OTHER_OWNER) == (
            other_profiles
        )
        assert _count_owner(reopened, SKILL_PROFILES, OTHER_OWNER) == OTHER_PROFILE_VERSION
    finally:
        reopened.dispose()


def test_the_receipt_carries_no_skill_goal_or_profile_text(
    engine: Engine, scenario: Scenario
) -> None:
    """The receipt repeats no goal title, profile answer, path label, gap summary or identifier."""
    receipt = _delete_account(engine, _scope(OWNER, None), ACCOUNT_GENERATION, FIXED_TIME)
    rows = _receipt_rows(engine, OWNER)
    assert len(rows) == 1

    receipt_text = b"\n".join(canonical_json_bytes(dict(item)) for item in rows).decode("utf-8")
    for private in (
        GOAL_TITLE,
        PROFILE_TEXT,
        PATH_LABEL,
        PROGRESS_LABEL,
        GAP_LABEL,
        JOURNEY_ALPHA,
        JOURNEY_BETA,
    ):
        assert private not in receipt_text
    # The only identifier the row carries is its own owner scope, which is what keeps the receipt
    # readable after the account it describes is gone.
    assert rows[0]["owner_id"] == OWNER
    # What the receipt does carry is the target, the counts, the instant and the hash.
    assert {count.table for count in receipt.counts} == set(ACCOUNT_DELETION_TABLES)
    assert receipt.target is DeletionTarget.ACCOUNT
    assert receipt.journey_id is None
    assert scenario.goals == rows[0]["goal_count"]


#: The four count columns `0006_goal_layer` appended, asserted as integers above.
_COUNT_COLUMNS: Final[tuple[str, ...]] = (
    "goal_count",
    "skill_profile_count",
    "path_count",
    "progress_count",
)
