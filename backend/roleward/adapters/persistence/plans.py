"""SQLite plan stores: the draft commit, the approval activation and the filed document.

The engine's plan services declare three ports and this module implements all three over the 0005
schema, so the composition binds one adapter per fact rather than reaching a connection itself:

* `SqlitePlanDraftCommitter` implements `PlanDraftCommitter` by delegating the one write to
  `SqliteCommitter`, so the replay, `IDEMPOTENCY_CONFLICT` and `STALE_VERSION` rules under test are
  the repository's own commit path and not a second copy of them. Its receipt is rebuilt from the
  stored `CommitReceipt`, so a replay returns exactly the versions the first attempt wrote.
* `SqlitePlanApprovalStore` implements `PlanApprovalStore`. The activation is not the generic change
  set: it writes one approved plan version, moves the journey's `active_plan_id` and
  `active_plan_version` pointer and records its receipt, and the pointer is a projection column
  rather than a record version, so the generic commit path cannot express it. It opens its own
  `BEGIN IMMEDIATE` transaction and reuses the store's own version, supersession and scope helpers
  (`write_record_version`, the store's scope filter and journey guard) so no SQL rule is restated
  here.
* `SqlitePlanDocumentStore` implements `PlanDocumentStore` over `plan_documents`, keyed by
  `(plan_id, version)` exactly as the migration files it, with the same
  identical-is-replayed / different-is-refused rule the port states.
* `SqlitePlanRunPins` pins the durable `operation_runs` row before a plan generation dispatches. The
  X.09 runner claims and fences an existing row; it does not create one, so the composition needs
  this one write to make a run addressable before the first model call.

Receipt storage for the approval
--------------------------------
`idempotency_keys` carries a request hash and a response hash but no result document, and the
approved `PlanVersion` records no acknowledgement flag. `operation_runs.input_versions` is the row's
documented receipt carrier (it holds the expected version per record, the committed versions and the
event identifiers), so the approval receipt adds one `approval` group beside those three. That is a
JSON document, not a schema change: the column is generic JSON, no migration is added, and the
generic commit path's decoder ignores the extra group because it reads the three it needs. The group
exists because a replay must return the acknowledgement the learner gave: the operation compares it
when a key is reused, and deriving it from the plan would answer `False` for a plan that omitted
nothing.

Clock and scope
---------------
Every write timestamp comes from the commit request or from this adapter's injected clock; nothing
here reads a wall clock inside a transaction. Every statement is filtered on the caller's `Scope`,
and a journey this owner does not hold is the same `NotFoundFailure` an unknown identifier raises.

The one read that names another scope is the approval's `CONSTRAINTS` pin. The journey route
commits the `Journey` contract record owner-scoped, so the pin is resolved through
`contract_scope` — the same scope plan generation freezes it through (F-GOLDEN-01, F-GOLDEN-09).
That widens neither the caller's authorisation nor the other pins: `commit_approval` proves the
journey belongs to this owner before the pin is checked, the constraint read still filters on the
owner and on the caller's own journey identifier, and the pointer move stays a journey-scoped
update. A pin that moved on is still the typed stale refusal and nothing is written.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Final, cast

from sqlalchemy import Connection, Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.commit import (
    ChangeSet,
    CommitReceipt,
    IdempotencyConflictFailure,
    OperationRun,
    RecordChange,
    SqliteCommitter,
    _receipt_mismatch,  # pyright: ignore[reportPrivateUsage]
    _require_text,  # pyright: ignore[reportPrivateUsage]
    _stored_key,  # pyright: ignore[reportPrivateUsage]
    _StoredKey,  # pyright: ignore[reportPrivateUsage]
)
from roleward.adapters.persistence.sqlite.metadata import (
    CANONICAL_ENTRIES,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    PLAN_DOCUMENTS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    _RECORD_SELECT,  # pyright: ignore[reportPrivateUsage]
    SqliteRecordStore,
    _decode_record,  # pyright: ignore[reportPrivateUsage]
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _scope_filter,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,  # pyright: ignore[reportPrivateUsage]
    write_record_version,  # pyright: ignore[reportPrivateUsage]
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel, content_hash_of
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import ObjectiveId, PlanId, RunId
from roleward.engine.contracts.planning import (
    LearningObjective,
    PlanApprovalState,
    PlanDocument,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ConflictFailure as ReportFailure
from roleward.engine.runtime.errors import PermissionFailure
from roleward.engine.runtime.planning import (
    PROPOSE_PLAN_REVISION_OPERATION,
    CommittedPlanApproval,
    CommittedPlanDraft,
    CommittedPlanRevision,
    PlanApprovalCommit,
    PlanDraftCommit,
    PlanRevisionCommit,
    contract_scope,
)

#: D-04 prefixes the draft receipt groups its record versions by, stated once.
PLAN_PREFIX: Final[str] = "plan:"
OBJECTIVE_PREFIX: Final[str] = "objective:"
ACTIVITY_PREFIX: Final[str] = "activity:"
RUBRIC_PREFIX: Final[str] = "rubric:"

#: Group name the approval receipt occupies inside `operation_runs.input_versions`.
APPROVAL_RECEIPT_KEY: Final[str] = "approval"

#: Group name the revision receipt occupies inside `operation_runs.input_versions`.
#:
#: A revision has the same storage problem the approval does: `idempotency_keys` keeps two hashes
#: and no result document, and the proposed `PlanVersion` carries no receipt of its own. The run
#: row's `input_versions` is again the documented carrier, so the receipt adds one `revision` group
#: beside the three the commit path reads, which is generic JSON rather than a schema change.
REVISION_RECEIPT_KEY: Final[str] = "revision"

#: Prefix of the receipt identifier one revision commit mints.
#:
#: A revision records no model call, so it dispatches no run of its own; the row that carries its
#: receipt still needs an identifier, and minting it in the one `run:` grammar keeps the row
#: addressable by everything that reads `operation_runs`. A replay returns the identifier the first
#: attempt minted, because it reads the stored receipt rather than minting a second one.
REVISION_RECEIPT_PREFIX: Final[str] = "run:"

#: Fixed text a stored approval receipt that no longer matches its key carries.
APPROVAL_RECEIPT_MISMATCH_MESSAGE: Final[str] = (
    "the stored approval receipt does not describe the activation its replay key committed, so the "
    "stored row was changed outside the approval store"
)

#: Fixed text a stored revision receipt that no longer matches its key carries.
REVISION_RECEIPT_MISMATCH_MESSAGE: Final[str] = (
    "the stored plan revision receipt does not describe the commit its replay key recorded, so the "
    "stored row was changed outside the revision store"
)

#: Fixed text `pin_run` reports when the same scope already holds the identifier.
DUPLICATE_PINNED_RUN_MESSAGE: Final[str] = (
    "this scope already holds that run identifier; one attempt mints one run, so a repeated "
    "identifier is a caller defect rather than a second attempt"
)


def draft_records(request: PlanDraftCommit) -> tuple[tuple[str, StrictModel], ...]:
    """Flatten one draft commit into the ordered record changes it writes.

    Args:
        request: The draft commit to write.

    Returns:
        The plan, its objectives, its activities and its rubrics, each once and in that order, so
        the generic commit path sees one deterministic change set.
    """
    records: list[tuple[str, StrictModel]] = [(request.plan.id, request.plan)]
    records.extend((objective.id, objective) for objective in request.objectives)
    records.extend((activity.id, activity) for activity in request.activities)
    records.extend((rubric.id, rubric) for rubric in request.rubrics)
    return tuple(records)


def plan_draft_receipt(receipt: CommitReceipt) -> CommittedPlanDraft:
    """Rebuild one committed draft from the receipt the generic commit path returned.

    Args:
        receipt: The stored or fresh commit receipt of the draft commit.

    Returns:
        The receipt with its record versions grouped by identifier space, which is the value
        `PlanDraftCommitter.stored_draft` and `commit_draft` answer with.

    Raises:
        InvalidDocumentFailure: If the receipt names no single plan record, which no commit of a
            draft can produce.
    """
    versions = dict(receipt.record_versions)
    plans = {
        identifier: version
        for identifier, version in versions.items()
        if identifier.startswith(PLAN_PREFIX)
    }
    if len(plans) != 1:
        raise InvalidDocumentFailure(
            "a plan draft receipt names exactly one plan record", field="record_versions"
        )
    plan_id, plan_version = next(iter(plans.items()))
    return CommittedPlanDraft(
        run_id=receipt.run_id,
        plan_id=plan_id,
        plan_version=plan_version,
        objective_versions={
            identifier: version
            for identifier, version in versions.items()
            if identifier.startswith(OBJECTIVE_PREFIX)
        },
        activity_versions={
            identifier: version
            for identifier, version in versions.items()
            if identifier.startswith(ACTIVITY_PREFIX)
        },
        rubric_versions={
            identifier: version
            for identifier, version in versions.items()
            if identifier.startswith(RUBRIC_PREFIX)
        },
    )


class SqlitePlanDraftCommitter:
    """`PlanDraftCommitter` over the repository's one generic commit path."""

    def __init__(self, engine: Engine) -> None:
        """Bind the draft committer to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; the adapter opens no connection
                before a call.
        """
        self._committer = SqliteCommitter(engine)

    def stored_draft(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanDraft | None:
        """Read the draft a replay key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The committed draft and its record versions, or `None` when this key is new.

        Raises:
            InvalidDocumentFailure: If the stored receipt names no single plan record.
        """
        receipt = self._committer.stored_receipt(scope, operation, replay_key)
        if receipt is None:
            return None
        return plan_draft_receipt(receipt)

    def commit_draft(self, scope: Scope, request: PlanDraftCommit) -> CommittedPlanDraft:
        """Commit one draft idempotently, in one short transaction with its receipt.

        Args:
            scope: Owner and journey the records are scoped to.
            request: Prepared draft records and operation-run provenance.

        Returns:
            The committed draft, or the identical stored receipt when this key and request already
            committed. Nothing is written on a replay.

        Raises:
            ConflictFailure: `IDEMPOTENCY_CONFLICT` for a reused key and `STALE_VERSION` for a
                record that already exists, with nothing written.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If a stored receipt no longer matches its response hash.
        """
        records = draft_records(request)
        change_set = ChangeSet(
            run=OperationRun(
                run_id=request.run_id,
                operation=request.operation,
                started_at=request.started_at,
                finished_at=request.finished_at,
                prompt_version=request.prompt_version,
                model=request.model,
                policy_version=request.policy_version,
                usage=request.usage.model_dump(mode="json"),
                output_schema_name=request.output_schema_name,
                output_schema_version=request.output_schema_version,
            ),
            records=tuple(
                RecordChange(record_id=record_id, payload=payload) for record_id, payload in records
            ),
        )
        receipt = self._committer.commit(
            scope,
            change_set,
            {record_id: None for record_id, _payload in records},
            request.replay_key,
        )
        return plan_draft_receipt(receipt)


class SqlitePlanApprovalStore:
    """`PlanApprovalStore`: scoped plan reads and one atomic activation over SQLite."""

    def __init__(self, engine: Engine) -> None:
        """Bind the approval store to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`.
        """
        self._engine = engine

    def stored_approval(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanApproval | None:
        """Read the approval one replay key already committed, if any.

        Args:
            scope: Owner the key belongs to; the lookup is filtered on it.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The committed activation and both versions it names, or `None` when this key has not
            committed in the scope yet.

        Raises:
            InvalidDocumentFailure: If the stored receipt no longer matches its response hash.
        """
        with read_transaction(self._engine) as connection:
            stored = _stored_key(connection, scope, operation, replay_key)
            if stored is None:
                return None
            return _stored_approval_receipt(connection, scope, stored, operation)

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: int) -> PlanVersion:
        """Read one exact plan version inside the scope.

        Args:
            scope: Owner and optional journey the plan belongs to.
            plan_id: `plan:<uuid7>` identifier to read.
            version: Exact version to read.

        Returns:
            The stored plan version, whose own `version` equals the requested one.

        Raises:
            NotFoundFailure: If the identifier or the version is not visible in the scope.
            InvalidDocumentFailure: If the stored payload is not a `PlanVersion`, or its recorded
                version disagrees with the row's.
        """
        with read_transaction(self._engine) as connection:
            row = _plan_row(connection, scope, plan_id, version)
        plan = _plan_payload(row)
        if plan.version != version:
            raise InvalidDocumentFailure(
                "the stored plan payload disagrees with the version it is filed under",
                record_id=plan_id,
                field="version",
            )
        return plan

    def stored_objectives(
        self, scope: Scope, objective_ids: Sequence[ObjectiveId]
    ) -> Mapping[ObjectiveId, LearningObjective]:
        """Read the current version of each objective one plan version declares.

        Args:
            scope: Owner and optional journey the objectives belong to.
            objective_ids: Canonical identifiers the plan declares.

        Returns:
            One mapping entry per identifier the scope holds; an absent objective stays absent.

        Raises:
            InvalidDocumentFailure: If a stored payload is not a `LearningObjective`.
        """
        wanted = set(objective_ids)
        objectives: dict[ObjectiveId, LearningObjective] = {}
        for record in SqliteRecordStore(self._engine).list(scope, RecordType.OBJECTIVE):
            if record.record_id not in wanted:
                continue
            if not isinstance(record.payload, LearningObjective):
                raise InvalidDocumentFailure(
                    "the stored objective payload is not a LearningObjective",
                    record_id=record.record_id,
                    field="payload",
                )
            objectives[record.payload.id] = record.payload
        return MappingProxyType(objectives)

    def commit_approval(self, scope: Scope, request: PlanApprovalCommit) -> CommittedPlanApproval:
        """Activate one plan version atomically, idempotently and only if its expectations hold.

        Args:
            scope: Owner and journey the plan and the pointer are scoped to.
            request: Approved version, expectations and run provenance.

        Returns:
            The committed activation, or the identical stored receipt when this key and request
            already committed. Nothing is written on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` if the plan version or a pinned input moved, and
                `IDEMPOTENCY_CONFLICT` if the key already committed a different request.
            PermissionFailure: `POLICY_REJECTED` if the stored current version is not a draft.
            NotFoundFailure: If the plan or the journey is not visible in the scope.
            InvalidDocumentFailure: If a stored plan or receipt no longer decodes.
        """
        if scope.journey_id is None:
            raise ValueError("a plan approval runs inside one journey; the scope must name it")
        journey_id = scope.journey_id
        request_hash = payload_content_hash(_approval_request(scope, request))
        with write_transaction(self._engine) as connection:
            if not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            stored = _stored_key(connection, scope, request.operation, request.replay_key)
            if stored is not None:
                if stored.request_hash != request_hash:
                    raise IdempotencyConflictFailure(operation=request.operation)
                return _stored_approval_receipt(connection, scope, stored, request.operation)
            current = _plan_payload(
                _plan_row(connection, scope, request.plan.id, request.expected_plan_version)
            )
            if current.approval_state is not PlanApprovalState.PROPOSED:
                raise PermissionFailure(
                    ErrorCode.POLICY_REJECTED,
                    "the stored plan version is not a draft; the journey's active plan is "
                    "unchanged.",
                    details={"record_id": current.id, "field": "approval_state"},
                )
            _require_current_inputs(connection, scope, request.expected_inputs)
            write_record_version(
                connection,
                scope,
                request.plan.id,
                request.plan,
                created_at=request.finished_at,
                expected_version=request.expected_plan_version,
            )
            moved = connection.execute(
                update(JOURNEYS)
                .where(
                    JOURNEYS.c.journey_id == journey_id,
                    JOURNEYS.c.owner_id == scope.owner_id,
                )
                .values(active_plan_id=request.plan.id, active_plan_version=request.plan.version)
            )
            if moved.rowcount != 1:
                raise NotFoundFailure()
            receipt = CommittedPlanApproval(
                run_id=request.run_id,
                journey_id=journey_id,
                plan_id=request.plan.id,
                plan_version=request.plan.version,
                previous_version=request.expected_plan_version,
                acknowledge_uncovered=request.acknowledge_uncovered,
            )
            _insert_approval_receipt(connection, scope, request, request_hash, receipt)
        return receipt


class SqlitePlanRevisionStore:
    """`PlanRevisionStore`: scoped plan reads and one atomic revision commit over SQLite.

    The approval store's mirror, and deliberately so: both operations write the same kind of thing
    — one immutable plan version plus the receipt that records the decision — and differ only in
    what they are allowed to move. Approval moves the journey's active plan pointer; a revision
    must not, because `PROPOSE_PLAN_REVISION_OPERATION` is a proposal until `approve_plan` approves
    it (US-10; PRD US-09). No statement here names `journeys.active_plan_id` or
    `journeys.active_plan_version`, so proposing a revision cannot change the plan a learner is
    working through.

    The two reads are the approval store's, reused rather than restated: `stored_plan` and
    `stored_objectives` are the same contract reached through the same scoped statements, so a
    revision cannot see a plan version an approval would not and cannot read a foreign journey's
    objective. Only `stored_revision` and `commit_revision` are new, and both are written against
    the `idempotency_keys` / `operation_runs` pair the approval receipt already uses.

    Attributes:
        _engine: Engine the reads and the one write transaction run over.
        _approvals: The approval store whose scoped plan and objective reads are reused, so one
            scoped statement serves both operations instead of two copies drifting apart.
        _clock: Injected instant source every commit stamps its two instants with.
    """

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        """Bind the revision store to one engine and one clock.

        Args:
            engine: Engine returned by `create_sqlite_engine`; no connection is opened here.
            clock: Source of the `started_at` and `finished_at` text a commit writes, `utc_now`
                when omitted. The engine's revision commit request carries no instants, so the
                clock is injected exactly as the approval route injects its own into its request.
        """
        self._engine = engine
        self._approvals = SqlitePlanApprovalStore(engine)
        self._clock = clock if clock is not None else _utc_now

    def stored_revision(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanRevision | None:
        """Read the revision one replay key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to; the lookup is filtered on it, so
                another owner's key is not found and never replayed.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The committed revision and both versions it names, or `None` when this key has not
            committed in the scope yet. Reading changes nothing.

        Raises:
            InvalidDocumentFailure: If the stored receipt no longer decodes or no longer matches
                the response hash it was written with.
        """
        with read_transaction(self._engine) as connection:
            stored = _stored_key(connection, scope, operation, replay_key)
            if stored is None:
                return None
            return _stored_revision_receipt(connection, scope, stored, operation)

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: int) -> PlanVersion:
        """Read one exact plan version inside the scope.

        Args:
            scope: Owner and optional journey the plan belongs to; a foreign plan is not found.
            plan_id: `plan:<uuid7>` identifier to read.
            version: Exact version to read, never "the current version".

        Returns:
            The stored plan version, whose own `version` equals the requested one.

        Raises:
            NotFoundFailure: If the identifier or the version is not visible in the scope,
                identical to an unknown identifier.
            InvalidDocumentFailure: If the stored payload is not a `PlanVersion`, or its recorded
                version disagrees with the row's.
        """
        return self._approvals.stored_plan(scope, plan_id, version)

    def stored_objectives(
        self, scope: Scope, objective_ids: Sequence[ObjectiveId]
    ) -> Mapping[ObjectiveId, LearningObjective]:
        """Read the current version of each objective one revised plan version declares.

        Args:
            scope: Owner and optional journey the objectives belong to.
            objective_ids: Canonical `objective:<slug>` identifiers the revised plan declares.

        Returns:
            One mapping entry per identifier the scope holds; an absent objective stays absent so
            the operation can refuse a revision that declares an objective storage cannot read.

        Raises:
            InvalidDocumentFailure: If a stored payload is not a `LearningObjective`.
            NotFoundFailure: If the scope names a journey this owner does not have.
        """
        return self._approvals.stored_objectives(scope, objective_ids)

    def commit_revision(self, scope: Scope, commit: PlanRevisionCommit) -> CommittedPlanRevision:
        """Write one proposed plan version and its receipt atomically and idempotently.

        The port's checks run in the order it states them, all inside the one `BEGIN IMMEDIATE`
        transaction and before the first write: the replay key, the base version's currency, the
        base version's approval state, and only then the write. The journey's active plan pointer
        is never named, which is what keeps a revision a proposal.

        Args:
            scope: Owner and journey the plan is scoped to; the journey must be set.
            commit: Proposed version, its recorded diff and the request naming both versions.

        Returns:
            The committed receipt, or the identical stored receipt when this key and request
            already committed. Nothing is written on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` if the plan version moved on, and
                `IDEMPOTENCY_CONFLICT` if the key already committed a different request. Nothing is
                written either way.
            PermissionFailure: `POLICY_REJECTED` if the stored current version is not approved.
            NotFoundFailure: If the plan or the journey is not visible in the scope.
            InvalidDocumentFailure: If a stored plan or receipt no longer decodes.
            ValueError: If the scope names no journey; a revision belongs to exactly one.
        """
        if scope.journey_id is None:
            raise ValueError("a plan revision runs inside one journey; the scope must name it")
        request = commit.request
        request_hash = payload_content_hash(_revision_request(scope, commit))
        started_at = self._clock()
        finished_at = self._clock()
        with write_transaction(self._engine) as connection:
            if not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            stored = _stored_key(
                connection, scope, PROPOSE_PLAN_REVISION_OPERATION, request.replay_key
            )
            if stored is not None:
                if stored.request_hash != request_hash:
                    raise IdempotencyConflictFailure(operation=PROPOSE_PLAN_REVISION_OPERATION)
                return _stored_revision_receipt(
                    connection, scope, stored, PROPOSE_PLAN_REVISION_OPERATION
                )
            current = _current_plan_version(connection, scope, request.plan_id)
            if current.version != request.base_version:
                raise ConflictFailure(
                    expected_version=request.base_version, actual_version=current.version
                )
            if current.approval_state is not PlanApprovalState.APPROVED:
                raise PermissionFailure(
                    ErrorCode.POLICY_REJECTED,
                    "the stored plan version is not approved; a revision starts from the plan the "
                    "learner accepted, and the journey's active plan is unchanged.",
                    details={"record_id": current.id, "field": "approval_state"},
                )
            written = write_record_version(
                connection,
                scope,
                request.revised.id,
                request.revised,
                created_at=finished_at,
                expected_version=request.base_version,
            )
            if written != request.revised.version:
                raise InvalidDocumentFailure(
                    "the revision wrote a version other than the one it proposed",
                    record_id=request.revised.id,
                    field="version",
                )
            receipt = CommittedPlanRevision(
                receipt_id=_revision_receipt_id(),
                journey_id=scope.journey_id,
                plan_id=request.plan_id,
                base_version=request.base_version,
                revised_version=request.revised.version,
                reason=request.reason,
            )
            _insert_revision_receipt(
                connection,
                scope,
                request_hash,
                receipt,
                replay_key=request.replay_key,
                started_at=started_at,
                finished_at=finished_at,
            )
        return receipt


def _revision_request(scope: Scope, commit: PlanRevisionCommit) -> dict[str, object]:
    """Build the canonical document a revision request hash covers.

    The whole proposed content is hashed rather than a summary of it: a replay key must be
    repeating the same revision, so any change to the proposed weeks, the base version or the
    learner's reason has to produce a different hash and a conflict.

    Args:
        scope: Owner and journey the revision is committed in.
        commit: The revision being committed.

    Returns:
        A JSON-shaped mapping of the scope, the operation, both versions, the reason and the
        proposed document, so one key names exactly one revision.
    """
    request = commit.request
    return {
        "owner_id": scope.owner_id,
        "journey_id": scope.journey_id,
        "operation": PROPOSE_PLAN_REVISION_OPERATION,
        "plan_id": request.plan_id,
        "base_version": request.base_version,
        "reason": request.reason,
        "revised": request.revised.model_dump(mode="json"),
    }


def _revision_receipt_document(receipt: CommittedPlanRevision) -> dict[str, object]:
    """Build the JSON document one stored revision receipt is rebuilt from.

    Args:
        receipt: The receipt to encode.

    Returns:
        The receipt's stable values, canonically encodable and carrying no payload text beyond the
        learner's own stated reason.
    """
    return {
        "receipt_id": receipt.receipt_id,
        "journey_id": receipt.journey_id,
        "plan_id": receipt.plan_id,
        "base_version": receipt.base_version,
        "revised_version": receipt.revised_version,
        "reason": receipt.reason,
    }


def _revision_run_inputs(request_hash: str, receipt: CommittedPlanRevision) -> dict[str, object]:
    """Build the `operation_runs.input_versions` document one revision stores.

    Args:
        request_hash: Hash of the revision request.
        receipt: The receipt the commit records.

    Returns:
        The three documented groups plus the `revision` receipt group this module adds, because
        the receipt and the learner's reason are values no stored record carries on their own.
    """
    document: dict[str, object] = {
        "committed_versions": {receipt.plan_id: receipt.revised_version},
        "event_ids": [],
        "expected_versions": {receipt.plan_id: receipt.base_version},
        REVISION_RECEIPT_KEY: {
            "request_hash": request_hash,
            "receipt": _revision_receipt_document(receipt),
        },
    }
    payload_content_hash(document)
    return document


def _revision_response_hash(
    operation: str, request_hash: str, receipt: CommittedPlanRevision
) -> str:
    """Return the response hash a revision receipt is stored with.

    Args:
        operation: Registered operation name the receipt belongs to.
        request_hash: Hash of the revision request.
        receipt: The receipt to hash.

    Returns:
        SHA-256 over the canonical document naming the operation, the request hash and the receipt.
    """
    return payload_content_hash(
        {
            "operation": operation,
            "request_hash": request_hash,
            "receipt": _revision_receipt_document(receipt),
        }
    )


def _stored_revision_receipt(
    connection: Connection, scope: Scope, stored: _StoredKey, operation: str
) -> CommittedPlanRevision:
    """Rebuild one stored revision receipt from its run row and verify its response hash.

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
    if _require_text(row[0], field="operation") != operation:
        raise _receipt_mismatch(field="operation")
    document = row[1]
    if not isinstance(document, Mapping):
        raise _receipt_mismatch(field="input_versions")
    group = cast("Mapping[object, object]", document).get(REVISION_RECEIPT_KEY)
    if not isinstance(group, Mapping):
        raise _receipt_mismatch(field="input_versions")
    decoded = cast("Mapping[object, object]", group)
    request_hash = _require_text(decoded.get("request_hash"), field="request_hash")
    raw = decoded.get("receipt")
    if not isinstance(raw, Mapping):
        raise _receipt_mismatch(field="input_versions")
    receipt = _decoded_revision_receipt(cast("Mapping[str, object]", raw))
    if stored.request_hash != request_hash:
        raise _receipt_mismatch(field="request_hash")
    if stored.response_hash != _revision_response_hash(operation, request_hash, receipt):
        raise _receipt_mismatch(field="response_hash")
    return receipt


def _decoded_revision_receipt(value: Mapping[str, object]) -> CommittedPlanRevision:
    """Decode one stored revision receipt document into its value object.

    Args:
        value: The stored receipt mapping.

    Returns:
        The validated receipt.

    Raises:
        InvalidDocumentFailure: If a field is missing, mistyped, or the receipt itself refuses the
            values, for example a revised version that is not the base's successor.
    """
    receipt_id = value.get("receipt_id")
    journey_id = value.get("journey_id")
    plan_id = value.get("plan_id")
    base_version = value.get("base_version")
    revised_version = value.get("revised_version")
    reason = value.get("reason")
    if (
        not isinstance(receipt_id, str)
        or not isinstance(journey_id, str)
        or not isinstance(plan_id, str)
        or not isinstance(base_version, int)
        or isinstance(base_version, bool)
        or not isinstance(revised_version, int)
        or isinstance(revised_version, bool)
        or not isinstance(reason, str)
    ):
        raise InvalidDocumentFailure(REVISION_RECEIPT_MISMATCH_MESSAGE, field="receipt")
    try:
        return CommittedPlanRevision(
            receipt_id=receipt_id,
            journey_id=journey_id,
            plan_id=plan_id,
            base_version=base_version,
            revised_version=revised_version,
            reason=reason,
        )
    except ValueError as error:
        raise InvalidDocumentFailure(REVISION_RECEIPT_MISMATCH_MESSAGE, field="receipt") from error


def _insert_revision_receipt(
    connection: Connection,
    scope: Scope,
    request_hash: str,
    receipt: CommittedPlanRevision,
    *,
    replay_key: str,
    started_at: datetime,
    finished_at: datetime,
) -> None:
    """Insert the completed run row and the idempotency row of one revision.

    Args:
        connection: Connection inside the revision's write transaction.
        scope: Owner and journey the rows are written from.
        request_hash: Hash of the revision request.
        receipt: The receipt the commit records.
        replay_key: Caller-supplied key naming the idempotency row and the run.
        started_at: Instant the commit started, from the adapter's clock.
        finished_at: Instant the commit finished, from the adapter's clock.

    Raises:
        RuntimeError: If either insert is refused, which `BEGIN IMMEDIATE` plus the lookup above
            make impossible; it is reported as a defect rather than as a domain outcome.
    """
    finished = _timestamp_text(finished_at)
    try:
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=receipt.receipt_id,
                operation=PROPOSE_PLAN_REVISION_OPERATION,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                idempotency_key=replay_key,
                input_versions=_revision_run_inputs(request_hash, receipt),
                status=OperationStatus.COMPLETE.value,
                started_at=_timestamp_text(started_at),
                finished_at=finished,
                attempt_count=1,
            )
        )
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=scope.owner_id,
                operation=PROPOSE_PLAN_REVISION_OPERATION,
                key=replay_key,
                request_hash=request_hash,
                run_id=receipt.receipt_id,
                response_hash=_revision_response_hash(
                    PROPOSE_PLAN_REVISION_OPERATION, request_hash, receipt
                ),
                created_at=finished,
            )
        )
    except IntegrityError as error:
        raise RuntimeError(
            "the revision receipt collided inside BEGIN IMMEDIATE; the write lock should have "
            "made the lookup above the only decision about this key"
        ) from error


def _revision_receipt_id() -> str:
    """Mint the receipt and run identifier one revision commit is filed under.

    Returns:
        One `run:<uuid7>` identifier, unique per commit, so the `operation_runs` row that carries
        the receipt is addressable like any other. A replay reads that row through the idempotency
        key and returns the identifier this function minted on the first attempt.
    """
    return f"{REVISION_RECEIPT_PREFIX}{uuid.uuid7()}"


def _current_plan_version(connection: Connection, scope: Scope, plan_id: PlanId) -> PlanVersion:
    """Read the current version of one plan inside the caller's scope.

    Args:
        connection: Connection inside the revision's write transaction, so the currency check and
            the write below it see one state.
        scope: Owner and journey the plan belongs to.
        plan_id: Identifier whose current version is wanted.

    Returns:
        The highest version of that identifier visible in the scope.

    Raises:
        NotFoundFailure: If no version of the identifier is visible, identical to an unknown one.
        InvalidDocumentFailure: If the stored payload is not a `PlanVersion`.
    """
    statement = (
        _RECORD_SELECT.where(*_scope_filter(scope), RECORDS.c.record_id == plan_id)
        .order_by(RECORDS.c.version.desc())
        .limit(1)
    )
    row = connection.execute(statement).one_or_none()
    if row is None:
        raise NotFoundFailure()
    return _plan_payload(row)


def _approval_request(scope: Scope, request: PlanApprovalCommit) -> dict[str, object]:
    """Build the canonical document the approval request hash covers.

    Args:
        scope: Owner and journey the decision is made in.
        request: The activation being committed.

    Returns:
        A JSON-shaped mapping of scope, operation and every decision field, so a key reused for a
        different plan or acknowledgement produces a different hash and a conflict.
    """
    return {
        "owner_id": scope.owner_id,
        "journey_id": scope.journey_id,
        "operation": request.operation,
        "plan_id": request.plan.id,
        "plan_version": request.expected_plan_version,
        "expected_inputs": [
            {"kind": entry.kind.value, "version": entry.version}
            for entry in request.expected_inputs
        ],
        "acknowledge_uncovered": request.acknowledge_uncovered,
    }


def _approval_receipt_document(receipt: CommittedPlanApproval) -> dict[str, object]:
    """Build the JSON document one stored approval receipt is rebuilt from.

    Args:
        receipt: The receipt to encode.

    Returns:
        The receipt's stable values, canonically encodable.
    """
    return {
        "run_id": receipt.run_id,
        "journey_id": receipt.journey_id,
        "plan_id": receipt.plan_id,
        "plan_version": receipt.plan_version,
        "previous_version": receipt.previous_version,
        "acknowledge_uncovered": receipt.acknowledge_uncovered,
    }


def _approval_run_inputs(request_hash: str, receipt: CommittedPlanApproval) -> dict[str, object]:
    """Build the `operation_runs.input_versions` document one activation stores.

    Args:
        request_hash: Hash of the approval request.
        receipt: The receipt the activation commits.

    Returns:
        The three documented groups plus the `approval` receipt group this module adds, because
        the acknowledgement is the one value no stored record carries.
    """
    document: dict[str, object] = {
        "committed_versions": {receipt.plan_id: receipt.plan_version},
        "event_ids": [],
        "expected_versions": {receipt.plan_id: receipt.previous_version},
        APPROVAL_RECEIPT_KEY: {
            "request_hash": request_hash,
            "receipt": _approval_receipt_document(receipt),
        },
    }
    payload_content_hash(document)
    return document


def _approval_response_hash(
    operation: str, request_hash: str, receipt: CommittedPlanApproval
) -> str:
    """Return the response hash an approval receipt is stored with.

    Args:
        operation: Registered operation name the receipt belongs to.
        request_hash: Hash of the approval request.
        receipt: The receipt to hash.

    Returns:
        SHA-256 over the canonical document naming the operation, the request hash and the receipt.
    """
    return payload_content_hash(
        {
            "operation": operation,
            "request_hash": request_hash,
            "receipt": _approval_receipt_document(receipt),
        }
    )


def _stored_approval_receipt(
    connection: Connection, scope: Scope, stored: _StoredKey, operation: str
) -> CommittedPlanApproval:
    """Rebuild one stored approval receipt from its run row and verify its response hash.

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
    group = cast("Mapping[object, object]", document).get(APPROVAL_RECEIPT_KEY)
    if not isinstance(group, Mapping):
        raise _receipt_mismatch(field="input_versions")
    decoded = cast("Mapping[object, object]", group)
    request_hash = _require_text(decoded.get("request_hash"), field="request_hash")
    raw = decoded.get("receipt")
    if not isinstance(raw, Mapping):
        raise _receipt_mismatch(field="input_versions")
    receipt = _decoded_approval_receipt(cast("Mapping[str, object]", raw))
    if stored.request_hash != request_hash:
        raise _receipt_mismatch(field="request_hash")
    if stored.response_hash != _approval_response_hash(operation, request_hash, receipt):
        raise _receipt_mismatch(field="response_hash")
    return receipt


def _decoded_approval_receipt(value: Mapping[str, object]) -> CommittedPlanApproval:
    """Decode one stored approval receipt document into its value object.

    Args:
        value: The stored receipt mapping.

    Returns:
        The validated receipt.

    Raises:
        InvalidDocumentFailure: If a field is missing, mistyped, or the receipt itself refuses the
            values (for example an approved version that is not the reviewed draft's successor).
    """
    run_id = value.get("run_id")
    journey_id = value.get("journey_id")
    plan_id = value.get("plan_id")
    plan_version = value.get("plan_version")
    previous_version = value.get("previous_version")
    acknowledge_uncovered = value.get("acknowledge_uncovered")
    if (
        not isinstance(run_id, str)
        or not isinstance(journey_id, str)
        or not isinstance(plan_id, str)
        or not isinstance(plan_version, int)
        or isinstance(plan_version, bool)
        or not isinstance(previous_version, int)
        or isinstance(previous_version, bool)
        or not isinstance(acknowledge_uncovered, bool)
    ):
        raise InvalidDocumentFailure(APPROVAL_RECEIPT_MISMATCH_MESSAGE, field="receipt")
    try:
        return CommittedPlanApproval(
            run_id=run_id,
            journey_id=journey_id,
            plan_id=plan_id,
            plan_version=plan_version,
            previous_version=previous_version,
            acknowledge_uncovered=acknowledge_uncovered,
        )
    except ValueError as error:
        raise InvalidDocumentFailure(APPROVAL_RECEIPT_MISMATCH_MESSAGE, field="receipt") from error


def _insert_approval_receipt(
    connection: Connection,
    scope: Scope,
    request: PlanApprovalCommit,
    request_hash: str,
    receipt: CommittedPlanApproval,
) -> None:
    """Insert the completed run row and the idempotency row of one activation.

    Args:
        connection: Connection inside the activation's write transaction.
        scope: Owner and journey the rows are written from.
        request: The activation being committed.
        request_hash: Hash of the approval request.
        receipt: The receipt the activation commits.

    Raises:
        RuntimeError: If either insert is refused, which `BEGIN IMMEDIATE` plus the lookup above
            make impossible; it is reported as a defect rather than a domain outcome.
    """
    finished_at = _timestamp_text(request.finished_at)
    try:
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=request.run_id,
                operation=request.operation,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                idempotency_key=request.replay_key,
                input_versions=_approval_run_inputs(request_hash, receipt),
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
                request_hash=request_hash,
                run_id=request.run_id,
                response_hash=_approval_response_hash(request.operation, request_hash, receipt),
                created_at=finished_at,
            )
        )
    except IntegrityError as error:
        raise RuntimeError(
            "the approval receipt collided inside BEGIN IMMEDIATE; the write lock should have made "
            "the lookup above the only decision about this key"
        ) from error


def _plan_row(connection: Connection, scope: Scope, plan_id: PlanId, version: int) -> Any:
    """Read one exact plan record row inside the caller's scope.

    Args:
        connection: Connection the statement runs on.
        scope: Owner and optional journey the plan belongs to.
        plan_id: `plan:<uuid7>` identifier to read.
        version: Exact version to read.

    Returns:
        The selected record row.

    Raises:
        NotFoundFailure: If the identifier or the version is not visible in the scope, identical to
            an absent one.
    """
    statement = _RECORD_SELECT.where(
        *_scope_filter(scope),
        RECORDS.c.record_id == plan_id,
        RECORDS.c.version == version,
    )
    row = connection.execute(statement).one_or_none()
    if row is None:
        raise NotFoundFailure()
    return row


def _plan_payload(row: Any) -> PlanVersion:
    """Decode one plan record row and require it to be a `PlanVersion`.

    Args:
        row: The selected record row.

    Returns:
        The decoded plan version.

    Raises:
        InvalidDocumentFailure: If the row is not a plan record or no longer decodes.
    """
    stored = _decode_record(row)
    if stored.record_type is not RecordType.PLAN or not isinstance(stored.payload, PlanVersion):
        raise InvalidDocumentFailure(
            "the stored row is not a plan version record",
            record_id=stored.record_id,
            field="payload",
        )
    return stored.payload


def _require_current_inputs(
    connection: Connection, scope: Scope, expected: Sequence[PlanInputVersion]
) -> None:
    """Check the pinned input versions inside the approval's own transaction.

    Args:
        connection: Connection inside the write transaction, so the checks and the write see one
            state.
        scope: Owner and journey the inputs are read in.
        expected: The pin the approved plan records.

    Raises:
        ConflictFailure: `STALE_VERSION` naming both versions of the first kind that moved.
    """
    for entry in expected:
        actual = _current_input_version(connection, scope, entry.kind)
        if actual != entry.version:
            raise ConflictFailure(
                expected_version=entry.version,
                actual_version=0 if actual is None else actual,
            )


def _current_input_version(connection: Connection, scope: Scope, kind: PlanInputKind) -> int | None:
    """Return the version current in storage for one frozen input kind.

    Args:
        connection: Connection inside the write transaction.
        scope: Owner and journey the input is read in.
        kind: Which frozen input to resolve.

    Returns:
        The current version, or `None` when the scope holds nothing for that kind.

    Notes:
        `CONSTRAINTS` is the journey record's current version, `ONTOLOGY` the reviewed catalogue
        version, `EVIDENCE` the highest version of the reviewed gap analyses the plan was proposed
        from and `PROFILE` the reviewed profile baseline. The journey record is read through
        `contract_scope` because the journey route commits it owner-scoped, so a journey-scoped
        statement would resolve no version and report the pin as missing (F-GOLDEN-01,
        F-GOLDEN-09); the read stays filtered on the owner and on the caller's own journey
        identifier, and this adapter re-checks that journey before the pin is resolved. A kind this
        adapter cannot resolve is `None`, which the caller reports as a stale mismatch rather than
        skipping the check.
    """
    if kind is PlanInputKind.CONSTRAINTS:
        return _current_record_version(connection, contract_scope(scope), scope.journey_id)
    if kind is PlanInputKind.EVIDENCE:
        return _highest_version(connection, scope, RecordType.GAP)
    if kind is PlanInputKind.PROFILE:
        return _highest_version(connection, scope, RecordType.PROFILE)
    if kind is PlanInputKind.ONTOLOGY:
        value = connection.execute(
            select(CANONICAL_ENTRIES.c.catalog_version)
            .order_by(CANONICAL_ENTRIES.c.catalog_version.desc())
            .limit(1)
        ).scalar_one_or_none()
        return None if value is None else int(cast(int, value))
    return None


def _current_record_version(
    connection: Connection, scope: Scope, record_id: str | None
) -> int | None:
    """Return the highest visible version of one record identifier.

    Args:
        connection: Connection inside the write transaction.
        scope: Owner and optional journey the record belongs to.
        record_id: Identifier to read, or `None` when the scope names no journey.

    Returns:
        The highest visible version, or `None` when nothing is visible.
    """
    if record_id is None:
        return None
    statement = (
        select(RECORDS.c.version)
        .where(*_scope_filter(scope), RECORDS.c.record_id == record_id)
        .order_by(RECORDS.c.version.desc())
        .limit(1)
    )
    value = connection.execute(statement).scalar_one_or_none()
    return None if value is None else int(cast(int, value))


def _highest_version(connection: Connection, scope: Scope, record_type: RecordType) -> int | None:
    """Return the highest current version among one record type in the caller's scope.

    Args:
        connection: Connection inside the write transaction.
        scope: Owner and optional journey the records belong to.
        record_type: Type whose highest version is wanted.

    Returns:
        The highest version, or `None` when the scope holds no current record of that type.
    """
    statement = select(RECORDS.c.version).where(
        *_scope_filter(scope),
        RECORDS.c.record_type == record_type.value,
        RECORDS.c.superseded_by.is_(None),
    )
    versions = [int(cast(int, value)) for value in connection.execute(statement).scalars()]
    return max(versions) if versions else None


class SqlitePlanDocumentStore:
    """`PlanDocumentStore` over `plan_documents`, keyed by `(plan_id, version)`."""

    def __init__(self, engine: Engine, *, clock: Callable[[], datetime] | None = None) -> None:
        """Bind the document store to one engine and one clock.

        Args:
            engine: Engine returned by `create_sqlite_engine`.
            clock: Source of the row's `created_at`; `utc_now` when omitted, because the document
                carries no clock of its own.
        """
        self._engine = engine
        self._clock = clock if clock is not None else _utc_now

    def stored_document(self, scope: Scope, plan_id: PlanId, version: int) -> PlanDocument | None:
        """Read the document filed for one exact plan version, if any.

        Args:
            scope: Owner and optional journey the plan belongs to.
            plan_id: `plan:<uuid7>` identifier the document projects.
            version: Exact plan version to read.

        Returns:
            The stored document, or `None` when this version has no document in the scope yet.

        Raises:
            InvalidDocumentFailure: If the stored row no longer decodes as a `PlanDocument`, or its
                content hash disagrees with the Markdown it carries.
        """
        statement = select(
            PLAN_DOCUMENTS.c.markdown,
            PLAN_DOCUMENTS.c.sections,
            PLAN_DOCUMENTS.c.appendices,
            PLAN_DOCUMENTS.c.content_hash,
        ).where(
            PLAN_DOCUMENTS.c.owner_id == scope.owner_id,
            PLAN_DOCUMENTS.c.plan_id == plan_id,
            PLAN_DOCUMENTS.c.version == version,
        )
        if scope.journey_id is not None:
            statement = statement.where(PLAN_DOCUMENTS.c.journey_id == scope.journey_id)
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            return None
        markdown = row[0]
        if not isinstance(markdown, str) or not markdown:
            raise InvalidDocumentFailure(
                "the stored plan document carries no Markdown", record_id=plan_id, field="markdown"
            )
        if content_hash_of(markdown) != row[3]:
            raise InvalidDocumentFailure(
                "the stored plan document content hash does not describe its Markdown",
                record_id=plan_id,
                field="content_hash",
            )
        try:
            return PlanDocument.model_validate(
                {
                    "schema_version": 1,
                    "plan_id": plan_id,
                    "plan_version": version,
                    "markdown": markdown,
                    "sections": row[1],
                    "appendices": row[2],
                    "content_hash": row[3],
                }
            )
        except ValueError as error:
            raise InvalidDocumentFailure(
                "the stored plan document no longer matches its contract",
                record_id=plan_id,
                field="payload",
            ) from error

    def store_document(self, scope: Scope, document: PlanDocument) -> PlanDocument:
        """File one rendered document under its plan version, idempotently.

        Args:
            scope: Owner and journey the plan version belongs to.
            document: Rendered document naming its own `plan_id` and `plan_version`.

        Returns:
            The stored document, or the identical document already filed under this key.

        Raises:
            ConflictFailure: `STALE_VERSION` if this key already holds a document with a different
                content hash.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ValueError: If the scope names no journey; a document belongs to exactly one.
        """
        if scope.journey_id is None:
            raise ValueError("a plan document belongs to one journey; the scope must name it")
        stored = self.stored_document(scope, document.plan_id, document.plan_version)
        if stored is not None:
            if stored.content_hash != document.content_hash:
                raise ReportFailure(
                    ErrorCode.STALE_VERSION,
                    f"plan {document.plan_id} version {document.plan_version} already has a stored "
                    "document with different content; a rendered document cannot change under a "
                    "version a learner already read.",
                    details={"record_id": document.plan_id, "field": "content_hash"},
                )
            return stored
        created_at = _timestamp_text(self._clock())
        with write_transaction(self._engine) as connection:
            if not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            existing = connection.execute(
                select(PLAN_DOCUMENTS.c.content_hash).where(
                    PLAN_DOCUMENTS.c.owner_id == scope.owner_id,
                    PLAN_DOCUMENTS.c.journey_id == scope.journey_id,
                    PLAN_DOCUMENTS.c.plan_id == document.plan_id,
                    PLAN_DOCUMENTS.c.version == document.plan_version,
                )
            ).scalar_one_or_none()
            if existing is not None:
                if cast(str, existing) != document.content_hash:
                    raise ReportFailure(
                        ErrorCode.STALE_VERSION,
                        f"plan {document.plan_id} version {document.plan_version} already has a "
                        "stored document with different content.",
                        details={"record_id": document.plan_id, "field": "content_hash"},
                    )
                return document
            connection.execute(
                insert(PLAN_DOCUMENTS).values(
                    plan_id=document.plan_id,
                    version=document.plan_version,
                    owner_id=scope.owner_id,
                    journey_id=scope.journey_id,
                    markdown=document.markdown,
                    sections=[section.model_dump(mode="json") for section in document.sections],
                    appendices=[
                        appendix.model_dump(mode="json") for appendix in document.appendices
                    ],
                    narratives=[
                        section.model_dump(mode="json")
                        for section in document.sections
                        if section.narrative is not None
                    ],
                    content_hash=document.content_hash,
                    created_at=created_at,
                )
            )
        return document


class SqlitePlanRunPins:
    """Pins the durable `operation_runs` row one plan generation dispatches into."""

    def __init__(self, engine: Engine) -> None:
        """Bind the pin writer to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`.
        """
        self._engine = engine

    def pin_run(
        self,
        scope: Scope,
        *,
        run_id: RunId,
        operation: str,
        idempotency_key: str,
        started_at: datetime,
    ) -> None:
        """Insert one addressable `needs_input` run row before the operation dispatches.

        Args:
            scope: Owner and optional journey the run is scoped to.
            run_id: `run:<uuid7>` identifier the runner will claim.
            operation: Registered operation name the run belongs to.
            idempotency_key: Replay key, stored for correlation only.
            started_at: Instant the run is pinned; it must carry a timezone.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have, or the
                identifier is already recorded outside this scope. Identical to a read (D-06).
            RuntimeError: If this scope already holds the identifier, which is a caller defect.
            ValueError: If a timestamp is naive.
        """
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            statement = select(OPERATION_RUNS.c.run_id).where(
                OPERATION_RUNS.c.run_id == run_id,
                OPERATION_RUNS.c.owner_id == scope.owner_id,
            )
            if scope.journey_id is not None:
                statement = statement.where(OPERATION_RUNS.c.journey_id == scope.journey_id)
            if connection.execute(statement).one_or_none() is not None:
                raise RuntimeError(DUPLICATE_PINNED_RUN_MESSAGE)
            try:
                connection.execute(
                    insert(OPERATION_RUNS).values(
                        run_id=run_id,
                        operation=operation,
                        owner_id=scope.owner_id,
                        journey_id=scope.journey_id,
                        idempotency_key=idempotency_key,
                        input_versions={
                            "committed_versions": {},
                            "event_ids": [],
                            "expected_versions": {},
                        },
                        status=OperationStatus.NEEDS_INPUT.value,
                        attempt_count=0,
                        started_at=_timestamp_text(started_at),
                    )
                )
            except IntegrityError as error:
                raise NotFoundFailure() from error


class SqliteJourneyPointers:
    """Reads the journey's approved-plan pointer, which the approval commit moves."""

    def __init__(self, engine: Engine) -> None:
        """Bind the pointer reads to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`.
        """
        self._engine = engine

    def active_plan(self, scope: Scope) -> tuple[PlanId, int] | None:
        """Read the approved plan a journey is working through.

        Args:
            scope: Owner and journey-scoped authorisation; a plan pointer belongs to one journey.

        Returns:
            The plan identifier and version, or `None` when the journey has no approved plan yet.

        Raises:
            ValueError: If the scope names no journey.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the pointer columns disagree (one set, one absent) or the
                version is not positive.
        """
        if scope.journey_id is None:
            raise ValueError(
                "a journey plan pointer belongs to one journey; the scope must name it"
            )
        statement = select(JOURNEYS.c.active_plan_id, JOURNEYS.c.active_plan_version).where(
            JOURNEYS.c.journey_id == scope.journey_id,
            JOURNEYS.c.owner_id == scope.owner_id,
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            raise NotFoundFailure()
        plan_id, plan_version = row
        if plan_id is None and plan_version is None:
            return None
        if not isinstance(plan_id, str) or not isinstance(plan_version, int):
            raise InvalidDocumentFailure(
                "the journey plan pointer names an identifier and a positive version, or neither",
                record_id=scope.journey_id,
                field="active_plan_version",
            )
        if plan_version < 1:
            raise InvalidDocumentFailure(
                "the journey plan pointer version is positive, or absent",
                record_id=scope.journey_id,
                field="active_plan_version",
            )
        return plan_id, plan_version


def _utc_now() -> datetime:
    """Return the current instant in UTC.

    Returns:
        A timezone-aware instant, so a row's `created_at` always carries a timezone.
    """
    return datetime.now(tz=UTC)
