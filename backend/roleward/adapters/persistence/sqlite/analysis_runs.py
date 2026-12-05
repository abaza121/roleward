"""Durable analysis runs: pins before work, append-only checkpoints, replay and typed status reads.

Engine Spec section 4.1 and plan section 4 put one rule in front of every model, search or research
call: "Save source and attempt before model calls" and "an unavailable or interrupted operation
retains saved input and last valid checkpoint". This module is that rule for the analysis
operations. It owns the `operation_runs` and `operation_run_checkpoints` rows the `0004_i1_records`
revision already provides, and it is the real `ExtractionCommitter` the I1.08 protocol declared but
left unimplemented.

Pins before work
----------------
`open_run` writes exactly two rows inside one `BEGIN IMMEDIATE`: the run row, in state
`needs_input`, and one `inputs_pinned` checkpoint. The checkpoint payload is the run's own identity
document — the operation, the exact input record versions, the policy, prompt and output-schema
identity, the stated budget and a digest of the caller's request — and it holds no input text, no
prompt text, no excerpt and no model output. It is therefore safe to store before a single model
call and safe to read back into a status response (T30, D-06). A run that cannot pin its inputs
never reaches a gateway.

Checkpoints and resume
----------------------
`operation_run_checkpoints` is append-only, ordered by `checkpoint_seq`, so "the last committed
checkpoint" is one indexed read. Three stages exist, and a run can only move forward through them:

* `inputs_pinned` — written by `open_run` before any work.
* `analysis_committed` — written by `commit_extraction` when an extraction attempt stored an
  accepted analysis; it carries that analysis and the attempt's repair count. A failed attempt
  writes no checkpoint at all, so a failure can never leave a partial analysis behind.
* `result_ready` — written by `commit_result` with the operation's rendered result document, so a
  replay returns the stored receipt instead of re-deriving it.

`open_run` decides what the caller should do next and never re-does committed work: a complete run
whose last checkpoint is `result_ready` is a `REPLAY`, a complete run whose analysis is committed
but whose result was not rendered is a `RENDER`, a run holding only its pins is a `START`, and a
failed run is terminal for its idempotency key, so a retry opens a fresh row instead of erasing the
failure record. Every decision is taken under the same write lock that would append the next row.

Derived records travel with the analysis commit
-----------------------------------------------
A successful `commit_extraction` also writes the records the operation derived from that analysis
(`ExtractionCommitRequest.derived_records`): the private `Requirement` and `CompetencyClaim` rows
I1.39 mints. They are written on the same connection, after the analysis checkpoint, so one
`BEGIN IMMEDIATE` writes the run row, the analysis and every derived record and any failure rolls
all of them back — a reader can never see an analysis whose records were never written. The rows
are already minted and validated, so this path never names an identifier; a version already stored
with the same bytes is reused (`write_record_version(..., skip_identical=True)`), which makes a
re-run write nothing, and a stored version that differs is the store's typed `ConflictFailure`
rather than a silent overwrite. A failed attempt derives nothing and writes no record.

Replay and conflict
-------------------
The request digest stored in the pinned checkpoint is the replay rule. A repeat with the same
idempotency key and the same digest continues the stored run; a repeat whose digest differs is a
`ConflictFailure` with `IDEMPOTENCY_CONFLICT` and writes nothing, exactly like the record commit
path. The digest covers identifiers, versions, policy and budget only, so two requests can be
compared without either one's text leaving the engine.

Scope and redaction
-------------------
Every statement filters `owner_id` and, for a journey-bound scope, `journey_id`, inside the
statement rather than after a fetch. A run of another owner, a run of another journey and a run
that does not exist raise the identical `NotFoundFailure` with no details, so a status read is not
an existence oracle (D-06/T22). Only closed codes are stored for a failure — never a message, a
cause or a provider echo — which is what makes a failed run safe to persist, log and return.

No clock, no provider, no background queue
------------------------------------------
The adapter never reads a wall clock: the caller supplies every instant, so the same request
produces the same bytes and a test needs no freeze. It calls no model, opens no socket and starts no
worker: the operations run inline, in the request that asked for them, and this module only records
what happened. The write transaction is short and never spans a model or search call, because every
commit here happens after the call returned.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, cast

from sqlalchemy import ColumnElement, Connection, Engine, func, insert, select, update

# The three private helpers below are the shared write rules this module must not re-spell: the
# journey guard, the stored timestamp format and the `input_versions` decoder already decide those
# facts for every other run row, so reusing them keeps one format and one refusal shape.
from roleward.adapters.persistence.sqlite.commit import (
    IDEMPOTENCY_CONFLICT_MESSAGE as IDEMPOTENCY_CONFLICT_MESSAGE,
)
from roleward.adapters.persistence.sqlite.commit import (
    IdempotencyConflictFailure,
    _decode_input_versions,  # pyright: ignore[reportPrivateUsage]
    _input_versions_json,  # pyright: ignore[reportPrivateUsage]
    _insert_operation_run,  # pyright: ignore[reportPrivateUsage]
)
from roleward.adapters.persistence.sqlite.commit import (
    OperationRun as CommitOperationRun,
)
from roleward.adapters.persistence.sqlite.metadata import (
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
)
from roleward.adapters.persistence.sqlite.store import (
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_record_version,
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import PersistedId, RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, payload_content_hash
from roleward.engine.runtime.errors import NotFoundFailure
from roleward.engine.runtime.extraction import (
    ExtractionCommitRequest,
    ExtractionRun,
    InputPin,
)

#: Safe text one derived record without an application-issued identifier reports.
DERIVED_RECORD_ID_MESSAGE: Final[str] = (
    "a record an analysis derived must carry the application-issued identifier its contract "
    "states; the commit path never names one on the record's behalf."
)

#: Safe text one undecodable stored run row reports. It names the column rule, never a value.
INVALID_RUN_MESSAGE: Final[str] = (
    "The stored analysis run does not satisfy the shape this adapter writes; a run is read back "
    "through the row it was committed with."
)

#: Safe text one re-committed attempt reports when a second, different analysis arrives for a run.
SECOND_ANALYSIS_MESSAGE: Final[str] = (
    "The analysis run already stores an accepted analysis; one attempt commits one analysis, and a "
    "second one — or a failure recorded after it — would replace provenance that cannot be "
    "reproduced."
)

#: Safe text one run reports when its pinned policy identity disagrees with the committed attempt.
POLICY_MISMATCH_MESSAGE: Final[str] = (
    "The committed attempt applies a different analysis policy than the run pinned before the "
    "model call; a run's provenance must name the policy it actually pinned."
)

#: Key of the request digest inside the pinned checkpoint payload.
REQUEST_DIGEST_KEY: Final[str] = "request_digest"

#: Key of the caller's request document inside the pinned checkpoint payload.
REQUEST_KEY: Final[str] = "request"

#: Key of the pinned input versions inside the pinned checkpoint payload.
INPUTS_KEY: Final[str] = "inputs"

#: Key of the accepted analysis document inside the `analysis_committed` checkpoint payload.
ANALYSIS_KEY: Final[str] = "analysis"

#: Key of the attempt's repair count inside the `analysis_committed` checkpoint payload.
REPAIRS_KEY: Final[str] = "repairs"

#: Key of the policy version inside the pinned checkpoint payload.
POLICY_VERSION_KEY: Final[str] = "policy_version"

#: Key of the prompt version inside the pinned checkpoint payload.
PROMPT_VERSION_KEY: Final[str] = "prompt_version"

#: Key of the output-schema identity inside the pinned checkpoint payload.
OUTPUT_SCHEMA_KEY: Final[str] = "output_schema"

#: Key of the stated budget inside the pinned checkpoint payload.
BUDGET_KEY: Final[str] = "budget"

#: Key of the operation name inside the pinned checkpoint payload.
OPERATION_KEY: Final[str] = "operation"


class AnalysisRunStage(StrEnum):
    """The closed checkpoint vocabulary one analysis run moves through.

    The vocabulary is closed because "the last valid checkpoint" has to be unambiguous: a stage
    name a reader does not know would make a resume decision a guess. Attributes:
        INPUTS_PINNED: The run's identity document, written before any model, search or research
            call.
        ANALYSIS_COMMITTED: The accepted analysis of one extraction attempt with its repair count;
            never written for a failed attempt.
        RESULT_READY: The operation's rendered result document, which is what a replay returns.
    """

    INPUTS_PINNED = "inputs_pinned"
    ANALYSIS_COMMITTED = "analysis_committed"
    RESULT_READY = "result_ready"


class AnalysisRunPhase(StrEnum):
    """What a caller must do with the run `open_run` returned.

    Attributes:
        START: The run holds only its pins (or is freshly opened), so the work runs under the
            stored run identifier and commits through the same row.
        RENDER: The analysis is committed but its result document is not, so the caller re-derives
            the result from the committed analysis without calling a model again.
        REPLAY: The result document is committed, so the caller returns it unchanged.
    """

    START = "start"
    RENDER = "render"
    REPLAY = "replay"


@dataclass(frozen=True, slots=True)
class AnalysisRunPin:
    """The identity document one analysis run persists before any work starts.

    It is prepared by the application service from values it already holds — the authenticated
    scope is passed separately and never enters this value — and it deliberately carries no source
    text, prompt text or excerpt: a pin names record versions and contract identities only, so a
    failure or a status read can expose the whole document safely (D-06).

    Attributes:
        run_id: Run identifier the facade minted for this call; the durable row's primary key.
        operation: Registered operation name the run belongs to.
        idempotency_key: Caller-supplied replay key, unique per owner, operation and key.
        request: JSON-shaped request document the digest covers: identifiers, versions and budget
            only, never submitted text.
        inputs: Exact input record versions the run will read, in the caller's order.
        policy_version: Policy or rubric version the run applies, or `None` when the operation has
            no policy of its own.
        prompt_version: Prompt version the run resolves, or `None` for a run that calls no model.
        output_schema_name: Name of the versioned document the result is validated against, or
            `None` when the operation returns no versioned document.
        output_schema_version: Version of that document, stated together with the name or not at
            all.
        budget: Stated ceilings as JSON integers, for example `{"max_calls": 1}`. Unknown is never
            padded with a zero.
        started_at: Instant the run started, timezone-aware and supplied by the caller's clock.
    """

    run_id: RunId
    operation: str
    idempotency_key: str
    request: Mapping[str, object]
    inputs: tuple[InputPin, ...]
    policy_version: str | None
    prompt_version: str | None
    output_schema_name: str | None
    output_schema_version: int | None
    budget: Mapping[str, int]
    started_at: datetime

    def __post_init__(self) -> None:
        """Refuse a pin whose identity a status read could not state honestly.

        Raises:
            ValueError: If the operation name or replay key is blank, a timestamp is naive, the
                output schema is stated by name or version alone, or a pinned version is not
                positive (`bool` is refused explicitly, because it is an `int` subclass).
        """
        if not self.operation.strip() or not self.idempotency_key.strip():
            raise ValueError("an analysis run pin names its operation and its replay key")
        if self.started_at.utcoffset() is None:
            raise ValueError("an analysis run pin records a timezone-aware start instant")
        _require_schema_identity(self.output_schema_name, self.output_schema_version)
        for pin in self.inputs:
            _require_positive(pin.version, field="version")
        for name, value in self.budget.items():
            if not name.strip():
                raise ValueError("a budget entry needs a field name")
            # A budget entry is a ceiling, and a ceiling of zero is a real statement ("no repair",
            # "no transient retry"), so only a negative or non-integer value is a defect.
            _require_count(value, field=name)

    @property
    def request_digest(self) -> str:
        """Return the canonical digest of this pin's request, which decides replay or conflict.

        Returns:
            Lowercase hexadecimal SHA-256 over the operation, the pinned input versions, the
            policy, prompt and schema identity, the budget and the caller's request document. All
            of those are identifiers, versions and integers, so the digest needs no text and no
            clock.
        """
        return payload_content_hash(_pin_document(self))


@dataclass(frozen=True, slots=True)
class AnalysisRunCheckpoint:
    """One committed checkpoint row, decoded.

    Attributes:
        stage: Closed stage the checkpoint captured.
        sequence: One-based position inside the run; the highest sequence is the last checkpoint.
        payload: JSON-shaped step result. It holds identifiers, versions, counters and the
            operation's own derived document — never source bytes, private text or a provider echo.
        created_at: Instant the checkpoint was written, timezone-aware.
    """

    stage: AnalysisRunStage
    sequence: int
    payload: Mapping[str, object]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class StoredAnalysisRun:
    """One durable analysis run with its checkpoint history, as a status read reports it.

    Every field is a stored column or a decoded checkpoint, so the value is exactly what a restart
    sees. It carries no message from a failure: a failed run states its closed `error_code` and
    nothing else, which is what keeps a status read free of provider text, prompts and excerpts.

    Attributes:
        run_id: Run identifier of the attempt.
        operation: Registered operation name.
        idempotency_key: Caller-supplied replay key the run was pinned under.
        status: Terminal or in-progress state the row holds.
        inputs: Exact input record versions the run pinned.
        policy_version: Policy version the run pinned, or `None`.
        prompt_version: Resolved prompt version, or `None` when the run called no model.
        model: Resolved model identifier, or `None` when no response was accepted.
        output_schema_name: Output document name, or `None` for a failed or schema-free run.
        output_schema_version: Output document version, or `None`.
        usage: Provider-reported usage as JSON-shaped figures, or `None` when nothing was reported.
        error_code: Closed code a failed run ended with, or `None`.
        started_at: Start instant the pin recorded.
        finished_at: Instant the terminal row was written, or `None` while the run is in progress.
        duration_ms: Measured duration of the committed attempt, or `None` when not yet known.
        checkpoints: The run's checkpoints, ordered by sequence.
    """

    run_id: RunId
    operation: str
    idempotency_key: str
    status: OperationStatus
    inputs: tuple[InputPin, ...]
    policy_version: str | None
    prompt_version: str | None
    model: str | None
    output_schema_name: str | None
    output_schema_version: int | None
    usage: Mapping[str, object] | None
    error_code: ErrorCode | None
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int | None
    checkpoints: tuple[AnalysisRunCheckpoint, ...]

    @property
    def checkpoint(self) -> AnalysisRunCheckpoint | None:
        """Return the last committed checkpoint, or `None` for a row written without one.

        Returns:
            The highest-sequence checkpoint, which is the state a resume starts from.
        """
        return self.checkpoints[-1] if self.checkpoints else None

    def checkpoint_at(self, stage: AnalysisRunStage) -> AnalysisRunCheckpoint | None:
        """Return the checkpoint one stage wrote, or `None` when the run never reached it.

        Args:
            stage: Stage to look for; a run writes each stage at most once.

        Returns:
            The matching checkpoint. The stages are monotonic, so at most one row can match.
        """
        for checkpoint in self.checkpoints:
            if checkpoint.stage is stage:
                return checkpoint
        return None

    @property
    def resumable(self) -> bool:
        """Report whether the run's pinned inputs can still be resumed.

        Returns:
            True while the run holds its pins and has not completed, which is the state a retry
            after a restart continues from. A completed run replays instead of resuming.
        """
        return (
            self.status is not OperationStatus.COMPLETE
            and self.checkpoint_at(AnalysisRunStage.INPUTS_PINNED) is not None
        )


@dataclass(frozen=True, slots=True)
class OpenedAnalysisRun:
    """What `open_run` decided, together with the stored run it decided about.

    Attributes:
        phase: `START`, `RENDER` or `REPLAY`, telling the caller what remains to be done.
        run: The stored run, whose identifier the caller reuses for the remaining work.
    """

    phase: AnalysisRunPhase
    run: StoredAnalysisRun


class SqliteAnalysisRuns:
    """Scope-filtered durable analysis runs over one SQLite engine.

    The class implements `ExtractionCommitter` as well as its own pin, status and result reads, so a
    composition needs one object for the whole lifecycle of a run. It is safe to share: it holds an
    engine and no per-call state.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the run store to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; the adapter opens no connection
                before a call, so building it touches no file.
        """
        self._engine = engine

    def open_run(self, scope: Scope, pin: AnalysisRunPin) -> OpenedAnalysisRun:
        """Pin one run before any model, search or research call, or continue a stored one.

        Args:
            scope: Authenticated owner and optional journey; every statement filters on it.
            pin: Identity document to persist, including the replay key and the request digest.

        Returns:
            The decision — `REPLAY`, `RENDER` or `START` — with the stored run. A replay or a
            resume writes nothing.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have, or the run
                identifier is already recorded outside this scope. Identical to a read (D-06).
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the stored key carries a different
                request; nothing is written.
            InvalidDocumentFailure: If a stored run or checkpoint cannot be decoded.
        """
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            stored = _newest_run(connection, scope, pin.operation, pin.idempotency_key)
            if stored is not None:
                run = _decoded_run(connection, scope, stored)
                pinned = run.checkpoint_at(AnalysisRunStage.INPUTS_PINNED)
                if pinned is None or pinned.payload.get(REQUEST_DIGEST_KEY) != pin.request_digest:
                    raise IdempotencyConflictFailure(operation=pin.operation)
                if run.status is OperationStatus.COMPLETE:
                    phase = (
                        AnalysisRunPhase.REPLAY
                        if run.checkpoint is not None
                        and run.checkpoint.stage is AnalysisRunStage.RESULT_READY
                        else AnalysisRunPhase.RENDER
                    )
                    return OpenedAnalysisRun(phase=phase, run=run)
                if run.status is OperationStatus.NEEDS_INPUT:
                    return OpenedAnalysisRun(phase=AnalysisRunPhase.START, run=run)
                # A failed run is terminal for its key: the failure stays readable, and a retry
                # opens a fresh row under the same key instead of overwriting the record of it.
            _insert_pinned_run(connection, scope, pin)
            run = _decoded_run(connection, scope, pin.run_id)
            return OpenedAnalysisRun(phase=AnalysisRunPhase.START, run=run)

    def stored_run(self, scope: Scope, run_id: RunId) -> StoredAnalysisRun:
        """Read one run and its checkpoints inside the caller's scope.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run identifier to read.

        Returns:
            The stored run with its checkpoints, newest last.

        Raises:
            NotFoundFailure: If the run is not visible in the scope. A foreign run and an unknown
                one raise the identical failure with no details.
            InvalidDocumentFailure: If the row or a checkpoint cannot be decoded.
        """
        with read_transaction(self._engine) as connection:
            return _decoded_run(connection, scope, run_id)

    def fail_run(
        self,
        scope: Scope,
        run_id: RunId,
        *,
        error_code: ErrorCode,
        finished_at: datetime,
    ) -> None:
        """Record that a pinned run ended without an authoritative result.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to mark, which must already be pinned in this scope.
            error_code: Closed code the run ended with. It is the only failure fact stored, so a
                later status read cannot echo provider text, a prompt or an excerpt.
            finished_at: Instant the run stopped, timezone-aware and supplied by the caller's clock.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical to a read.
            InvalidDocumentFailure: If the row cannot be decoded before it is updated.
            ValueError: If the timestamp is naive.
        """
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            # Reading before writing keeps a foreign or unknown run the identical not-found and
            # proves the row existed before this update could report zero rows changed.
            stored = _decoded_run(connection, scope, run_id)
            if stored.status is not OperationStatus.NEEDS_INPUT:
                # The attempt itself already recorded its terminal state; a second write would
                # replace the failure code it reported, so a committed or failed row is left alone.
                return
            connection.execute(
                update(OPERATION_RUNS)
                .where(_run_filter(scope, run_id))
                .values(
                    status=OperationStatus.FAILED.value,
                    error_code=error_code.value,
                    finished_at=_timestamp_text(finished_at),
                )
            )

    def commit_result(
        self,
        scope: Scope,
        run_id: RunId,
        *,
        stage: AnalysisRunStage,
        payload: Mapping[str, object],
        finished_at: datetime,
    ) -> None:
        """Record one operation's rendered result document and complete the run.

        Args:
            scope: Authenticated owner and optional journey.
            run_id: Run to complete, which must already be pinned in this scope.
            stage: Stage the payload belongs to, for example `result_ready`.
            payload: JSON-shaped result document. It is the operation's own validated output, so it
                carries identifiers, spans and citations rather than private input text.
            finished_at: Instant the result was produced, timezone-aware.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical to a read.
            InvalidDocumentFailure: If the payload cannot be encoded canonically, or the run was
                already completed with a different result.
        """
        document = _canonical_payload(payload)
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            run = _decoded_run(connection, scope, run_id)
            stored = run.checkpoint_at(stage)
            if stored is not None:
                if stored.payload != document:
                    raise InvalidDocumentFailure(SECOND_ANALYSIS_MESSAGE, field="result")
                return
            _append_checkpoint(
                connection,
                scope,
                run_id,
                stage=stage,
                payload=document,
                created_at=finished_at,
            )
            # The run's own finish instant is what a status read reports, so it is written only
            # while the row has none: re-rendering a stored result must not move the attempt's
            # timing to the instant the re-render happened.
            values: dict[str, object] = {"status": OperationStatus.COMPLETE.value}
            if run.finished_at is None:
                values["finished_at"] = _timestamp_text(finished_at)
            connection.execute(
                update(OPERATION_RUNS).where(_run_filter(scope, run_id)).values(**values)
            )

    def commit_extraction(self, scope: Scope, request: ExtractionCommitRequest) -> None:
        """Persist one extraction attempt: its run row and, on success, its analysis.

        This is the `ExtractionCommitter` implementation I1.08 declared. A failed attempt stores
        the run as `failed` with its closed error code and writes **no** analysis checkpoint, so no
        partial proposal can become authoritative (the I1.08 finding). A successful attempt stores
        the validated proposal at `analysis_committed`, leaving the row `complete`; the rendered
        result document is written separately by `commit_result`.

        A successful attempt also writes `request.derived_records` — the `Requirement` and
        `CompetencyClaim` rows the operation derived from that analysis — on the same connection,
        after the analysis checkpoint, so one `BEGIN IMMEDIATE` writes the run row, the analysis and
        every derived record, and any failure rolls all of them back. A record already stored with
        the same bytes is reused rather than written again, which is what makes a re-run of one
        unchanged analysis idempotent. A failed attempt derives nothing, so it writes no record.

        Args:
            scope: Authenticated owner and optional journey; every statement filters on it.
            request: Prepared run row and the validated proposal, or `None` for a failed attempt.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical to a read.
            InvalidDocumentFailure: If the attempt applies a different policy than the run pinned,
                a second, different analysis arrives for one run, or a derived record carries no
                application-issued identifier.
            ConflictFailure: If a derived record's identifier already holds a different payload.
        """
        run = request.run
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            stored = _decoded_run(connection, scope, run.run_id)
            existing = stored.checkpoint_at(AnalysisRunStage.ANALYSIS_COMMITTED)
            document = (
                None
                if request.analysis is None
                else _canonical_payload(
                    {
                        ANALYSIS_KEY: request.analysis.model_dump(mode="json"),
                        REPAIRS_KEY: run.repairs,
                    }
                )
            )
            # A run that already committed an analysis is a verified replay or a conflict, decided
            # before anything is written: re-committing must not replace the first attempt's
            # timings, usage or prompt version with a later attempt's. The derived records are
            # still reconciled, because a run committed before this path existed holds its analysis
            # without them and the identical-payload skip writes nothing a second time.
            if existing is not None:
                if document is None or existing.payload != document:
                    raise InvalidDocumentFailure(SECOND_ANALYSIS_MESSAGE, field="analysis")
                _write_derived_records(connection, scope, request, created_at=run.finished_at)
                return
            if stored.policy_version is not None and stored.policy_version != run.policy_version:
                raise InvalidDocumentFailure(POLICY_MISMATCH_MESSAGE, field="policy_version")
            connection.execute(
                update(OPERATION_RUNS)
                .where(_run_filter(scope, run.run_id))
                .values(**_attempt_columns(run))
            )
            if document is None:
                return
            _append_checkpoint(
                connection,
                scope,
                run.run_id,
                stage=AnalysisRunStage.ANALYSIS_COMMITTED,
                payload=document,
                created_at=run.finished_at,
            )
            # The derived records are written after the checkpoint they belong to and before the
            # transaction commits, so a reader can never see the analysis without its records.
            _write_derived_records(connection, scope, request, created_at=run.finished_at)


def _write_derived_records(
    connection: Connection,
    scope: Scope,
    request: ExtractionCommitRequest,
    *,
    created_at: datetime,
) -> None:
    """Write every record the validated analysis derived, inside the analysis commit.

    The records arrive already minted and validated, so this path never names an identifier and
    never invents a payload: it writes each one as the first version at its own identifier and
    reuses a version that already stores the same bytes, which makes a re-run of one unchanged
    analysis write nothing at all. A record identifier that already holds a different payload is
    the store's typed `ConflictFailure`, never a silent overwrite.

    Args:
        connection: Connection inside `commit_extraction`'s write transaction, already past the
            journey guard and the analysis checkpoint.
        scope: Authenticated owner and optional journey every row is written with.
        request: The prepared commit whose `derived_records` are the minted contract models.
        created_at: Instant the attempt finished, timezone-aware and supplied by the caller's clock.

    Raises:
        InvalidDocumentFailure: If a derived record carries no application-issued identifier.
        ConflictFailure: If a record identifier already holds a different payload.
        RolewardError: Any other typed failure the record write raises.
    """
    for record in request.derived_records:
        write_record_version(
            connection,
            scope,
            _derived_record_id(record),
            record,
            created_at=created_at,
            expected_version=None,
            skip_identical=True,
        )


def _derived_record_id(record: StrictModel) -> PersistedId:
    """Return the application-issued identifier one derived record carries.

    Args:
        record: Validated contract model the analysis derived, for example a `Requirement` or a
            `CompetencyClaim`.

    Returns:
        The record's own `id` field, already proved against its contract grammar by the model.

    Raises:
        InvalidDocumentFailure: If the model carries no string `id`. Every record type this path
            accepts states one, so a payload without it is a composition defect rather than model
            output.
    """
    value = record.model_dump(mode="json").get("id")
    if not isinstance(value, str):
        raise InvalidDocumentFailure(DERIVED_RECORD_ID_MESSAGE, field="id")
    return value


def _pin_document(pin: AnalysisRunPin) -> dict[str, object]:
    """Render the request digest input of one pin as a canonical JSON document.

    Args:
        pin: Pin whose identity the digest covers.

    Returns:
        The operation, input versions, policy, prompt and schema identity, budget and the caller's
        request document. Nothing here is input text, a prompt or model output, which is what makes
        the digest safe to compare and to store.
    """
    return {
        OPERATION_KEY: pin.operation,
        INPUTS_KEY: [{"source_id": item.source_id, "version": item.version} for item in pin.inputs],
        POLICY_VERSION_KEY: pin.policy_version,
        PROMPT_VERSION_KEY: pin.prompt_version,
        OUTPUT_SCHEMA_KEY: (
            None
            if pin.output_schema_name is None
            else {"name": pin.output_schema_name, "version": pin.output_schema_version}
        ),
        BUDGET_KEY: dict(pin.budget),
        REQUEST_KEY: dict(pin.request),
    }


def _pinned_payload(pin: AnalysisRunPin) -> dict[str, object]:
    """Render the `inputs_pinned` checkpoint payload of one run.

    Args:
        pin: Pin the checkpoint records.

    Returns:
        The digest document plus the digest itself, so a later read can compare the request without
        re-rendering the caller's payload.
    """
    document: dict[str, object] = dict(_pin_document(pin))
    document[REQUEST_DIGEST_KEY] = pin.request_digest
    return _canonical_payload(document)


def _canonical_payload(payload: Mapping[str, object]) -> dict[str, object]:
    """Prove a checkpoint payload is canonical JSON and return it as a plain mapping.

    Args:
        payload: JSON-shaped value about to be stored.

    Returns:
        The same values as a mutable mapping, already proven encodable by the repository's one
        canonical encoder.

    Raises:
        InvalidDocumentFailure: If the payload is not canonically encodable, for example because a
            caller left a float or a non-JSON object in it.
    """
    # `payload_content_hash` is the repository's one canonical encoder, so this call both proves
    # the document is storable and refuses a float or a non-JSON value before a row is written.
    payload_content_hash(dict(payload))
    return dict(payload)


def _insert_pinned_run(connection: Connection, scope: Scope, pin: AnalysisRunPin) -> None:
    """Insert one run row and its `inputs_pinned` checkpoint inside the caller's transaction.

    Args:
        connection: Connection inside the write transaction that holds the write lock, so no
            second writer can insert the same replay key between the check and this insert.
        scope: Authenticated owner and optional journey the row is scoped to.
        pin: Identity document to persist.

    Raises:
        NotFoundFailure: If another scope already holds the run identifier, reported as the
            identical not-found a read raises.
        InvalidDocumentFailure: If the pinned document cannot be encoded canonically.
    """
    committed_run = CommitOperationRun(
        run_id=pin.run_id,
        operation=pin.operation,
        started_at=pin.started_at,
        finished_at=pin.started_at,
        duration_ms=None,
        prompt_version=pin.prompt_version,
        model=None,
        policy_version=pin.policy_version,
        usage=None,
        trace_ref=None,
        output_schema_name=pin.output_schema_name,
        output_schema_version=pin.output_schema_version,
    )
    pins: dict[PersistedId, int | None] = {item.source_id: item.version for item in pin.inputs}
    _insert_operation_run(
        connection,
        scope,
        committed_run,
        idempotency_key=pin.idempotency_key,
        input_versions=_input_versions_json(pins, {}, ()),
        status=OperationStatus.NEEDS_INPUT,
        error_code=None,
    )
    _append_checkpoint(
        connection,
        scope,
        pin.run_id,
        stage=AnalysisRunStage.INPUTS_PINNED,
        payload=_pinned_payload(pin),
        created_at=pin.started_at,
    )


def _append_checkpoint(
    connection: Connection,
    scope: Scope,
    run_id: RunId,
    *,
    stage: AnalysisRunStage,
    payload: Mapping[str, object],
    created_at: datetime,
) -> None:
    """Append one checkpoint row at the next sequence number inside the caller's transaction.

    Args:
        connection: Connection inside the write transaction.
        scope: Authenticated owner and optional journey the row is scoped to.
        run_id: Run the checkpoint belongs to.
        stage: Closed stage this checkpoint captures.
        payload: Canonical JSON document the stage produced.
        created_at: Instant the checkpoint was written, timezone-aware.

    Raises:
        ValueError: If the timestamp is naive, which would make two checkpoints incomparable.
    """
    next_sequence = connection.execute(
        select(func.coalesce(func.max(OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq), 0)).where(
            OPERATION_RUN_CHECKPOINTS.c.run_id == run_id
        )
    ).scalar_one()
    connection.execute(
        insert(OPERATION_RUN_CHECKPOINTS).values(
            run_id=run_id,
            checkpoint_seq=int(next_sequence) + 1,
            owner_id=scope.owner_id,
            journey_id=scope.journey_id,
            stage=stage.value,
            payload=dict(payload),
            created_at=_timestamp_text(created_at),
        )
    )


def _attempt_columns(run: ExtractionRun) -> dict[str, object]:
    """Render the columns one committed extraction attempt updates on its run row.

    Args:
        run: Provenance of the attempt, complete or failed.

    Returns:
        Column name to value: the terminal status, the closed failure code, the attempt's
        provenance, its reported usage and its timing. The pinned `input_versions` document is
        deliberately not touched, because the pins are what the run declared before the call.
    """
    return {
        "status": run.status,
        "error_code": None if run.error_code is None else run.error_code.value,
        "finished_at": _timestamp_text(run.finished_at),
        "duration_ms": run.duration_ms,
        "prompt_version": run.prompt_version,
        "model": run.model,
        "policy_version": run.policy_version,
        "output_schema_name": run.output_schema_name,
        "output_schema_version": run.output_schema_version,
        "usage": run.usage.model_dump(mode="json"),
    }


def _newest_run(
    connection: Connection, scope: Scope, operation: str, idempotency_key: str
) -> RunId | None:
    """Return the newest run identifier one scope holds for an operation and replay key.

    Args:
        connection: Connection inside the caller's transaction.
        scope: Authenticated owner and optional journey; the statement filters on it.
        operation: Registered operation name the key belongs to.
        idempotency_key: Caller-supplied replay key.

    Returns:
        The newest run identifier, or `None` when the scope holds none. A failed run is ordered by
        its start instant and then its identifier, so a retry opened under the same key is found
        deterministically even when a test freezes the clock.
    """
    statement = (
        select(OPERATION_RUNS.c.run_id)
        .where(*_scope_filters(scope))
        .where(
            OPERATION_RUNS.c.operation == operation,
            OPERATION_RUNS.c.idempotency_key == idempotency_key,
        )
        .order_by(OPERATION_RUNS.c.started_at.desc(), OPERATION_RUNS.c.run_id.desc())
        .limit(1)
    )
    found = connection.execute(statement).scalar_one_or_none()
    return None if found is None else str(found)


def _decoded_run(connection: Connection, scope: Scope, run_id: RunId) -> StoredAnalysisRun:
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
        InvalidDocumentFailure: If a column or checkpoint cannot be decoded into the documented
            shape.
    """
    row = connection.execute(
        select(OPERATION_RUNS).where(*_scope_filters(scope), OPERATION_RUNS.c.run_id == run_id)
    ).one_or_none()
    if row is None:
        raise NotFoundFailure()
    expected, _, _ = _decode_input_versions(row.input_versions)
    return StoredAnalysisRun(
        run_id=str(row.run_id),
        operation=_text(row.operation),
        idempotency_key=_text(row.idempotency_key),
        status=_status(row.status),
        inputs=tuple(
            InputPin(source_id=source, version=version)
            for source, version in sorted(expected.items())
            if version is not None
        ),
        policy_version=_optional_text(row.policy_version),
        prompt_version=_optional_text(row.prompt_version),
        model=_optional_text(row.model),
        output_schema_name=_optional_text(row.output_schema_name),
        output_schema_version=(
            None if row.output_schema_version is None else int(row.output_schema_version)
        ),
        usage=None if row.usage is None else _mapping(row.usage),
        error_code=None if row.error_code is None else _error_code(row.error_code),
        started_at=_instant(row.started_at),
        finished_at=None if row.finished_at is None else _instant(row.finished_at),
        duration_ms=None if row.duration_ms is None else int(row.duration_ms),
        checkpoints=_checkpoints(connection, run_id),
    )


def _checkpoints(connection: Connection, run_id: RunId) -> tuple[AnalysisRunCheckpoint, ...]:
    """Read one run's checkpoints in sequence order.

    Args:
        connection: Connection inside the caller's transaction.
        run_id: Run whose checkpoints are read. The caller already proved the run is visible, so
            this statement only narrows by the run's primary key.

    Returns:
        The decoded checkpoints, oldest first.

    Raises:
        InvalidDocumentFailure: If a stage name is outside the closed vocabulary or a timestamp
            cannot be read back.
    """
    rows = connection.execute(
        select(OPERATION_RUN_CHECKPOINTS)
        .where(OPERATION_RUN_CHECKPOINTS.c.run_id == run_id)
        .order_by(OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq)
    ).all()
    return tuple(
        AnalysisRunCheckpoint(
            stage=_stage(row.stage),
            sequence=int(row.checkpoint_seq),
            payload=_mapping(row.payload),
            created_at=_instant(row.created_at),
        )
        for row in rows
    )


def _scope_filters(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Return the SQL predicates that confine a run statement to one authorised scope.

    Args:
        scope: Authenticated owner and optional journey.

    Returns:
        The predicates to pass to `where`: the owner always, and the journey when the scope names
        one. A journey-bound scope therefore cannot see an owner-scoped run, and an owner-scoped
        call sees only the runs that carry no journey.
    """
    filters: list[ColumnElement[bool]] = [OPERATION_RUNS.c.owner_id == scope.owner_id]
    if scope.journey_id is None:
        filters.append(OPERATION_RUNS.c.journey_id.is_(None))
    else:
        filters.append(OPERATION_RUNS.c.journey_id == scope.journey_id)
    return tuple(filters)


def _run_filter(scope: Scope, run_id: RunId) -> ColumnElement[bool]:
    """Return the update predicates that address one run inside one authorised scope.

    Args:
        scope: Authenticated owner and optional journey.
        run_id: Run being updated.

    Returns:
        A SQLAlchemy predicate combining the scope filters with the run identifier, so an update
        can never reach a row outside the caller's scope.
    """
    predicate: ColumnElement[bool] = OPERATION_RUNS.c.run_id == run_id
    for item in _scope_filters(scope):
        predicate = predicate & item
    return predicate


def _status(value: object) -> OperationStatus:
    """Decode one stored run status into the closed operation status vocabulary.

    Args:
        value: Raw `status` column value.

    Returns:
        The matching `OperationStatus` member.

    Raises:
        InvalidDocumentFailure: If the value is not a member. A partial or streamed status is never
            invented here; the run row states one of the four documented members or it is a defect.
    """
    try:
        return OperationStatus(_text(value))
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="status") from error


def _stage(value: object) -> AnalysisRunStage:
    """Decode one stored checkpoint stage into the closed stage vocabulary.

    Args:
        value: Raw `stage` column value.

    Returns:
        The matching `AnalysisRunStage` member.

    Raises:
        InvalidDocumentFailure: If the name is outside the vocabulary; a reader that guessed would
            resume from a step it does not understand.
    """
    try:
        return AnalysisRunStage(_text(value))
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="stage") from error


def _error_code(value: object) -> ErrorCode:
    """Decode one stored failure code into the closed error vocabulary.

    Args:
        value: Raw `error_code` column value.

    Returns:
        The matching `ErrorCode` member.

    Raises:
        InvalidDocumentFailure: If the value is not a member of the frozen D-06 vocabulary.
    """
    try:
        return ErrorCode(_text(value))
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="error_code") from error


def _instant(value: object) -> datetime:
    """Decode one stored timestamp into a timezone-aware instant.

    Args:
        value: Raw timestamp column value in the format `_timestamp_text` writes.

    Returns:
        The decoded instant.

    Raises:
        InvalidDocumentFailure: If the value is not ISO-8601 text or carries no timezone, because
            a run's timing would then compare inconsistently between machines.
    """
    try:
        decoded = datetime.fromisoformat(_text(value))
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="started_at") from error
    if decoded.utcoffset() is None:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="started_at")
    return decoded


def _text(value: object) -> str:
    """Return one stored text column, refusing anything but a non-empty string.

    Args:
        value: Raw column value.

    Returns:
        The text.

    Raises:
        InvalidDocumentFailure: If the value is not text or is empty.
    """
    if not isinstance(value, str) or not value:
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="column")
    return value


def _optional_text(value: object) -> str | None:
    """Return one nullable text column, or `None` when it is null.

    Args:
        value: Raw column value.

    Returns:
        The text, or `None` for a null column.

    Raises:
        InvalidDocumentFailure: If the value is neither null nor non-empty text.
    """
    return None if value is None else _text(value)


def _mapping(value: object) -> Mapping[str, object]:
    """Return one stored JSON object column as a typed mapping.

    Args:
        value: Raw column value, already decoded by the driver.

    Returns:
        The mapping with text keys. A JSON array or scalar is a defect, because every JSON column
        this module reads documents an object.

    Raises:
        InvalidDocumentFailure: If the value is not a JSON object.
    """
    if not isinstance(value, Mapping):
        raise InvalidDocumentFailure(INVALID_RUN_MESSAGE, field="payload")
    return cast("Mapping[str, object]", value)


def _require_schema_identity(name: str | None, version: int | None) -> None:
    """Require an output-schema identity to be stated by name and version together.

    Args:
        name: Output document name, or `None`.
        version: Output document version, or `None`.

    Raises:
        ValueError: If exactly one half is set, or the version is not positive. An invented `0` or
            a name without a version would claim validation that never happened.
    """
    if (name is None) != (version is None):
        raise ValueError("an output schema is stated by name and version together or not at all")
    if name is not None and not name.strip():
        raise ValueError("an output schema name is not blank")
    if version is not None:
        _require_positive(version, field="output_schema_version")


def _require_positive(value: int, *, field: str) -> None:
    """Refuse a value that is not a positive integer where a version belongs.

    Args:
        value: Candidate value.
        field: Field name, used in the defect message.

    Raises:
        ValueError: If the value is not a positive integer, or is a `bool`, which `isinstance`
            would otherwise read as `1`.
    """
    if type(value) is not int or value < 1:
        raise ValueError(f"{field} must be a positive integer")


def _require_count(value: int, *, field: str) -> None:
    """Refuse a value that is not a non-negative integer where a ceiling or count belongs.

    Args:
        value: Candidate value.
        field: Field name, used in the defect message.

    Raises:
        ValueError: If the value is not a non-negative integer, or is a `bool`.
    """
    if type(value) is not int or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
