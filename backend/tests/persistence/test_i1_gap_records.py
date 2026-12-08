"""I1.42: a completed gap run mints the reviewable record its findings are reviewed through.

The card puts one claim in front of this path: a gap analysis the application composes also mints
one `GapAnalysis` (contract version 2) per finding, inside the same short transaction that stores
the run and its accepted analysis, and it publishes each record's identifier and version on the
finding document so the review read and the review route can address it. These tests prove that
boundary against a real migrated SQLite file and the committed fixtures, so the evidence is the rows
rather than the service's return value:

* one successful gap start writes the run's checkpoints and one `GAP` record version per composed
  finding — scoped to the caller's owner and journey, `pending_review`, at the identifier the result
  document publishes — and a later read of that result mints nothing and writes nothing;
* a record identifier that already holds a different payload is the store's typed `ConflictFailure`,
  and the whole commit rolls back: no analysis checkpoint, no result and no record besides the one
  that was already stored, which is what one transaction means;
* a repeat under the same idempotency key returns the stored document with the same identifiers and
  writes no second record version;
* every read is filtered on the caller's owner and journey, so a record minted for one actor is
  invisible to another and the denial is the identical not-found an unknown identifier raises.

Everything here is synthetic: the job and CV text is the frozen `backend-01` scenario, the catalog
is the committed reviewed seed and the model gateway is the committed scripted manifest. No test
opens a socket, calls a provider or reads the wall clock, and the suite's autouse network guard
stays in force.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.sqlite.analysis_runs import (
    AnalysisRunCheckpoint,
    AnalysisRunStage,
    SqliteAnalysisRuns,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.analysis import (
    AnalyseGapsResult,
    AnalyseSnapshotPayload,
    AnalysisService,
    build_analysis_service,
    fixture_gateway,
)
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.enums import ErrorCode, OperationStatus, RelationType
from roleward.engine.contracts.gap_analysis import (
    GAP_ANALYSIS_SCHEMA_VERSION,
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
)
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.store import (
    NOT_FOUND_MESSAGE,
    CapturedSourceRecord,
    ConflictFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.errors import ErrorDetailValue
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.operation_registry import ANALYSE_GAPS

#: Two synthetic principals; neither may see the other's rows.
OWNER_A: Final[str] = "owner-gap-records-a"
OWNER_B: Final[str] = "owner-gap-records-b"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_A: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000011"
JOURNEY_B: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000012"

#: The snapshot identifier the committed `analyse-job` response quotes; both texts are stored.
JOB_SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000101"

#: An identifier no gap record uses, so a read can prove the unknown case.
UNKNOWN_GAP_ID: Final[str] = "gap:0190f3a0-0000-7000-8000-0000000000ff"

#: The stored analysis a colliding mint writes into, and its own pinned requirement and claim.
STORED_GAP_ID: Final[str] = "gap:0190f3a0-0000-7000-8000-0000000000a1"
STORED_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-0000-7000-8000-0000000000a2"
STORED_CLAIM_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-0000000000a3"

#: Replay key the gap start is committed under; inside the documented URL-safe set.
GAP_KEY: Final[str] = "synthetic-gap-records-1"

#: The frozen scenario this module reads its synthetic texts from.
SCENARIO: Final[str] = "backend-01"

#: The one instant these fixtures record, so a rerun cannot change a stored byte.
START: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


class _SequenceIds:
    """Callable identifier sources that mint deterministic, ordered identifiers.

    Attributes:
        calls: How many identifiers the source has handed out.
        _collide_on: Identifier the first `gap` mint must return, or `None`.
    """

    def __init__(self, *, collide_on: str | None = None) -> None:
        """Store the identifier the first `gap` mint must reuse, when one is asked for.

        Args:
            collide_on: `gap:<uuid7>` identifier the first gap mint returns instead of a fresh one,
                or `None` to mint a fresh identifier every time.
        """
        self._collide_on = collide_on
        self.calls = 0

    def run_id(self) -> str:
        """Return one facade run identifier.

        Returns:
            A `run:<uuid7>` value the contract grammar accepts.
        """
        self.calls += 1
        return f"run:0190f3a0-0000-7000-8000-{self.calls:012d}"

    def record_id(self, prefix: str) -> str:
        """Return one record identifier, honouring the configured collision.

        Args:
            prefix: Type prefix the contract grammar requires, for example `requirement`.

        Returns:
            One `<prefix>:<uuid7>` value the contract alias accepts; the first `gap` call returns
            the configured colliding identifier, which is what makes the commit's refusal provable.
        """
        if prefix == "gap" and self._collide_on is not None:
            colliding = self._collide_on
            self._collide_on = None
            return colliding
        self.calls += 1
        return f"{prefix}:0190f3a0-0000-7000-8000-{self.calls:012d}"


def _scope(owner_id: str, journey_id: str) -> Scope:
    """Build one authorisation scope.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the operation is bound to.

    Returns:
        The immutable scope, always stating the journey explicitly.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(OWNERS.insert().values(owner_id=owner_id, created_at=START.isoformat()))


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one journey row so a journey-bound scope names a real journey of that owner.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            JOURNEYS.insert().values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic gap records sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=START.isoformat(),
                version=1,
            )
        )


def _scenario_text(kind: str) -> str:
    """Return one frozen synthetic text of the committed scenario.

    Args:
        kind: `job_text` or `candidate_text`.

    Returns:
        The scenario text at its frozen version.

    Raises:
        AssertionError: If the scenario does not carry that text.
    """
    scenario = load_scenario(SCENARIO)
    text = scenario.job_text if kind == "job_text" else scenario.candidate_text
    assert text is not None, f"{SCENARIO} must carry a {kind} fixture"
    return text


def _store_source(engine: Engine, scope: Scope, *, source_id: str, kind: str, title: str) -> None:
    """Store one captured synthetic text in one scope.

    Args:
        engine: This test's engine.
        scope: Owner and journey the snapshot belongs to.
        source_id: Snapshot identifier.
        kind: Snapshot kind, `job_text` or `candidate_text`.
        title: Human-readable title.
    """
    normalised = NormalisedText(_scenario_text(kind))
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind=kind,
            title=title,
            locator="private://synthetic-gap-records-fixture",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=START,
            applicability="synthetic fixture analysis",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )
    SqliteRecordStore(engine).put(scope, source_id, record, created_at=START, expected_version=None)


@pytest.fixture()
def catalog(engine: Engine) -> SqliteKnowledgeCatalog:
    """Seed the committed reviewed catalog and return the adapter over it.

    Args:
        engine: Migrated engine this test owns.

    Returns:
        The catalog adapter, with the committed version stored once.
    """
    seeded = SqliteKnowledgeCatalog(engine, clock=lambda: START)
    seeded.seed_committed_catalog()
    return seeded


@pytest.fixture()
def seeded(engine: Engine) -> None:
    """Seed both synthetic owners and their journeys, with both frozen texts for the first.

    Args:
        engine: Migrated engine this test owns.
    """
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    job_scope = _scope(OWNER_A, JOURNEY_A)
    _store_source(
        engine,
        job_scope,
        source_id=JOB_SOURCE_ID,
        kind="job_text",
        title="Synthetic backend advert",
    )
    _store_source(
        engine, job_scope, source_id=CV_SOURCE_ID, kind="candidate_text", title="Synthetic CV"
    )


def _service(
    engine: Engine, catalog: SqliteKnowledgeCatalog, *, ids: _SequenceIds
) -> AnalysisService:
    """Compose the analysis service the way the application does.

    Args:
        engine: This test's engine.
        catalog: Reviewed catalog the analysts map against.
        ids: Identifier source the facade run identifiers and the minted records come from.

    Returns:
        The service over this engine, the committed scripted gateway and a fixed clock.
    """
    return build_analysis_service(
        store=SqliteRecordStore(engine),
        runs=SqliteAnalysisRuns(engine),
        catalog=catalog,
        new_run_id=ids.run_id,
        clock=lambda: START,
        gateway=fixture_gateway(catalog),
        record_ids=ids.record_id,
    )


def _job_payload() -> AnalyseSnapshotPayload:
    """Build the job-analysis start payload over the stored posting.

    Returns:
        The payload the registered operation validates.
    """
    return AnalyseSnapshotPayload(
        idempotency_key="synthetic-gap-records-job-1", source_id=JOB_SOURCE_ID
    )


def _candidate_payload() -> AnalyseSnapshotPayload:
    """Build the candidate-analysis start payload over the stored CV.

    Returns:
        The payload the registered operation validates.
    """
    return AnalyseSnapshotPayload(
        idempotency_key="synthetic-gap-records-cv-1", source_id=CV_SOURCE_ID
    )


def _completed_pair(service: AnalysisService, scope: Scope) -> tuple[str, str]:
    """Start one job and one candidate analysis over the stored frozen texts.

    Args:
        service: Analysis service to drive.
        scope: Owner and journey the two runs belong to.

    Returns:
        The two committed run identifiers, job first.
    """
    job = service.analyse_job(scope, _job_payload())
    candidate = service.analyse_candidate(scope, _candidate_payload())
    return job.document.analysis_run_id, candidate.document.analysis_run_id


def _start_gaps(service: AnalysisService, scope: Scope) -> tuple[str, AnalyseGapsResult]:
    """Start one gap run over the pair the two completed runs pinned.

    Args:
        service: Analysis service to drive.
        scope: Owner and journey the run belongs to.

    Returns:
        The gap run identifier and the composed result document the run published.
    """
    job_run, candidate_run = _completed_pair(service, scope)
    served = service.start_gaps(
        scope,
        idempotency_key=GAP_KEY,
        job_run_id=job_run,
        candidate_run_id=candidate_run,
    )
    return served.document.analysis_run_id, served.document


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table.

    Args:
        engine: This test's engine.
        table: Table to count.

    Returns:
        The number of stored rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _record_versions(engine: Engine, record_id: str) -> tuple[int, ...]:
    """Return the stored versions of one record identifier, ascending.

    Args:
        engine: This test's engine.
        record_id: Record whose history is wanted.

    Returns:
        The stored versions; a single `(1,)` is a record written once.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(RECORDS.c.version)
                .where(RECORDS.c.record_id == record_id)
                .order_by(RECORDS.c.version)
            )
            .scalars()
            .all()
        )
    return tuple(int(row) for row in rows)


def _checkpoints(engine: Engine, scope: Scope, run_id: str) -> tuple[AnalysisRunCheckpoint, ...]:
    """Return the checkpoints one run holds, oldest first.

    Args:
        engine: This test's engine.
        scope: Owner and journey the run belongs to.
        run_id: Run to read.

    Returns:
        The stored checkpoints.
    """
    return SqliteAnalysisRuns(engine).stored_run(scope, run_id).checkpoints


def _run_status(engine: Engine, run_id: str) -> tuple[str, str | None]:
    """Return one run row's status and closed error code.

    Args:
        engine: This test's engine.
        run_id: Run to read.

    Returns:
        The stored status and error code.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            select(OPERATION_RUNS.c.status, OPERATION_RUNS.c.error_code).where(
                OPERATION_RUNS.c.run_id == run_id
            )
        ).one()
    return (str(row[0]), None if row[1] is None else str(row[1]))


def _gap_runs(engine: Engine) -> list[str]:
    """Return every run identifier one gap analysis recorded.

    Args:
        engine: This test's engine.

    Returns:
        The gap runs' identifiers in start order, empty when nothing was composed.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(OPERATION_RUNS.c.run_id)
            .where(OPERATION_RUNS.c.operation == ANALYSE_GAPS)
            .order_by(OPERATION_RUNS.c.started_at)
        ).all()
    return [str(row[0]) for row in rows]


def _stored_gap_records(engine: Engine, scope: Scope) -> tuple[StoredRecord[GapAnalysis], ...]:
    """List the version-2 gap analyses one scope holds, through the scoped store.

    Args:
        engine: This test's engine.
        scope: Owner and journey to list in.

    Returns:
        The current gap records, in the store's order.

    Raises:
        AssertionError: If a stored gap record is not the version-2 analysis this suite writes,
            which would mean the record type and the document disagree.
    """
    stored: list[StoredRecord[GapAnalysis]] = []
    for record in SqliteRecordStore(engine).list(scope, RecordType.GAP):
        payload = record.payload
        assert isinstance(payload, GapAnalysis)
        stored.append(
            StoredRecord(
                record_id=record.record_id,
                record_type=record.record_type,
                version=record.version,
                schema_version=record.schema_version,
                owner_id=record.owner_id,
                journey_id=record.journey_id,
                content_hash=record.content_hash,
                created_at=record.created_at,
                payload=payload,
            )
        )
    return tuple(stored)


def _failure_shape(
    failure: NotFoundFailure,
) -> tuple[str, str, dict[str, ErrorDetailValue], bool]:
    """Reduce one failure to the values an observer could compare.

    Args:
        failure: Failure to reduce.

    Returns:
        Code, message, details and retryability of the failure.
    """
    return (str(failure.code), str(failure), dict(failure.details), failure.retryable)


def _stored_analysis(record_id: str) -> GapAnalysis:
    """Build one contract-valid analysis a previous run could have stored.

    Args:
        record_id: Identifier the record is written under.

    Returns:
        A self-reported analysis over its own pinned requirement and claim, deliberately unlike
        anything the fixture composition produces.
    """
    return GapAnalysis(
        id=record_id,
        requirement=RequirementVersionRef(id=STORED_REQUIREMENT_ID, version=1),
        skill_id="skill:csharp",
        classification=GapClassification.SUPPORTED,
        basis=GapBasis.SELF_REPORTED,
        rationale="The learner asserted this experience in their own words.",
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=STORED_REQUIREMENT_ID,
            to_id="skill:csharp",
        ),
        claim_refs=(ClaimVersionRef(id=STORED_CLAIM_ID, version=1),),
        review_status=KnowledgeStatus.ACCEPTED,
    )


def test_one_gap_start_writes_the_run_its_analysis_and_one_record_per_finding(
    engine: Engine, catalog: SqliteKnowledgeCatalog, seeded: None
) -> None:
    """The run's checkpoints and one scoped, pending analysis per finding arrive together."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    service = _service(engine, catalog, ids=_SequenceIds())

    run_id, document = _start_gaps(service, scope)

    # The run completed with its accepted analysis and its rendered result, in that order.
    assert _run_status(engine, run_id) == (OperationStatus.COMPLETE.value, None)
    assert [checkpoint.stage for checkpoint in _checkpoints(engine, scope, run_id)] == [
        AnalysisRunStage.INPUTS_PINNED,
        AnalysisRunStage.ANALYSIS_COMMITTED,
        AnalysisRunStage.RESULT_READY,
    ]

    findings = document.findings
    assert len(findings) == 4
    published = [(finding.gap_id, finding.gap_version) for finding in findings]
    # One finding, one record: every finding names its own identifier, all at their first version.
    assert len({gap_id for gap_id, _version in published}) == len(published)
    assert [version for _gap_id, version in published] == [1, 1, 1, 1]

    stored = _stored_gap_records(engine, scope)
    assert sorted(record.record_id for record in stored) == sorted(
        gap_id for gap_id, _version in published
    )
    for record in stored:
        # The contract's own record type and schema version, in the caller's owner and journey.
        assert record.record_type is RecordType.GAP
        assert record.schema_version == GAP_ANALYSIS_SCHEMA_VERSION
        assert (record.owner_id, record.journey_id) == (OWNER_A, JOURNEY_A)
        assert record.version == 1
        assert record.content_hash
        payload = record.payload
        assert payload.review_status is KnowledgeStatus.PENDING_REVIEW
        assert payload.objective_ids == ()
        finding = next(item for item in findings if item.gap_id == record.record_id)
        assert (payload.requirement.id, payload.requirement.version) == (
            finding.requirement.id,
            finding.requirement.version,
        )
        assert (payload.skill_id, payload.classification) == (
            finding.skill_id,
            finding.classification,
        )
        assert (payload.basis, payload.transfer_scope) == (
            finding.basis,
            finding.transfer_scope,
        )
        assert payload.mapping == finding.mapping
        assert [(ref.id, ref.version) for ref in payload.claim_refs] == [
            (ref.id, ref.version) for ref in finding.claim_refs
        ]
        assert payload.source_refs == finding.source_refs
        # The analysis kept its residual uncertainty in the record's one rationale field, so a
        # review reads exactly the reasoning the composed finding stated.
        assert finding.rationale in payload.rationale
        assert finding.uncertainty in payload.rationale

    # A read mints nothing: the stored document and its status are served as they were committed.
    before = _row_count(engine, RECORDS)
    assert service.gap_result(scope, run_id) == document
    assert service.run_status(scope, run_id).result_available is True
    assert _row_count(engine, RECORDS) == before


def test_a_record_that_collides_with_stored_state_rolls_back_the_run_and_its_analysis(
    engine: Engine, catalog: SqliteKnowledgeCatalog, seeded: None
) -> None:
    """A conflicting record identifier leaves the run pinned, unanalysed and unchanged."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    # The first gap mint reuses an identifier that already holds a different analysis, which is the
    # one way a derived record can collide with stored state: the commit must refuse it.
    SqliteRecordStore(engine).put(
        scope,
        STORED_GAP_ID,
        _stored_analysis(STORED_GAP_ID),
        created_at=START,
        expected_version=None,
    )
    service = _service(engine, catalog, ids=_SequenceIds(collide_on=STORED_GAP_ID))
    job_run, candidate_run = _completed_pair(service, scope)
    before = _row_count(engine, RECORDS)

    with pytest.raises(ConflictFailure):
        service.start_gaps(
            scope,
            idempotency_key=GAP_KEY,
            job_run_id=job_run,
            candidate_run_id=candidate_run,
        )

    # Nothing of the refused commit survives: no analysis checkpoint, no result and no record.
    gap_runs = _gap_runs(engine)
    assert len(gap_runs) == 1
    assert [checkpoint.stage for checkpoint in _checkpoints(engine, scope, gap_runs[0])] == [
        AnalysisRunStage.INPUTS_PINNED
    ]
    assert _run_status(engine, gap_runs[0])[0] == OperationStatus.FAILED.value
    assert _row_count(engine, RECORDS) == before
    assert _record_versions(engine, STORED_GAP_ID) == (1,)
    assert SqliteRecordStore(engine).read(scope, STORED_GAP_ID).payload == _stored_analysis(
        STORED_GAP_ID
    )


def test_a_replayed_gap_start_publishes_the_stored_identifiers(
    engine: Engine, catalog: SqliteKnowledgeCatalog, seeded: None
) -> None:
    """One key replays the stored document with the same identifiers and mints no second record."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    service = _service(engine, catalog, ids=_SequenceIds())
    job_run, candidate_run = _completed_pair(service, scope)

    first = service.start_gaps(
        scope, idempotency_key=GAP_KEY, job_run_id=job_run, candidate_run_id=candidate_run
    )
    before = _row_count(engine, RECORDS)
    replayed = service.start_gaps(
        scope, idempotency_key=GAP_KEY, job_run_id=job_run, candidate_run_id=candidate_run
    )

    assert replayed.document == first.document
    assert [finding.gap_id for finding in replayed.document.findings] == [
        finding.gap_id for finding in first.document.findings
    ]
    assert _row_count(engine, RECORDS) == before
    for finding in replayed.document.findings:
        assert _record_versions(engine, finding.gap_id) == (1,)


def test_a_minted_gap_record_is_invisible_to_another_actor(
    engine: Engine, catalog: SqliteKnowledgeCatalog, seeded: None
) -> None:
    """The record is scoped to the caller: another owner lists nothing and cannot read it."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    service = _service(engine, catalog, ids=_SequenceIds())
    _run_id, document = _start_gaps(service, scope)
    minted = document.findings[0].gap_id

    store = SqliteRecordStore(engine)
    assert store.list(_scope(OWNER_B, JOURNEY_B), RecordType.GAP) == ()
    assert store.list(_scope(OWNER_A, JOURNEY_B), RecordType.GAP) == ()
    assert [record.record_id for record in store.list(scope, RecordType.GAP)] == [
        finding.gap_id for finding in document.findings
    ]

    with pytest.raises(NotFoundFailure) as foreign:
        store.read(_scope(OWNER_B, JOURNEY_B), minted)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(scope, UNKNOWN_GAP_ID)

    assert _failure_shape(foreign.value) == _failure_shape(unknown.value)
    assert _failure_shape(foreign.value) == (
        str(ErrorCode.NOT_FOUND),
        NOT_FOUND_MESSAGE,
        {},
        False,
    )
