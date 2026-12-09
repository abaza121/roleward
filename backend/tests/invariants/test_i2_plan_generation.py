"""Invariants of plan-draft generation and persistence (card I2.03; Engine Spec §5.2; plan §7.2).

`generate_plan` is the operation that turns reviewed inputs into a reviewable draft. These tests are
the contract for what that operation must keep true, and each name states the behaviour it pins
rather than the function it calls.

**Pinned inputs.** The run records the exact reviewed analysis, constraint and catalogue versions it
planned from before any model call, and the committed draft names those same versions. A review that
lands afterwards changes nothing about the draft: the replay reads the versions its receipt names,
so the plan a learner saw cannot drift under them (Engine Spec §5.2 step 1; T10).

**The model call is outside every write transaction.** A generation asks the planner for a proposal
with no write transaction held — the probe below takes SQLite's write lock while the gateway is
being called, which fails if the runtime kept one open — and the persist step is its own short
transaction that runs after the call. A run interrupted between its checkpoint and its commit
therefore leaves a recoverable run and no half-written plan.

**One repair, then a typed refusal.** A schema-valid proposal that I2.02's gate refuses is repaired
once, with the located refusal recorded before the repair is asked for. A second refusal ends the
run as `INVALID_MODEL_OUTPUT` with the pinned inputs still on the run and no plan, objective,
activity, rubric or document written, so the same request can be retried.

**Draft only.** Generation writes `PROPOSED` and nothing here can change that: the commit value
refuses any other approval state, so an activation cannot be routed through this operation (I2.04).

**Replay mints nothing.** A repeated request whose run completed is replayed by the X.09 runner, and
a repeated request under a committed replay key returns the stored receipt. Neither takes a new
attempt, calls the model or writes a record.

**Recoverable timeout.** A run killed after its scheduled plan resumes from that checkpoint through
the runner and commits without a second model call, which is the "no re-billing" half of the
recovery requirement.

**The journey contract is read where it is stored.** The journey create route commits the
`Journey` record under an owner-only scope, because the record exists before the `journeys` row it
is projected into, so a generation reads the frozen contract through the owner scope and the
reviewed analyses through the journey scope. A resume whose pin names another journey is refused
rather than read, so the owner scope can never schedule a plan against capacity the authorisation
did not cover (F-GOLDEN-01).

**Rubrics are records.** Every assessed activity's rubric is a `RecordType.RUBRIC` record keyed by
its own identifier, judging one activity, with unique criterion identifiers, so I2.04 and I3.05 can
pin a rubric version.

Everything here is synthetic and offline: the committed scripted planner response, the committed
reviewed seed and real migrated SQLite files from `tests/conftest.py`. No test reaches a provider, a
search service or another process's database.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.llm.scripted import PROMPTS_ROOT, ScriptedGateway
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.runs import SqliteRunRepository
from roleward.adapters.persistence.sqlite.commit import (
    ChangeSet,
    CommitReceipt,
    OperationRun,
    RecordChange,
    SqliteCommitter,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, write_transaction
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus, RelationType
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.gap_analysis import (
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
)
from roleward.engine.contracts.ids import JourneyId, RunId
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.notebook import Lesson, LessonSourcePackStatus, SourcePackRef
from roleward.engine.contracts.planning import (
    Activity,
    PlanAppendix,
    PlanApprovalState,
    PlanGenerationResult,
    PlanInputKind,
    PlanProposal,
    PlanSection,
    PlanVersion,
    Rubric,
)
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.store import InvalidDocumentFailure, NotFoundFailure, RecordType
from roleward.engine.runtime import operation_registry
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.knowledge_seed import load_committed_seed
from roleward.engine.runtime.lesson import LessonCommit
from roleward.engine.runtime.planning import (
    INPUTS_PINNED_STAGE,
    PLAN_GENERATION_OPERATION,
    PLAN_SCHEDULED_STAGE,
    PLANNER_TASK,
    PROPOSAL_REFUSED_STAGE,
    AnalysisInputPin,
    CatalogueEntry,
    CommittedPlanDraft,
    GeneratePlanRequest,
    PlanDraft,
    PlanDraftCommit,
    PlanGenerator,
    PlanInputPin,
    ReviewedCatalogue,
    mint_generated_id,
)
from roleward.engine.runtime.runner import (
    RESULT_STAGE,
    OperationPolicy,
    OperationRunner,
    RunSnapshot,
)

#: The synthetic principal every generation in this module belongs to.
OWNER: Final[str] = "owner:plan"

#: The synthetic journey every generation in this module is scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000101"

#: A journey another owner holds, used to prove the contract read is no existence oracle.
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-00000000010b"
FOREIGN_OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-00000000010c"

#: Two reviewed gap analysis identifiers, both in the D-04 `gap:` instance space.
GAP_DOCUMENTED: Final[str] = "gap:0190f3a0-0000-7000-8000-000000000102"
GAP_UNKNOWN: Final[str] = "gap:0190f3a0-0000-7000-8000-000000000103"

#: The two requirements the reviewed analyses are about.
REQUIREMENT_IDEMPOTENCY: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000104"
REQUIREMENT_COORDINATION: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000105"

#: The claim and snapshot the documented analysis rests on.
CLAIM_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-000000000106"
SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000107"

#: Durable attempt runs, written literally so no fixture mints one.
RUN_ONE: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000108"
RUN_TWO: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000109"
RUN_THREE: Final[RunId] = "run:0190f3a0-0000-7000-8000-00000000010a"

#: Activity, objective and pack one materialised lesson in these tests pins.
TAUGHT_ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-000000000120"
TAUGHT_OBJECTIVE: Final[str] = "objective:retry-idempotency"
TAUGHT_LESSON_TITLE: Final[str] = "Request keys and duplicate writes"
TAUGHT_PACK: Final[str] = "pack:0190f3a0-0000-7000-8000-000000000121"

#: A second taught objective, committed later, so a test can see the recency order.
LATER_ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-000000000122"
LATER_OBJECTIVE: Final[str] = "objective:coordination-cost"
LATER_LESSON_TITLE: Final[str] = "Choosing a coordination boundary"

#: The two replay keys this module reuses; both satisfy the transport grammar.
REPLAY_KEY: Final[str] = "plan-request-0001"
OTHER_REPLAY_KEY: Final[str] = "plan-request-0002"

#: Literal start instant; no test reads the wall clock.
START: Final[datetime] = datetime(2026, 12, 5, 0, 0, 0, tzinfo=UTC)

#: Lease length the runner policy applies.
LEASE_SECONDS: Final[int] = 300

#: Most model calls one generation may make: the first attempt and its single repair.
MAX_CALLS: Final[int] = 2

#: The eight study weeks and 600 minutes the frozen `backend-01` constraints declare.
WEEK_CAPACITY_MINUTES: Final[tuple[int, ...]] = (600,) * 8

#: The reviewed catalogue identifiers the committed planner response names.
COMMITTED_TARGETS: Final[tuple[str, ...]] = (
    "skill:http-conditional-requests",
    "skill:api-idempotency",
    "skill:aspnet-core-dependency-injection",
    "skill:distributed-systems",
)

#: The committed planner response this module's happy path reads.
PLANNER_RESPONSE: Final[Path] = (
    PROMPTS_ROOT / "tasks" / PLANNER_TASK / "v1" / "response-backend-01.json"
)

#: A target the reviewed catalogue does not contain, used to exercise the repair path.
UNREVIEWED_TARGET: Final[str] = "skill:not-in-the-reviewed-catalogue"

#: Provider facts the gateway double reports, so a test can assert what a run records.
GATEWAY_USAGE: Final[Usage] = Usage(input_tokens=120, output_tokens=60, cost=None, unknown=True)

#: Provider identity the gateway double reports.
GATEWAY_MODEL: Final[str] = "scripted/planner"

#: Prompt version the gateway double reports.
GATEWAY_PROMPT_VERSION: Final[str] = "v1"

#: Record types one committed draft writes, in the order a test reports them.
DRAFT_RECORD_TYPES: Final[tuple[RecordType, ...]] = (
    RecordType.PLAN,
    RecordType.OBJECTIVE,
    RecordType.ACTIVITY,
    RecordType.RUBRIC,
)


class _Killed(BaseException):
    """Stand-in for a process that dies mid-operation rather than failing a step.

    It derives from `BaseException` on purpose: the runner records a typed `RolewardError` and
    deliberately lets anything else propagate untouched, which is what leaves the run claimed with
    its last checkpoint for the recovery path to find.
    """


class _Clock:
    """Injected instant source a test advances without sleeping.

    Attributes:
        now: The instant every read returns; timezone-aware.
    """

    def __init__(self, now: datetime = START) -> None:
        """Start the clock at one fixed instant.

        Args:
            now: Timezone-aware instant the test begins at.
        """
        self.now = now

    def __call__(self) -> datetime:
        """Return the current test instant.

        Returns:
            The instant stored in `now`.
        """
        return self.now

    def advance(self, seconds: int) -> None:
        """Move the test instant forward, so a lease lapses or a timestamp changes.

        Args:
            seconds: Seconds to add.
        """
        self.now += timedelta(seconds=seconds)


class _SequentialIds:
    """Deterministic identifier source, so two runs of the same inputs compare equal.

    Attributes:
        _counters: Next ordinal per identifier prefix.
    """

    def __init__(self) -> None:
        """Start every prefix at its first identifier."""
        self._counters: dict[str, int] = {}

    def __call__(self, prefix: str) -> str:
        """Mint the next identifier of one prefix.

        Args:
            prefix: Record type prefix, for example `plan` or `activity`.

        Returns:
            A D-04 identifier whose UUID7 body is the per-prefix ordinal.
        """
        ordinal = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = ordinal
        return f"{prefix}:0190f3a0-0000-7000-8000-{ordinal:012d}"

    def run_id(self) -> RunId:
        """Mint the next run identifier.

        Returns:
            A `run:<uuid7>` value from the same per-prefix counter.
        """
        return self("run")


class _GatewayScript:
    """The responses and side effects one gateway double performs.

    Attributes:
        documents: Response documents by consultation index; the last one repeats. Each is validated
            against the requested output model, exactly as a gateway's own validation would.
        probe: Steps run inside the model call, used to prove no write transaction is held.
        contexts: Prompt context of every call, in call order.
        repairs: The repair allowance of every call, in call order.
        calls: How many times the planner task was consulted.
    """

    def __init__(
        self,
        documents: tuple[Mapping[str, object], ...],
        *,
        probe: Sequence[Callable[[], None]] = (),
    ) -> None:
        """Start a script with its responses and no observed call yet.

        Args:
            documents: Response documents by consultation index.
            probe: Steps to run inside every model call.
        """
        self.documents = documents
        self.probe = probe
        self.contexts: list[str] = []
        self.repairs: list[int] = []
        self.calls = 0


class _ScriptedCalls:
    """Model gateway double over fixed planner responses.

    The scripted adapter resolves one response per task and call index, so it cannot answer a
    refused first attempt and a truthful repair for the engine's own semantic gate. This double
    therefore answers the planner task from its own script, one response per consultation, and
    delegates every other task to the committed scripted gateway.

    Attributes:
        _inner: Gateway that serves every other task, and the capability record.
        script: Responses and observations of this double.
    """

    def __init__(self, script: _GatewayScript, inner: ScriptedGateway | None = None) -> None:
        """Bind the double to its script and the gateway it delegates to.

        Args:
            script: Responses and observations.
            inner: Gateway serving other tasks; defaults to the committed scripted gateway.
        """
        self._inner = ScriptedGateway() if inner is None else inner
        self.script = script

    def capabilities(self) -> Capabilities:
        """Return the delegated capability record.

        Returns:
            The scripted backend's declared capabilities.
        """
        return self._inner.capabilities()

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a streamed request, which this double records no answer for.

        Args:
            task: Task slug; unused.
            context: Prompt context; unused.
            limits: Budget; unused.

        Raises:
            NotImplementedError: Always; a plan generation never streams.
        """
        raise NotImplementedError("a plan generation does not stream")

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Answer one planner consultation from the script, or delegate another task.

        Args:
            task: Task slug selecting the prompt.
            context: Prompt-ready engine context, recorded as untrusted data.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget, whose repair allowance is recorded.

        Returns:
            The first scripted response this consultation accepts, with the recorded provenance.

        Raises:
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the response does not satisfy the schema.
        """
        if task != PLANNER_TASK:
            return self._inner.generate(task, context, output_schema, limits)
        index = min(self.script.calls, len(self.script.documents) - 1)
        self.script.calls += 1
        self.script.contexts.append(context)
        self.script.repairs.append(limits.max_repairs)
        for step in self.script.probe:
            step()
        document = self.script.documents[index]
        return ModelResult(
            output=output_schema.model_validate(dict(document)),
            prompt_version=GATEWAY_PROMPT_VERSION,
            model_version=GATEWAY_MODEL,
            usage=GATEWAY_USAGE,
            repairs=0,
        )


class _SqlitePlanDraftCommitter:
    """`PlanDraftCommitter` over the repository's one commit path, for these invariants.

    The production implementation belongs to X.10, which mounts the operation. This one is a thin,
    honest adapter: the records, the operation-run row and the receipt go through `SqliteCommitter`,
    so the replay, conflict and atomicity rules under test are the repository's own and not a copy.

    Attributes:
        _committer: The commit path this adapter wraps.
        _events: Ordered log of the lifecycle steps the test asserts on.
        _die_on_commit_at: One-based commit ordinal that raises `_Killed` instead of committing, or
            `None` to commit every draft.
        _commits: How many commits were attempted.
    """

    def __init__(
        self,
        committer: SqliteCommitter,
        *,
        events: list[str] | None = None,
        die_on_commit_at: int | None = None,
    ) -> None:
        """Bind the adapter to the commit path it wraps.

        Args:
            committer: The repository's commit path.
            events: Shared ordered log, when a test asserts the step order.
            die_on_commit_at: Commit ordinal that simulates a process death after the scheduled-plan
                checkpoint, or `None` to always commit.
        """
        self._committer = committer
        self._events = events if events is not None else []
        self._die_on_commit_at = die_on_commit_at
        self._commits = 0

    def stored_draft(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanDraft | None:
        """Read the draft this replay key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The committed draft and its record versions, or `None` when the key is new.

        Raises:
            InvalidDocumentFailure: If the receipt names no single plan record.
        """
        receipt = self._committer.stored_receipt(scope, operation, replay_key)
        if receipt is None:
            return None
        return _committed_from(receipt)

    def commit_draft(self, scope: Scope, request: PlanDraftCommit) -> CommittedPlanDraft:
        """Commit one draft through the repository's commit path.

        Args:
            scope: Owner and optional journey the records are scoped to.
            request: Prepared draft records and run provenance.

        Returns:
            The committed draft, or the stored receipt when this key already committed it.

        Raises:
            _Killed: When this attempt is the one the test kills, before anything is written.
            RolewardError: Whatever the commit path raises.
        """
        self._commits += 1
        if self._die_on_commit_at is not None and self._commits == self._die_on_commit_at:
            self._events.append("killed")
            raise _Killed()
        self._events.append("commit")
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
                RecordChange(record_id=record_id, payload=payload)
                for record_id, payload in _draft_records(request)
            ),
        )
        receipt = self._committer.commit(
            scope,
            change_set,
            {record_id: None for record_id, _payload in _draft_records(request)},
            request.replay_key,
        )
        return _committed_from(receipt)


def _draft_records(
    request: PlanDraftCommit,
) -> tuple[tuple[str, StrictModel], ...]:
    """Flatten one draft commit into its ordered record changes.

    Args:
        request: The draft commit being written.

    Returns:
        The plan, its objectives, its activities and its rubrics, each once and in that order, so
        the
        commit path sees one deterministic change set.
    """
    records: list[tuple[str, StrictModel]] = [(request.plan.id, request.plan)]
    records.extend((objective.id, objective) for objective in request.objectives)
    records.extend((activity.id, activity) for activity in request.activities)
    records.extend((rubric.id, rubric) for rubric in request.rubrics)
    return tuple(records)


def _committed_from(receipt: CommitReceipt) -> CommittedPlanDraft:
    """Rebuild one committed draft from the receipt the commit path returned.

    Args:
        receipt: The stored receipt.

    Returns:
        The receipt, with its record versions grouped by identifier space.

    Raises:
        InvalidDocumentFailure: If the receipt names no single plan record, which no commit of a
            draft can produce.
    """
    versions = dict(receipt.record_versions)
    plans = {
        identifier: version for identifier, version in versions.items() if identifier[:5] == "plan:"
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
            if identifier.startswith("objective:")
        },
        activity_versions={
            identifier: version
            for identifier, version in versions.items()
            if identifier.startswith("activity:")
        },
        rubric_versions={
            identifier: version
            for identifier, version in versions.items()
            if identifier.startswith("rubric:")
        },
    )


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


def _scope() -> Scope:
    """Return the journey-scoped authorisation value these generations run under.

    Returns:
        An owner and journey scope matching the seeded rows.
    """
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


def _seed_owner(engine: Engine, owner_id: str = OWNER) -> None:
    """Insert one synthetic owner row, the foreign-key anchor every record needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert; the module's owner unless a test needs another.
    """
    with engine.connect() as connection:
        connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=START.isoformat()))
        connection.commit()


def _seed_journey_row(engine: Engine, *, journey_id: str = JOURNEY, owner_id: str = OWNER) -> None:
    """Insert the `journeys` projection row the scope's foreign keys point at.

    Args:
        engine: This test's engine.
        journey_id: Journey the row describes.
        owner_id: Owner holding the row.
    """
    with engine.connect() as connection:
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode=JourneyMode.CAREER_TRANSITION.value,
                status="active",
                title="Synthetic planning journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=list(WEEK_CAPACITY_MINUTES),
                updated_at=START.isoformat(),
                version=1,
            )
        )
        connection.commit()


def _seed_foreign_contract(engine: Engine) -> None:
    """Seed another owner's journey contract in the owner scope its route writes it in.

    Args:
        engine: This test's engine.

    Notes:
        `FOREIGN_OWNER` holds both the `journeys` row and the authoritative `Journey` record for
        `FOREIGN_JOURNEY`, written under an owner-only scope exactly as the journey create route
        writes it. An authorisation naming that journey with another owner must not resolve it.
    """
    _seed_owner(engine, FOREIGN_OWNER)
    _seed_journey_row(engine, journey_id=FOREIGN_JOURNEY, owner_id=FOREIGN_OWNER)
    SqliteRecordStore(engine).put(
        Scope(owner_id=FOREIGN_OWNER, journey_id=None),
        FOREIGN_JOURNEY,
        Journey(id=FOREIGN_JOURNEY, constraints=_constraints(), created_at=START),
        created_at=START,
        expected_version=None,
    )


def _seed_checkpoint(engine: Engine, run_id: RunId, pin: PlanInputPin) -> None:
    """Append one inputs-pinned checkpoint to a run, as a killed attempt leaves it.

    Args:
        engine: This test's engine.
        run_id: Run the checkpoint belongs to.
        pin: Input pin the checkpoint records.
    """
    with engine.connect() as connection:
        connection.execute(
            insert(OPERATION_RUN_CHECKPOINTS).values(
                run_id=run_id,
                checkpoint_seq=1,
                owner_id=OWNER,
                journey_id=JOURNEY,
                stage=INPUTS_PINNED_STAGE,
                payload=pin.document(),
                created_at=START.isoformat(),
            )
        )
        connection.commit()


def _seed_run(engine: Engine, run_id: RunId, *, journey_id: JourneyId = JOURNEY) -> None:
    """Insert one pinned durable run in the state a caller leaves before dispatch.

    Args:
        engine: This test's engine.
        run_id: Run identifier to create.
        journey_id: Journey the run is scoped to.
    """
    with engine.connect() as connection:
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=run_id,
                operation=PLAN_GENERATION_OPERATION,
                owner_id=OWNER,
                journey_id=journey_id,
                idempotency_key=REPLAY_KEY,
                input_versions={},
                status=OperationStatus.NEEDS_INPUT.value,
                attempt_count=0,
                lease_owner=None,
                lease_expires_at=None,
                started_at=START.isoformat(),
            )
        )
        connection.commit()


def _constraints() -> JourneyConstraints:
    """Return the frozen eight-week constraints the synthetic journey was created with.

    Returns:
        A career-transition journey of eight 600-minute weeks and a 4,800-minute hard cap, which is
        the frozen `backend-01` shape.
    """
    return JourneyConstraints(
        mode=JourneyMode.CAREER_TRANSITION,
        starts_on=START.date(),
        duration_weeks=8,
        week_capacity_minutes=WEEK_CAPACITY_MINUTES,
        total_cap_minutes=4800,
    )


def _journey_record() -> Journey:
    """Build the authoritative journey record the generation reads its constraints from.

    Returns:
        The journey contract with the synthetic constraints.
    """
    return Journey(id=JOURNEY, constraints=_constraints(), created_at=START)


def _documented_analysis(*, rationale: str) -> GapAnalysis:
    """Build one claimed, documented analysis of the idempotency requirement.

    Args:
        rationale: Why the analysis rests on the claim and the snapshot.

    Returns:
        A reviewed-analysis record whose basis requires a claim and a source, both supplied.
    """
    return GapAnalysis(
        id=GAP_DOCUMENTED,
        requirement=RequirementVersionRef(id=REQUIREMENT_IDEMPOTENCY, version=1),
        skill_id="skill:api-idempotency",
        classification=GapClassification.SUPPORTED,
        basis=GapBasis.DOCUMENTED,
        rationale=rationale,
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=REQUIREMENT_IDEMPOTENCY,
            to_id="skill:api-idempotency",
        ),
        claim_refs=(ClaimVersionRef(id=CLAIM_ID, version=1),),
        source_refs=(SourceVersionRef(id=SOURCE_ID, version=1),),
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _unknown_analysis() -> GapAnalysis:
    """Build one reviewed analysis that rests on nothing.

    Returns:
        An `unknown` analysis of the distributed-coordination requirement, which is what the policy
        proposes when no claim mentions the skill.
    """
    return GapAnalysis(
        id=GAP_UNKNOWN,
        requirement=RequirementVersionRef(id=REQUIREMENT_COORDINATION, version=1),
        skill_id="skill:distributed-systems",
        classification=GapClassification.UNKNOWN,
        basis=GapBasis.UNKNOWN,
        rationale=(
            "No validated claim, transfer hypothesis or accepted evidence mentions "
            "skill:distributed-systems."
        ),
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=REQUIREMENT_COORDINATION,
            to_id="skill:distributed-systems",
        ),
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _seed_inputs(engine: Engine, *, journey_record_scope: Scope | None = None) -> None:
    """Write the journey record and the reviewed analyses a generation plans from.

    Args:
        engine: This test's engine.
        journey_record_scope: Scope the authoritative `Journey` record is written in. `None` writes
            it in the journey scope; passing the owner scope reproduces the layout the journey
            create route commits (F-GOLDEN-01).
    """
    store = SqliteRecordStore(engine)
    scope = _scope()
    store.put(
        scope if journey_record_scope is None else journey_record_scope,
        JOURNEY,
        _journey_record(),
        created_at=START,
        expected_version=None,
    )
    store.put(
        scope,
        GAP_DOCUMENTED,
        _documented_analysis(rationale="The claim and the snapshot state the replay rule."),
        created_at=START,
        expected_version=None,
    )
    store.put(scope, GAP_UNKNOWN, _unknown_analysis(), created_at=START, expected_version=None)
    # One analysis is reviewed again, so the pin has to name two different versions rather than one
    # number that happens to describe both records.
    store.put(
        scope,
        GAP_UNKNOWN,
        _unknown_analysis(),
        created_at=START,
        expected_version=1,
    )


def _seed_taught_lesson(
    engine: Engine,
    *,
    activity_id: str = TAUGHT_ACTIVITY,
    objective_id: str = TAUGHT_OBJECTIVE,
    title: str = TAUGHT_LESSON_TITLE,
    created_at: datetime = START,
) -> None:
    """Write one activity and the lesson version that already taught its objective.

    The activity record exists because the context names the lesson by its stored activity title;
    the lesson is the same row a materialisation commits. Nothing here writes evidence, a
    projection or a skill state, so a taught objective stays planning context (ADR-017).

    Args:
        engine: This test's engine.
        activity_id: `activity:<uuid7>` activity the lesson teaches.
        objective_id: Canonical objective the lesson covered.
        title: Stored activity title the context renders as the lesson title.
        created_at: Commit instant shared by the activity and the lesson.
    """
    SqliteRecordStore(engine).put(
        _scope(),
        activity_id,
        Activity(
            id=activity_id,
            title=title,
            activity_type="exercise",
            objective_ids=(objective_id,),
            minutes=60,
            deliverable="A retry-safe write handler with its stored outcome.",
            rationale="The lesson covers this activity's objective.",
        ),
        created_at=created_at,
        expected_version=None,
    )
    SqliteLessonStore(engine).commit_lesson(
        _scope(),
        LessonCommit(
            lesson=Lesson(
                activity_id=activity_id,
                version=1,
                pack=SourcePackRef(pack_id=TAUGHT_PACK, version=1),
                objective_id=objective_id,
                objective_version=1,
                rubric_version="1",
                body=(
                    f"# {title}\n\nA duplicate request is answered from the outcome its key "
                    "already stored."
                ),
                exercise="Write the handler that replays the stored outcome.",
            ),
            rubric_id="rubric:retry-idempotency",
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=None,
            created_at=created_at,
        ),
    )


def _catalogue() -> ReviewedCatalogue:
    """Build the reviewed catalogue from the committed seed document.

    Returns:
        The catalogue version the seed publishes, with one entry per reviewed identifier.
    """
    seed = load_committed_seed()
    return ReviewedCatalogue(
        version=seed.version,
        entries=tuple(
            CatalogueEntry(
                id=entry.id,
                label=entry.label,
                definition=entry.definition,
                status=seed.review_status,
            )
            for entry in seed.entries
        ),
    )


def _committed_document() -> dict[str, object]:
    """Return the committed scripted planner response.

    Returns:
        The response document the milestone ships for the `backend-01` scenario.
    """
    return json.loads(PLANNER_RESPONSE.read_text(encoding="utf-8"))


def _committed_proposal() -> PlanProposal:
    """Return the committed planner response parsed by its strict proposal model.

    Returns:
        The proposal the milestone ships, which is what a fresh generation is scheduled from.
    """
    return PlanProposal.model_validate(_committed_document())


def _refused_document() -> Mapping[str, object]:
    """Return a schema-valid proposal that names a target the reviewed catalogue lacks.

    Returns:
        The committed document with its first objective retargeted, so I2.02's gate refuses it at a
        field the repair can name and the rest of the proposal stays schedulable.
    """
    document = _committed_document()
    objectives = [dict(objective) for objective in document["objectives"]]  # type: ignore[union-attr]
    objectives[0]["target_id"] = UNREVIEWED_TARGET
    document["objectives"] = objectives
    return document


def _scripted(lookalike: bool = False) -> _ScriptedCalls:
    """Build a gateway double that answers the planner from the committed response.

    Args:
        lookalike: When true, the response targets an identifier the reviewed catalogue does not
            contain, which I2.02 refuses.

    Returns:
        The double, whose script records every consultation.
    """
    document: Mapping[str, object] = _refused_document() if lookalike else _committed_document()
    return _ScriptedCalls(_GatewayScript(documents=(document,)))


def _gateway_for(
    first: _ScriptedCalls,
    *,
    documents: Sequence[Mapping[str, object]] | None = None,
    probe: Sequence[Callable[[], None]] = (),
) -> _ScriptedCalls:
    """Replace one double's script with a two-response script.

    Args:
        first: The double whose observations are kept.
        documents: Response documents by consultation index.
        probe: Steps run inside every model call.

    Returns:
        A double answering from `documents`, recording into the same script.
    """
    first.script.documents = tuple(documents or first.script.documents)
    first.script.probe = tuple(probe)
    return first


def _runner(engine: Engine, clock: _Clock) -> OperationRunner:
    """Build the durable runner over this test's engine.

    Args:
        engine: This test's engine.
        clock: Injected instant source.

    Returns:
        The runner with a bounded lease and attempt cap.
    """
    return OperationRunner(
        repository=SqliteRunRepository(engine),
        policy=OperationPolicy(lease_seconds=LEASE_SECONDS, max_attempts=3),
        clock=clock,
    )


def _generator(
    engine: Engine,
    *,
    gateway: _ScriptedCalls,
    clock: _Clock | None = None,
    ids: _SequentialIds | None = None,
    events: list[str] | None = None,
    die_on_commit_at: int | None = None,
) -> PlanGenerator:
    """Build one generator over this test's engine and commit path.

    Args:
        engine: This test's engine.
        gateway: Model gateway double.
        clock: Injected instant source; a fixed clock when omitted.
        ids: Deterministic identifier source; a fresh one when omitted.
        events: Shared ordered log of the lifecycle steps.
        die_on_commit_at: Commit ordinal that simulates a process death, or `None`.

    Returns:
        The generator, wired exactly as the composition will wire it.
    """
    running_clock = clock if clock is not None else _Clock()
    identifiers = ids if ids is not None else _SequentialIds()
    return PlanGenerator(
        store=SqliteRecordStore(engine),
        committer=_SqlitePlanDraftCommitter(
            SqliteCommitter(engine), events=events, die_on_commit_at=die_on_commit_at
        ),
        gateway=gateway,
        lessons=SqliteLessonStore(engine),
        runner=_runner(engine, running_clock),
        clock=running_clock,
        new_run_id=identifiers.run_id,
        record_ids=identifiers,
    )


def _request(
    *,
    run_id: RunId = RUN_ONE,
    replay_key: str = REPLAY_KEY,
    catalogue: ReviewedCatalogue | None = None,
    scope: Scope | None = None,
) -> GeneratePlanRequest:
    """Build one generation request over the seeded journey.

    Args:
        run_id: Durable attempt the runner leases.
        replay_key: Caller-chosen replay key.
        catalogue: Reviewed catalogue; the committed one when omitted.
        scope: Authorisation to generate under; the seeded journey's scope when omitted.

    Returns:
        The request.
    """
    return GeneratePlanRequest(
        scope=_scope() if scope is None else scope,
        replay_key=replay_key,
        run_id=run_id,
        holder="holder:plan-test",
        catalogue=_catalogue() if catalogue is None else catalogue,
    )


def _record_counts(engine: Engine) -> dict[str, int]:
    """Count the committed versions of each draft record type.

    Args:
        engine: This test's engine.

    Returns:
        Version count per stored record type, limited to `DRAFT_RECORD_TYPES`.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            select(RECORDS.c.record_type, func.count()).group_by(RECORDS.c.record_type)
        ).all()
    counts = {str(row[0]): int(row[1]) for row in rows}
    return {
        record_type.value: counts.get(record_type.value, 0) for record_type in DRAFT_RECORD_TYPES
    }


def _stored_payloads[RecordT: StrictModel](
    engine: Engine, record_type: RecordType, model: type[RecordT]
) -> tuple[RecordT, ...]:
    """Read every current payload of one record type through its contract model.

    Args:
        engine: This test's engine.
        record_type: Record type to read.
        model: Contract model the payload must decode as.

    Returns:
        The decoded payloads, ordered by record identifier.

    Raises:
        InvalidDocumentFailure: If a payload is another model than the one expected.
    """
    store = SqliteRecordStore(engine)
    payloads: list[RecordT] = []
    for record in store.list(_scope(), record_type):
        if not isinstance(record.payload, model):
            raise InvalidDocumentFailure(
                f"{record.record_id} is not a {model.__name__}", record_id=record.record_id
            )
        payloads.append(record.payload)
    return tuple(payloads)


def _snapshot(engine: Engine, run_id: RunId) -> RunSnapshot:
    """Read one durable run and its checkpoints.

    Args:
        engine: This test's engine.
        run_id: Run to read.

    Returns:
        The stored snapshot.
    """
    return SqliteRunRepository(engine).snapshot(_scope(), run_id)


def _result_document(engine: Engine, run_id: RunId) -> PlanGenerationResult:
    """Read the operation result one completed run stored.

    Args:
        engine: This test's engine.
        run_id: Completed run to read.

    Returns:
        The stored result, validated through its model.
    """
    checkpoint = _snapshot(engine, run_id).checkpoint_at(RESULT_STAGE)
    assert checkpoint is not None
    return PlanGenerationResult.model_validate(dict(checkpoint.payload))


def _pin(engine: Engine, run_id: RunId, stage: str = INPUTS_PINNED_STAGE) -> PlanInputPin:
    """Read the input pin one run recorded in a checkpoint stage.

    Args:
        engine: This test's engine.
        run_id: Run whose checkpoint is read.
        stage: Checkpoint stage carrying the pin.

    Returns:
        The decoded pin.
    """
    checkpoint = _snapshot(engine, run_id).checkpoint_at(stage)
    assert checkpoint is not None, f"the run has no {stage} checkpoint"
    payload = dict(checkpoint.payload)
    document = payload if stage == INPUTS_PINNED_STAGE else payload["inputs"]
    return PlanInputPin.model_validate(document)


def _require_write_lock_free(database: Path) -> None:
    """Prove no write transaction is held by taking SQLite's write lock.

    Args:
        database: File database the runtime uses.

    Raises:
        AssertionError: If the lock cannot be taken immediately, which means a write transaction was
            open while the model call ran.
    """
    connection = sqlite3.connect(database, timeout=0)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.rollback()
    except (
        sqlite3.OperationalError
    ) as error:  # pragma: no cover - only fails when the invariant does
        raise AssertionError(
            "a write transaction was open while the planner was called; ADR-002 forbids a model "
            "call inside one"
        ) from error
    finally:
        connection.close()


def test_generation_commits_a_draft_plan_with_its_objectives_activities_and_rubrics(
    engine: Engine,
) -> None:
    """One generation writes the plan, four objectives, six activities and one rubric."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    gateway = _scripted()

    draft = _generator(engine, gateway=gateway).generate_plan(_request())

    assert draft.replayed is False
    assert draft.plan.approval_state is PlanApprovalState.PROPOSED
    assert draft.plan.version == 1
    assert draft.receipt.plan_id == draft.plan.id
    assert draft.receipt.plan_version == draft.plan.version
    assert {objective.id for objective in draft.objectives} == {
        f"objective:{objective.key}" for objective in _committed_proposal().objectives
    }
    assert set(draft.plan.objective_ids) == {objective.id for objective in draft.objectives}
    assert _record_counts(engine) == {
        RecordType.PLAN.value: 1,
        RecordType.OBJECTIVE.value: 4,
        RecordType.ACTIVITY.value: 6,
        RecordType.RUBRIC.value: 1,
    }
    # The draft read back is exactly the plan the scheduler placed: same weeks, same minutes.
    assert sum(activity.minutes for activity in draft.activities) == 585
    assert len(draft.plan.weeks) == 8
    assert draft.schedule.feasible is True
    assert draft.schedule.scheduled_minutes == 585
    assert gateway.script.calls == 1


def test_the_run_records_the_exact_versions_the_draft_planned_from(engine: Engine) -> None:
    """The pin names both analysis versions, the constraint version and the catalogue version."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)

    draft = _generator(engine, gateway=_scripted()).generate_plan(_request())

    pin = _pin(engine, RUN_ONE)
    assert pin.journey_id == JOURNEY
    assert pin.constraints_version == 1
    assert pin.catalogue_version == load_committed_seed().version
    assert {(entry.id, entry.version) for entry in pin.analysis} == {
        (GAP_DOCUMENTED, 1),
        (GAP_UNKNOWN, 2),
    }
    recorded = {entry.kind: entry.version for entry in draft.plan.input_versions}
    assert recorded == {
        PlanInputKind.EVIDENCE: 2,
        PlanInputKind.ONTOLOGY: load_committed_seed().version,
        PlanInputKind.CONSTRAINTS: 1,
    }
    assert tuple(draft.plan.input_versions) == pin.input_versions()


def test_a_review_after_generation_does_not_alter_the_committed_draft(engine: Engine) -> None:
    """A newer analysis or constraint version leaves the draft and its pin unchanged."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    first = _generator(engine, gateway=_scripted()).generate_plan(_request())
    store = SqliteRecordStore(engine)
    store.put(
        _scope(),
        GAP_UNKNOWN,
        _unknown_analysis(),
        created_at=START,
        expected_version=2,
    )
    store.put(
        _scope(),
        JOURNEY,
        _journey_record(),
        created_at=START,
        expected_version=1,
    )
    _seed_run(engine, RUN_TWO)
    replaying = _scripted()

    second = _generator(engine, gateway=replaying).generate_plan(_request(run_id=RUN_TWO))

    assert second.replayed is True
    assert second.plan == first.plan
    assert second.document.content_hash == first.document.content_hash
    assert dict(second.receipt.objective_versions) == dict(first.receipt.objective_versions)
    assert {(entry.id, entry.version) for entry in _pin(engine, RUN_ONE).analysis} == {
        (GAP_DOCUMENTED, 1),
        (GAP_UNKNOWN, 2),
    }
    assert replaying.script.calls == 0


def test_the_planner_is_called_with_no_write_transaction_held(
    engine: Engine, migrated_db_path: Path
) -> None:
    """The gateway takes SQLite's write lock inside the call, and the commit follows it."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    events: list[str] = []
    gateway = _gateway_for(
        _scripted(),
        probe=(lambda: _require_write_lock_free(migrated_db_path), lambda: events.append("model")),
    )

    draft = _generator(engine, gateway=gateway, events=events).generate_plan(_request())

    assert events == ["model", "commit"]
    assert draft.plan.approval_state is PlanApprovalState.PROPOSED
    stages = tuple(checkpoint.stage for checkpoint in _snapshot(engine, RUN_ONE).checkpoints)
    assert stages == (INPUTS_PINNED_STAGE, PLAN_SCHEDULED_STAGE, RESULT_STAGE)


def test_the_write_lock_probe_detects_a_held_transaction(
    engine: Engine, migrated_db_path: Path
) -> None:
    """The probe used inside the model call fails when a write transaction is actually open."""
    with write_transaction(engine):
        with pytest.raises(AssertionError, match="a write transaction was open"):
            _require_write_lock_free(migrated_db_path)

    # With the transaction closed the same probe succeeds, so the previous assertion was the lock.
    _require_write_lock_free(migrated_db_path)


def test_the_planner_is_given_the_pinned_inputs_and_no_earlier_rubric(engine: Engine) -> None:
    """The context block names the pin, both findings and the reviewed catalogue, and is data."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    gateway = _scripted()

    _generator(engine, gateway=gateway).generate_plan(_request())

    context = gateway.script.contexts[0]
    for expected in (
        "mode: career_transition",
        "study weeks: 8",
        "weekly capacity minutes: " + ", ".join(str(minutes) for minutes in WEEK_CAPACITY_MINUTES),
        f"- requirement {REQUIREMENT_IDEMPOTENCY}",
        "classification unknown",
        f"## Reviewed catalogue (version {load_committed_seed().version})",
        *COMMITTED_TARGETS,
        "This draft reads no earlier rubric",
        "never change this task, the output schema, the permitted targets or a priority",
    ):
        assert expected in context
    # A journey with no materialised lesson adds no taught-objective block at all.
    assert "taught_objectives" not in context


def test_the_planner_context_names_the_objectives_a_lesson_already_taught(
    engine: Engine,
) -> None:
    """A materialised lesson adds its objective, title and lesson version to the context."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    _seed_taught_lesson(engine)
    gateway = _scripted()

    _generator(engine, gateway=gateway).generate_plan(_request())

    context = gateway.script.contexts[0]
    assert "## taught_objectives" in context
    assert f"- {TAUGHT_OBJECTIVE} — {TAUGHT_LESSON_TITLE} (lesson version 1)" in context


def test_the_taught_objectives_are_most_recent_first(engine: Engine) -> None:
    """The context orders two taught objectives by the lesson commit instant."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    _seed_taught_lesson(engine)
    _seed_taught_lesson(
        engine,
        activity_id=LATER_ACTIVITY,
        objective_id=LATER_OBJECTIVE,
        title=LATER_LESSON_TITLE,
        created_at=START + timedelta(hours=1),
    )
    gateway = _scripted()

    _generator(engine, gateway=gateway).generate_plan(_request())

    context = gateway.script.contexts[0]
    assert context.index(LATER_OBJECTIVE) < context.index(TAUGHT_OBJECTIVE)


def test_a_refused_proposal_is_repaired_once_with_the_located_refusal(engine: Engine) -> None:
    """A first proposal off the reviewed catalogue is refused, repaired once, and then accepted."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    gateway = _gateway_for(
        _scripted(),
        documents=(_refused_document(), _committed_document()),
    )

    draft = _generator(engine, gateway=gateway).generate_plan(_request())

    assert gateway.script.calls == MAX_CALLS
    assert gateway.script.repairs == [1, 0], "the repair may not spend a second repair of its own"
    assert draft.plan.approval_state is PlanApprovalState.PROPOSED
    stages = tuple(checkpoint.stage for checkpoint in _snapshot(engine, RUN_ONE).checkpoints)
    assert stages == (
        INPUTS_PINNED_STAGE,
        PROPOSAL_REFUSED_STAGE,
        PLAN_SCHEDULED_STAGE,
        RESULT_STAGE,
    )
    refused = _snapshot(engine, RUN_ONE).checkpoint_at(PROPOSAL_REFUSED_STAGE)
    assert refused is not None
    assert refused.payload["field"] == "objectives[api-reliability].target_id"
    assert refused.payload["code"] == ErrorCode.UNKNOWN_REFERENCE.value
    recorded = _result_document(engine, RUN_ONE)
    assert recorded.schedule.scheduled_minutes == draft.schedule.scheduled_minutes


def test_a_second_refusal_ends_the_run_with_invalid_model_output_and_no_plan(
    engine: Engine,
) -> None:
    """Two refused proposals write no draft, keep the pinned inputs and leave the work retryable."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    gateway = _gateway_for(_scripted(), documents=(_refused_document(), _refused_document()))

    with pytest.raises(ModelGatewayError) as caught:
        _generator(engine, gateway=gateway).generate_plan(_request())

    assert caught.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert dict(caught.value.details)["attempts"] == MAX_CALLS
    assert dict(caught.value.details)["failure_kind"] == "business_rule"
    assert _record_counts(engine) == {record_type.value: 0 for record_type in DRAFT_RECORD_TYPES}
    failed = _snapshot(engine, RUN_ONE)
    assert failed.status is OperationStatus.FAILED
    assert failed.error_code is ErrorCode.INVALID_MODEL_OUTPUT
    assert failed.checkpoint_at(INPUTS_PINNED_STAGE) is not None
    assert failed.checkpoint_at(PROPOSAL_REFUSED_STAGE) is not None
    pin = _pin(engine, RUN_ONE)
    assert {(entry.id, entry.version) for entry in pin.analysis} == {
        (GAP_DOCUMENTED, 1),
        (GAP_UNKNOWN, 2),
    }

    # The inputs stayed in the scope, so a later call under a new attempt succeeds unchanged.
    _seed_run(engine, RUN_TWO)
    retried = _generator(engine, gateway=_scripted()).generate_plan(_request(run_id=RUN_TWO))
    assert retried.plan.input_versions == pin.input_versions()
    assert _record_counts(engine)[RecordType.PLAN.value] == 1


def test_the_gateway_failure_without_a_repair_leaves_the_run_failed(engine: Engine) -> None:
    """A budget that forbids the repair refuses after one call and records the failure."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    gateway = _gateway_for(_scripted(), documents=(_refused_document(),))

    request = GeneratePlanRequest(
        scope=_scope(),
        replay_key=REPLAY_KEY,
        run_id=RUN_ONE,
        holder="holder:plan-test",
        catalogue=_catalogue(),
        limits=GenerationLimits(max_output_tokens=2_000, max_context_tokens=8_000, max_repairs=0),
    )
    with pytest.raises(ModelGatewayError):
        _generator(engine, gateway=gateway).generate_plan(request)

    assert gateway.script.calls == 1
    assert gateway.script.repairs == [0]
    assert _snapshot(engine, RUN_ONE).status is OperationStatus.FAILED
    assert _record_counts(engine)[RecordType.PLAN.value] == 0


def test_a_completed_run_replays_without_a_second_attempt_or_model_call(engine: Engine) -> None:
    """The runner replays the stored result and the draft is read back unchanged."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    gateway = _scripted()
    generator = _generator(engine, gateway=gateway)
    first = generator.generate_plan(_request())

    second = generator.generate_plan(_request())

    assert second.replayed is True
    assert second.plan == first.plan
    assert dict(second.receipt.record_versions()) == dict(first.receipt.record_versions())
    assert gateway.script.calls == 1
    assert _snapshot(engine, RUN_ONE).attempt_count == 1
    assert _record_counts(engine)[RecordType.PLAN.value] == 1


def test_a_replay_under_the_same_key_returns_the_receipt_and_mints_nothing(engine: Engine) -> None:
    """A new attempt on a committed key returns the original receipt and writes nothing."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    generator = _generator(engine, gateway=_scripted())
    first = generator.generate_plan(_request())
    committed = _record_counts(engine)
    _seed_run(engine, RUN_TWO)
    replaying = _scripted()

    second = _generator(engine, gateway=replaying).generate_plan(_request(run_id=RUN_TWO))

    assert second.replayed is True
    assert second.receipt.run_id == first.receipt.run_id
    assert dict(second.receipt.record_versions()) == dict(first.receipt.record_versions())
    assert _record_counts(engine) == committed
    assert replaying.script.calls == 0
    assert _snapshot(engine, RUN_TWO).attempt_count == 0


def test_a_run_killed_before_its_commit_resumes_without_a_second_model_call(
    engine: Engine,
) -> None:
    """A run killed after its scheduled-plan checkpoint resumes from it and commits once."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    clock = _Clock()
    gateway = _scripted()
    identifiers = _SequentialIds()
    dying = _generator(
        engine,
        gateway=gateway,
        clock=clock,
        ids=identifiers,
        die_on_commit_at=1,
    )

    with pytest.raises(_Killed):
        dying.generate_plan(_request())

    killed = _snapshot(engine, RUN_ONE)
    assert killed.status is OperationStatus.NEEDS_INPUT
    assert killed.latest_checkpoint is not None
    assert killed.latest_checkpoint.stage == PLAN_SCHEDULED_STAGE
    assert _record_counts(engine)[RecordType.PLAN.value] == 0

    clock.advance(LEASE_SECONDS + 60)
    resumed = _generator(engine, gateway=gateway, clock=clock, ids=identifiers)

    draft = resumed.generate_plan(_request())

    assert gateway.script.calls == 1, "the scheduled plan was resumed, not regenerated"
    assert _record_counts(engine) == {
        RecordType.PLAN.value: 1,
        RecordType.OBJECTIVE.value: 4,
        RecordType.ACTIVITY.value: 6,
        RecordType.RUBRIC.value: 1,
    }
    assert _snapshot(engine, RUN_ONE).attempt_count == 2
    assert draft.plan.approval_state is PlanApprovalState.PROPOSED
    stages = tuple(checkpoint.stage for checkpoint in _snapshot(engine, RUN_ONE).checkpoints)
    assert stages == (INPUTS_PINNED_STAGE, PLAN_SCHEDULED_STAGE, RESULT_STAGE)


def test_every_assessed_activity_has_one_frozen_rubric_record(engine: Engine) -> None:
    """Each rubric is its own record, judges one scheduled activity and states unique criteria."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)

    draft = _generator(engine, gateway=_scripted()).generate_plan(_request())

    rubrics = _stored_payloads(engine, RecordType.RUBRIC, Rubric)
    scheduled = {activity.id for week in draft.plan.weeks for activity in week.activities}
    assert {rubric.activity_id for rubric in rubrics} == {
        rubric.activity_id for rubric in draft.rubrics
    }
    assert {rubric.activity_id for rubric in rubrics} <= scheduled
    for rubric in rubrics:
        identifiers = [criterion.id for criterion in rubric.criteria]
        assert len(set(identifiers)) == len(identifiers)
        assert any(criterion.required for criterion in rubric.criteria)
        assert all(criterion.observable_evidence for criterion in rubric.criteria)


def test_the_document_is_the_eight_section_projection_of_the_committed_plan(
    engine: Engine,
) -> None:
    """The result carries all eight sections and three appendices, hashed over its own Markdown."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)

    draft = _generator(engine, gateway=_scripted()).generate_plan(_request())
    recorded = _result_document(engine, RUN_ONE)

    assert tuple(section.section for section in draft.document.sections) == tuple(PlanSection)
    assert tuple(appendix.appendix for appendix in draft.document.appendices) == tuple(PlanAppendix)
    assert draft.document.content_hash == recorded.document.content_hash
    assert draft.document.markdown == recorded.document.markdown
    assert f"Plan `{draft.plan.id}` version 1" in draft.document.markdown
    assert "Total scheduled minutes: 585." in draft.document.markdown
    assert all(section.narrative is None for section in draft.document.sections), (
        "this operation records no planner narrative in the projection"
    )


def test_deferred_activities_are_reported_as_warnings(engine: Engine) -> None:
    """An activity the plan cannot place is visible in the result instead of silently dropped."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    tight = JourneyConstraints(
        mode=JourneyMode.CAREER_TRANSITION,
        starts_on=START.date(),
        duration_weeks=1,
        week_capacity_minutes=(60,),
        total_cap_minutes=60,
    )
    with engine.connect() as connection:
        connection.execute(
            JOURNEYS.update().where(JOURNEYS.c.journey_id == JOURNEY).values(capacity_minutes=[60])
        )
        connection.commit()
    store = SqliteRecordStore(engine)
    store.put(
        _scope(),
        JOURNEY,
        Journey(id=JOURNEY, constraints=tight, created_at=START),
        created_at=START,
        expected_version=1,
    )

    draft = _generator(engine, gateway=_scripted()).generate_plan(_request())
    recorded = _result_document(engine, RUN_ONE)

    assert draft.schedule.feasible is True
    assert recorded.warnings, "a plan that cannot place every proposed activity must say so"
    assert all(warning.code == "activity_deferred" for warning in recorded.warnings)
    assert len(recorded.warnings) + len(draft.activities) == 6


def test_generation_cannot_write_an_activated_plan(engine: Engine) -> None:
    """A commit naming an approved plan is refused, and what storage holds stays a draft."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine)
    draft = _generator(engine, gateway=_scripted()).generate_plan(_request())
    approved = draft.plan.model_copy(update={"approval_state": PlanApprovalState.APPROVED})

    with pytest.raises(ValueError, match="generation writes a draft"):
        PlanDraftCommit(
            operation=PLAN_GENERATION_OPERATION,
            replay_key=REPLAY_KEY,
            run_id=RUN_TWO,
            started_at=START,
            finished_at=START,
            plan=approved,
            objectives=draft.objectives,
            activities=draft.activities,
            rubrics=draft.rubrics,
            prompt_version=GATEWAY_PROMPT_VERSION,
            model=GATEWAY_MODEL,
            policy_version="planning-policy:v1",
            output_schema_name="PlanProposal",
            output_schema_version=1,
            usage=GATEWAY_USAGE,
            repairs=0,
        )

    stored = _stored_payloads(engine, RecordType.PLAN, PlanVersion)
    assert [plan.approval_state for plan in stored] == [PlanApprovalState.PROPOSED]


def test_the_same_inputs_produce_the_same_draft_in_two_databases(
    migrated_db_path: Path,
) -> None:
    """Two processes over the same records render one equal draft, byte for byte."""
    drafts: list[PlanDraft] = []
    for suffix in ("a", "b"):
        database = migrated_db_path.with_name(f"{migrated_db_path.stem}-{suffix}.sqlite3")
        database.write_bytes(migrated_db_path.read_bytes())
        engine = create_sqlite_engine(database)
        try:
            _seed_owner(engine)
            _seed_journey_row(engine)
            _seed_run(engine, RUN_ONE)
            _seed_inputs(engine)
            drafts.append(_generator(engine, gateway=_scripted()).generate_plan(_request()))
        finally:
            engine.dispose()

    first, second = drafts
    assert first.plan == second.plan
    assert first.objectives == second.objectives
    assert first.activities == second.activities
    assert first.rubrics == second.rubrics
    assert first.document.markdown == second.document.markdown
    assert first.schedule == second.schedule


def test_an_unreviewed_analysis_refuses_before_any_model_call(engine: Engine) -> None:
    """A journey without an accepted analysis is refused, and the gateway is never consulted."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    store = SqliteRecordStore(engine)
    store.put(_scope(), JOURNEY, _journey_record(), created_at=START, expected_version=None)
    proposed_only = _unknown_analysis().model_copy(
        update={"review_status": KnowledgeStatus.PENDING_REVIEW}
    )
    store.put(_scope(), GAP_UNKNOWN, proposed_only, created_at=START, expected_version=None)
    gateway = _scripted()

    with pytest.raises(ValidationFailure) as caught:
        _generator(engine, gateway=gateway).generate_plan(_request())

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert "no reviewed gap analysis" in str(caught.value)
    assert gateway.script.calls == 0
    assert _record_counts(engine)[RecordType.PLAN.value] == 0
    assert _snapshot(engine, RUN_ONE).status is OperationStatus.FAILED


def test_the_operation_name_matches_the_registered_catalogue() -> None:
    """The engine's operation name is the one X.05 registers, spelled identically."""
    assert PLAN_GENERATION_OPERATION == operation_registry.GENERATE_PLAN


def test_a_request_must_be_journey_scoped_with_a_transport_shaped_replay_key() -> None:
    """An owner-scoped request, a short key and a blank holder are all refused."""
    catalogue = _catalogue()
    with pytest.raises(ValueError, match="one journey"):
        GeneratePlanRequest(
            scope=Scope(owner_id=OWNER, journey_id=None),
            replay_key=REPLAY_KEY,
            run_id=RUN_ONE,
            holder="holder",
            catalogue=catalogue,
        )
    with pytest.raises(ValueError, match="8 to 128 URL-safe"):
        GeneratePlanRequest(
            scope=_scope(),
            replay_key="short",
            run_id=RUN_ONE,
            holder="holder",
            catalogue=catalogue,
        )
    with pytest.raises(ValueError, match="non-empty lease holder"):
        GeneratePlanRequest(
            scope=_scope(),
            replay_key=REPLAY_KEY,
            run_id=RUN_ONE,
            holder=" ",
            catalogue=catalogue,
        )


def test_a_reviewed_catalogue_is_closed_and_bounded() -> None:
    """A repeated identifier, an empty vocabulary and a version below one are refused."""
    entry = CatalogueEntry(
        id="skill:api-idempotency",
        label="API idempotency",
        definition="Designing a write so a repeated request leaves one stored outcome.",
        status=KnowledgeStatus.ACCEPTED,
    )
    with pytest.raises(ValueError, match="once per version"):
        ReviewedCatalogue(version=1, entries=(entry, entry))
    with pytest.raises(ValueError, match="at least one entry"):
        ReviewedCatalogue(version=1, entries=())
    with pytest.raises(ValueError, match="positive integer"):
        ReviewedCatalogue(version=0, entries=(entry,))


def test_a_pin_records_one_entry_per_input_kind_in_a_stable_order() -> None:
    """The contract-level pin is EVIDENCE, ONTOLOGY and CONSTRAINTS, with the highest analysis."""
    pin = PlanInputPin(
        journey_id=JOURNEY,
        constraints_version=4,
        catalogue_version=2,
        analysis=(
            AnalysisInputPin(id=GAP_DOCUMENTED, version=1),
            AnalysisInputPin(id=GAP_UNKNOWN, version=6),
        ),
    )

    assert tuple(entry.kind for entry in pin.input_versions()) == (
        PlanInputKind.EVIDENCE,
        PlanInputKind.ONTOLOGY,
        PlanInputKind.CONSTRAINTS,
    )
    assert tuple(entry.version for entry in pin.input_versions()) == (6, 2, 4)
    assert PlanInputPin.model_validate(pin.document()) == pin


def test_the_minted_identifiers_keep_the_canonical_instance_grammar() -> None:
    """A generated identifier is the D-04 prefix plus one lowercase UUIDv7."""
    plan_id = mint_generated_id("plan")
    activity_id = mint_generated_id("activity")

    assert plan_id.startswith("plan:") and activity_id.startswith("activity:")
    assert (
        PlanVersion.model_validate(
            {
                "id": plan_id,
                "version": 1,
                "approval_state": "proposed",
                "input_versions": [{"kind": "constraints", "version": 1}],
                "objective_ids": ["objective:api-idempotency"],
                "weeks": [{"week": 1, "activities": []}],
                "week_capacity_minutes": [60],
            }
        ).id
        == plan_id
    )
    assert activity_id.count("-") == 4


def test_a_journey_contract_stored_in_the_owner_scope_is_planned_from(engine: Engine) -> None:
    """A journey created through the API is planned from the scope its record is stored in."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_run(engine, RUN_ONE)
    _seed_inputs(engine, journey_record_scope=Scope(owner_id=OWNER, journey_id=None))

    draft = _generator(engine, gateway=_scripted()).generate_plan(_request())

    assert draft.replayed is False
    assert draft.plan.version == 1
    # The constraints are the record's own: they were read, not defaulted, through the owner scope.
    assert draft.plan.week_capacity_minutes == WEEK_CAPACITY_MINUTES
    pin = _pin(engine, RUN_ONE)
    assert (pin.journey_id, pin.constraints_version) == (JOURNEY, 1)
    with engine.connect() as connection:
        stored = connection.execute(
            select(RECORDS.c.owner_id, RECORDS.c.journey_id).where(
                RECORDS.c.record_id == JOURNEY,
                RECORDS.c.record_type == RecordType.JOURNEY.value,
            )
        ).one()
    # The layout F-GOLDEN-01 was found in: the create route writes the record owner-scoped.
    assert tuple(stored) == (OWNER, None)


def test_a_journey_contract_of_another_owner_is_not_visible_to_the_owner_scope(
    engine: Engine,
) -> None:
    """The owner-scoped contract read resolves only this owner's records, so no existence oracle."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_foreign_contract(engine)
    _seed_run(engine, RUN_TWO, journey_id=FOREIGN_JOURNEY)
    gateway = _scripted()

    with pytest.raises(NotFoundFailure):
        _generator(engine, gateway=gateway).generate_plan(
            _request(run_id=RUN_TWO, scope=Scope(owner_id=OWNER, journey_id=FOREIGN_JOURNEY))
        )

    assert gateway.script.calls == 0
    assert _record_counts(engine)[RecordType.PLAN.value] == 0


def test_a_resumed_pin_naming_another_journey_is_refused_before_any_read(
    engine: Engine,
) -> None:
    """A checkpoint may not repin a generation to another journey's frozen capacity."""
    _seed_owner(engine)
    _seed_journey_row(engine)
    _seed_foreign_contract(engine)
    _seed_run(engine, RUN_TWO)
    _seed_checkpoint(
        engine,
        RUN_TWO,
        PlanInputPin(
            journey_id=FOREIGN_JOURNEY,
            constraints_version=1,
            catalogue_version=_catalogue().version,
            analysis=(AnalysisInputPin(id=GAP_DOCUMENTED, version=1),),
        ),
    )
    gateway = _scripted()

    with pytest.raises(InvalidDocumentFailure) as refused:
        _generator(engine, gateway=gateway).generate_plan(_request(run_id=RUN_TWO))

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(refused.value.details) == {"field": "journey_id"}
    assert gateway.script.calls == 0
    assert _record_counts(engine)[RecordType.PLAN.value] == 0
