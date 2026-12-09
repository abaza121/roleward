"""I5.05 invariants: the deterministic learning path derived from a stored goal gap.

ADR-014 §5 fixes four rules and every test below pins one of them. The selection table says what
each uncovered gap state asks for, the ordering rule says in what order the steps are worked, the
pins say which versions the document is keyed by, and the two refusals say what this derivation will
not do to a damaged graph or to knowledge the reviewed catalogue does not hold.

* **Selection.** Every gap item that is not `evidenced` becomes at least one step and no evidenced
  item becomes any: `missing` gets `learn`, `practise` and `assess`; `unknown` gets a leading
  `validate` and then the same three, because its coverage is not established by anything yet, so
  the cheap confirmation comes first and the study chain follows in the same derived path;
  `self_reported` gets a single `validate`, because ADR-014 §5 asks for a validation rather than a
  silent skip and a failed validation's `learn` insert belongs to I5.06 rather than to this
  derivation.
* **Order.** The path is a topological order over `HAS_PREREQUISITE`. Inside one skill the steps
  chain `validate → learn → practise → assess` for `unknown` and `learn → practise → assess` for
  `missing`; across skills the first step of a dependant names the last step of each prerequisite it
  depends on — including the foundations it only reaches transitively, so a skill below an
  already-evidenced middle skill is still worked first.
* **The tie-break is the goal's own vocabulary**, and its three levels are asserted one at a time:
  essential before desirable before uncertain, then the goal's target order, then `skill_id`.
* **The path is keyed, not scheduled.** Goal version, graph version, profile version and the path
  policy version travel on the document; `objective_ids`, `activity_id` and `minutes` stay empty
  because no plan exists yet; `content_hash` is the digest of exactly the emitted steps; and two
  derivations at the same inputs are byte-identical.
* **Two refusals.** A cycle in the prerequisite graph is `INVALID_DOCUMENT` naming the cycle, and a
  gap item the reviewed catalogue does not hold is the `not_covered` outcome ADR-014 §9 asks for,
  reported as `UNKNOWN_REFERENCE` naming the skill. Neither writes a row.

Everything is synthetic and offline: the database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys and the busy timeout behave as the demo deployment does. The
gap is derived through I5.04's own service and filed, because the path orders the gap the learner
reviewed rather than re-deciding coverage. Skill identifiers are read from the composed reviewed
catalogue and every scenario asserts the gap state it is built from first, so a seed or graph
revision can only make a positive case fail rather than pass for the wrong reason. The current read
files the version it derives, so its clock is fixed and stamps one instant; the tests that prove a
pinned read and a refusal write nothing build the service with a clock that raises if it is called
at all, which is what proves those paths read no instant.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.persistence.goals import SqliteGoalStore
from roleward.adapters.persistence.paths import SqliteGoalGapStore, SqliteSkillPathStore
from roleward.adapters.persistence.skill_profile import SqliteSkillProfileStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    GOALS,
    JOURNEYS,
    OWNERS,
    PROJECTIONS,
    RECORDS,
    SKILL_PROFILES,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.assessment import (
    CriterionResult,
    Evaluation,
    EvaluatorProvenance,
    ResponseExcerpt,
)
from roleward.engine.contracts.enums import ErrorCode, RelationType, RubricOutcome
from roleward.engine.contracts.evidence import (
    EVIDENCE_POLICY_VERSION,
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
)
from roleward.engine.contracts.goal import Goal, GoalTarget, GoalType, TargetBasis
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapItem, GoalGapState
from roleward.engine.contracts.knowledge import KnowledgeStatus, RelationBasis
from roleward.engine.contracts.path import PathStep, StepKind, path_content_hash, step_key_for
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import (
    ProfileSkill,
    SelfReportedLevel,
    SkillProfileVersion,
)
from roleward.engine.ports.store import ConflictFailure, NotFoundFailure
from roleward.engine.runtime.errors import RolewardError, ValidationFailure
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog
from roleward.engine.runtime.goal_gap import (
    GOAL_GAP_EVIDENCE_SCOPE,
    GoalGapService,
    gap_key,
)
from roleward.engine.runtime.knowledge_graph import EdgeProvenance, GraphEdge, KnowledgeGraph
from roleward.engine.runtime.learning_path import PATH_POLICY_VERSION, LearningPathService
from roleward.engine.runtime.operation_registry import (
    DERIVE_LEARNING_PATH,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
)

#: The owner every seeded row belongs to; the account anchor a journey hangs off.
OWNER: Final[str] = "owner-i5-path-lane-a"

#: A second owner, used only to prove a journey cannot be read across accounts.
OTHER_OWNER: Final[str] = "owner-i5-path-lane-a-other"

#: The journey the path derivations are scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000001001"

#: A second journey of `OWNER`, with no goal, so an absent goal can be proven for a visible journey.
EMPTY_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000001002"

#: A journey of `OTHER_OWNER`, which carries no goal of this owner's.
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000001003"

#: The one reviewed prerequisite chain the ordering assertions read, in the gap's skill order.
#:
#: The reviewed graph states that `skill:http-retry-with-backoff` requires `skill:api-idempotency`,
#: which requires `skill:concurrency-fundamentals`, so one target gives a chain three links deep.
#: The gap reports its items sorted by identifier; the path orders them by dependency.
CHAIN: Final[tuple[str, ...]] = (
    "skill:api-idempotency",
    "skill:concurrency-fundamentals",
    "skill:http-retry-with-backoff",
)

#: The same chain in the order the reviewed edges require: foundation, middle, dependent.
CHAIN_ORDER: Final[tuple[str, ...]] = (
    "skill:concurrency-fundamentals",
    "skill:api-idempotency",
    "skill:http-retry-with-backoff",
)

#: Three reviewed skills that state no prerequisite between them, for the tie-break levels.
INDEPENDENT: Final[tuple[str, ...]] = (
    "skill:relational-schema-design",
    "skill:rest-resource-modelling",
    "skill:session-authentication",
)

#: The reviewed skill with two prerequisites — one of which has its own — for the last tie-break.
BRANCHED: Final[str] = "skill:distributed-systems"

#: Objective identifier addressing one skill at one depth.
OBJECTIVE_APPLY: Final[str] = "objective:path-apply-the-skill"

#: The activity and rubric the synthetic judgements name; no activity record is needed to judge.
PATH_ACTIVITY: Final[str] = "activity:0300a000-0000-7000-8000-000000000051"
PATH_RUBRIC: Final[str] = "rubric:path-record"

#: The rubric version every judged record in this module names.
PATH_RUBRIC_VERSION: Final[str] = "path-rubric-v1"

#: First commit instant every seeded row uses; later ones step forward from it.
FIRST_INSTANT: Final[datetime] = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)

#: Fixed instant the synthetic evidence claims it observed its answer at.
OBSERVED_AT: Final[datetime] = datetime(2026, 12, 8, 11, 0, tzinfo=UTC)

#: Text a seeded anchor row records; the value is irrelevant to a path.
ANCHOR_CREATED_AT: Final[str] = FIRST_INSTANT.isoformat()

#: A grammar-valid skill identifier no reviewed catalogue entry carries.
UNCATALOGUED_SKILL: Final[str] = "skill:no-reviewed-catalogue-entry"

#: The depth a target asks for when a test needs a stated depth.
STATED_DEPTH: Final[str] = "apply"

#: The step kinds each uncovered state contributes, which is the selection table under test.
KINDS_FOR: Final[dict[GoalGapState, tuple[StepKind, ...]]] = {
    GoalGapState.MISSING: (StepKind.LEARN, StepKind.PRACTISE, StepKind.ASSESS),
    GoalGapState.UNKNOWN: (
        StepKind.VALIDATE,
        StepKind.LEARN,
        StepKind.PRACTISE,
        StepKind.ASSESS,
    ),
    GoalGapState.SELF_REPORTED: (StepKind.VALIDATE,),
}


def _journey_row(
    journey_id: str, owner_id: str, title: str, *, status: str = "active"
) -> dict[str, object]:
    """Build one `journeys` projection row for a synthetic journey.

    Args:
        journey_id: `journey:<uuid7>` identifier of the row.
        owner_id: Owner the journey belongs to.
        title: Human-readable title; no derivation reads it.
        status: Journey lifecycle status. Only one journey per owner may be `active`.

    Returns:
        The column values the migration's required columns need.
    """
    return {
        "journey_id": journey_id,
        "owner_id": owner_id,
        "mode": "career_transition",
        "status": status,
        "title": title,
        "target_date": None,
        "hours_per_week": 8,
        "capacity_minutes": [480],
        "updated_at": ANCHOR_CREATED_AT,
        "version": 1,
    }


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database with its anchors seeded.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine, holding two owners and three journeys: one journey of each owner plus a second,
        goal-less journey of `OWNER` for the absence case. It is disposed afterwards so the file and
        its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        with write_transaction(created) as connection:
            connection.execute(
                insert(OWNERS),
                [
                    {"owner_id": OWNER, "created_at": ANCHOR_CREATED_AT},
                    {"owner_id": OTHER_OWNER, "created_at": ANCHOR_CREATED_AT},
                ],
            )
            connection.execute(
                insert(JOURNEYS),
                [
                    _journey_row(JOURNEY, OWNER, "Path journey"),
                    # One active journey per account is the migration's partial unique index, so the
                    # second journey of this owner is archived; a path read does not care about it.
                    _journey_row(EMPTY_JOURNEY, OWNER, "Goal-less journey", status="archived"),
                    _journey_row(FOREIGN_JOURNEY, OTHER_OWNER, "Foreign journey"),
                ],
            )
        yield created
    finally:
        created.dispose()


def _scope(owner_id: str = OWNER, journey_id: str | None = JOURNEY) -> Scope:
    """Build one authorisation scope for a synthetic principal.

    Args:
        owner_id: Owner the caller is authorised for.
        journey_id: Journey the caller is authorised for, or `None` for an owner scope.

    Returns:
        The scope every derivation takes as its own argument.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _catalog() -> GoalCatalog:
    """Load the composed reviewed catalogue the derivations pin versions from.

    Returns:
        The catalogue the composition serves, loaded from the committed documents.
    """
    return load_goal_catalog()


class _FixedClock:
    """Adapter instant source that always returns one scripted instant.

    `Goal` carries no instant field, so the immutable row's `created_at` is stamped by the adapter
    from its own source; that source is separate from each service's own clock.
    """

    def __init__(self, instant: datetime = FIRST_INSTANT) -> None:
        """Bind the one instant every stamped row records.

        Args:
            instant: Timezone-aware instant the adapter writes on each appended row.
        """
        self._instant = instant

    def __call__(self) -> datetime:
        """Return the bound instant.

        Returns:
            The instant the constructor received.
        """
        return self._instant


class _UnreadClock:
    """Clock that fails the test when a path derivation reads an instant.

    A derivation that reads a clock would be the first sign that a write path leaked into it: this
    card publishes no stored version, so there is no commit instant to stamp.
    """

    def __call__(self) -> datetime:
        """Refuse to hand out an instant.

        Returns:
            Nothing; the call always fails.

        Raises:
            AssertionError: Always, because the derivation must never consult a clock.
        """
        raise AssertionError("the learning-path derivation must not read a clock")


def _learner_target(
    skill_id: str,
    *,
    priority: RequirementPriority = RequirementPriority.ESSENTIAL,
    depth: str = STATED_DEPTH,
) -> GoalTarget:
    """Build one `learner_added` goal target, which names no employer requirement.

    Args:
        skill_id: Canonical skill the target requires.
        priority: Stated priority the tie-break reads.
        depth: Depth the target asks for.

    Returns:
        The validated target carrying the learner's own basis.
    """
    return GoalTarget(
        skill_id=skill_id,
        basis=TargetBasis.LEARNER_ADDED,
        priority=priority,
        depth=depth,
    )


def _goal(*targets: GoalTarget, version: int = 1, title: str | None = None) -> Goal:
    """Build one role goal version carrying exactly the given targets, in the order given.

    The tuple keeps the order the test states, because the path's second tie-break level is the
    goal's own target order: sorting here would hide a wrong order behind a right one.

    Args:
        *targets: Targets the goal requires, in the order the goal states them.
        version: Goal version number the row is stored under.
        title: Optional distinct title, so two versions read differently in a log.

    Returns:
        The validated goal whose `graph_version` is the catalogue's own.
    """
    return Goal(
        type=GoalType.ROLE,
        title="Ship a retry-safe payments API" if title is None else title,
        outcome="An API whose repeated request produces one effect, built and explained.",
        graph_version=_catalog().graph_version(),
        version=version,
        targets=targets,
    )


def _seed_goal(engine: Engine, goal: Goal) -> Goal:
    """Store one goal version through the real goal adapter.

    Args:
        engine: This test's engine.
        goal: Goal version to append.

    Returns:
        The stored version.
    """
    return SqliteGoalStore(engine, clock=_FixedClock()).append(_scope(), goal)


def _seed_profile(engine: Engine, *skills: tuple[str, SelfReportedLevel], version: int = 1) -> None:
    """Append one profile version with the given self-reported skills, in identifier order.

    Args:
        engine: This test's engine.
        *skills: Pairs of canonical skill identifier and the level the learner claimed.
        version: Profile version number to append.
    """
    SqliteSkillProfileStore(engine).append(
        _scope(),
        SkillProfileVersion(
            version=version,
            skills=tuple(
                ProfileSkill(skill_id=skill_id, level=level) for skill_id, level in sorted(skills)
            ),
            updated_at=FIRST_INSTANT,
        ),
    )


def _records(engine: Engine) -> SqliteRecordStore:
    """Return the scoped record store the seeded objectives and evidence are written through.

    Args:
        engine: This test's engine.

    Returns:
        A store that caches no row, so two instances over one engine see the same database.
    """
    return SqliteRecordStore(engine)


def _seed_objective(engine: Engine, objective_id: str, skill_id: str, *, depth: str) -> None:
    """Store one current learning objective addressing a skill at a stated depth.

    Args:
        engine: This test's engine.
        objective_id: Canonical `objective:` identifier of the outcome.
        skill_id: Canonical skill the outcome is about.
        depth: Approved depth of the outcome.
    """
    _records(engine).put(
        _scope(),
        objective_id,
        LearningObjective(
            id=objective_id,
            target_id=skill_id,
            observable_action="Build the write path and explain why a repeat is safe.",
            depth=depth,
            essential=True,
            evidence_criteria=("A duplicate request receives the stored outcome.",),
            version=1,
        ),
        created_at=FIRST_INSTANT,
        expected_version=None,
    )


def _seed_judgement(engine: Engine, *, evidence_id: str, skill_id: str, objective_id: str) -> None:
    """Store one evaluated attempt's judgement and the evidence record it minted.

    The record supports a `met` verdict, was produced unassisted and names the objective the
    judgement was made against, so the gap's coverage rule reads it as a demonstration at that
    objective's depth.

    Args:
        engine: This test's engine.
        evidence_id: `evidence:<uuid7>` identifier of the record to store.
        skill_id: Canonical skill the record is about.
        objective_id: Objective the evidence was gathered for.
    """
    response = "A stored key replays one outcome."
    excerpt = ResponseExcerpt.build(response_text=response, start=0, end=len(response))
    evaluation = Evaluation(
        id="evaluation:0300a000-0000-7000-8000-000000000071",
        attempt_id="attempt:0300a000-0000-7000-8000-000000000071",
        activity_id=PATH_ACTIVITY,
        rubric_id=PATH_RUBRIC,
        rubric_version=PATH_RUBRIC_VERSION,
        criterion_results=(
            CriterionResult(
                criterion_id="rubric:path-criterion",
                outcome=RubricOutcome.MET,
                response_excerpt=excerpt,
                rationale="The answer shows the stored key and the outcome it replays.",
            ),
        ),
        aggregate=RubricOutcome.MET,
        feedback="The answer names the shared key and the outcome a duplicate request replays.",
        provenance=EvaluatorProvenance(
            prompt_version="assessor/v1",
            model="scripted-assessor",
            run_id="run:0300a000-0000-7000-8000-000000000072",
        ),
        evaluated_at=OBSERVED_AT,
    )
    store = _records(engine)
    store.put(_scope(), evaluation.id, evaluation, created_at=FIRST_INSTANT, expected_version=None)
    store.put(
        _scope(),
        evidence_id,
        Evidence(
            id=evidence_id,
            skill_id=skill_id,
            objective_id=objective_id,
            scope=GOAL_GAP_EVIDENCE_SCOPE,
            method=EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
            claim_direction=EvidenceClaimDirection.SUPPORTS,
            assistance_level=AssistanceLevel.UNASSISTED,
            attempt_id=evaluation.attempt_id,
            rubric_version=PATH_RUBRIC_VERSION,
            observed_at=OBSERVED_AT,
        ),
        created_at=FIRST_INSTANT,
        expected_version=None,
    )


def _gap_service(engine: Engine, catalog: GoalCatalog | None = None) -> GoalGapService:
    """Build one frozen gap service over the real stores and a fixed clock.

    Args:
        engine: This test's engine.
        catalog: Catalogue the gap is derived against, or `None` for the composed one. A probe
            catalogue is passed here so the stored gap and the path agree on one document.

    Returns:
        The service whose single handler derives and files the gap.
    """
    return GoalGapService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        catalog=_catalog() if catalog is None else catalog,
        profiles=SqliteSkillProfileStore(engine),
        gaps=SqliteGoalGapStore(engine),
        clock=_FixedClock(),
    )


def _store_gap(engine: Engine, catalog: GoalCatalog | None = None) -> GoalGap:
    """Derive the goal gap through I5.04 and file it, which is what the path reads.

    Args:
        engine: This test's engine.
        catalog: Catalogue the gap is derived against, or `None` for the composed one.

    Returns:
        The stored gap document the path derivation selects its steps from.
    """
    return _gap_service(engine, catalog).derive(
        _scope(), DeriveGoalGapPayload(goal_version=None, profile_version=None)
    )


def _path_service(engine: Engine, catalog: GoalCatalog | None = None) -> LearningPathService:
    """Build one frozen path service whose clock refuses to be read.

    Every test that calls `derive` uses this service, so the clock raising proves the pure
    derivation files nothing and reads no instant.

    Args:
        engine: This test's engine.
        catalog: Catalogue the order is read from, or `None` for the composed one.

    Returns:
        The service whose single handler the composition binds.
    """
    return _filing_service(engine, catalog, clock=_UnreadClock())


def _filing_service(
    engine: Engine,
    catalog: GoalCatalog | None = None,
    *,
    clock: Callable[[], datetime] | None = None,
) -> LearningPathService:
    """Build one frozen path service over the real stores, with a settable clock.

    Args:
        engine: This test's engine.
        catalog: Catalogue the order is read from, or `None` for the composed one.
        clock: Instant source the filing stamps its row with, or `None` for a fixed one. A test
            that proves a pinned read or a refusal files nothing passes `_UnreadClock()`.

    Returns:
        The service whose single handler is `derive_learning_path`.
    """
    return LearningPathService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        profiles=SqliteSkillProfileStore(engine),
        catalog=_catalog() if catalog is None else catalog,
        paths=SqliteSkillPathStore(engine),
        clock=_FixedClock() if clock is None else clock,
    )


def _stored_versions(engine: Engine) -> tuple[int, ...]:
    """Return the version of every `skill_path` row this journey stores, in ascending order.

    Args:
        engine: This test's engine.

    Returns:
        One version per filed row, read back through the real adapter, so a test can state what a
        read filed and what a pinned read or a refusal left alone.
    """
    store = SqliteSkillPathStore(engine)
    versions: list[int] = []
    candidate = 1
    while True:
        stored = store.stored_path(_scope(), candidate)
        if stored is None:
            return tuple(versions)
        versions.append(stored.path.version)
        candidate += 1


def _path_payload(
    goal_version: int | None = None,
    profile_version: int | None = None,
    gap_watermark: int | None = None,
) -> DeriveLearningPathPayload:
    """Build one `derive_learning_path` payload with the pins a test states.

    Args:
        goal_version: Goal version to derive for, or `None` for the current one.
        profile_version: Profile version to read, or `None` for the owner's current one.
        gap_watermark: Journal head of the gap the caller reviewed, or `None` for the stored one.

    Returns:
        The validated payload model the handler narrows to.
    """
    return DeriveLearningPathPayload(
        goal_version=goal_version,
        profile_version=profile_version,
        gap_watermark=gap_watermark,
    )


def _items(gap: GoalGap) -> dict[str, GoalGapItem]:
    """Index one gap's items by skill, so a test compares the states it cares about.

    Args:
        gap: The derived document.

    Returns:
        The items keyed by canonical skill identifier.
    """
    return {item.skill_id: item for item in gap.items}


def _kinds_by_skill(steps: tuple[PathStep, ...]) -> dict[str, list[StepKind]]:
    """Group one path's step kinds by skill, in path order.

    Args:
        steps: The path's steps in their emitted order.

    Returns:
        Step kinds per canonical skill, so a test states a skill's whole chain in one comparison.
    """
    grouped: dict[str, list[StepKind]] = {}
    for step in steps:
        grouped.setdefault(step.skill_id, []).append(step.kind)
    return grouped


def _skill_order(steps: tuple[PathStep, ...]) -> list[str]:
    """Return one path's skills in the order their first step appears.

    Args:
        steps: The path's steps in their emitted order.

    Returns:
        Each skill once, in path order, which is what a tie-break assertion compares.
    """
    order: list[str] = []
    for step in steps:
        if not order or order[-1] != step.skill_id:
            order.append(step.skill_id)
    return order


def _index_of(steps: tuple[PathStep, ...], key: str) -> int:
    """Return the position of one step key in the path.

    Args:
        steps: The path's steps.
        key: Step key to find.

    Returns:
        The zero-based position of that step.
    """
    return [step.step_key for step in steps].index(key)


def _row_count(engine: Engine, table: object) -> int:
    """Count the rows of one table of this database.

    Args:
        engine: This test's engine.
        table: The table to count; naming it keeps the count from widening to another family.

    Returns:
        The number of stored rows in that table.
    """
    statement = select(func.count()).select_from(table)  # pyright: ignore[reportArgumentType]
    with read_transaction(engine) as connection:
        return connection.execute(statement).scalar_one()


def _family_counts(engine: Engine) -> tuple[int, ...]:
    """Count the rows of every family a refused derivation must leave alone.

    Args:
        engine: This test's engine.

    Returns:
        One count per family, in a fixed order, so two snapshots compare in one assertion.
    """
    tables = (GOALS, RECORDS, PROJECTIONS, EVENTS, SKILL_PROFILES)
    return tuple(_row_count(engine, table) for table in tables)


def _failure_shape(error: RolewardError) -> tuple[object, ...]:
    """Reduce one typed failure to everything a client could observe about it.

    Args:
        error: Failure raised by a derivation.

    Returns:
        Its class, code, message, details, retryability and rendered text, so two failures compare
        equal only when nothing about them could tell two cases apart (D-06/T22).
    """
    return (
        type(error),
        error.code,
        error.message,
        dict(error.details),
        error.retryable,
        str(error),
    )


def _cyclic_catalog() -> GoalCatalog:
    """Return the composed catalogue with one synthetic prerequisite cycle injected.

    The committed graph is reviewed and acyclic and IDD §3.3 keeps it that way, so the cycle case
    cannot be produced from the document. This catalogue keeps the committed seed, the committed
    templates and the committed graph version, and adds two `HAS_PREREQUISITE` edges between two
    skills that have no prerequisite today: the smallest damaged document with no topological order.

    Returns:
        A catalogue whose `graph_version()` still equals the composed one, so the gap derived
        against it is filed under the key the path derivation reads.
    """
    base = _catalog()
    provenance = EdgeProvenance(
        publisher="synthetic probe",
        reference="in-memory cycle probe, never committed",
        version="1",
        licence="internal",
        permission_basis="pedagogical_inference",
    )
    first, second = INDEPENDENT[0], INDEPENDENT[1]
    extra = tuple(
        GraphEdge(
            from_id=source,
            to_id=target,
            type=RelationType.HAS_PREREQUISITE,
            basis=RelationBasis.INFERRED,
            status=KnowledgeStatus.ACCEPTED,
            condition=None,
            rationale="Synthetic edge closing a cycle, for the refusal case only.",
            provenance=provenance,
        )
        for source, target in ((first, second), (second, first))
    )
    graph = KnowledgeGraph(
        version=base.graph.version,
        seed_version=base.graph.seed_version,
        review_status=base.graph.review_status,
        edges=tuple(sorted((*base.graph.edges, *extra), key=GraphEdge.sort_key)),
    )
    return GoalCatalog(seed=base.seed, graph=graph, templates=base.templates)


# --- Selection: state to kinds -----------------------------------------------------------------


def test_an_unknown_target_is_validated_then_studied_and_a_covered_one_is_skipped(
    engine: Engine,
) -> None:
    """An unknown skill is confirmed once, then studied; an evidenced one contributes no step."""
    _seed_profile(engine)
    evidenced, unknown = INDEPENDENT[0], INDEPENDENT[1]
    _seed_goal(engine, _goal(_learner_target(evidenced), _learner_target(unknown)))
    _seed_objective(engine, OBJECTIVE_APPLY, evidenced, depth=STATED_DEPTH)
    _seed_judgement(
        engine,
        evidence_id="evidence:0300a000-0000-7000-8000-000000000021",
        skill_id=evidenced,
        objective_id=OBJECTIVE_APPLY,
    )

    gap = _store_gap(engine)

    # The scenario's own states, asserted first, so the selection below is read against them.
    items = _items(gap)
    assert items[evidenced].state is GoalGapState.EVIDENCED
    assert items[unknown].state is GoalGapState.UNKNOWN
    path = _path_service(engine).derive(_scope(), _path_payload())

    grouped = _kinds_by_skill(path.steps)
    assert evidenced not in grouped
    # Exactly the unknown skill's four steps in the documented order, and no step to fill the
    # covered one: a leading `validate` is the cheap first request an unknown state earns.
    assert grouped[unknown] == [
        StepKind.VALIDATE,
        StepKind.LEARN,
        StepKind.PRACTISE,
        StepKind.ASSESS,
    ]
    assert grouped[unknown] == list(KINDS_FOR[GoalGapState.UNKNOWN])
    assert [step.step_key for step in path.steps] == [
        step_key_for(unknown, kind) for kind in KINDS_FOR[GoalGapState.UNKNOWN]
    ]
    # The validate step opens the chain rather than replacing it, and the derivation predicts no
    # outcome: the study steps stay listed until a pass re-derives the gap.
    assert path.steps[0].prerequisite_step_keys == ()
    assert path.steps[1].prerequisite_step_keys == (step_key_for(unknown, StepKind.VALIDATE),)
    assert path.steps[2].prerequisite_step_keys == (step_key_for(unknown, StepKind.LEARN),)
    assert path.steps[3].prerequisite_step_keys == (step_key_for(unknown, StepKind.PRACTISE),)


def test_a_self_reported_skill_gets_a_validate_step_instead_of_learn(engine: Engine) -> None:
    """A claimed skill is validated once: it is never skipped and never taught speculatively."""
    claimed = INDEPENDENT[2]
    _seed_profile(engine, (claimed, SelfReportedLevel.PROJECT_USE))
    _seed_goal(engine, _goal(_learner_target(claimed)))

    gap = _store_gap(engine)

    assert _items(gap)[claimed].state is GoalGapState.SELF_REPORTED
    path = _path_service(engine).derive(_scope(), _path_payload())

    assert _kinds_by_skill(path.steps)[claimed] == [StepKind.VALIDATE]
    # A lone `validate` step names no prerequisite: there is no earlier step of its own skill, and
    # the `learn` insert a failed validation needs is I5.06's change, not a step predicted here.
    assert len(path.steps) == 1
    assert path.steps[0].step_key == step_key_for(claimed, StepKind.VALIDATE)
    assert path.steps[0].prerequisite_step_keys == ()


def test_a_missing_skill_gets_learn_practise_and_assess_in_that_order(engine: Engine) -> None:
    """A skill the goal needs and no evidence covers is studied, applied and then demonstrated."""
    missing = INDEPENDENT[0]
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(missing)))
    # A narrower demonstration than the target asks for: the skill keeps work and does not cover it.
    _seed_objective(engine, OBJECTIVE_APPLY, missing, depth="explain")
    _seed_judgement(
        engine,
        evidence_id="evidence:0300a000-0000-7000-8000-000000000022",
        skill_id=missing,
        objective_id=OBJECTIVE_APPLY,
    )

    gap = _store_gap(engine)

    assert _items(gap)[missing].state is GoalGapState.MISSING
    path = _path_service(engine).derive(_scope(), _path_payload())

    assert [step.kind for step in path.steps] == list(KINDS_FOR[GoalGapState.MISSING])
    # Inside one skill each step names the previous step of the same skill, so the chain *is* the
    # order rather than a consequence of list position.
    assert path.steps[0].prerequisite_step_keys == ()
    assert path.steps[1].prerequisite_step_keys == (step_key_for(missing, StepKind.LEARN),)
    assert path.steps[2].prerequisite_step_keys == (step_key_for(missing, StepKind.PRACTISE),)
    assert [step.step_key for step in path.steps] == [
        step_key_for(missing, kind) for kind in KINDS_FOR[GoalGapState.MISSING]
    ]


# --- Order: the topological rule and its tie-break ---------------------------------------------


def test_every_prerequisite_step_precedes_its_dependant(engine: Engine) -> None:
    """A dependant's first step names the last step of each prerequisite it depends on."""
    dependent = CHAIN[2]
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(dependent)))

    gap = _store_gap(engine)

    # One target pulls in its whole reviewed chain, each skill once, in the gap's skill order.
    assert [item.skill_id for item in gap.items] == list(CHAIN)
    path = _path_service(engine).derive(_scope(), _path_payload())

    assert sorted(_kinds_by_skill(path.steps)) == sorted(CHAIN)
    # The foundation is worked first, and the prerequisite is *fully* worked: the dependant's first
    # step names the assessment of both skills it depends on, the transitive one included.
    assert _skill_order(path.steps) == list(CHAIN_ORDER)
    dependant_first = _index_of(path.steps, step_key_for(dependent, StepKind.LEARN))
    for prerequisite in ("skill:api-idempotency", "skill:concurrency-fundamentals"):
        assessment = step_key_for(prerequisite, StepKind.ASSESS)
        assert _index_of(path.steps, assessment) < dependant_first
    dependent_step = next(step for step in path.steps if step.skill_id == dependent)
    assert dependent_step.prerequisite_step_keys == (
        step_key_for("skill:concurrency-fundamentals", StepKind.ASSESS),
        step_key_for("skill:api-idempotency", StepKind.ASSESS),
    )
    # Every prerequisite of every step resolves to an earlier step, which is the path's own
    # invariant restated as an assertion the fixtures cannot satisfy by accident.
    positions = {step.step_key: index for index, step in enumerate(path.steps)}
    for step in path.steps:
        for prerequisite in step.prerequisite_step_keys:
            assert positions[prerequisite] < positions[step.step_key]


def test_a_skill_that_is_both_target_and_prerequisite_has_one_step_set(engine: Engine) -> None:
    """A skill reachable as both a target and a prerequisite appears once per kind."""
    foundation, middle, dependent = CHAIN_ORDER
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(middle), _learner_target(dependent)))

    gap = _store_gap(engine)

    assert sorted(item.skill_id for item in gap.items) == sorted(CHAIN)
    path = _path_service(engine).derive(_scope(), _path_payload())

    grouped = _kinds_by_skill(path.steps)
    assert grouped[middle] == list(KINDS_FOR[GoalGapState.UNKNOWN])
    keys = [step.step_key for step in path.steps]
    assert len(keys) == len(set(keys)) == len(KINDS_FOR[GoalGapState.UNKNOWN]) * len(CHAIN)
    # Being the goal's own target gave the middle skill no second set of steps: its work still waits
    # for its foundation and still precedes the skill that depends on it.
    assert _index_of(path.steps, step_key_for(middle, StepKind.LEARN)) > _index_of(
        path.steps, step_key_for(foundation, StepKind.ASSESS)
    )
    assert _index_of(path.steps, step_key_for(dependent, StepKind.LEARN)) > _index_of(
        path.steps, step_key_for(middle, StepKind.ASSESS)
    )


def test_the_tie_break_is_essential_then_target_order_then_skill_id(engine: Engine) -> None:
    """The stated priority decides first, then the goal's target order, then the identifier."""
    first, second, third = INDEPENDENT
    _seed_profile(engine)

    # Level one: three independent skills of three stated priorities, listed in an order that would
    # produce the wrong answer if the priority were ignored.
    _seed_goal(
        engine,
        _goal(
            _learner_target(third, priority=RequirementPriority.UNCERTAIN),
            _learner_target(first, priority=RequirementPriority.DESIRABLE),
            _learner_target(second, priority=RequirementPriority.ESSENTIAL),
        ),
    )
    _store_gap(engine)

    by_priority = _path_service(engine).derive(_scope(), _path_payload())

    assert _skill_order(by_priority.steps) == [second, first, third]

    # Level two: one stated priority, so the goal's own target order decides — asserted against a
    # goal version that lists the skills in an order the identifiers would not produce.
    _seed_goal(
        engine,
        _goal(_learner_target(second), _learner_target(third), _learner_target(first), version=2),
    )
    _store_gap(engine)

    by_target_order = _path_service(engine).derive(_scope(), _path_payload())

    assert _skill_order(by_target_order.steps) == [second, third, first]

    # Level three: two prerequisites no target names, of one inherited priority, so nothing but the
    # identifier separates them. `skill:concurrency-fundamentals` sorts before
    # `skill:structured-logging`, and the dependant follows both.
    _seed_goal(engine, _goal(_learner_target(BRANCHED), version=3))
    _store_gap(engine)

    by_identifier = _path_service(engine).derive(_scope(), _path_payload())

    assert _skill_order(by_identifier.steps) == [
        "skill:concurrency-fundamentals",
        "skill:structured-logging",
        "skill:transaction-isolation",
        BRANCHED,
    ]


# --- What the document carries -----------------------------------------------------------------


def test_steps_carry_no_objective_activity_or_minutes_before_a_plan(engine: Engine) -> None:
    """No plan exists yet, so the plan-dependent fields of every step stay empty."""
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(CHAIN[2])))
    _store_gap(engine)

    path = _path_service(engine).derive(_scope(), _path_payload())

    assert path.steps
    for step in path.steps:
        assert step.objective_ids == ()
        assert step.activity_id is None
        assert step.minutes is None
    # The version is the derivation's own first version: assigning the stored one is I5.06's commit.
    assert path.version == 1


def test_the_path_pins_goal_graph_profile_and_policy(engine: Engine) -> None:
    """The document names the goal, graph, profile and policy versions it was derived from."""
    catalog = _catalog()
    claimed = INDEPENDENT[2]
    _seed_profile(engine, (claimed, SelfReportedLevel.BASICS))
    _seed_goal(engine, _goal(_learner_target(claimed)))
    _store_gap(engine)
    _seed_goal(engine, _goal(_learner_target(claimed), version=2, title="Second statement"))
    _store_gap(engine)
    service = _path_service(engine)

    # The service registers exactly the one operation it implements.
    assert set(service.handlers()) == {DERIVE_LEARNING_PATH}
    path = service.derive(_scope(), _path_payload())
    # The current goal is version 2 and the gap was filed against it, so the path pins 2 as well.
    assert path.goal_version == 2
    assert path.graph_version == catalog.graph_version()
    assert path.profile_version == 1
    assert path.policy_version == PATH_POLICY_VERSION
    assert path.policy_version == "path-policy/v2"
    # Pinning the first goal version keeps reading what that version said rather than following the
    # goal forward, and the profile version pinned is the one the gap's self-reports came from.
    pinned = service.derive(_scope(), _path_payload(goal_version=1, profile_version=1))
    assert pinned.goal_version == 1
    assert pinned.profile_version == 1
    assert pinned.content_hash == path.content_hash
    # The gap the derivation reads is addressed by the same four pins the path publishes.
    stored = SqliteGoalGapStore(engine).stored_gap(
        _scope(),
        gap_key(
            pinned.goal_version,
            pinned.graph_version,
            pinned.profile_version,
            EVIDENCE_POLICY_VERSION,
        ),
    )
    assert stored is not None


def test_the_content_hash_is_the_digest_of_the_ordered_steps(engine: Engine) -> None:
    """`content_hash` is the SHA-256 of exactly the steps, so a reorder is a different hash."""
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(CHAIN[2])))
    _store_gap(engine)

    path = _path_service(engine).derive(_scope(), _path_payload())

    assert path.content_hash == path_content_hash(path.steps)
    assert len(path.content_hash) == 64
    # A different order is a different path, so the hash cannot describe the step set alone.
    shuffled = (path.steps[1], path.steps[0], *path.steps[2:])
    assert path.content_hash != path_content_hash(shuffled)


def test_the_same_inputs_produce_a_byte_identical_path_twice(engine: Engine) -> None:
    """Rebuilding at the same versions is identical, byte for byte and field for field."""
    _seed_profile(engine, (INDEPENDENT[2], SelfReportedLevel.REGULAR_USE))
    _seed_goal(engine, _goal(_learner_target(CHAIN[2]), _learner_target(INDEPENDENT[2])))
    _store_gap(engine)

    first = _path_service(engine).derive(_scope(), _path_payload())
    second = _path_service(engine).derive(_scope(), _path_payload())

    assert first.model_dump_json() == second.model_dump_json()
    assert first == second
    assert first.content_hash == second.content_hash
    # Two services built separately agree as well, so the identity is a property of the inputs
    # rather than of one cached instance.
    assert _path_service(engine).derive(_scope(), _path_payload()) == first


# --- The two refusals --------------------------------------------------------------------------


def test_a_cyclic_graph_is_refused_and_writes_nothing(engine: Engine) -> None:
    """A cycle in the prerequisite graph has no topological order, so it is a typed refusal."""
    cyclic = _cyclic_catalog()
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(INDEPENDENT[0]), _learner_target(INDEPENDENT[1])))
    # The gap is derived against the same catalogue, so the document and the path agree on the graph
    # version and the path reads the gap this probe filed.
    _store_gap(engine, cyclic)
    before = _family_counts(engine)

    with pytest.raises(ValidationFailure) as raised:
        _path_service(engine, cyclic).derive(_scope(), _path_payload())

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "cycle" in raised.value.message
    # The refusal names the skill the closing edge points at and quotes no stored content.
    assert dict(raised.value.details)["record_id"] in INDEPENDENT[:2]
    assert dict(raised.value.details)["field"] == "items"
    assert _family_counts(engine) == before
    # The composed catalogue still derives a path, so the cycle probe is what was refused.
    _store_gap(engine)
    assert _path_service(engine).derive(_scope(), _path_payload()).steps


def test_a_skill_outside_the_reviewed_graph_is_a_not_covered_refusal(engine: Engine) -> None:
    """A gap item the reviewed catalogue does not hold is `UNKNOWN_REFERENCE`, not a step."""
    catalog = _catalog()
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(INDEPENDENT[0])))
    # A stored gap written by another build: it names a skill this catalogue no longer carries, so
    # nothing could teach or evidence it. It is filed directly because I5.04 refuses such a target
    # already, and this derivation must refuse it independently rather than emit a step for it.
    SqliteGoalGapStore(engine).store_gap(
        _scope(),
        GoalGap(
            goal_version=1,
            graph_version=catalog.graph_version(),
            profile_version=1,
            policy_version=EVIDENCE_POLICY_VERSION,
            watermark=0,
            target_count=1,
            evidenced_count=0,
            missing_count=0,
            unknown_count=1,
            self_reported_count=0,
            items=(
                GoalGapItem(
                    skill_id=UNCATALOGUED_SKILL,
                    basis=TargetBasis.LEARNER_ADDED,
                    state=GoalGapState.UNKNOWN,
                    reason="the stored gap names a skill this build cannot describe.",
                ),
            ),
        ),
        stored_at=FIRST_INSTANT,
    )
    before = _family_counts(engine)

    with pytest.raises(ValidationFailure) as raised:
        _path_service(engine).derive(_scope(), _path_payload())

    assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
    # The refusal names the skill, and no step is invented for a node nothing can teach.
    assert dict(raised.value.details)["record_id"] == UNCATALOGUED_SKILL
    assert dict(raised.value.details)["field"] == "items"
    assert _family_counts(engine) == before


def test_a_foreign_goal_or_gap_raises_the_identical_not_found(engine: Engine) -> None:
    """An absent goal, a foreign journey and a missing gap are indistinguishable failures."""
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(INDEPENDENT[0])))
    _store_gap(engine)
    # A second goal version whose gap was never derived: the path orders the gap a learner reviewed
    # and never re-derives coverage, so this pins the "no gap at these pins" case.
    _seed_goal(engine, _goal(_learner_target(CHAIN[2]), version=2, title="Second statement"))
    service = _path_service(engine)

    with pytest.raises(NotFoundFailure) as absent:
        service.derive(_scope(journey_id=EMPTY_JOURNEY), _path_payload())
    with pytest.raises(NotFoundFailure) as foreign:
        service.derive(_scope(journey_id=FOREIGN_JOURNEY), _path_payload())
    with pytest.raises(NotFoundFailure) as ungapped:
        service.derive(_scope(), _path_payload())

    assert _failure_shape(absent.value) == _failure_shape(foreign.value)
    assert _failure_shape(ungapped.value) == _failure_shape(absent.value)
    assert absent.value.code is ErrorCode.NOT_FOUND
    assert dict(absent.value.details) == {}
    # The payload cannot name a journey, and an owner-scoped derivation has nothing to order.
    with pytest.raises(ValidationError):
        DeriveLearningPathPayload.model_validate({"journey_id": JOURNEY})
    with pytest.raises(ValueError):
        service.derive(_scope(journey_id=None), _path_payload())
    # A pinned journal head the stored gap does not carry is a stale read, not a silent answer.
    with pytest.raises(ConflictFailure) as stale:
        service.derive(_scope(), _path_payload(goal_version=1, gap_watermark=9))
    assert stale.value.code is ErrorCode.STALE_VERSION
    assert dict(stale.value.details) == {"expected_version": 9, "actual_version": 0}
    # The stored gap's own head is accepted, which is what a consumer that reviewed it pins.
    accepted = service.derive(_scope(), _path_payload(goal_version=1, gap_watermark=0))
    assert accepted.goal_version == 1
    assert accepted.profile_version == 1


# --- The current read files the version it derives -------------------------------------------


def test_a_first_current_derivation_files_version_one_and_a_repeat_returns_it(
    engine: Engine,
) -> None:
    """The unpinned read files version 1; a second read at the same pins returns that row."""
    _seed_profile(engine, (INDEPENDENT[2], SelfReportedLevel.REGULAR_USE))
    _seed_goal(engine, _goal(_learner_target(CHAIN[2]), _learner_target(INDEPENDENT[2])))
    _store_gap(engine)
    service = _filing_service(engine)

    stored = service.derive_and_file(_scope(), _path_payload())

    # The stored row is the derivation's own document at version 1, and it names the journal head
    # the gap was read at rather than a zero it never observed.
    assert stored.version == 1
    assert stored.steps == service.derive(_scope(), _path_payload()).steps
    assert stored.content_hash == path_content_hash(stored.steps)
    assert _stored_versions(engine) == (1,)
    row = SqliteSkillPathStore(engine).current_path(_scope())
    assert row is not None
    assert row.path == stored
    assert row.updated_at == FIRST_INSTANT

    # A repeated read at the same pins answers the stored row unchanged: same version, same bytes,
    # and no second row. The clock refuses to be read, so no instant could have been stamped.
    repeated = _filing_service(engine, clock=_UnreadClock()).derive_and_file(
        _scope(), _path_payload()
    )
    assert repeated == stored
    assert repeated.model_dump_json() == stored.model_dump_json()
    assert _stored_versions(engine) == (1,)


def test_a_pinned_read_files_nothing(engine: Engine) -> None:
    """A read that pins versions reviews a proposed derivation, so it stores no row."""
    _seed_profile(engine, (INDEPENDENT[2], SelfReportedLevel.BASICS))
    _seed_goal(engine, _goal(_learner_target(INDEPENDENT[2])))
    gap = _store_gap(engine)
    before = _family_counts(engine)
    service = _filing_service(engine, clock=_UnreadClock())

    pinned = service.derive_and_file(
        _scope(), _path_payload(goal_version=1, profile_version=1, gap_watermark=gap.watermark)
    )

    assert pinned.version == 1
    assert pinned.steps
    # No row was filed and no family moved, and the storing clock was never read at all.
    assert _stored_versions(engine) == ()
    assert _family_counts(engine) == before
    # Each single pin is a pin as well, so none of the three files on its own.
    for payload in (
        _path_payload(goal_version=1),
        _path_payload(profile_version=1),
        _path_payload(gap_watermark=gap.watermark),
    ):
        service.derive_and_file(_scope(), payload)
    assert _stored_versions(engine) == ()
    assert _family_counts(engine) == before


def test_a_refused_derivation_files_nothing(engine: Engine) -> None:
    """A catalogued-gap and a cyclic-graph refusal both raise before anything is filed."""
    cyclic = _cyclic_catalog()
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(INDEPENDENT[0]), _learner_target(INDEPENDENT[1])))
    # A gap written by another build names a skill this catalogue does not hold, so the derivation
    # refuses it. It is filed directly because I5.04 already refuses such a target.
    SqliteGoalGapStore(engine).store_gap(
        _scope(),
        GoalGap(
            goal_version=1,
            graph_version=_catalog().graph_version(),
            profile_version=1,
            policy_version=EVIDENCE_POLICY_VERSION,
            watermark=0,
            target_count=1,
            evidenced_count=0,
            missing_count=0,
            unknown_count=1,
            self_reported_count=0,
            items=(
                GoalGapItem(
                    skill_id=UNCATALOGUED_SKILL,
                    basis=TargetBasis.LEARNER_ADDED,
                    state=GoalGapState.UNKNOWN,
                    reason="the stored gap names a skill this build cannot describe.",
                ),
            ),
        ),
        stored_at=FIRST_INSTANT,
    )
    before = _family_counts(engine)
    service = _filing_service(engine, clock=_UnreadClock())

    with pytest.raises(ValidationFailure) as not_covered:
        service.derive_and_file(_scope(), _path_payload())

    assert not_covered.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert _stored_versions(engine) == ()
    assert _family_counts(engine) == before

    # The cycle case reaches the same conclusion: the refusal is raised by the pure derivation, so
    # the filing step is never entered.
    _store_gap(engine, cyclic)
    with pytest.raises(ValidationFailure) as cyclic_refusal:
        _filing_service(engine, cyclic, clock=_UnreadClock()).derive_and_file(
            _scope(), _path_payload()
        )

    assert cyclic_refusal.value.code is ErrorCode.INVALID_DOCUMENT
    assert _stored_versions(engine) == ()
    assert _family_counts(engine) == before


def test_a_second_derivation_at_new_pins_files_the_next_version(engine: Engine) -> None:
    """A derivation at new pins is filed at `current + 1`, so two rows never share version 1."""
    claimed = INDEPENDENT[2]
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(claimed)))
    _store_gap(engine)
    first = _filing_service(engine).derive_and_file(_scope(), _path_payload())
    assert first.version == 1

    # The profile moves: the claimed skill becomes a self-report, so its three study steps collapse
    # into one validation and the derivation at the new profile version is a different document.
    _seed_profile(engine, (claimed, SelfReportedLevel.PROJECT_USE), version=2)
    _store_gap(engine)
    second = _filing_service(engine).derive_and_file(_scope(), _path_payload())

    assert second.version == 2
    assert second.profile_version == 2
    assert second.content_hash == path_content_hash(second.steps)
    assert second.content_hash != first.content_hash
    assert _stored_versions(engine) == (1, 2)
    # Both rows stay readable at their own version, which is what the versioned key buys.
    store = SqliteSkillPathStore(engine)
    assert store.stored_path(_scope(), 1) is not None
    first_row = store.stored_path(_scope(), 1)
    assert first_row is not None
    assert first_row.path == first
    current_row = store.current_path(_scope())
    assert current_row is not None
    assert current_row.path == second
    # A repeat at the new pins answers the stored successor instead of allocating a third version.
    assert (
        _filing_service(engine, clock=_UnreadClock()).derive_and_file(_scope(), _path_payload())
        == second
    )
    assert _stored_versions(engine) == (1, 2)


def test_a_goal_revision_that_adds_no_step_still_files_the_next_version(engine: Engine) -> None:
    """A new goal version that orders the same steps is filed again, not answered as the old pin.

    `content_hash` is over the steps alone, so the identity a repeated read relies on is the pins
    *and* the digest: a revision that leaves the order untouched must still file its successor,
    otherwise the current path would keep naming a goal version the journey no longer holds.
    """
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(INDEPENDENT[0])))
    _store_gap(engine)
    first = _filing_service(engine).derive_and_file(_scope(), _path_payload())
    assert first.goal_version == 1

    # A second goal version that states the same single target, so the derived steps are identical.
    _seed_goal(engine, _goal(_learner_target(INDEPENDENT[0]), version=2, title="Same target"))
    _store_gap(engine)
    second = _filing_service(engine).derive_and_file(_scope(), _path_payload())

    # The steps are the same document, and the pins are not: the successor is filed at version 2.
    assert second.content_hash == first.content_hash
    assert second.steps == first.steps
    assert second.goal_version == 2
    assert second.version == 2
    assert _stored_versions(engine) == (1, 2)
    # A repeat at those pins answers the successor, and the pinned version 1 stays readable.
    assert (
        _filing_service(engine, clock=_UnreadClock()).derive_and_file(_scope(), _path_payload())
        == second
    )
    assert _stored_versions(engine) == (1, 2)
