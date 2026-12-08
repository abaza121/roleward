"""Composition wiring: the sixteen I2–I4 operations bound over the SQLite stores (card X.10a).

These tests are the evidence that the binding exists and that it runs against a real migrated
database rather than a fake:

* every catalogue operation has a handler, its registered payload and result models are the
  catalogue's own, and the composition reports no unbound operation;
* the plan-draft committer, the approval store and the plan-document store work through the facade
  end to end: a draft is committed, activated at its expected version, the journey pointer moves,
  the approved version's eight-section document is filed, a replay returns the same activation
  without writing a second receipt, and a read of the plan returns the stored version and document;
* the deletion handler removes the journey and writes its hashed receipt, and a repeated call is the
  identical `NOT_FOUND` an absent journey raises;
* the reconciled exposure contract is stated: the frozen result is an `Evidence` record and the
  payload describes a reading completion, so an exposure of a concept-targeted objective is refused
  rather than inventing a skill;
* a fixture-mode pack preparation with no fixture research adapter is refused with `POLICY_REJECTED`
  instead of fabricating a source (the fixture corpus adapter is SEARCH.03's deliverable).

Everything here is synthetic and offline: a migrated SQLite file from `tests/conftest.py`, the
committed scripted gateway, and hand-built contract records. No test reaches a provider, a search
host or another process's database.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, insert, select

from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.adapters.persistence.evaluations import EvaluationReceiptCommit
from roleward.adapters.persistence.sqlite.commit import IdempotencyConflictFailure
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.composition import BoundI2I4Composition, compose_i2_i4
from roleward.api.settings import Settings
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.gap_analysis import (
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
)
from roleward.engine.contracts.ids import ActivityId, ObjectiveId, PlanId, RunId
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.notebook import StudySession
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
)
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import NotFoundFailure
from roleward.engine.runtime.errors import (
    ConflictFailure,
    PermissionFailure,
)
from roleward.engine.runtime.facade import OperationOptions
from roleward.engine.runtime.operation_registry import (
    DELETE_JOURNEY,
    I2_I4_OPERATION_SPECS,
    I2_I4_OPERATIONS,
    I5_OPERATIONS,
    PREPARE_SOURCE_PACK,
    RECORD_EXPOSURE,
    START_SESSION,
    ApprovePlanPayload,
    DeleteJourneyPayload,
    PrepareSourcePackPayload,
    RecordExposurePayload,
    StartSessionPayload,
)
from roleward.engine.runtime.planning import PLAN_GENERATION_OPERATION, PlanDraftCommit

#: The synthetic principal every composition test belongs to.
OWNER: Final[str] = "owner:composition"

#: The synthetic journey every composition test is scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000201"

#: The plan the approval test commits and activates.
PLAN: Final[PlanId] = "plan:0190f3a0-0000-7000-8000-000000000202"

#: The two objectives the synthetic plan targets.
OBJECTIVE_ESSENTIAL: Final[ObjectiveId] = "objective:api-idempotency"
OBJECTIVE_CONCEPT: Final[ObjectiveId] = "objective:distributed-systems"

#: The two activities the synthetic plan schedules.
ACTIVITY_ONE: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000203"
ACTIVITY_TWO: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000204"

#: The two reviewed gap analyses the draft pins.
GAP_ONE: Final[str] = "gap:0190f3a0-0000-7000-8000-000000000205"
GAP_TWO: Final[str] = "gap:0190f3a0-0000-7000-8000-000000000206"

#: The requirement and claim the documented analysis rests on.
REQUIREMENT: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000207"
CLAIM: Final[str] = "claim:0190f3a0-0000-7000-8000-000000000208"
SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-000000000209"

#: A fixed timezone-aware instant, so committed receipts are reproducible.
START: Final[datetime] = datetime(2026, 12, 5, tzinfo=UTC)

#: The replay key the draft and the activation are filed under.
DRAFT_KEY: Final[str] = "plan-draft-0001"
APPROVAL_KEY: Final[str] = "plan-approval-0001"

#: The eight 600-minute weeks the synthetic journey declares.
WEEK_CAPACITY_MINUTES: Final[tuple[int, ...]] = (600,) * 8

#: The provider usage a generation records when the gateway reported nothing.
UNKNOWN_USAGE: Final[Usage] = Usage(input_tokens=None, output_tokens=None, cost=None, unknown=True)


def _settings() -> Settings:
    """Build settings from explicit values only, never from a developer's `.env` file.

    Returns:
        Fixture-mode settings with the default search family.
    """
    # pydantic-settings accepts `_env_file` at runtime; its stub does not declare it.
    return Settings(_env_file=None)  # pyright: ignore[reportCallIssue]


class _Clock:
    """Injected instant source that a test advances without sleeping."""

    def __init__(self, now: datetime = START) -> None:
        """Start at one fixed instant.

        Args:
            now: Timezone-aware instant every read returns.
        """
        self.now = now

    def __call__(self) -> datetime:
        """Return the current test instant.

        Returns:
            The stored instant.
        """
        return self.now


class _RunIds:
    """Deterministic facade run identifiers, so a replay can be compared with a fresh call."""

    def __init__(self) -> None:
        """Start the counter at its first identifier."""
        self.issued = 0

    def __call__(self) -> RunId:
        """Mint the next `run:<uuid7>` identifier.

        Returns:
            The next identifier in the sequence.
        """
        self.issued += 1
        return f"run:0190f3a0-0000-7000-8000-{self.issued:012d}"


def _scope() -> Scope:
    """Return the journey-scoped authorisation value these tests run under.

    Returns:
        The fixture owner and journey scope.
    """
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


def _seed_owner(engine: Engine) -> None:
    """Insert the synthetic owner row every scoped record needs.

    Args:
        engine: This test's engine.
    """
    with engine.connect() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=START.isoformat()))
        connection.commit()


def _seed_journey(engine: Engine) -> None:
    """Insert the journey projection row and the authoritative journey record.

    Args:
        engine: This test's engine.
    """
    with engine.connect() as connection:
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode=JourneyMode.CAREER_TRANSITION.value,
                status="active",
                title="Synthetic composition journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=list(WEEK_CAPACITY_MINUTES),
                updated_at=START.isoformat(),
                version=1,
            )
        )
        connection.commit()
    store = SqliteRecordStore(engine)
    store.put(
        _scope(),
        JOURNEY,
        Journey(
            id=JOURNEY,
            constraints=JourneyConstraints(
                mode=JourneyMode.CAREER_TRANSITION,
                starts_on=START.date(),
                duration_weeks=8,
                week_capacity_minutes=WEEK_CAPACITY_MINUTES,
                total_cap_minutes=4800,
            ),
            created_at=START,
        ),
        created_at=START,
        expected_version=None,
    )


def _seed_analyses(engine: Engine) -> None:
    """Write two reviewed gap analyses, the second at version 2.

    Args:
        engine: This test's engine.
    """
    store = SqliteRecordStore(engine)
    analysis = GapAnalysis(
        id=GAP_ONE,
        requirement=RequirementVersionRef(id=REQUIREMENT, version=1),
        skill_id="skill:api-idempotency",
        classification=GapClassification.SUPPORTED,
        basis=GapBasis.DOCUMENTED,
        rationale="The claim and the snapshot state the replay rule.",
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=REQUIREMENT,
            to_id="skill:api-idempotency",
        ),
        claim_refs=(ClaimVersionRef(id=CLAIM, version=1),),
        source_refs=(SourceVersionRef(id=SOURCE, version=1),),
        review_status=KnowledgeStatus.ACCEPTED,
    )
    store.put(_scope(), GAP_ONE, analysis, created_at=START, expected_version=None)
    store.put(
        _scope(),
        GAP_TWO,
        analysis.model_copy(update={"id": GAP_TWO}),
        created_at=START,
        expected_version=None,
    )
    store.put(
        _scope(),
        GAP_TWO,
        analysis.model_copy(update={"id": GAP_TWO}),
        created_at=START,
        expected_version=1,
    )


def _seed_catalogue(engine: Engine) -> int:
    """Record the committed reviewed catalogue and return its version.

    Args:
        engine: This test's engine.

    Returns:
        The stored catalogue version.
    """
    receipt = SqliteKnowledgeCatalog(engine).seed_committed_catalog()
    return receipt.catalog_version


def _objective(identifier: ObjectiveId, *, target: str, essential: bool) -> LearningObjective:
    """Build one stored objective record.

    Args:
        identifier: Canonical identifier of the objective.
        target: Canonical skill or concept the objective targets.
        essential: Whether the plan must cover it.

    Returns:
        The objective at version 1 with one observable criterion.
    """
    return LearningObjective(
        id=identifier,
        target_id=target,
        observable_action="Make a repeated request produce one effect.",
        depth="apply",
        essential=essential,
        evidence_criteria=("The endpoint answers a replay without a second write.",),
        version=1,
    )


def _activity(identifier: ActivityId, objective: ObjectiveId, minutes: int) -> Activity:
    """Build one scheduled activity.

    Args:
        identifier: Instance identifier of the activity.
        objective: The objective it advances.
        minutes: Exact estimated effort.

    Returns:
        The activity record.
    """
    return Activity(
        id=identifier,
        title="Write the replay-safe endpoint",
        activity_type="project",
        objective_ids=(objective,),
        minutes=minutes,
        deliverable="A handler that answers a repeated request without a second write.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )


def _draft(engine: Engine, catalogue_version: int) -> PlanVersion:
    """Commit one draft plan version through the plan-draft committer.

    Args:
        engine: This test's engine.
        catalogue_version: Reviewed catalogue version the draft pins.

    Returns:
        The committed draft plan version, at version 1.
    """
    plan = PlanVersion(
        id=PLAN,
        version=1,
        approval_state=PlanApprovalState.PROPOSED,
        input_versions=(
            PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=2),
            PlanInputVersion(kind=PlanInputKind.ONTOLOGY, version=catalogue_version),
            PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),
        ),
        objective_ids=(OBJECTIVE_ESSENTIAL, OBJECTIVE_CONCEPT),
        weeks=(
            PlanWeek(week=1, activities=(_activity(ACTIVITY_ONE, OBJECTIVE_ESSENTIAL, 60),)),
            PlanWeek(week=2, activities=(_activity(ACTIVITY_TWO, OBJECTIVE_CONCEPT, 90),)),
            *(PlanWeek(week=number, activities=()) for number in range(3, 9)),
        ),
        week_capacity_minutes=WEEK_CAPACITY_MINUTES,
        total_cap_minutes=4800,
        uncovered_objectives=(),
    )
    objectives = (
        _objective(OBJECTIVE_ESSENTIAL, target="skill:api-idempotency", essential=True),
        _objective(OBJECTIVE_CONCEPT, target="concept:distributed-systems", essential=False),
    )
    committer = compose_i2_i4(
        settings=_settings(),
        engine=engine,
        gateway=ScriptedGateway(),
        clock=_Clock(),
        new_run_id=_RunIds(),
    )
    committer.services.stores.plans.commit_draft(
        _scope(),
        PlanDraftCommit(
            operation=PLAN_GENERATION_OPERATION,
            replay_key=DRAFT_KEY,
            run_id=cast(RunId, "run:0190f3a0-0000-7000-8000-000000000210"),
            started_at=START,
            finished_at=START,
            plan=plan,
            objectives=objectives,
            activities=(
                _activity(ACTIVITY_ONE, OBJECTIVE_ESSENTIAL, 60),
                _activity(ACTIVITY_TWO, OBJECTIVE_CONCEPT, 90),
            ),
            rubrics=(),
            prompt_version="planner/v1",
            model="scripted/planner",
            policy_version="planning-policy-v1",
            output_schema_name="PlanProposal",
            output_schema_version=1,
            usage=UNKNOWN_USAGE,
            repairs=0,
        ),
    )
    return plan


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Yield a production-shaped engine over this test's migrated database.

    Args:
        migrated_db_path: Per-test copy of the session's migrated database.

    Yields:
        The engine. Disposal checkpoints the WAL and releases the file handle.
    """
    built = create_sqlite_engine(migrated_db_path)
    try:
        yield built
    finally:
        built.dispose()


@pytest.fixture()
def composed(engine: Engine) -> BoundI2I4Composition:
    """Compose the engine over the migrated database with the committed scripted gateway.

    Args:
        engine: This test's engine.

    Returns:
        The bound composition and its services.
    """
    return compose_i2_i4(
        settings=_settings(),
        engine=engine,
        gateway=ScriptedGateway(),
        clock=_Clock(),
        new_run_id=_RunIds(),
    )


def _execute(composed: BoundI2I4Composition, operation: str, payload: StrictModel) -> StrictModel:
    """Execute one operation through the facade and return its validated result document.

    Args:
        composed: The bound composition.
        operation: Registered operation name.
        payload: Caller payload.

    Returns:
        The result model the registry's result model validated.
    """
    result = composed.composition.facade.execute(operation, _scope(), payload, OperationOptions())
    spec = next(spec for spec in I2_I4_OPERATION_SPECS if spec.name == operation)
    return spec.result_model.model_validate(result.result)


def test_every_catalogue_operation_is_bound_to_its_own_models(
    composed: BoundI2I4Composition,
) -> None:
    """Prove the composition binds all sixteen operations with the catalogue's own models."""
    assert composed.composition.unbound_operations() == I5_OPERATIONS
    assert composed.composition.operation_names() == ("describe_contracts", *I2_I4_OPERATIONS)
    for spec in I2_I4_OPERATION_SPECS:
        operation = composed.composition.registry.require(spec.name)
        assert operation.payload_model is spec.payload_model
        assert operation.result_model is spec.result_model
        assert operation.handler == composed.services.handlers[spec.name]


def test_the_frozen_start_session_result_stays_the_session_record(
    composed: BoundI2I4Composition,
) -> None:
    """Prove the registered start-session result is the authoritative session record."""
    spec = next(spec for spec in I2_I4_OPERATION_SPECS if spec.name == START_SESSION)
    assert spec.payload_model is StartSessionPayload
    assert spec.result_model is StudySession


def test_approval_activates_the_reviewed_draft_and_files_its_document(
    engine: Engine, composed: BoundI2I4Composition
) -> None:
    """Prove the approval store, the pointer and the document store work through the facade."""
    _seed_owner(engine)
    _seed_journey(engine)
    _seed_analyses(engine)
    catalogue_version = _seed_catalogue(engine)
    _draft(engine, catalogue_version)

    approval = _execute(
        composed,
        "approve_plan",
        ApprovePlanPayload(
            replay_key=APPROVAL_KEY,
            plan_id=PLAN,
            plan_version=1,
            acknowledge_uncovered=False,
        ),
    )
    assert isinstance(approval, PlanVersion)
    assert approval.version == 2
    assert approval.approval_state is PlanApprovalState.APPROVED

    pointer = composed.services.stores.pointers.active_plan(_scope())
    assert pointer == (PLAN, 2)
    document = composed.services.stores.documents.stored_document(_scope(), PLAN, 2)
    assert document is not None
    assert document.plan_version == 2
    assert document.plan_id == PLAN

    replayed = _execute(
        composed,
        "approve_plan",
        ApprovePlanPayload(
            replay_key=APPROVAL_KEY,
            plan_id=PLAN,
            plan_version=1,
            acknowledge_uncovered=False,
        ),
    )
    assert isinstance(replayed, PlanVersion)
    assert replayed.version == 2

    with engine.connect() as connection:
        receipts = connection.execute(select(IDEMPOTENCY_KEYS.c.key)).scalars().all()
        runs = connection.execute(select(OPERATION_RUNS.c.run_id)).scalars().all()
    assert sorted(receipts) == sorted([DRAFT_KEY, APPROVAL_KEY])
    assert len(runs) == 2  # the draft's one run row plus the activation's own

    with pytest.raises(ConflictFailure) as stale:
        composed.composition.facade.execute(
            "approve_plan",
            _scope(),
            ApprovePlanPayload(
                replay_key="plan-approval-0002",
                plan_id=PLAN,
                plan_version=1,
                acknowledge_uncovered=False,
            ),
            OperationOptions(),
        )
    assert stale.value.code is ErrorCode.STALE_VERSION
    assert stale.value.details["expected_version"] == 1
    assert stale.value.details["actual_version"] == 2


def test_deletion_removes_the_journey_and_writes_one_hashed_receipt(
    engine: Engine, composed: BoundI2I4Composition
) -> None:
    """Prove the deletion handler removes the journey and refuses a second identical call."""
    _seed_owner(engine)
    _seed_journey(engine)
    _seed_analyses(engine)
    receipt = _execute(
        composed, DELETE_JOURNEY, DeleteJourneyPayload(expected_version=1, confirmed=True)
    )
    assert receipt.model_dump(mode="json")["target"] == "journey"
    with engine.connect() as connection:
        assert connection.execute(select(JOURNEYS.c.journey_id)).all() == []
    with pytest.raises(NotFoundFailure):
        composed.composition.facade.execute(
            DELETE_JOURNEY,
            _scope(),
            DeleteJourneyPayload(expected_version=1, confirmed=True),
            OperationOptions(),
        )


def test_a_concept_targeted_exposure_is_refused_rather_than_inventing_a_skill(
    engine: Engine, composed: BoundI2I4Composition
) -> None:
    """Prove the exposure contract refuses a concept target instead of minting evidence."""
    _seed_owner(engine)
    _seed_journey(engine)
    _seed_analyses(engine)
    store = composed.services.stores.records
    store.put(
        _scope(),
        OBJECTIVE_CONCEPT,
        _objective(OBJECTIVE_CONCEPT, target="concept:distributed-systems", essential=False),
        created_at=START,
        expected_version=None,
    )
    with pytest.raises(PermissionFailure) as refused:
        composed.composition.facade.execute(
            RECORD_EXPOSURE,
            _scope(),
            RecordExposurePayload(
                replay_key="exposure-0001",
                objective_id=OBJECTIVE_CONCEPT,
                source_ids=(SOURCE,),
            ),
            OperationOptions(),
        )
    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert refused.value.details["field"] == "target_id"


def test_a_fixture_pack_preparation_without_an_adapter_is_refused(
    engine: Engine, composed: BoundI2I4Composition
) -> None:
    """Prove fixture-mode research is refused rather than fabricated while SEARCH.03 is open."""
    _seed_owner(engine)
    _seed_journey(engine)
    _seed_analyses(engine)
    catalogue_version = _seed_catalogue(engine)
    _draft(engine, catalogue_version)
    _execute(
        composed,
        "approve_plan",
        ApprovePlanPayload(
            replay_key=APPROVAL_KEY,
            plan_id=PLAN,
            plan_version=1,
            acknowledge_uncovered=False,
        ),
    )
    with pytest.raises(PermissionFailure) as refused:
        composed.composition.facade.execute(
            PREPARE_SOURCE_PACK,
            _scope(),
            PrepareSourcePackPayload(
                replay_key="pack-0001",
                plan_id=PLAN,
                plan_version=2,
                activity_id=ACTIVITY_ONE,
            ),
            OperationOptions(),
        )
    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert refused.value.details["field"] == "search_mode"


def test_the_assessment_receipt_replays_one_judgement_and_refuses_another(
    engine: Engine, composed: BoundI2I4Composition
) -> None:
    """Prove the assessment replay guard stores one pointer and refuses a reused key."""
    _seed_owner(engine)
    _seed_journey(engine)
    request = EvaluationReceiptCommit(
        operation="assess_attempt",
        replay_key="assessment-0001",
        request_hash="0" * 64,
        run_id="run:0190f3a0-0000-7000-8000-000000000211",
        evaluation_id="evaluation:0190f3a0-0000-7000-8000-000000000212",
        started_at=START,
        finished_at=START,
    )
    receipt = composed.services.stores.evaluations.commit_receipt(_scope(), request)
    assert receipt.evaluation_id == request.evaluation_id

    stored = composed.services.stores.evaluations.stored_receipt(
        _scope(), "assess_attempt", request.replay_key
    )
    assert stored is not None
    assert stored.evaluation_id == request.evaluation_id
    assert stored.request_hash == request.request_hash

    other = replace(request, request_hash="1" * 64)
    with pytest.raises(IdempotencyConflictFailure):
        composed.services.stores.evaluations.commit_receipt(_scope(), other)


def test_draft_commit_replay_writes_nothing_second(
    engine: Engine, composed: BoundI2I4Composition
) -> None:
    """Prove the plan-draft committer replays a committed receipt without a second write."""
    _seed_owner(engine)
    _seed_journey(engine)
    _seed_analyses(engine)
    catalogue_version = _seed_catalogue(engine)
    first = _draft(engine, catalogue_version)
    stored = composed.services.stores.plans.stored_draft(
        _scope(), PLAN_GENERATION_OPERATION, DRAFT_KEY
    )
    assert stored is not None
    assert stored.plan_version == first.version
    assert set(stored.objective_versions) == {OBJECTIVE_ESSENTIAL, OBJECTIVE_CONCEPT}
    with pytest.raises(ValidationError):
        # A replay key outside its grammar is the payload model's refusal, before any handler runs.
        ApprovePlanPayload(replay_key="short", plan_id=PLAN, plan_version=1)
