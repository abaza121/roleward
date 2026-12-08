"""The export store over the `projections` table, kind `export` (plan §7.2; I4.06; X.10a).

There is no exports table and this card adds no migration, so a filed note is one derived projection
row keyed by the plan version it rendered, exactly the row plan §7.2 describes ("plan documents,
lessons, notebooks, passages/FTS5, projections … the export cache"). The kind is `export` and the
key is the canonical JSON `report_key(plan_id, version)` the readiness cache already uses, so a
plan version names exactly one note in one journey.

The payload is the narrow document a download needs — the plan pin, the complete Markdown and its
SHA-256 — rather than the whole `JourneyExport`. Sections, appendices, the source manifest and the
prompt are already inside the Markdown, so storing them again would give two representations of one
file the chance to disagree. The stored hash is re-verified on every read, and a different render
filed under the same approved version is refused as `STALE_VERSION`: a note a learner already
downloaded is not silently replaced.

The watermark is the scope's journal head when the note was filed. An export is a render of approved
records rather than a journal fold, so it owns no fold of its own; recording the head states which
committed history was visible when it was rendered without claiming the note derives from events.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Final, cast

from sqlalchemy import Connection, Engine, func, insert, select

from roleward.adapters.persistence.sqlite.metadata import EVENTS, PROJECTIONS
from roleward.adapters.persistence.sqlite.store import (
    _parse_timestamp,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,  # pyright: ignore[reportPrivateUsage]
    write_transaction,
)
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.export import JourneyExport
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, payload_content_hash
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.readiness import report_key

#: `projections.kind` value one filed export note is stored under.
EXPORT_PROJECTION_KIND: Final[str] = "export"

#: Fixed text a stored note whose hash no longer describes its Markdown carries.
EXPORT_HASH_MESSAGE: Final[str] = (
    "the stored export note content hash does not describe its Markdown, so the row was changed "
    "outside the export store"
)

#: Fixed text a stored note that is not the export document its key names carries.
EXPORT_PAYLOAD_MESSAGE: Final[str] = (
    "the stored export note payload is not the note its plan version names, so it cannot be served "
    "as the artefact a learner downloaded"
)


@dataclass(frozen=True, slots=True)
class StoredExportNote:
    """One filed export note as a download reads it.

    Attributes:
        plan_id: `plan:<uuid7>` approved plan the note renders.
        plan_version: Exact approved plan version the note was rendered for.
        markdown: The complete stored `obsidian.md` document.
        content_hash: SHA-256 of that Markdown, so a client can compare it with the render.
        stored_at: Instant the note was filed, timezone-aware.
    """

    plan_id: str
    plan_version: int
    markdown: str
    content_hash: str
    stored_at: datetime


class SqliteExportStore:
    """`store_export`/`stored_export` over one `projections` row per plan version."""

    def __init__(self, engine: Engine) -> None:
        """Bind the export store to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`.
        """
        self._engine = engine

    def stored_export(self, scope: Scope, plan_id: str, version: int) -> StoredExportNote | None:
        """Read the note filed for one exact plan version, if any.

        Args:
            scope: Owner and journey the note belongs to.
            plan_id: `plan:<uuid7>` identifier the note renders.
            version: Exact approved plan version the note was rendered for.

        Returns:
            The stored note, or `None` when no note is filed for that version.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored row no longer decodes or its hash disagrees with
                the Markdown it carries.
        """
        if scope.journey_id is None:
            raise ValueError("an export note belongs to one journey; the scope must name it")
        statement = select(
            PROJECTIONS.c.payload, PROJECTIONS.c.content_hash, PROJECTIONS.c.updated_at
        ).where(
            PROJECTIONS.c.owner_id == scope.owner_id,
            PROJECTIONS.c.journey_id == scope.journey_id,
            PROJECTIONS.c.kind == EXPORT_PROJECTION_KIND,
            PROJECTIONS.c.key == report_key(plan_id, version),
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            return None
        payload = row[0]
        if not isinstance(payload, dict):
            raise InvalidDocumentFailure(EXPORT_PAYLOAD_MESSAGE, record_id=plan_id, field="payload")
        document = cast("dict[str, object]", payload)
        markdown = document.get("markdown")
        plan_value = document.get("plan_id")
        version_value = document.get("plan_version")
        hash_value = document.get("content_hash")
        if (
            not isinstance(markdown, str)
            or not markdown
            or plan_value != plan_id
            or version_value != version
            or not isinstance(hash_value, str)
        ):
            raise InvalidDocumentFailure(EXPORT_PAYLOAD_MESSAGE, record_id=plan_id, field="payload")
        if content_hash_of(markdown) != hash_value or hash_value != row[1]:
            raise InvalidDocumentFailure(
                EXPORT_HASH_MESSAGE, record_id=plan_id, field="content_hash"
            )
        return StoredExportNote(
            plan_id=plan_id,
            plan_version=version,
            markdown=markdown,
            content_hash=hash_value,
            stored_at=_updated_at(row[2], plan_id),
        )

    def store_export(
        self, scope: Scope, export: JourneyExport, *, stored_at: datetime
    ) -> StoredExportNote:
        """File one rendered export under its plan version, idempotently.

        Args:
            scope: Owner and journey the export belongs to.
            export: The validated export naming its own plan and version.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The stored note, or the identical one already filed under this key. A replay writes
            nothing.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            ConflictFailure: `STALE_VERSION` if this key already holds a note with a different
                content hash.
            NotFoundFailure: If the scope names a journey this owner does not have.
        """
        if scope.journey_id is None:
            raise ValueError("an export note belongs to one journey; the scope must name it")
        if stored_at.utcoffset() is None:
            raise ValueError("an export note records a timezone-aware instant")
        key = report_key(export.plan_id, export.plan_version)
        payload = {
            "plan_id": export.plan_id,
            "plan_version": export.plan_version,
            "markdown": export.markdown,
            "content_hash": export.content_hash,
        }
        payload_content_hash(payload)
        updated_at = _timestamp_text(stored_at)
        with write_transaction(self._engine) as connection:
            watermark = _journal_head(connection, scope)
            existing = connection.execute(
                select(PROJECTIONS.c.content_hash).where(
                    PROJECTIONS.c.owner_id == scope.owner_id,
                    PROJECTIONS.c.journey_id == scope.journey_id,
                    PROJECTIONS.c.kind == EXPORT_PROJECTION_KIND,
                    PROJECTIONS.c.key == key,
                )
            ).scalar_one_or_none()
            if existing is not None:
                if existing != export.content_hash:
                    raise ConflictFailure(
                        ErrorCode.STALE_VERSION,
                        f"plan {export.plan_id} version {export.plan_version} already has a filed "
                        "export with different content, so it is not replaced.",
                        details={"record_id": export.plan_id, "field": "content_hash"},
                        retryable=False,
                    )
                return StoredExportNote(
                    plan_id=export.plan_id,
                    plan_version=export.plan_version,
                    markdown=export.markdown,
                    content_hash=export.content_hash,
                    stored_at=stored_at,
                )
            connection.execute(
                insert(PROJECTIONS).values(
                    owner_id=scope.owner_id,
                    journey_id=scope.journey_id,
                    kind=EXPORT_PROJECTION_KIND,
                    key=key,
                    watermark=watermark,
                    payload=payload,
                    content_hash=export.content_hash,
                    updated_at=updated_at,
                )
            )
        return StoredExportNote(
            plan_id=export.plan_id,
            plan_version=export.plan_version,
            markdown=export.markdown,
            content_hash=export.content_hash,
            stored_at=stored_at,
        )


def _journal_head(connection: Connection, scope: Scope) -> int:
    """Return the highest stored `event_seq` visible in the caller's scope.

    Args:
        connection: Connection inside the write transaction.
        scope: Owner and journey the projection row is scoped to.

    Returns:
        The journal head, or zero when the scope holds no event. Zero is a legitimate empty head,
        not an unknown watermark.
    """
    statement = select(func.max(EVENTS.c.event_seq)).where(EVENTS.c.owner_id == scope.owner_id)
    if scope.journey_id is not None:
        statement = statement.where(EVENTS.c.journey_id == scope.journey_id)
    value = connection.execute(statement).scalar_one_or_none()
    return 0 if value is None else int(value)


def _updated_at(value: object, plan_id: str) -> datetime:
    """Parse the `updated_at` column of one projection row.

    Args:
        value: Raw stored value.
        plan_id: Record the parse failure is about.

    Returns:
        The instant, timezone-aware.

    Raises:
        InvalidDocumentFailure: If the value is not a timezone-aware ISO-8601 timestamp.
    """
    return _parse_timestamp(value, field="updated_at", record_id=plan_id)
