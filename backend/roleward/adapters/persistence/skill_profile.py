"""SQLite persistence for the owner-scoped, immutable skill profile (I5.01; ADR-014 §3, ADR-015 §3).

`SqliteSkillProfileStore` implements the engine's `SkillProfileStore` port over the `0006`
`skill_profiles` table, keyed `(owner_id, version)`. The profile is the one durable onboarding
record that outlives a single goal, so the table carries no journey column, a journey-scoped
`Scope` reads and writes exactly the owner's one profile, and a journey deletion never removes it.
Nothing here names a class the engine does not already declare: the engine holds the contract, the
port and the two operations, and this module holds the SQL.

What it reuses
--------------
The canonical JSON codec, the timestamp helpers, the positive-integer narrowing and the two
transaction openers come from `roleward.adapters.persistence.sqlite.store`, so this adapter owns no
second encoding, no second timestamp format and no second `BEGIN IMMEDIATE`. The stored payload is
the `SkillProfileVersion` document as the contract serialises it, which is what makes a row written
here readable by any other adapter that speaks the same codec.

The one read shape
------------------
`current` is `SELECT … WHERE owner_id = :owner ORDER BY version DESC LIMIT 1`, served by the primary
key itself: SQLite seeks the owner and walks `(owner_id, version)` backwards for one row, so no
second index is added for it (the `0006` migration states that plan). `version` is the exact
`(owner_id, version)` read. Both filter the owner inside the statement, never after a fetch, so
another owner's row is not read at all and raises the same argument-less `NotFoundFailure` an absent
row raises (D-06/T22). Neither read is journey-filtered: a profile outlives any single journey.

One append, one short write transaction
---------------------------------------
`append` opens the repository's one write transaction. Inside it, an existing `(owner_id, version)`
row is returned unchanged — a replay of a retry is not a conflict and must not write a second,
identical row — and otherwise one row is inserted. There is no `UPDATE` anywhere in this module: a
version is immutable, so a correction is a new version and an older row is never rewritten. The row
is decoded back through the contract inside the same transaction, so a row that does not re-decode
raises `InvalidDocumentFailure` and rolls the insert back rather than committing a profile no reader
can decode.

The adapter reads no clock, mints no identifier and calls no model: the caller supplies the version
and its `updated_at`, and the row's `created_at` is written from that same instant.
"""

from __future__ import annotations

from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import Connection, Engine, Row, Select, select

from roleward.adapters.persistence.sqlite.metadata import OWNERS, SKILL_PROFILES
from roleward.adapters.persistence.sqlite.store import (
    _parse_timestamp,  # pyright: ignore[reportPrivateUsage]
    _require_positive_int,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.ports.store import InvalidDocumentFailure, NotFoundFailure

#: Columns one profile read selects, written out so a metadata change cannot widen them.
_PROFILE_SELECT: Final = select(
    SKILL_PROFILES.c.owner_id,
    SKILL_PROFILES.c.version,
    SKILL_PROFILES.c.payload,
    SKILL_PROFILES.c.created_at,
)

#: Safe text a stored row that is not the profile version its key names carries.
_INVALID_PROFILE_MESSAGE: Final[str] = (
    "the stored skill-profile payload is not the version its row names, so it cannot be read as "
    "the learner's profile"
)


class SqliteSkillProfileStore:
    """`SkillProfileStore` over the `0006` `skill_profiles` table.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock and no identifier factory: the version number
    and its `updated_at` arrive on the document the caller appended.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision `0006`.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine every statement runs on.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine

    def current(self, scope: Scope) -> SkillProfileVersion:
        """Read the highest stored profile version of the scope's owner.

        Args:
            scope: Owner authorisation; the owner is the whole scope of a profile, so a journey in
                it is ignored rather than applied.

        Returns:
            The current version as the validated `SkillProfileVersion` document.

        Raises:
            NotFoundFailure: If the owner holds no profile version. The failure carries no detail,
                so it is identical to the one a foreign owner's profile read raises.
            InvalidDocumentFailure: If the stored payload no longer decodes, or its row and payload
                disagree about the version or the commit instant.
        """
        with read_transaction(self._engine) as connection:
            row = connection.execute(_current_statement(scope)).one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _decode_profile(row)

    def version(self, scope: Scope, version: int) -> SkillProfileVersion:
        """Read one exact stored profile version of the scope's owner.

        Args:
            scope: Owner authorisation; a journey in the scope does not narrow a profile read.
            version: Exact version to read. An older version stays readable after a newer one is
                appended, which is what lets a derived document pin it.

        Returns:
            The stored version as the validated `SkillProfileVersion` document.

        Raises:
            ValueError: If `version` is not a positive integer. A caller defect, not a domain
                outcome (D-06), so it is refused before a statement is built.
            NotFoundFailure: If that version is not stored for the owner. A version of another owner
                and a version that was never written raise the identical failure.
            InvalidDocumentFailure: If the stored payload no longer decodes, or its row and payload
                disagree about the version or the commit instant.
        """
        if version < 1:
            raise ValueError("a profile version is a positive integer")
        with read_transaction(self._engine) as connection:
            row = connection.execute(_version_statement(scope, version)).one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _decode_profile(row)

    def append(self, scope: Scope, profile: SkillProfileVersion) -> SkillProfileVersion:
        """Append one immutable profile version and return the version now stored.

        One short write transaction does everything: it proves the scope's owner exists, returns
        the stored row when this exact `(owner_id, version)` is already there, and otherwise inserts
        one row and decodes it back before the commit. Nothing is ever updated, so a version a plan,
        path or gap pinned keeps reading what it pinned.

        Args:
            scope: Owner authorisation the row's scope column is written from; never a payload
                value.
            profile: Already-validated profile version, carrying the version number the caller
                asserted and the instant its `updated_at` records.

        Returns:
            The stored version. When the asserted version is already stored this is that row
            unchanged and nothing is written, so a replay is not a conflict.

        Raises:
            NotFoundFailure: If the scope's owner does not exist. Identical to what a profile read
                raises, so the failure cannot be used to probe accounts.
            InvalidDocumentFailure: If the stored payload of a matched row no longer decodes, or the
                row just inserted does not re-decode as the version it names. Either raise happens
                inside the transaction, so nothing is committed.
            ValueError: If the payload's `updated_at` is naive, which `_timestamp_text` refuses: a
                stored time without an offset would compare as local time on one machine and UTC on
                another (D-06 caller defect).
        """
        payload = profile.model_dump(mode="json")
        created_at_text = _timestamp_text(profile.updated_at)
        with write_transaction(self._engine) as connection:
            if not _owner_exists(connection, scope):
                # The foreign key would refuse the insert anyway, but as a driver error no caller
                # may see (D-06 rule 3); refusing here raises the same not-found a read raises.
                raise NotFoundFailure()
            stored_row = connection.execute(
                _version_statement(scope, profile.version)
            ).one_or_none()
            if stored_row is not None:
                # A replay of an already-stored version: the stored row is the answer and no second
                # row is written, so a retried save does not become a conflict the learner resolves.
                return _decode_profile(stored_row)
            connection.execute(
                SKILL_PROFILES.insert().values(
                    owner_id=scope.owner_id,
                    version=profile.version,
                    payload=payload,
                    created_at=created_at_text,
                )
            )
            written_row = connection.execute(
                _version_statement(scope, profile.version)
            ).one_or_none()
            if written_row is None:
                # The insert is inside this transaction, so a row that cannot be read back means the
                # version is not stored; raising rolls the transaction back instead of reporting a
                # profile a later read would not find.
                raise InvalidDocumentFailure(
                    "the appended skill-profile version cannot be read back from its own row",
                    field="version",
                )
            return _decode_profile(written_row)


def _current_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads the owner's highest stored profile version.

    Args:
        scope: Owner authorisation. The journey, when present, is deliberately not applied: a
            profile belongs to its owner and outlives any single journey.

    Returns:
        A one-row select ordered by version descending, which the `(owner_id, version)` primary key
        serves without a second index.
    """
    return (
        _PROFILE_SELECT.where(SKILL_PROFILES.c.owner_id == scope.owner_id)
        .order_by(SKILL_PROFILES.c.version.desc())
        .limit(1)
    )


def _version_statement(scope: Scope, version: int) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads one exact profile version of one owner.

    Args:
        scope: Owner authorisation; both key columns are stated so no row outside the scope is
            fetched at all.
        version: Exact version to read; the statement never falls back to "the latest".

    Returns:
        The profile select restricted to that one `(owner_id, version)` row.
    """
    return _PROFILE_SELECT.where(
        SKILL_PROFILES.c.owner_id == scope.owner_id,
        SKILL_PROFILES.c.version == version,
    )


def _owner_exists(connection: Connection, scope: Scope) -> bool:
    """Report whether the scope's owner row exists.

    Args:
        connection: Connection inside the append's write transaction.
        scope: Owner authorisation about to be written onto the new row.

    Returns:
        True when an `owners` row with that identifier exists. The probe names exactly the owner the
        scope authorises, so it widens no authorisation and reveals nothing about another account.
    """
    statement = select(OWNERS.c.owner_id).where(OWNERS.c.owner_id == scope.owner_id).limit(1)
    return connection.execute(statement).scalar_one_or_none() is not None


def _decode_profile(row: Row[Any]) -> SkillProfileVersion:
    """Decode one stored profile row and prove it is the version its own row names.

    Args:
        row: One selected row of the `_PROFILE_SELECT` columns.

    Returns:
        The decoded contract document.

    Raises:
        InvalidDocumentFailure: If the stored `version` is not a positive integer, the payload no
            longer decodes as a `SkillProfileVersion`, the payload declares a different version than
            its row, or `created_at` is not the aware instant the document records. Each case means
            the row was changed outside this adapter, so the failure names a column and never quotes
            stored text.
    """
    stored_version = _require_positive_int(row.version, field="version", record_id=None)
    try:
        profile = SkillProfileVersion.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(_INVALID_PROFILE_MESSAGE, field="payload") from error
    if profile.version != stored_version:
        # The row and the document are two halves of one identity; either disagreeing means the
        # stored bytes are not the version the key names, so neither half can be trusted.
        raise InvalidDocumentFailure(_INVALID_PROFILE_MESSAGE, field="version")
    # `created_at` is written from the document's own `updated_at`, so comparing the two proves the
    # row was not changed outside this adapter. The column is never returned to a caller.
    if _parse_timestamp(row.created_at, field="created_at", record_id=None) != profile.updated_at:
        raise InvalidDocumentFailure(_INVALID_PROFILE_MESSAGE, field="created_at")
    return profile
