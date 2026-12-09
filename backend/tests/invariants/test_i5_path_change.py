"""I5.06 invariants: preview a path change and apply exactly the approved diff.

ADR-014 §8 makes a change a preview and then an approval, and D-40 keeps one diff vocabulary with
the P.04 plan revision review. Every test below pins one of those rules against a real migrated
SQLite file and the real stores, and every path is derived through I5.05's service and filed through
the path cache rather than hand-built, so a preview can only describe a path the derivation
publishes.

* **Preview is read-only.** It reports added, removed and reordered step keys against the path the
  request names, at the goal and profile versions the request pins; it writes no row, moves no path
  version and reads no clock.
* **A stale expectation is refused before any work.** An `expected_path_version` that is not the
  stored one is `STALE_VERSION`, and a goal or a profile that moved after the preview makes the
  approval `STALE_VERSION` too, because the diff it recomputes is no longer the approved one.
* **Apply stores the next version and nothing else.** The stored document is the derivation's own
  at `current + 1`, prior paths stay readable, and the goal, profile, record and gap rows are
  untouched.
* **A declination is unrepresentable.** `ApplyPathChangePayload.approved` is `Literal[True]`, so
  there is no payload for a declination and a caller that never calls `apply` writes nothing.
* **A removal names affected evidence and deletes nothing.** A removed step whose skill the
  candidate gap reports as evidenced names those records; every record stays addressable.
* **A replay returns the stored version.** The second identical approval returns the stored path
  without a second row and without reading the clock.

Everything is synthetic and offline. Skill identifiers are read from the composed reviewed catalogue
and each scenario asserts the path or gap state it is built from first, so a seed or graph revision
can make a positive case fail rather than pass for the wrong reason.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, func, insert, select, update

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
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapState
from roleward.engine.contracts.knowledge import KnowledgeStatus, RelationBasis
from roleward.engine.contracts.path import (
    PathChangePreview,
    PathChangeRequest,
    PathStep,
    SkillPathVersion,
    StepKind,
    path_content_hash,
    step_key_for,
)
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import (
    ProfileSkill,
    SelfReportedLevel,
    SkillProfileVersion,
)
from roleward.engine.ports.store import InvalidDocumentFailure, NotFoundFailure
from roleward.engine.runtime.errors import ConflictFailure, RolewardError
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog
from roleward.engine.runtime.goal_gap import (
    GOAL_GAP_EVIDENCE_SCOPE,
    GOAL_GAP_PROJECTION_KIND,
    GoalGapService,
    gap_key,
)
from roleward.engine.runtime.knowledge_graph import EdgeProvenance, GraphEdge, KnowledgeGraph
from roleward.engine.runtime.learning_path import PATH_POLICY_VERSION, LearningPathService
from roleward.engine.runtime.operation_registry import (
    APPLY_PATH_CHANGE,
    PREVIEW_PATH_CHANGE,
    ApplyPathChangePayload,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
)
from roleward.engine.runtime.path_change import (
    SKILL_PATH_PROJECTION_KIND,
    PathChangeService,
    path_change_preview,
)

#: The owner every seeded row belongs to.
OWNER: Final[str] = "owner-i5-path-change-lane-a"

#: A second owner, used only to prove a journey cannot be read across accounts.
OTHER_OWNER: Final[str] = "owner-i5-path-change-lane-a-other"

#: The journey the path changes are scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000002001"

#: A second journey of `OWNER`, with no goal, so an absent path can be proven for a visible journey.
EMPTY_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000002002"

#: A journey of `OTHER_OWNER`, which carries no path of this owner's.
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000002003"

#: The reviewed prerequisite chain one target pulls in whole.
#:
#: The reviewed graph states that `skill:http-retry-with-backoff` requires `skill:api-idempotency`,
#: which requires `skill:concurrency-fundamentals`, so one target gives three skills of work.
CHAIN: Final[tuple[str, ...]] = (
    "skill:api-idempotency",
    "skill:concurrency-fundamentals",
    "skill:http-retry-with-backoff",
)

#: The chain in the order the reviewed edges require: foundation, middle, dependant.
CHAIN_ORDER: Final[tuple[str, ...]] = (
    "skill:concurrency-fundamentals",
    "skill:api-idempotency",
    "skill:http-retry-with-backoff",
)

#: A reviewed skill with no prerequisite; the reshaping revision moves it behind `SECOND`.
FIRST: Final[str] = "skill:relational-schema-design"

#: A second independent reviewed skill, which the reshaping revision promotes ahead of `FIRST`.
SECOND: Final[str] = "skill:structured-logging"

#: A third independent reviewed skill, which the reshaping revision drops entirely.
DROPPED: Final[str] = "skill:session-authentication"

#: A reviewed skill that depends on `FIRST`, added by the reshaping revision.
ADDED: Final[str] = "skill:sql-query-indexing"

#: Objective identifier addressing one skill at one depth.
OBJECTIVE_APPLY: Final[str] = "objective:path-change-apply-the-skill"

#: The activity and rubric the synthetic judgements name; no activity record is needed to judge.
PATH_ACTIVITY: Final[str] = "activity:0300a000-0000-7000-8000-000000000081"

#: The rubric the synthetic judgements name.
PATH_RUBRIC: Final[str] = "rubric:path-change-record"

#: The rubric version every judged record in this module names.
PATH_RUBRIC_VERSION: Final[str] = "path-change-rubric-v1"

#: First commit instant every seeded row uses.
FIRST_INSTANT: Final[datetime] = datetime(2026, 12, 9, 9, 0, tzinfo=UTC)

#: A later instant, so a second write is visibly a different commit.
SECOND_INSTANT: Final[datetime] = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)

#: Fixed instant the synthetic evidence claims it observed its answer at.
OBSERVED_AT: Final[datetime] = datetime(2026, 12, 9, 11, 0, tzinfo=UTC)

#: Text a seeded anchor row records; the value is irrelevant to a path.
ANCHOR_CREATED_AT: Final[str] = FIRST_INSTANT.isoformat()

#: The depth a target asks for when a scenario needs a stated depth.
STATED_DEPTH: Final[str] = "apply"

#: The step kinds an uncovered skill contributes, in the order the learner works them.
#:
#: "Uncovered" here means `unknown`: nothing has established the skill's coverage, so the path
#: policy confirms it with one `validate` step before it is studied, applied and demonstrated.
_UNCOVERED: Final[tuple[StepKind, ...]] = (
    StepKind.VALIDATE,
    StepKind.LEARN,
    StepKind.PRACTISE,
    StepKind.ASSESS,
)

#: The study-apply-demonstrate chain alone, which a claimed or evidenced skill does not keep.
_STUDY: Final[tuple[StepKind, ...]] = (StepKind.LEARN, StepKind.PRACTISE, StepKind.ASSESS)


def _journey_row(
    journey_id: str, owner_id: str, title: str, *, status: str = "active"
) -> dict[str, object]:
    """Build one `journeys` row for a synthetic journey.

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
                    _journey_row(JOURNEY, OWNER, "Path-change journey"),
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
        The scope every operation takes as its own argument.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _catalog() -> GoalCatalog:
    """Load the composed reviewed catalogue the derivations pin versions from.

    Returns:
        The catalogue the composition serves, loaded from the committed documents.
    """
    return load_goal_catalog()


class _FixedClock:
    """Adapter instant source that always returns one scripted instant."""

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


class _CountingClock:
    """Clock that counts its reads, so a read-only call and a write can be told apart.

    A preview must read no instant at all, and an apply must read exactly one and only when it is
    about to write; counting proves both without inspecting the implementation.
    """

    def __init__(self, instant: datetime = SECOND_INSTANT) -> None:
        """Bind the instant handed out and start the counter at zero.

        Args:
            instant: Timezone-aware instant every read returns.
        """
        self._instant = instant
        self.reads = 0

    def __call__(self) -> datetime:
        """Return the bound instant and count the read.

        Returns:
            The instant the constructor received.
        """
        self.reads += 1
        return self._instant


class _UnreadClock:
    """Clock that fails the test when it is read, for the paths that must not write.

    Typing it as a callable class keeps the annotation honest: `Callable[[], datetime]` is what the
    services hold, and this instance satisfies it while refusing every call.
    """

    def __call__(self) -> datetime:
        """Refuse to hand out an instant.

        Returns:
            Nothing; the call always fails.

        Raises:
            AssertionError: Always, because a preview must never consult a clock.
        """
        raise AssertionError("a path-change preview must not read a clock")


def _learner_target(skill_id: str, *, depth: str = STATED_DEPTH) -> GoalTarget:
    """Build one `learner_added` goal target, which names no employer requirement.

    Args:
        skill_id: Canonical skill the target requires.
        depth: Depth the target asks for.

    Returns:
        The validated target carrying the learner's own basis and the essential priority.
    """
    return GoalTarget(
        skill_id=skill_id,
        basis=TargetBasis.LEARNER_ADDED,
        priority=RequirementPriority.ESSENTIAL,
        depth=depth,
    )


def _goal(*targets: GoalTarget, version: int = 1, title: str | None = None) -> Goal:
    """Build one role goal version carrying exactly the given targets, in the given order.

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
        id="evaluation:0300a000-0000-7000-8000-000000000081",
        attempt_id="attempt:0300a000-0000-7000-8000-000000000081",
        activity_id=PATH_ACTIVITY,
        rubric_id=PATH_RUBRIC,
        rubric_version=PATH_RUBRIC_VERSION,
        criterion_results=(
            CriterionResult(
                criterion_id="rubric:path-change-criterion",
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
            run_id="run:0300a000-0000-7000-8000-000000000082",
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


def _store_gap(engine: Engine, catalog: GoalCatalog | None = None) -> None:
    """Derive the goal gap through I5.04 and file it, which is what a path orders.

    Args:
        engine: This test's engine.
        catalog: Catalogue the gap is derived against, or `None` for the composed one.
    """
    GoalGapService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        catalog=_catalog() if catalog is None else catalog,
        profiles=SqliteSkillProfileStore(engine),
        gaps=SqliteGoalGapStore(engine),
        clock=_FixedClock(),
    ).derive(_scope(), DeriveGoalGapPayload(goal_version=None, profile_version=None))


def _derive(engine: Engine, catalog: GoalCatalog | None = None) -> SkillPathVersion:
    """Derive the journey's current path at the current goal and profile versions.

    The derivation's clock refuses to be read, so a scenario cannot accidentally depend on it.

    Args:
        engine: This test's engine.
        catalog: Catalogue the order is read from, or `None` for the composed one.

    Returns:
        Version 1 of the derived document.
    """
    return LearningPathService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        profiles=SqliteSkillProfileStore(engine),
        catalog=_catalog() if catalog is None else catalog,
        paths=SqliteSkillPathStore(engine),
        clock=_UnreadClock(),
    ).derive(_scope(), DeriveLearningPathPayload())


def _change_service(
    engine: Engine, *, clock: Callable[[], datetime] | None = None
) -> PathChangeService:
    """Build one frozen path-change service over the real stores.

    Args:
        engine: This test's engine.
        clock: Instant source the apply reads, or `None` for one that refuses to be read.

    Returns:
        The service whose two handlers preview and apply a change.
    """
    return PathChangeService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        profiles=SqliteSkillProfileStore(engine),
        catalog=_catalog(),
        paths=SqliteSkillPathStore(engine),
        clock=_UnreadClock() if clock is None else clock,
    )


def _store_path(engine: Engine, path: SkillPathVersion, *, version: int = 1) -> SkillPathVersion:
    """File one derived document at a stored version, as the first derivation's commit would.

    Args:
        engine: This test's engine.
        path: Derived document to file; its steps and pins are kept as they are.
        version: Stored version the row declares.

    Returns:
        The stored document.
    """
    stamped = SkillPathVersion(
        version=version,
        goal_version=path.goal_version,
        graph_version=path.graph_version,
        profile_version=path.profile_version,
        policy_version=path.policy_version,
        steps=path.steps,
        content_hash=path.content_hash,
    )
    return (
        SqliteSkillPathStore(engine)
        .store_path(_scope(), stamped, watermark=0, stored_at=FIRST_INSTANT)
        .stored.path
    )


def _seeded_path(engine: Engine) -> SkillPathVersion:
    """Derive and file version 1 of the journey's path, which a change is reviewed against.

    Args:
        engine: This test's engine.

    Returns:
        The stored version-1 document.
    """
    return _store_path(engine, _derive(engine))


def _request(
    path: SkillPathVersion,
    *,
    goal_version: int | None = None,
    profile_version: int | None = None,
    expected_path_version: int | None = None,
) -> PathChangeRequest:
    """Build one `PathChangeRequest` against a stored path.

    Args:
        path: Stored path version the learner is looking at.
        goal_version: Goal version the change is aimed at, or `None` for the path's own pin.
        profile_version: Profile version the change is reasoned from, or `None` for the path's own.
        expected_path_version: Version the request asserts, or `None` for the path's own version.

    Returns:
        The validated request model the handler narrows to.
    """
    return PathChangeRequest(
        expected_path_version=(
            path.version if expected_path_version is None else expected_path_version
        ),
        goal_version=path.goal_version if goal_version is None else goal_version,
        profile_version=path.profile_version if profile_version is None else profile_version,
    )


def _preview(
    engine: Engine,
    request: PathChangeRequest,
    *,
    clock: Callable[[], datetime] | None = None,
) -> PathChangePreview:
    """Preview one change through the service under test.

    Args:
        engine: This test's engine.
        request: The change to preview.
        clock: Instant source, or `None` for the clock that refuses to be read at all.

    Returns:
        The read-only diff.
    """
    return _change_service(engine, clock=clock).preview(_scope(), request)


def _approval(preview: PathChangePreview) -> ApplyPathChangePayload:
    """Build one `apply_path_change` payload for a reviewed preview.

    Args:
        preview: The diff the learner approved.

    Returns:
        The validated payload model the handler narrows to.
    """
    return ApplyPathChangePayload(
        preview=preview,
        expected_path_version=preview.expected_path_version,
        approved=True,
    )


def _step_keys(path: SkillPathVersion) -> list[str]:
    """Return one path's step keys in its own order.

    Args:
        path: The path document.

    Returns:
        The step keys, so a test compares two orders in one assertion.
    """
    return [step.step_key for step in path.steps]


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


def _projection_count(engine: Engine, kind: str) -> int:
    """Count the stored `projections` rows of one family.

    Args:
        engine: This test's engine.
        kind: Projection family to count.

    Returns:
        The number of rows stored for that family.
    """
    statement = select(func.count()).select_from(PROJECTIONS).where(PROJECTIONS.c.kind == kind)
    with read_transaction(engine) as connection:
        return connection.execute(statement).scalar_one()


def _family_counts(engine: Engine) -> tuple[int, ...]:
    """Count the rows of every family a refused preview or apply must leave alone.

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
        error: Failure raised by a preview or an apply.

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
        A catalogue whose `graph_version()` still equals the composed one.
    """
    base = _catalog()
    provenance = EdgeProvenance(
        publisher="synthetic probe",
        reference="in-memory cycle probe, never committed",
        version="1",
        licence="internal",
        permission_basis="pedagogical_inference",
    )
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
        for source, target in ((FIRST, DROPPED), (DROPPED, FIRST))
    )
    graph = KnowledgeGraph(
        version=base.graph.version,
        seed_version=base.graph.seed_version,
        review_status=base.graph.review_status,
        edges=tuple(sorted((*base.graph.edges, *extra), key=GraphEdge.sort_key)),
    )
    return GoalCatalog(seed=base.seed, graph=graph, templates=base.templates)


def _baseline(engine: Engine) -> SkillPathVersion:
    """Seed the reviewed baseline the reshaping revision is measured against.

    The journey holds one empty profile version, one goal version whose targets order the three
    independent skills before the prerequisite chain, the stored gap those pins derive, and version
    1 of the path. Every skill is uncovered, so each carries a leading validation and then the
    study-apply-demonstrate chain, and the goal's own target order decides the sequence of the
    independents.

    Args:
        engine: This test's engine.

    Returns:
        The stored version-1 path.
    """
    _seed_profile(engine)
    _seed_goal(
        engine,
        _goal(
            _learner_target(CHAIN[2]),
            _learner_target(FIRST),
            _learner_target(DROPPED),
            _learner_target(SECOND),
        ),
    )
    _store_gap(engine)
    path = _seeded_path(engine)
    # The scenario's own baseline, asserted first: the goal's target order is the path's skill
    # order, and the independent skills precede the chain the last target pulls in.
    assert _step_keys(path) == [
        *(
            step_key_for(skill_id, kind)
            for skill_id in (FIRST, DROPPED, SECOND)
            for kind in _UNCOVERED
        ),
        *(step_key_for(skill_id, kind) for skill_id in CHAIN_ORDER for kind in _UNCOVERED),
    ]
    return path


def _reshaped(engine: Engine) -> None:
    """File the goal revision and gap that drops a target, adds one and reorders the rest.

    The revision lists `SECOND` first, `FIRST` second and a new skill that depends on `FIRST` third;
    `DROPPED` is gone. The two surviving independents therefore swap positions, which is the
    reordering the preview must state.

    Args:
        engine: This test's engine.
    """
    _seed_goal(
        engine,
        _goal(
            _learner_target(SECOND),
            _learner_target(FIRST),
            _learner_target(ADDED),
            _learner_target(CHAIN[2]),
            version=2,
        ),
    )
    _store_gap(engine)


# --- Preview: the diff -------------------------------------------------------------------------


def test_a_preview_reports_added_removed_and_reordered_step_keys(engine: Engine) -> None:
    """One revision states all three kinds of difference, each key under exactly one of them."""
    path = _baseline(engine)
    _reshaped(engine)

    preview = _preview(engine, _request(path, goal_version=2))

    expected_removed = tuple(step_key_for(DROPPED, kind) for kind in _UNCOVERED)
    expected_added = tuple(step_key_for(ADDED, kind) for kind in _UNCOVERED)
    assert preview.expected_path_version == path.version
    assert preview.removed == expected_removed
    assert preview.added == expected_added
    # `SECOND` and `FIRST` swap places while both stay, so they are reported as reordered rather
    # than as added or removed, and the chain that now follows them keeps its own internal order.
    assert step_key_for(SECOND, StepKind.LEARN) in preview.reordered
    assert step_key_for(FIRST, StepKind.LEARN) in preview.reordered
    assert step_key_for(FIRST, StepKind.ASSESS) in preview.reordered
    reported = [*preview.added, *preview.removed, *preview.reordered]
    # No step is reported twice, which the contract itself enforces, and no key is invented: every
    # reported key belongs to one of the two paths.
    assert len(set(reported)) == len(reported)
    assert set(reported) <= set(_step_keys(path)) | set(preview.added)
    # The keys the preview did not report are exactly the shared steps that kept their place.
    shared_before = [key for key in _step_keys(path) if key not in set(preview.removed)]
    shared_after = [key for key in _step_keys(_derive(engine)) if key not in preview.added]
    unchanged = {
        before for before, after in zip(shared_before, shared_after, strict=True) if before == after
    }
    assert unchanged == set(shared_before) - set(preview.reordered)


def test_a_preview_writes_nothing_and_changes_no_path_version(engine: Engine) -> None:
    """The read-only call stores no row, moves no version and reads no clock value."""
    path = _baseline(engine)
    _reshaped(engine)
    before = _family_counts(engine)
    clock = _CountingClock()

    preview = _preview(engine, _request(path, goal_version=2), clock=clock)

    assert preview.added
    # The clock the apply would read was never consulted, so nothing could have been stamped.
    assert clock.reads == 0
    assert _family_counts(engine) == before
    stored = SqliteSkillPathStore(engine).current_path(_scope())
    assert stored is not None
    assert stored.path == path
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 1


def test_a_stale_expected_path_version_is_refused_before_any_work(engine: Engine) -> None:
    """A request naming another path version is `STALE_VERSION`, with nothing derived or written."""
    path = _baseline(engine)
    _reshaped(engine)
    before = _family_counts(engine)
    service = _change_service(engine)

    with pytest.raises(ConflictFailure) as raised:
        service.preview(_scope(), _request(path, goal_version=2, expected_path_version=9))

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert dict(raised.value.details) == {"expected_version": 9, "actual_version": 1}
    assert raised.value.retryable is True
    assert _family_counts(engine) == before
    # The stored version's own expectation is accepted, so the refusal is about the version only.
    assert service.preview(_scope(), _request(path, goal_version=2)).expected_path_version == 1


# --- Apply: exactly the shown diff -------------------------------------------------------------


def test_applying_the_preview_stores_the_next_path_version(engine: Engine) -> None:
    """An approved preview files the derived document at `current + 1`, reading the clock once."""
    path = _baseline(engine)
    _reshaped(engine)
    preview = _preview(engine, _request(path, goal_version=2))
    clock = _CountingClock()
    service = _change_service(engine, clock=clock)

    stored = service.apply(_scope(), _approval(preview))

    assert stored.version == 2
    assert stored.goal_version == 2
    assert stored.profile_version == path.profile_version
    assert stored.policy_version == path.policy_version
    assert clock.reads == 1
    # The stored document is the derivation's own, step for step, at the new version.
    assert stored.steps == _derive(engine).steps
    assert stored.content_hash == path_content_hash(stored.steps)
    current = SqliteSkillPathStore(engine).current_path(_scope())
    assert current is not None
    assert current.path == stored
    assert current.updated_at == SECOND_INSTANT
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 2


def test_the_applied_change_equals_the_previewed_diff(engine: Engine) -> None:
    """The stored successor differs from the reviewed path by exactly the approved diff."""
    path = _baseline(engine)
    _reshaped(engine)
    preview = _preview(engine, _request(path, goal_version=2))

    stored = _change_service(engine, clock=_CountingClock()).apply(_scope(), _approval(preview))

    # Recomputed from the two stored documents, the diff is the one that was approved.
    recomputed = path_change_preview(
        current=path,
        candidate=stored,
        gap=_stored_gap(engine, stored),
    )
    assert recomputed == preview
    assert set(_step_keys(stored)) - set(_step_keys(path)) == set(preview.added)
    assert set(_step_keys(path)) - set(_step_keys(stored)) == set(preview.removed)
    # Every shared step whose relative position the change moved is reported, and no other.
    shared_after = [key for key in _step_keys(stored) if key in set(_step_keys(path))]
    shared_before = [key for key in _step_keys(path) if key in set(_step_keys(stored))]
    moved = {key for position, key in enumerate(shared_after) if key != shared_before[position]}
    assert set(preview.reordered) == moved


def _stored_gap(engine: Engine, path: SkillPathVersion) -> GoalGap:
    """Read the stored gap the given path version pinned, through the real adapter.

    Args:
        engine: This test's engine.
        path: Path document whose four pins address the gap.

    Returns:
        The stored gap document.
    """
    stored = SqliteGoalGapStore(engine).stored_gap(
        _scope(),
        gap_key(
            path.goal_version, path.graph_version, path.profile_version, EVIDENCE_POLICY_VERSION
        ),
    )
    assert stored is not None
    return stored.gap


def test_a_goal_or_profile_moved_since_the_preview_is_refused(engine: Engine) -> None:
    """A diff reviewed against older pins cannot be approved once those pins moved."""
    path = _baseline(engine)
    _reshaped(engine)
    preview = _preview(engine, _request(path, goal_version=2))
    service = _change_service(engine, clock=_CountingClock())

    # The profile moves: `FIRST` is now claimed, so its four uncovered steps become one validation
    # and the candidate differs from the approved path by a change the learner never reviewed.
    _seed_profile(engine, (FIRST, SelfReportedLevel.PROJECT_USE), version=2)
    _store_gap(engine)
    after_profile = _family_counts(engine)

    with pytest.raises(ConflictFailure) as profile_moved:
        service.apply(_scope(), _approval(preview))

    assert profile_moved.value.code is ErrorCode.STALE_VERSION
    assert dict(profile_moved.value.details) == {"field": "preview"}
    assert profile_moved.value.retryable is True
    assert _family_counts(engine) == after_profile
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 1

    # The goal moves too: a third version adds another target, so the recomputed diff grows again.
    _seed_goal(
        engine,
        _goal(
            _learner_target(FIRST),
            _learner_target(CHAIN[2]),
            _learner_target(ADDED),
            _learner_target(DROPPED),
            version=3,
        ),
    )
    _store_gap(engine)
    after_goal = _family_counts(engine)

    with pytest.raises(ConflictFailure) as goal_moved:
        service.apply(_scope(), _approval(preview))

    assert goal_moved.value.code is ErrorCode.STALE_VERSION
    assert dict(goal_moved.value.details) == {"field": "preview"}
    assert _family_counts(engine) == after_goal
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 1


def test_a_declined_or_unapproved_change_writes_nothing(engine: Engine) -> None:
    """A preview nobody applies writes nothing, and a declination has no payload at all."""
    path = _baseline(engine)
    _reshaped(engine)
    before = _family_counts(engine)

    declined = _preview(engine, _request(path, goal_version=2))

    assert declined.added
    assert _family_counts(engine) == before
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 1
    # A declination is not representable, so there is no payload a client could send for one.
    with pytest.raises(ValidationError):
        ApplyPathChangePayload.model_validate(
            {
                "preview": declined.model_dump(mode="json"),
                "expected_path_version": declined.expected_path_version,
                "approved": False,
            }
        )
    # And a preview cannot be approved against a path version other than the one it describes.
    with pytest.raises(ValidationError):
        ApplyPathChangePayload.model_validate(
            {
                "preview": declined.model_dump(mode="json"),
                "expected_path_version": declined.expected_path_version + 1,
                "approved": True,
            }
        )
    assert _family_counts(engine) == before


def test_prior_path_versions_plans_and_evidence_stay_readable(engine: Engine) -> None:
    """An approved change adds a version and leaves every other row readable and unchanged."""
    path = _baseline(engine)
    _reshaped(engine)
    preview = _preview(engine, _request(path, goal_version=2))
    before = _family_counts(engine)

    stored = _change_service(engine, clock=_CountingClock()).apply(_scope(), _approval(preview))

    assert stored.version == 2
    # The version the learner reviewed is still stored, unchanged and readable by version.
    previous = SqliteSkillPathStore(engine).stored_path(_scope(), path.version)
    assert previous is not None
    assert previous.path == path
    # The removed steps are still addressable through the prior version, not deleted from it.
    assert set(_step_keys(previous.path)) & set(preview.removed) == set(preview.removed)
    # Only the path family grew: goals, records, events and profiles are exactly as they were, so no
    # plan change, no evidence write and no goal or profile version was written by this approval.
    assert _family_counts(engine) == (before[0], before[1], before[2] + 1, before[3], before[4])
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 2
    # Two gaps, one per goal version the scenarios derived; this approval wrote neither.
    assert _projection_count(engine, GOAL_GAP_PROJECTION_KIND) == 2


def test_a_replayed_apply_returns_the_stored_path_without_a_second_row(engine: Engine) -> None:
    """A retried approval returns the stored successor, writing nothing and reading no clock."""
    path = _baseline(engine)
    _reshaped(engine)
    preview = _preview(engine, _request(path, goal_version=2))
    first = _change_service(engine, clock=_CountingClock()).apply(_scope(), _approval(preview))
    after_first = _family_counts(engine)
    replay_clock = _CountingClock()

    replayed = _change_service(engine, clock=replay_clock).apply(_scope(), _approval(preview))

    assert replayed == first
    assert replay_clock.reads == 0
    assert _family_counts(engine) == after_first
    # A different diff of the same predecessor is stale, not a second application of an approval.
    different = PathChangePreview(
        expected_path_version=preview.expected_path_version,
        added=preview.added,
        removed=preview.removed,
    )
    with pytest.raises(ConflictFailure) as raised:
        _change_service(engine).apply(_scope(), _approval(different))
    assert raised.value.code is ErrorCode.STALE_VERSION
    assert dict(raised.value.details) == {"expected_version": 1, "actual_version": 2}
    assert _family_counts(engine) == after_first


def test_a_path_stored_under_the_first_policy_stays_readable_beside_the_second(
    engine: Engine,
) -> None:
    """A v1 row keeps its keys and pins; the new table adds a version, not a rewrite."""
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(FIRST)))
    _store_gap(engine)
    # The document `path-policy/v1` produced for one unknown skill: study, apply, demonstrate and no
    # leading validation. Built by hand because the derivation no longer produces that table, and
    # this row stands for a path a learner already holds under the old policy.
    v1_steps = tuple(
        PathStep(
            step_key=step_key_for(FIRST, kind),
            skill_id=FIRST,
            kind=kind,
            prerequisite_step_keys=(
                () if index == 0 else (step_key_for(FIRST, _STUDY[index - 1]),)
            ),
        )
        for index, kind in enumerate(_STUDY)
    )
    v1 = _store_path(
        engine,
        SkillPathVersion(
            version=1,
            goal_version=1,
            graph_version=_catalog().graph_version(),
            profile_version=1,
            policy_version="path-policy/v1",
            steps=v1_steps,
            content_hash=path_content_hash(v1_steps),
        ),
    )

    # A read at the same pins derives the v2 table, which differs from the stored row by exactly the
    # leading validation, so it files the next version instead of rewriting the one already held.
    current = LearningPathService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        profiles=SqliteSkillProfileStore(engine),
        catalog=_catalog(),
        paths=SqliteSkillPathStore(engine),
        clock=_FixedClock(),
    ).derive_and_file(_scope(), DeriveLearningPathPayload())
    assert current.version == 2
    assert current.policy_version == PATH_POLICY_VERSION
    assert [step.kind for step in current.steps] == list(_UNCOVERED)
    previous = SqliteSkillPathStore(engine).stored_path(_scope(), v1.version)
    assert previous is not None
    assert previous.path == v1
    # The two versions differ only where the policy differs, so the v1 row stays explainable: its
    # own step keys are unchanged and nothing the learner held was renumbered or replaced.
    assert set(_step_keys(current)) - set(_step_keys(v1)) == {
        step_key_for(FIRST, StepKind.VALIDATE)
    }
    assert set(_step_keys(v1)) <= set(_step_keys(current))


def test_a_self_report_change_keeps_the_validation_and_drops_the_study_steps(
    engine: Engine,
) -> None:
    """A claim replaces the study steps of an uncovered skill with the validation it already has."""
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(CHAIN[2]), _learner_target(FIRST)))
    _store_gap(engine)
    path = _seeded_path(engine)
    validate = step_key_for(FIRST, StepKind.VALIDATE)
    study = tuple(step_key_for(FIRST, kind) for kind in _STUDY)
    assert {validate, *study} <= set(_step_keys(path))

    # The learner now claims the skill, so a new profile version changes what the skill needs. An
    # unknown skill already lists the leading validation a claim asks for, so the claim adds no step
    # and only the three study steps leave the path.
    _seed_profile(engine, (FIRST, SelfReportedLevel.PROJECT_USE), version=2)
    _store_gap(engine)
    preview = _preview(engine, _request(path, profile_version=2))

    assert preview.added == ()
    assert set(preview.removed) == set(study)
    assert validate not in preview.removed
    # No plan exists, so a change of this shape budgets no minutes and touches no rubric.
    assert preview.minutes_delta is None
    assert preview.affected_rubric_ids == ()


def test_a_removed_step_reports_its_evidence_as_affected_but_deletes_nothing(
    engine: Engine,
) -> None:
    """A removal names the accepted evidence covering its skill and keeps every record."""
    evidence_id = "evidence:0300a000-0000-7000-8000-000000000085"
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(CHAIN[2]), _learner_target(FIRST)))
    _store_gap(engine)
    path = _seeded_path(engine)
    uncovered = tuple(step_key_for(FIRST, kind) for kind in _UNCOVERED)
    assert set(uncovered) <= set(_step_keys(path))

    # The learner demonstrates the skill and the goal keeps it as a target, so the candidate gap
    # reports it as evidenced and its steps leave the path.
    _seed_objective(engine, OBJECTIVE_APPLY, FIRST, depth=STATED_DEPTH)
    _seed_judgement(engine, evidence_id=evidence_id, skill_id=FIRST, objective_id=OBJECTIVE_APPLY)
    _seed_goal(
        engine,
        _goal(_learner_target(CHAIN[2]), _learner_target(FIRST), version=2, title="Kept"),
    )
    _store_gap(engine)
    assert _items_state(engine, FIRST) is GoalGapState.EVIDENCED
    records_before = _row_count(engine, RECORDS)

    preview = _preview(engine, _request(path, goal_version=2))

    assert set(preview.removed) == set(uncovered)
    assert preview.affected_evidence_ids == (evidence_id,)
    assert preview.affected_rubric_ids == ()
    # Nothing is deleted: every record row is still stored, the evidence record included.
    assert _row_count(engine, RECORDS) == records_before
    with read_transaction(engine) as connection:
        stored = connection.execute(
            select(RECORDS.c.record_id).where(RECORDS.c.record_id == evidence_id)
        ).all()
    assert [row[0] for row in stored] == [evidence_id]


def _items_state(engine: Engine, skill_id: str) -> GoalGapState:
    """Read the state the stored candidate gap reports for one skill.

    Args:
        engine: This test's engine.
        skill_id: Canonical skill to look up.

    Returns:
        The state of that skill's gap item, so a removal case proves its own premise.
    """
    goal = SqliteGoalStore(engine, clock=_FixedClock()).current(_scope())
    profile = SqliteSkillProfileStore(engine).current(_scope())
    stored = SqliteGoalGapStore(engine).stored_gap(
        _scope(),
        gap_key(goal.version, _catalog().graph_version(), profile.version, EVIDENCE_POLICY_VERSION),
    )
    assert stored is not None
    items = {item.skill_id: item.state for item in stored.gap.items}
    return items[skill_id]


# --- The port's own rules ----------------------------------------------------------------------


def test_an_exact_version_reads_back_and_a_replayed_append_writes_no_row(engine: Engine) -> None:
    """The path cache reads one exact version, replays idempotently and refuses a damaged row."""
    _seed_profile(engine, (FIRST, SelfReportedLevel.BASICS))
    _seed_goal(engine, _goal(_learner_target(FIRST)))
    _store_gap(engine)
    path = _seeded_path(engine)
    store = SqliteSkillPathStore(engine)

    current = store.current_path(_scope())
    assert current is not None
    assert current.path == path
    exact = store.stored_path(_scope(), 1)
    assert exact is not None
    assert exact.path == path
    assert exact.updated_at == FIRST_INSTANT
    assert store.stored_path(_scope(), 2) is None
    # A foreign journey and a journey with no path read exactly like an empty scope.
    assert store.current_path(_scope(journey_id=EMPTY_JOURNEY)) is None
    assert store.current_path(_scope(journey_id=FOREIGN_JOURNEY)) is None
    # A replay of one document returns the stored row and writes no second version.
    replay = store.store_path(_scope(), path, watermark=0, stored_at=SECOND_INSTANT)
    assert replay.written is False
    assert replay.stored.path == path
    assert replay.stored.updated_at == FIRST_INSTANT
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 1
    # A row whose stored hash no longer describes its payload is a document failure, not a path.
    with write_transaction(engine) as connection:
        connection.execute(
            update(PROJECTIONS)
            .where(PROJECTIONS.c.kind == SKILL_PATH_PROJECTION_KIND)
            .values(content_hash="0" * 64)
        )
    with pytest.raises(InvalidDocumentFailure):
        store.current_path(_scope())


def test_a_foreign_or_absent_path_raises_the_identical_not_found(engine: Engine) -> None:
    """An absent path and a foreign journey answer identically; an owner scope holds no path."""
    _seed_profile(engine, (FIRST, SelfReportedLevel.BASICS))
    _seed_goal(engine, _goal(_learner_target(FIRST)))
    _store_gap(engine)
    path = _seeded_path(engine)
    service = _change_service(engine)

    with pytest.raises(NotFoundFailure) as foreign:
        service.preview(_scope(journey_id=FOREIGN_JOURNEY), _request(path))
    with pytest.raises(NotFoundFailure) as empty:
        service.preview(_scope(journey_id=EMPTY_JOURNEY), _request(path))

    assert _failure_shape(foreign.value) == _failure_shape(empty.value)
    assert foreign.value.code is ErrorCode.NOT_FOUND
    assert dict(foreign.value.details) == {}
    # An owner-scoped request names no path at all, which is a composition defect, not an outcome.
    with pytest.raises(ValueError):
        service.preview(_scope(journey_id=None), _request(path))
    with pytest.raises(ValueError):
        service.apply(_scope(journey_id=None), _approval(_preview(engine, _request(path))))
    # The payload cannot name a journey either, and the service binds exactly its two operations.
    with pytest.raises(ValidationError):
        PathChangeRequest.model_validate(
            {
                "expected_path_version": 1,
                "goal_version": 1,
                "profile_version": 1,
                "journey_id": JOURNEY,
            }
        )
    assert set(service.handlers()) == {PREVIEW_PATH_CHANGE, APPLY_PATH_CHANGE}


def test_a_preview_over_a_cyclic_graph_is_refused_and_writes_nothing(engine: Engine) -> None:
    """A candidate the reviewed graph cannot order is a typed refusal, not a stored version."""
    _seed_profile(engine, (FIRST, SelfReportedLevel.BASICS))
    _seed_goal(engine, _goal(_learner_target(FIRST), _learner_target(DROPPED)))
    _store_gap(engine)
    path = _seeded_path(engine)
    _seed_goal(engine, _goal(_learner_target(FIRST), version=2))
    _store_gap(engine)
    before = _family_counts(engine)

    with pytest.raises(RolewardError) as raised:
        PathChangeService(
            goals=SqliteGoalStore(engine, clock=_FixedClock()),
            profiles=SqliteSkillProfileStore(engine),
            catalog=_cyclic_catalog(),
            paths=SqliteSkillPathStore(engine),
            clock=_UnreadClock(),
        ).preview(_scope(), _request(path, goal_version=2))

    assert raised.value.code in {ErrorCode.INVALID_DOCUMENT, ErrorCode.NOT_FOUND}
    assert _family_counts(engine) == before
    # The composed catalogue still previews the same change, so the cycle probe is what was refused.
    assert _preview(engine, _request(path, goal_version=2)).removed


def test_a_preview_over_a_read_materialised_path_writes_nothing_beyond_that_row(
    engine: Engine,
) -> None:
    """A journey whose only path was filed by its read gains no row from a preview or a decline.

    The read materialises version 1, so the preview has a stored path to measure against — which is
    the case this store has to keep pure. The preview writes nothing beyond the row the read filed,
    reads no clock, and a caller that never approves writes nothing at all.
    """
    _seed_profile(engine)
    _seed_goal(engine, _goal(_learner_target(FIRST), _learner_target(SECOND)))
    _store_gap(engine)
    # The read files version 1 through the service the composition binds, not through the adapter.
    path = LearningPathService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        profiles=SqliteSkillProfileStore(engine),
        catalog=_catalog(),
        paths=SqliteSkillPathStore(engine),
        clock=_FixedClock(),
    ).derive_and_file(_scope(), DeriveLearningPathPayload())
    assert path.version == 1
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 1
    before = _family_counts(engine)
    clock = _CountingClock()

    preview = _preview(engine, _request(path), clock=clock)

    # The preview over a read-materialised path is empty in diff terms and moves nothing: the row
    # the read filed is still the only one, and the clock the apply would read was never consulted.
    assert preview.expected_path_version == 1
    assert preview.added == () and preview.removed == () and preview.reordered == ()
    assert clock.reads == 0
    assert _family_counts(engine) == before
    assert _projection_count(engine, SKILL_PATH_PROJECTION_KIND) == 1
    current = SqliteSkillPathStore(engine).current_path(_scope())
    assert current is not None
    assert current.path == path
