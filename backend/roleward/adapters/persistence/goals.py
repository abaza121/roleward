"""SQLite persistence for the journey-scoped, immutable goal (I5.02; ADR-014 §1, plan §7.2).

`SqliteGoalStore` implements the engine's `GoalStore` port over the `0006` `goals` table, keyed
`(journey_id, version)` with the owning `owner_id` stored beside it. A goal is journey data, so
every statement filters the journey *and* the owner inside SQL: the journey proves which goal is
addressed
and the owner proves the caller may address it, without a join to `journeys`. Nothing here names a
class the engine does not already declare: the engine owns the contract, the port and the service,
and this module owns the SQL.

What it reuses
--------------
The canonical JSON codec, the timestamp helpers, the positive-integer narrowing and the two
transaction openers come from `roleward.adapters.persistence.sqlite.store`, so this adapter owns no
second encoding, no second timestamp format and no second `BEGIN IMMEDIATE`. The stored payload is
the `Goal` document exactly as the contract serialises it, which is what makes a row written here
readable by any other adapter that speaks the same codec.

The one read shape
------------------
`current` is `SELECT … WHERE journey_id = :journey AND owner_id = :owner ORDER BY version DESC
LIMIT 1`, served by the table's `(journey_id, version)` primary key: SQLite seeks the journey and
walks the key backwards for one row, which is why `0006` adds no second index for it. `version` is
the exact `(journey_id, version)` read under the same owner predicate. Both apply the scope as a
predicate rather than after a fetch, so another journey's row — of this owner or of a foreign
account — is never read and raises the same argument-less `NotFoundFailure` an absent row raises
(D-06/T22).

One append, one short write transaction
---------------------------------------
`append` opens the repository's one write transaction. Inside it, the scope's journey is proven to
belong to the scope's owner (the foreign key would prove only that the journey exists), an existing
`(journey_id, version)` row is returned unchanged — a replay of a retry is not a conflict and must
not write a second, identical row — and otherwise one row is inserted and decoded back before the
commit. There is no `UPDATE` anywhere in this module: a version is immutable, so a corrected goal is
a new version and an older row is never rewritten. Decoding inside the same transaction means a row
that does not re-decode raises `InvalidDocumentFailure` and rolls the insert back rather than
committing a goal no reader can decode.

The adapter reads no clock, mints no identifier and calls no model. `Goal` carries no instant field
(X5.03 froze it without one), so the row's `created_at` comes from the adapter's injected clock,
supplied by the same composition that supplies the service's; nothing here reads wall-clock time
inside the transaction.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, Row, Select, select

from roleward.adapters.persistence.sqlite.metadata import GOALS, JOURNEYS
from roleward.adapters.persistence.sqlite.store import (
    _parse_timestamp,  # pyright: ignore[reportPrivateUsage]
    _require_positive_int,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.goal import Goal
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, NotFoundFailure

#: Columns one goal read selects, written out so a metadata change cannot widen them.
_GOAL_SELECT: Final = select(
    GOALS.c.journey_id,
    GOALS.c.owner_id,
    GOALS.c.version,
    GOALS.c.payload,
    GOALS.c.created_at,
)

#: Safe text a stored row that is not the goal version its key names carries.
_INVALID_GOAL_MESSAGE: Final[str] = (
    "the stored goal payload is not the version its row names, so it cannot be read as the "
    "journey's goal"
)


def _utc_now() -> datetime:
    """Return the current instant in UTC.

    Returns:
        A timezone-aware instant, which is the default source of a stored goal row's `created_at`
        when the composition supplies none.
    """
    return datetime.now(UTC)


class SqliteGoalStore:
    """`GoalStore` over the `0006` `goals` table.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It mints no version: the version arrives on the document the
    service appended, which is what keeps `current + 1` a decision of the service rather than of the
    statement.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision `0006`.
        clock: Source of the row's `created_at`. `utc_now` when omitted, because the contract
            document carries no instant of its own.
    """

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        """Bind the store to one engine and one instant source.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
            clock: Source of the commit instant the row records, or `None` for `utc_now`. It must
                return a timezone-aware instant; `_timestamp_text` refuses a naive one.
        """
        self._engine = engine
        self._clock = _utc_now if clock is None else clock

    def current(self, scope: Scope) -> Goal:
        """Read the highest stored goal version of the scope's journey.

        Args:
            scope: Journey-scoped authorisation; the journey and the owner are both applied inside
                the statement.

        Returns:
            The current version as the validated `Goal` document.

        Raises:
            ValueError: If the scope names no journey. An owner-scoped goal read has no record to
                answer with, so it is a caller defect (D-06) rather than an empty answer.
            NotFoundFailure: If the journey holds no goal version, or is not this owner's. The
                failure carries no detail, so the two cases are indistinguishable.
            InvalidDocumentFailure: If the stored payload no longer decodes, or its row and payload
                disagree about the version.
        """
        with read_transaction(self._engine) as connection:
            row = connection.execute(_current_statement(scope)).one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _decode_goal(row)

    def version(self, scope: Scope, version: int) -> Goal:
        """Read one exact stored goal version of the scope's journey.

        Args:
            scope: Journey-scoped authorisation; both key columns are stated so no row outside the
                scope is fetched at all.
            version: Exact version to read; the statement never falls back to "the latest".

        Returns:
            The stored version as the validated `Goal` document.

        Raises:
            ValueError: If the scope names no journey, or `version` is not a positive integer. A
                caller defect, not a domain outcome (D-06), refused before a statement is built.
            NotFoundFailure: If that version is not stored for the journey. Another journey's
                version and a version that was never written raise the identical failure.
            InvalidDocumentFailure: If the stored payload no longer decodes, or its row and payload
                disagree about the version.
        """
        _require_journey(scope)
        if version < 1:
            raise ValueError("a goal version is a positive integer")
        with read_transaction(self._engine) as connection:
            row = connection.execute(_version_statement(scope, version)).one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _decode_goal(row)

    def append(self, scope: Scope, goal: Goal) -> Goal:
        """Append one immutable goal version and return the version now stored.

        One short write transaction does everything: it proves the scope's journey belongs to the
        scope's owner, returns the stored row when this exact `(journey_id, version)` is already
        there, and otherwise inserts one row and decodes it back before the commit. Nothing is ever
        updated, so a version a gap, path or plan pinned keeps reading what it pinned.

        Args:
            scope: Journey-scoped authorisation both scope columns are written from; never a
                payload value.
            goal: Already-validated goal version, carrying the version number the service asserted.

        Returns:
            The stored version. When the asserted version is already stored this is that row
            unchanged and nothing is written, so a replay is not a conflict.

        Raises:
            ValueError: If the scope names no journey, or the injected clock returns a naive
                instant. Both are caller/composition defects, not domain outcomes (D-06).
            NotFoundFailure: If the scope's journey is not this owner's. Identical to what a read
                raises, so the failure cannot be used as an existence oracle.
            InvalidDocumentFailure: If a matched row's payload no longer decodes, or the row just
                inserted does not re-decode as the version it names. Either raise happens inside the
                transaction, so nothing is committed.
        """
        _require_journey(scope)
        payload = goal.model_dump(mode="json")
        created_at_text = _timestamp_text(self._clock())
        with write_transaction(self._engine) as connection:
            if not _journey_in_scope(connection, scope):
                # The foreign key would refuse the insert anyway, but as a driver error no caller
                # may see (D-06 rule 3); refusing here raises the same not-found a read raises.
                raise NotFoundFailure()
            stored_row = connection.execute(_version_statement(scope, goal.version)).one_or_none()
            if stored_row is not None:
                # A replay of an already-stored version: the stored row is the answer and no second
                # row is written, so a retried save does not become a conflict the learner resolves.
                return _decode_goal(stored_row)
            connection.execute(
                GOALS.insert().values(
                    journey_id=scope.journey_id,
                    owner_id=scope.owner_id,
                    version=goal.version,
                    payload=payload,
                    created_at=created_at_text,
                )
            )
            written_row = connection.execute(_version_statement(scope, goal.version)).one_or_none()
            if written_row is None:
                # The insert is inside this transaction, so a row that cannot be read back means the
                # version is not stored; raising rolls the transaction back instead of reporting a
                # goal a later read would not find.
                raise InvalidDocumentFailure(
                    "the appended goal version cannot be read back from its own row",
                    field="version",
                )
            return _decode_goal(written_row)


def _require_journey(scope: Scope) -> None:
    """Refuse an owner-scoped scope for a goal operation.

    Args:
        scope: Authorisation scope of the invocation.

    Raises:
        ValueError: If the scope names no journey. A goal is journey data (ADR-014 §1), so there is
            no owner-wide goal a read or a write could address; that is a caller defect (D-06).
    """
    if scope.journey_id is None:
        raise ValueError(
            "a goal is journey data, so every goal statement needs a journey-scoped scope; an "
            "owner-scoped scope names no goal row (ADR-014 §1)."
        )


def _current_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads the journey's highest stored goal version.

    Args:
        scope: Journey-scoped authorisation. Both scope columns are applied, so a journey of another
            owner is never read.

    Returns:
        A one-row select ordered by version descending, which the `(journey_id, version)` primary
        key serves without a second index.
    """
    _require_journey(scope)
    return (
        _GOAL_SELECT.where(
            GOALS.c.journey_id == scope.journey_id,
            GOALS.c.owner_id == scope.owner_id,
        )
        .order_by(GOALS.c.version.desc())
        .limit(1)
    )


def _version_statement(scope: Scope, version: int) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads one exact goal version of one journey.

    Args:
        scope: Journey-scoped authorisation; both key columns are stated so no row outside the scope
            is fetched at all.
        version: Exact version to read; the statement never falls back to "the latest".

    Returns:
        The goal select restricted to that one `(journey_id, version)` row of the owner.
    """
    _require_journey(scope)
    return _GOAL_SELECT.where(
        GOALS.c.journey_id == scope.journey_id,
        GOALS.c.owner_id == scope.owner_id,
        GOALS.c.version == version,
    )


def _journey_in_scope(connection: Connection, scope: Scope) -> bool:
    """Report whether the journey a scope names belongs to the scope's owner.

    Args:
        connection: Connection inside the append's write transaction.
        scope: Journey-scoped authorisation about to be written onto the new row.

    Returns:
        True when a `journeys` row with that identifier and that owner exists. The probe names
        exactly the pair the scope authorises, so it widens no authorisation and reveals nothing
        about another account's journeys.
    """
    statement = (
        select(JOURNEYS.c.journey_id)
        .where(JOURNEYS.c.journey_id == scope.journey_id, JOURNEYS.c.owner_id == scope.owner_id)
        .limit(1)
    )
    return connection.execute(statement).scalar_one_or_none() is not None


def _decode_goal(row: Row[Any]) -> Goal:
    """Decode one stored goal row and prove it is the version its own row names.

    Args:
        row: One selected row of the `_GOAL_SELECT` columns.

    Returns:
        The decoded contract document.

    Raises:
        InvalidDocumentFailure: If the stored `version` is not a positive integer, the payload no
            longer decodes as a `Goal`, or the payload declares a different version than its row.
            Each case means the row was changed outside this adapter, so the failure names a column
            and never quotes stored text.
    """
    stored_version = _require_positive_int(row.version, field="version", record_id=None)
    try:
        goal = Goal.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(_INVALID_GOAL_MESSAGE, field="payload") from error
    if goal.version != stored_version:
        # The row and the document are two halves of one identity; either disagreeing means the
        # stored bytes are not the version the key names, so neither half can be trusted.
        raise InvalidDocumentFailure(_INVALID_GOAL_MESSAGE, field="version")
    # `created_at` is a stored column the contract does not carry; it is parsed so a row whose
    # instant cannot be typed is reported as the document defect it is rather than served.
    _parse_timestamp(row.created_at, field="created_at", record_id=None)
    return goal
