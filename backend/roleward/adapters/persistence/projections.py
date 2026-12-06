"""SQLite persistence for the rebuildable skill-state projection (I4.03; migration 0005).

The engine needs three things from this adapter: the accepted evidence and observations of one skill
at one scope together with the journal watermark they were read at, one stored projection row, and
one idempotent write of a folded projection. This adapter supplies exactly those behind the
runtime's `SkillProjectionStore` port, so the engine holds no SQL and no driver (ADR-001).

What it reuses
--------------
`SqliteRecordStore`'s own row decoder, scope predicates and record select are reused rather than
re-implemented: evidence and evaluations are ordinary `records` rows of `RecordType.EVIDENCE` and
`RecordType.EVALUATION`, already scope-filtered, canonically encoded and hash-verified by the store.
Reusing `_decode_record` is what makes a projection read prove that every record it folded was not
changed outside the commit path, exactly as a `records.read` does. The `projections` table is the
derived row the migration created; this adapter reads and writes it with explicit column lists and
never touches another family's row.

One read, one watermark
-----------------------
`projection_records` reads the watermark, the evidence rows, the evaluation rows and the observation
rows inside one deferred transaction, and reads the watermark first. The transaction's snapshot is
therefore fixed by the head, so every record folded is at or below the watermark the projection
stamps. Replacing that with separate reads would let a commit land between the head and the rows and
produce a projection whose watermark does not cover its evidence.

The aggregate a record was minted under
---------------------------------------
An `Evidence` row names the attempt it came from but not the verdict it rested on, and the strongest
state one record can establish depends on that verdict. The adapter joins each evidence row to the
evaluation of its attempt and passes the aggregate beside the record (`AcceptedEvidence`). When one
attempt carries more than one evaluation — a reviewed correction supersedes an earlier judgement
(I4.04) — the latest by `evaluated_at`, then by identifier, decides, so the fold input never depends
on row order.

One derived row, never a version
--------------------------------
A projection is derived state, so a changed payload replaces the row rather than adding a version:
the primary key is `(owner_id, journey_id, kind, key)` and the payload, the watermark and the
content hash move together. Two writes with the same content hash are one write — the second returns
the stored row with `written=False` — which is how a replay produces no second projection version. A
fold older than the stored watermark is refused with `STALE_VERSION` instead of rewinding the row,
and a row whose stored hash no longer describes its payload is a document failure rather than a
served projection.

What this adapter does not do
-----------------------------
It does not read a clock, fold a projection, choose the required objectives, mint an identifier or
write an evidence record: the caller supplies the projection and the commit instant. It also does
not journal an `evaluation_accepted` milestone, so the watermark it reads is the scope's journal
head rather than a per-record sequence; that sequence arrives when the event is journaled outside
this card's scope.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime
from typing import Any, Final

from pydantic import ValidationError
from sqlalchemy import ColumnElement, Engine, Row, Select, func, insert, select, update
from sqlalchemy.engine import RowMapping

from roleward.adapters.persistence.sqlite.metadata import EVENTS, PROJECTIONS, RECORDS
from roleward.adapters.persistence.sqlite.store import (
    _RECORD_SELECT,  # pyright: ignore[reportPrivateUsage]
    _decode_record,  # pyright: ignore[reportPrivateUsage]
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _parse_timestamp,  # pyright: ignore[reportPrivateUsage]
    _scope_filter,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.assessment import Evaluation, EventWatermark, Observation
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome
from roleward.engine.contracts.evidence import Evidence, EvidenceScope
from roleward.engine.contracts.ids import AttemptId, SkillId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.evidence import (
    SKILL_STATE_PROJECTION_KIND,
    AcceptedEvidence,
    ProjectionRecords,
    ProjectionWrite,
    SkillStateProjection,
    StoredProjection,
)

#: Columns one stored projection read selects, written out so a metadata change cannot widen them.
_PROJECTION_SELECT: Final = select(
    PROJECTIONS.c.watermark,
    PROJECTIONS.c.payload,
    PROJECTIONS.c.content_hash,
    PROJECTIONS.c.updated_at,
)

#: Safe text a stored projection row that is not the projection its key names carries.
INVALID_PROJECTION_MESSAGE: Final[str] = (
    "the stored projection payload is not the skill projection its key names, so it cannot be read "
    "as derived state"
)

#: Safe text a stored projection whose hash no longer describes its payload carries.
PROJECTION_HASH_MESSAGE: Final[str] = (
    "the stored projection content hash does not describe its stored payload, so the row was "
    "changed outside the projection port"
)

#: Safe text a stored projection whose watermark column and payload disagree carries.
PROJECTION_WATERMARK_MESSAGE: Final[str] = (
    "the stored projection watermark column and its payload disagree, so neither can be trusted as "
    "the journal head this projection was built through"
)


class SqliteProjectionStore:
    """`SkillProjectionStore` over the 0005 `projections`, `records` and `events` tables.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock, no identifier factory and no transaction
    outside the short read and write ones its methods open.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0005.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine every statement runs on.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine

    def projection_records(
        self, scope: Scope, skill_id: SkillId, projection_scope: EvidenceScope
    ) -> ProjectionRecords:
        """Read one skill's accepted records at one scope, with the watermark they were read at.

        Args:
            scope: Journey-scoped authorisation; its owner and journey filter every statement.
            skill_id: Canonical skill whose evidence and observations are returned.
            projection_scope: Stated scope of the claim; evidence gathered for another scope is not
                returned, because IDD §5.2 lets a state stand only at the scope it was gathered for.

        Returns:
            The journal head and the fold inputs, all read inside one transaction and ordered by
            identifier so a rebuild is deterministic.

        Raises:
            ValueError: If the scope names no journey; a projection belongs to one journey.
            InvalidDocumentFailure: If a stored record no longer decodes as its contract, or the
                journal head is not a non-negative integer.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            # The head is read first so the transaction's snapshot is fixed by it: every record read
            # below was committed at or below the watermark the projection will claim.
            head = connection.execute(_watermark_statement(scope)).one()
            evidence_rows = connection.execute(_record_statement(scope, RecordType.EVIDENCE)).all()
            evaluation_rows = connection.execute(
                _record_statement(scope, RecordType.EVALUATION)
            ).all()
            observation_rows = connection.execute(
                _record_statement(scope, RecordType.OBSERVATION)
            ).all()
        watermark = _require_watermark(head[0])
        aggregates = _aggregates_by_attempt(evaluation_rows)
        accepted: list[AcceptedEvidence] = []
        for row in evidence_rows:
            evidence = _require_payload(_decode_record(row), Evidence)
            if evidence.skill_id != skill_id or evidence.scope != projection_scope:
                continue
            aggregate = None if evidence.attempt_id is None else aggregates.get(evidence.attempt_id)
            accepted.append(AcceptedEvidence(evidence=evidence, aggregate=aggregate))
        observations = tuple(
            observation
            for observation in (
                _require_payload(_decode_record(row), Observation) for row in observation_rows
            )
            if observation.skill_id == skill_id
        )
        return ProjectionRecords(
            watermark=watermark,
            evidence=tuple(sorted(accepted, key=_evidence_id)),
            observations=tuple(sorted(observations, key=lambda item: item.id)),
        )

    def stored_projection(
        self, scope: Scope, skill_id: SkillId, projection_scope: EvidenceScope
    ) -> StoredProjection | None:
        """Read the projection filed for one skill at one scope, if any.

        Args:
            scope: Journey-scoped authorisation. A foreign journey holds no row of this owner, so it
                reads exactly like a scope that holds none.
            skill_id: Canonical skill the projection reports.
            projection_scope: Stated scope of the claim.

        Returns:
            The stored projection with its re-verified hash and update instant, or `None` when this
            scope holds no projection for the key.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored payload no longer decodes as a skill projection,
                names another skill or scope than its key, or disagrees with its stored hash.
        """
        _require_journey_scope(scope)
        statement = _stored_statement(scope, skill_id, projection_scope)
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return _stored_projection(row, skill_id=skill_id, projection_scope=projection_scope)

    def store_projection(
        self, scope: Scope, projection: SkillStateProjection, *, stored_at: datetime
    ) -> ProjectionWrite:
        """File one folded projection under its skill and scope, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            projection: The folded projection; its own fields supply the watermark and payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An existing row with the same content
            hash is returned unchanged, so replaying an accepted evaluation writes no projection
            version and does not touch `updated_at`.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have; the insert's
                foreign key would prove only that the journey exists.
            ConflictFailure: `STALE_VERSION` if the stored row was built at a newer watermark than
                this fold; derived state never moves back to an older journal head.
            InvalidDocumentFailure: If the row already stored cannot be decoded while comparing.
        """
        _require_journey_scope(scope)
        state = projection.as_state()
        content_hash = projection.content_hash
        updated_at_text = _timestamp_text(stored_at)
        key = _projection_key(projection.skill_id, projection.scope)
        with write_transaction(self._engine) as connection:
            if not _journey_in_scope(connection, scope):
                # The journey exists for another owner, or not at all; both are the same not-found
                # a scoped read raises (D-06).
                raise NotFoundFailure()
            row = (
                connection.execute(_PROJECTION_SELECT.where(*_projection_key_filter(scope, key)))
                .mappings()
                .one_or_none()
            )
            if row is not None:
                stored = _stored_projection(
                    row, skill_id=projection.skill_id, projection_scope=projection.scope
                )
                if stored.content_hash == content_hash:
                    # Identical derived state: no second version and no `updated_at` change.
                    return ProjectionWrite(stored=stored, written=False)
                _require_watermark_not_older(projection.watermark, stored.projection.watermark)
                connection.execute(
                    update(PROJECTIONS)
                    .where(*_projection_key_filter(scope, key))
                    .values(
                        watermark=projection.watermark,
                        payload=state,
                        content_hash=content_hash,
                        updated_at=updated_at_text,
                    )
                )
                return ProjectionWrite(
                    stored=_written_projection(projection, content_hash, updated_at_text),
                    written=True,
                )
            connection.execute(
                insert(PROJECTIONS).values(
                    owner_id=scope.owner_id,
                    journey_id=scope.journey_id,
                    kind=SKILL_STATE_PROJECTION_KIND,
                    key=key,
                    watermark=projection.watermark,
                    payload=state,
                    content_hash=content_hash,
                    updated_at=updated_at_text,
                )
            )
            return ProjectionWrite(
                stored=_written_projection(projection, content_hash, updated_at_text),
                written=True,
            )


def _projection_key(skill_id: SkillId, projection_scope: EvidenceScope) -> str:
    """Build the page key one skill-scope projection is filed under.

    Args:
        skill_id: Canonical skill the projection reports.
        projection_scope: Stated scope of the claim; free text, so it is encoded rather than joined.

    Returns:
        The canonical JSON object of the two values, which is injective, stable across processes
        and readable by an operator looking at the row. A `|`-joined string would be ambiguous,
        because a scope may contain the separator, and a hash would hide what the row is about.
    """
    return json.dumps(
        {"scope": projection_scope, "skill_id": skill_id},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _projection_key_filter(scope: Scope, key: str) -> tuple[ColumnElement[bool], ...]:
    """Build the predicates addressing one projection row of one scope.

    Args:
        scope: Journey-scoped authorisation; both columns are part of the primary key.
        key: Page key `_projection_key` built for the skill and scope.

    Returns:
        The owner, journey, kind and key predicates, in key order.
    """
    return (
        PROJECTIONS.c.owner_id == scope.owner_id,
        PROJECTIONS.c.journey_id == scope.journey_id,
        PROJECTIONS.c.kind == SKILL_STATE_PROJECTION_KIND,
        PROJECTIONS.c.key == key,
    )


def _stored_statement(
    scope: Scope, skill_id: SkillId, projection_scope: EvidenceScope
) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads one skill-scope projection row.

    Args:
        scope: Journey-scoped authorisation.
        skill_id: Canonical skill the projection reports.
        projection_scope: Stated scope of the claim.

    Returns:
        The projection select restricted to that row, so a foreign journey reads no row at all.
    """
    return _PROJECTION_SELECT.where(
        *_projection_key_filter(scope, _projection_key(skill_id, projection_scope))
    )


def _watermark_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads the journal head of one scope.

    Args:
        scope: Journey-scoped authorisation.

    Returns:
        A one-row select of `COALESCE(MAX(event_seq), 0)`, so a scope with no event still answers
        with the documented empty-journal watermark instead of `NULL`.
    """
    return select(func.coalesce(func.max(EVENTS.c.event_seq), 0)).where(
        EVENTS.c.owner_id == scope.owner_id,
        EVENTS.c.journey_id == scope.journey_id,
    )


def _record_statement(scope: Scope, record_type: RecordType) -> Select[*tuple[Any, ...]]:
    """Build the statement that lists the current records of one type in one scope.

    Args:
        scope: Journey-scoped authorisation.
        record_type: Registered record type to list.

    Returns:
        The store's own record select restricted to the scope, the type and the current versions,
        ordered by identifier so two reads of one state return the same rows in the same order.
    """
    return _RECORD_SELECT.where(
        *_scope_filter(scope),
        RECORDS.c.record_type == record_type.value,
        RECORDS.c.superseded_by.is_(None),
    ).order_by(RECORDS.c.record_id)


def _aggregates_by_attempt(rows: Iterable[Row[Any]]) -> dict[AttemptId, RubricOutcome]:
    """Index the aggregate each attempt's latest evaluation published.

    Args:
        rows: Selected evaluation rows of one scope, in identifier order.

    Returns:
        Attempt identifier to its aggregate. When one attempt carries more than one evaluation — a
        reviewed correction supersedes an earlier judgement (I4.04) — the latest `evaluated_at`
        wins, with the identifier as the tie-break, so the fold input never depends on row order.

    Raises:
        InvalidDocumentFailure: If a stored evaluation row does not decode as one.
    """
    latest: dict[AttemptId, Evaluation] = {}
    for row in rows:
        evaluation = _require_payload(_decode_record(row), Evaluation)
        current = latest.get(evaluation.attempt_id)
        if current is None or (evaluation.evaluated_at, evaluation.id) > (
            current.evaluated_at,
            current.id,
        ):
            latest[evaluation.attempt_id] = evaluation
    return {attempt_id: evaluation.aggregate for attempt_id, evaluation in latest.items()}


def _stored_projection(
    row: RowMapping, *, skill_id: SkillId, projection_scope: EvidenceScope
) -> StoredProjection:
    """Decode one stored projection row and prove it is the projection its key names.

    Args:
        row: Mapping row of the projection select.
        skill_id: Canonical skill the key names.
        projection_scope: Stated scope the key names.

    Returns:
        The decoded projection, its verified hash and its update instant.

    Raises:
        InvalidDocumentFailure: If the payload does not decode, names another skill or scope, its
            hash does not describe it, or its watermark disagrees with the stored column.
    """
    payload = row.payload
    try:
        projection = SkillStateProjection.model_validate(payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_PROJECTION_MESSAGE, field="payload") from error
    if projection.skill_id != skill_id or projection.scope != projection_scope:
        raise InvalidDocumentFailure(INVALID_PROJECTION_MESSAGE, field="payload")
    stored_hash = _require_text(row.content_hash, field="content_hash")
    if projection.content_hash != stored_hash:
        raise InvalidDocumentFailure(PROJECTION_HASH_MESSAGE, field="content_hash")
    watermark = _require_watermark(row.watermark)
    if projection.watermark != watermark:
        raise InvalidDocumentFailure(PROJECTION_WATERMARK_MESSAGE, field="watermark")
    return StoredProjection(
        projection=projection,
        content_hash=stored_hash,
        updated_at=_parse_timestamp(row.updated_at, field="updated_at", record_id=None),
    )


def _written_projection(
    projection: SkillStateProjection, content_hash: str, updated_at_text: str
) -> StoredProjection:
    """Build the stored value of a row this call just wrote.

    Args:
        projection: Projection written.
        content_hash: Digest of the payload as it was stored.
        updated_at_text: Stored ISO-8601 UTC text of the write instant.

    Returns:
        The stored projection with the instant parsed back to the timezone-aware value a read
        returns, so a caller comparing a write with a later read compares equal values.
    """
    return StoredProjection(
        projection=projection,
        content_hash=content_hash,
        updated_at=_parse_timestamp(updated_at_text, field="updated_at", record_id=None),
    )


def _require_payload[ModelT: StrictModel](
    record: StoredRecord[StrictModel], model: type[ModelT]
) -> ModelT:
    """Narrow one decoded record payload to the contract model its type registered.

    Args:
        record: Decoded record; the store already decoded the payload through its registered model.
        model: Contract model the caller needs.

    Returns:
        The payload as that model.

    Raises:
        InvalidDocumentFailure: If the payload is another model, which would mean the record type
            and the payload disagree.
    """
    payload = record.payload
    if not isinstance(payload, model):
        raise InvalidDocumentFailure(
            "a stored record of this type did not decode as the contract it is registered for, so "
            "the projection cannot fold it",
            record_id=record.record_id,
            field="payload",
        )
    return payload


def _require_watermark(value: object) -> EventWatermark:
    """Narrow one stored watermark column to the contract's non-negative integer.

    Args:
        value: Raw `projections.watermark` or aggregate value.

    Returns:
        The watermark as a plain integer, which `EventWatermark` accepts.

    Raises:
        InvalidDocumentFailure: If the value is not an integer or is negative. `bool` is an `int`
            subclass and is refused explicitly, because `true` is not a journal sequence.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidDocumentFailure(
            "a stored projection watermark is not a non-negative event sequence, so the journal "
            "head it claims cannot be trusted",
            field="watermark",
        )
    return value


def _require_text(value: object, *, field: str) -> str:
    """Narrow one stored text column, or refuse the row.

    Args:
        value: Raw column value.
        field: Column name reported in the failure.

    Returns:
        The stored text unchanged.

    Raises:
        InvalidDocumentFailure: If the value is not text or is blank.
    """
    if not isinstance(value, str) or not value.strip():
        raise InvalidDocumentFailure(
            f"the stored {field} is not usable text, so the projection row cannot be decoded",
            field=field,
        )
    return value


def _require_watermark_not_older(
    new_watermark: EventWatermark, stored_watermark: EventWatermark
) -> None:
    """Refuse a fold older than the row it would replace.

    Args:
        new_watermark: Watermark of the projection about to be stored.
        stored_watermark: Watermark of the row already stored.

    Raises:
        ConflictFailure: `STALE_VERSION` when the stored row covers a newer journal head. A derived
            row that moved backwards would serve an older state as the current one; a repair rebuild
            at an older watermark is a separate, explicit operation.
    """
    if new_watermark < stored_watermark:
        raise ConflictFailure(
            ErrorCode.STALE_VERSION,
            f"the stored skill projection was built at watermark {stored_watermark} and this fold "
            f"covers watermark {new_watermark}; a derived projection never moves back to an older "
            "journal head.",
            retryable=False,
        )


def _evidence_id(accepted: AcceptedEvidence) -> str:
    """Return the identifier one accepted record is ordered by.

    Args:
        accepted: Fold input.

    Returns:
        The evidence record's identifier, so a set of inputs folds in one order.
    """
    return accepted.evidence.id


def _require_journey_scope(scope: Scope) -> None:
    """Refuse an owner-scoped request, which no projection row can answer.

    Args:
        scope: Authorisation scope the call was made under.

    Raises:
        ValueError: If the scope names no journey. The `projections` table's `journey_id` is part of
            its primary key and `NOT NULL`, so an owner-scoped projection does not exist and reading
            one as if it might would invent a row shape.
    """
    if scope.journey_id is None:
        raise ValueError(
            "a skill projection belongs to one journey; an owner-scoped Scope has no projection "
            "row to read or write."
        )
