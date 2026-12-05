"""I1.39: the analysis commit writes its run, its analysis and its derived records atomically.

The card puts one claim in front of this path: the private `Requirement` and `CompetencyClaim` rows
an analysis mints are written by the analysis committer, in the same short transaction that stores
the run row and the analysis checkpoint. These tests prove that boundary against a real migrated
SQLite file, so the evidence is the rows rather than the service's return value:

* one successful commit writes the run row, the `analysis_committed` checkpoint and every derived
  record, and the record row carries the caller's scope columns, the contract's own schema version
  and the attempt's finish instant;
* a derived record whose identifier already holds a different payload is the store's typed
  `ConflictFailure`, and the whole commit rolls back: the run stays `needs_input`, no analysis
  checkpoint exists and no record version was written, which is what one transaction means;
* a repeated identical commit reuses the stored version instead of writing a second one;
* every read and write filters on the caller's owner and journey, so a record minted for one actor
  is invisible to another and the denial is the identical not-found an unknown identifier raises.

Everything here is synthetic: the analysis is the committed `backend-01` scripted response, the
records are built by hand with contract-valid fields, and no test opens a socket, calls a provider
or reads the wall clock. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.sqlite.analysis_runs import (
    ANALYSIS_KEY,
    AnalysisRunCheckpoint,
    AnalysisRunPin,
    AnalysisRunStage,
    SqliteAnalysisRuns,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OPERATION_RUNS, OWNERS, RECORDS
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceSpan
from roleward.engine.ports.store import (
    NOT_FOUND_MESSAGE,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
)
from roleward.engine.runtime.errors import ErrorDetailValue
from roleward.engine.runtime.extraction import (
    ExtractionCommitRequest,
    ExtractionRun,
    InputPin,
)
from roleward.engine.runtime.job_analysis import (
    POLICY_VERSION,
    JobAnalystProposal,
)

#: Two synthetic principals; neither may see the other's rows.
OWNER_A: Final[str] = "owner-records-a"
OWNER_B: Final[str] = "owner-records-b"

#: Journey-scoped fixtures, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_A: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000011"
JOURNEY_B: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000012"

#: The snapshot identifier the committed `analyse-job` response quotes.
SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"

#: The run, requirement and claim identifiers this module's fixtures write.
RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-000000000021"
REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000031"
CLAIM_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-000000000041"
UNKNOWN_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-0000-7000-8000-0000000000ff"

#: Replay key the pinned run records; inside the documented URL-safe set.
RUN_KEY: Final[str] = "synthetic-extraction-commit-1"

#: The one instant these fixtures record, so a rerun cannot change a stored byte.
COMMIT_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)

#: The requirement wording the derived record states.
REQUIREMENT_TEXT: Final[str] = "C# experience required: our services are written in C# on .NET."

#: A different wording, used to prove a stored identifier is never overwritten silently.
OTHER_REQUIREMENT_TEXT: Final[str] = "Experience with distributed systems is desirable."

#: The exact passage the fixture requirement quotes, at its recorded offsets.
SPAN_START: Final[int] = 799
SPAN_END: Final[int] = 821
SPAN_EXCERPT: Final[str] = "C# experience required"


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


def _scope(owner_id: str, journey_id: str | None) -> Scope:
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
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=COMMIT_TIME.isoformat())
        )


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one journey row so a journey-bound scope names a real journey of that owner.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic backend sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=COMMIT_TIME.isoformat(),
                version=1,
            )
        )


def _job_proposal() -> JobAnalystProposal:
    """Return the committed `backend-01` job proposal the commit stores as its analysis.

    Returns:
        The proposal document, re-validated by its own contract model.
    """
    document = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "roleward"
            / "prompts"
            / "tasks"
            / "analyse-job"
            / "v2"
            / "response-backend-01.json"
        ).read_text(encoding="utf-8")
    )
    return JobAnalystProposal.model_validate(document)


def _requirement(record_id: str = REQUIREMENT_ID, *, text: str = REQUIREMENT_TEXT) -> Requirement:
    """Build one reviewable requirement record an analysis would have derived.

    Args:
        record_id: Application-issued identifier the record carries.
        text: Requirement wording to state.

    Returns:
        The validated record, citing the frozen posting passage.
    """
    return Requirement(
        id=record_id,
        snapshot_id=SOURCE_ID,
        text=text,
        priority=RequirementPriority.ESSENTIAL,
        basis=RequirementBasis.EXPLICIT,
        span=SourceSpan(
            snapshot_id=SOURCE_ID,
            start=SPAN_START,
            end=SPAN_END,
            excerpt=SPAN_EXCERPT,
            index_state="indexed",
        ),
        target_depth=None,
        mapped_skill_ids=("skill:csharp",),
        review_status=KnowledgeStatus.PENDING_REVIEW,
    )


def _claim(record_id: str = CLAIM_ID) -> CompetencyClaim:
    """Build one private competency claim record an analysis would have derived.

    Args:
        record_id: Application-issued identifier the record carries.

    Returns:
        The validated, source-backed claim record.
    """
    return CompetencyClaim(
        id=record_id,
        skill_id="skill:csharp",
        scope="Senior Unity and C# engineer in a squad-based shooter; quoted at 529-607",
        asserted_level="the saved CV states no level for this claim, so it is recorded as asserted "
        "without one",
        basis=ClaimBasis.SOURCE_BACKED,
        source_ids=(SOURCE_ID,),
        asserted_at=COMMIT_TIME,
    )


def _pin_run(engine: Engine, scope: Scope, *, run_id: str = RUN_ID, key: str = RUN_KEY) -> None:
    """Pin one analysis run before any analysis exists, as the handler does.

    Args:
        engine: This test's engine.
        scope: Authorisation scope the run belongs to.
        run_id: Run identifier to pin.
        key: Replay key the run is pinned under.
    """
    opened = SqliteAnalysisRuns(engine).open_run(
        scope,
        AnalysisRunPin(
            run_id=run_id,
            operation="analyse_job",
            idempotency_key=key,
            request={"source_id": SOURCE_ID, "source_version": 1},
            inputs=(InputPin(source_id=SOURCE_ID, version=1),),
            policy_version=POLICY_VERSION,
            prompt_version="v2",
            output_schema_name="JobAnalystProposal",
            output_schema_version=1,
            budget={"max_calls": 3},
            started_at=COMMIT_TIME,
        ),
    )
    assert opened.phase.value == "start"


def _commit_request(*derived: Requirement | CompetencyClaim) -> ExtractionCommitRequest:
    """Build one prepared extraction commit carrying the given derived records.

    Args:
        *derived: Records the analysis derived, already minted and validated.

    Returns:
        The request the analysis committer writes.
    """
    return ExtractionCommitRequest(
        run=ExtractionRun(
            run_id=RUN_ID,
            operation="analyse_job",
            idempotency_key=RUN_KEY,
            status="complete",
            inputs=(InputPin(source_id=SOURCE_ID, version=1),),
            prompt_version="v2",
            model="scripted-fixture-v1",
            policy_version=POLICY_VERSION,
            output_schema_name="JobAnalystProposal",
            output_schema_version=1,
            usage=Usage(unknown=True),
            repairs=0,
            error_code=None,
            started_at=COMMIT_TIME,
            finished_at=COMMIT_TIME + timedelta(seconds=1),
            duration_ms=1_000,
        ),
        analysis=_job_proposal(),
        derived_records=tuple(derived),
    )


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


def _record_row(engine: Engine, record_id: str) -> tuple[str, int, str, str | None, str]:
    """Return one stored record's type, schema version, scope columns and content hash.

    Args:
        engine: This test's engine.
        record_id: Record to read.

    Returns:
        Record type, schema version, owner, journey and content hash of the current version.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            select(
                RECORDS.c.record_type,
                RECORDS.c.schema_version,
                RECORDS.c.owner_id,
                RECORDS.c.journey_id,
                RECORDS.c.content_hash,
            ).where(RECORDS.c.record_id == record_id, RECORDS.c.superseded_by.is_(None))
        ).one()
    return (str(row[0]), int(row[1]), str(row[2]), row[3], str(row[4]))


def _checkpoints(engine: Engine, run_id: str) -> tuple[AnalysisRunCheckpoint, ...]:
    """Return the checkpoints one run holds, oldest first.

    Args:
        engine: This test's engine.
        run_id: Run to read.

    Returns:
        The stored checkpoints.
    """
    return SqliteAnalysisRuns(engine).stored_run(_scope(OWNER_A, JOURNEY_A), run_id).checkpoints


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


@pytest.fixture()
def seeded(engine: Engine) -> None:
    """Seed both synthetic owners and their journeys.

    Args:
        engine: Migrated engine this test owns.
    """
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)


def test_one_commit_writes_the_run_its_analysis_and_both_record_types(
    engine: Engine, seeded: None
) -> None:
    """The run row, the analysis checkpoint and the derived records arrive together."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    _pin_run(engine, scope)
    runs = SqliteAnalysisRuns(engine)

    runs.commit_extraction(scope, _commit_request(_requirement(), _claim()))

    # The run completed, and its analysis checkpoint is the one this transaction appended.
    status, error_code = _run_status(engine, RUN_ID)
    assert status == OperationStatus.COMPLETE.value
    assert error_code is None
    checkpoints = _checkpoints(engine, RUN_ID)
    assert [checkpoint.stage for checkpoint in checkpoints] == [
        AnalysisRunStage.INPUTS_PINNED,
        AnalysisRunStage.ANALYSIS_COMMITTED,
    ]
    analysis = checkpoints[-1]
    stored_analysis = analysis.payload[ANALYSIS_KEY]
    assert isinstance(stored_analysis, dict)
    assert stored_analysis["requirements"]

    # One requirement row: the contract's own type, version and schema, in the caller's scope.
    requirement = _requirement()
    record_type, schema_version, owner_id, journey_id, content_hash = _record_row(
        engine, REQUIREMENT_ID
    )
    assert record_type == RecordType.REQUIREMENT.value
    assert schema_version == 1
    assert (owner_id, journey_id) == (OWNER_A, JOURNEY_A)
    assert content_hash
    assert _record_versions(engine, REQUIREMENT_ID) == (1,)
    stored = SqliteRecordStore(engine).read(scope, REQUIREMENT_ID).payload
    assert isinstance(stored, Requirement)
    assert stored == requirement
    assert stored.review_status is KnowledgeStatus.PENDING_REVIEW
    assert stored.span is not None
    assert (stored.span.start, stored.span.end) == (SPAN_START, SPAN_END)
    assert stored.span.excerpt == SPAN_EXCERPT
    assert stored.mapped_skill_ids == ("skill:csharp",)

    # One claim row: the version-2 contract, with the source the basis names.
    claim_type, claim_schema, claim_owner, claim_journey, _ = _record_row(engine, CLAIM_ID)
    assert claim_type == RecordType.CLAIM.value
    assert claim_schema == 2
    assert (claim_owner, claim_journey) == (OWNER_A, JOURNEY_A)
    claim = SqliteRecordStore(engine).read(scope, CLAIM_ID).payload
    assert isinstance(claim, CompetencyClaim)
    assert claim.basis is ClaimBasis.SOURCE_BACKED
    assert claim.source_ids == (SOURCE_ID,)
    assert claim.asserted_at == COMMIT_TIME


def test_a_refused_derived_record_rolls_back_the_run_and_the_analysis(
    engine: Engine, seeded: None
) -> None:
    """A conflicting record identifier leaves the run pinned, unanalysed and unchanged."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    # The identifier already holds a different payload, which is the one way a derived record can
    # collide with stored state: the commit must refuse it rather than overwrite it.
    SqliteRecordStore(engine).put(
        scope,
        REQUIREMENT_ID,
        _requirement(text=OTHER_REQUIREMENT_TEXT),
        created_at=COMMIT_TIME,
        expected_version=None,
    )
    _pin_run(engine, scope)
    records_before = _row_count(engine, RECORDS)

    with pytest.raises(ConflictFailure):
        SqliteAnalysisRuns(engine).commit_extraction(
            scope, _commit_request(_requirement(text=REQUIREMENT_TEXT))
        )

    # Nothing of the failed commit survives: no analysis checkpoint, no completed run, no record.
    assert [checkpoint.stage for checkpoint in _checkpoints(engine, RUN_ID)] == [
        AnalysisRunStage.INPUTS_PINNED
    ]
    assert _run_status(engine, RUN_ID) == (OperationStatus.NEEDS_INPUT.value, None)
    assert _row_count(engine, RECORDS) == records_before
    assert _record_versions(engine, REQUIREMENT_ID) == (1,)
    stored = SqliteRecordStore(engine).read(scope, REQUIREMENT_ID).payload
    assert isinstance(stored, Requirement)
    assert stored.text == OTHER_REQUIREMENT_TEXT


def test_a_repeated_commit_reuses_the_record_it_already_wrote(engine: Engine, seeded: None) -> None:
    """The same analysis committed twice keeps one record version and one row."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    _pin_run(engine, scope)
    runs = SqliteAnalysisRuns(engine)

    runs.commit_extraction(scope, _commit_request(_requirement()))
    records_after_first = _row_count(engine, RECORDS)
    runs.commit_extraction(scope, _commit_request(_requirement()))

    assert _row_count(engine, RECORDS) == records_after_first
    assert _record_versions(engine, REQUIREMENT_ID) == (1,)
    assert _row_count(engine, OPERATION_RUNS) == 1


def test_a_minted_record_is_invisible_to_another_actor(engine: Engine, seeded: None) -> None:
    """The row is scoped to the caller: another owner lists nothing and reads the same not-found."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    _pin_run(engine, scope)
    SqliteAnalysisRuns(engine).commit_extraction(scope, _commit_request(_requirement()))

    store = SqliteRecordStore(engine)
    assert store.list(_scope(OWNER_B, JOURNEY_B), RecordType.REQUIREMENT) == ()
    assert store.list(_scope(OWNER_A, JOURNEY_B), RecordType.REQUIREMENT) == ()
    assert [record.record_id for record in store.list(scope, RecordType.REQUIREMENT)] == [
        REQUIREMENT_ID
    ]

    with pytest.raises(NotFoundFailure) as foreign:
        store.read(_scope(OWNER_B, JOURNEY_B), REQUIREMENT_ID)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(scope, UNKNOWN_REQUIREMENT_ID)

    assert _failure_shape(foreign.value) == _failure_shape(unknown.value)
    assert _failure_shape(foreign.value) == (
        str(ErrorCode.NOT_FOUND),
        NOT_FOUND_MESSAGE,
        {},
        False,
    )


def test_a_derived_record_without_an_identifier_is_refused(engine: Engine, seeded: None) -> None:
    """A model-derived record that carries no identifier is refused, not stored namelessly."""
    del seeded
    scope = _scope(OWNER_A, JOURNEY_A)
    _pin_run(engine, scope)
    request = _commit_request()

    with pytest.raises(InvalidDocumentFailure):
        # A validated contract model always carries its own identifier, so this stands in for a
        # composition defect: a payload whose contract lost that field.
        SqliteAnalysisRuns(engine).commit_extraction(
            scope,
            ExtractionCommitRequest(
                run=request.run,
                analysis=request.analysis,
                derived_records=(_IdentifierlessRecord(),),
            ),
        )

    assert [checkpoint.stage for checkpoint in _checkpoints(engine, RUN_ID)] == [
        AnalysisRunStage.INPUTS_PINNED
    ]
    assert _row_count(engine, RECORDS) == 0


class _IdentifierlessRecord(StrictModel):
    """A contract-shaped payload without an identifier, used to prove the commit refuses one.

    Attributes:
        label: The one value this double carries, so it is a valid strict document.
    """

    label: str = "a derived record without an identifier"
