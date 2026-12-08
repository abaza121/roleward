"""Durable analysis work membership: the registry that says which async work belongs to whom.

The analysis operations currently run inference inside the request that asked for them, so a learner
who reloads mid-call loses every trace of the work. Plan §3 ("Persistence") gives the durable
replacement one additive seam before it gives it a queue: a registry row that says which unit of
asynchronous work belongs to one owner and journey, which child stage it is and which earlier
attempt it continues. This module owns that seam. It writes and reads `analysis_work_items`
(revision `0007`) and nothing else: no worker, no claim, no lease renewal, no provider call, no
admission, no route.

Membership, not content
-----------------------
A row carries identifiers, closed vocabularies, a lease fence and an open spend hold. It carries no
request text, no source text, no prompt text, no model output, no URL and no token, because the
immutable pins and provenance of the attempt live in `operation_runs`, which `run_id` names
(`analysis_runs.py` owns those rows). That separation is what makes a status read built from this
table safe to persist, log and return without a redaction pass: there is nothing private in it to
redact. `compatibility_digest` is a digest of those pin identities, so reuse can be decided by
comparing digests instead of comparing the pins' text.

Closed vocabularies on both sides of the boundary
-------------------------------------------------
`WorkItemKind`, `WorkItemStage`, `WorkItemState` and `WorkItemPhase` are the adapter's copy of the
closed sets `metadata.py` states and revision `0007` creates as `CHECK` constraints. A value outside
one of them is refused twice: the adapter raises a typed `ValidationFailure` before a row is
written, and the database refuses the row even if a future caller bypasses this module. A stored
value that no longer decodes is the store's `InvalidDocumentFailure` naming the column, never the
value: the registry has to be repaired, and an error message is not the place to quote it.

Scope, idempotency and no clock
-------------------------------
Every read filters `owner_id` and `journey_id` inside the statement rather than after a fetch, so a
row of another owner, a row of another journey and a row that does not exist raise the identical
`NotFoundFailure` with no details — a status read is not an existence oracle (D-06). `append` is
idempotent on the work item's own identifier: re-appending a row that is already stored returns the
stored row unchanged, and an identifier already held outside the caller's scope is the same
`NotFoundFailure` a read raises rather than a silent overwrite or a driver error.

The adapter never reads a wall clock: the caller supplies `now`, and an item that states its own
`created_at`/`updated_at` keeps them. Every write is one short `BEGIN IMMEDIATE` that never spans a
model, search or HTTP call, because nothing here calls one.

Two seams admission uses
-------------------------
`append` owns its transaction, which is right for a row written on its own. Admission has to write
the queue membership inside the same transaction as the replay-key row and the reserved operation
run, so `write_work_item` is the same insert on a connection the caller already holds; only the
transaction boundary differs, and `decoded_work_item` lets that caller read the row back on the same
connection. `for_run` and `active_with_digest` are the two reads admission needs after that: the
membership of one reserved run, and the in-flight work one compatibility digest already describes.
Neither decides admission: whether a candidate may be joined is decided by the write transaction
that records the alias, so this module still owns membership only.

Claim, fence and the one owner of a dispatch
--------------------------------------------
The queue's executor needs four more operations, and they are the smallest set that can express
one dispatch without a second source of truth. `claim_next` takes the oldest eligible row inside
one `BEGIN IMMEDIATE`, increments `attempt_generation`, mints `lease_token` and leaves the row
`running`; a concurrent claim therefore sees no eligible row and receives `None` rather than a
refused value or a blocked poll, because a poll is not a conflict. `renew` extends that lease and
`publish` moves the state and phase a status read renders, both conditional on the exact
`(work_item_id, attempt_generation, lease_token)` the claimant was given, so a claimant whose lease
lapsed or whose row was reclaimed writes nothing and raises `StaleLeaseFailure`. `release` gives the
row back — clearing the token and expiry and leaving the state alone — which is how an abandoned
claim becomes claimable without pretending it finished.

The lease token embeds the claimant's own holder name, minted per claim, so a token is a capability
that names who holds it: `renew`, `publish` and `release` refuse a token that does not carry the
caller's holder before they touch the database, and the statement then refuses a row whose stored
token or generation has moved on. Publishing a terminal state clears the lease, because a finished
row holds no claim; a row that is still in flight keeps it, because that row is what the fence
protects.

A workflow's children are claimed by name, not by a poll
-------------------------------------------------------
A review parent's three child rows are not independent queue members: the parent attempt that runs
the workflow knows which child it is about to execute, so `claim_child` takes exactly that one,
conditional on the attempt generation the parent read and refusing a child that already holds a
result. That is the same fence `claim_next` applies to a queue row, reached from the other side:
`claim_next` chooses the row, and `claim_child` is given it. `publish` states one member neither
claim can: the `run_id` a child's attempt commits through. A child row is appended before that run
exists, so the durable result identifier is recorded when the attempt settles — it is what a reader
addresses and what a later gap join is given, so it travels with the outcome.
"""

from __future__ import annotations

import secrets
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Final

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Row,
    and_,
    case,
    insert,
    not_,
    or_,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import ANALYSIS_WORK_ITEMS
from roleward.adapters.persistence.sqlite.store import (
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure
from roleward.engine.runtime.errors import NotFoundFailure, ValidationFailure
from roleward.engine.runtime.runner import LeaseLapsedFailure

#: Safe text one work item reports when a value is outside a closed vocabulary. It names the field,
#: never the value, so a refusal cannot become a place where stored or caller text is echoed.
INVALID_WORK_ITEM_MESSAGE: Final[str] = (
    "The analysis work item does not satisfy the shape this registry stores; a work item states "
    "closed membership values, a positive revision, a non-negative attempt generation and "
    "timezone-aware instants."
)

#: Safe text one stored row reports when a column cannot be decoded into that same shape.
STORED_WORK_ITEM_MESSAGE: Final[str] = (
    "The stored analysis work item does not satisfy the shape this adapter writes; a work item is "
    "read back through the row it was appended with."
)

#: Safe text an append refused by a constraint the guarded read did not explain carries.
WORK_ITEM_WRITE_DEFECT_MESSAGE: Final[str] = (
    "The analysis work item could not be written; every reference it names must exist in the same "
    "scope, and its closed values must satisfy the registry's constraints."
)

#: Safe text a run that already holds more than one work item carries.
AMBIGUOUS_RUN_MESSAGE: Final[str] = (
    "The analysis run is named by more than one work item in this scope; admission writes exactly "
    "one queue membership per reserved run, so a second row is a registry defect."
)

#: Safe text a claim write that lost the row between its own read and write carries.
CLAIM_WRITE_DEFECT_MESSAGE: Final[str] = (
    "The analysis work item changed inside BEGIN IMMEDIATE, which the write lock makes impossible; "
    "the claim is a defect rather than a lost race, so nothing is published."
)

#: Separator between the holder a claim names and the nonce that makes it one claim.
_LEASE_TOKEN_SEPARATOR: Final[str] = ":claim:"

#: Bytes of per-claim nonce inside a lease token. Sixteen bytes is the standard opaque-token size
#: and is not a credential: the token fences one row and names no owner, journey or account.
_LEASE_NONCE_BYTES: Final[int] = 16


class StaleLeaseFailure(LeaseLapsedFailure):
    """The claim a caller holds is no longer the live one, so nothing was written.

    This is the work registry's name for the engine runtime's lapsed lease, and it inherits that
    vocabulary on purpose: one closed code (`IDEMPOTENCY_CONFLICT`), one fixed message naming the
    operation and no owner, journey, row identifier or token, and `retryable=False`, because the
    caller has to read the row again before it may write. It is raised when the row's
    `attempt_generation` or `lease_token` no longer match the claim, when the row was reclaimed by a
    later claim, and when the row was deleted in flight (a write that matches no row is a write
    that lost its claim).

    Attributes:
        code: Always `IDEMPOTENCY_CONFLICT`.
        message: The runtime's fixed lapsed-lease sentence.
        details: `operation`, the work item's kind; it names no row.
        retryable: Always False.
    """


class WorkItemKind(StrEnum):
    """The closed operation families an async work item belongs to.

    A workflow's parent row states which family it runs, so a status read and the recovery read can
    be narrowed to one family without inspecting pins. Attributes:
        JOB: The advert-only analysis an analysis POST starts.
        REVIEW: The review analysis, which joins job, candidate and gap children.
    """

    JOB = "job"
    REVIEW = "review"


class WorkItemStage(StrEnum):
    """The closed child stages inside one asynchronous parent.

    A parent holds `None` rather than a stage, so "the parent itself" is never one of these values.
    Attributes:
        JOB: The advert analysis child of a review parent.
        CANDIDATE: The candidate (CV) analysis child of a review parent.
        GAPS: The gap analysis child, which joins the two extraction children above it.
    """

    JOB = "job"
    CANDIDATE = "candidate"
    GAPS = "gaps"


class WorkItemState(StrEnum):
    """The closed outcome vocabulary a status read, a retry and a worker report.

    Attributes:
        QUEUED: Appended and waiting; no lease is held.
        RUNNING: Claimed and executing.
        COMPLETE: Finished with an authoritative result.
        PARTIAL: Finished with a result that states its own gaps.
        NEEDS_INPUT: Blocked until the caller supplies input.
        FAILED: Ended without an authoritative result; `error_code` states the closed reason.
        INTERRUPTED: A dispatch was marked but never resolved, so the attempt is unknown.
        PENDING: A child that has not started, usually while a sibling runs.
        SKIPPED: A child that was never run because a sibling failed.
    """

    QUEUED = "queued"
    RUNNING = "running"
    COMPLETE = "complete"
    PARTIAL = "partial"
    NEEDS_INPUT = "needs_input"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    PENDING = "pending"
    SKIPPED = "skipped"


class WorkItemPhase(StrEnum):
    """The closed execution marker a dispatch publishes as the work advances.

    The phase is deliberately narrower than the state: it says where the work is, not whether it
    succeeded, and `None` means the row has published no marker yet. Attributes:
        QUEUED: Admitted and waiting for a claim.
        LOADING_INPUTS: Resolving the pinned inputs.
        REQUESTING_MODEL: A provider call is in flight.
        VALIDATING: Checking the model output against its schema and policy.
        COMMITTING: Writing authoritative state.
        READY: The result is committed and readable.
    """

    QUEUED = "queued"
    LOADING_INPUTS = "loading_inputs"
    REQUESTING_MODEL = "requesting_model"
    VALIDATING = "validating"
    COMMITTING = "committing"
    READY = "ready"


#: The stage order `children` returns, taken from `WorkItemStage`'s declaration order: the two
#: extraction children first and the gap child that joins them last. Rendering it from the enum
#: keeps one order rather than a second list that could drift from it.
_STAGE_ORDER: Final[dict[str, int]] = {
    stage.value: position for position, stage in enumerate(WorkItemStage)
}

#: The states of work that is still in flight, and therefore still joinable by a compatible start.
#:
#: A second replay key may join a run only while its queue row is in one of these states: a terminal
#: row reports a result or a failure that the new key would otherwise claim to have started.
ACTIVE_WORK_STATES: Final[frozenset[WorkItemState]] = frozenset(
    {WorkItemState.QUEUED, WorkItemState.RUNNING}
)

#: The states an explicit retry may continue, and the only ones a status read calls retryable.
#:
#: `failed` ended without an authoritative result and `interrupted` was dispatched and never
#: resolved; both are continuable by a new attempt over the same pins. `needs_input` is excluded
#: because its next step is the caller's input, not another dispatch, and every other state is
#: either still in flight or already has an outcome a second attempt would duplicate.
RETRYABLE_WORK_STATES: Final[frozenset[WorkItemState]] = frozenset(
    {WorkItemState.FAILED, WorkItemState.INTERRUPTED}
)

#: The states whose work already produced a result an explicit retry may adopt.
#:
#: `partial` is included because a partial result is still a committed outcome; the reuse decision
#: refuses it (`incomplete`), so listing it here only lets that decision state its reason instead of
#: hiding the row from it.
RESULT_READY_WORK_STATES: Final[frozenset[WorkItemState]] = frozenset(
    {WorkItemState.COMPLETE, WorkItemState.PARTIAL}
)


@dataclass(frozen=True, slots=True)
class AnalysisWorkItem:
    """One durable registry row: the membership record of one unit of asynchronous analysis work.

    Every field is a stored column, so the value is exactly what a restart sees; the fields that are
    `None` are the ones the schema leaves nullable, and each of them means "not recorded yet" rather
    than an invented zero or empty value.

    Attributes:
        work_item_id: Application-issued `work:<uuid7>` identity of this row.
        owner_id: Owner the row is scoped to; written from the authorised scope, never a payload.
        journey_id: Journey the row is scoped to; every row is journey-scoped.
        kind: Operation family of this row.
        stage: Child stage inside a parent, or `None` on a parent or a standalone row.
        parent_work_item_id: Parent this row is a step of, or `None`.
        retry_of_work_item_id: Attempt this row continues, or `None` for a first attempt.
        run_id: The `operation_runs` row whose pins and provenance this work commits through.
        state: Closed outcome vocabulary the row currently reports.
        phase: Closed execution marker, or `None` when the row has published none.
        revision: Optimistic version of this row; `1` for a freshly appended row.
        attempt_generation: Claim generation that fences a stale claimant's write.
        lease_token: Opaque token of the claim currently holding the row, or `None` when unclaimed.
        lease_expires_at: Instant that claim lapses, or `None` while there is no claim.
        dispatch_started_at: Instant a provider call was durably marked, or `None`.
        reservation_id: Identifier of the open spend hold, or `None` when no hold is open. A hold
            that has settled or released keeps its amount and clears this identifier.
        reserved_cost_micros: The ceiling of the open hold in integer micro-USD, and once the hold
            settles the amount it settled at, or `None` while no hold has been recorded.
        compatibility_digest: Content-free digest of the pins this work applies, or `None`.
        error_code: Closed failure code, or `None` while the work has not failed.
        created_at: Instant the row was appended, or `None` to default it from the caller's `now`.
        updated_at: Instant the row last changed, or `None` to default it from the caller's `now`.
    """

    work_item_id: str
    owner_id: str
    journey_id: str
    kind: WorkItemKind
    stage: WorkItemStage | None
    parent_work_item_id: str | None
    retry_of_work_item_id: str | None
    run_id: str | None
    state: WorkItemState
    phase: WorkItemPhase | None
    revision: int
    attempt_generation: int
    lease_token: str | None
    lease_expires_at: datetime | None
    dispatch_started_at: datetime | None
    reservation_id: str | None
    reserved_cost_micros: int | None
    compatibility_digest: str | None
    error_code: ErrorCode | None
    created_at: datetime | None
    updated_at: datetime | None

    def __post_init__(self) -> None:
        """Refuse a work item whose values the database would refuse anyway.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` naming the offending field when an identifier is
                blank, the revision is not positive, the attempt generation or the held cost is
                negative, a timestamp is naive, or `error_code` is not a closed code. A `bool` is
                refused where an integer belongs, because `bool` is an `int` subclass and would
                otherwise slip through as `0` or `1`.
        """
        for field in (
            "work_item_id",
            "owner_id",
            "journey_id",
            "parent_work_item_id",
            "retry_of_work_item_id",
            "run_id",
            "lease_token",
            "reservation_id",
            "compatibility_digest",
        ):
            value = getattr(self, field)
            if value is not None and not value.strip():
                raise _invalid(field)
        _require_positive_int(self.revision, field="revision")
        _require_count(self.attempt_generation, field="attempt_generation")
        if self.reserved_cost_micros is not None:
            _require_count(self.reserved_cost_micros, field="reserved_cost_micros")
        for field in ("lease_expires_at", "dispatch_started_at", "created_at", "updated_at"):
            value = getattr(self, field)
            if value is not None and value.utcoffset() is None:
                raise _invalid(field)
        if self.error_code is not None:
            _require_error_code(self.error_code)


class AnalysisWorkItemStore:
    """Scope-filtered reads and one idempotent append over the analysis work registry.

    One instance wraps one engine and holds no per-call state, so it is safe to share. Every method
    takes the caller's scope — or a value that states its own scope — and filters on it inside the
    statement.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the store to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; the pool supplies every connection.
        """
        self._engine = engine

    def append(self, item: AnalysisWorkItem, *, now: datetime) -> AnalysisWorkItem:
        """Append one work item inside its own short write transaction, idempotently.

        Re-appending a row that is already stored at the same identifier returns the stored row
        unchanged: this path never overwrites, because the row's lease, generation and hold are the
        facts a worker is fenced by. An identifier already held outside the item's scope raises the
        same `NotFoundFailure` a read raises, so this path cannot be used to learn about a foreign
        row.

        Args:
            item: Registry row to append; its scope columns, closed values and counters are already
                validated by the record itself.
            now: Commit instant supplied by the caller's clock, used for `created_at` and
                `updated_at` when the item states neither.

        Returns:
            The stored row, decoded, with both of its timestamps set.

        Raises:
            NotFoundFailure: If the identifier is already recorded outside this item's scope.
            ValueError: If `now` is naive, because a stored instant without an offset would compare
                as local time on one machine and UTC on another.
            RuntimeError: If the insert collides under the write lock, which the guarded read above
                makes a defect rather than a lost race.
        """
        created_at = item.created_at if item.created_at is not None else now
        updated_at = item.updated_at if item.updated_at is not None else now
        values = _column_values(item, created_at=created_at, updated_at=updated_at)
        with write_transaction(self._engine) as connection:
            stored = _row_for(connection, item.work_item_id)
            if stored is not None:
                if not _matches_scope(stored, item):
                    raise NotFoundFailure()
                return _decoded(stored)
            try:
                connection.execute(insert(ANALYSIS_WORK_ITEMS).values(**values))
            except IntegrityError as error:
                # `BEGIN IMMEDIATE` holds the write lock across the guarded read above, so a refusal
                # here can only be a foreign row or a bad reference, never a lost race.
                raise RuntimeError(
                    "the work item insert collided inside BEGIN IMMEDIATE; the lookup under the "
                    "same write lock should have been the only decision about this identifier"
                ) from error
            appended = _row_for(connection, item.work_item_id)
        if appended is None:
            raise RuntimeError(
                "the work item row was written inside BEGIN IMMEDIATE and not read back on the "
                "same connection; the insert and the read must share one transaction"
            )
        return _decoded(appended)

    def read(self, scope: Scope, work_item_id: str) -> AnalysisWorkItem:
        """Read one work item inside the caller's scope.

        Args:
            scope: Authenticated owner and journey; the statement filters on both.
            work_item_id: `work:<uuid7>` identifier to read.

        Returns:
            The stored row, decoded.

        Raises:
            NotFoundFailure: If the row is not visible in the scope. A foreign row and an unknown
                identifier raise the identical failure with no details (D-06).
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        with read_transaction(self._engine) as connection:
            row = connection.execute(
                select(ANALYSIS_WORK_ITEMS).where(
                    *_scope_filters(scope), ANALYSIS_WORK_ITEMS.c.work_item_id == work_item_id
                )
            ).one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _decoded(row)

    def latest(self, scope: Scope, kind: str) -> AnalysisWorkItem | None:
        """Return the newest work item of one kind inside the caller's scope.

        This is the recovery read a reload or a status poll performs: the row a client should
        reattach to without holding an identifier from a previous page load.

        Args:
            scope: Authenticated owner and journey; the statement filters on both.
            kind: Operation family to narrow to, one of `WorkItemKind`'s values.

        Returns:
            The row with the newest `created_at`, breaking a tie on the work item identifier so two
            reads at one frozen instant still agree, or `None` when the scope holds none.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` with `field="kind"` when the kind is outside the
                closed vocabulary, because a guessed family would silently return the wrong row.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        family = _kind(kind)
        with read_transaction(self._engine) as connection:
            row = connection.execute(
                select(ANALYSIS_WORK_ITEMS)
                .where(*_scope_filters(scope), ANALYSIS_WORK_ITEMS.c.kind == family.value)
                .order_by(
                    ANALYSIS_WORK_ITEMS.c.created_at.desc(),
                    ANALYSIS_WORK_ITEMS.c.work_item_id.desc(),
                )
                .limit(1)
            ).one_or_none()
        return None if row is None else _decoded(row)

    def children(self, scope: Scope, parent_work_item_id: str) -> tuple[AnalysisWorkItem, ...]:
        """Return the child rows of one parent, ordered by stage and then identifier.

        The stage order is the workflow's own — `job`, `candidate`, `gaps` — rather than SQLite's
        alphabetical order, because a reader renders the steps in the order they run and `candidate`
        sorts before `job` by text alone. A parent this scope cannot see simply has no visible
        children, which is the same answer a foreign parent gives.

        Args:
            scope: Authenticated owner and journey; the statement filters on both.
            parent_work_item_id: Parent whose children are read.

        Returns:
            The visible children, ordered by stage then `work_item_id`, or an empty tuple.

        Raises:
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        stage_rank = case(_STAGE_ORDER, value=ANALYSIS_WORK_ITEMS.c.stage, else_=len(_STAGE_ORDER))
        with read_transaction(self._engine) as connection:
            rows = connection.execute(
                select(ANALYSIS_WORK_ITEMS)
                .where(
                    *_scope_filters(scope),
                    ANALYSIS_WORK_ITEMS.c.parent_work_item_id == parent_work_item_id,
                )
                .order_by(stage_rank, ANALYSIS_WORK_ITEMS.c.work_item_id)
            ).all()
        return tuple(_decoded(row) for row in rows)

    def for_run(self, scope: Scope, run_id: str) -> AnalysisWorkItem:
        """Read the one work item that carries the work of a reserved operation run.

        This is the read admission and a status route perform after a start: the run identifier is
        the handle a caller holds, and the queue row is where its state, revision and progress live.

        Args:
            scope: Authenticated owner and journey; the statement filters on both.
            run_id: `run:<uuid7>` identifier of the reserved operation run.

        Returns:
            The stored row that names that run.

        Raises:
            NotFoundFailure: If no row of this scope names the run. A foreign row, a foreign run
                and an unknown run raise the identical failure with no details (D-06).
            InvalidDocumentFailure: If a stored column cannot be decoded.
            RuntimeError: If the scope holds more than one row for the run, which admission never
                writes; a second row would make "the work of this run" ambiguous.
        """
        with read_transaction(self._engine) as connection:
            rows = connection.execute(
                select(ANALYSIS_WORK_ITEMS)
                .where(*_scope_filters(scope), ANALYSIS_WORK_ITEMS.c.run_id == run_id)
                .order_by(ANALYSIS_WORK_ITEMS.c.work_item_id)
            ).all()
        if not rows:
            raise NotFoundFailure()
        if len(rows) > 1:
            raise RuntimeError(AMBIGUOUS_RUN_MESSAGE)
        return _decoded(rows[0])

    def active_with_digest(
        self, scope: Scope, kind: str, digest: str
    ) -> tuple[AnalysisWorkItem, ...]:
        """Read the in-flight work one compatibility digest already describes.

        This is the single-flight lookup admission performs before it reserves anything: the answer
        is candidate work only. Whether a candidate may really be joined is decided by the write
        transaction that would record the alias, because only there is the row's state still true.

        Args:
            scope: Authenticated owner and journey; the statement filters on both.
            kind: Operation family to narrow to, one of `WorkItemKind`'s values.
            digest: Compatibility digest this start computed from its own pins.

        Returns:
            The rows of this scope and family that carry that digest and are still queued or
            running, newest first, with the identifier breaking a tie. The index on
            `compatibility_digest` serves the read; the state filter is applied in the statement so
            a terminal row is never even a candidate.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` with `field="kind"` when the kind is outside the
                closed vocabulary.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        family = _kind(kind)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(
                select(ANALYSIS_WORK_ITEMS)
                .where(
                    *_scope_filters(scope),
                    ANALYSIS_WORK_ITEMS.c.kind == family.value,
                    ANALYSIS_WORK_ITEMS.c.compatibility_digest == digest,
                    ANALYSIS_WORK_ITEMS.c.state.in_(
                        sorted(state.value for state in ACTIVE_WORK_STATES)
                    ),
                )
                .order_by(
                    ANALYSIS_WORK_ITEMS.c.created_at.desc(),
                    ANALYSIS_WORK_ITEMS.c.work_item_id.desc(),
                )
            ).all()
        return tuple(_decoded(row) for row in rows)

    def result_ready_with_digest(
        self, scope: Scope, kind: str, digest: str
    ) -> tuple[AnalysisWorkItem, ...]:
        """Read the work one compatibility digest already finished with a result.

        This is the read an explicit retry performs before it pays for the same analysis again: a
        prior attempt may have been interrupted while a *compatible* attempt over the same pins
        committed its result, and that committed work is what the retry adopts instead of
        dispatching. `complete` and `partial` are the registry's result-ready states; whether the
        run's result document really exists is the caller's read, because only the run store knows.

        Args:
            scope: Authenticated owner and journey; the statement filters on both.
            kind: Operation family to narrow to, one of `WorkItemKind`'s values.
            digest: Minimal compatibility digest the retry recomputed from the prior pins.

        Returns:
            The rows of this scope and family that carry that digest and report a result-ready
            state, newest first, with the identifier breaking a tie.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` with `field="kind"` when the kind is outside the
                closed vocabulary.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        family = _kind(kind)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(
                select(ANALYSIS_WORK_ITEMS)
                .where(
                    *_scope_filters(scope),
                    ANALYSIS_WORK_ITEMS.c.kind == family.value,
                    ANALYSIS_WORK_ITEMS.c.compatibility_digest == digest,
                    ANALYSIS_WORK_ITEMS.c.state.in_(
                        sorted(state.value for state in RESULT_READY_WORK_STATES)
                    ),
                )
                .order_by(
                    ANALYSIS_WORK_ITEMS.c.created_at.desc(),
                    ANALYSIS_WORK_ITEMS.c.work_item_id.desc(),
                )
            ).all()
        return tuple(_decoded(row) for row in rows)

    def claim_next(
        self,
        *,
        holder: str,
        now: datetime,
        lease_seconds: int,
        kinds: Collection[WorkItemKind] = (WorkItemKind.JOB,),
    ) -> AnalysisWorkItem | None:
        """Claim the oldest eligible work item, or report that none is claimable now.

        This is the queue's one dispatch decision, taken inside one `BEGIN IMMEDIATE` so two
        claimants cannot both read the same row as eligible. The row is eligible while it is
        `queued`, or while it is `running` and its lease has lapsed (or was released, which clears
        the expiry without touching the state). The claim increments `attempt_generation`, which is
        the fence every later write of this claim is compared with, mints a fresh `lease_token` that
        embeds `holder`, and leaves the row `running` at phase `queued`.

        A claim is a poll, not a conflict: when nothing is eligible, or the only eligible row is
        held by a live lease, this returns `None` instead of raising, so a worker's idle tick cannot
        turn another holder's live claim into an error.

        Args:
            holder: Claimant identity this claim is recorded under. It is embedded in the token and
                is never stored as a separate column, so the row states no operator, host or user.
            now: Claim instant supplied by the caller's clock; the lease expires from it.
            lease_seconds: How long the claim is live, in whole seconds; at least one.
            kinds: Operation families this claim may take. Only `job` parents have an executor, so
                `review` work stays `queued` until its own card wires one.

        Returns:
            The claimed row, decoded from the same transaction, or `None` when nothing was
            claimable.

        Raises:
            ValueError: If `lease_seconds` is not positive, or `now` is naive. Both are caller
                defects: a zero-second lease would hand out a claim that is already stale, and a
                naive instant would compare as local time on one machine and UTC on another.
            InvalidDocumentFailure: If a stored column cannot be decoded.
            RuntimeError: If the row changed between this transaction's own read and its write,
                which the `BEGIN IMMEDIATE` write lock makes impossible.
        """
        if lease_seconds < 1:
            raise ValueError("a work item lease lasts at least one second")
        expires_at = now + timedelta(seconds=lease_seconds)
        families = sorted({kind.value for kind in kinds})
        if not families:
            return None
        with write_transaction(self._engine) as connection:
            row = connection.execute(
                select(ANALYSIS_WORK_ITEMS)
                .where(
                    ANALYSIS_WORK_ITEMS.c.kind.in_(families),
                    _claimable(now),
                )
                .order_by(ANALYSIS_WORK_ITEMS.c.created_at, ANALYSIS_WORK_ITEMS.c.work_item_id)
                .limit(1)
            ).one_or_none()
            if row is None:
                return None
            stored = _decoded(row)
            claimed = replace(
                stored,
                state=WorkItemState.RUNNING,
                phase=WorkItemPhase.QUEUED,
                revision=stored.revision + 1,
                attempt_generation=stored.attempt_generation + 1,
                lease_token=_lease_token(holder),
                lease_expires_at=expires_at,
                updated_at=now,
            )
            changed = connection.execute(
                update(ANALYSIS_WORK_ITEMS)
                .where(
                    ANALYSIS_WORK_ITEMS.c.work_item_id == claimed.work_item_id,
                    ANALYSIS_WORK_ITEMS.c.attempt_generation == stored.attempt_generation,
                )
                .values(**_written_columns(claimed, now=now))
            ).rowcount
            if changed != 1:
                raise RuntimeError(CLAIM_WRITE_DEFECT_MESSAGE)
            written = _row_for(connection, claimed.work_item_id)
        if written is None:
            raise RuntimeError(CLAIM_WRITE_DEFECT_MESSAGE)
        return _decoded(written)

    def renew(
        self,
        item: AnalysisWorkItem,
        *,
        holder: str,
        now: datetime,
        lease_seconds: int,
    ) -> AnalysisWorkItem:
        """Extend one live claim's lease, fenced by its generation and token.

        Args:
            item: The claimed row, carrying the generation and token this claim was given.
            holder: Claimant identity the row's token must name.
            now: Renewal instant supplied by the caller's clock.
            lease_seconds: How long the lease is live from `now`, in whole seconds; at least one.

        Returns:
            The stored row, with its new expiry and revision.

        Raises:
            StaleLeaseFailure: If the row's generation or token no longer match the claim, if it
                already holds another claim, or if it was deleted; nothing is written.
            ValueError: If `lease_seconds` is not positive, or `now` is naive.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        if lease_seconds < 1:
            raise ValueError("a work item lease lasts at least one second")
        return self._write_claim(
            item,
            holder=holder,
            generation=item.attempt_generation,
            changes={
                "lease_expires_at": _timestamp_text(now + timedelta(seconds=lease_seconds)),
                "revision": item.revision + 1,
                "updated_at": _timestamp_text(now),
            },
        )

    def claim_child(
        self,
        item: AnalysisWorkItem,
        *,
        holder: str,
        now: datetime,
        lease_seconds: int,
    ) -> AnalysisWorkItem:
        """Claim one named child row so its own attempt can publish under that claim.

        A child of a workflow is claimed by the workflow attempt that runs it, not by an idle poll,
        so there is no "oldest eligible row" to choose: the parent names the child it is about to
        execute and this claim takes exactly that one. The write is conditional on the attempt
        generation the caller read, so two attempts cannot both claim one child, and the row is
        eligible while no other claim is live on it. The workflow that claims it has already decided
        that this stage must run, so a row that still holds an earlier result is re-claimable too:
        the stage's replay key, not a state check, is what keeps an unchanged result from being paid
        for twice.

        Only a row that names a stage is claimable this way, which is what keeps a parent row out
        of a child claim even when a caller passes its identifier. A fresh attempt also clears a
        dispatch marker the previous attempt left behind: the marker states "a call may have been
        made for the attempt now running", and this claim is a new attempt whose own mark is
        written by `begin_dispatch`.

        Args:
            item: The child row this caller read and is about to execute.
            holder: Claimant identity the row's new token records.
            now: Claim instant supplied by the caller's clock; the lease expires from it.
            lease_seconds: How long the claim is live, in whole seconds; at least one.

        Returns:
            The claimed row, decoded from the same transaction.

        Raises:
            ValueError: If `lease_seconds` is not positive, or `now` is naive.
            StaleLeaseFailure: If the row is no longer claimable — it moved on, another attempt
                holds a live claim, or it already committed a result; nothing is written.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        if lease_seconds < 1:
            raise ValueError("a work item lease lasts at least one second")
        expires_at = now + timedelta(seconds=lease_seconds)
        claimed = replace(
            item,
            state=WorkItemState.RUNNING,
            phase=WorkItemPhase.QUEUED,
            revision=item.revision + 1,
            attempt_generation=item.attempt_generation + 1,
            lease_token=_lease_token(holder),
            lease_expires_at=expires_at,
            dispatch_started_at=None,
            updated_at=now,
        )
        changes = _written_columns(claimed, now=now)
        # The hold columns belong to the reservation port, exactly as `publish` documents: a claim
        # that restated them would re-open or close a hold nobody decided about.
        del changes["reservation_id"]
        del changes["reserved_cost_micros"]
        with write_transaction(self._engine) as connection:
            changed = connection.execute(
                update(ANALYSIS_WORK_ITEMS)
                .where(
                    ANALYSIS_WORK_ITEMS.c.work_item_id == item.work_item_id,
                    ANALYSIS_WORK_ITEMS.c.owner_id == item.owner_id,
                    ANALYSIS_WORK_ITEMS.c.journey_id == item.journey_id,
                    ANALYSIS_WORK_ITEMS.c.attempt_generation == item.attempt_generation,
                    _child_claimable(now),
                )
                .values(**changes)
            ).rowcount
            if changed != 1:
                raise StaleLeaseFailure(operation=item.kind.value)
            written = _row_for(connection, item.work_item_id)
        if written is None:
            raise StaleLeaseFailure(operation=item.kind.value)
        return _decoded(written)

    def publish(
        self,
        item: AnalysisWorkItem,
        *,
        holder: str,
        generation: int,
        now: datetime,
        state: WorkItemState | None = None,
        phase: WorkItemPhase | None = None,
        error_code: ErrorCode | None = None,
    ) -> AnalysisWorkItem:
        """Publish the state, phase and closed failure code a status read renders.

        The write is conditional on the claim this caller was given — its work item, generation,
        token, owner and journey — so a claimant whose lease lapsed, whose row was reclaimed, or
        whose row was deleted publishes nothing and raises `StaleLeaseFailure`. A member left `None`
        keeps its stored value, which is what lets one tick move a phase without restating a state.

        Publishing a terminal state clears the claim's token and expiry, because a finished row
        holds no lease; a row that stays in flight keeps the fence that protects it. The two hold
        columns are never written here: they belong to the reservation port, and an outcome write
        that restated the values this claim read would undo a settlement that ran in between.

        Args:
            item: The claimed row read by this claim.
            holder: Claimant identity the row's token must name.
            generation: Attempt generation this claim was given by `claim_next` or `claim_child`.
            now: Publication instant supplied by the caller's clock.
            state: State to publish, or `None` to leave the stored one.
            phase: Execution marker to publish, or `None` to leave the stored one.
            error_code: Closed failure code to record, or `None` to leave the stored one.

        Returns:
            The stored row, decoded from the same transaction.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` if a published value is outside its closed
                vocabulary.
            StaleLeaseFailure: If the claim is no longer live; nothing is written.
            ValueError: If `now` is naive.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        _require_claim(item, holder)
        published_state = item.state if state is None else state
        terminal = published_state not in ACTIVE_WORK_STATES
        updated = replace(
            item,
            state=published_state,
            phase=item.phase if phase is None else phase,
            error_code=item.error_code if error_code is None else error_code,
            revision=item.revision + 1,
            lease_token=None if terminal else item.lease_token,
            lease_expires_at=None if terminal else item.lease_expires_at,
            updated_at=now,
        )
        changes = _written_columns(updated, now=now)
        # The two hold columns belong to the reservation port, which writes them in its own
        # transaction: a publish that restated the values this claim read would undo a settlement
        # that ran between that read and this write, re-opening a closed hold. The outcome write
        # therefore never carries them.
        del changes["reservation_id"]
        del changes["reserved_cost_micros"]
        return self._write_claim(
            item,
            holder=holder,
            generation=generation,
            changes=changes,
        )

    def attach_run(
        self,
        item: AnalysisWorkItem,
        *,
        holder: str,
        generation: int,
        now: datetime,
        run_id: str,
    ) -> AnalysisWorkItem:
        """Record the run one child's attempt commits through, on that claim's own row.

        A child row is appended before the attempt that will commit through its own run identifier
        exists, so the identifier cannot be written at append time. It is written here, when the
        attempt settles: it is the durable result identifier a status read addresses and the one a
        later gap join is given, so a reader never has to guess which run a step produced.

        The write is fenced exactly like `publish`: the claim's work item, owner, journey,
        generation and token. A claimant whose lease lapsed or whose row was reclaimed records
        nothing.

        Args:
            item: The claimed child row.
            holder: Claimant identity the row's token must name.
            generation: Attempt generation this claim was given by `claim_child`.
            now: Instant the row's last change records.
            run_id: `run:<uuid7>` identifier the attempt committed through; non-blank.

        Returns:
            The stored row, decoded from the same transaction.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` if the run identifier is blank.
            StaleLeaseFailure: If the claim is no longer live; nothing is written.
            ValueError: If `now` is naive.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        updated = replace(item, run_id=run_id, revision=item.revision + 1, updated_at=now)
        return self._write_claim(
            item,
            holder=holder,
            generation=generation,
            changes=_written_columns(updated, now=now),
        )

    def begin_dispatch(
        self,
        item: AnalysisWorkItem,
        *,
        holder: str,
        generation: int,
        now: datetime,
        reservation_id: str | None,
    ) -> AnalysisWorkItem:
        """Stamp the durable dispatch marker on one live claim, proving its spend hold.

        This is the write that stands between a budget decision and a provider call: after it, the
        row states that a call may have been made, so a process that dies without publishing an
        outcome leaves an *interrupted* dispatch rather than a silently reclaimable row. The hold
        and the marker are two adjacent short transactions, never one without the other: the
        reservation port commits the hold under its own `BEGIN IMMEDIATE`, which is the budget
        decision, and this statement then writes the marker under the registry's write lock while
        requiring the row's stored `reservation_id` to be exactly the identifier the port answered
        (`NULL` for a serial scope that holds nothing). No marker can therefore describe a call
        nobody budgeted, and a caller whose hold was refused never reaches this method. A process
        that dies between the two leaves a hold with no marker, which the next claim re-admits as
        `already_reserved` and then marks: the hold is neither leaked nor paid for twice.

        Args:
            item: The row this tick claimed, whose generation and token are the fence.
            holder: Claimant identity the row's token must name.
            generation: Attempt generation this claim was given by `claim_next`.
            now: Instant the dispatch is marked, recorded as the marker and the row's last change.
            reservation_id: Open hold the port admitted for this call, or `None` when the scope
                admits the call serially and holds nothing.

        Returns:
            The stored row, decoded from the same transaction, now carrying its marker.

        Raises:
            StaleLeaseFailure: If the claim is no longer live, the row already carries a marker, or
                its hold is not the one named; nothing is written and no provider call may follow.
            ValueError: If `now` is naive or the named hold identifier is blank.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        _require_claim(item, holder)
        if reservation_id is not None and not reservation_id.strip():
            raise ValueError("a dispatch marker names a non-blank hold identifier or none at all")
        held = (
            ANALYSIS_WORK_ITEMS.c.reservation_id.is_(None)
            if reservation_id is None
            else ANALYSIS_WORK_ITEMS.c.reservation_id == reservation_id
        )
        with write_transaction(self._engine) as connection:
            changed = connection.execute(
                update(ANALYSIS_WORK_ITEMS)
                .where(
                    *_claim_filters(item, generation),
                    ANALYSIS_WORK_ITEMS.c.dispatch_started_at.is_(None),
                    held,
                )
                .values(
                    dispatch_started_at=_timestamp_text(now),
                    revision=item.revision + 1,
                    updated_at=_timestamp_text(now),
                )
            ).rowcount
            if changed != 1:
                raise StaleLeaseFailure(operation=item.kind.value)
            written = _row_for(connection, item.work_item_id)
        if written is None:
            raise StaleLeaseFailure(operation=item.kind.value)
        return _decoded(written)

    def release(
        self, item: AnalysisWorkItem, *, holder: str, generation: int, now: datetime
    ) -> None:
        """Give one claim's lease back without changing what the row reports.

        The state is deliberately untouched: releasing says "this claimant is no longer executing",
        not "the work finished". The row therefore keeps the state it reached and loses its fence,
        which makes a `running` row with no expiry eligible for the next claim — the recovery rule a
        restart relies on. An explicit retry is INF-A05's and never runs through this method.

        Args:
            item: The claimed row read by this claim.
            holder: Claimant identity the row's token must name.
            generation: Attempt generation this claim was given by `claim_next`.
            now: Release instant supplied by the caller's clock.

        Raises:
            StaleLeaseFailure: If the claim is no longer live; nothing is written.
            ValueError: If `now` is naive.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        _require_claim(item, holder)
        released = replace(
            item,
            revision=item.revision + 1,
            lease_token=None,
            lease_expires_at=None,
            updated_at=now,
        )
        self._write_claim(
            item,
            holder=holder,
            generation=generation,
            changes=_written_columns(released, now=now),
        )

    def _write_claim(
        self,
        item: AnalysisWorkItem,
        *,
        holder: str,
        generation: int,
        changes: dict[str, object],
    ) -> AnalysisWorkItem:
        """Write one fenced change to a claimed row and read it back in the same transaction.

        Args:
            item: The claimed row; its generation and token are the fence.
            holder: Claimant identity the row's token must name.
            generation: Attempt generation the caller believes it holds.
            changes: Column values to write, already rendered and validated by the caller's record.

        Returns:
            The stored row, decoded from the same transaction.

        Raises:
            StaleLeaseFailure: If no row carries the claim's generation and token in its scope, or
                the row cannot be read back; nothing is written in the first case.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        with write_transaction(self._engine) as connection:
            changed = connection.execute(
                update(ANALYSIS_WORK_ITEMS)
                .where(*_claim_filters(item, generation))
                .values(**changes)
            ).rowcount
            if changed != 1:
                raise StaleLeaseFailure(operation=item.kind.value)
            written = _row_for(connection, item.work_item_id)
        if written is None:
            raise StaleLeaseFailure(operation=item.kind.value)
        return _decoded(written)


def _column_values(
    item: AnalysisWorkItem, *, created_at: datetime, updated_at: datetime
) -> dict[str, object]:
    """Render one validated work item as the column values an insert binds.

    Args:
        item: Row to render; its closed values are already proved by the record itself.
        created_at: Instant the row records, defaulted from the caller's `now` when it states none.
        updated_at: Instant of the row's last change, defaulted the same way.

    Returns:
        Column name to value, with every instant rendered as the ISO-8601 UTC text the schema stores
        and every closed value stored as its member value rather than as an enum instance.

    Raises:
        ValueError: If either instant is naive, which `_timestamp_text` refuses.
    """
    return {
        "work_item_id": item.work_item_id,
        "owner_id": item.owner_id,
        "journey_id": item.journey_id,
        "kind": item.kind.value,
        "stage": None if item.stage is None else item.stage.value,
        "parent_work_item_id": item.parent_work_item_id,
        "retry_of_work_item_id": item.retry_of_work_item_id,
        "run_id": item.run_id,
        "state": item.state.value,
        "phase": None if item.phase is None else item.phase.value,
        "revision": item.revision,
        "attempt_generation": item.attempt_generation,
        "lease_token": item.lease_token,
        "lease_expires_at": _optional_timestamp(item.lease_expires_at),
        "dispatch_started_at": _optional_timestamp(item.dispatch_started_at),
        "reservation_id": item.reservation_id,
        "reserved_cost_micros": item.reserved_cost_micros,
        "compatibility_digest": item.compatibility_digest,
        "error_code": None if item.error_code is None else item.error_code.value,
        "created_at": _timestamp_text(created_at),
        "updated_at": _timestamp_text(updated_at),
    }


def _optional_timestamp(value: datetime | None) -> str | None:
    """Render one optional instant as stored text.

    Args:
        value: Instant to render, or `None` for a column that holds no instant.

    Returns:
        The ISO-8601 UTC text, or `None`.

    Raises:
        ValueError: If the instant is naive; an offset-free stored time would compare as local time
            on one machine and UTC on another.
    """
    return None if value is None else _timestamp_text(value)


def write_work_item(
    connection: Connection, item: AnalysisWorkItem, *, now: datetime
) -> AnalysisWorkItem:
    """Insert one work item on a connection the caller already holds, inside its transaction.

    This is the admission path's writer. The admission commits one change set — the replay key row,
    the reserved operation run and this queue membership — inside one `BEGIN IMMEDIATE`, so the row
    has to be written on that transaction's connection rather than through `append`, which owns a
    transaction of its own. Everything `append` decides about the row (the rendered columns, the
    instant defaults, the decode-back check) is reused here; only the transaction boundary differs.

    Args:
        connection: Connection inside the caller's `BEGIN IMMEDIATE` write transaction.
        item: Registry row to insert; its scope columns, closed values and counters are already
            validated by the record itself.
        now: Commit instant supplied by the caller's clock, used for `created_at` and `updated_at`
            when the item states neither.

    Returns:
        The stored row, decoded from the same connection.

    Raises:
        NotFoundFailure: If the identifier, its owner or its journey is not visible in this
            transaction; the row is refused rather than written against a missing reference. A
            foreign row and a missing one raise the identical failure.
        RuntimeError: If the insert is refused for a reason the guarded read does not explain. The
            write lock makes a lost race impossible, so that is a defect rather than a domain
            outcome.
    """
    created_at = item.created_at if item.created_at is not None else now
    updated_at = item.updated_at if item.updated_at is not None else now
    stored = _row_for(connection, item.work_item_id)
    if stored is not None:
        if not _matches_scope(stored, item):
            raise NotFoundFailure()
        return _decoded(stored)
    try:
        connection.execute(
            insert(ANALYSIS_WORK_ITEMS).values(
                **_column_values(item, created_at=created_at, updated_at=updated_at)
            )
        )
    except IntegrityError as error:
        # The caller's transaction holds the write lock, so this cannot be a lost race: it is a
        # missing reference or a value the registry does not admit, and neither driver message may
        # reach a caller.
        raise RuntimeError(WORK_ITEM_WRITE_DEFECT_MESSAGE) from error
    written = _row_for(connection, item.work_item_id)
    if written is None:
        raise RuntimeError(WORK_ITEM_WRITE_DEFECT_MESSAGE)
    return _decoded(written)


def _claimable(now: datetime) -> ColumnElement[bool]:
    """Return the predicate one claim applies to decide which rows are eligible.

    A queued row is always eligible. A `running` row is eligible once its lease has lapsed, or
    when it holds no expiry at all: a released claim clears the expiry and leaves the state alone,
    so that row is abandoned execution rather than live work. Every other state is terminal or a
    step that no executor of this registry owns, so it is never claimed.

    A row that names a stage is a workflow's child, and the workflow attempt that runs it names it
    with `claim_child`; a poll never takes one, because a child claimed here would be executed as
    if it were the top-level operation it belongs to.

    Args:
        now: Claim instant supplied by the caller's clock; compared with the stored expiry text.

    Returns:
        The eligibility conjunction, ready to be ANDed with the kind filter inside one statement.

    Raises:
        ValueError: If `now` is naive, which `_timestamp_text` refuses.
    """
    queued = ANALYSIS_WORK_ITEMS.c.state == WorkItemState.QUEUED.value
    running = ANALYSIS_WORK_ITEMS.c.state == WorkItemState.RUNNING.value
    lapsed = or_(
        ANALYSIS_WORK_ITEMS.c.lease_expires_at.is_(None),
        ANALYSIS_WORK_ITEMS.c.lease_expires_at <= _timestamp_text(now),
    )
    return and_(or_(queued, and_(running, lapsed)), ANALYSIS_WORK_ITEMS.c.stage.is_(None))


def _child_claimable(now: datetime) -> ColumnElement[bool]:
    """Return the predicate one named child claim applies to decide whether it may take the row.

    The workflow that claims a child has already decided that this stage must run — it consulted the
    compatibility decision before it handed the callable over — so the claim states only what the
    registry can prove: the row names a stage, and no other attempt's claim is live on it. A result
    the row already holds is therefore re-claimable here, because a stage whose stored result no
    longer answers the attempt (a stale pin, or a gap whose two inputs changed) runs again under the
    same workflow; the stage's own replay key is what keeps an unchanged result from being paid for
    twice, not a state check the registry cannot see the reason for. An adoption never claims: a
    child that is reused is read, and the outcome is published without a second attempt.

    Args:
        now: Claim instant supplied by the caller's clock; compared with the stored expiry text.

    Returns:
        The eligibility conjunction, ready to be ANDed with the row's own identity and generation.

    Raises:
        ValueError: If `now` is naive, which `_timestamp_text` refuses.
    """
    live_claim = and_(
        ANALYSIS_WORK_ITEMS.c.state == WorkItemState.RUNNING.value,
        ANALYSIS_WORK_ITEMS.c.lease_expires_at.is_not(None),
        ANALYSIS_WORK_ITEMS.c.lease_expires_at > _timestamp_text(now),
    )
    return and_(ANALYSIS_WORK_ITEMS.c.stage.is_not(None), not_(live_claim))


def _claim_filters(item: AnalysisWorkItem, generation: int) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that fence one write to the claim a caller was given.

    Args:
        item: The claimed row, whose stored token must still be the token of this claim.
        generation: Attempt generation the caller believes it holds.

    Returns:
        The row's identifier, its two scope columns, its generation and its token. Filtering the
        scope as well as the key keeps a foreign row the same stale claim rather than a widened
        write, and requiring a non-null token keeps a released or terminal row unclaimable.
    """
    return (
        ANALYSIS_WORK_ITEMS.c.work_item_id == item.work_item_id,
        ANALYSIS_WORK_ITEMS.c.owner_id == item.owner_id,
        ANALYSIS_WORK_ITEMS.c.journey_id == item.journey_id,
        ANALYSIS_WORK_ITEMS.c.attempt_generation == generation,
        ANALYSIS_WORK_ITEMS.c.lease_token == item.lease_token,
        ANALYSIS_WORK_ITEMS.c.lease_token.is_not(None),
    )


def _lease_token(holder: str) -> str:
    """Mint one opaque lease token that names the claimant that holds it.

    Args:
        holder: Claimant identity the claim is recorded under.

    Returns:
        `<holder>:claim:<random>`; the nonce makes two claims of one holder distinct, and the prefix
        lets `_require_claim` refuse a token minted for somebody else before a statement runs. It is
        a fence, not a credential: it names no owner, journey, account or host.
    """
    return f"{holder}{_LEASE_TOKEN_SEPARATOR}{secrets.token_hex(_LEASE_NONCE_BYTES)}"


def _require_claim(item: AnalysisWorkItem, holder: str) -> None:
    """Prove one caller holds the claim a row was read with.

    Args:
        item: The row the caller believes it claimed.
        holder: Claimant identity the row's token must name.

    Raises:
        StaleLeaseFailure: If the row carries no claim, or one minted for another holder. This is a
            cheap pre-check; the statement below it is the authority, because a row reclaimed or
            deleted after this read is refused there.
    """
    token = item.lease_token
    if token is None or not token.startswith(f"{holder}{_LEASE_TOKEN_SEPARATOR}"):
        raise StaleLeaseFailure(operation=item.kind.value)


def _written_columns(item: AnalysisWorkItem, *, now: datetime) -> dict[str, object]:
    """Render one claimed row as the column values a fenced write binds.

    Args:
        item: The row as it should be stored after this write, already validated by the record
            itself.
        now: Instant of the write, used when the record states none.

    Returns:
        Column name to value, reusing `_column_values` so a claimed row is rendered exactly like an
        appended one and no second copy of the column list exists.

    Raises:
        ValueError: If the write instant, or the record's own `created_at`, is naive.
    """
    created_at = item.created_at if item.created_at is not None else now
    return _column_values(item, created_at=created_at, updated_at=now)


def _scope_filters(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that confine a statement to one authorised scope.

    Args:
        scope: Authenticated owner and journey.

    Returns:
        The owner predicate plus the journey predicate. A scope that names no journey matches
        `journey_id IS NULL`, which selects nothing here because every registry row is
        journey-bound: an owner-scoped call therefore cannot read a journey's work, and the
        fail-closed answer is an empty read rather than a widened one.
    """
    journey = (
        ANALYSIS_WORK_ITEMS.c.journey_id.is_(None)
        if scope.journey_id is None
        else ANALYSIS_WORK_ITEMS.c.journey_id == scope.journey_id
    )
    return (ANALYSIS_WORK_ITEMS.c.owner_id == scope.owner_id, journey)


def _row_for(connection: Connection, work_item_id: str) -> Row[tuple[object, ...]] | None:
    """Read one row by its primary key inside the caller's transaction.

    Args:
        connection: Connection inside the caller's read or write transaction.
        work_item_id: Identifier the row is keyed by.

    Returns:
        The raw row, or `None` when no row holds that identifier. The caller decides whether the row
        is visible to it, which is why this lookup is not itself scoped: it exists to tell "already
        stored, same scope" apart from "held by somebody else".
    """
    return connection.execute(
        select(ANALYSIS_WORK_ITEMS).where(ANALYSIS_WORK_ITEMS.c.work_item_id == work_item_id)
    ).one_or_none()


def _matches_scope(row: Row[tuple[object, ...]], item: AnalysisWorkItem) -> bool:
    """Report whether a stored row carries the scope the appended item states.

    Args:
        row: Stored row, already read by its primary key.
        item: Item whose scope is being compared.

    Returns:
        True when the row's owner and journey are the item's, which is what makes a repeated append
        an idempotent no-op rather than a foreign-row read.
    """
    return str(row.owner_id) == item.owner_id and str(row.journey_id) == item.journey_id


def decoded_work_item(row: Row[tuple[object, ...]]) -> AnalysisWorkItem:
    """Decode one stored row of the registry, for a caller that already holds the connection.

    The admission path writes the queue membership inside the commit's one transaction, so it reads
    the row back on that connection rather than opening a second one. Everything this module decides
    about a stored row — the closed vocabularies, the counters, the instants — is reused; only the
    transaction boundary differs from `read`.

    Args:
        row: Raw row read from `analysis_work_items`.

    Returns:
        The decoded work item.

    Raises:
        InvalidDocumentFailure: If a column is not the shape this adapter writes, naming the column
            and never the stored value.
    """
    return _decoded(row)


def _decoded(row: Row[tuple[object, ...]]) -> AnalysisWorkItem:
    """Decode one stored row into the frozen registry record.

    Args:
        row: Raw row read from the registry.

    Returns:
        The decoded work item, with every closed vocabulary and instant judged against its
        vocabulary or format.

    Raises:
        InvalidDocumentFailure: If a column is not the shape this adapter writes, naming the column
            and never the stored value. A registry row a reader cannot trust is a defect the owner
            has to repair, not something to interpret generously.
    """
    return AnalysisWorkItem(
        work_item_id=_text(row.work_item_id, field="work_item_id"),
        owner_id=_text(row.owner_id, field="owner_id"),
        journey_id=_text(row.journey_id, field="journey_id"),
        kind=_stored_kind(row.kind),
        stage=_stored_stage(row.stage),
        parent_work_item_id=_optional_text(row.parent_work_item_id, field="parent_work_item_id"),
        retry_of_work_item_id=_optional_text(
            row.retry_of_work_item_id, field="retry_of_work_item_id"
        ),
        run_id=_optional_text(row.run_id, field="run_id"),
        state=_stored_state(row.state),
        phase=_stored_phase(row.phase),
        revision=_stored_positive_int(row.revision, field="revision"),
        attempt_generation=_stored_count(row.attempt_generation, field="attempt_generation"),
        lease_token=_optional_text(row.lease_token, field="lease_token"),
        lease_expires_at=_optional_instant(row.lease_expires_at, field="lease_expires_at"),
        dispatch_started_at=_optional_instant(row.dispatch_started_at, field="dispatch_started_at"),
        reservation_id=_optional_text(row.reservation_id, field="reservation_id"),
        reserved_cost_micros=(
            None
            if row.reserved_cost_micros is None
            else _stored_count(row.reserved_cost_micros, field="reserved_cost_micros")
        ),
        compatibility_digest=_optional_text(row.compatibility_digest, field="compatibility_digest"),
        error_code=_stored_error_code(row.error_code),
        created_at=_instant(row.created_at, field="created_at"),
        updated_at=_instant(row.updated_at, field="updated_at"),
    )


def _kind(value: str) -> WorkItemKind:
    """Decode one caller-supplied work item family.

    Args:
        value: Family name a caller asked for.

    Returns:
        The matching `WorkItemKind` member.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with `field="kind"` when the name is outside the
            closed vocabulary, so an unknown family is a typed refusal rather than an empty read.
    """
    try:
        return WorkItemKind(value)
    except ValueError as error:
        raise _invalid("kind") from error


def _stored_kind(value: object) -> WorkItemKind:
    """Decode one stored `kind` column.

    Args:
        value: Raw column value.

    Returns:
        The matching member.

    Raises:
        InvalidDocumentFailure: If the value is outside the closed vocabulary.
    """
    try:
        return WorkItemKind(_text(value, field="kind"))
    except ValueError as error:
        raise _stored_invalid("kind") from error


def _stored_stage(value: object) -> WorkItemStage | None:
    """Decode one stored `stage` column.

    Args:
        value: Raw column value, `NULL` for a parent row.

    Returns:
        The matching member, or `None`.

    Raises:
        InvalidDocumentFailure: If the value is neither `NULL` nor a member.
    """
    if value is None:
        return None
    try:
        return WorkItemStage(_text(value, field="stage"))
    except ValueError as error:
        raise _stored_invalid("stage") from error


def _stored_state(value: object) -> WorkItemState:
    """Decode one stored `state` column.

    Args:
        value: Raw column value.

    Returns:
        The matching member.

    Raises:
        InvalidDocumentFailure: If the value is outside the closed vocabulary.
    """
    try:
        return WorkItemState(_text(value, field="state"))
    except ValueError as error:
        raise _stored_invalid("state") from error


def _stored_phase(value: object) -> WorkItemPhase | None:
    """Decode one stored `phase` column.

    Args:
        value: Raw column value, `NULL` for a row that published no marker.

    Returns:
        The matching member, or `None`.

    Raises:
        InvalidDocumentFailure: If the value is neither `NULL` nor a member.
    """
    if value is None:
        return None
    try:
        return WorkItemPhase(_text(value, field="phase"))
    except ValueError as error:
        raise _stored_invalid("phase") from error


def _stored_error_code(value: object) -> ErrorCode | None:
    """Decode one stored `error_code` column into the closed error vocabulary.

    Args:
        value: Raw column value, `NULL` while the work has not failed.

    Returns:
        The matching `ErrorCode`, or `None`.

    Raises:
        InvalidDocumentFailure: If the value is neither `NULL` nor a member of D-06's vocabulary. A
            failure reason a reader does not know would make a retry decision a guess.
    """
    if value is None:
        return None
    try:
        return ErrorCode(_text(value, field="error_code"))
    except ValueError as error:
        raise _stored_invalid("error_code") from error


def _text(value: object, *, field: str) -> str:
    """Return one stored text column, refusing anything but a non-empty string.

    Args:
        value: Raw column value.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The text.

    Raises:
        InvalidDocumentFailure: If the value is not text or is empty.
    """
    if not isinstance(value, str) or not value:
        raise _stored_invalid(field)
    return value


def _optional_text(value: object, *, field: str) -> str | None:
    """Return one nullable text column, or `None` when it is null.

    Args:
        value: Raw column value.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The text, or `None`.

    Raises:
        InvalidDocumentFailure: If the value is neither null nor non-empty text.
    """
    return None if value is None else _text(value, field=field)


def _stored_positive_int(value: object, *, field: str) -> int:
    """Return one stored integer column that must be positive.

    Args:
        value: Raw column value.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The integer.

    Raises:
        InvalidDocumentFailure: If the value is not an integer or is not positive.
    """
    number = _stored_count(value, field=field)
    if number <= 0:
        raise _stored_invalid(field)
    return number


def _stored_count(value: object, *, field: str) -> int:
    """Return one stored integer column that must not be negative.

    Args:
        value: Raw column value.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The integer.

    Raises:
        InvalidDocumentFailure: If the value is not an integer or is negative. `bool` is refused
            explicitly, because it is an `int` subclass and would otherwise decode as `0` or `1`.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _stored_invalid(field)
    return value


def _instant(value: object, *, field: str) -> datetime:
    """Decode one stored timestamp into a timezone-aware instant.

    Args:
        value: Raw timestamp column value in the format `_timestamp_text` writes.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The decoded instant in UTC.

    Raises:
        InvalidDocumentFailure: If the value is not ISO-8601 text or carries no timezone.
    """
    try:
        decoded = datetime.fromisoformat(_text(value, field=field))
    except ValueError as error:
        raise _stored_invalid(field) from error
    if decoded.utcoffset() is None:
        raise _stored_invalid(field)
    return decoded.astimezone(UTC)


def _optional_instant(value: object, *, field: str) -> datetime | None:
    """Decode one nullable stored timestamp.

    Args:
        value: Raw column value.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The decoded instant, or `None` for a null column.

    Raises:
        InvalidDocumentFailure: If the value is neither null nor a decodable instant.
    """
    return None if value is None else _instant(value, field=field)


def _require_error_code(value: object) -> None:
    """Prove one caller-supplied error code is a member of the closed `ErrorCode` set.

    The parameter is typed `object` on purpose: the caller's value may come from a decoder that has
    not narrowed it, so the membership check is a runtime refusal rather than a restatement of the
    annotation.

    Args:
        value: Value the item states as its error code.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the value is not an `ErrorCode` member.
    """
    if not isinstance(value, ErrorCode):
        raise _invalid("error_code")


def _require_positive_int(value: object, *, field: str) -> None:
    """Prove one caller-supplied integer is positive.

    Args:
        value: Integer the item states.
        field: Field name, used for the failure's allowlisted detail.

    Returns:
        None.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the value is `True`/`False`, is not an integer,
            or is not positive. `bool` is refused explicitly because it is an `int` subclass.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise _invalid(field)


def _require_count(value: object, *, field: str) -> None:
    """Prove one caller-supplied integer is not negative.

    Args:
        value: Integer the item states.
        field: Field name, used for the failure's allowlisted detail.

    Returns:
        None.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the value is a boolean, is not an integer, or is
            negative. A negative generation or hold would make the fence or the cap meaningless.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid(field)


def _invalid(field: str) -> ValidationFailure:
    """Build the typed refusal one caller-supplied work item value raises.

    Args:
        field: Field that failed its contract, which is the D-06 allowlisted detail.

    Returns:
        The failure, ready to raise. The message is the module's safe text and names no value.
    """
    return ValidationFailure(
        ErrorCode.INVALID_DOCUMENT, INVALID_WORK_ITEM_MESSAGE, details={"field": field}
    )


def _stored_invalid(field: str) -> InvalidDocumentFailure:
    """Build the failure one undecodable stored column raises.

    Args:
        field: Column that could not be decoded, which is the D-06 allowlisted detail.

    Returns:
        The failure, ready to raise. The message is the module's safe stored-row text.
    """
    return InvalidDocumentFailure(STORED_WORK_ITEM_MESSAGE, field=field)
