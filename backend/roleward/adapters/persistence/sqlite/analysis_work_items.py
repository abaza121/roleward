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
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final

from sqlalchemy import ColumnElement, Connection, Engine, Row, case, insert, select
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
