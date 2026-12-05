"""SQLite repository for the single-process durable operation runner.

`roleward.engine.runtime.runner` owns the claim/lease/attempt policy and imports no storage library.
This module is the adapter it calls: it owns the `operation_runs` and `operation_run_checkpoints`
rows the `0004`/`0005` revisions already provide, and every method is one short transaction. The
claim, the checkpoint, the completion and the failure are separate commits, so an external model or
search call between them never runs with SQLite's write lock held.

Claim and fence
---------------
`claim` is the only place a run becomes owned. Inside one `BEGIN IMMEDIATE` it reads the row in the
caller's scope, refuses a terminal run, refuses a live fence, enforces the attempt cap, asks the
engine's `OwnerBudget` about the owner's usage and finally writes `lease_owner`,
`lease_expires_at` and the incremented `attempt_count`. Two refusals are durable state, not just
exceptions: an exhausted attempt cap and an exhausted owner budget are written as a terminal
`failed` run with `POLICY_REJECTED`/`BUDGET_EXCEEDED` and the refusal is raised after that commit,
so a status read sees why the run stopped instead of a run that simply never moved.

Every later write (`renew`, `save_checkpoint`, `release`, `fail`, `complete`) re-reads the row and
proves the caller still holds the live fence: same `lease_owner`, same `attempt_count` and an
expiry after the supplied instant. A late writer is refused with the typed `LeaseLapsedFailure`
and writes nothing, so it cannot append to a later claim's checkpoint history.

Recovery
--------
`recoverable_runs` is the restart read: `needs_input` runs that already took an attempt and whose
fence is absent or lapsed, in start order. The status stays `needs_input` while a run is in flight
because no authoritative result exists yet; completion and failure are the only transitions that
end a run. A killed process therefore leaves exactly the row recovery needs.

Scope and redaction
-------------------
Every statement filters `owner_id` and, for a journey-bound scope, `journey_id` inside the
statement. A run of another owner, a run of another journey and a run that does not exist raise the
identical `NotFoundFailure` with no details (D-06/T22). The adapter never stores or returns a
message: a failure is a closed `error_code`, and a malformed stored row is refused with safe text
that names the column rule rather than quoting a value.

No clock, no provider
---------------------
Every instant is supplied by the caller's clock and every payload is already canonical JSON. This
module opens no socket, calls no model and starts no worker.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Final, cast

from sqlalchemy import ColumnElement, Connection, Engine, func, insert, or_, select, update

from roleward.adapters.persistence.sqlite.metadata import (
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
)
from roleward.adapters.persistence.sqlite.store import (
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    payload_content_hash,
)
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.runner import (
    INVALID_STAGE_MESSAGE,
    RESULT_STAGE,
    STAGE_PATTERN,
    AttemptsExhaustedFailure,
    ClaimRequest,
    Completion,
    LeaseHeldFailure,
    LeaseLapsedFailure,
    OwnerBudgetFailure,
    OwnerUsage,
    ResultConflictFailure,
    RunCheckpoint,
    RunClaim,
    RunSnapshot,
    RunTerminalFailure,
)

#: Safe text one undecodable stored run row reports. It names the column rule, never a value.
INVALID_RUN_MESSAGE: Final[str] = (
    "The stored operation run does not satisfy the shape this adapter writes; a run is read back "
    "through the row it was committed with."
)

#: Safe text a claim that decided nothing reports. It is a defect: every branch either returns a
#: claim, records a refusal or raises, so reaching it means this adapter's own logic is broken.
CLAIM_OUTCOME_MESSAGE: Final[str] = (
    "the claim transaction neither took the fence nor recorded a typed refusal"
)

#: Safe text a completion reports when its stated hash is not the document's own hash.
#:
#: A mismatch is a programmer defect at the call site, not a stored-document problem: it is refused
#: before the write opens so a wrong digest can never become the value a replay compares against.
RESULT_HASH_MESSAGE: Final[str] = (
    "the completion's result hash does not match the canonical document it describes"
)


@dataclass(frozen=True, slots=True)
class _RunRow:
    """One decoded `operation_runs` row, narrowed before a policy decision reads it.

    The adapter selects exactly these columns and decodes them once, so a malformed value is
    refused with the field name and no caller has to reason about a raw driver row.

    Attributes:
        run_id: Run identifier.
        operation: Registered operation name.
        status: Closed lifecycle state.
        attempt_count: Claims the run has taken.
        lease_holder: Process holding the fence, or `None`.
        lease_expires_at: Instant the fence lapses, or `None`.
        result_hash: Content hash of the committed result, or `None`.
        error_code: Closed failure code, or `None`.
        started_at: Instant the run was pinned.
        finished_at: Instant the run reached a terminal state, or `None`.
    """

    run_id: RunId
    operation: str
    status: OperationStatus
    attempt_count: int
    lease_holder: str | None
    lease_expires_at: datetime | None
    result_hash: str | None
    error_code: ErrorCode | None
    started_at: datetime
    finished_at: datetime | None


class SqliteRunRepository:
    """`RunRepository` implementation over one SQLite engine.

    The class holds an engine and no per-call state, so a composition can build it once and share
    it. It opens no connection while constructing, which keeps application startup free of file
    access.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the repository to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; its connection pragmas carry the
                foreign keys, WAL and busy timeout every statement relies on.
        """
        self._engine = engine

    def snapshot(self, scope: Scope, run_id: RunId) -> RunSnapshot:
        """Read one run and its checkpoints inside the caller's scope.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to read.

        Returns:
            The decoded run with its checkpoints, oldest first.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical for a foreign and
                an unknown identifier.
            InvalidDocumentFailure: If a stored column or checkpoint cannot be decoded.
        """
        with read_transaction(self._engine) as connection:
            return _decoded_run(connection, scope, run_id)

    def claim(self, scope: Scope, run_id: RunId, request: ClaimRequest) -> RunClaim:
        """Take the one live fence over a claimable run in one `BEGIN IMMEDIATE`.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to claim.
            request: Holder, instant, lease length, attempt cap and optional owner budget.

        Returns:
            The live claim, with the latest checkpoint it resumes from.

        Raises:
            NotFoundFailure: If the run is not visible in this scope.
            LeaseHeldFailure: If another holder's fence is still live; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
            AttemptsExhaustedFailure: If the attempt cap is reached; the run is now `failed`.
            OwnerBudgetFailure: If the owner budget is spent; the run is now `failed`.
            InvalidDocumentFailure: If a stored row cannot be decoded.
            RuntimeError: If the transaction reached no outcome, which no input can cause.
        """
        refusal: RolewardError | None = None
        claim: RunClaim | None = None
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            row = _run_row(connection, scope, run_id)
            if row.status is not OperationStatus.NEEDS_INPUT:
                refusal = RunTerminalFailure(operation=row.operation)
            else:
                fence = row.lease_expires_at
                if fence is not None and fence > request.now:
                    # Nothing is written: the first holder keeps the fence it took.
                    refusal = LeaseHeldFailure(
                        operation=row.operation,
                        retry_after_seconds=_remaining_seconds(fence, request.now),
                    )
                else:
                    attempt = row.attempt_count
                    if attempt >= request.max_attempts:
                        _finish_failed(
                            connection,
                            scope,
                            run_id,
                            error_code=ErrorCode.POLICY_REJECTED,
                            now=request.now,
                        )
                        refusal = AttemptsExhaustedFailure(
                            operation=row.operation, limit=request.max_attempts
                        )
                    else:
                        budget_refusal = self._budget_refusal(
                            connection, scope, run_id, row.operation, request
                        )
                        if budget_refusal is not None:
                            _finish_failed(
                                connection,
                                scope,
                                run_id,
                                error_code=ErrorCode.BUDGET_EXCEEDED,
                                now=request.now,
                            )
                            refusal = budget_refusal
                        else:
                            claim = _take_fence(
                                connection, scope, run_id, row.operation, attempt, request
                            )
        if refusal is not None:
            # The terminal row, when one was written, is already committed above; only now is the
            # caller told, so a failed claim always leaves a visible refusal rather than a rollback.
            raise refusal
        if claim is None:
            raise RuntimeError(CLAIM_OUTCOME_MESSAGE)
        return claim

    def renew(self, claim: RunClaim, *, now: datetime, lease_seconds: int) -> RunClaim:
        """Extend a live fence without taking a new attempt.

        Args:
            claim: The live claim to extend.
            now: Instant the renewal is decided.
            lease_seconds: New fence length measured from `now`.

        Returns:
            The claim with its new expiry.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
            ValueError: If the new lease is not positive.
        """
        if lease_seconds < 1:
            raise ValueError("a renewal takes a positive lease")
        expires = now + timedelta(seconds=lease_seconds)
        with write_transaction(self._engine) as connection:
            # The ownership proof is the write's precondition; the decoded row is not otherwise
            # needed because the new expiry is derived from `now` and the requested length.
            _owned_row(connection, claim, now=now)
            connection.execute(
                update(OPERATION_RUNS)
                .where(*_run_filter(claim.scope, claim.run_id))
                .values(lease_expires_at=_timestamp_text(expires))
            )
        return replace(claim, lease_expires_at=expires)

    def save_checkpoint(
        self,
        claim: RunClaim,
        *,
        stage: str,
        payload: Mapping[str, object],
        now: datetime,
    ) -> RunCheckpoint:
        """Append one checkpoint while the caller's fence is live.

        Args:
            claim: The live claim that owns the run.
            stage: Identifier of the step being recorded.
            payload: JSON-shaped step state; must be canonically encodable.
            now: Instant the checkpoint is written.

        Returns:
            The appended checkpoint with its sequence.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            InvalidDocumentFailure: If the payload is not canonically encodable.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        document = dict(payload)
        # Validate before opening the write so an unencodable value cannot fail inside the lock.
        payload_content_hash(document)
        with write_transaction(self._engine) as connection:
            _owned_row(connection, claim, now=now)
            return _append_checkpoint(
                connection,
                claim.scope,
                claim.run_id,
                stage=stage,
                payload=document,
                created_at=now,
            )

    def release(self, claim: RunClaim, *, now: datetime) -> None:
        """Clear the fence after a retryable failure, leaving the run resumable.

        Args:
            claim: The live claim that owns the run.
            now: Instant the release is decided.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        with write_transaction(self._engine) as connection:
            _owned_row(connection, claim, now=now)
            connection.execute(
                update(OPERATION_RUNS)
                .where(*_run_filter(claim.scope, claim.run_id))
                .values(lease_owner=None, lease_expires_at=None)
            )

    def fail(self, claim: RunClaim, *, error_code: ErrorCode, now: datetime) -> None:
        """End the run as failed with a closed code and clear the fence.

        Args:
            claim: The live claim that owns the run.
            error_code: Closed failure code to store; never a message.
            now: Instant the run failed.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            RunTerminalFailure: If the run already reached a terminal state.
        """
        with write_transaction(self._engine) as connection:
            _owned_row(connection, claim, now=now)
            connection.execute(
                update(OPERATION_RUNS)
                .where(*_run_filter(claim.scope, claim.run_id))
                .values(
                    status=OperationStatus.FAILED.value,
                    error_code=error_code.value,
                    # A failed run never keeps a result hash: the code is the only outcome fact.
                    result_hash=None,
                    finished_at=_timestamp_text(now),
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )

    def complete(
        self,
        claim: RunClaim,
        *,
        result: Mapping[str, object],
        result_hash: str,
        now: datetime,
    ) -> Completion:
        """Store the validated result and end the run as complete, exactly once.

        Args:
            claim: The live claim that owns the run.
            result: The validated result document, already proven canonically encodable.
            result_hash: Content hash of `result`.
            now: Instant the run completed.

        Returns:
            The completion; `replayed` is True when the same result was already stored, in which
            case no checkpoint and no column were written.

        Raises:
            NotFoundFailure: If the run is no longer visible.
            InvalidDocumentFailure: If the result document is not canonically encodable.
            LeaseLapsedFailure: If the claim no longer owns a live fence; nothing was written.
            ResultConflictFailure: If the run stored a different result; nothing was written.
            RunTerminalFailure: If the run already failed or partially completed.
            ValueError: If `result_hash` is not the hash of `result`.
        """
        document = dict(result)
        if payload_content_hash(document) != result_hash:
            raise ValueError(RESULT_HASH_MESSAGE)
        with write_transaction(self._engine) as connection:
            row = _run_row(connection, claim.scope, claim.run_id)
            if row.status is OperationStatus.COMPLETE:
                if row.result_hash == result_hash:
                    # A duplicate completion of the same document is a replay: no second result,
                    # no second checkpoint and no moved finish instant.
                    return Completion(result_hash=result_hash, replayed=True)
                raise ResultConflictFailure(operation=row.operation)
            if row.status is not OperationStatus.NEEDS_INPUT:
                raise RunTerminalFailure(operation=row.operation)
            _require_live_fence(row, claim, now=now)
            existing = _checkpoint_at(connection, claim.run_id, RESULT_STAGE)
            if existing is not None:
                # A completed row and its result checkpoint are written together, so this branch is
                # only reachable if the row lost its status; refusing is safer than duplicating.
                if payload_content_hash(existing.payload) != result_hash:
                    raise ResultConflictFailure(operation=row.operation)
            else:
                _append_checkpoint(
                    connection,
                    claim.scope,
                    claim.run_id,
                    stage=RESULT_STAGE,
                    payload=document,
                    created_at=now,
                )
            connection.execute(
                update(OPERATION_RUNS)
                .where(*_run_filter(claim.scope, claim.run_id))
                .values(
                    status=OperationStatus.COMPLETE.value,
                    result_hash=result_hash,
                    finished_at=_timestamp_text(now),
                    lease_owner=None,
                    lease_expires_at=None,
                )
            )
            # The status, hash and finish instant change in the same transaction that appended
            # the result checkpoint, so a reader never sees one without the other.
            return Completion(result_hash=result_hash, replayed=False)

    def recoverable_runs(self, scope: Scope, *, now: datetime, limit: int) -> tuple[RunId, ...]:
        """List runs a restart may resume, in start order.

        Args:
            scope: Authenticated owner and optional journey.
            now: Instant the recovery decision is made.
            limit: Most identifiers to return, at least one.

        Returns:
            Runs that are `needs_input`, have taken at least one attempt and either hold no fence
            or hold one that lapsed at or before `now`.

        Raises:
            ValueError: If the limit is not positive.
        """
        if limit < 1:
            raise ValueError("a recovery read returns at least one run")
        # The recovery read is the claimable half of the state machine: an unclaimed or lapsed
        # fence over a run that already spent an attempt. `needs_input` is the only in-flight
        # status, so a completed, partial or failed row can never be recovered into more work.
        filters = [OPERATION_RUNS.c.owner_id == scope.owner_id]
        if scope.journey_id is not None:
            filters.append(OPERATION_RUNS.c.journey_id == scope.journey_id)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(
                select(OPERATION_RUNS.c.run_id)
                .where(
                    *filters,
                    OPERATION_RUNS.c.status == OperationStatus.NEEDS_INPUT.value,
                    OPERATION_RUNS.c.attempt_count > 0,
                    or_(
                        OPERATION_RUNS.c.lease_expires_at.is_(None),
                        OPERATION_RUNS.c.lease_expires_at <= _timestamp_text(now),
                    ),
                )
                .order_by(OPERATION_RUNS.c.started_at, OPERATION_RUNS.c.run_id)
                .limit(limit)
            ).all()
        return tuple(_text(row.run_id) for row in rows)

    def owner_usage(
        self,
        owner_id: str,
        *,
        now: datetime,
        window_seconds: int,
        exclude_run_id: RunId | None = None,
    ) -> OwnerUsage:
        """Count one owner's operation runs inside a rolling window.

        Args:
            owner_id: Owner whose runs are counted.
            now: End of the window.
            window_seconds: Length of the window, at least one second.
            exclude_run_id: Run to leave out of the counters, normally the run being claimed.

        Returns:
            The counters described by `OwnerUsage`.

        Raises:
            ValueError: If the window is not positive.
        """
        if window_seconds < 1:
            raise ValueError("an owner usage window is at least one second")
        # The window is measured from the run's pin, the only stored instant that says when the
        # owner's slot was consumed; the run being claimed is excluded so a retry of an already
        # counted run does not spend a second slot.
        since = now - timedelta(seconds=window_seconds)
        filters = [
            OPERATION_RUNS.c.owner_id == owner_id,
            OPERATION_RUNS.c.started_at >= _timestamp_text(since),
        ]
        if exclude_run_id is not None:
            filters.append(OPERATION_RUNS.c.run_id != exclude_run_id)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(
                select(
                    OPERATION_RUNS.c.attempt_count,
                    OPERATION_RUNS.c.status,
                    OPERATION_RUNS.c.started_at,
                ).where(*filters)
            ).all()
        claimed = [row for row in rows if _count(row.attempt_count, field="attempt_count") > 0]
        return OwnerUsage(
            claimed_runs=len(claimed),
            attempts=sum(_count(row.attempt_count, field="attempt_count") for row in claimed),
            completed_runs=sum(
                1 for row in rows if _status(row.status) is OperationStatus.COMPLETE
            ),
            failed_runs=sum(1 for row in rows if _status(row.status) is OperationStatus.FAILED),
            oldest_claim_at=(
                min((_instant(row.started_at) for row in claimed), default=None)
                if claimed
                else None
            ),
        )

    def _budget_refusal(
        self,
        connection: Connection,
        scope: Scope,
        run_id: RunId,
        operation: str,
        request: ClaimRequest,
    ) -> OwnerBudgetFailure | None:
        """Build the owner-budget refusal for a claim, or `None` when the budget still admits it.

        Args:
            connection: Connection inside the claim's write transaction, so the usage read and the
                eventual terminal write cannot race another writer.
            scope: Authenticated owner and optional journey.
            run_id: Run being claimed; excluded from its own usage count so a retry never spends a
                second slot.
            operation: Registered operation name, for the typed failure.
            request: The claim facts, including the optional budget.

        Returns:
            The typed refusal when the owner window is spent, otherwise `None`. The caller writes
            the terminal row before raising it.
        """
        budget = request.budget
        if budget is None:
            return None
        usage = _owner_usage_in(
            connection,
            scope.owner_id,
            now=request.now,
            window_seconds=budget.window_seconds,
            exclude_run_id=run_id,
        )
        if not budget.exhausted(usage):
            return None
        return OwnerBudgetFailure(
            operation=operation,
            limit=budget.max_claimed_runs,
            retry_after_seconds=budget.retry_after_seconds(usage, now=request.now),
        )


def _decoded_run(connection: Connection, scope: Scope, run_id: RunId) -> RunSnapshot:
    """Read and decode one run row with its checkpoints inside the caller's transaction.

    Args:
        connection: Connection inside the caller's transaction.
        scope: Authenticated owner and optional journey; the statement filters on it.
        run_id: Run to read.

    Returns:
        The decoded run.

    Raises:
        NotFoundFailure: If the run is not visible in this scope, identical for a foreign and an
            unknown identifier.
        InvalidDocumentFailure: If a column or checkpoint cannot be decoded.
    """
    row = _run_row(connection, scope, run_id)
    return RunSnapshot(
        run_id=row.run_id,
        operation=row.operation,
        status=row.status,
        attempt_count=row.attempt_count,
        lease_holder=row.lease_holder,
        lease_expires_at=row.lease_expires_at,
        result_hash=row.result_hash,
        error_code=row.error_code,
        started_at=row.started_at,
        finished_at=row.finished_at,
        checkpoints=_checkpoints(connection, run_id),
    )


def _run_row(connection: Connection, scope: Scope, run_id: RunId) -> _RunRow:
    """Read and decode one run row visible in the caller's scope.

    Args:
        connection: Connection inside the caller's transaction.
        scope: Authenticated owner and optional journey.
        run_id: Run to read.

    Returns:
        The decoded row. Every column a policy decision reads is narrowed here, so a malformed
        value names the field instead of leaking a raw driver value.

    Raises:
        NotFoundFailure: If no row is visible in this scope.
        InvalidDocumentFailure: If a stored column cannot be decoded.
    """
    row = connection.execute(
        select(
            OPERATION_RUNS.c.run_id,
            OPERATION_RUNS.c.operation,
            OPERATION_RUNS.c.status,
            OPERATION_RUNS.c.attempt_count,
            OPERATION_RUNS.c.lease_owner,
            OPERATION_RUNS.c.lease_expires_at,
            OPERATION_RUNS.c.result_hash,
            OPERATION_RUNS.c.error_code,
            OPERATION_RUNS.c.started_at,
            OPERATION_RUNS.c.finished_at,
        ).where(*_run_filter(scope, run_id))
    ).one_or_none()
    if row is None:
        raise NotFoundFailure()
    return _RunRow(
        run_id=_text(row.run_id),
        operation=_text(row.operation),
        status=_status(row.status),
        attempt_count=_count(row.attempt_count, field="attempt_count"),
        lease_holder=_optional_text(row.lease_owner),
        lease_expires_at=_optional_instant(row.lease_expires_at),
        result_hash=_optional_text(row.result_hash),
        error_code=_optional_error_code(row.error_code),
        started_at=_instant(row.started_at),
        finished_at=_optional_instant(row.finished_at),
    )


def _owned_row(connection: Connection, claim: RunClaim, *, now: datetime) -> _RunRow:
    """Read the run a live claim owns, proving the fence before any write.

    Args:
        connection: Connection inside the write transaction that is about to change the run.
        claim: The claim that must still hold the fence.
        now: Instant the caller is acting at; an expiry at or before it is a lapsed fence.

    Returns:
        The stored row, already proven claimable and owned by this claim.

    Raises:
        NotFoundFailure: If the run is not visible in the claim's scope.
        LeaseLapsedFailure: If another holder or a later attempt now owns the run, or the fence
            lapsed; nothing was written.
        RunTerminalFailure: If the run already reached a terminal state.
    """
    row = _run_row(connection, claim.scope, claim.run_id)
    # A terminal row is checked before the fence: both refusals write nothing, but the terminal
    # one is the stronger statement and does not depend on the caller's lease still being live.
    if row.status is not OperationStatus.NEEDS_INPUT:
        raise RunTerminalFailure(operation=claim.operation)
    _require_live_fence(row, claim, now=now)
    return row


def _require_live_fence(row: _RunRow, claim: RunClaim, *, now: datetime) -> None:
    """Prove the caller's claim still owns a live fence over one row.

    Args:
        row: Decoded run row the write is about to change.
        claim: The claim whose fence must still be live.
        now: Instant the caller is acting at.

    Raises:
        LeaseLapsedFailure: If the holder, attempt ordinal or expiry no longer matches. Nothing is
            written, so a late writer cannot touch a later claim's state.
    """
    if row.lease_holder != claim.holder:
        raise LeaseLapsedFailure(operation=claim.operation)
    if row.attempt_count != claim.attempt:
        raise LeaseLapsedFailure(operation=claim.operation)
    if row.lease_expires_at is None or row.lease_expires_at <= now:
        raise LeaseLapsedFailure(operation=claim.operation)


def _take_fence(
    connection: Connection,
    scope: Scope,
    run_id: RunId,
    operation: str,
    previous_attempts: int,
    request: ClaimRequest,
) -> RunClaim:
    """Write the claim's fence and return the claim with the checkpoint it resumes from.

    Args:
        connection: Connection inside the claim's write transaction.
        scope: Authenticated owner and optional journey.
        run_id: Run being claimed.
        operation: Registered operation name.
        previous_attempts: Attempts the run had taken before this claim.
        request: Holder, instant and lease length.

    Returns:
        The live claim. The run keeps `needs_input` because no result exists yet; the lease and
        the attempt count are the facts that make the claim visible.
    """
    attempt = previous_attempts + 1
    expires = request.now + timedelta(seconds=request.lease_seconds)
    connection.execute(
        update(OPERATION_RUNS)
        .where(*_run_filter(scope, run_id))
        .values(
            lease_owner=request.holder,
            lease_expires_at=_timestamp_text(expires),
            attempt_count=attempt,
        )
    )
    checkpoints = _checkpoints(connection, run_id)
    return RunClaim(
        scope=scope,
        run_id=run_id,
        operation=operation,
        holder=request.holder,
        attempt=attempt,
        lease_expires_at=expires,
        resumed_from=checkpoints[-1] if checkpoints else None,
    )


def _finish_failed(
    connection: Connection,
    scope: Scope,
    run_id: RunId,
    *,
    error_code: ErrorCode,
    now: datetime,
) -> None:
    """Write the terminal failed state a refused claim leaves behind.

    Args:
        connection: Connection inside the claim's write transaction.
        scope: Authenticated owner and optional journey.
        run_id: Run that cannot be claimed again.
        error_code: Closed refusal code to store.
        now: Instant the refusal is recorded.
    """
    connection.execute(
        update(OPERATION_RUNS)
        .where(*_run_filter(scope, run_id))
        .values(
            status=OperationStatus.FAILED.value,
            error_code=error_code.value,
            # A refused claim has no result; clearing the column keeps the failed row honest even
            # if a malformed row arrived with a hash.
            result_hash=None,
            finished_at=_timestamp_text(now),
            lease_owner=None,
            lease_expires_at=None,
        )
    )


def _append_checkpoint(
    connection: Connection,
    scope: Scope,
    run_id: RunId,
    *,
    stage: str,
    payload: Mapping[str, object],
    created_at: datetime,
) -> RunCheckpoint:
    """Append one checkpoint row at the next sequence number inside the caller's transaction.

    Args:
        connection: Connection inside the write transaction that holds the write lock.
        scope: Authenticated owner and optional journey the row is scoped to.
        run_id: Run the checkpoint belongs to.
        stage: Identifier of the step being recorded.
        payload: Canonical JSON document the step produced.
        created_at: Instant the checkpoint was written, timezone-aware.

    Returns:
        The appended checkpoint with its one-based sequence.

    Raises:
        InvalidDocumentFailure: If the payload is not canonically encodable.
        ValueError: If the stage is not identifier-shaped or the timestamp is naive.
    """
    if STAGE_PATTERN.fullmatch(stage) is None:
        raise ValueError(INVALID_STAGE_MESSAGE)
    # Validate before the insert: a non-canonical document must fail before any row is touched,
    # and the copy keeps the caller's mapping out of the stored value.
    document = dict(payload)
    payload_content_hash(document)
    # The caller already holds the write lock, so `max + 1` is the run's next sequence; no other
    # writer can choose the same one between this read and the insert.
    next_sequence = connection.execute(
        select(func.coalesce(func.max(OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq), 0)).where(
            OPERATION_RUN_CHECKPOINTS.c.run_id == run_id
        )
    ).scalar_one()
    sequence = int(next_sequence) + 1
    connection.execute(
        insert(OPERATION_RUN_CHECKPOINTS).values(
            run_id=run_id,
            checkpoint_seq=sequence,
            owner_id=scope.owner_id,
            journey_id=scope.journey_id,
            stage=stage,
            payload=document,
            created_at=_timestamp_text(created_at),
        )
    )
    return RunCheckpoint(stage=stage, sequence=sequence, payload=document, created_at=created_at)


def _checkpoints(connection: Connection, run_id: RunId) -> tuple[RunCheckpoint, ...]:
    """Read one run's checkpoints in sequence order.

    Args:
        connection: Connection inside the caller's transaction.
        run_id: Run whose checkpoints are read; the caller already proved it is visible.

    Returns:
        The decoded checkpoints, oldest first.

    Raises:
        InvalidDocumentFailure: If a checkpoint's payload or timestamp cannot be decoded.
    """
    rows = connection.execute(
        select(
            OPERATION_RUN_CHECKPOINTS.c.stage,
            OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq,
            OPERATION_RUN_CHECKPOINTS.c.payload,
            OPERATION_RUN_CHECKPOINTS.c.created_at,
        )
        .where(OPERATION_RUN_CHECKPOINTS.c.run_id == run_id)
        .order_by(OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq)
    ).all()
    return tuple(
        RunCheckpoint(
            stage=_text(row.stage),
            sequence=_count(row.checkpoint_seq, field="checkpoint_seq"),
            payload=_mapping(row.payload),
            created_at=_instant(row.created_at),
        )
        for row in rows
    )


def _checkpoint_at(connection: Connection, run_id: RunId, stage: str) -> RunCheckpoint | None:
    """Return the first checkpoint one stage wrote, if any.

    Args:
        connection: Connection inside the caller's transaction.
        run_id: Run whose checkpoint is read.
        stage: Stage identifier to match.

    Returns:
        The matching checkpoint, or `None` when the run never recorded that stage.
    """
    row = connection.execute(
        select(
            OPERATION_RUN_CHECKPOINTS.c.stage,
            OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq,
            OPERATION_RUN_CHECKPOINTS.c.payload,
            OPERATION_RUN_CHECKPOINTS.c.created_at,
        )
        .where(
            OPERATION_RUN_CHECKPOINTS.c.run_id == run_id,
            OPERATION_RUN_CHECKPOINTS.c.stage == stage,
        )
        .order_by(OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq)
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    return RunCheckpoint(
        stage=_text(row.stage),
        sequence=_count(row.checkpoint_seq, field="checkpoint_seq"),
        payload=_mapping(row.payload),
        created_at=_instant(row.created_at),
    )


def _owner_usage_in(
    connection: Connection,
    owner_id: str,
    *,
    now: datetime,
    window_seconds: int,
    exclude_run_id: RunId | None,
) -> OwnerUsage:
    """Count one owner's runs inside a window on an already-open connection.

    Args:
        connection: Connection inside the claim's write transaction, so the read sees the same
            snapshot as the write that follows it.
        owner_id: Owner whose runs are counted.
        now: End of the window.
        window_seconds: Length of the window, at least one second.
        exclude_run_id: Run to leave out of the counters, normally the run being claimed.

    Returns:
        The counters described by `OwnerUsage`.
    """
    since = now - timedelta(seconds=window_seconds)
    filters = [
        OPERATION_RUNS.c.owner_id == owner_id,
        OPERATION_RUNS.c.started_at >= _timestamp_text(since),
    ]
    if exclude_run_id is not None:
        filters.append(OPERATION_RUNS.c.run_id != exclude_run_id)
    rows = connection.execute(
        select(
            OPERATION_RUNS.c.attempt_count,
            OPERATION_RUNS.c.status,
            OPERATION_RUNS.c.started_at,
        ).where(*filters)
    ).all()
    claimed = [row for row in rows if _count(row.attempt_count, field="attempt_count") > 0]
    return OwnerUsage(
        claimed_runs=len(claimed),
        attempts=sum(_count(row.attempt_count, field="attempt_count") for row in claimed),
        completed_runs=sum(1 for row in rows if _status(row.status) is OperationStatus.COMPLETE),
        failed_runs=sum(1 for row in rows if _status(row.status) is OperationStatus.FAILED),
        oldest_claim_at=(
            min((_instant(row.started_at) for row in claimed), default=None) if claimed else None
        ),
    )


def _run_filter(scope: Scope, run_id: RunId) -> tuple[ColumnElement[bool], ...]:
    """Build the scope-filtered predicate every run read or write uses.

    Args:
        scope: Authenticated owner and optional journey.
        run_id: Run identifier to narrow the statement to.

    Returns:
        The predicates, joined with AND by the caller: the run identifier, the owner and, for a
        journey-bound scope, the journey.
    """
    filters = [
        OPERATION_RUNS.c.run_id == run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    ]
    if scope.journey_id is not None:
        filters.append(OPERATION_RUNS.c.journey_id == scope.journey_id)
    return tuple(filters)


def _status(value: object) -> OperationStatus:
    """Decode one stored run status.

    Args:
        value: Raw `status` column value.

    Returns:
        The closed status member.

    Raises:
        InvalidDocumentFailure: If the value is not one of the documented statuses.
    """
    text = _text(value)
    try:
        return OperationStatus(text)
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="status") from error


def _optional_error_code(value: object) -> ErrorCode | None:
    """Decode one optional stored error code.

    Args:
        value: Raw `error_code` column value, `NULL` for a run that has not failed.

    Returns:
        The closed code, or `None`.

    Raises:
        InvalidDocumentFailure: If the value is not a documented error code.
    """
    if value is None:
        return None
    text = _text(value)
    try:
        return ErrorCode(text)
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="error_code") from error


def _instant(value: object) -> datetime:
    """Decode one stored timestamp into a timezone-aware instant.

    Args:
        value: Raw timestamp column value in the format `_timestamp_text` writes.

    Returns:
        The decoded instant.

    Raises:
        InvalidDocumentFailure: If the value is not ISO-8601 text or carries no timezone, because a
            run's timing and lease would then compare inconsistently between machines.
    """
    text = _text(value)
    try:
        decoded = datetime.fromisoformat(text)
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="timestamp") from error
    if decoded.utcoffset() is None:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="timestamp")
    return decoded


def _optional_instant(value: object) -> datetime | None:
    """Decode one nullable stored timestamp.

    Args:
        value: Raw column value, `NULL` when the fact does not exist yet.

    Returns:
        The decoded instant, or `None`.

    Raises:
        InvalidDocumentFailure: If a non-null value is not a timezone-aware ISO-8601 timestamp.
    """
    if value is None:
        return None
    return _instant(value)


def _remaining_seconds(fence: datetime, now: datetime) -> int:
    """Return the whole seconds until a live fence lapses.

    Args:
        fence: Instant the fence lapses.
        now: Instant the caller is acting at; it must be before `fence`.

    Returns:
        At least one second, so a refused caller is never told to retry instantly.
    """
    remaining = (fence - now).total_seconds()
    return max(1, math.ceil(remaining))


def _count(value: object, *, field: str) -> int:
    """Decode one non-negative integer column.

    Args:
        value: Raw column value.
        field: Column name reported on a malformed value; never a stored value.

    Returns:
        The integer.

    Raises:
        InvalidDocumentFailure: If the value is a boolean, negative or not an integer.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field=field)
    return value


def _text(value: object) -> str:
    """Decode one non-empty text column.

    Args:
        value: Raw column value.

    Returns:
        The text.

    Raises:
        InvalidDocumentFailure: If the value is not a non-empty string.
    """
    if not isinstance(value, str) or not value.strip():
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="text")
    return value


def _optional_text(value: object) -> str | None:
    """Decode one nullable text column.

    Args:
        value: Raw column value, `NULL` when the fact does not exist.

    Returns:
        The text, or `None`.

    Raises:
        InvalidDocumentFailure: If a non-null value is not a non-empty string.
    """
    if value is None:
        return None
    return _text(value)


def _mapping(value: object) -> Mapping[str, object]:
    """Decode one stored JSON document into a plain mapping.

    Args:
        value: Raw JSON column value.

    Returns:
        The document as a plain dictionary.

    Raises:
        InvalidDocumentFailure: If the value is not a JSON object.
    """
    if not isinstance(value, Mapping):
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="payload")
    # The narrowing copy gives the loop variables a type: a bare `Mapping` hit here is
    # `Mapping[Unknown, Unknown]`, which strict checking cannot accept. Keys are validated rather
    # than converted, so a driver that ever hands back a non-text key is refused instead of
    # silently changing the document.
    entries = cast(Mapping[object, object], value)
    document: dict[str, object] = {}
    for key, item in entries.items():
        if not isinstance(key, str):
            raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="payload")
        document[key] = item
    return document
