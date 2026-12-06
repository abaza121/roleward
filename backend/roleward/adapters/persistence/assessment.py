"""SQLite persistence for immutable assessment attempts and their replay guard.

The engine needs four things from this adapter: the attempt one replay key already committed, the
highest attempt ordinal stored for one activity, an append-only commit of one new attempt together
with its replay guard, and one exact attempt read back. This adapter supplies exactly those behind
the runtime's `AttemptStore` protocol, so the engine holds no SQL and no driver (ADR-001).

What it reuses
--------------
`SqliteRecordStore` is the one authoritative record path: an attempt is an ordinary
`records` row of `RecordType.ATTEMPT`, so it is already scoped, canonically encoded and
hash-verified by the store, and `stored_attempt` delegates to it rather than decoding a payload a
second way. `write_record_version` is the store's own row-writing body, lifted out for a second
transaction owner, so writing the attempt here cannot drift from the version, supersession or scope
rules the store enforces. The `idempotency_keys` table X.04 created is the frozen replay guard; this
adapter reads and writes it inside the same transaction as the attempt.

One attempt, one insert
-----------------------
An attempt is immutable, so the only write this adapter performs is an insert of record version 1
under the attempt's own identifier, in the repository's one `BEGIN IMMEDIATE` transaction. There is
no update path, no delete path and no second version: a correction is a new `attempt:<uuid7>`
and the next ordinal. `write_record_version` is called with `expected_version=None`, and a
concurrent writer cannot intervene because the ordinal re-read, the insert and the replay guard all
run under the lock.

The replay guard's pointer column
---------------------------------
The frozen `idempotency_keys` row holds `request_hash`, `run_id` and `response_hash`. The operation
needs to find the attempt a key committed, and a digest cannot be reversed, so `response_hash` holds
the committed `attempt:<uuid7>` identifier here rather than a second digest. That is honest about
what the column is for — the guard's pointer to the result of the operation — and the attempt row's
own `records.content_hash` remains the digest that proves its payload was not changed. The request
digest is computed by the engine (`attempt_request_hash`) and stores no response text (D-06).

Numbering under the write lock
------------------------------
The runtime computes the next ordinal from `latest_attempt_number` and passes it as
`expected_attempt_number`. Inside the transaction the ordinal is read again from the stored attempt
payloads (`json_extract`, which the pinned SQLite build supports) and compared: a different
next free ordinal is the retryable `STALE_VERSION`, so two concurrent submissions can never both
claim attempt 2.

What this adapter does not do
-----------------------------
It does not read a clock, choose an ordinal, classify assistance, execute or fetch the submitted
text, or mint an identifier: the operation supplies the attempt, the digest, the run and the commit
instant. It also does not write an evaluation or an evidence record, so nothing here grades.
"""

from __future__ import annotations

from typing import Final

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Connection, Engine, func, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import IDEMPOTENCY_KEYS, RECORDS
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    _scope_filter,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_record_version,
    write_transaction,
)
from roleward.engine.contracts.assessment import Attempt
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import ActivityId, AttemptId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, RecordType, StoredRecord
from roleward.engine.runtime.assessment import (
    AttemptCommit,
    AttemptCommitResult,
    StoredSubmission,
)
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.operation_registry import SUBMIT_ATTEMPT

#: Adapter that proves the pointer a replay guard holds is a D-04 `attempt:<uuid7>` identifier.
_ATTEMPT_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(AttemptId)

#: Safe text a replay guard that names no attempt carries.
INVALID_RECEIPT_MESSAGE: Final[str] = (
    "the stored replay guard names no attempt identifier, so the submission it committed cannot be "
    "read back"
)

#: Safe text a stored record that is not an attempt carries.
INVALID_ATTEMPT_MESSAGE: Final[str] = (
    "the stored record is not one immutable attempt naming the identifier it was read by"
)

#: Safe text a stored attempt ordinal that is not one-based carries.
INVALID_ORDINAL_MESSAGE: Final[str] = (
    "a stored attempt ordinal is not a positive integer, so the next attempt number of this "
    "activity cannot be derived from the stored rows"
)

#: The columns one replay-guard read selects, written out so a metadata change cannot widen them.
_RECEIPT_SELECT: Final = select(
    IDEMPOTENCY_KEYS.c.request_hash,
    IDEMPOTENCY_KEYS.c.response_hash,
)


class SqliteAttemptStore:
    """`AttemptStore` over the 0005 `records` and `idempotency_keys` tables.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock, no identifier factory and no transaction
    outside the two short ones its methods open.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0005.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine and build the record store reads are delegated to.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine
        self._records = SqliteRecordStore(engine)

    def stored_submission(self, scope: Scope, replay_key: str) -> StoredSubmission | None:
        """Read the submission one replay key already committed, if any.

        Args:
            scope: Owner the key is bound to; the frozen key is `(owner, operation, key)`.
            replay_key: Caller-chosen replay key the submission was made under.

        Returns:
            The receipt the key committed, or `None` when this key committed nothing. A key another
            owner used is the same `None` as an unused key.

        Raises:
            InvalidDocumentFailure: If the stored row does not name a valid attempt identifier or a
                valid request digest, because the receipt then cannot be followed.
            ValueError: If the replay key is blank; a caller defect, not a domain outcome.
        """
        _require_replay_key(replay_key)
        with read_transaction(self._engine) as connection:
            return _stored_receipt(connection, scope, replay_key)

    def latest_attempt_number(self, scope: Scope, activity_id: ActivityId) -> int:
        """Read the highest attempt ordinal stored for one activity in one scope.

        Args:
            scope: Owner and optional journey the caller is authorised for; every predicate is
                applied inside the statement, so a foreign attempt is not read at all.
            activity_id: `activity:<uuid7>` activity whose attempts are counted.

        Returns:
            The highest stored ordinal, or `0` when the scope holds no attempt for the activity, so
            the first attempt of an activity is 1.

        Raises:
            InvalidDocumentFailure: If a stored attempt row carries an ordinal that is not a
                positive integer, which would make the next ordinal ambiguous.
        """
        with read_transaction(self._engine) as connection:
            return _latest_attempt_number(connection, scope, activity_id)

    def commit_attempt(self, scope: Scope, request: AttemptCommit) -> AttemptCommitResult:
        """Commit one immutable attempt and its replay guard in the repository's write transaction.

        The order inside the one transaction is the replay lookup, the ordinal guard, the attempt
        insert and the guard insert. Nothing slow runs here: the engine prepared every value before
        the call, and the submitted text is stored as data, never executed or fetched.

        Args:
            scope: Owner and journey-scoped authorisation; the row's scope columns come from here.
            request: The prepared attempt, its replay key, digest, run and expected ordinal.

        Returns:
            The committed identifier, or the identifier the key already committed when this exact
            submission is a replay. A replay writes nothing.

        Raises:
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another
                submission, or `STALE_VERSION` when the next free ordinal is not the expected one.
                Nothing is written either way.
            NotFoundFailure: If the scope names a journey this owner does not have, or the attempt
                identifier belongs to a scope this caller cannot see (raised by the store).
            InvalidDocumentFailure: If the attempt cannot be stored as one immutable record.
            ValueError: If the request is malformed; a caller defect, not a learner outcome.
        """
        with write_transaction(self._engine) as connection:
            # The replay lookup runs first and under the write lock, so a retry of a committed
            # submission returns its identifier and writes nothing at all.
            previous = _stored_receipt(connection, scope, request.replay_key)
            if previous is not None:
                if previous.request_hash != request.request_hash:
                    raise ConflictFailure(
                        ErrorCode.IDEMPOTENCY_CONFLICT,
                        f"replay key {request.replay_key} already committed a different "
                        f"submission for {request.attempt.activity_id}; one key is one result, "
                        "so a changed answer needs a new key and a new attempt.",
                        details={"operation": SUBMIT_ATTEMPT, "field": "replay_key"},
                    )
                return AttemptCommitResult(attempt_id=previous.attempt_id, replayed=True)

            next_free = _latest_attempt_number(connection, scope, request.attempt.activity_id) + 1
            if request.expected_attempt_number != next_free:
                raise ConflictFailure(
                    ErrorCode.STALE_VERSION,
                    f"attempt {request.expected_attempt_number} was expected for "
                    f"{request.attempt.activity_id} but the next free ordinal is {next_free}; a "
                    "concurrent submission took the number, so nothing is written.",
                    details={
                        "field": "attempt_number",
                        "expected_version": request.expected_attempt_number,
                        "actual_version": next_free,
                    },
                    retryable=True,
                )

            # One insert of record version 1 under the attempt's own identifier. An existing
            # version of an attempt identifier is refused by the store, so a later submission can
            # never rewrite an older attempt.
            write_record_version(
                connection,
                scope,
                request.attempt.id,
                request.attempt,
                created_at=request.created_at,
                expected_version=None,
            )
            _insert_receipt(connection, scope, request)
            return AttemptCommitResult(attempt_id=request.attempt.id, replayed=False)

    def stored_attempt(self, scope: Scope, attempt_id: AttemptId) -> Attempt:
        """Read one stored attempt through the hash-verifying record store.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            attempt_id: `attempt:<uuid7>` attempt to read.

        Returns:
            The immutable `Attempt` contract record.

        Raises:
            NotFoundFailure: If the attempt is not visible in the scope; a foreign attempt and an
                unknown identifier raise the identical failure (D-06).
            InvalidDocumentFailure: If the stored payload is not the attempt it claims to be, or its
                content hash no longer describes it.
        """
        record: StoredRecord[StrictModel] = self._records.read(scope, attempt_id)
        payload = record.payload
        if not isinstance(payload, Attempt) or payload.id != attempt_id:
            raise InvalidDocumentFailure(
                INVALID_ATTEMPT_MESSAGE, record_id=attempt_id, field="payload"
            )
        return payload


def _stored_receipt(
    connection: Connection, scope: Scope, replay_key: str
) -> StoredSubmission | None:
    """Read one owner's replay guard for one operation and key, or report that none exists.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner the key is bound to. The frozen key is `(owner, operation, key)`.
        replay_key: Caller-chosen replay key.

    Returns:
        The decoded receipt, or `None` when this key committed nothing in this scope.

    Raises:
        InvalidDocumentFailure: If the stored pointer is not an `attempt:<uuid7>` identifier or the
            stored digest is not one, because the receipt could not be followed.
    """
    statement = _RECEIPT_SELECT.where(
        IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
        IDEMPOTENCY_KEYS.c.operation == SUBMIT_ATTEMPT,
        IDEMPOTENCY_KEYS.c.key == replay_key,
    )
    row = connection.execute(statement).one_or_none()
    if row is None:
        return None
    request_hash = _require_text(row[0], field="request_hash")
    pointer = row[1]
    if pointer is None:
        raise InvalidDocumentFailure(INVALID_RECEIPT_MESSAGE, field="response_hash")
    attempt_id = _require_attempt_id(_require_text(pointer, field="response_hash"))
    try:
        return StoredSubmission(request_hash=request_hash, attempt_id=attempt_id)
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RECEIPT_MESSAGE, field="request_hash") from error


def _latest_attempt_number(connection: Connection, scope: Scope, activity_id: ActivityId) -> int:
    """Read the highest attempt ordinal stored for one activity inside one scope.

    Args:
        connection: Connection inside the caller's read or write transaction; the caller's write
            transaction holds the write lock, so the ordinal cannot move before the insert.
        scope: Owner and optional journey the caller is authorised for.
        activity_id: Activity whose stored attempts are counted.

    Returns:
        The highest stored ordinal, or `0` when the scope holds no attempt for the activity.

    Raises:
        InvalidDocumentFailure: If a stored attempt row's ordinal is not a positive integer.
    """
    statement = select(func.max(RECORDS.c.payload["attempt_number"].as_integer())).where(
        *_scope_filter(scope),
        RECORDS.c.record_type == RecordType.ATTEMPT.value,
        RECORDS.c.payload["activity_id"].as_string() == activity_id,
    )
    highest = connection.execute(statement).scalar()
    if highest is None:
        return 0
    if not isinstance(highest, int) or highest < 1:
        raise InvalidDocumentFailure(
            INVALID_ORDINAL_MESSAGE, record_id=activity_id, field="attempt_number"
        )
    return highest


def _insert_receipt(connection: Connection, scope: Scope, request: AttemptCommit) -> None:
    """Insert the replay guard row that binds one key to one committed attempt.

    Args:
        connection: Connection inside the commit's write transaction, after the attempt insert.
        scope: Owner the key is bound to; the row's owner column comes from here.
        request: The committed attempt, its key, digest, run and commit instant.

    Raises:
        RuntimeError: If the insert collides despite the lookup under the same write lock. That is
            an impossible state for this path, so it is reported as a defect rather than as a
            learner-facing failure.
    """
    try:
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=scope.owner_id,
                operation=SUBMIT_ATTEMPT,
                key=request.replay_key,
                request_hash=request.request_hash,
                run_id=request.run_id,
                # The frozen column is the guard's pointer to the operation's result; a digest
                # cannot be reversed to find the attempt, and the attempt row carries its own
                # content hash. See this module's docstring.
                response_hash=request.attempt.id,
                created_at=_timestamp_text(request.created_at),
            )
        )
    except IntegrityError as error:
        raise RuntimeError(
            "the replay guard collided inside BEGIN IMMEDIATE; the lookup under the same write "
            "lock should have been the only decision about this key"
        ) from error


def _require_text(value: object, *, field: str) -> str:
    """Prove one stored column holds non-empty text.

    Args:
        value: Column value the adapter read.
        field: Column name, used as the allowlisted `field` detail.

    Returns:
        The text.

    Raises:
        InvalidDocumentFailure: If the value is not text or is blank, which means the row was
            written outside the documented shape.
    """
    if not isinstance(value, str) or not value.strip():
        raise InvalidDocumentFailure(INVALID_RECEIPT_MESSAGE, field=field)
    return value


def _require_attempt_id(value: str) -> AttemptId:
    """Prove one stored pointer is a D-04 `attempt:<uuid7>` identifier.

    Args:
        value: Stored pointer text.

    Returns:
        The validated identifier.

    Raises:
        InvalidDocumentFailure: If the text is not an attempt identifier, so the receipt cannot be
            followed to the row it claims to point at.
    """
    try:
        return _ATTEMPT_ID_ADAPTER.validate_python(value)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_RECEIPT_MESSAGE, field="response_hash") from error


def _require_replay_key(replay_key: str) -> None:
    """Prove a replay key is non-empty text before it reaches a statement.

    Args:
        replay_key: Caller-chosen replay key.

    Raises:
        ValueError: If the key is blank. The registered payload already bounds its length and
            characters; a blank key is a caller defect, not a learner outcome.
    """
    if not replay_key.strip():
        raise ValueError("an attempt replay key is non-empty text")
