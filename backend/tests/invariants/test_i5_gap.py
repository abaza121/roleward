"""I5 goal-layer invariants: the goal section of the shared gap suite (`-k goal`/`-k targets`).

`test_i5_gap.py` is shared by I5.02 (the goal service and its adapter), I5.03 (`edit_goal_targets`)
and I5.04 (`derive_goal_gap`). This module holds the **goal** section only, and the suite is run
with `-k goal` for the statement and `-k targets` for the revision, so each test below pins one
clause of an I5.02 or I5.03 delivery card:

* **The goal pins what it was built from.** `graph_version` comes from the composed catalogue, and a
  project or new-stack goal pins the reviewed template's own document version rather than a version
  a caller claimed, so a later content review cannot silently change what an existing goal required.
* **A role goal derives employer targets from analysed material.** Each target carries the
  `job_requirement` basis plus the requirement identifier *and* record version it came from, so a
  later review of the posting cannot change what the goal required.
* **A template goal derives inferred targets.** Every target carries the template's priority, depth
  and stated action, with `project_template`/`stack_template` as its basis and no requirement
  reference: a template target is never shown as an employer requirement (D-27).
* **Nothing is invented.** An unknown slug is a typed `UNKNOWN_REFERENCE` that writes nothing; a
  role goal whose advert has not been analysed saves **no** targets instead of borrowing a template
  or
  minting a skill; and a role goal cannot name a template at all.
* **Versions are immutable.** A second save appends version 2 and leaves version 1 readable, a
  stale expectation is `STALE_VERSION` with both versions named and no clock read, and a replay
  returns the stored row rather than writing a second one.
* **Absence is not an oracle.** A foreign journey and a journey with no goal raise the identical
  argument-less `NOT_FOUND`, and one exact version cannot be read across journeys.
* **One row family.** `set_goal` writes one `goals` row: no plan document, no projection, no journal
  event and no `records` row, and it reads neither the skill profile nor any evidence.

I5.03 adds the revision clauses, in the `TestGoalTargets` group whose name is what `-k targets`
selects:

* **A revision is one auditable version.** `edit_goal_targets` appends exactly one goal version
  carrying the previous statement and provenance unchanged, and the version it replaced stays byte
  identical and readable.
* **A learner-added target is labelled as one.** It carries the `learner_added` basis, no
  requirement reference, the honest `uncertain` priority and the fixed "no depth stated" sentence,
  because the revision states neither a priority nor a depth.
* **Removing a target deletes no employer record.** A removed `job_requirement` target leaves its
  requirement record and every evidence row exactly as stored; reporting the requirement as
  uncovered is the gap's job (I5.04), not the goal edit's.
* **Nothing is invented and nothing is dropped.** An uncatalogued added skill and a removal of a
  target the goal does not carry are typed refusals that write nothing, a stale expectation is
  `STALE_VERSION` with no clock read, and a foreign journey and an absent goal raise the identical
  `NOT_FOUND`.
* **One row family again.** A revision writes one `goals` row: no requirement, evidence, projection,
  event, plan or catalogue row.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys, the busy timeout and the version check behave exactly as the
demo deployment does. Skill identifiers and template slugs are read from the composed reviewed
catalogue rather than hard-coded, so a seed or template revision can only make a positive case fail,
never pass for the wrong reason. No model is constructed and the suite's network guard blocks any
attempt to reach one.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import Engine, Table, func, insert, select

from roleward.adapters.persistence.goals import SqliteGoalStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    CANONICAL_ALIASES,
    CANONICAL_ENTRIES,
    EVENTS,
    GOALS,
    JOURNEYS,
    OWNERS,
    PLAN_DOCUMENTS,
    PROJECTIONS,
    RECORDS,
    SKILL_PROFILES,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.composition import EngineComposition
from roleward.api.settings import Settings
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.goal import Goal, GoalTarget, GoalType, TargetBasis
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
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
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    NotFoundFailure,
    RecordType,
)
from roleward.engine.runtime.errors import RolewardError, ValidationFailure
from roleward.engine.runtime.facade import OperationOptions
from roleward.engine.runtime.goal import (
    LEARNER_ADDED_PRIORITY,
    LEARNER_UNSTATED_TARGET_DEPTH,
    UNSTATED_TARGET_DEPTH,
    GoalService,
)
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog
from roleward.engine.runtime.goal_templates import GoalTemplate, GoalTemplateType
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.operation_registry import (
    DESCRIBE_CONTRACTS,
    EDIT_GOAL_TARGETS,
    GET_GOAL,
    SET_GOAL,
    EditGoalTargetsPayload,
    GetGoalPayload,
    SetGoalPayload,
    reviewed_skill_ids,
)

#: The owner every seeded row belongs to; the account anchor a journey hangs off.
OWNER: Final[str] = "owner-i5-goal-lane-a"

#: A second owner, used only to prove a journey cannot be read or written across accounts.
OTHER_OWNER: Final[str] = "owner-i5-goal-lane-a-other"

#: The journey the goal operations are scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000901"

#: A second journey of `OWNER`, with no goal, so absence can be proven for a visible journey.
EMPTY_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000902"

#: A journey of `OTHER_OWNER`, which carries no goal of this owner's.
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000903"

#: The `source:<uuid7>` snapshot identifier of the journey's saved job text.
JOB_SNAPSHOT: Final[str] = "source:0190f3a0-0000-7000-8000-000000000911"

#: A second saved source of the same journey, which is not the analysed job advert.
OTHER_SNAPSHOT: Final[str] = "source:0190f3a0-0000-7000-8000-000000000912"

#: Identifiers of the two employer requirements the snapshot's analysis minted.
FIRST_REQUIREMENT: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000921"
SECOND_REQUIREMENT: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000922"
UNMAPPED_REQUIREMENT: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000923"

#: The saved job text, whose exact bytes the snapshot's content hash covers.
JOB_TEXT: Final[str] = (
    "Backend engineer for a payments platform.\n"
    "You will design idempotent HTTP APIs and tune SQL queries against a relational schema.\n"
    "Experience with structured logging is welcome.\n"
)

#: The exact posting passage the explicit requirement quotes.
QUOTED_PASSAGE: Final[str] = "design idempotent HTTP APIs"

#: First commit instant every save in this module uses; later ones step forward from it.
FIRST_INSTANT: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)

#: Text a seeded anchor row records; the value is irrelevant to a goal.
ANCHOR_CREATED_AT: Final[str] = FIRST_INSTANT.isoformat()

#: The depth one requirement states, so a target can be proven to carry the record's own depth.
STATED_DEPTH: Final[str] = "apply and debug"

#: A template slug no reviewed template carries, so a derivation cannot silently resolve it.
UNKNOWN_SLUG: Final[str] = "no-reviewed-goal-template"

#: A grammar-valid skill identifier no reviewed catalogue entry carries.
#:
#: `SkillId` accepts it, so it is refused by the catalogue rule rather than by the identifier
#: grammar: the service's own membership proof is what these tests exercise.
UNCATALOGUED_SKILL: Final[str] = "skill:no-reviewed-catalogue-entry"

#: The learner's own wording for what an added target is demonstrated by.
ADDED_ACTION: Final[str] = "Build one small service that uses it and explain the trade-offs."

#: Tables a goal save must never add a row to: derived state, journal, plan and profile families.
UNTOUCHED_FAMILIES: Final[dict[str, Table]] = {
    "records": RECORDS,
    "projections": PROJECTIONS,
    "events": EVENTS,
    "plan_documents": PLAN_DOCUMENTS,
    "skill_profiles": SKILL_PROFILES,
}


def _catalogued_skills(limit: int = 3) -> tuple[str, ...]:
    """Return canonically ordered skill identifiers the reviewed catalogue holds.

    Args:
        limit: How many identifiers to return; the committed seed holds far more than these tests
            need.

    Returns:
        The first `limit` `skill:` identifiers in ascending order, so a goal built from them
        satisfies the contract's own ordering without a test sorting anything itself.
    """
    skills = sorted(
        identifier for identifier in reviewed_skill_ids() if identifier.startswith("skill:")
    )
    assert len(skills) >= limit, "the committed seed carries too few skill entries for these tests"
    return tuple(skills[:limit])


def _template_for(catalog: GoalCatalog, goal_type: GoalType) -> GoalTemplate:
    """Return one reviewed template serving a goal type, deterministically chosen.

    Args:
        catalog: Composed reviewed catalogue the goal derives from.
        goal_type: `project` or `new_stack`.

    Returns:
        The template of that type with the most targets, ties broken by slug, so the assertion reads
        the widest reviewed template and two runs choose the same one.

    Raises:
        AssertionError: If the document holds no template of that type, which would mean the
            committed template set no longer covers a goal type these tests derive.
    """
    wanted = GoalTemplateType(goal_type.value)
    candidates = tuple(
        template for template in catalog.templates.templates if template.type is wanted
    )
    assert candidates, f"the reviewed template document holds no {goal_type.value} template"
    return sorted(candidates, key=lambda template: (-len(template.targets), template.slug))[0]


def _payload(**overrides: object) -> SetGoalPayload:
    """Build one valid `set_goal` payload for a project goal.

    Args:
        **overrides: Field values a test replaces on the project example.

    Returns:
        The validated payload model the handler narrows to.
    """
    catalog = load_goal_catalog()
    fields: dict[str, object] = {
        "type": GoalType.PROJECT,
        "title": "Ship an idempotent write endpoint",
        "outcome": "An endpoint I can retry safely, built and explained end to end.",
        "template_slug": _template_for(catalog, GoalType.PROJECT).slug,
        "expected_version": None,
    }
    fields.update(overrides)
    return SetGoalPayload.model_validate(fields)


def _role_payload(**overrides: object) -> SetGoalPayload:
    """Build one valid `set_goal` payload for a role goal naming the saved advert.

    Args:
        **overrides: Field values a test replaces on the role example.

    Returns:
        The validated payload model the handler narrows to.
    """
    fields: dict[str, object] = {
        "type": GoalType.ROLE,
        "title": "Backend API engineer",
        "outcome": "Build and explain a retry-safe payments API.",
        "job_snapshot_ref": JOB_SNAPSHOT,
        "expected_version": None,
    }
    fields.update(overrides)
    return SetGoalPayload.model_validate(fields)


def _uncarried_skill(goal: Goal) -> str:
    """Return the first catalogued skill one stored goal does not already target.

    Args:
        goal: The stored goal version a revision is asserted against.

    Returns:
        A canonical `skill:` identifier the reviewed catalogue holds and the goal does not carry,
        so an addition is the only thing that could make the revision fail.
    """
    carried = {target.skill_id for target in goal.targets}
    catalogue = sorted(
        identifier for identifier in reviewed_skill_ids() if identifier.startswith("skill:")
    )
    return next(skill for skill in catalogue if skill not in carried)


def _edit(expected_version: int, **overrides: object) -> EditGoalTargetsPayload:
    """Build one valid `edit_goal_targets` payload against a stated goal version.

    Args:
        expected_version: Goal version the learner last saw. It is a positional argument because
            the payload requires it: a revision without an expectation is not representable.
        **overrides: Field values a test replaces on the empty example.

    Returns:
        The validated payload model the handler narrows to.
    """
    fields: dict[str, object] = {
        "add_skill_ids": (),
        "remove_skill_ids": (),
        "learner_action": ADDED_ACTION,
        "expected_version": expected_version,
    }
    fields.update(overrides)
    return EditGoalTargetsPayload.model_validate(fields)


class _Clock:
    """Injected instant source that hands out one scripted instant per call.

    A save reads the clock exactly once, so a scripted sequence proves both which instant was
    stamped and how often the clock was consulted: an exhausted sequence raises instead of silently
    returning a default, which is how a refused save is proven to read no instant at all.
    """

    def __init__(self, *instants: datetime) -> None:
        """Bind the instants this clock will hand out, in order.

        Args:
            *instants: Timezone-aware instants a save may stamp.
        """
        self._remaining: list[datetime] = list(instants)
        self.calls: int = 0

    def __call__(self) -> datetime:
        """Return the next scripted instant.

        Returns:
            The next instant, in the order the constructor received it.

        Raises:
            AssertionError: If the clock is read more often than the test scripted.
        """
        self.calls += 1
        assert self._remaining, "the operation read the clock more often than the test scripted"
        return self._remaining.pop(0)


class _FixedClock:
    """Adapter instant source that always returns one scripted instant.

    `Goal` carries no instant field (X5.03 froze it without one), so the immutable row's
    `created_at` is stamped by the adapter from its own source. That source is separate from the
    service's, so a scripted service clock still proves how often a save consults it.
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


class _RunIds:
    """Deterministic run-identifier source standing in for the application's UUIDv7 factory."""

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self.issued: int = 0

    def __call__(self) -> RunId:
        """Return the next syntactically valid `run:<uuid7>` identifier.

        Returns:
            A run identifier with a monotonically increasing trailing counter.
        """
        self.issued += 1
        return f"run:0190f3a0-0000-7000-8000-{self.issued:012x}"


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
                    _journey_row(JOURNEY, OWNER, "Goal journey"),
                    # One active journey per account is the migration's partial unique index, so the
                    # second journey of this owner is archived; a goal read does not care about it.
                    _journey_row(EMPTY_JOURNEY, OWNER, "Goal-less journey", status="archived"),
                    _journey_row(FOREIGN_JOURNEY, OTHER_OWNER, "Foreign journey"),
                ],
            )
        yield created
    finally:
        created.dispose()


def _journey_row(
    journey_id: str, owner_id: str, title: str, *, status: str = "active"
) -> dict[str, object]:
    """Build one `journeys` projection row for a synthetic journey.

    Args:
        journey_id: `journey:<uuid7>` identifier of the row.
        owner_id: Owner the journey belongs to.
        title: Human-readable title; the goal operations never read it.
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


def _scope(owner_id: str = OWNER, journey_id: str | None = JOURNEY) -> Scope:
    """Build one authorisation scope for a synthetic principal.

    Args:
        owner_id: Owner the caller is authorised for.
        journey_id: Journey the caller is authorised for, or `None` for an owner scope.

    Returns:
        The scope every goal operation takes as its own argument.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _catalog() -> GoalCatalog:
    """Load the composed reviewed catalogue the service pins versions from.

    Returns:
        The catalogue the composition serves, loaded from the committed documents.
    """
    return load_goal_catalog()


def _service(engine: Engine, *instants: datetime) -> GoalService:
    """Build one frozen goal service over a real store, a real record store and a scripted clock.

    The store gets its own fixed instant source, because `Goal` carries no instant field (X5.03
    froze it without one) and the adapter stamps the immutable row's `created_at` itself. The
    service's clock is scripted, so a test proves exactly how often a save consults it.

    Args:
        engine: This test's engine.
        *instants: Instants the service clock hands out, one per save that reaches the write.

    Returns:
        The service whose handlers the composition binds.
    """
    clock = _Clock(*instants)
    return GoalService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        catalog=_catalog(),
        records=SqliteRecordStore(engine),
        clock=clock,
    )


def _requirements(engine: Engine) -> SqliteRecordStore:
    """Return the scoped record store the seeded snapshot and requirements are written through.

    Args:
        engine: This test's engine.

    Returns:
        A store that caches no row, so two instances over one engine see the same database.
    """
    return SqliteRecordStore(engine)


def _seed_job_snapshot(
    engine: Engine, *, snapshot_id: str = JOB_SNAPSHOT, kind: str = "job_text"
) -> None:
    """Store one captured source the way ingestion does, with its exact text hash.

    Args:
        engine: This test's engine.
        snapshot_id: `source:<uuid7>` identifier of the snapshot to store.
        kind: Documented source kind; `job_text` for the analysed advert.
    """
    text = normalise_source_text(JOB_TEXT)
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=snapshot_id,
            version=1,
            kind=kind,
            title="Synthetic payments advert",
            locator="https://example.invalid/synthetic-payments-advert",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="extracted",
            content_hash=NormalisedText(text).content_hash,
            fetched_at=FIRST_INSTANT,
            applicability="Backend API roles",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=text,
    )
    _requirements(engine).put(
        _scope(), snapshot_id, record, created_at=FIRST_INSTANT, expected_version=None
    )


def _requirement(
    requirement_id: str,
    *,
    skill_ids: tuple[str, ...],
    priority: RequirementPriority = RequirementPriority.ESSENTIAL,
    depth: str | None = None,
    basis: RequirementBasis = RequirementBasis.INFERRED,
) -> Requirement:
    """Build one employer requirement record of the saved advert.

    Args:
        requirement_id: `requirement:<uuid7>` identifier the goal target will pin.
        skill_ids: Canonical skills the reviewed mapping resolved; empty for an unmapped item.
        priority: Stated priority the goal target must repeat.
        depth: Stated expected depth, or `None` when the posting states none.
        basis: `explicit` with a quoted span, or `inferred` with none.

    Returns:
        The validated requirement document.
    """
    start = JOB_TEXT.find(QUOTED_PASSAGE)
    span = (
        SourceSpan.build(
            snapshot_id=JOB_SNAPSHOT,
            normalised_text=normalise_source_text(JOB_TEXT),
            start=max(start, 0),
            end=max(start, 0) + len(QUOTED_PASSAGE),
            index_state="indexed",
        )
        if basis is RequirementBasis.EXPLICIT
        else None
    )
    return Requirement(
        id=requirement_id,
        snapshot_id=JOB_SNAPSHOT,
        text=(
            "Design idempotent HTTP APIs"
            if basis is RequirementBasis.EXPLICIT
            else "Relational schema design at working depth"
        ),
        priority=priority,
        basis=basis,
        span=span,
        target_depth=depth,
        mapped_skill_ids=skill_ids,
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _seed_requirement(engine: Engine, requirement: Requirement) -> int:
    """Store one requirement record through the scoped record store.

    Args:
        engine: This test's engine.
        requirement: Requirement document to store as its current version.

    Returns:
        The record version the store assigned, which a goal target must pin.
    """
    return _requirements(engine).put(
        _scope(), requirement.id, requirement, created_at=FIRST_INSTANT, expected_version=None
    )


def _analyse(engine: Engine) -> tuple[int, int]:
    """Seed the advert and the two mapped requirements an analysis mints.

    Args:
        engine: This test's engine.

    Returns:
        The record versions of the two mapped requirements, in identifier order.
    """
    first, second, _third = _catalogued_skills()
    _seed_job_snapshot(engine)
    _seed_job_snapshot(engine, snapshot_id=OTHER_SNAPSHOT, kind="cv_text")
    first_version = _seed_requirement(
        engine,
        _requirement(
            FIRST_REQUIREMENT,
            skill_ids=(first,),
            priority=RequirementPriority.ESSENTIAL,
            depth=STATED_DEPTH,
            basis=RequirementBasis.EXPLICIT,
        ),
    )
    second_version = _seed_requirement(
        engine,
        _requirement(
            SECOND_REQUIREMENT,
            skill_ids=(second,),
            priority=RequirementPriority.DESIRABLE,
        ),
    )
    return first_version, second_version


def _goal_keys(engine: Engine) -> tuple[tuple[str, int], ...]:
    """Return every stored `(journey_id, version)` goal key of this database.

    Args:
        engine: This test's engine.

    Returns:
        The keys in primary-key order, so a test compares stored rows rather than call order.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(GOALS.c.journey_id, GOALS.c.version).order_by(
                GOALS.c.journey_id, GOALS.c.version
            )
        ).all()
    return tuple((row.journey_id, row.version) for row in rows)


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table of this database.

    Args:
        engine: This test's engine.
        table: The table to count; naming it keeps the count from widening to another family.

    Returns:
        The number of stored rows in that table.
    """
    statement = select(func.count()).select_from(table)
    with read_transaction(engine) as connection:
        return connection.execute(statement).scalar_one()


def _settings() -> Settings:
    """Build fixture-mode settings from explicit values, never from a developer's `.env`.

    Returns:
        Validated settings with no provider credential and an unreachable storage directory.
    """
    # pydantic-settings accepts `_env_file` at runtime; its pinned stub does not declare it.
    return Settings(_env_file=None, llm_api_key=SecretStr(""))  # pyright: ignore[reportCallIssue]


def _failure_shape(error: RolewardError) -> tuple[object, ...]:
    """Reduce one typed failure to everything a client could observe about it.

    Args:
        error: Failure raised by a read or a save.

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


def _target_tuples(targets: tuple[GoalTarget, ...]) -> tuple[tuple[object, ...], ...]:
    """Reduce goal targets to the fields every derivation assertion reads.

    Args:
        targets: Targets of one stored goal version.

    Returns:
        One tuple per target, so a test states the expected derivation in one comparison.
    """
    return tuple(
        (
            target.skill_id,
            target.basis,
            target.priority,
            target.depth,
            target.source_ref,
            target.source_version,
        )
        for target in targets
    )


# --- A role goal derived from analysed employer requirements ------------------------------------


def test_a_role_goal_with_an_analysed_snapshot_derives_job_requirement_targets(
    engine: Engine,
) -> None:
    """A role goal over an analysed advert targets exactly the mapped canonical skills."""
    _analyse(engine)
    service = _service(engine, FIRST_INSTANT)

    goal = service.set(_scope(), _role_payload())

    assert goal.type is GoalType.ROLE
    assert goal.version == 1
    assert goal.job_snapshot_ref == JOB_SNAPSHOT
    assert goal.template_slug is None and goal.template_version is None
    assert goal.graph_version == _catalog().graph_version()
    first, second, _third = _catalogued_skills()
    # One target per mapped skill of the analysed snapshot, in canonical order, each labelled with
    # the only basis that is ever shown as an employer requirement.
    assert [target.skill_id for target in goal.targets] == [first, second]
    assert {target.basis for target in goal.targets} == {TargetBasis.JOB_REQUIREMENT}
    assert service.read(_scope()) == goal


def test_every_job_target_pins_its_requirement_identifier_and_record_version(
    engine: Engine,
) -> None:
    """Each employer target names the requirement and the record version the goal required."""
    first_version, _second_version = _analyse(engine)
    # Three saves reach the write: the first goal, the corrected one, and one after an unmapped
    # requirement was stored.
    service = _service(
        engine,
        FIRST_INSTANT,
        FIRST_INSTANT + timedelta(hours=1),
        FIRST_INSTANT + timedelta(hours=2),
    )
    first, second, _third = _catalogued_skills()

    goal = service.set(_scope(), _role_payload())

    assert _target_tuples(goal.targets) == (
        (
            first,
            TargetBasis.JOB_REQUIREMENT,
            RequirementPriority.ESSENTIAL,
            STATED_DEPTH,
            FIRST_REQUIREMENT,
            first_version,
        ),
        (
            second,
            TargetBasis.JOB_REQUIREMENT,
            RequirementPriority.DESIRABLE,
            # The requirement states no depth, so the target records the fixed honest sentence
            # rather than dropping an employer requirement for lacking one.
            UNSTATED_TARGET_DEPTH,
            SECOND_REQUIREMENT,
            1,
        ),
    )
    # A reviewed correction of the posting appends requirement version 2; the next goal version
    # pins that version, so the goal never claims a requirement text it was not derived from.
    _requirements(engine).put(
        _scope(),
        FIRST_REQUIREMENT,
        _requirement(
            FIRST_REQUIREMENT,
            skill_ids=(first,),
            priority=RequirementPriority.DESIRABLE,
            depth="explain",
            basis=RequirementBasis.INFERRED,
        ),
        created_at=FIRST_INSTANT + timedelta(minutes=30),
        expected_version=first_version,
    )
    second_goal = service.set(_scope(), _role_payload(expected_version=1))

    assert second_goal.version == 2
    pinned = second_goal.targets[0]
    assert pinned.source_ref == FIRST_REQUIREMENT
    assert pinned.source_version == first_version + 1
    assert pinned.priority is RequirementPriority.DESIRABLE
    assert pinned.depth == "explain"
    # A requirement that mapped no canonical skill contributes no target: it is not a skill, so it
    # is not invented into one.
    _seed_requirement(
        engine,
        _requirement(UNMAPPED_REQUIREMENT, skill_ids=(), priority=RequirementPriority.ESSENTIAL),
    )
    third_goal = service.set(_scope(), _role_payload(expected_version=2))
    assert [target.source_ref for target in third_goal.targets] == [
        FIRST_REQUIREMENT,
        SECOND_REQUIREMENT,
    ]


# --- A template goal derived from the reviewed document -----------------------------------------


def test_a_project_goal_derives_targets_from_the_reviewed_template_and_pins_its_version(
    engine: Engine,
) -> None:
    """A project goal targets exactly the reviewed template's skills, at its stated priority."""
    catalog = _catalog()
    template = _template_for(catalog, GoalType.PROJECT)
    service = _service(engine, FIRST_INSTANT)

    goal = service.set(_scope(), _payload(template_slug=template.slug))

    assert goal.type is GoalType.PROJECT
    # The template's *document* version is pinned from the catalogue the handler read, never from
    # the caller, so a goal cannot claim a template version this build does not serve.
    assert goal.template_slug == template.slug
    assert goal.template_version == catalog.template_version()
    assert goal.graph_version == catalog.graph_version()
    assert goal.job_snapshot_ref is None
    assert _target_tuples(goal.targets) == tuple(
        (
            target.skill_id,
            TargetBasis.PROJECT_TEMPLATE,
            target.priority,
            target.depth,
            None,
            None,
        )
        for target in sorted(template.targets, key=lambda target: target.skill_id)
    )
    # The stated action travels as the learner's next action, in the template's own words.
    assert {target.learner_action for target in goal.targets} == {
        target.rationale for target in template.targets
    }


def test_a_new_stack_goal_derives_targets_from_the_reviewed_template_and_pins_its_version(
    engine: Engine,
) -> None:
    """A new-stack goal carries stack-template targets and pins the document version."""
    catalog = _catalog()
    template = _template_for(catalog, GoalType.NEW_STACK)
    service = _service(engine, FIRST_INSTANT)

    goal = service.set(_scope(), _payload(type=GoalType.NEW_STACK, template_slug=template.slug))

    assert goal.type is GoalType.NEW_STACK
    assert goal.template_slug == template.slug
    assert goal.template_version == catalog.template_version()
    assert {target.basis for target in goal.targets} == {TargetBasis.STACK_TEMPLATE}
    # Every goal target is a canonical skill, so a reviewed `concept:` target is left absent rather
    # than relabelled into a skill nothing minted.
    assert all(target.skill_id.startswith("skill:") for target in goal.targets)
    skill_targets = [target for target in template.targets if target.skill_id.startswith("skill:")]
    assert [target.skill_id for target in goal.targets] == sorted(
        target.skill_id for target in skill_targets
    )
    assert all(
        target.source_ref is None and target.source_version is None for target in goal.targets
    )


def test_an_unknown_template_slug_is_refused_and_writes_nothing(engine: Engine) -> None:
    """A slug no reviewed template carries is `UNKNOWN_REFERENCE`, not an empty goal."""
    clock = _Clock(FIRST_INSTANT)
    service = GoalService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        catalog=_catalog(),
        records=SqliteRecordStore(engine),
        clock=clock,
    )

    with pytest.raises(ValidationFailure) as raised:
        service.set(_scope(), _payload(template_slug=UNKNOWN_SLUG))

    assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert dict(raised.value.details) == {"field": "template_slug"}
    # The refusal writes nothing and reads no instant: there is no version to stamp.
    assert clock.calls == 0
    assert _goal_keys(engine) == ()


def test_a_role_goal_without_an_analysis_saves_no_invented_targets(engine: Engine) -> None:
    """A role goal whose advert is not analysed yet saves with no targets, borrowing nothing."""
    # The advert is saved but the Job Analyst has minted no requirement for it yet.
    _seed_job_snapshot(engine)
    service = _service(engine, FIRST_INSTANT)

    goal = service.set(_scope(), _role_payload())

    assert goal.type is GoalType.ROLE
    assert goal.job_snapshot_ref == JOB_SNAPSHOT
    assert goal.targets == ()
    # No project or stack template was borrowed to fill the gap, and the goal is still readable, so
    # the missing requirement basis is what the goal page and the gap report as unfinished work.
    assert goal.template_slug is None and goal.template_version is None
    assert service.read(_scope()) == goal


def test_a_role_goal_cannot_name_a_template(engine: Engine) -> None:
    """The payload refuses a role goal naming a template, and such a goal states no template."""
    catalog = _catalog()
    template = _template_for(catalog, GoalType.PROJECT)

    # The payload validator raises the closed `INVALID_DOCUMENT` refusal, which pydantic reports
    # inside its own `ValidationError`; the message is the reviewed one, not a generic shape error.
    with pytest.raises(ValidationError) as raised:
        SetGoalPayload.model_validate(
            {
                "type": GoalType.ROLE,
                "title": "Backend API engineer",
                "outcome": "Build and explain a retry-safe payments API.",
                "template_slug": template.slug,
            }
        )

    assert "a role goal names no goal template" in str(raised.value)
    # The model layer refuses the same combination, so a goal built by any path keeps its provenance
    # honest: a role goal names no template at all.
    with pytest.raises(ValidationError):
        Goal(
            type=GoalType.ROLE,
            title="Backend API engineer",
            outcome="Build and explain a retry-safe payments API.",
            template_slug=template.slug,
            template_version=catalog.template_version(),
            graph_version=catalog.graph_version(),
            version=1,
        )
    # A role goal stated before any advert is saved is stored with no template and no target.
    service = _service(engine, FIRST_INSTANT)
    goal = service.set(_scope(), _role_payload(job_snapshot_ref=None))
    assert goal.template_slug is None and goal.template_version is None
    assert goal.job_snapshot_ref is None and goal.targets == ()


# --- Versions -----------------------------------------------------------------------------------


def test_a_second_goal_appends_a_version_and_keeps_the_first_readable(engine: Engine) -> None:
    """A corrected goal appends version 2; version 1 is untouched and still readable."""
    _analyse(engine)
    second_instant = FIRST_INSTANT + timedelta(hours=2)
    service = _service(engine, FIRST_INSTANT, second_instant)

    first = service.set(_scope(), _role_payload())
    second = service.set(
        _scope(),
        _role_payload(
            title="Senior backend API engineer",
            outcome="Design, build and explain retry-safe payments APIs.",
            expected_version=first.version,
        ),
    )

    assert second.version == 2
    assert second.title == "Senior backend API engineer"
    assert service.read_version(_scope(), 1) == first
    assert service.read(_scope()) == second
    assert _goal_keys(engine) == ((JOURNEY, 1), (JOURNEY, 2))


def test_a_stale_expected_version_is_refused_and_writes_nothing(engine: Engine) -> None:
    """An expectation behind the stored version is a stale write: no clock, no row."""
    _analyse(engine)
    # Three saves reach the write: the first goal, the corrected one, and one after an unmapped
    # requirement was stored.
    service = _service(
        engine,
        FIRST_INSTANT,
        FIRST_INSTANT + timedelta(hours=1),
        FIRST_INSTANT + timedelta(hours=2),
    )
    service.set(_scope(), _role_payload())
    current = service.set(_scope(), _role_payload(expected_version=1))
    # The clock is empty on purpose: a refused save must not read an instant it never stamps.
    refused_clock = _Clock()
    refused = GoalService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        catalog=_catalog(),
        records=SqliteRecordStore(engine),
        clock=refused_clock,
    )

    with pytest.raises(ConflictFailure) as raised:
        refused.set(_scope(), _role_payload(expected_version=1))

    assert refused_clock.calls == 0
    assert raised.value.code is ErrorCode.STALE_VERSION
    assert dict(raised.value.details) == {"expected_version": 1, "actual_version": 2}
    assert _goal_keys(engine) == ((JOURNEY, 1), (JOURNEY, 2))
    assert service.read(_scope()) == current
    # A supplied version when the journey holds nothing is a stale write too, not a first save.
    second_clock = _Clock()
    empty = GoalService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        catalog=_catalog(),
        records=SqliteRecordStore(engine),
        clock=second_clock,
    )
    with pytest.raises(ConflictFailure) as supplied:
        empty.set(_scope(journey_id=EMPTY_JOURNEY), _role_payload(expected_version=3))
    assert dict(supplied.value.details) == {"expected_version": 3, "actual_version": 0}
    assert second_clock.calls == 0


# --- Reading inside the scope -------------------------------------------------------------------


def test_a_foreign_journey_and_an_absent_goal_raise_the_identical_not_found(engine: Engine) -> None:
    """A journey with no goal and another owner's journey are indistinguishable failures."""
    _analyse(engine)
    service = _service(engine, FIRST_INSTANT)
    service.set(_scope(), _role_payload())

    with pytest.raises(NotFoundFailure) as absent:
        service.read(_scope(journey_id=EMPTY_JOURNEY))
    with pytest.raises(NotFoundFailure) as foreign:
        service.read(_scope(journey_id=FOREIGN_JOURNEY))

    assert _failure_shape(absent.value) == _failure_shape(foreign.value)
    assert absent.value.code is ErrorCode.NOT_FOUND
    assert dict(absent.value.details) == {}
    # One exact version cannot be read across journeys either, and a version never written answers
    # the same failure.
    with pytest.raises(NotFoundFailure) as cross_journey:
        service.read_version(_scope(journey_id=FOREIGN_JOURNEY), 1)
    with pytest.raises(NotFoundFailure) as never_written:
        service.read_version(_scope(), 5)
    assert _failure_shape(cross_journey.value) == _failure_shape(never_written.value)
    # The payload cannot name a journey, and an owner-scoped goal read has no record to answer with.
    with pytest.raises(ValidationError):
        GetGoalPayload.model_validate({"journey_id": JOURNEY})
    with pytest.raises(ValueError):
        service.read(_scope(journey_id=None))
    # Writing to a foreign journey is the same failure a read raises, and writes no row; naming a
    # snapshot this scope cannot see is the same failure, so neither can be probed.
    writer = _service(engine, FIRST_INSTANT)
    with pytest.raises(NotFoundFailure) as foreign_write:
        writer.set(_scope(journey_id=FOREIGN_JOURNEY), _role_payload())
    with pytest.raises(NotFoundFailure) as invisible_snapshot:
        writer.set(
            _scope(),
            _role_payload(
                job_snapshot_ref="source:0190f3a0-0000-7000-8000-0000000009ff",
                expected_version=1,
            ),
        )
    assert _failure_shape(foreign_write.value) == _failure_shape(invisible_snapshot.value)
    assert _goal_keys(engine) == ((JOURNEY, 1),)


# --- The composition seam -----------------------------------------------------------------------


def test_the_goal_is_reachable_through_the_composition_seam(engine: Engine) -> None:
    """All three handlers register through `i5_handlers` and answer through one dispatch."""
    _analyse(engine)
    service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
    composition = EngineComposition(
        settings=_settings(), new_run_id=_RunIds(), i5_handlers=service.handlers()
    )

    saved = composition.facade.execute(
        SET_GOAL, _scope(), _role_payload().model_dump(mode="json"), OperationOptions()
    )
    read_back = composition.facade.execute(GET_GOAL, _scope(), {}, OperationOptions())

    assert saved.operation == SET_GOAL
    assert read_back.operation == GET_GOAL
    assert saved.result is not None
    assert read_back.result == saved.result
    assert saved.result["version"] == 1
    assert Goal.model_validate(saved.result) == service.read(_scope())
    # The registered surface is exactly the probe plus the three names this service implements: a
    # revision is reached the same way the statement and the read are, never by a second entry.
    assert set(composition.operation_names()) == {
        DESCRIBE_CONTRACTS,
        SET_GOAL,
        EDIT_GOAL_TARGETS,
        GET_GOAL,
    }
    revised = composition.facade.execute(
        EDIT_GOAL_TARGETS,
        _scope(),
        _edit(1, add_skill_ids=(_uncarried_skill(service.read(_scope())),)).model_dump(mode="json"),
        OperationOptions(),
    )
    assert revised.operation == EDIT_GOAL_TARGETS
    assert revised.result is not None
    assert Goal.model_validate(revised.result) == service.read_version(_scope(), 2)
    with pytest.raises(ConflictFailure) as raised:
        composition.facade.execute(
            SET_GOAL,
            _scope(),
            {**_role_payload().model_dump(mode="json"), "expected_version": 4},
            OperationOptions(),
        )
    assert raised.value.code is ErrorCode.STALE_VERSION
    assert _goal_keys(engine) == ((JOURNEY, 1), (JOURNEY, 2))


# --- One row family -----------------------------------------------------------------------------


def test_setting_a_goal_writes_no_plan_path_gap_or_projection_row(engine: Engine) -> None:
    """A goal save writes exactly one `goals` row and reads no profile or evidence."""
    _analyse(engine)
    service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=3))
    before = (
        tuple(_row_count(engine, table) for table in UNTOUCHED_FAMILIES.values()),
        _row_count(engine, GOALS),
    )

    service.set(_scope(), _role_payload())
    service.set(_scope(), _role_payload(expected_version=1))

    after = (
        tuple(_row_count(engine, table) for table in UNTOUCHED_FAMILIES.values()),
        _row_count(engine, GOALS),
    )
    # The seeded advert, the CV source and the two requirement records are the only records; the two
    # saves added no row of any other family and no plan document, projection, journal event or
    # profile version. Each of the two saves wrote exactly one immutable goal row.
    assert before == ((4, 0, 0, 0, 0), 0)
    assert after == ((4, 0, 0, 0, 0), 2)
    # The stored goal is the frozen contract document, carrying no profile, evidence or path
    # version.
    assert type(service.read(_scope())) is Goal
    assert "profile_version" not in Goal.model_fields


# --- One revision of the target set --------------------------------------------------------------
#
# I5.03. The group is a class because `-k targets` selects it by name: pytest's `-k` does not match
# the `test_` prefix, so a plain module-level function called `test_adding_a_canonical_skill_...`
# would not be selected by the suite's own selector. The members are ordinary tests.


class TestGoalTargets:
    """`edit_goal_targets`: one goal version per target revision, and nothing else moves."""

    def test_adding_a_canonical_skill_appends_a_learner_added_target(self, engine: Engine) -> None:
        """An added catalogue skill becomes one `learner_added` target in the next version."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
        stated = service.set(_scope(), _role_payload())
        # A skill the goal does not already target, taken from the reviewed catalogue so the add is
        # the only thing that could refuse it.
        added = _uncarried_skill(stated)

        revised = service.edit_targets(_scope(), _edit(1, add_skill_ids=(added,)))

        assert revised.version == 2
        # The revision is a fourth registered operation of this service, bound beside the statement
        # and the read, and it widens the surface by exactly that one name.
        assert set(service.handlers()) == {SET_GOAL, EDIT_GOAL_TARGETS, GET_GOAL}
        added_target = next(target for target in revised.targets if target.skill_id == added)
        assert added_target.basis is TargetBasis.LEARNER_ADDED
        # A learner target has no requirement behind it, so it claims no employer provenance.
        assert added_target.source_ref is None and added_target.source_version is None
        # The skill the learner named is the skill that appears: the catalogue entry is not
        # relabelled, renamed or replaced by a related one.
        assert added_target.skill_id == added
        assert added_target.learner_action == ADDED_ACTION
        # The version it revised is untouched, and the new version carries everything it carried.
        assert {target.skill_id for target in revised.targets} == (
            {target.skill_id for target in stated.targets} | {added}
        )
        assert service.read_version(_scope(), 1) == stated
        assert service.read(_scope()) == revised
        assert _goal_keys(engine) == ((JOURNEY, 1), (JOURNEY, 2))

    def test_the_added_target_carries_uncertain_priority_and_the_no_depth_sentence(
        self, engine: Engine
    ) -> None:
        """An added target states the revision's own silence about priority and depth."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
        stated = service.set(_scope(), _role_payload())
        added = _uncarried_skill(stated)

        revised = service.edit_targets(_scope(), _edit(1, add_skill_ids=(added,)))

        added_target = next(target for target in revised.targets if target.skill_id == added)
        # The payload carries neither a priority nor a depth, so neither is invented: `essential`
        # would inflate the readiness denominator and `apply` would state a depth nobody stated.
        assert added_target.priority is RequirementPriority.UNCERTAIN
        assert added_target.priority is LEARNER_ADDED_PRIORITY
        assert added_target.depth == LEARNER_UNSTATED_TARGET_DEPTH
        # The fixed sentence is about the learner, not about a saved requirement, so it is not the
        # job-derived one: an employer requirement's silence and a learner's silence are different
        # facts and must not read identically.
        assert added_target.depth != UNSTATED_TARGET_DEPTH
        assert "learner stated no expected depth" in added_target.depth

    def test_adding_an_uncatalogued_skill_is_refused_and_writes_nothing(
        self, engine: Engine
    ) -> None:
        """A grammar-valid skill no reviewed entry carries is `UNKNOWN_REFERENCE`, not a target."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT)
        stated = service.set(_scope(), _role_payload())
        # The payload's own validator resolves identifiers against the committed seed, so this
        # identifier is refused before a handler runs; the service refuses it independently, which
        # is what a handler reached with a payload built by other means still relies on.
        with pytest.raises(ValidationError):
            _edit(1, add_skill_ids=(UNCATALOGUED_SKILL,))
        refused_clock = _Clock()
        refused = GoalService(
            goals=SqliteGoalStore(engine, clock=_FixedClock()),
            catalog=_catalog(),
            records=SqliteRecordStore(engine),
            clock=refused_clock,
        )
        uncatalogued = EditGoalTargetsPayload.model_construct(
            add_skill_ids=(UNCATALOGUED_SKILL,),
            remove_skill_ids=(),
            learner_action=ADDED_ACTION,
            expected_version=1,
        )

        with pytest.raises(ValidationFailure) as raised:
            refused.edit_targets(_scope(), uncatalogued)

        assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
        assert dict(raised.value.details) == {"field": "add_skill_ids"}
        # The refusal writes nothing and reads no instant: the goal is exactly what it was.
        assert refused_clock.calls == 0
        assert _goal_keys(engine) == ((JOURNEY, 1),)
        assert service.read(_scope()) == stated

    def test_removing_an_employer_target_keeps_the_requirement_record_untouched(
        self, engine: Engine
    ) -> None:
        """Dropping a `job_requirement` target leaves the requirement and its evidence stored."""
        first_version, _second_version = _analyse(engine)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
        stated = service.set(_scope(), _role_payload())
        removed = stated.targets[0]
        assert removed.basis is TargetBasis.JOB_REQUIREMENT
        assert removed.source_ref == FIRST_REQUIREMENT
        before = _requirements(engine).read(_scope(), FIRST_REQUIREMENT)
        evidence_before = _row_count(engine, RECORDS)
        requirements_before = len(_requirements(engine).list(_scope(), RecordType.REQUIREMENT))

        revised = service.edit_targets(_scope(), _edit(1, remove_skill_ids=(removed.skill_id,)))

        # The target is gone from the goal and the requirement it pointed at is not: the employer's
        # record is the reviewer's, and the gap (I5.04) is what reports it uncovered by the
        # learner's choice.
        assert removed.skill_id not in {target.skill_id for target in revised.targets}
        assert revised.version == 2
        after = _requirements(engine).read(_scope(), FIRST_REQUIREMENT)
        assert after.record_id == before.record_id
        assert after.version == before.version == first_version
        assert after.payload == before.payload
        assert _row_count(engine, RECORDS) == evidence_before
        assert len(_requirements(engine).list(_scope(), RecordType.REQUIREMENT)) == (
            requirements_before
        )
        # The earlier goal version still carries the target it pinned, so the removal is a new
        # version rather than a rewrite of the old one.
        assert service.read_version(_scope(), 1) == stated
        assert removed.skill_id in {target.skill_id for target in stated.targets}

    def test_removing_a_template_target_keeps_the_template_and_its_version_pinned(
        self, engine: Engine
    ) -> None:
        """Dropping a template target leaves the goal's template slug and version unchanged."""
        catalog = _catalog()
        template = _template_for(catalog, GoalType.PROJECT)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
        stated = service.set(_scope(), _payload(template_slug=template.slug))
        assert {target.basis for target in stated.targets} == {TargetBasis.PROJECT_TEMPLATE}
        removed = stated.targets[0]
        catalogue_before = (
            _row_count(engine, CANONICAL_ENTRIES),
            _row_count(engine, CANONICAL_ALIASES),
        )

        revised = service.edit_targets(_scope(), _edit(1, remove_skill_ids=(removed.skill_id,)))

        assert revised.version == 2
        # The goal was built from that template, so it still says so: the target set changed, the
        # goal's provenance did not. The template document was never written either.
        assert revised.template_slug == template.slug
        assert revised.template_version == catalog.template_version()
        assert revised.graph_version == catalog.graph_version()
        assert revised.type is GoalType.PROJECT
        assert revised.title == stated.title and revised.outcome == stated.outcome
        assert removed.skill_id not in {target.skill_id for target in revised.targets}
        assert {target.basis for target in revised.targets} == {TargetBasis.PROJECT_TEMPLATE}
        # The reviewed catalogue a template comes from is shared knowledge, so a revision neither
        # rewrote it nor wrote a template row: a target is goal data, never a new catalogue edge.
        assert (_row_count(engine, CANONICAL_ENTRIES), _row_count(engine, CANONICAL_ALIASES)) == (
            catalogue_before
        )

    def test_removing_a_target_the_goal_does_not_carry_is_refused_and_writes_nothing(
        self, engine: Engine
    ) -> None:
        """A removal that names no target of this goal is `UNKNOWN_REFERENCE`, not a no-op."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT)
        stated = service.set(_scope(), _role_payload())
        absent = _uncarried_skill(stated)
        refused_clock = _Clock()
        refused = GoalService(
            goals=SqliteGoalStore(engine, clock=_FixedClock()),
            catalog=_catalog(),
            records=SqliteRecordStore(engine),
            clock=refused_clock,
        )

        with pytest.raises(ValidationFailure) as raised:
            refused.edit_targets(_scope(), _edit(1, remove_skill_ids=(absent,)))

        # Silently writing a new version that changed nothing would report a revision that never
        # happened, so the removal is refused with the field that carried it.
        assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
        assert dict(raised.value.details) == {"field": "remove_skill_ids"}
        assert refused_clock.calls == 0
        assert _goal_keys(engine) == ((JOURNEY, 1),)
        assert service.read(_scope()) == stated

    def test_one_revision_can_add_and_remove_in_the_same_version(self, engine: Engine) -> None:
        """Both halves of a revision land in one new version, not two."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
        stated = service.set(_scope(), _role_payload())
        carried = {target.skill_id for target in stated.targets}
        removed = stated.targets[0].skill_id
        added = _uncarried_skill(stated)

        revised = service.edit_targets(
            _scope(), _edit(1, add_skill_ids=(added,), remove_skill_ids=(removed,))
        )

        # One decision, one version: the revision is not split into an addition and a removal, so a
        # reader never sees a goal that briefly carries both or neither.
        assert revised.version == 2
        assert _goal_keys(engine) == ((JOURNEY, 1), (JOURNEY, 2))
        rotated = [target.skill_id for target in revised.targets]
        assert removed not in rotated and added in rotated
        assert rotated == sorted(rotated)
        assert set(rotated) == (carried - {removed}) | {added}

    def test_a_removed_target_is_absent_from_the_new_version_and_present_in_the_old(
        self, engine: Engine
    ) -> None:
        """The removed target disappears from the new version only; the old one keeps it."""
        first_version, _second_version = _analyse(engine)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
        stated = service.set(_scope(), _role_payload())
        removed = stated.targets[0]

        revised = service.edit_targets(_scope(), _edit(1, remove_skill_ids=(removed.skill_id,)))

        old = service.read_version(_scope(), 1)
        new = service.read_version(_scope(), 2)
        assert old.version == 1 and new.version == revised.version == 2
        assert removed.skill_id in {target.skill_id for target in old.targets}
        assert removed.skill_id not in {target.skill_id for target in new.targets}
        # The removed target the old version carries is the pinned employer target it always was,
        # so a gap derived from version 1 still resolves the requirement behind it.
        kept_target = next(target for target in old.targets if target.skill_id == removed.skill_id)
        assert kept_target.source_ref == removed.source_ref
        assert kept_target.source_version == removed.source_version == first_version
        # The carried target of the new version is byte-identical to the old version's, because a
        # revision only drops and adds targets.
        survivor = old.targets[1]
        assert survivor in new.targets

    def test_a_stale_target_revision_writes_nothing(self, engine: Engine) -> None:
        """An expectation behind the stored version is `STALE_VERSION`: no clock, no row."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1), FIRST_INSTANT)
        first = service.set(_scope(), _role_payload())
        stated = service.edit_targets(_scope(), _edit(1, add_skill_ids=(_uncarried_skill(first),)))
        refused_clock = _Clock()
        refused = GoalService(
            goals=SqliteGoalStore(engine, clock=_FixedClock()),
            catalog=_catalog(),
            records=SqliteRecordStore(engine),
            clock=refused_clock,
        )

        with pytest.raises(ConflictFailure) as raised:
            refused.edit_targets(_scope(), _edit(1, add_skill_ids=_catalogued_skills(2)))

        assert raised.value.code is ErrorCode.STALE_VERSION
        assert dict(raised.value.details) == {"expected_version": 1, "actual_version": 2}
        assert refused_clock.calls == 0
        assert _goal_keys(engine) == ((JOURNEY, 1), (JOURNEY, 2))
        assert service.read(_scope()) == stated

    def test_a_foreign_journey_and_an_absent_goal_raise_the_identical_not_found(
        self, engine: Engine
    ) -> None:
        """A journey with no goal and another owner's journey are indistinguishable refusals."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT)
        service.set(_scope(), _role_payload())
        added = _catalogued_skills(1)

        with pytest.raises(NotFoundFailure) as absent:
            service.edit_targets(_scope(journey_id=EMPTY_JOURNEY), _edit(1, add_skill_ids=added))
        with pytest.raises(NotFoundFailure) as foreign:
            service.edit_targets(_scope(journey_id=FOREIGN_JOURNEY), _edit(1, add_skill_ids=added))

        # A revision is read-then-append, so absence is the store's own not-found rather than an
        # invented empty goal: there is no target set to revise, and the two cases cannot be told
        # apart by class, code, message, details or `retryable`.
        assert _failure_shape(absent.value) == _failure_shape(foreign.value)
        assert absent.value.code is ErrorCode.NOT_FOUND
        assert dict(absent.value.details) == {}
        assert _goal_keys(engine) == ((JOURNEY, 1),)
        # The revision names no journey itself, and an owner-scoped scope has no goal to revise.
        with pytest.raises(ValidationError):
            _edit(1, add_skill_ids=added).model_validate({"journey_id": JOURNEY})
        with pytest.raises(ValueError):
            service.edit_targets(_scope(journey_id=None), _edit(1, add_skill_ids=added))

    def test_a_target_edit_writes_no_requirement_evidence_projection_or_catalogue_row(
        self, engine: Engine
    ) -> None:
        """A revision writes exactly one `goals` row and no row of any other family."""
        _analyse(engine)
        service = _service(engine, FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1), FIRST_INSTANT)
        stated = service.set(_scope(), _role_payload())
        added = _uncarried_skill(stated)
        before = (
            tuple(_row_count(engine, table) for table in UNTOUCHED_FAMILIES.values()),
            _row_count(engine, CANONICAL_ENTRIES),
            _row_count(engine, CANONICAL_ALIASES),
            _row_count(engine, GOALS),
        )
        catalogue_before = (
            _row_count(engine, CANONICAL_ENTRIES),
            _row_count(engine, CANONICAL_ALIASES),
        )

        service.edit_targets(
            _scope(),
            _edit(1, add_skill_ids=(added,), remove_skill_ids=(stated.targets[0].skill_id,)),
        )

        after = (
            tuple(_row_count(engine, table) for table in UNTOUCHED_FAMILIES.values()),
            _row_count(engine, CANONICAL_ENTRIES),
            _row_count(engine, CANONICAL_ALIASES),
            _row_count(engine, GOALS),
        )
        # The seeded advert, the CV source and the two requirement records are still the only
        # records; the revision added no evidence, projection, journal event, plan document or
        # profile version, and the shared reviewed catalogue is read-only at runtime (plan §7.4).
        assert before[:1] == ((4, 0, 0, 0, 0),)
        assert after[:1] == ((4, 0, 0, 0, 0),)
        assert after[1:3] == catalogue_before == before[1:3]
        assert before[3] == 1
        assert after[3] == 2
        # Nothing about the shared catalogue is writable from an operation at all, which is why the
        # two counters above cannot move: the service holds no catalogue store.
        assert not hasattr(service, "catalog_store")
