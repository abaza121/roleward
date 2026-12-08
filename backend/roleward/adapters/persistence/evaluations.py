"""The assessment replay guard over SQLite: one key, one stored evaluation.

`assess_attempt` commits its `Evaluation` through the record store, which is the repository's
authoritative evidence path, but the registered payload also carries a replay key and the engine has
no receipt port for it yet (`roleward.engine.runtime.assessment` records that as X.10's gap). This
adapter closes that gap beside the record write rather than inside it:

* `stored_receipt` reads the evaluation a key already committed, scope-filtered on its own
  `idempotency_keys` row and on the operation run that row names, so a foreign key is the same
  `None` an unused key returns.
* `commit_receipt` files the pointer to the freshly committed evaluation under the key, in one
  `BEGIN IMMEDIATE` transaction with its operation-run row.

The evaluation row itself is written by the caller before this receipt is filed, because the engine
runtime owns that write and this card may not edit it. The receipt therefore records a pointer to a
authoritative record rather than a second copy of it, and a retry reads the evaluation back
through the record store. A crash between the two writes leaves an evaluation with no receipt; the
retry then runs the assessment again and files the receipt for the evaluation it commits, so no
evaluation identifier is invented twice and no stored row is rewritten. That window is stated here
because it is the one consequence of keeping the engine's commit where it is.

The receipt document lives in `operation_runs.input_versions`, the row's receipt carrier, exactly as
`SqlitePlanApprovalStore` files its approval receipt: the three documented groups plus one
`evaluation` group naming the key's request hash and the committed evaluation identifier.

The judgement and the observations it names are one transaction
--------------------------------------------------------------
`RecordStore` has `read`, `list` and `put` only, so two `put` calls would be two transactions and a
failure between them would leave a judgement whose `observation_ids` name rows nobody stored. This
adapter therefore implements the engine's `EvaluationCommitStore` too:

* `live_suspected_observations` reads the suspected observations of one scope about a set of skills,
  through the store's own row decoder, so every candidate it returns was already hash-verified.
* `commit_evaluation` writes the judgement, the suspected observations it mints and the suspicions a
  `met` aggregate resolves in one `BEGIN IMMEDIATE` transaction, reusing `write_record_version` (the
  store's own row-writing body) rather than restating the version, supersession, scope or encoding
  rules. Nothing here is a second codec: a payload is encoded, hashed and hashed back by the store.

A resolution is a compare-and-set, not an overwrite: each resolved row is written with the version
its candidate read returned, so a concurrent assessment that already retired the same suspicion is a
`STALE_VERSION` rather than a silently lost write. No path here confirms an observation.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, cast

from sqlalchemy import Connection, Engine, Select, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.commit import (
    IdempotencyConflictFailure,
    _receipt_mismatch,  # pyright: ignore[reportPrivateUsage]
    _require_text,  # pyright: ignore[reportPrivateUsage]
    _stored_key,  # pyright: ignore[reportPrivateUsage]
    _StoredKey,  # pyright: ignore[reportPrivateUsage]
)
from roleward.adapters.persistence.sqlite.metadata import (
    IDEMPOTENCY_KEYS,
    OPERATION_RUNS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    _RECORD_SELECT,  # pyright: ignore[reportPrivateUsage]
    _decode_record,  # pyright: ignore[reportPrivateUsage]
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _scope_filter,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,  # pyright: ignore[reportPrivateUsage]
    write_record_version,
    write_transaction,
)
from roleward.engine.contracts.assessment import Evaluation, Observation, ObservationStatus
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import EvaluationId, ObservationId, RunId, SkillId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
    payload_content_hash,
)
from roleward.engine.runtime.assessment import (
    FIRST_EVALUATION_VERSION,
    CommittedEvaluation,
    EvaluationCommit,
    StoredObservation,
)

#: Group name the evaluation receipt occupies inside `operation_runs.input_versions`.
EVALUATION_RECEIPT_KEY: Final[str] = "evaluation"

#: Fixed text a stored evaluation receipt that no longer matches its key carries.
EVALUATION_RECEIPT_MISMATCH_MESSAGE: Final[str] = (
    "the stored evaluation receipt does not name the judgement its replay key committed, so the "
    "stored row was changed outside the assessment store"
)


@dataclass(frozen=True, slots=True)
class EvaluationReceipt:
    """The replay guard's pointer to one committed evaluation.

    Attributes:
        operation: Registered operation name the key belongs to.
        replay_key: Caller-supplied replay key the judgement was recorded under.
        request_hash: Digest of the request the key is bound to.
        run_id: `run:<uuid7>` identifier of the run that filed the receipt.
        evaluation_id: `evaluation:<uuid7>` judgement the key committed.
        committed_at: Instant the receipt was filed, timezone-aware.
    """

    operation: str
    replay_key: str
    request_hash: str
    run_id: RunId
    evaluation_id: EvaluationId
    committed_at: datetime


@dataclass(frozen=True, slots=True)
class EvaluationReceiptCommit:
    """One receipt about to be filed, prepared before its transaction opens.

    Attributes:
        operation: Registered operation name the key belongs to.
        replay_key: Caller-supplied replay key the judgement was recorded under.
        request_hash: Digest of the request the key is bound to.
        run_id: `run:<uuid7>` identifier of the run filing the receipt.
        evaluation_id: `evaluation:<uuid7>` judgement the key committed.
        started_at: When the assessment started, timezone-aware.
        finished_at: When the receipt was filed, timezone-aware.
    """

    operation: str
    replay_key: str
    request_hash: str
    run_id: RunId
    evaluation_id: EvaluationId
    started_at: datetime
    finished_at: datetime

    def __post_init__(self) -> None:
        """Refuse a receipt that could not describe one committed judgement.

        Raises:
            ValueError: If a name or key is blank, a timestamp is naive, or the attempt ends before
                it started. Each case is a composition defect, not a learner outcome.
        """
        if not self.operation.strip() or not self.replay_key.strip():
            raise ValueError("an evaluation receipt names its operation and replay key")
        if self.started_at.utcoffset() is None or self.finished_at.utcoffset() is None:
            raise ValueError("an evaluation receipt records timezone-aware instants")
        if self.finished_at < self.started_at:
            raise ValueError("an evaluation receipt cannot finish before it started")


class SqliteEvaluationStore:
    """The assessment replay guard over `idempotency_keys` and `operation_runs`."""

    def __init__(self, engine: Engine) -> None:
        """Bind the receipt store to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`.
        """
        self._engine = engine

    def stored_receipt(
        self, scope: Scope, operation: str, replay_key: str
    ) -> EvaluationReceipt | None:
        """Read the evaluation one replay key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to; the lookup is filtered on it.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The stored receipt, or `None` when this key has not committed in the scope yet.

        Raises:
            InvalidDocumentFailure: If the stored receipt no longer matches its response hash.
        """
        with read_transaction(self._engine) as connection:
            stored = _stored_key(connection, scope, operation, replay_key)
            if stored is None:
                return None
            return _stored_receipt(connection, scope, stored, operation)

    def commit_receipt(self, scope: Scope, request: EvaluationReceiptCommit) -> EvaluationReceipt:
        """File one receipt under its replay key, idempotently.

        Args:
            scope: Owner and journey the receipt is scoped to.
            request: The receipt to file.

        Returns:
            The filed receipt, or the identical stored one when this key and request already
            committed.

        Raises:
            IdempotencyConflictFailure: `IDEMPOTENCY_CONFLICT` when the key committed a different
                request; nothing is written.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If a stored receipt no longer matches its response hash.
        """
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            stored = _stored_key(connection, scope, request.operation, request.replay_key)
            if stored is not None:
                if stored.request_hash != request.request_hash:
                    raise IdempotencyConflictFailure(operation=request.operation)
                return _stored_receipt(connection, scope, stored, request.operation)
            receipt = EvaluationReceipt(
                operation=request.operation,
                replay_key=request.replay_key,
                request_hash=request.request_hash,
                run_id=request.run_id,
                evaluation_id=request.evaluation_id,
                committed_at=request.finished_at,
            )
            _insert_receipt(connection, scope, request, receipt)
        return receipt

    def live_suspected_observations(
        self, scope: Scope, skill_ids: Collection[SkillId]
    ) -> tuple[StoredObservation, ...]:
        """Read the suspected observations of one scope about a set of skills, with versions.

        Args:
            scope: Owner and journey the observations must be visible in; every predicate is
                applied inside the statement, so a foreign row is not read at all.
            skill_ids: Canonical skills a `met` assessment may resolve. A row naming another skill,
                a concept only, or no skill is not a candidate.

        Returns:
            The suspected records with their current versions, in identifier order. Empty when the
            scope holds none, or when `skill_ids` is empty.

        Raises:
            InvalidDocumentFailure: If a stored payload is not an `Observation`, or its content hash
                no longer describes it. The store's own decoder raises that, so a candidate this
                method returns was already hash-verified.
        """
        if not skill_ids:
            return ()
        with read_transaction(self._engine) as connection:
            rows = connection.execute(_observation_statement(scope)).all()
            candidates: list[StoredObservation] = []
            for row in rows:
                stored = _decode_record(row)
                payload = stored.payload
                if not isinstance(payload, Observation):
                    raise InvalidDocumentFailure(
                        "a stored observation row did not decode as an observation record",
                        record_id=stored.record_id,
                        field="payload",
                    )
                if payload.status is not ObservationStatus.SUSPECTED:
                    continue
                if payload.skill_id is None or payload.skill_id not in skill_ids:
                    continue
                candidates.append(_StoredSuspicion(observation=payload, version=stored.version))
        return tuple(candidates)

    def commit_evaluation(self, scope: Scope, request: EvaluationCommit) -> CommittedEvaluation:
        """Write one judgement, its observations and its resolutions in one transaction.

        The order inside the one `BEGIN IMMEDIATE` is the resolutions, then the observations this
        judgement minted, then the judgement itself, then the read-back that proves what landed.
        A judgement therefore never becomes readable before the rows it names. Any failure rolls
        the whole transaction back, so a failed observation write leaves no evaluation and a failed
        evaluation leaves no observation.

        Args:
            scope: Owner and journey every row is scoped to; the scope columns come from here.
            request: The prepared judgement, the suspected observations it mints and the suspicions
                it resolves, each with the version this commit expects.

        Returns:
            The stored records, read back through the store's own decoder so every payload's
            content hash was recomputed and matched.

        Raises:
            ConflictFailure: `STALE_VERSION` when a resolved observation moved since it was read,
                or when an identifier this commit creates already exists. Nothing is written either
                way.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If a row cannot be stored as, or read back as, its contract.
            ValueError: If the request is malformed; a caller defect, not a learner outcome.
        """
        if type(request) is not EvaluationCommit:
            raise ValueError("commit_evaluation needs one EvaluationCommit")
        with write_transaction(self._engine) as connection:
            for resolved in request.resolved:
                version = write_record_version(
                    connection,
                    scope,
                    resolved.id,
                    resolved,
                    created_at=request.evaluation.evaluated_at,
                    expected_version=request.expected_versions[resolved.id],
                )
                if version < 2:
                    raise InvalidDocumentFailure(
                        "a resolution wrote a first version of a record that already had one",
                        record_id=resolved.id,
                        field="version",
                    )
            for observation in request.observations:
                created = write_record_version(
                    connection,
                    scope,
                    observation.id,
                    observation,
                    created_at=request.evaluation.evaluated_at,
                    expected_version=None,
                )
                if created != FIRST_EVALUATION_VERSION:
                    raise InvalidDocumentFailure(
                        "a minted observation is not the first version of its own identifier",
                        record_id=observation.id,
                        field="version",
                    )
            written = write_record_version(
                connection,
                scope,
                request.evaluation.id,
                request.evaluation,
                created_at=request.evaluation.evaluated_at,
                expected_version=None,
            )
            if written != FIRST_EVALUATION_VERSION:
                raise InvalidDocumentFailure(
                    "the committed evaluation is not the first version of its own identifier",
                    record_id=request.evaluation.id,
                    field="version",
                )
            # The read-back runs under the same write lock, so what it returns is exactly what this
            # transaction wrote rather than a row a later writer replaced.
            stored_evaluation = _require_evaluation(
                connection, scope, request.evaluation.id, expected=request.evaluation
            )
            stored_observations = tuple(
                _require_observation(connection, scope, observation.id, expected=observation)
                for observation in request.observations
            )
            stored_resolved = tuple(
                _require_observation(connection, scope, resolved.id, expected=resolved)
                for resolved in request.resolved
            )
        return CommittedEvaluation(
            evaluation=stored_evaluation,
            observations=stored_observations,
            resolved=stored_resolved,
        )


@dataclass(frozen=True, slots=True)
class _StoredSuspicion:
    """One live suspected observation with the record version it currently stands at.

    A private carrier: the engine reads it through the `StoredObservation` protocol, so it never
    depends on this class. The version is what makes a resolution a compare-and-set.

    Attributes:
        observation: The stored suspected observation.
        version: Record version the row currently stands at.
    """

    observation: Observation
    version: RecordVersion


def _observation_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the current-version observation read of one scope.

    Args:
        scope: Owner and optional journey the statement is filtered on.

    Returns:
        A statement selecting the columns `_decode_record` decodes, for the current version of
        every observation row in the scope, in identifier order so a read is deterministic.
    """
    return _RECORD_SELECT.where(
        *_scope_filter(scope),
        RECORDS.c.record_type == RecordType.OBSERVATION.value,
        RECORDS.c.superseded_by.is_(None),
    ).order_by(RECORDS.c.record_id)


def _require_evaluation(
    connection: Connection, scope: Scope, evaluation_id: EvaluationId, *, expected: Evaluation
) -> Evaluation:
    """Read one just-written judgement back and prove it is the record that was written.

    Args:
        connection: Connection inside the commit's write transaction.
        scope: Owner and optional journey the row must be visible in.
        evaluation_id: `evaluation:<uuid7>` identifier the commit wrote.
        expected: The payload the commit asked to store.

    Returns:
        The stored evaluation, hash-verified by the store's decoder.

    Raises:
        InvalidDocumentFailure: If the row is not visible, is not an `Evaluation`, or differs from
            the payload written. Each case is a stored-content defect, not a learner outcome.
    """
    stored = _read_written(connection, scope, evaluation_id)
    payload = stored.payload
    if stored.record_type is not RecordType.EVALUATION or not isinstance(payload, Evaluation):
        raise InvalidDocumentFailure(
            "the evaluation row does not read back as an Evaluation record",
            record_id=evaluation_id,
            field="payload",
        )
    if payload != expected:
        raise InvalidDocumentFailure(
            "the stored evaluation differs from the payload the commit accepted",
            record_id=evaluation_id,
            field="aggregate",
        )
    return payload


def _require_observation(
    connection: Connection, scope: Scope, observation_id: ObservationId, *, expected: Observation
) -> Observation:
    """Read one just-written observation back and prove it is the record that was written.

    Args:
        connection: Connection inside the commit's write transaction.
        scope: Owner and optional journey the row must be visible in.
        observation_id: `observation:<uuid7>` identifier the commit wrote.
        expected: The payload the commit asked to store.

    Returns:
        The stored observation, hash-verified by the store's decoder.

    Raises:
        InvalidDocumentFailure: If the row is not visible, is not an `Observation`, or differs from
            the payload written.
    """
    stored = _read_written(connection, scope, observation_id)
    payload = stored.payload
    if stored.record_type is not RecordType.OBSERVATION or not isinstance(payload, Observation):
        raise InvalidDocumentFailure(
            "the observation row does not read back as an Observation record",
            record_id=observation_id,
            field="payload",
        )
    if payload != expected:
        raise InvalidDocumentFailure(
            "the stored observation differs from the payload the commit accepted",
            record_id=observation_id,
            field="status",
        )
    return payload


def _read_written(
    connection: Connection, scope: Scope, record_id: str
) -> StoredRecord[StrictModel]:
    """Read the current version of one record inside the caller's write transaction.

    Args:
        connection: Connection inside the commit's write transaction.
        scope: Owner and optional journey the row must be visible in.
        record_id: Identifier the commit just wrote.

    Returns:
        The decoded, hash-verified record.

    Raises:
        InvalidDocumentFailure: If the row is not visible, which the commit's own write makes a
            defect rather than an absence a caller caused.
    """
    statement = _RECORD_SELECT.where(
        *_scope_filter(scope), RECORDS.c.record_id == record_id
    ).order_by(RECORDS.c.version.desc())
    row = connection.execute(statement).first()
    if row is None:
        raise InvalidDocumentFailure(
            "a record the commit just wrote is not visible inside its own transaction",
            record_id=record_id,
            field="version",
        )
    return _decode_record(row)


def evaluation_request_document(
    *, scope: Scope, operation: str, attempt_id: str, replay_key: str
) -> dict[str, object]:
    """Build the canonical document one assessment request hash covers.

    Args:
        scope: Owner and journey the assessment runs in.
        operation: Registered operation name.
        attempt_id: `attempt:<uuid7>` identifier the assessment judges.
        replay_key: Caller-supplied replay key.

    Returns:
        A JSON-shaped mapping of the facts that decide which judgement a key names, so the same key
        with another attempt is a conflict rather than a replay.
    """
    return {
        "owner_id": scope.owner_id,
        "journey_id": scope.journey_id,
        "operation": operation,
        "attempt_id": attempt_id,
        "replay_key": replay_key,
    }


def evaluation_receipt_document(receipt: EvaluationReceipt) -> dict[str, object]:
    """Build the JSON document one stored receipt is rebuilt from.

    Args:
        receipt: The receipt to encode.

    Returns:
        The receipt's stable values, canonically encodable.
    """
    return {
        "run_id": receipt.run_id,
        "evaluation_id": receipt.evaluation_id,
        "request_hash": receipt.request_hash,
    }


def evaluation_response_hash(operation: str, receipt: EvaluationReceipt) -> str:
    """Return the response hash one receipt row stores.

    Args:
        operation: Registered operation name the receipt belongs to.
        receipt: The receipt to hash.

    Returns:
        SHA-256 over the canonical document naming the operation and the receipt.
    """
    return payload_content_hash(
        {
            "operation": operation,
            "receipt": evaluation_receipt_document(receipt),
            "request_hash": receipt.request_hash,
        }
    )


def _stored_receipt(
    connection: Connection, scope: Scope, stored: _StoredKey, operation: str
) -> EvaluationReceipt:
    """Rebuild one stored receipt from its run row and verify its response hash.

    Args:
        connection: Connection the read runs on; nothing here writes.
        scope: Owner and optional journey the receipt is bound to.
        stored: The idempotency row the key names.
        operation: Registered operation name the key belongs to.

    Returns:
        The receipt the original commit returned.

    Raises:
        InvalidDocumentFailure: If the run is not visible, its receipt group is malformed, the
            receipt does not match the stored response hash, or the run belongs to another
            operation.
    """
    statement = select(OPERATION_RUNS.c.operation, OPERATION_RUNS.c.input_versions).where(
        OPERATION_RUNS.c.run_id == stored.run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    )
    if scope.journey_id is not None:
        statement = statement.where(OPERATION_RUNS.c.journey_id == scope.journey_id)
    row = connection.execute(statement).one_or_none()
    if row is None:
        raise _receipt_mismatch(field="run_id")
    stored_operation = _require_text(row[0], field="operation")
    if stored_operation != operation:
        raise _receipt_mismatch(field="operation")
    document = row[1]
    if not isinstance(document, Mapping):
        raise _receipt_mismatch(field="input_versions")
    group = cast("Mapping[object, object]", document).get(EVALUATION_RECEIPT_KEY)
    if not isinstance(group, Mapping):
        raise _receipt_mismatch(field="input_versions")
    decoded = cast("Mapping[object, object]", group)
    request_hash = _require_text(decoded.get("request_hash"), field="request_hash")
    evaluation_id = _require_text(decoded.get("evaluation_id"), field="record_id")
    if stored.request_hash != request_hash:
        raise _receipt_mismatch(field="request_hash")
    receipt = EvaluationReceipt(
        operation=operation,
        replay_key=_require_text(decoded.get("key"), field="field"),
        request_hash=request_hash,
        run_id=stored.run_id,
        evaluation_id=evaluation_id,
        committed_at=_committed_at(connection, stored.run_id, scope),
    )
    if stored.response_hash != evaluation_response_hash(operation, receipt):
        raise _receipt_mismatch(field="response_hash")
    return receipt


def _committed_at(connection: Connection, run_id: str, scope: Scope) -> datetime:
    """Read the finished instant of one receipt run inside the caller's scope.

    Args:
        connection: Connection the read runs on.
        run_id: Run identifier the receipt names.
        scope: Owner and optional journey the run belongs to.

    Returns:
        The run's `finished_at` instant, timezone-aware.

    Raises:
        InvalidDocumentFailure: If the row is missing or its timestamp cannot be parsed.
    """
    from roleward.adapters.persistence.sqlite.store import _parse_timestamp  # pyright: ignore[reportPrivateUsage]

    statement = select(OPERATION_RUNS.c.finished_at).where(
        OPERATION_RUNS.c.run_id == run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    )
    if scope.journey_id is not None:
        statement = statement.where(OPERATION_RUNS.c.journey_id == scope.journey_id)
    value = connection.execute(statement).scalar_one_or_none()
    if not isinstance(value, str):
        raise _receipt_mismatch(field="finished_at")
    return _parse_timestamp(value, field="finished_at", record_id=run_id)


def _insert_receipt(
    connection: Connection,
    scope: Scope,
    request: EvaluationReceiptCommit,
    receipt: EvaluationReceipt,
) -> None:
    """Insert the completed run row and the idempotency row of one receipt.

    Args:
        connection: Connection inside the receipt's write transaction.
        scope: Owner and journey the rows are written from.
        request: The receipt being filed.
        receipt: The receipt value the rows describe.

    Raises:
        RuntimeError: If either insert is refused, which `BEGIN IMMEDIATE` plus the lookup above
            make impossible; it is reported as a defect rather than a domain outcome.
    """
    finished_at = _timestamp_text(request.finished_at)
    document: dict[str, object] = {
        "committed_versions": {request.evaluation_id: FIRST_EVALUATION_VERSION},
        "event_ids": [],
        "expected_versions": {},
        EVALUATION_RECEIPT_KEY: {
            "request_hash": request.request_hash,
            "evaluation_id": request.evaluation_id,
            "key": request.replay_key,
        },
    }
    payload_content_hash(document)
    try:
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=request.run_id,
                operation=request.operation,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                idempotency_key=request.replay_key,
                input_versions=document,
                status=OperationStatus.COMPLETE.value,
                started_at=_timestamp_text(request.started_at),
                finished_at=finished_at,
                attempt_count=1,
            )
        )
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=scope.owner_id,
                operation=request.operation,
                key=request.replay_key,
                request_hash=request.request_hash,
                run_id=request.run_id,
                response_hash=evaluation_response_hash(request.operation, receipt),
                created_at=finished_at,
            )
        )
    except IntegrityError as error:
        raise RuntimeError(
            "the evaluation receipt collided inside BEGIN IMMEDIATE; the write lock should have "
            "made the lookup above the only decision about this key"
        ) from error


def evaluation_receipt_mismatch(field: str) -> InvalidDocumentFailure:
    """Build the failure a stored receipt that no longer matches its key carries.

    Args:
        field: Stored column that failed the check, an allowlisted detail value.

    Returns:
        A document-integrity failure with the fixed safe message.
    """
    return InvalidDocumentFailure(EVALUATION_RECEIPT_MISMATCH_MESSAGE, field=field)
