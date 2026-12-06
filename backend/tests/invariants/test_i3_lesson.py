"""I3.05: materialising a lesson and freezing the rubric, objective and pack it was built from.

Each test pins one clause of the card:

* **Pack gate.** A `blocked` pack refuses the lesson with a typed error. A `limited` pack is
  delivered only when the caller explicitly acknowledges the limitation, and the acknowledgement,
  the pack status and the objective the lesson is limited for are recorded on the stored row.
* **Frozen rubric and objective.** The lesson pins the exact rubric and objective versions it was
  built from; revising either record leaves the stored lesson bytes unchanged.
* **Exact pack version.** The lesson names one pack version, and its citations name the snapshots
  and passages of that version, so a refresh cannot move the text a prior citation quoted.
* **Structural citation validation.** Every citation resolves against the pinned pack version at the
  exact span; another pack, an invented span, an unselected snapshot and a claim span outside the
  body are refused with the name of the rule that failed.
* **New version, old references intact.** A pack refresh or an objective revision materialises a
  new lesson version; the prior version stays readable and an attempt pinned to it keeps its
  references.
* **Determinism.** The body, exercise and manifest are byte-identical for the same records and
  recorded response, and the content hash changes only when the lesson content changes.
* **Absence is honest.** The DI-lifetimes fixture has no permitted passage for its objective in
  the pinned pack, so the lesson keeps the objective, cites nothing and records the objective as
  limited.

Everything is synthetic and offline: the committed `backend-01` fixture supplies the source, pack
and passages, and the scripted `lesson-materialiser/v1` assets are the only model. Databases are
real migrated files copied from the session template, so lessons, records and passages run under the
same WAL, foreign-key and hash rules as the demo deployment. Timestamps, identifiers and the model
response are fixed, so a rerun cannot change a stored value.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, insert, update

from roleward.adapters.llm.scripted import PROMPTS_ROOT, ScriptedGateway
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, LESSONS, OWNERS, PASSAGES
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.engine.contracts.assessment import Attempt
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import ActivityId, RubricId, SourceId, SpanId
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    Lesson,
    LessonSourcePack,
    LessonSourcePackStatus,
    SourcePackRef,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    Rubric,
    RubricCriterion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
    normalise_source_text,
)
from roleward.engine.library.citations import CitationCheck
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.passages import PassageRecord, passage_content_hash
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    InvalidDocumentFailure,
    NotFoundFailure,
    canonical_json_bytes,
)
from roleward.engine.runtime import lesson as materialiser
from roleward.engine.runtime.errors import (
    ConflictFailure,
    PermissionFailure,
    ProviderFailure,
    ValidationFailure,
)
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.lesson import (
    LESSON_GENERATION_LIMITS,
    LESSON_MATERIALISER_TASK,
    LESSON_PROMPT_VERSION,
    LessonCitationFailure,
    LessonMaterialisationRequest,
    MaterialisedLesson,
    StoredLesson,
    lesson_content_hash,
    lesson_manifest_document,
    materialise_lesson,
    validate_lesson_citations,
)

#: The frozen scenario every fixture in this module comes from.
SCENARIO_ID: Final[str] = "backend-01"

#: Synthetic principals. The second owner and journey prove the scope boundary.
OWNER: Final[str] = "owner:i3-lesson"
OTHER_OWNER: Final[str] = "owner:i3-lesson-other"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000501"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000502"

#: The two activities the recorded lessons teach, taken from the scripted assets.
ACTIVITY_IDEMPOTENCY: Final[str] = "activity:01a24276-7600-71e9-a083-f934820f105c"
ACTIVITY_DI: Final[str] = "activity:01a24276-7600-71e9-a083-f934820f105d"

#: The objectives each activity advances.
OBJECTIVE_IDEMPOTENCY: Final[str] = "objective:api-idempotency"
OBJECTIVE_DI: Final[str] = "objective:di-lifetimes"

#: The rubrics each activity is judged against.
RUBRIC_IDEMPOTENCY: Final[str] = "rubric:api-idempotency-written-answer"
RUBRIC_DI: Final[str] = "rubric:di-lifetimes-registration"

#: The frozen pack, snapshot and passages of the scenario.
PACK_ID: Final[str] = "pack:01a24276-7600-71e9-a083-f9311c22d389"
SNAPSHOT_ID: Final[str] = "source:01a24276-7600-71e9-a083-f933fd592533"
SPAN_REPLAY: Final[str] = "span:01a24276-7600-71e9-a083-f932b7e2d623"
SPAN_SUPERSEDED: Final[str] = "span:01a24276-7600-71e9-a083-f9600d24b1e2"

#: A second source the pack does not select, used to prove an unselected reference is refused.
UNSELECTED_SOURCE_ID: Final[str] = "source:0190f3a0-4000-7000-8000-0000000005a0"
UNSELECTED_SPAN_ID: Final[str] = "span:0190f3a0-4000-7000-8000-0000000005a1"
UNSELECTED_TEXT: Final[str] = (
    "A synthetic note about dependency-injection lifetimes, kept outside every frozen pack so a "
    "citation to it must be refused."
)

#: Two pack identifiers that never carry this lesson: one ready pack and one blocked pack.
READY_PACK_ID: Final[str] = "pack:0190f3a0-4000-7000-8000-0000000005b0"
BLOCKED_PACK_ID: Final[str] = "pack:0190f3a0-4000-7000-8000-0000000005b1"

#: The one instant every stored row is written at, and the caller's clock.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The submitted attempt pinned to lesson version 1, used by the old-references test.
ATTEMPT_ID: Final[str] = "attempt:0190f3a0-4000-7000-8000-0000000005c0"


class LessonDiLifetimes(Lesson):
    """The limited-mode lesson proposal the scripted manifest registers under its own key.

    X.06 records two lessons under one prompt version and selects between them by output-schema
    name, because the model output shape is the same `Lesson` contract. This thin subclass exists
    for that selection only; it adds no field and relaxes no invariant.
    """


class _RecordingGateway:
    """An offline gateway that replays one recorded payload and records every context it saw.

    It uses the same validation path the scripted adapter uses — `output_schema.model_validate` —
    so a proposal is exactly as validated as a committed fixture. It is a test seam, not a second
    model: every payload it replays is the committed `lesson-materialiser/v1` asset, optionally with
    the engine-owned pins a later request states.
    """

    def __init__(self, payload: Mapping[str, object]) -> None:
        """Bind the gateway to the one payload it replays.

        Args:
            payload: JSON-shaped lesson proposal, as a committed asset holds it.
        """
        self.payload = dict(payload)
        self.contexts: list[str] = []

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Record the context and return the validated recorded proposal.

        Args:
            task: Task slug; recorded so a test can assert the lesson task was asked.
            context: Prompt-ready context the runtime rendered.
            output_schema: Strict model the recorded payload must satisfy.
            limits: Generation budget; unused by this recorded replay.

        Returns:
            The validated proposal with fixed provenance and unknown usage (T30).
        """
        assert task == LESSON_MATERIALISER_TASK
        assert limits == LESSON_GENERATION_LIMITS
        self.contexts.append(context)
        proposal = output_schema.model_validate(self.payload)
        return ModelResult(
            output=proposal,
            prompt_version=LESSON_PROMPT_VERSION,
            model_version="scripted-fixture-v1",
            usage=Usage(unknown=True),
            repairs=0,
        )

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a stream request, which lesson materialisation never makes.

        Args:
            task: Task slug.
            context: Prompt-ready context.
            limits: Generation budget.

        Raises:
            NotImplementedError: Always; a lesson is generated, never streamed.
        """
        raise NotImplementedError("the lesson materialiser has no streamed surface")

    def capabilities(self) -> Capabilities:
        """Return no capability record, because this replay declares none.

        Raises:
            NotImplementedError: Always; tests never ask this seam for capabilities.
        """
        raise NotImplementedError("the recording gateway declares no capabilities")


class _NoCallGateway:
    """A gateway that fails the test if the runtime calls it, proving a reuse or gate path."""

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Fail the test when a generation is attempted.

        Raises:
            AssertionError: Always, because this path must not spend a model call.
        """
        raise AssertionError("the operation called the model on a path that must not")

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Fail the test when a stream is attempted.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("the lesson materialiser never streams")

    def capabilities(self) -> Capabilities:
        """Fail the test when capabilities are asked for.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError("the reuse and gate paths ask for no capabilities")


@dataclass(frozen=True, slots=True)
class Seed:
    """The committed records and passages every lesson test reads.

    Attributes:
        source: The captured snapshot the backend-01 pack selected.
        pack: The frozen limited pack the scenario ships.
        replay_passage_id: The passage the recorded lesson cites.
        superseded_passage_id: The second passage of the same snapshot.
        unselected_source: A captured source no pack in these tests selects.
        unselected_passage_id: Its one passage, used to prove an unselected reference is refused.
    """

    source: SourceSnapshot
    pack: LessonSourcePack
    replay_passage_id: str
    superseded_passage_id: str
    unselected_source: SourceSnapshot
    unselected_passage_id: str


@pytest.fixture(scope="module")
def scenario() -> ScenarioInputs:
    """Load the reviewed backend-01 scenario through the read-only fixture loader.

    Returns:
        The frozen scenario inputs: pack payload, snapshot, passages and source text.
    """
    return load_scenario(SCENARIO_ID)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def scope(engine: Engine) -> Scope:
    """Seed the two principals these tests use and return the first journey's scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner and journey every operation and adapter call takes first.
    """
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP))
        connection.execute(insert(OWNERS).values(owner_id=OTHER_OWNER, created_at=FIXED_TIMESTAMP))
        for journey_id, owner_id, title in (
            (JOURNEY, OWNER, "Synthetic I3 lesson journey"),
            (OTHER_JOURNEY, OTHER_OWNER, "Synthetic I3 other journey"),
        ):
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status="active",
                    title=title,
                    target_date=None,
                    hours_per_week=6,
                    capacity_minutes=[360, 360],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def other_scope() -> Scope:
    """Return a scope this journey's records are not visible in.

    Returns:
        Another owner's journey scope, used to prove no read is an existence oracle.
    """
    return Scope(owner_id=OTHER_OWNER, journey_id=OTHER_JOURNEY)


@pytest.fixture()
def records(engine: Engine) -> SqliteRecordStore:
    """Build the scoped record store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The store every record read and write goes through.
    """
    return SqliteRecordStore(engine)


@pytest.fixture()
def lessons(engine: Engine) -> SqliteLessonStore:
    """Build the lesson store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the lesson operation persists through and reads passages from.
    """
    return SqliteLessonStore(engine)


@pytest.fixture()
def seed(
    engine: Engine,
    scope: Scope,
    scenario: ScenarioInputs,
    records: SqliteRecordStore,
) -> Seed:
    """Seed the activities, objectives, rubrics, source pack, passages and second source.

    Args:
        engine: This test's engine.
        scope: The journey the records belong to.
        scenario: The frozen backend-01 inputs.
        records: The scoped record store.

    Returns:
        The committed records and passage identifiers the tests read.

    Raises:
        AssertionError: If the frozen scenario does not carry the pack or source it must.
    """
    pack_payload = scenario.pack
    assert pack_payload is not None, "backend-01 carries its frozen source pack"
    pack = LessonSourcePack.model_validate(pack_payload)
    source = _scenario_snapshot(scenario)
    source_text = normalise_source_text(scenario.sources["request-idempotency"])

    captured = CapturedSourceRecord(
        snapshot=source.model_copy(
            update={"content_hash": NormalisedText(source_text).content_hash}
        ),
        text=source_text,
    )
    records.put(scope, source.id, captured, created_at=FIXED_TIME, expected_version=None)

    objectives = _objectives()
    activities = _activities()
    rubrics = _rubrics()
    for objective in objectives:
        records.put(scope, objective.id, objective, created_at=FIXED_TIME, expected_version=None)
    for activity in activities:
        records.put(scope, activity.id, activity, created_at=FIXED_TIME, expected_version=None)
    for rubric in rubrics:
        records.put(scope, rubric.id, rubric, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, pack.id, pack, created_at=FIXED_TIME, expected_version=None)

    _insert_passages(
        engine,
        scope,
        source_id=source.id,
        passages=(
            (SPAN_REPLAY, 0, 1149, 1305, "Section 3, Recording the outcome"),
            (SPAN_SUPERSEDED, 1, 1947, 2154, "Section 6, Superseded revision"),
        ),
        text=source_text,
    )

    unselected_text = normalise_source_text(UNSELECTED_TEXT)
    unselected_source = _unselected_snapshot(unselected_text)
    records.put(
        scope,
        unselected_source.id,
        CapturedSourceRecord(
            snapshot=unselected_source,
            text=unselected_text,
        ),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    _insert_passages(
        engine,
        scope,
        source_id=unselected_source.id,
        passages=((UNSELECTED_SPAN_ID, 0, 0, len(unselected_text), "Unselected note"),),
        text=unselected_text,
    )
    return Seed(
        source=source,
        pack=pack,
        replay_passage_id=SPAN_REPLAY,
        superseded_passage_id=SPAN_SUPERSEDED,
        unselected_source=unselected_source,
        unselected_passage_id=UNSELECTED_SPAN_ID,
    )


def _scenario_snapshot(scenario: ScenarioInputs) -> SourceSnapshot:
    """Return the one source snapshot the frozen backend-01 citation manifest carries.

    Args:
        scenario: Loaded scenario inputs.

    Returns:
        The snapshot whose source text the fixture ships.

    Raises:
        AssertionError: If the scenario carries no snapshot, which would make the fixture untrue.
    """
    assert scenario.snapshots, "backend-01 carries its frozen source snapshot"
    return scenario.snapshots[0]


def _unselected_snapshot(text: str) -> SourceSnapshot:
    """Build a second captured snapshot no pack in these tests selects.

    Args:
        text: Exact stored text the snapshot describes.

    Returns:
        A journey-private, permitted synthetic snapshot with the text's own hash.
    """
    return SourceSnapshot(
        id=UNSELECTED_SOURCE_ID,
        version=1,
        kind="documentation",
        title="Synthetic unselected note",
        publisher="Synthetic fixture",
        locator="evaluations/scenarios/backend-01/sources/unselected-note.md",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="extracted",
        content_hash=NormalisedText(text).content_hash,
        fetched_at=FIXED_TIME,
        applicability="synthetic dependency-injection note outside every frozen pack",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _objectives() -> tuple[LearningObjective, LearningObjective]:
    """Build the two reviewed objectives the lesson activities advance.

    Returns:
        The idempotency objective and the dependency-injection objective, both at version 1.
    """
    idempotency = LearningObjective(
        id=OBJECTIVE_IDEMPOTENCY,
        target_id="skill:api-idempotency",
        observable_action=(
            "Design a write path that answers a repeated request from a stored outcome."
        ),
        depth="apply",
        essential=True,
        evidence_criteria=(
            "The request key survives a restart and is visible to more than one instance.",
            "A duplicate request receives the stored outcome instead of a second effect.",
        ),
        version=1,
    )
    di_lifetimes = LearningObjective(
        id=OBJECTIVE_DI,
        target_id="concept:service-lifetimes",
        observable_action=(
            "Choose a service lifetime for two registrations and explain what it shares."
        ),
        depth="explain and apply",
        essential=False,
        evidence_criteria=(
            "Each registration names one lifetime and the state that lifetime gives it.",
            "The failure caused by capturing a shorter-lived service is explained.",
        ),
        version=1,
    )
    return idempotency, di_lifetimes


def _activities() -> tuple[Activity, Activity]:
    """Build the two activities the recorded lessons teach.

    Returns:
        The idempotency activity and the DI activity, both current at version 1.
    """
    idempotency = Activity(
        id=ACTIVITY_IDEMPOTENCY,
        title="Design the idempotent write path",
        activity_type="project",
        objective_ids=(OBJECTIVE_IDEMPOTENCY,),
        minutes=90,
        deliverable="A written design of the request key, transaction boundary and replay.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )
    di_lifetimes = Activity(
        id=ACTIVITY_DI,
        title="Choose service lifetimes for two registrations",
        activity_type="project",
        objective_ids=(OBJECTIVE_DI,),
        minutes=60,
        deliverable="A written lifetime choice for a cache and a unit of work.",
        rationale="Lifetime safety is the next documented gap for the journey.",
    )
    return idempotency, di_lifetimes


def _rubrics() -> tuple[Rubric, Rubric]:
    """Build the two frozen rubrics the activities are judged against.

    Returns:
        The idempotency written-answer rubric and the DI registration rubric.
    """
    idempotency = _rubric(
        activity_id=ACTIVITY_IDEMPOTENCY,
        rubric_id=RUBRIC_IDEMPOTENCY,
        statements=(
            "A durable, shared request key survives a restart.",
            "The stored outcome is replayed for a duplicate request.",
            "The failure boundary is stated for an unavailable shared store.",
        ),
    )
    di_lifetimes = _rubric(
        activity_id=ACTIVITY_DI,
        rubric_id=RUBRIC_DI,
        statements=(
            "One lifetime is chosen for each registration.",
            "The failure of a longer-lived service capturing a shorter-lived one is explained.",
            "The claim is scoped to the framework's container.",
        ),
    )
    return idempotency, di_lifetimes


def _rubric(
    *, activity_id: ActivityId, rubric_id: RubricId, statements: Sequence[str], version: str = "1"
) -> Rubric:
    """Build one frozen rubric from public criterion statements.

    Args:
        activity_id: Activity the rubric judges.
        rubric_id: Canonical `rubric:<slug>` identifier.
        statements: Criterion statements, in rubric order.
        version: Independent rubric version string.

    Returns:
        A rubric whose observable evidence restates each statement.
    """
    criteria = tuple(
        RubricCriterion(
            id=f"rubric:criterion-{index}",
            statement=statement,
            observable_evidence=statement,
            required=True,
            critical=False,
        )
        for index, statement in enumerate(statements, start=1)
    )
    return Rubric(id=rubric_id, activity_id=activity_id, version=version, criteria=criteria)


def _insert_passages(
    engine: Engine,
    scope: Scope,
    *,
    source_id: SourceId,
    passages: Sequence[tuple[str, int, int, int, str]],
    text: str,
) -> None:
    """Insert exact stored passage rows for one captured source.

    The rows are written literally so the fixture's stable `span:<uuid7>` identifiers are the ones
    the recorded lesson cites. The index adapter mints new identifiers for new boundaries; seeding
    the frozen boundaries directly keeps the citation reference the committed asset carries.

    Args:
        engine: This test's engine.
        scope: Journey the passages belong to.
        source_id: Snapshot the passages were cut from.
        passages: `(passage_id, chunk_index, start, end, locator)` rows, in chunk order.
        text: Normalised stored source text every passage slices exactly.
    """
    with engine.begin() as connection:
        for passage_id, chunk_index, start, end, locator in passages:
            excerpt = text[start:end]
            connection.execute(
                insert(PASSAGES).values(
                    passage_id=passage_id,
                    owner_id=scope.owner_id,
                    journey_id=scope.journey_id,
                    source_id=source_id,
                    source_version=1,
                    chunk_index=chunk_index,
                    span_start=start,
                    span_end=end,
                    locator=locator,
                    text=excerpt,
                    content_hash=passage_content_hash(excerpt),
                    created_at=FIXED_TIMESTAMP,
                )
            )


def _hardened_payload() -> dict[str, object]:
    """Return the committed idempotency lesson response as a mutable JSON document.

    Returns:
        The recorded response, which pins the backend-01 pack and activity.
    """
    path = (
        PROMPTS_ROOT
        / "tasks"
        / LESSON_MATERIALISER_TASK
        / LESSON_PROMPT_VERSION
        / "response-backend-01-idempotency.json"
    )
    return cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))


def _di_payload() -> dict[str, object]:
    """Return the committed DI-lifetimes lesson response as a mutable JSON document.

    Returns:
        The recorded limited-mode response, whose citations are deliberately empty.
    """
    path = (
        PROMPTS_ROOT
        / "tasks"
        / LESSON_MATERIALISER_TASK
        / LESSON_PROMPT_VERSION
        / "response-backend-01-di-lifetimes.json"
    )
    return cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))


def _pinned(
    payload: Mapping[str, object],
    *,
    activity_id: str,
    version: int,
    pack: SourcePackRef,
    objective_id: str,
    objective_version: int,
    rubric_version: str,
    citations: Sequence[Mapping[str, object]] | None = None,
) -> dict[str, object]:
    """Rewrite one recorded proposal with the engine-owned pins a later request states.

    The committed assets answer version 1 for the frozen pack. A later pack refresh or objective
    revision changes those pins, so the test replays the same recorded body, exercise and citation
    positions with the new header values — exactly the copy a correctly prompted model would make.

    Args:
        payload: Recorded response to rewrite.
        activity_id: Activity the proposal must name.
        version: Lesson version the proposal must name.
        pack: Exact pack the proposal must pin.
        objective_id: Objective the proposal must name.
        objective_version: Objective version the proposal must pin.
        rubric_version: Rubric version the proposal must pin.
        citations: Replacement citation list, or `None` to keep the recorded ones.

    Returns:
        The rewritten JSON-shaped proposal.
    """
    document = dict(payload)
    document["activity_id"] = activity_id
    document["version"] = version
    document["pack"] = {"pack_id": pack.pack_id, "version": pack.version}
    document["objective_id"] = objective_id
    document["objective_version"] = objective_version
    document["rubric_version"] = rubric_version
    recorded = citations if citations is not None else _recorded_citations(payload)
    rewritten: list[dict[str, object]] = []
    for citation in recorded:
        fields = dict(citation)
        # A recorded citation declares a repin placeholder where the passage index mints the
        # snapshot and span, because the committed asset is written before the run exists. This
        # replay fills those from the seed's own identifiers, exactly as the mounted adapter fills
        # them from the request context. An authored citation declares no placeholder and is left
        # as written, so a citation that names a span the pack does not hold still fails its own
        # rule instead of being quietly repaired here.
        for passage_field, passage_value in (
            ("snapshot_id", SNAPSHOT_ID),
            ("span_id", SPAN_REPLAY),
        ):
            declared = fields.get(passage_field)
            if isinstance(declared, dict) and "$pin" in cast("Mapping[str, object]", declared):
                fields[passage_field] = passage_value
        fields["pack_id"] = pack.pack_id
        fields["pack_version"] = pack.version
        rewritten.append(fields)
    document["citations"] = rewritten
    return document


def _recorded_citations(payload: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    """Read one recorded proposal's citation list as raw mappings.

    Args:
        payload: Recorded proposal.

    Returns:
        The citation objects in recorded order.
    """
    raw = payload.get("citations", [])
    if not isinstance(raw, list):
        raise AssertionError("a recorded lesson citation list is a JSON array")
    return tuple(cast("Mapping[str, object]", citation) for citation in cast("list[object]", raw))


def _scripted_gateway(
    root: Path,
    payload: Mapping[str, object],
    *,
    schema_name: str,
    name: str,
) -> ScriptedGateway:
    """Write a throwaway prompt tree holding one recorded response and open its gateway.

    Args:
        root: Temporary directory the tree is written under.
        payload: Recorded lesson proposal.
        schema_name: Output-schema name the manifest registers for the case.
        name: Directory name, so one test can build more than one tree.

    Returns:
        A scripted gateway that resolves exactly this key.
    """
    tree = root / name
    directory = tree / "tasks" / LESSON_MATERIALISER_TASK / LESSON_PROMPT_VERSION
    directory.mkdir(parents=True)
    (directory / "prompt.md").write_text("# synthetic lesson prompt\n", encoding="utf-8")
    (directory / "response.json").write_text(
        json.dumps(dict(payload), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    manifest = {
        "manifest_version": 1,
        "description": "Synthetic lesson response written by the I3.05 test.",
        "entries": [
            {
                "task": LESSON_MATERIALISER_TASK,
                "prompt_version": LESSON_PROMPT_VERSION,
                "output_schema": schema_name,
                "call_index": 0,
                "response_file": (
                    f"tasks/{LESSON_MATERIALISER_TASK}/{LESSON_PROMPT_VERSION}/response.json"
                ),
            }
        ],
    }
    (tree / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return ScriptedGateway(prompts_root=tree)


def _ready_pack(pack: LessonSourcePack) -> LessonSourcePack:
    """Build a ready pack for the same activity, objective and snapshot.

    Args:
        pack: The frozen limited pack the scenario ships.

    Returns:
        A compliant ready pack whose one facet is covered by the replay passage.
    """
    document = pack.model_dump(mode="json")
    document.update(
        {
            "id": READY_PACK_ID,
            "status": "ready",
            "coverage": {
                "facets": [
                    {
                        "facet": "stored outcome replayed for a duplicate request",
                        "status": "covered",
                        "passage_ids": [SPAN_REPLAY],
                        "schema_version": 1,
                    }
                ],
                "unresolved_questions": [],
                "version_conflicts": [],
                "schema_version": 1,
            },
            "unresolved_facets": [],
            "reasons": [],
            "explanation": None,
            "research_run_ids": [],
        }
    )
    return LessonSourcePack.model_validate(document)


def _blocked_pack(pack: LessonSourcePack) -> LessonSourcePack:
    """Build a blocked pack for the same activity and objective with no selected source.

    Args:
        pack: The frozen limited pack the scenario ships.

    Returns:
        A compliant blocked pack that explains why no lesson can be delivered.
    """
    document = pack.model_dump(mode="json")
    document.update(
        {
            "id": BLOCKED_PACK_ID,
            "status": "blocked",
            "selected_snapshot_ids": [],
            "coverage": {
                "facets": [
                    {
                        "facet": "stored outcome replayed for a duplicate request",
                        "status": "missing",
                        "passage_ids": [],
                        "schema_version": 1,
                    }
                ],
                "unresolved_questions": [],
                "version_conflicts": [],
                "schema_version": 1,
            },
            "unresolved_facets": ["stored outcome replayed for a duplicate request"],
            "reasons": ["no permitted source covers the objective"],
            "explanation": "No permitted source covers any mandatory facet of this objective.",
            "research_run_ids": [],
        }
    )
    return LessonSourcePack.model_validate(document)


def _refreshed_pack(
    pack: LessonSourcePack, *, version: int, objective_version: int | None = None
) -> LessonSourcePack:
    """Build a refreshed pack version from the frozen one.

    Args:
        pack: Pack version to refresh.
        version: New pack version to carry.
        objective_version: Objective version the refreshed coverage is computed against, or `None`
            to keep the current one.

    Returns:
        The refreshed pack, still limited with the same selected snapshot.
    """
    document = pack.model_dump(mode="json")
    document["version"] = version
    if objective_version is not None:
        document["objective_version"] = objective_version
    return LessonSourcePack.model_validate(document)


def _materialise(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    gateway: object,
    *,
    activity_id: ActivityId = ACTIVITY_IDEMPOTENCY,
    pack: LessonSourcePack | None = None,
    accept_limited: bool = True,
    proposal_model: type[Lesson] = Lesson,
) -> MaterialisedLesson:
    """Call the lesson operation with this module's fixed clock and pins.

    Args:
        scope: Journey-scoped authorisation.
        seed: The frozen pack to pin when `pack` is omitted.
        records: Scoped record store.
        lessons: Lesson store.
        gateway: Model gateway, usually a scripted or recording seam.
        activity_id: Activity to materialise for.
        pack: Exact pack version to pin, or the seeded scenario pack.
        accept_limited: Whether the caller explicitly accepts a limited pack.
        proposal_model: Strict output model the gateway must satisfy.

    Returns:
        The operation result.

    Raises:
        AssertionError: If `gateway` is not a `ModelGateway`; a test defect rather than a domain
            outcome.
    """
    if not hasattr(gateway, "generate"):
        raise AssertionError("the lesson operation needs a model gateway")
    pinned = seed.pack if pack is None else pack
    return materialise_lesson(
        scope,
        LessonMaterialisationRequest(
            activity_id=activity_id,
            pack=SourcePackRef(pack_id=pinned.id, version=pinned.version),
            accept_limited_pack=accept_limited,
        ),
        records=records,
        lessons=lessons,
        gateway=cast("ModelGateway", gateway),
        clock=lambda: FIXED_TIME,
        proposal_model=proposal_model,
    )


def _stored_manifest(stored: StoredLesson) -> dict[str, object]:
    """Rebuild the manifest document a stored lesson holds.

    Args:
        stored: Stored lesson row.

    Returns:
        The manifest envelope, as the adapter builds it on write.
    """
    return lesson_manifest_document(
        stored.lesson.citations,
        pack_status=stored.pack_status,
        accepted_limited_pack=stored.accepted_limited_pack,
        limited_objective_ids=stored.limited_objective_ids,
    )


def _citation_payload(
    *,
    pack: SourcePackRef | None = None,
    snapshot_id: SourceId = SNAPSHOT_ID,
    span_id: SpanId = SPAN_REPLAY,
    claim_start: int = 293,
    claim_end: int = 389,
) -> dict[str, object]:
    """Build one raw citation object for a recorded lesson payload.

    Args:
        pack: Pack reference the citation names.
        snapshot_id: Snapshot the cited passage belongs to.
        span_id: Passage the claim rests on.
        claim_start: Zero-based claim start inside the lesson body.
        claim_end: Exclusive claim end inside the lesson body.

    Returns:
        The JSON-shaped citation, with `support` unset and `validation` recorded as proposed.
    """
    pinned = SourcePackRef(pack_id=PACK_ID, version=1) if pack is None else pack
    return {
        "pack_id": pinned.pack_id,
        "pack_version": pinned.version,
        "snapshot_id": snapshot_id,
        "span_id": span_id,
        "claim_start": claim_start,
        "claim_end": claim_end,
        "display_locator": "Section 3, Recording the outcome",
        "support": None,
        "validation": "validated",
        "schema_version": 1,
    }


def _citation_for(
    manifest: Mapping[SpanId, SourceSpan],
    *,
    pack: SourcePackRef,
    span_id: SpanId,
    claim_text: str,
) -> Citation:
    """Build one citation naming a real passage and a claim the text contains.

    Args:
        manifest: Passage spans keyed by span identifier.
        pack: Pack reference the citation names.
        span_id: Passage to cite.
        claim_text: Text the claim span addresses.

    Returns:
        A citation whose claim is the first word run of `claim_text`, or its whole text when it has
        no space.
    """
    passage = manifest[span_id]
    return Citation(
        pack_id=pack.pack_id,
        pack_version=pack.version,
        snapshot_id=passage.snapshot_id,
        span_id=span_id,
        claim_start=0,
        claim_end=min(len(claim_text), 40) or 1,
        display_locator=passage.locator,
        support=None,
        validation=CitationValidationState.VALIDATED,
    )


def _span_manifest(passages: Sequence[PassageRecord]) -> dict[SpanId, SourceSpan]:
    """Convert stored passages to the spans the citation validator takes.

    Args:
        passages: Passages read from the index.

    Returns:
        One span per passage, keyed by its identifier.
    """
    return {
        passage.passage_id: SourceSpan(
            snapshot_id=passage.source_id,
            start=passage.span_start,
            end=passage.span_end,
            excerpt=passage.text,
            locator=passage.locator,
            index_state="indexed",
        )
        for passage in passages
    }


def _snapshot_index(sources: Sequence[CapturedSourceRecord]) -> dict[SourceId, SourceSnapshot]:
    """Build the snapshot index the citation validator takes.

    Args:
        sources: Captured source documents.

    Returns:
        The snapshot records keyed by identifier.
    """
    return {source.snapshot.id: source.snapshot for source in sources}


def _text_index(sources: Sequence[CapturedSourceRecord]) -> dict[SourceId, str]:
    """Build the stored-text index the citation validator takes.

    Args:
        sources: Captured source documents.

    Returns:
        Normalised stored text keyed by snapshot identifier.
    """
    return {source.snapshot.id: normalise_source_text(source.text) for source in sources}


def test_a_ready_pack_materialises_without_an_acknowledgement(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    tmp_path: Path,
) -> None:
    """A ready pack needs no acceptance and pins its exact version, rubric and objective."""
    ready = _ready_pack(seed.pack)
    records.put(scope, ready.id, ready, created_at=FIXED_TIME, expected_version=None)
    reference = SourcePackRef(pack_id=ready.id, version=ready.version)
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=reference,
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    gateway = _scripted_gateway(tmp_path, payload, schema_name="Lesson", name="ready-lesson")

    result = _materialise(scope, seed, records, lessons, gateway, pack=ready, accept_limited=False)

    assert result.replayed is False
    assert result.lesson.version == 1
    assert result.lesson.pack == reference
    assert result.lesson.objective_id == OBJECTIVE_IDEMPOTENCY
    assert result.lesson.objective_version == 1
    assert result.lesson.rubric_version == "1"
    assert result.stored.pack_status is LessonSourcePackStatus.READY
    assert result.accepted_limited_pack is False
    assert result.limited_objective_ids == ()
    assert result.stored.rubric_id == RUBRIC_IDEMPOTENCY
    assert result.prompt_version == LESSON_PROMPT_VERSION
    assert result.usage.unknown is True
    assert result.lesson.body == payload["body"]
    assert result.lesson.exercise == payload["exercise"]
    assert len(result.lesson.citations) == 1
    citation = result.lesson.citations[0]
    assert citation.validation is CitationValidationState.VALIDATED
    assert citation.support is None
    assert citation.snapshot_id == SNAPSHOT_ID
    assert citation.span_id == SPAN_REPLAY
    # The cited passage is a real stored passage of the selected snapshot and its text is the
    # exact stored slice, so a later refresh cannot move the text the citation quoted.
    passages = lessons.permitted_passages(scope, ready)
    span = _span_manifest(passages)[SPAN_REPLAY]
    sources = lessons.source_records(scope)
    assert _text_index(sources)[SNAPSHOT_ID][span.start : span.end] == span.excerpt


def test_a_limited_pack_requires_and_records_explicit_acceptance(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """A limited pack is refused without acceptance and records the acceptance it was given."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    gateway = _RecordingGateway(payload)

    with pytest.raises(PermissionFailure) as refused:
        _materialise(scope, seed, records, lessons, gateway, accept_limited=False)

    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert refused.value.details["field"] == "accept_limited_pack"
    assert gateway.contexts == [], "a refused pack must not spend a model call"
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) is None

    accepted = _materialise(scope, seed, records, lessons, gateway, accept_limited=True)

    assert accepted.lesson.version == 1
    assert accepted.stored.pack_status is LessonSourcePackStatus.LIMITED
    assert accepted.accepted_limited_pack is True
    assert accepted.limited_objective_ids == ()
    stored = lessons.stored_lesson(scope, ACTIVITY_IDEMPOTENCY, 1)
    assert stored.accepted_limited_pack is True
    assert stored.pack_status is LessonSourcePackStatus.LIMITED
    assert stored.limited_objective_ids == ()
    assert len(gateway.contexts) == 1


def test_a_blocked_pack_refuses_the_lesson_without_calling_a_model(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """A blocked pack yields no lesson and no body invented from general knowledge."""
    blocked = _blocked_pack(seed.pack)
    records.put(scope, blocked.id, blocked, created_at=FIXED_TIME, expected_version=None)
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=blocked.id, version=blocked.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    gateway = _RecordingGateway(payload)

    with pytest.raises(PermissionFailure) as refused:
        _materialise(scope, seed, records, lessons, gateway, pack=blocked, accept_limited=True)

    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert refused.value.details["field"] == "status"
    assert gateway.contexts == []
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) is None


def test_a_frozen_lesson_keeps_its_rubric_and_objective_versions_after_revision(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """Revising the rubric and the objective leaves the stored lesson version unchanged."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    first = _materialise(
        scope, seed, records, lessons, _RecordingGateway(payload), accept_limited=True
    )
    original_body = first.lesson.body
    original_hash = first.stored.content_hash

    rubric = records.read(scope, RUBRIC_IDEMPOTENCY).payload
    assert isinstance(rubric, Rubric)
    revised_rubric = _rubric(
        activity_id=ACTIVITY_IDEMPOTENCY,
        rubric_id=RUBRIC_IDEMPOTENCY,
        statements=(
            "A durable, shared request key survives a restart.",
            "The stored outcome is replayed for a duplicate request.",
            "The failure boundary is stated for an unavailable shared store.",
            "The answer names one conflict rule for a same-key retry with a different body.",
        ),
        version="2",
    )
    records.put(
        scope, RUBRIC_IDEMPOTENCY, revised_rubric, created_at=FIXED_TIME, expected_version=1
    )
    objective = records.read(scope, OBJECTIVE_IDEMPOTENCY).payload
    assert isinstance(objective, LearningObjective)
    revised_objective = LearningObjective.model_validate(
        {
            **objective.model_dump(mode="json"),
            "version": 2,
            "observable_action": (
                "Design and justify a write path that answers a repeated request from a stored "
                "outcome."
            ),
        }
    )
    records.put(
        scope,
        OBJECTIVE_IDEMPOTENCY,
        revised_objective,
        created_at=FIXED_TIME,
        expected_version=1,
    )

    reread = lessons.stored_lesson(scope, ACTIVITY_IDEMPOTENCY, 1)
    assert reread.lesson.rubric_version == "1"
    assert reread.lesson.objective_version == 1
    assert reread.lesson.body == original_body
    assert reread.content_hash == original_hash


def test_an_objective_revision_needs_a_refreshed_pack_and_creates_a_new_lesson(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    tmp_path: Path,
) -> None:
    """A revised objective refuses the old pack, then a refreshed pack yields lesson version 2."""
    first = _materialise(
        scope,
        seed,
        records,
        lessons,
        _RecordingGateway(
            _pinned(
                _hardened_payload(),
                activity_id=ACTIVITY_IDEMPOTENCY,
                version=1,
                pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
                objective_id=OBJECTIVE_IDEMPOTENCY,
                objective_version=1,
                rubric_version="1",
            )
        ),
        accept_limited=True,
    )
    objective = records.read(scope, OBJECTIVE_IDEMPOTENCY, version=1).payload
    assert isinstance(objective, LearningObjective)
    revised = LearningObjective.model_validate(
        {
            **objective.model_dump(mode="json"),
            "version": 2,
            "observable_action": (
                "Design and justify a write path that answers a repeated request from a stored "
                "outcome."
            ),
        }
    )
    records.put(scope, OBJECTIVE_IDEMPOTENCY, revised, created_at=FIXED_TIME, expected_version=1)

    with pytest.raises(ConflictFailure) as stale:
        _materialise(
            scope,
            seed,
            records,
            lessons,
            _NoCallGateway(),
            accept_limited=True,
        )
    assert stale.value.code is ErrorCode.STALE_VERSION
    assert stale.value.details["expected_version"] == 1
    assert stale.value.details["actual_version"] == 2
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) == first.stored

    refreshed = _refreshed_pack(seed.pack, version=2, objective_version=2)
    records.put(scope, seed.pack.id, refreshed, created_at=FIXED_TIME, expected_version=1)
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=2,
        pack=SourcePackRef(pack_id=refreshed.id, version=2),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=2,
        rubric_version="1",
    )
    second = _materialise(
        scope,
        seed,
        records,
        lessons,
        _scripted_gateway(tmp_path, payload, schema_name="Lesson", name="objective-v2"),
        pack=refreshed,
        accept_limited=True,
    )

    assert second.lesson.version == 2
    assert second.lesson.pack == SourcePackRef(pack_id=seed.pack.id, version=2)
    assert second.lesson.objective_version == 2
    old = lessons.stored_lesson(scope, ACTIVITY_IDEMPOTENCY, 1)
    assert old.lesson.objective_version == 1
    assert old.lesson.pack.version == 1
    assert old.lesson.body == first.lesson.body
    assert old.content_hash == first.stored.content_hash


def test_a_pack_refresh_creates_a_new_lesson_and_an_old_attempt_keeps_its_references(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    tmp_path: Path,
) -> None:
    """A refresh writes version 2 while version 1 and an attempt pinned to it stay readable."""
    first = _materialise(
        scope,
        seed,
        records,
        lessons,
        _RecordingGateway(
            _pinned(
                _hardened_payload(),
                activity_id=ACTIVITY_IDEMPOTENCY,
                version=1,
                pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
                objective_id=OBJECTIVE_IDEMPOTENCY,
                objective_version=1,
                rubric_version="1",
            )
        ),
        accept_limited=True,
    )
    attempt = Attempt(
        id=ATTEMPT_ID,
        activity_id=ACTIVITY_IDEMPOTENCY,
        session_id=None,
        lesson_version=1,
        rubric_id=RUBRIC_IDEMPOTENCY,
        rubric_version="1",
        attempt_number=1,
        response="A synthetic written answer against the frozen rubric.",
        assistance=AssistanceLevel.UNASSISTED,
        submitted_at=FIXED_TIME,
    )
    records.put(scope, attempt.id, attempt, created_at=FIXED_TIME, expected_version=None)

    refreshed = _refreshed_pack(seed.pack, version=2)
    records.put(scope, seed.pack.id, refreshed, created_at=FIXED_TIME, expected_version=1)
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=2,
        pack=SourcePackRef(pack_id=refreshed.id, version=2),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    second = _materialise(
        scope,
        seed,
        records,
        lessons,
        _scripted_gateway(tmp_path, payload, schema_name="Lesson", name="pack-v2"),
        pack=refreshed,
        accept_limited=True,
    )

    assert second.lesson.version == 2
    assert second.lesson.pack.version == 2
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) == second.stored
    old = lessons.stored_lesson(scope, ACTIVITY_IDEMPOTENCY, 1)
    assert old == first.stored
    assert old.lesson.pack.version == 1
    # The old citation still resolves against the pack version it names, even after the refresh.
    passages = lessons.permitted_passages(scope, seed.pack)
    sources = lessons.source_records(scope)
    validated = validate_lesson_citations(
        old.lesson.citations,
        claim_text=old.lesson.body,
        pack=seed.pack,
        passages=_span_manifest(passages),
        snapshots=_snapshot_index(sources),
        source_texts=_text_index(sources),
    )
    assert tuple(citation.span_id for citation in validated) == tuple(
        citation.span_id for citation in old.lesson.citations
    )
    stored_attempt = records.read(scope, ATTEMPT_ID).payload
    assert isinstance(stored_attempt, Attempt)
    assert stored_attempt.lesson_version == 1
    assert stored_attempt.rubric_id == RUBRIC_IDEMPOTENCY
    assert stored_attempt.rubric_version == "1"


def test_the_same_pins_replay_the_stored_lesson_without_a_model_call(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """A repeated request returns the stored version byte-identically and spends no model call."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    first = _materialise(
        scope, seed, records, lessons, _RecordingGateway(payload), accept_limited=True
    )
    first_manifest = _stored_manifest(first.stored)
    first_bytes = canonical_json_bytes(
        {
            "body": first.lesson.body,
            "citation_manifest": first_manifest,
            "exercise": first.lesson.exercise,
        }
    )
    second = _materialise(scope, seed, records, lessons, _NoCallGateway(), accept_limited=True)

    assert second.replayed is True
    assert second.prompt_version is None
    assert second.lesson.version == first.lesson.version
    assert second.stored.content_hash == first.stored.content_hash
    assert second.lesson.body == first.lesson.body
    assert second.lesson.exercise == first.lesson.exercise
    assert second.lesson.citations == first.lesson.citations
    second_bytes = canonical_json_bytes(
        {
            "body": second.lesson.body,
            "citation_manifest": _stored_manifest(second.stored),
            "exercise": second.lesson.exercise,
        }
    )
    assert second_bytes == first_bytes
    # The hash covers content, not the version or clock: an identical lesson keeps its digest.
    assert (
        lesson_content_hash(first.lesson.body, first.lesson.exercise, first_manifest)
        == first.stored.content_hash
    )
    changed = lesson_content_hash(
        first.lesson.body, first.lesson.exercise + " Revised.", first_manifest
    )
    assert changed != first.stored.content_hash


def test_a_recorded_lesson_context_names_every_pin_and_permitted_passage(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """The model context carries the pins and passages, and never the private scope identifiers."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    gateway = _RecordingGateway(payload)
    _materialise(scope, seed, records, lessons, gateway, accept_limited=True)

    assert len(gateway.contexts) == 1
    context = gateway.contexts[0]
    for required in (
        f"activity_id: {ACTIVITY_IDEMPOTENCY}",
        f"objective_id: {OBJECTIVE_IDEMPOTENCY}",
        "objective_version: 1",
        f"rubric_id: {RUBRIC_IDEMPOTENCY}",
        "rubric_version: 1",
        f"pack_id: {seed.pack.id}",
        f"pack_version: {seed.pack.version}",
        f"span_id: {SPAN_REPLAY}",
        f"snapshot_id: {SNAPSHOT_ID}",
        materialiser.LESSON_CONTEXT_DATA_SENTENCE,
    ):
        assert required in context
    assert OWNER not in context
    assert JOURNEY not in context


def test_an_invented_citation_span_is_refused_by_name(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """A citation to a passage the pinned pack does not hold is a typed refusal naming the rule."""
    invented = "span:0190f3a0-4000-7000-8000-0000000005d0"
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
        citations=(_citation_payload(span_id=invented),),
    )
    with pytest.raises(LessonCitationFailure) as refused:
        _materialise(
            scope,
            seed,
            records,
            lessons,
            _RecordingGateway(payload),
            accept_limited=True,
        )

    assert refused.value.check is CitationCheck.SPAN_EXISTS
    assert refused.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert "span_exists" in refused.value.message
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) is None


def test_a_claim_span_outside_the_body_is_refused_by_name(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """A claim span that ends after the lesson body fails the claim-span rule."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
        citations=(_citation_payload(claim_start=0, claim_end=99_999),),
    )
    with pytest.raises(LessonCitationFailure) as refused:
        _materialise(
            scope,
            seed,
            records,
            lessons,
            _RecordingGateway(payload),
            accept_limited=True,
        )

    assert refused.value.check is CitationCheck.CLAIM_SPAN
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert "claim_span" in refused.value.message
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) is None


def test_the_structural_validator_names_every_citation_rule_it_applies(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """Each structural rule refuses a citation that breaks it and names the failed check."""
    passages = _span_manifest(lessons.permitted_passages(scope, seed.pack))
    sources = lessons.source_records(scope)
    snapshots = _snapshot_index(sources)
    texts = _text_index(sources)
    body = cast("str", _hardened_payload()["body"])
    good = _citation_for(
        passages,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        span_id=SPAN_REPLAY,
        claim_text=body,
    )

    another_pack = good.model_copy(update={"pack_id": READY_PACK_ID})
    with pytest.raises(LessonCitationFailure) as wrong_pack:
        validate_lesson_citations(
            (another_pack,),
            claim_text=body,
            pack=seed.pack,
            passages=passages,
            snapshots=snapshots,
            source_texts=texts,
        )
    assert wrong_pack.value.check is CitationCheck.PACK_ID

    another_version = good.model_copy(update={"pack_version": 2})
    with pytest.raises(LessonCitationFailure) as wrong_version:
        validate_lesson_citations(
            (another_version,),
            claim_text=body,
            pack=seed.pack,
            passages=passages,
            snapshots=snapshots,
            source_texts=texts,
        )
    assert wrong_version.value.check is CitationCheck.PACK_VERSION

    unselected_passages = dict(passages)
    unselected_passages[UNSELECTED_SPAN_ID] = SourceSpan(
        snapshot_id=UNSELECTED_SOURCE_ID,
        start=0,
        end=len(UNSELECTED_TEXT),
        excerpt=UNSELECTED_TEXT,
        locator="Unselected note",
        index_state="indexed",
    )
    unselected = good.model_copy(
        update={"snapshot_id": UNSELECTED_SOURCE_ID, "span_id": UNSELECTED_SPAN_ID}
    )
    with pytest.raises(LessonCitationFailure) as not_selected:
        validate_lesson_citations(
            (unselected,),
            claim_text=body,
            pack=seed.pack,
            passages=unselected_passages,
            snapshots=snapshots,
            source_texts=texts,
        )
    assert not_selected.value.check is CitationCheck.SNAPSHOT_SELECTED

    wrong_snapshot = good.model_copy(update={"snapshot_id": UNSELECTED_SOURCE_ID})
    with pytest.raises(LessonCitationFailure) as snapshot_mismatch:
        validate_lesson_citations(
            (wrong_snapshot,),
            claim_text=body,
            pack=seed.pack,
            passages=passages,
            snapshots=snapshots,
            source_texts=texts,
        )
    assert snapshot_mismatch.value.check is CitationCheck.SPAN_SNAPSHOT

    tampered_passages = dict(passages)
    span = passages[SPAN_REPLAY]
    tampered_passages[SPAN_REPLAY] = span.model_copy(update={"excerpt": "x" * len(span.excerpt)})
    with pytest.raises(LessonCitationFailure) as excerpt_mismatch:
        validate_lesson_citations(
            (good,),
            claim_text=body,
            pack=seed.pack,
            passages=tampered_passages,
            snapshots=snapshots,
            source_texts=texts,
        )
    assert excerpt_mismatch.value.check is CitationCheck.EXCERPT

    # Offsets beyond the stored text fail before the excerpt comparison: a span that addresses no
    # stored text cannot be a citation even when its own excerpt looks plausible.
    beyond = texts[SNAPSHOT_ID]
    out_of_bounds = dict(passages)
    out_of_bounds[SPAN_REPLAY] = span.model_copy(
        update={
            "start": len(beyond) + 10,
            "end": len(beyond) + 20,
            "excerpt": "x" * 10,
        }
    )
    with pytest.raises(LessonCitationFailure) as bad_offsets:
        validate_lesson_citations(
            (good,),
            claim_text=body,
            pack=seed.pack,
            passages=out_of_bounds,
            snapshots=snapshots,
            source_texts=texts,
        )
    assert bad_offsets.value.check is CitationCheck.OFFSETS


def test_the_structural_validator_reports_an_unavailable_source_honestly(
    scope: Scope,
    seed: Seed,
    lessons: SqliteLessonStore,
) -> None:
    """A deleted snapshot is reported unavailable, not repointed or marked unsupported."""
    passages = _span_manifest(lessons.permitted_passages(scope, seed.pack))
    sources = lessons.source_records(scope)
    snapshots = _snapshot_index(sources)
    texts = _text_index(sources)
    body = cast("str", _hardened_payload()["body"])
    citation = _citation_for(
        passages,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        span_id=SPAN_REPLAY,
        claim_text=body,
    )

    with pytest.raises(LessonCitationFailure) as missing_text:
        validate_lesson_citations(
            (citation,),
            claim_text=body,
            pack=seed.pack,
            passages=passages,
            snapshots=snapshots,
            source_texts={},
        )
    assert missing_text.value.check is CitationCheck.TEXT_RETRIEVABLE
    assert missing_text.value.code is ErrorCode.SOURCE_UNAVAILABLE

    with pytest.raises(LessonCitationFailure) as unavailable:
        validate_lesson_citations(
            (citation,),
            claim_text=body,
            pack=seed.pack,
            passages=passages,
            snapshots={},
            source_texts=texts,
        )
    assert unavailable.value.check is CitationCheck.SNAPSHOT_RETRIEVABLE


def test_a_proposal_that_names_other_engine_pins_is_refused(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """A recorded body written for another pack is refused rather than stored under these pins."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=READY_PACK_ID, version=1),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    with pytest.raises(ProviderFailure) as refused:
        _materialise(
            scope,
            seed,
            records,
            lessons,
            _RecordingGateway(payload),
            accept_limited=True,
        )

    assert refused.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert refused.value.details["field"] == "pack.pack_id"
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) is None


def test_a_limited_lesson_keeps_its_objective_and_records_the_absence(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """The DI lesson cites nothing, keeps its objective and records that objective as limited."""
    result = _materialise(
        scope,
        seed,
        records,
        lessons,
        ScriptedGateway(),
        activity_id=ACTIVITY_DI,
        accept_limited=True,
        proposal_model=LessonDiLifetimes,
    )

    assert result.lesson.activity_id == ACTIVITY_DI
    assert result.lesson.version == 1
    assert result.lesson.objective_id == OBJECTIVE_DI
    assert result.lesson.objective_version == 1
    assert result.lesson.pack == SourcePackRef(pack_id=PACK_ID, version=1)
    assert result.lesson.citations == ()
    assert result.lesson.body == _di_payload()["body"]
    assert result.stored.pack_status is LessonSourcePackStatus.LIMITED
    assert result.accepted_limited_pack is True
    assert result.limited_objective_ids == (OBJECTIVE_DI,)
    stored = lessons.stored_lesson(scope, ACTIVITY_DI, 1)
    assert stored.lesson.objective_id == OBJECTIVE_DI
    assert stored.limited_objective_ids == (OBJECTIVE_DI,)
    # The lesson is not "dropped": the activity has a readable version and the objective it teaches
    # is still named on it.
    assert lessons.current_lesson(scope, ACTIVITY_DI) == stored

    with pytest.raises(PermissionFailure) as unaccepted:
        _materialise(
            scope,
            seed,
            records,
            lessons,
            _NoCallGateway(),
            activity_id=ACTIVITY_DI,
            accept_limited=False,
            proposal_model=LessonDiLifetimes,
        )
    assert unaccepted.value.code is ErrorCode.POLICY_REJECTED
    assert lessons.current_lesson(scope, ACTIVITY_DI) == stored


def test_a_lesson_row_altered_outside_the_commit_path_is_refused(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    engine: Engine,
) -> None:
    """The content hash makes a lesson row edited outside the adapter a typed document failure."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    _materialise(scope, seed, records, lessons, _RecordingGateway(payload), accept_limited=True)

    with engine.begin() as connection:
        connection.execute(
            update(LESSONS)
            .where(
                LESSONS.c.activity_id == ACTIVITY_IDEMPOTENCY,
                LESSONS.c.version == 1,
            )
            .values(body="# A lesson body nobody committed")
        )

    with pytest.raises(InvalidDocumentFailure) as refused:
        lessons.stored_lesson(scope, ACTIVITY_IDEMPOTENCY, 1)
    assert refused.value.details["field"] == "content_hash"


def test_the_lesson_scope_is_applied_inside_every_read(
    scope: Scope,
    other_scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """Another owner cannot read the lesson, its passages or claim its activity's lesson."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    _materialise(scope, seed, records, lessons, _RecordingGateway(payload), accept_limited=True)

    assert lessons.current_lesson(other_scope, ACTIVITY_IDEMPOTENCY) is None
    with pytest.raises(NotFoundFailure):
        lessons.stored_lesson(other_scope, ACTIVITY_IDEMPOTENCY, 1)
    assert lessons.permitted_passages(other_scope, seed.pack) == ()
    assert lessons.source_records(other_scope) == ()
    with pytest.raises(NotFoundFailure):
        records.read(other_scope, ACTIVITY_IDEMPOTENCY)


def test_a_lesson_without_a_frozen_rubric_is_refused_before_any_model_call(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """A rubric is required before a lesson, so the operation refuses an unassessable activity."""
    # The rubric record is superseded by a version that judges no activity in this scope. The
    # operation lists current rubrics, so no current rubric judges the activity any more.
    rubric = records.read(scope, RUBRIC_IDEMPOTENCY).payload
    assert isinstance(rubric, Rubric)
    abandoned = _rubric(
        activity_id=ACTIVITY_DI,
        rubric_id="rubric:api-idempotency-moved",
        statements=("A moved rubric no longer judges the idempotency activity.",),
        version="2",
    )
    records.put(scope, RUBRIC_IDEMPOTENCY, abandoned, created_at=FIXED_TIME, expected_version=1)

    with pytest.raises(ValidationFailure) as refused:
        _materialise(
            scope,
            seed,
            records,
            lessons,
            _NoCallGateway(),
            accept_limited=True,
        )
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert refused.value.details["field"] == "rubric"
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) is None


def test_a_concurrent_lesson_version_is_a_stale_write_not_a_second_row(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """The expected-version guard in the commit refuses a version another call already wrote."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    first = _materialise(
        scope, seed, records, lessons, _RecordingGateway(payload), accept_limited=True
    )
    competitor = Lesson.model_validate({**first.lesson.model_dump(mode="json"), "version": 2})
    lessons.commit_lesson(
        scope,
        materialiser.LessonCommit(
            lesson=competitor,
            rubric_id=RUBRIC_IDEMPOTENCY,
            pack_status=LessonSourcePackStatus.LIMITED,
            accepted_limited_pack=True,
            limited_objective_ids=(),
            expected_version=1,
            created_at=FIXED_TIME,
        ),
    )
    with pytest.raises(ConflictFailure) as stale:
        lessons.commit_lesson(
            scope,
            materialiser.LessonCommit(
                lesson=competitor,
                rubric_id=RUBRIC_IDEMPOTENCY,
                pack_status=LessonSourcePackStatus.LIMITED,
                accepted_limited_pack=True,
                limited_objective_ids=(),
                expected_version=1,
                created_at=FIXED_TIME,
            ),
        )
    assert stale.value.code is ErrorCode.STALE_VERSION
    assert stale.value.details["expected_version"] == 1
    assert stale.value.details["actual_version"] == 2
    assert lessons.current_lesson(scope, ACTIVITY_IDEMPOTENCY) is not None


def test_a_lesson_must_be_materialised_inside_a_journey(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """An owner-scoped request is a caller defect: a lesson belongs to a journey's activity."""
    with pytest.raises(ValueError):
        materialise_lesson(
            Scope(owner_id=OWNER, journey_id=None),
            LessonMaterialisationRequest(
                activity_id=ACTIVITY_IDEMPOTENCY,
                pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
                accept_limited_pack=True,
            ),
            records=records,
            lessons=lessons,
            gateway=_NoCallGateway(),
            clock=lambda: FIXED_TIME,
        )


def test_the_manifest_and_citation_hash_survive_a_full_read_round_trip(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """Decoding a stored row rebuilds the identical manifest bytes and content hash."""
    payload = _pinned(
        _hardened_payload(),
        activity_id=ACTIVITY_IDEMPOTENCY,
        version=1,
        pack=SourcePackRef(pack_id=seed.pack.id, version=seed.pack.version),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version="1",
    )
    result = _materialise(
        scope, seed, records, lessons, _RecordingGateway(payload), accept_limited=True
    )
    once = lessons.stored_lesson(scope, ACTIVITY_IDEMPOTENCY, 1)
    twice = lessons.stored_lesson(scope, ACTIVITY_IDEMPOTENCY, 1)

    assert once == twice == result.stored
    assert once.lesson.citations[0].validation is CitationValidationState.VALIDATED
    assert once.lesson.citations[0].support is None
    assert canonical_json_bytes(_stored_manifest(once)) == canonical_json_bytes(
        _stored_manifest(twice)
    )
    assert once.content_hash == lesson_content_hash(
        once.lesson.body, once.lesson.exercise, _stored_manifest(once)
    )
    assert once.created_at == FIXED_TIME
