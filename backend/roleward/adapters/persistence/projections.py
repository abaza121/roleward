"""SQLite persistence for the rebuildable skill-state, readiness and path-progress reads (I4–I5).

The engine needs three families of derived rows from this adapter. `SqliteProjectionStore`
implements `SkillProjectionStore`: the accepted evidence and observations of one skill at one scope
together with the journal watermark they were read at, one stored projection row, and one idempotent
write of a folded projection. `SqliteReadinessStore` implements `ReadinessStore`: one approved plan
version with the requirement, objective and stored skill-projection inputs of a readiness fold at
one watermark, plus the idempotent readiness and next-action cache rows plan §7.2 reserves.
`SqlitePathProgressStore` implements I5.07's `PathProgressStore`: one stored `skill_path` version
with the approved plan and every recorded step fact — attempts, evaluations, accepted evidence,
session records, exposure events and the journal's own skip/reopen events — at one watermark. All
three sit behind engine ports, so the engine holds no SQL and no driver (ADR-001).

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
produce a projection whose watermark does not cover its evidence. `readiness_records` follows the
same shape: the head is read first, then the journey's active plan pointer, the exact plan version,
the requirement and objective rows and every stored skill projection, all in that one transaction.
`progress_records` is the third: the head, the stored path rows, the active plan pointer and its
exact version, then the attempt, evaluation, evidence, session, exposure and step-event rows, all at
one snapshot so a progress fold names a watermark that covers every fact it folded.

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
served projection. The readiness and next-action caches follow the same rule under their own
`kind`, keyed by the plan version, so `get_readiness` and `get_next_action` each write one derived
row rather than a version history.

What this adapter does not do
-----------------------------
It does not read a clock, fold a projection, choose the required objectives, split a requirement
set, mint an identifier or write an evidence record: the caller supplies the projection or report
and the commit instant. It also does not journal an `evaluation_accepted` milestone, so the
watermark it reads is the scope's journal head rather than a per-record sequence; that sequence
arrives when the event is journaled outside this card's scope.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, NamedTuple, cast

from pydantic import ValidationError
from sqlalchemy import ColumnElement, Connection, Engine, Row, Select, func, insert, select, update
from sqlalchemy.engine import RowMapping

from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import EVENTS, JOURNEYS, PROJECTIONS, RECORDS
from roleward.adapters.persistence.sqlite.store import (
    _RECORD_SELECT,  # pyright: ignore[reportPrivateUsage]
    _decode_record,  # pyright: ignore[reportPrivateUsage]
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _parse_timestamp,  # pyright: ignore[reportPrivateUsage]
    _require_positive_int,  # pyright: ignore[reportPrivateUsage]
    _scope_filter,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.assessment import (
    Attempt,
    Evaluation,
    EventWatermark,
    Observation,
    ReadinessReport,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import Evidence, EvidenceScope
from roleward.engine.contracts.ids import AttemptId, PlanId, SkillId
from roleward.engine.contracts.notebook import StudySession
from roleward.engine.contracts.path import SkillPathVersion
from roleward.engine.contracts.planning import LearningObjective, PlanVersion
from roleward.engine.contracts.requirements import Requirement
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
    payload_content_hash,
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
from roleward.engine.runtime.operation_registry import NextActionReport
from roleward.engine.runtime.path_progress import (
    EXPOSURE_RECORDED_EVENT,
    PATH_STEP_AGGREGATE_TYPE,
    PATH_STEP_REOPENED_EVENT,
    PATH_STEP_SKIPPED_EVENT,
    SKILL_PATH_PROJECTION_KIND,
    PathStepSkip,
    ProgressRecords,
    StepEvent,
    StepEventKind,
)
from roleward.engine.runtime.progress import SkillStateListing
from roleward.engine.runtime.projection import JourneyMilestone
from roleward.engine.runtime.readiness import (
    NEXT_ACTION_PROJECTION_KIND,
    READINESS_PROJECTION_KIND,
    NextActionReportWrite,
    ReadinessRecords,
    ReadinessReportWrite,
    StoredNextActionReport,
    StoredReadinessReport,
    report_key,
)
from roleward.engine.runtime.session import EXPOSURE_AGGREGATE_TYPE, ExposurePayload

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


#: Safe text a stored path row that is not a path version carries.
INVALID_PATH_MESSAGE: Final[str] = (
    "the stored path payload is not a learning-path version, so it cannot be read as derived state"
)

#: Safe text a stored path whose row hash no longer describes its payload carries.
PATH_HASH_MESSAGE: Final[str] = (
    "the stored path content hash does not describe its stored payload, so the row was changed "
    "outside the path port"
)

#: Safe text a stored exposure event that is not one recorded exposure carries.
INVALID_EXPOSURE_EVENT_MESSAGE: Final[str] = (
    "the stored exposure event does not decode as one recorded exposure of an activity's lesson, "
    "so it cannot be read as a completion"
)

#: Safe text a stored skip or reopen event that is not one learner step act carries.
INVALID_STEP_EVENT_MESSAGE: Final[str] = (
    "the stored step event does not decode as one explicit skip or reopen of a path step, so it "
    "cannot be folded into a step state"
)


class _PathStepSkipped(StrEnum):
    """The documented `path_step_skipped` journal step, named locally for the append it feeds.

    C3's `JourneyMilestone` folds only the three journey steps a progress list shows, so this module
    cannot add a member to it. `append` reads only the value's `.value` and applies its own scope,
    duplicate and canonical-encoding rules to the payload, which is exactly how the session adapter
    names the exposure step it writes.
    """

    PATH_STEP_SKIPPED = PATH_STEP_SKIPPED_EVENT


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

    def journey_skill_states(self, scope: Scope) -> SkillStateListing:
        """Read every stored skill-state projection of one journey at one watermark (I5.08).

        US-14's progress read reports skill evidence row by row, so it needs the journey's whole
        `skill_state` family rather than one skill at one scope. The head is read first, so the
        transaction's snapshot is fixed by it and every row returned was committed at or below the
        watermark the report names; the rows themselves are decoded through the same codec the
        single-row read uses, so a payload changed outside the projection port is still refused.

        Args:
            scope: Journey-scoped authorisation; its owner and journey filter both statements.

        Returns:
            The journal head and every stored projection of the journey, ordered by skill
            identifier, then by the row's own watermark and scope so two reads of one state agree.

        Raises:
            ValueError: If the scope names no journey; a projection belongs to one journey.
            InvalidDocumentFailure: If a stored row no longer decodes as a skill projection, or
                disagrees with its key, content hash or watermark column, or if the journal head is
                not a non-negative integer.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            # The head is read first so the transaction's snapshot is fixed by it: every row read
            # below was committed at or below the watermark the report will claim.
            head = connection.execute(_watermark_statement(scope)).one()
            rows = connection.execute(_skill_projection_statement(scope)).mappings().all()
        watermark = _require_watermark(head[0])
        return SkillStateListing(
            watermark=watermark,
            projections=tuple(
                sorted(
                    (_readiness_skill_projection(row) for row in rows),
                    key=lambda projection: (
                        projection.skill_id,
                        projection.watermark,
                        projection.scope,
                    ),
                )
            ),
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


#: Safe text a stored readiness payload that is not the report its key names carries.
INVALID_READINESS_MESSAGE: Final[str] = (
    "the stored readiness payload is not the report its plan version names, so it cannot be read "
    "as derived state"
)

#: Safe text a stored next-action payload that is not the recommendation its key names carries.
INVALID_NEXT_ACTION_MESSAGE: Final[str] = (
    "the stored next-action payload is not the recommendation its plan version names, so it cannot "
    "be read as derived state"
)

#: Safe text a stored derived report whose hash no longer describes its payload carries.
REPORT_HASH_MESSAGE: Final[str] = (
    "the stored derived report content hash does not describe its stored payload, so the row was "
    "changed outside the readiness port"
)

#: Safe text a stored derived report whose watermark column and payload disagree carries.
REPORT_WATERMARK_MESSAGE: Final[str] = (
    "the stored derived report watermark column and its payload disagree, so neither can be "
    "trusted as the journal head this report was built through"
)


class SqliteReadinessStore:
    """`ReadinessStore` over the 0005 `projections`, `records`, `events` and `journeys` tables.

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

    def readiness_records(
        self, scope: Scope, plan_version: RecordVersion | None
    ) -> ReadinessRecords:
        """Read one approved plan version and every input a readiness fold consumes.

        Args:
            scope: Journey-scoped authorisation; its owner and journey filter every statement.
            plan_version: Exact plan version to read, or `None` for the journey's active one.

        Returns:
            The journal head, the plan version and the requirement, objective and stored skill
            projection rows read at that head, in identifier order.

        Raises:
            ValueError: If the scope names no journey.
            NotFoundFailure: If the journey is not visible, holds no active plan or holds no
                record at the requested version. A foreign journey and an unknown one answer
                identically.
            InvalidDocumentFailure: If a pointer or stored row does not decode as its contract.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            # The head is read first so the transaction's snapshot is fixed by it: every record
            # read below was committed at or below the watermark this fold stamps.
            head = connection.execute(_watermark_statement(scope)).one()
            pointer = connection.execute(_active_plan_statement(scope)).mappings().one_or_none()
            if pointer is None:
                raise NotFoundFailure()
            plan_id_value = pointer.active_plan_id
            plan_version_value = pointer.active_plan_version
            if plan_id_value is None or plan_version_value is None:
                raise NotFoundFailure()
            snapshot_value = pointer.job_snapshot_id
            job_snapshot_id = (
                None
                if snapshot_value is None
                else _require_text(snapshot_value, field="job_snapshot_id")
            )
            plan_id = _require_text(plan_id_value, field="active_plan_id")
            active_version = _require_positive_int(
                plan_version_value, field="active_plan_version", record_id=None
            )
            selected_version = active_version if plan_version is None else plan_version
            plan_row = connection.execute(
                _plan_statement(scope, plan_id, selected_version)
            ).one_or_none()
            if plan_row is None:
                raise NotFoundFailure()
            plan = _require_payload(_decode_record(plan_row), PlanVersion)
            if plan.version != selected_version:
                raise InvalidDocumentFailure(
                    "the stored plan payload does not declare the version its row does",
                    record_id=plan_id,
                    field="version",
                )
            requirement_rows = connection.execute(
                _record_statement(scope, RecordType.REQUIREMENT)
            ).all()
            objective_rows = connection.execute(
                _record_statement(scope, RecordType.OBJECTIVE)
            ).all()
            projection_rows = (
                connection.execute(_skill_projection_statement(scope)).mappings().all()
            )
        watermark = _require_watermark(head[0])
        requirements = tuple(
            sorted(
                (_require_payload(_decode_record(row), Requirement) for row in requirement_rows),
                key=lambda requirement: requirement.id,
            )
        )
        objectives = tuple(
            sorted(
                (
                    _require_payload(_decode_record(row), LearningObjective)
                    for row in objective_rows
                ),
                key=lambda objective: objective.id,
            )
        )
        projections = tuple(
            sorted(
                (_readiness_skill_projection(row) for row in projection_rows),
                key=lambda projection: (projection.skill_id, projection.scope),
            )
        )
        return ReadinessRecords(
            watermark=watermark,
            plan=plan,
            requirements=requirements,
            objectives=objectives,
            projections=projections,
            job_snapshot_id=job_snapshot_id,
        )

    def stored_readiness(
        self, scope: Scope, plan_id: PlanId, plan_version: RecordVersion
    ) -> StoredReadinessReport | None:
        """Read the readiness cache row filed for one plan version, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            plan_id: `plan:<uuid7>` plan the report covers.
            plan_version: Exact plan version the report covers.

        Returns:
            The stored report with its verified hash and update instant, or `None`.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored row cannot be decoded or disagrees with its
                key, hash or watermark column.
        """
        _require_journey_scope(scope)
        statement = _cache_statement(
            scope, READINESS_PROJECTION_KIND, report_key(plan_id, plan_version)
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return _stored_readiness(row, plan_id, plan_version)

    def store_readiness(
        self, scope: Scope, report: ReadinessReport, *, stored_at: datetime
    ) -> ReadinessReportWrite:
        """File one readiness report under its plan version, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            report: The folded report; its own fields supply the watermark and payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An identical report is returned
            unchanged, so a replay writes no second version and does not touch `updated_at`.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` if storage holds a newer watermark.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        _require_journey_scope(scope)
        state = report.model_dump(mode="json")
        content_hash = payload_content_hash(state)
        updated_at_text = _timestamp_text(stored_at)
        key = report_key(report.plan_id, report.plan_version)
        with write_transaction(self._engine) as connection:
            write = _store_cache(
                connection,
                scope,
                kind=READINESS_PROJECTION_KIND,
                key=key,
                watermark=report.watermark,
                state=state,
                content_hash=content_hash,
                updated_at_text=updated_at_text,
                verified_hash=lambda row: (
                    _stored_readiness(row, report.plan_id, report.plan_version).content_hash
                ),
            )
        return ReadinessReportWrite(
            stored=StoredReadinessReport(
                report=report,
                content_hash=content_hash,
                updated_at=_parse_timestamp(
                    write.updated_at_text, field="updated_at", record_id=None
                ),
            ),
            written=write.written,
        )

    def stored_next_action(
        self, scope: Scope, plan_id: PlanId, plan_version: RecordVersion
    ) -> StoredNextActionReport | None:
        """Read the next-action cache row filed for one plan version, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            plan_id: `plan:<uuid7>` plan the recommendation comes from.
            plan_version: Exact plan version the recommendation was selected in.

        Returns:
            The stored recommendation with its verified hash and update instant, or `None`.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored row cannot be decoded or disagrees with its
                key, hash or watermark column.
        """
        _require_journey_scope(scope)
        statement = _cache_statement(
            scope, NEXT_ACTION_PROJECTION_KIND, report_key(plan_id, plan_version)
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return _stored_next_action(row, plan_id, plan_version)

    def store_next_action(
        self, scope: Scope, report: NextActionReport, *, stored_at: datetime
    ) -> NextActionReportWrite:
        """File one next-action recommendation under its plan version, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            report: The folded recommendation; its own fields supply the watermark and payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An identical recommendation is
            returned unchanged, so a replay writes no second version.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` if storage holds a newer watermark.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        _require_journey_scope(scope)
        state = report.model_dump(mode="json")
        content_hash = payload_content_hash(state)
        updated_at_text = _timestamp_text(stored_at)
        key = report_key(report.plan_id, report.plan_version)
        with write_transaction(self._engine) as connection:
            write = _store_cache(
                connection,
                scope,
                kind=NEXT_ACTION_PROJECTION_KIND,
                key=key,
                watermark=report.watermark,
                state=state,
                content_hash=content_hash,
                updated_at_text=updated_at_text,
                verified_hash=lambda row: (
                    _stored_next_action(row, report.plan_id, report.plan_version).content_hash
                ),
            )
        return NextActionReportWrite(
            stored=StoredNextActionReport(
                report=report,
                content_hash=content_hash,
                updated_at=_parse_timestamp(
                    write.updated_at_text, field="updated_at", record_id=None
                ),
            ),
            written=write.written,
        )


class SqlitePathProgressStore:
    """`PathProgressStore` over the `projections`, `records` and `events` tables (I5.07).

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock, no identifier factory and no transaction
    outside the short read one its single method opens.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision `0006`.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine every statement runs on.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine

    def progress_records(
        self,
        scope: Scope,
        *,
        path_version: RecordVersion | None,
        plan_version: RecordVersion | None,
    ) -> ProgressRecords:
        """Read one path version, its approved plan and every recorded step fact at one watermark.

        The read order is the contract. The head is read first, so the transaction's snapshot is
        fixed by it and every row below was committed at or below the watermark the fold stamps. The
        path rows, the active plan pointer and the exact plan version then follow, and only then the
        recorded facts a step's state depends on, so a commit landing mid-read can never produce a
        fold whose watermark does not cover the facts it reports.

        The exposure and step-event rows are journal rows rather than records: an exposure is the
        one event IDD §5.2 row 7 lets a completion rest on, and a skip or reopen is the learner's
        own act rather than a record an operation commits. They are read here rather than through a
        second journal handle so the whole fold rests on one snapshot.

        Args:
            scope: Journey-scoped authorisation; its owner and journey filter every statement.
            path_version: Exact path version to fold, or `None` for the journey's current one.
            plan_version: Exact approved plan version to read, or `None` for the active one.

        Returns:
            The journal head and the fold inputs, ordered by identifier — or `event_seq` for the
            journal rows — so two folds of one record set fold the same values in the same order.

        Raises:
            ValueError: If the scope names no journey; progress belongs to one journey.
            NotFoundFailure: If the journey holds no such path version, no path at all, no active
                plan pointer or no such plan version. A foreign journey holds no row of this owner,
                so it answers the identical failure an absent document does (D-06).
            InvalidDocumentFailure: If a stored row no longer decodes as its contract, if a stored
                path row disagrees with its watermark column, or if the journal head is not a
                non-negative integer.
        """
        _require_journey_scope(scope)
        with read_transaction(self._engine) as connection:
            # The head is read first so the transaction's snapshot is fixed by it: every row read
            # below was committed at or below the watermark the fold will claim.
            head = connection.execute(_watermark_statement(scope)).one()
            path = _stored_path(connection, scope, path_version)
            plan = _progress_plan(connection, scope, plan_version)
            attempt_rows = connection.execute(_record_statement(scope, RecordType.ATTEMPT)).all()
            evaluation_rows = connection.execute(
                _record_statement(scope, RecordType.EVALUATION)
            ).all()
            evidence_rows = connection.execute(_record_statement(scope, RecordType.EVIDENCE)).all()
            session_rows = connection.execute(_record_statement(scope, RecordType.SESSION)).all()
            exposure_rows = (
                connection.execute(_progress_event_statement(scope, EXPOSURE_RECORDED_EVENT))
                .mappings()
                .all()
            )
            step_rows = (
                connection.execute(
                    _progress_event_statement(
                        scope,
                        PATH_STEP_SKIPPED_EVENT,
                        PATH_STEP_REOPENED_EVENT,
                    )
                )
                .mappings()
                .all()
            )
        watermark = _require_watermark(head[0])
        aggregates = _aggregates_by_attempt(evaluation_rows)
        evidence: list[AcceptedEvidence] = []
        for row in evidence_rows:
            record = _require_payload(_decode_record(row), Evidence)
            aggregate = None if record.attempt_id is None else aggregates.get(record.attempt_id)
            evidence.append(AcceptedEvidence(evidence=record, aggregate=aggregate))
        return ProgressRecords(
            watermark=watermark,
            path=path,
            plan=plan,
            attempts=tuple(
                sorted(
                    (_require_payload(_decode_record(row), Attempt) for row in attempt_rows),
                    key=lambda attempt: attempt.id,
                )
            ),
            evaluations=tuple(
                sorted(
                    (_require_payload(_decode_record(row), Evaluation) for row in evaluation_rows),
                    key=lambda evaluation: evaluation.id,
                )
            ),
            evidence=tuple(sorted(evidence, key=_evidence_id)),
            sessions=tuple(
                sorted(
                    (_require_payload(_decode_record(row), StudySession) for row in session_rows),
                    key=lambda session: session.id,
                )
            ),
            exposures=tuple(_progress_exposure(row) for row in exposure_rows),
            step_events=tuple(_progress_step_event(row) for row in step_rows),
        )

    def record_step_skip(self, scope: Scope, request: PathStepSkip) -> bool:
        """Append one step-skip event unless this `(path_version, step_key)` pair is a replay.

        The order inside the one write transaction is the contract, and it is one write followed by
        the read the caller performs:

        1. The replay guard reads the journal for a `path_step_skipped` row of this scope whose
           payload names the same `path_version` and `step_key`. It reads rather than assumes
           uniqueness — the journal has no constraint to lean on, because one step key may be
           skipped again under a later path version — and it runs inside the write transaction, so
           a concurrent duplicate cannot slip between the check and the append.
        2. Only when that read found nothing is one `path_step_skipped` event appended, carrying
           the step key, the path version and the recorded reason.

        The row is committed by the transaction the caller's fold then reads, so the refreshed
        `ProgressCheck` sees the event it just wrote instead of a snapshot taken before it. Nothing
        else is written: no step row, no evidence and no skill projection, because ADR-014 §7 makes
        a skip a recorded learner act rather than a state edit.

        Args:
            scope: Journey-scoped authorisation; a skip belongs to one journey.
            request: The prepared event, step key, path version, reason and commit instant.

        Returns:
            True when this call appended the event, False when one for the same path version and
            step key was already journaled, in which case nothing was written and the caller's
            refreshed fold is byte-identical to the previous one.

        Raises:
            ValueError: If the scope names no journey, or `request` is not a `PathStepSkip`.
            NotFoundFailure: If the scope names a journey this owner does not have. A foreign
                journey and an unknown one raise the identical failure, before anything is appended.
            InvalidDocumentFailure: If an existing row of this pair is not one coherent step event.
        """
        if type(request) is not PathStepSkip:
            raise ValueError("record_step_skip needs one PathStepSkip")
        _require_journey_scope(scope)
        with write_transaction(self._engine) as connection:
            if _step_skip_exists(connection, scope, request):
                return False
            append(
                connection,
                scope,
                _step_skip_event(request),
                occurred_at=request.occurred_at,
            )
            return True


def _active_plan_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads one journey's active plan pointer.

    Args:
        scope: Journey-scoped authorisation; a foreign journey reads no row at all.

    Returns:
        A one-row select of `active_plan_id` and `active_plan_version`, both nullable until an
        approved plan exists, and the journey's `job_snapshot_id`, nullable until a posting is
        pinned.
    """
    return select(
        JOURNEYS.c.active_plan_id,
        JOURNEYS.c.active_plan_version,
        JOURNEYS.c.job_snapshot_id,
    ).where(
        JOURNEYS.c.owner_id == scope.owner_id,
        JOURNEYS.c.journey_id == scope.journey_id,
    )


def _plan_statement(scope: Scope, plan_id: str, version: RecordVersion) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads one exact plan record inside the caller's scope.

    Args:
        scope: Journey-scoped authorisation.
        plan_id: `plan:<uuid7>` identifier the journey's active pointer names.
        version: Exact record version to read; readiness never falls back to "the latest".

    Returns:
        The store's record select restricted to that one version, so a foreign plan version and
        an absent one are the same empty result.
    """
    return _RECORD_SELECT.where(
        *_scope_filter(scope),
        RECORDS.c.record_id == plan_id,
        RECORDS.c.version == version,
    )


def _stored_path(
    connection: Connection, scope: Scope, version: RecordVersion | None
) -> SkillPathVersion:
    """Read one stored `skill_path` row and prove it is the path its key names.

    The path is a derived projection keyed by the versions it was derived from, so its page key is
    not an identifier a caller supplies: the row is selected by family and, when the caller pinned
    one, by the version the payload itself declares. A pinned version that is not stored answers the
    same not-found an absent path does, so a pin cannot be used as an existence oracle.

    Args:
        connection: Connection inside the caller's read transaction.
        scope: Journey-scoped authorisation; a foreign journey reads no row.
        version: Exact path version to read, or `None` for the journey's current one.

    Returns:
        The decoded path, after its content hash and declared version were verified.

    Raises:
        NotFoundFailure: If the scope holds no path row, or none at the pinned version.
        InvalidDocumentFailure: If the stored payload does not decode as a path, disagrees with its
            own content hash, or declares another version than the pinned one.
    """
    rows = connection.execute(_path_statement(scope)).mappings().all()
    if not rows:
        raise NotFoundFailure()
    paths = tuple(_stored_path_row(row) for row in rows)
    if version is None:
        # The current path is the highest stored version: a path change commits a new version and
        # leaves the earlier one readable rather than replacing it.
        return max(paths, key=lambda path: path.version)
    for path in paths:
        if path.version == version:
            return path
    raise NotFoundFailure()


def _path_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the statement that lists every stored path version of one scope.

    Args:
        scope: Journey-scoped authorisation.

    Returns:
        The projection rows of the `skill_path` family, ordered by page key so two reads of one
        state return the same rows in the same order. A path document is small, so listing the
        family and choosing the pinned version in the caller keeps the read to one statement.
    """
    return (
        select(
            PROJECTIONS.c.key,
            PROJECTIONS.c.watermark,
            PROJECTIONS.c.payload,
            PROJECTIONS.c.content_hash,
        )
        .where(
            PROJECTIONS.c.owner_id == scope.owner_id,
            PROJECTIONS.c.journey_id == scope.journey_id,
            PROJECTIONS.c.kind == SKILL_PATH_PROJECTION_KIND,
        )
        .order_by(PROJECTIONS.c.key)
    )


def _stored_path_row(row: RowMapping) -> SkillPathVersion:
    """Decode one stored path row and prove its content hash describes its payload.

    The document's own `content_hash` is the digest of its steps and `SkillPathVersion`'s validator
    re-derives it on decode, so a row whose steps were edited cannot pass. The row's own digest is
    the payload's canonical bytes, exactly as every other `projections` family stores it, and
    comparing the two is what proves the row was written through the path port.

    Args:
        row: Mapping row of the path list select.

    Returns:
        The decoded and verified path version.

    Raises:
        InvalidDocumentFailure: If the payload does not decode as a path, or its stored row hash no
            longer describes the stored payload. A row changed outside the path port is a document
            failure rather than a served path.
    """
    try:
        path = SkillPathVersion.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_PATH_MESSAGE, field="payload") from error
    if payload_content_hash(path.model_dump(mode="json")) != _require_text(
        row.content_hash, field="content_hash"
    ):
        raise InvalidDocumentFailure(PATH_HASH_MESSAGE, field="content_hash")
    _require_watermark(row.watermark)
    return path


def _progress_plan(
    connection: Connection, scope: Scope, version: RecordVersion | None
) -> PlanVersion:
    """Read the approved plan version a progress fold resolves its steps against.

    Args:
        connection: Connection inside the caller's read transaction.
        scope: Journey-scoped authorisation; a foreign journey reads no pointer.
        version: Exact plan version to read, or `None` for the journey's active one.

    Returns:
        The stored plan version, decoded and proved against the version its row carries.

    Raises:
        NotFoundFailure: If the journey is invisible, holds no active plan pointer or holds no
            record at the requested version. A foreign journey and an unknown one answer the same.
        InvalidDocumentFailure: If a pointer or stored row does not decode, or the payload declares
            another version than its row.
    """
    pointer = connection.execute(_active_plan_statement(scope)).mappings().one_or_none()
    if pointer is None:
        raise NotFoundFailure()
    plan_id_value = pointer.active_plan_id
    plan_version_value = pointer.active_plan_version
    if plan_id_value is None or plan_version_value is None:
        raise NotFoundFailure()
    plan_id = _require_text(plan_id_value, field="active_plan_id")
    active_version = _require_positive_int(
        plan_version_value, field="active_plan_version", record_id=None
    )
    selected_version = active_version if version is None else version
    plan_row = connection.execute(_plan_statement(scope, plan_id, selected_version)).one_or_none()
    if plan_row is None:
        raise NotFoundFailure()
    plan = _require_payload(_decode_record(plan_row), PlanVersion)
    if plan.version != selected_version:
        raise InvalidDocumentFailure(
            "the stored plan payload does not declare the version its row does",
            record_id=plan_id,
            field="version",
        )
    return plan


def _progress_event_statement(scope: Scope, *event_types: str) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads one scope's journal rows of the given event types.

    Args:
        scope: Journey-scoped authorisation; a foreign journey reads no row.
        *event_types: The `events.event_type` values the read wants, one or more.

    Returns:
        The journal columns a step fold reads, ordered by `event_seq` so the latest event for one
        step key is decided by the sequence rather than by row order.
    """
    return (
        select(
            EVENTS.c.event_seq,
            EVENTS.c.event_type,
            EVENTS.c.aggregate_type,
            EVENTS.c.aggregate_id,
            EVENTS.c.payload,
        )
        .where(
            EVENTS.c.owner_id == scope.owner_id,
            EVENTS.c.journey_id == scope.journey_id,
            EVENTS.c.event_type.in_(event_types),
        )
        .order_by(EVENTS.c.event_seq)
    )


def _progress_exposure(row: RowMapping) -> ExposurePayload:
    """Decode one recorded exposure event's payload.

    Args:
        row: Mapping row of the exposure event select.

    Returns:
        The exposure payload, after its aggregate type was proved to be the activity it names.

    Raises:
        InvalidDocumentFailure: If the payload does not decode as one exposure, or the row's
            aggregate is not the activity the payload reports.
    """
    try:
        payload = ExposurePayload.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_EXPOSURE_EVENT_MESSAGE, field="payload") from error
    if _require_text(row.aggregate_type, field="aggregate_type") != EXPOSURE_AGGREGATE_TYPE:
        raise InvalidDocumentFailure(INVALID_EXPOSURE_EVENT_MESSAGE, field="aggregate_type")
    if _require_text(row.aggregate_id, field="aggregate_id") != payload.activity_id:
        raise InvalidDocumentFailure(INVALID_EXPOSURE_EVENT_MESSAGE, field="aggregate_id")
    return payload


def _step_skip_exists(connection: Connection, scope: Scope, request: PathStepSkip) -> bool:
    """Report whether this `(path_version, step_key)` pair is already journaled.

    The check is a scoped read of the journal rather than a uniqueness assumption: the `events`
    table has no constraint on a payload member, and a step key may legitimately be skipped again
    under a later path version, so "one skip per path version and step" is a rule this read states
    and not one the schema enforces. It runs inside the caller's write transaction, so the same
    `BEGIN IMMEDIATE` lock that rejects a concurrent append is held while it decides.

    Args:
        connection: Connection inside the caller's write transaction.
        scope: Journey-scoped authorisation; a foreign journey reads no row at all.
        request: The prepared skip, whose step key and path version are the pair compared.

    Returns:
        True when this scope already holds a `path_step_skipped` event for the pair, so the caller
        must append nothing.

    Raises:
        InvalidDocumentFailure: If a matching row's payload is not the mapping an event carries, or
            its recorded path version is not a positive integer. A row changed outside the journal
            is a document failure rather than a replay.
    """
    rows = (
        connection.execute(
            _progress_event_statement(scope, PATH_STEP_SKIPPED_EVENT).where(
                EVENTS.c.aggregate_id == request.step_key
            )
        )
        .mappings()
        .all()
    )
    for row in rows:
        payload = _step_event_payload(row.payload)
        if payload.get("step_key") != request.step_key:
            continue
        recorded = payload.get("path_version")
        if recorded is not None and not isinstance(recorded, int):
            raise InvalidDocumentFailure(INVALID_STEP_EVENT_MESSAGE, field="path_version")
        if recorded == request.path_version:
            return True
    return False


def _step_skip_event(request: PathStepSkip) -> NewEvent:
    """Build the journal event one recorded skip is written as.

    Args:
        request: The prepared skip, whose step key, path version and reason the event carries.

    Returns:
        The journal event, filed under the documented `path_step_skipped` milestone with the step
        key as its aggregate identifier and no aggregate version, because a skip is a learner act
        rather than a versioned change of a record.
    """
    milestone = cast("JourneyMilestone", _PathStepSkipped.PATH_STEP_SKIPPED)
    return NewEvent(
        event_id=request.event_id,
        event_type=milestone,
        aggregate_type=PATH_STEP_AGGREGATE_TYPE,
        aggregate_id=request.step_key,
        payload={
            "step_key": request.step_key,
            "path_version": request.path_version,
            "reason": request.reason,
        },
        aggregate_version=None,
    )


def _progress_step_event(row: RowMapping) -> StepEvent:
    """Decode one committed skip or reopen event into the fold's own event value.

    Args:
        row: Mapping row of the step-event select.

    Returns:
        The step event, with the sequence SQLite assigned and the reason the learner stated when
        the row carries one.

    Raises:
        InvalidDocumentFailure: If the row's event type is not one of the two learner acts, if the
            payload names no `step_key`, or if the reason is not text.
    """
    event_type = _require_text(row.event_type, field="event_type")
    if event_type == PATH_STEP_SKIPPED_EVENT:
        kind = StepEventKind.SKIPPED
    elif event_type == PATH_STEP_REOPENED_EVENT:
        kind = StepEventKind.REOPENED
    else:
        raise InvalidDocumentFailure(INVALID_STEP_EVENT_MESSAGE, field="event_type")
    payload = _step_event_payload(row.payload)
    raw_step_key = payload.get("step_key")
    if not isinstance(raw_step_key, str) or not raw_step_key.strip():
        raise InvalidDocumentFailure(INVALID_STEP_EVENT_MESSAGE, field="step_key")
    raw_reason = payload.get("reason")
    if raw_reason is not None and not isinstance(raw_reason, str):
        raise InvalidDocumentFailure(INVALID_STEP_EVENT_MESSAGE, field="reason")
    raw_path_version = payload.get("path_version")
    if raw_path_version is not None and not isinstance(raw_path_version, int):
        raise InvalidDocumentFailure(INVALID_STEP_EVENT_MESSAGE, field="path_version")
    return StepEvent(
        step_key=raw_step_key,
        kind=kind,
        sequence=_require_positive_int(row.event_seq, field="event_seq", record_id=None),
        reason=raw_reason if isinstance(raw_reason, str) and raw_reason.strip() else None,
        path_version=raw_path_version,
    )


def _step_event_payload(value: object) -> dict[str, object]:
    """Narrow one decoded event payload to the string-keyed mapping a step event carries.

    Args:
        value: Raw `events.payload` value, already decoded by the driver's JSON type.

    Returns:
        The payload as a plain dictionary whose keys are proven to be text, so a lookup cannot be
        answered by a key the stored JSON could not have carried.

    Raises:
        InvalidDocumentFailure: If the value is not a mapping, or any key is not text. Canonical
            JSON always has text keys, so a row that fails this was written outside the journal.
    """
    if not isinstance(value, dict):
        raise InvalidDocumentFailure(INVALID_STEP_EVENT_MESSAGE, field="payload")
    narrowed: dict[str, object] = {}
    for key, item in cast("dict[object, object]", value).items():
        if not isinstance(key, str):
            raise InvalidDocumentFailure(INVALID_STEP_EVENT_MESSAGE, field="payload")
        narrowed[key] = item
    return narrowed


def _skill_projection_statement(scope: Scope) -> Select[*tuple[Any, ...]]:
    """Build the statement that lists every stored skill projection of one scope.

    Args:
        scope: Journey-scoped authorisation.

    Returns:
        The projection rows of the `skill_state` family, ordered by key so two reads of one state
        return the same rows in the same order.
    """
    return (
        select(
            PROJECTIONS.c.key,
            PROJECTIONS.c.watermark,
            PROJECTIONS.c.payload,
            PROJECTIONS.c.content_hash,
        )
        .where(
            PROJECTIONS.c.owner_id == scope.owner_id,
            PROJECTIONS.c.journey_id == scope.journey_id,
            PROJECTIONS.c.kind == SKILL_STATE_PROJECTION_KIND,
        )
        .order_by(PROJECTIONS.c.key)
    )


def _readiness_skill_projection(row: RowMapping) -> SkillStateProjection:
    """Decode one stored skill projection and prove it is the projection its key names.

    Args:
        row: Mapping row of the skill-projection list select.

    Returns:
        The decoded projection, after its key, hash and watermark column were verified.

    Raises:
        InvalidDocumentFailure: If the payload does not decode, its hash no longer describes it,
            its watermark column disagrees with the payload, or its key names another skill or
            scope. Each case means the derived row was changed outside the projection port.
    """
    key = _require_text(row.key, field="key")
    try:
        projection = SkillStateProjection.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_PROJECTION_MESSAGE, field="payload") from error
    if projection.content_hash != _require_text(row.content_hash, field="content_hash"):
        raise InvalidDocumentFailure(PROJECTION_HASH_MESSAGE, field="content_hash")
    if projection.watermark != _require_watermark(row.watermark):
        raise InvalidDocumentFailure(PROJECTION_WATERMARK_MESSAGE, field="watermark")
    if key != _projection_key(projection.skill_id, projection.scope):
        raise InvalidDocumentFailure(INVALID_PROJECTION_MESSAGE, field="key")
    return projection


def _cache_key_filter(scope: Scope, kind: str, key: str) -> tuple[ColumnElement[bool], ...]:
    """Build the predicates addressing one derived cache row of one scope.

    Args:
        scope: Journey-scoped authorisation; both columns are part of the primary key.
        kind: Cache family, `readiness` or `next_action`.
        key: Page key `report_key` built for the plan version.

    Returns:
        The owner, journey, kind and key predicates, in key order.
    """
    return (
        PROJECTIONS.c.owner_id == scope.owner_id,
        PROJECTIONS.c.journey_id == scope.journey_id,
        PROJECTIONS.c.kind == kind,
        PROJECTIONS.c.key == key,
    )


def _cache_statement(scope: Scope, kind: str, key: str) -> Select[*tuple[Any, ...]]:
    """Build the statement that reads one derived cache row.

    Args:
        scope: Journey-scoped authorisation.
        kind: Cache family, `readiness` or `next_action`.
        key: Page key `report_key` built for the plan version.

    Returns:
        The projected columns restricted to that one row, so a foreign journey reads none.
    """
    return _PROJECTION_SELECT.where(*_cache_key_filter(scope, kind, key))


def _stored_readiness(
    row: RowMapping, plan_id: PlanId, plan_version: RecordVersion
) -> StoredReadinessReport:
    """Decode one stored readiness row and prove it is the report its key names.

    Args:
        row: Mapping row of the cache select.
        plan_id: Plan the key names.
        plan_version: Plan version the key names.

    Returns:
        The decoded report, its verified hash and its update instant.

    Raises:
        InvalidDocumentFailure: If the payload does not decode as a readiness report, names another
            plan version, disagrees with its stored hash or watermark column.
    """
    try:
        report = ReadinessReport.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_READINESS_MESSAGE, field="payload") from error
    if report.plan_id != plan_id or report.plan_version != plan_version:
        raise InvalidDocumentFailure(INVALID_READINESS_MESSAGE, field="payload")
    stored_hash = _require_text(row.content_hash, field="content_hash")
    if payload_content_hash(report.model_dump(mode="json")) != stored_hash:
        raise InvalidDocumentFailure(REPORT_HASH_MESSAGE, field="content_hash")
    watermark = _require_watermark(row.watermark)
    if report.watermark != watermark:
        raise InvalidDocumentFailure(REPORT_WATERMARK_MESSAGE, field="watermark")
    return StoredReadinessReport(
        report=report,
        content_hash=stored_hash,
        updated_at=_parse_timestamp(row.updated_at, field="updated_at", record_id=None),
    )


def _stored_next_action(
    row: RowMapping, plan_id: PlanId, plan_version: RecordVersion
) -> StoredNextActionReport:
    """Decode one stored next-action row and prove it is the recommendation its key names.

    Args:
        row: Mapping row of the cache select.
        plan_id: Plan the key names.
        plan_version: Plan version the key names.

    Returns:
        The decoded recommendation, its verified hash and its update instant.

    Raises:
        InvalidDocumentFailure: If the payload does not decode, names another plan version, or
            disagrees with its stored hash or watermark column.
    """
    try:
        report = NextActionReport.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_NEXT_ACTION_MESSAGE, field="payload") from error
    if report.plan_id != plan_id or report.plan_version != plan_version:
        raise InvalidDocumentFailure(INVALID_NEXT_ACTION_MESSAGE, field="payload")
    stored_hash = _require_text(row.content_hash, field="content_hash")
    if payload_content_hash(report.model_dump(mode="json")) != stored_hash:
        raise InvalidDocumentFailure(REPORT_HASH_MESSAGE, field="content_hash")
    watermark = _require_watermark(row.watermark)
    if report.watermark != watermark:
        raise InvalidDocumentFailure(REPORT_WATERMARK_MESSAGE, field="watermark")
    return StoredNextActionReport(
        report=report,
        content_hash=stored_hash,
        updated_at=_parse_timestamp(row.updated_at, field="updated_at", record_id=None),
    )


class _CacheWrite(NamedTuple):
    """Outcome of one derived cache write.

    Attributes:
        written: True when the call inserted or replaced the row; False when it already matched.
        updated_at_text: ISO-8601 UTC text of the row now stored. On an unchanged replay this is
            the existing row's instant rather than the caller's unused new instant.
    """

    written: bool
    updated_at_text: str


def _store_cache(
    connection: Connection,
    scope: Scope,
    *,
    kind: str,
    key: str,
    watermark: EventWatermark,
    state: dict[str, object],
    content_hash: str,
    updated_at_text: str,
    verified_hash: Callable[[RowMapping], str],
) -> _CacheWrite:
    """File one derived cache report idempotently and report the row now stored.

    Args:
        connection: Open write transaction of the caller.
        scope: Journey-scoped authorisation the row's columns are written from.
        kind: Cache family, `readiness` or `next_action`.
        key: Page key `report_key` built for the plan version.
        watermark: Journal head the report was built through.
        state: Canonical JSON-shaped report payload.
        content_hash: SHA-256 of `state`'s canonical bytes.
        updated_at_text: ISO-8601 UTC text of the commit instant.
        verified_hash: Callback that decodes the stored row and returns its verified hash.

    Returns:
        Whether a row was inserted or replaced, and the update instant of the row now stored. A
        replay of an identical report returns the existing instant, writes nothing and does not
        touch `updated_at`.

    Raises:
        NotFoundFailure: If the scope names a journey this owner does not have.
        ConflictFailure: `STALE_VERSION` if the stored row covers a newer journal head.
        InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
    """
    if not _journey_in_scope(connection, scope):
        # The journey exists for another owner, or not at all; both are the same not-found
        # a scoped read raises (D-06).
        raise NotFoundFailure()
    row = connection.execute(_cache_statement(scope, kind, key)).mappings().one_or_none()
    if row is not None:
        stored_hash = verified_hash(row)
        if stored_hash == content_hash:
            # Identical derived state: no second version and no `updated_at` change. The existing
            # row's own instant is returned so a replay reports the row it actually matched.
            return _CacheWrite(
                written=False,
                updated_at_text=_require_text(row.updated_at, field="updated_at"),
            )
        _require_watermark_not_older(watermark, _require_watermark(row.watermark))
        connection.execute(
            update(PROJECTIONS)
            .where(*_cache_key_filter(scope, kind, key))
            .values(
                watermark=watermark,
                payload=state,
                content_hash=content_hash,
                updated_at=updated_at_text,
            )
        )
        return _CacheWrite(written=True, updated_at_text=updated_at_text)
    connection.execute(
        insert(PROJECTIONS).values(
            owner_id=scope.owner_id,
            journey_id=scope.journey_id,
            kind=kind,
            key=key,
            watermark=watermark,
            payload=state,
            content_hash=content_hash,
            updated_at=updated_at_text,
        )
    )
    return _CacheWrite(written=True, updated_at_text=updated_at_text)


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
