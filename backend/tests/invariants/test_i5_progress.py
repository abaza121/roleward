"""I5.07 invariants: the step-progress fold, its skip/reopen events and the next step.

ADR-014 §7 makes a step's state a fold over recorded facts, and every test below pins one rule of
that fold rather than one function it calls.

* **`done` per kind.** A `learn`/`practise` step is done from its activity's recorded completion, an
  `assess` step from an accepted evaluation of the activity, and a `validate` step from an
  unassisted, accepted `met` judgement or from accepted independent evidence that demonstrates the
  step's skill. An assisted or incomplete pass completes nothing.
* **`in_progress` is started, not finished.** A started activity is in progress on its own step and
  an attempt without an accepted judgement is in progress on `assess` and `validate`, so a started
  step is never reported as done and a finished one is never reported as started.
* **Skip and reopen are the learner's own acts.** Both are journal events carrying the step key the
  latest one wins, a skip is reported with a reason, and reopening a done step leaves it
  `in_progress` rather than erasing the work that completed it.
* **`blocked` states why.** A step whose prerequisite is not done or skipped is blocked, and so is a
  step whose linked activity the approved plan does not schedule — including a path derived before a
  plan existed.
* **One next step, with a reason.** The next step is the first actionable step in path order, its
  reason names why it is next, and a path with nothing actionable left answers `None` with a reason
  that names the blocked and skipped work rather than an empty document.
* **No write, no promotion, no clock.** Folding writes no step row, no skill projection and no
  evidence, leaves the skill-projection count unchanged, and two folds at one watermark are
  byte-identical.
* **Scope.** A foreign journey and an absent plan answer the identical not-found failure, and the
  foreign journey's own fold is unaffected.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys and the busy timeout behave as the demo deployment does.
Records are written through the store's own `put`, the two learner acts are appended through the
journal's own `append`, and the path is filed as an ordinary `skill_path` projection row, so the
adapter reads exactly the rows a deployment would hold. The service's clock raises if it is called
at all, which is what proves the fold reads no instant.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.persistence.projections import SqlitePathProgressStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    JOURNEYS,
    OWNERS,
    PROJECTIONS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.assessment import (
    Attempt,
    CriterionResult,
    Evaluation,
    EvaluatorProvenance,
    ResponseExcerpt,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome
from roleward.engine.contracts.evidence import (
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
)
from roleward.engine.contracts.notebook import (
    SourcePackRef,
    StudySession,
    StudySessionStatus,
)
from roleward.engine.contracts.path import (
    PathStep,
    ProgressCheck,
    SkillPathVersion,
    StepKind,
    StepProgress,
    StepState,
    path_content_hash,
    step_key_for,
)
from roleward.engine.contracts.planning import (
    Activity,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import NotFoundFailure, payload_content_hash
from roleward.engine.runtime.errors import ConflictFailure, PermissionFailure
from roleward.engine.runtime.goal_gap import GOAL_GAP_EVIDENCE_SCOPE
from roleward.engine.runtime.operation_registry import (
    SKIP_PATH_STEP,
    GetProgressPayload,
    SkipPathStepPayload,
)
from roleward.engine.runtime.path_progress import (
    PATH_STEP_REOPENED_EVENT,
    PATH_STEP_SKIPPED_EVENT,
    SKILL_PATH_PROJECTION_KIND,
    SKIP_WITHOUT_REASON,
    PathProgressService,
)
from roleward.engine.runtime.projection import JourneyMilestone
from roleward.engine.runtime.session import (
    EXPOSURE_AGGREGATE_TYPE,
    EXPOSURE_ASSISTANCE,
    EXPOSURE_EVENT_TYPE,
    ExposureKind,
    ExposurePayload,
)

#: The owner every seeded row belongs to; the account anchor a journey hangs off.
OWNER: Final[str] = "owner-i5-progress-lane-d"

#: A second owner, used only to prove a fold cannot read across accounts.
OTHER_OWNER: Final[str] = "owner-i5-progress-lane-d-other"

#: The journey the folds are scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000002001"

#: A journey of `OWNER` whose active plan pointer names a version no record carries.
NO_PLAN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000002002"

#: A journey of `OTHER_OWNER`, which carries no path of this owner's.
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000002003"

#: The approved plan every step's activity is resolved against.
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-000000002011"

#: The plan version the steps are linked to.
PLAN_VERSION: Final[int] = 1

#: The canonical skills the synthetic path teaches.
SKILL_LEARN: Final[str] = "skill:progress-learn"
SKILL_ASSESS: Final[str] = "skill:progress-assess"
SKILL_VALIDATE: Final[str] = "skill:progress-validate"

#: The activities the synthetic plan schedules, one per step the path carries.
ACTIVITY_LEARN: Final[str] = "activity:0400a000-0000-7000-8000-000000000001"
ACTIVITY_ASSESS: Final[str] = "activity:0400a000-0000-7000-8000-000000000002"
ACTIVITY_VALIDATE: Final[str] = "activity:0400a000-0000-7000-8000-000000000003"

#: The one objective the synthetic activities advance; no step's state depends on it.
OBJECTIVE: Final[str] = "objective:progress-ship-the-endpoint"

#: The frozen rubric the synthetic attempts name.
RUBRIC: Final[str] = "rubric:progress-endpoint"

#: The rubric version every judged record names.
RUBRIC_VERSION: Final[str] = "progress-rubric-v1"

#: The path policy version the synthetic path pins.
POLICY_VERSION: Final[str] = "path-policy/v1"

#: The reviewed graph version the synthetic path pins; no derivation reads it in this fold.
GRAPH_VERSION: Final[str] = "kg-test-v1"

#: First commit instant every seeded row uses; later ones step forward from it.
FIRST_INSTANT: Final[datetime] = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)

#: Fixed instant the synthetic records claim they were observed at.
OBSERVED_AT: Final[datetime] = datetime(2026, 12, 8, 11, 0, tzinfo=UTC)

#: Stored text an anchor row records; the value is irrelevant to a fold.
ANCHOR_CREATED_AT: Final[str] = FIRST_INSTANT.isoformat()


def _journey_row(
    journey_id: str,
    owner_id: str,
    title: str,
    *,
    status: str = "active",
    plan_version: int | None = None,
) -> dict[str, object]:
    """Build one `journeys` projection row for a synthetic journey.

    Args:
        journey_id: `journey:<uuid7>` identifier of the row.
        owner_id: Owner the journey belongs to.
        title: Human-readable title; no fold reads it.
        status: Journey lifecycle status. Only one journey per owner may be `active`.
        plan_version: Version of the journey's active plan pointer, or `None` for no pointer.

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
        "active_plan_id": None if plan_version is None else PLAN,
        "active_plan_version": plan_version,
    }


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database with its anchors seeded.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine, holding two owners and three journeys: the journey under test with an approved
        plan pointer, a second journey of `OWNER` whose active pointer names no stored plan version,
        and a journey of `OTHER_OWNER`. It is disposed afterwards so the file and its WAL sidecar
        are released.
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
                    _journey_row(JOURNEY, OWNER, "Progress journey", plan_version=PLAN_VERSION),
                    # One active journey per account is the migration's partial unique index, so the
                    # second journey of this owner is archived; a fold does not read its status.
                    _journey_row(
                        NO_PLAN_JOURNEY,
                        OWNER,
                        "Plan-less journey",
                        status="archived",
                        plan_version=PLAN_VERSION,
                    ),
                    _journey_row(
                        FOREIGN_JOURNEY, OTHER_OWNER, "Foreign journey", plan_version=PLAN_VERSION
                    ),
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
        The scope every call takes as its own argument.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


class _UnreadClock:
    """Clock that fails the test when a progress fold reads an instant.

    A fold that read a clock would put wall-clock time into a document the contract says carries
    none, and two folds at one watermark could no longer be byte-identical.
    """

    def __call__(self) -> datetime:
        """Refuse to hand out an instant.

        Returns:
            Nothing; the call always fails.

        Raises:
            AssertionError: Always, because the fold must never consult a clock.
        """
        raise AssertionError("the progress fold must not read a clock")


def _activity(activity_id: str, title: str) -> Activity:
    """Build one scheduled activity that advances the synthetic objective.

    Args:
        activity_id: `activity:<uuid7>` identifier of the activity.
        title: Human-readable title recorded on the activity.

    Returns:
        The activity, with no resources and no dependency.
    """
    return Activity(
        id=activity_id,
        title=title,
        activity_type="practice",
        objective_ids=(OBJECTIVE,),
        minutes=45,
        deliverable="One written explanation checked against the criterion.",
        rationale="The objective is not demonstrated yet.",
    )


def _plan(
    *,
    state: PlanApprovalState = PlanApprovalState.APPROVED,
    activities: Sequence[Activity] | None = None,
    version: int = PLAN_VERSION,
) -> PlanVersion:
    """Build one version of the synthetic plan.

    Args:
        state: Whether this version is a draft or the approved plan.
        activities: Activities the plan schedules, or `None` for all three synthetic ones.
        version: Record version the payload declares.

    Returns:
        The plan with exactly one week carrying the given activities.
    """
    scheduled = (
        (
            _activity(ACTIVITY_LEARN, "Study the endpoint"),
            _activity(ACTIVITY_ASSESS, "Demonstrate the endpoint"),
            _activity(ACTIVITY_VALIDATE, "Validate the claimed endpoint work"),
        )
        if activities is None
        else tuple(activities)
    )
    return PlanVersion(
        id=PLAN,
        version=version,
        approval_state=state,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),),
        objective_ids=(OBJECTIVE,),
        weeks=(PlanWeek(week=1, activities=scheduled),),
        week_capacity_minutes=(480,),
    )


def _store_plan(engine: Engine, plan: PlanVersion) -> None:
    """Store one plan version through the scoped record store.

    Args:
        engine: This test's engine.
        plan: Plan version to append.
    """
    SqliteRecordStore(engine).put(
        _scope(), plan.id, plan, created_at=FIRST_INSTANT, expected_version=None
    )


def _steps(
    *,
    activity_learn: str | None = ACTIVITY_LEARN,
    activity_assess: str | None = ACTIVITY_ASSESS,
    activity_validate: str | None = ACTIVITY_VALIDATE,
    prerequisites: Sequence[tuple[str, ...]] | None = None,
) -> tuple[PathStep, ...]:
    """Build the synthetic path's three steps, in path order.

    The path is one `learn`, one `assess` and one `validate` step, chained so each names the
    previous one as its prerequisite. Both optional knobs exist so a test can state a step whose
    activity the plan does not schedule, or no chain at all.

    Args:
        activity_learn: Activity the `learn` step links to, or `None` when the plan has not run.
        activity_assess: Activity the `assess` step links to, or `None`.
        activity_validate: Activity the `validate` step links to, or `None`.
        prerequisites: Prerequisite step keys per step, or `None` for the default chain.

    Returns:
        The three steps with their canonical `step_key`s.
    """
    links = (activity_learn, activity_assess, activity_validate)
    kinds = (StepKind.LEARN, StepKind.ASSESS, StepKind.VALIDATE)
    skills = (SKILL_LEARN, SKILL_ASSESS, SKILL_VALIDATE)
    keys = tuple(step_key_for(skill, kind) for skill, kind in zip(skills, kinds, strict=True))
    chained = (
        (),
        (keys[0],),
        (keys[1],),
    )
    dependencies = (
        chained if prerequisites is None else tuple(tuple(item) for item in prerequisites)
    )
    return tuple(
        PathStep(
            step_key=key,
            skill_id=skill,
            kind=kind,
            prerequisite_step_keys=dependencies[index],
            activity_id=links[index],
        )
        for index, (key, skill, kind) in enumerate(zip(keys, skills, kinds, strict=True))
    )


def _path(steps: Sequence[PathStep] | None = None, *, version: int = 1) -> SkillPathVersion:
    """Build one path version over the given steps.

    Args:
        steps: The path's steps in order, or `None` for the synthetic three.
        version: Path version number the document declares.

    Returns:
        The path document whose content hash is the digest of exactly its steps.
    """
    emitted = _steps() if steps is None else tuple(steps)
    return SkillPathVersion(
        version=version,
        goal_version=1,
        graph_version=GRAPH_VERSION,
        profile_version=1,
        policy_version=POLICY_VERSION,
        steps=emitted,
        content_hash=path_content_hash(emitted),
    )


def _store_path(engine: Engine, path: SkillPathVersion, *, journey_id: str = JOURNEY) -> None:
    """File one path version as a `skill_path` projection row, as the derivation's commit would.

    Args:
        engine: This test's engine.
        path: Path document to store.
        journey_id: Journey the row belongs to.
    """
    key = f"path-version-{path.version}"
    with write_transaction(engine) as connection:
        connection.execute(
            insert(PROJECTIONS).values(
                owner_id=OWNER,
                journey_id=journey_id,
                kind=SKILL_PATH_PROJECTION_KIND,
                key=key,
                watermark=0,
                payload=path.model_dump(mode="json"),
                content_hash=payload_content_hash(path.model_dump(mode="json")),
                updated_at=ANCHOR_CREATED_AT,
            )
        )


def _put(engine: Engine, record_id: str, payload: StrictModel) -> None:
    """Store one authoritative record through the scoped record store.

    Args:
        engine: This test's engine.
        record_id: Identifier of the record to create.
        payload: Validated contract model to store.
    """
    SqliteRecordStore(engine).put(
        _scope(), record_id, payload, created_at=FIRST_INSTANT, expected_version=None
    )


def _attempt(
    attempt_id: str,
    activity_id: str,
    *,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    number: int = 1,
) -> Attempt:
    """Build one immutable attempt on an activity.

    Args:
        attempt_id: `attempt:<uuid7>` identifier of the attempt.
        activity_id: Activity the submission answers.
        assistance: Assistance the learner recorded for this answer.
        number: One-based ordinal of the attempt within the activity.

    Returns:
        The attempt, judged against the synthetic rubric.
    """
    return Attempt(
        id=attempt_id,
        activity_id=activity_id,
        lesson_version=1,
        rubric_id=RUBRIC,
        rubric_version=RUBRIC_VERSION,
        attempt_number=number,
        response="A stored key replays one outcome.",
        assistance=assistance,
        submitted_at=OBSERVED_AT,
    )


def _evaluation(
    evaluation_id: str,
    attempt: Attempt,
    *,
    aggregate: RubricOutcome = RubricOutcome.MET,
) -> Evaluation:
    """Build one immutable judgement of an attempt.

    Args:
        evaluation_id: `evaluation:<uuid7>` identifier of the judgement.
        attempt: The attempt being judged.
        aggregate: Verdict the runtime's published rule computed.

    Returns:
        The evaluation, with one criterion result over the stored response.
    """
    excerpt = ResponseExcerpt.build(
        response_text=attempt.response, start=0, end=len(attempt.response)
    )
    outcome = aggregate
    return Evaluation(
        id=evaluation_id,
        attempt_id=attempt.id,
        activity_id=attempt.activity_id,
        rubric_id=RUBRIC,
        rubric_version=RUBRIC_VERSION,
        criterion_results=(
            CriterionResult(
                criterion_id="rubric:progress-criterion",
                outcome=outcome,
                response_excerpt=excerpt,
                rationale="The answer shows the stored key and the outcome it replays.",
            ),
        ),
        aggregate=aggregate,
        feedback="The answer names the shared key and the outcome a duplicate request replays.",
        provenance=EvaluatorProvenance(
            prompt_version="assessor/v1",
            model="scripted-assessor",
            run_id="run:0400a000-0000-7000-8000-000000000091",
        ),
        evaluated_at=OBSERVED_AT,
    )


def _evidence(
    evidence_id: str,
    skill_id: str,
    attempt: Attempt,
    *,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    scope_name: str = GOAL_GAP_EVIDENCE_SCOPE,
) -> Evidence:
    """Build one accepted evidence record minted from a judged attempt.

    Args:
        evidence_id: `evidence:<uuid7>` identifier of the record.
        skill_id: Canonical skill the record is about.
        attempt: Attempt the record came from.
        assistance: Assistance the attempt recorded.
        scope_name: Stated scope of the claim.

    Returns:
        The evidence record, supporting its claim against the frozen rubric version.
    """
    return Evidence(
        id=evidence_id,
        skill_id=skill_id,
        objective_id=OBJECTIVE,
        scope=scope_name,
        method=EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
        claim_direction=EvidenceClaimDirection.SUPPORTS,
        assistance_level=assistance,
        attempt_id=attempt.id,
        rubric_version=RUBRIC_VERSION,
        observed_at=OBSERVED_AT,
    )


def _session(session_id: str, activity_id: str, *, status: StudySessionStatus) -> StudySession:
    """Build one study-session record for an activity.

    Args:
        session_id: `session:<uuid7>` identifier of the session.
        activity_id: Activity the learner is working on.
        status: Whether the session's work is finished.

    Returns:
        The session record pinning lesson version 1 and one pack version.
    """
    return StudySession(
        id=session_id,
        activity_id=activity_id,
        lesson_version=1,
        pack=SourcePackRef(pack_id="pack:0400a000-0000-7000-8000-000000000031", version=1),
        status=status,
    )


def _exposure(activity_id: str, *, kind: ExposureKind) -> ExposurePayload:
    """Build one recorded exposure payload for an activity's lesson.

    Args:
        activity_id: Activity the exposed lesson teaches.
        kind: Which of the three exposures this event records.

    Returns:
        The exposure payload, with the assistance its kind mandates.
    """
    return ExposurePayload(
        session_id="session:0400a000-0000-7000-8000-000000000041",
        activity_id=activity_id,
        lesson_version=1,
        objective_id=OBJECTIVE,
        objective_version=1,
        kind=kind,
        assistance=EXPOSURE_ASSISTANCE[kind],
    )


def _append_exposure(engine: Engine, payload: ExposurePayload, *, event_id: str) -> None:
    """Append one exposure event through the journal's own append.

    Args:
        engine: This test's engine.
        payload: The exposure payload the event carries.
        event_id: `event:<uuid7>` identifier of the row.
    """
    with write_transaction(engine) as connection:
        append(
            connection,
            _scope(),
            NewEvent(
                event_id=event_id,
                event_type=cast("JourneyMilestone", _ExposureRecorded.EXPOSURE_RECORDED),
                aggregate_type=EXPOSURE_AGGREGATE_TYPE,
                aggregate_id=payload.activity_id,
                payload=payload.model_dump(mode="json"),
            ),
            occurred_at=FIRST_INSTANT,
        )


class _ExposureRecorded(StrEnum):
    """The documented `exposure_recorded` journal step, named locally.

    C3's `JourneyMilestone` folds only the three journey steps a progress list shows, so this module
    cannot add a member to it. `append` reads the value's `.value` alone and stores the same
    documented text, which is exactly how the I3.11 adapter names the step.
    """

    EXPOSURE_RECORDED = EXPOSURE_EVENT_TYPE


def _append_step_event(
    engine: Engine,
    *,
    event_id: str,
    event_type: str,
    step_key: str,
    reason: str | None = None,
) -> None:
    """Append one explicit skip or reopen event for a step.

    Args:
        engine: This test's engine.
        event_id: `event:<uuid7>` identifier of the row.
        event_type: `PATH_STEP_SKIPPED_EVENT` or `PATH_STEP_REOPENED_EVENT`.
        step_key: Key of the step the learner acted on.
        reason: The learner's own stated reason, or `None` when they gave none.
    """
    payload: dict[str, object] = {"step_key": step_key}
    if reason is not None:
        payload["reason"] = reason
    with write_transaction(engine) as connection:
        connection.execute(
            insert(EVENTS).values(
                event_id=event_id,
                owner_id=OWNER,
                journey_id=JOURNEY,
                event_type=event_type,
                aggregate_type="path_step",
                aggregate_id=step_key,
                aggregate_version=None,
                operation_run_id=None,
                payload=payload,
                occurred_at=ANCHOR_CREATED_AT,
            )
        )


def _service(engine: Engine) -> PathProgressService:
    """Build one frozen progress service over the real adapter and an unread clock.

    The clock raises, so a read that consulted it would fail here rather than quietly stamp wall
    time into a document the contract says carries none. Only `_writing_service` supplies an
    instant, because only the skip write stamps one.

    Args:
        engine: This test's engine.

    Returns:
        The service whose handlers are `get_progress` and `skip_path_step`.
    """
    return PathProgressService(paths=SqlitePathProgressStore(engine), clock=_UnreadClock())


def _writing_service(engine: Engine) -> PathProgressService:
    """Build one frozen progress service whose clock supplies the recorded skip instant.

    Args:
        engine: This test's engine.

    Returns:
        The service every skip case drives, stamped at `FIRST_INSTANT` so two runs compare equal.
    """
    return PathProgressService(paths=SqlitePathProgressStore(engine), clock=lambda: FIRST_INSTANT)


def _skip(
    engine: Engine,
    step_key: str,
    *,
    path_version: int = 1,
    reason: str | None = None,
    expected_version: int | None = None,
    journey_id: str = JOURNEY,
    owner_id: str = OWNER,
) -> ProgressCheck:
    """Record one step skip through the composed service and return the refreshed fold.

    Args:
        engine: This test's engine.
        step_key: Key of the step the learner skipped.
        path_version: Path version the skip is recorded against.
        reason: The learner's own reason, or `None` when they gave none.
        expected_version: Optional second statement of the path version.
        journey_id: Journey to record the skip in.
        owner_id: Owner the call is authorised for.

    Returns:
        The refreshed progress document the write answers with.
    """
    return _writing_service(engine).skip_step(
        Scope(owner_id=owner_id, journey_id=journey_id),
        SkipPathStepPayload(
            step_key=step_key,
            path_version=path_version,
            reason=reason,
            expected_version=expected_version,
        ),
    )


def _step_event_rows(engine: Engine, step_key: str) -> tuple[dict[str, object], ...]:
    """Read the committed skip rows one step key holds, in journal order.

    Args:
        engine: This test's engine.
        step_key: Key of the step whose rows are read.

    Returns:
        The decoded payload of each `path_step_skipped` row filed under that step key, so a test can
        count the events one call appended rather than infer it from the fold.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(EVENTS.c.payload, EVENTS.c.event_type, EVENTS.c.aggregate_id).where(
                    EVENTS.c.aggregate_id == step_key
                )
            )
            .mappings()
            .all()
        )
    return tuple(
        dict(cast("dict[str, object]", row["payload"]))
        for row in rows
        if row["event_type"] == PATH_STEP_SKIPPED_EVENT
    )


def _fold(
    engine: Engine,
    *,
    path_version: int | None = None,
    plan_version: int | None = None,
    journey_id: str = JOURNEY,
    owner_id: str = OWNER,
) -> ProgressCheck:
    """Fold one journey's step progress through the composed service.

    Args:
        engine: This test's engine.
        path_version: Path version to pin, or `None` for the current one.
        plan_version: Plan version to pin, or `None` for the active one.
        journey_id: Journey to fold.
        owner_id: Owner the fold is authorised for.

    Returns:
        The progress document.
    """
    return _service(engine).fold(
        Scope(owner_id=owner_id, journey_id=journey_id),
        GetProgressPayload(path_version=path_version, plan_version=plan_version),
    )


def _states(check: ProgressCheck) -> dict[str, StepState]:
    """Index one fold's step states by step key.

    Args:
        check: The folded document.

    Returns:
        The state per step key, so a test states the states it cares about in one comparison.
    """
    return {entry.step_key: entry.state for entry in check.steps}


def _entry(check: ProgressCheck, step_key: str) -> StepProgress:
    """Return one step's progress entry from a fold.

    Args:
        check: The folded document.
        step_key: Key of the step to find.

    Returns:
        The entry for that step.

    Raises:
        AssertionError: If the fold reports no such step, which would mean the path and the fold
            disagree about the steps a path carries.
    """
    matches = [entry for entry in check.steps if entry.step_key == step_key]
    assert len(matches) == 1, f"the fold reports {step_key} {len(matches)} times"
    return matches[0]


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
    """Count every family a fold must leave exactly as it was.

    Args:
        engine: This test's engine.

    Returns:
        One count per family, in a fixed order, so two snapshots compare in one assertion.
    """
    tables = (PROJECTIONS, RECORDS, EVENTS, JOURNEYS, OWNERS)
    return tuple(_row_count(engine, table) for table in tables)


# --- `done` per step kind ---------------------------------------------------------------------


def test_a_completed_activity_marks_its_learn_step_done(engine: Engine) -> None:
    """A recorded reading completion is the one fact that finishes a `learn` step."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    _append_exposure(
        engine,
        _exposure(ACTIVITY_LEARN, kind=ExposureKind.READING_COMPLETED),
        event_id="event:0400a000-0000-7000-8000-000000000101",
    )

    check = _fold(engine)

    assert _states(check)[step_key_for(SKILL_LEARN, StepKind.LEARN)] is StepState.DONE
    # The completed activity finishes its own step only: the next step has no record at all.
    assert _states(check)[step_key_for(SKILL_ASSESS, StepKind.ASSESS)] is StepState.NOT_STARTED


def test_a_started_activity_marks_its_step_in_progress(engine: Engine) -> None:
    """Recorded work that is not a completion leaves the step in progress, never done."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    _put(
        engine,
        "session:0400a000-0000-7000-8000-000000000111",
        _session(
            "session:0400a000-0000-7000-8000-000000000111",
            ACTIVITY_LEARN,
            status=StudySessionStatus.ACTIVE,
        ),
    )

    check = _fold(engine)

    key = step_key_for(SKILL_LEARN, StepKind.LEARN)
    assert _states(check)[key] is StepState.IN_PROGRESS
    assert _entry(check, key).reason == (
        f"activity {ACTIVITY_LEARN} has recorded work that is not complete yet."
    )


def test_an_accepted_evaluation_marks_the_assess_step_done(engine: Engine) -> None:
    """An accepted judgement of the activity's attempt finishes the `assess` step."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000121", ACTIVITY_ASSESS)
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000122",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000122", attempt),
    )

    check = _fold(engine)

    assert _states(check)[step_key_for(SKILL_ASSESS, StepKind.ASSESS)] is StepState.DONE


def test_an_unassisted_accepted_evaluation_marks_validate_done(engine: Engine) -> None:
    """An unassisted, accepted `met` judgement is the independent pass a validation needs."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000131", ACTIVITY_VALIDATE)
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000132",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000132", attempt),
    )

    check = _fold(engine)

    assert _states(check)[step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)] is StepState.DONE


def test_a_targeted_diagnostic_marks_validate_done(engine: Engine) -> None:
    """A probe's recorded answer is an ordinary accepted judgement, so it validates the step.

    P.06 records a diagnostic as an immutable attempt judged against the activity's frozen rubric;
    the fold therefore reads it through the same evaluation facts and needs no diagnostic branch.
    """
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000141", ACTIVITY_VALIDATE)
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000142",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000142", attempt),
    )
    # The evidence the diagnostic's accepted judgement mints demonstrates the step's own skill, so
    # the validation rests on the record rather than on a second diagnostic-specific rule.
    _put(
        engine,
        "evidence:0400a000-0000-7000-8000-000000000143",
        _evidence("evidence:0400a000-0000-7000-8000-000000000143", SKILL_VALIDATE, attempt),
    )

    check = _fold(engine)

    key = step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)
    assert _states(check)[key] is StepState.DONE
    assert _entry(check, key).reason == (
        f"an independent, accepted demonstration of {SKILL_VALIDATE} is recorded."
    )


def test_an_assisted_pass_does_not_complete_a_validate_step(engine: Engine) -> None:
    """Hints, a direct solution or an unrecorded level keep the validation in progress."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    attempt = _attempt(
        "attempt:0400a000-0000-7000-8000-000000000151",
        ACTIVITY_VALIDATE,
        assistance=AssistanceLevel.HINTS,
    )
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000152",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000152", attempt),
    )
    # Even the evidence of an assisted pass demonstrates nothing at the validation gate.
    _put(
        engine,
        "evidence:0400a000-0000-7000-8000-000000000153",
        _evidence(
            "evidence:0400a000-0000-7000-8000-000000000153",
            SKILL_VALIDATE,
            attempt,
            assistance=AssistanceLevel.HINTS,
        ),
    )

    check = _fold(engine)

    assert _states(check)[step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)] is (
        StepState.IN_PROGRESS
    )


# --- The learner's own skip and reopen --------------------------------------------------------


def test_an_explicit_skip_sets_skipped_and_a_reopen_restores_the_fold(engine: Engine) -> None:
    """A skip is reported with its reason, and reopening a done step leaves it in progress."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    _append_exposure(
        engine,
        _exposure(ACTIVITY_LEARN, kind=ExposureKind.READING_COMPLETED),
        event_id="event:0400a000-0000-7000-8000-000000000161",
    )
    learn = step_key_for(SKILL_LEARN, StepKind.LEARN)
    assess = step_key_for(SKILL_ASSESS, StepKind.ASSESS)
    _append_step_event(
        engine,
        event_id="event:0400a000-0000-7000-8000-000000000162",
        event_type=PATH_STEP_SKIPPED_EVENT,
        step_key=learn,
        reason="I have already shipped this endpoint at work.",
    )

    skipped = _fold(engine)

    entry = _entry(skipped, learn)
    assert entry.state is StepState.SKIPPED
    assert entry.reason == ("I have already shipped this endpoint at work.")

    _append_step_event(
        engine,
        event_id="event:0400a000-0000-7000-8000-000000000163",
        event_type=PATH_STEP_REOPENED_EVENT,
        step_key=learn,
    )

    reopened = _fold(engine)

    # The completion that finished the step is still recorded, so a reopen reads in progress rather
    # than erasing the work or claiming the step was never started.
    assert _states(reopened)[learn] is StepState.IN_PROGRESS
    # A reopened prerequisite is no longer done or skipped, so the step after it waits again.
    assert _states(skipped)[assess] is StepState.NOT_STARTED
    assert _states(reopened)[assess] is StepState.BLOCKED


# --- `blocked` --------------------------------------------------------------------------------


def test_a_step_whose_prerequisite_is_unfinished_is_blocked(engine: Engine) -> None:
    """A prerequisite that is neither done nor skipped blocks the step that follows it."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())

    check = _fold(engine)

    learn = step_key_for(SKILL_LEARN, StepKind.LEARN)
    assess = step_key_for(SKILL_ASSESS, StepKind.ASSESS)
    # The first step has no prerequisite, so it is actionable; the step after it is not.
    assert _states(check)[learn] is StepState.NOT_STARTED
    assert _states(check)[assess] is StepState.BLOCKED
    assert learn in cast("str", _entry(check, assess).reason)


def test_a_step_whose_activity_is_missing_from_the_plan_is_blocked(engine: Engine) -> None:
    """A path derived before a plan ran links no activity, so its steps state that block."""
    _store_plan(engine, _plan())
    _store_path(
        engine, _path(_steps(activity_learn=None, activity_assess=None, activity_validate=None))
    )

    check = _fold(engine)

    learn = step_key_for(SKILL_LEARN, StepKind.LEARN)
    assert _states(check)[learn] is StepState.BLOCKED
    assert "no approved plan activity is linked" in cast(
        "str",
        _entry(check, learn).reason,
    )
    assert check.next_step is None


def test_a_step_whose_activity_the_plan_does_not_schedule_is_blocked(engine: Engine) -> None:
    """A linked activity the approved plan omits is a stated block, not a silent not-started."""
    _store_plan(engine, _plan(activities=(_activity(ACTIVITY_LEARN, "Study the endpoint"),)))
    _store_path(engine, _path())

    check = _fold(engine)

    assess = step_key_for(SKILL_ASSESS, StepKind.ASSESS)
    assert _states(check)[assess] is StepState.BLOCKED
    assert ACTIVITY_ASSESS in cast(
        "str",
        _entry(check, assess).reason,
    )


# --- The next step ----------------------------------------------------------------------------


def test_the_next_step_is_the_first_unblocked_unfinished_step_with_its_reason(
    engine: Engine,
) -> None:
    """The next step is the first actionable step in path order, and it says why."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    _append_exposure(
        engine,
        _exposure(ACTIVITY_LEARN, kind=ExposureKind.READING_COMPLETED),
        event_id="event:0400a000-0000-7000-8000-000000000171",
    )

    check = _fold(engine)

    assess = step_key_for(SKILL_ASSESS, StepKind.ASSESS)
    assert check.next_step == assess
    assert "its prerequisite steps are done or skipped" in cast("str", check.reason)
    assert step_key_for(SKILL_LEARN, StepKind.LEARN) in cast("str", check.reason)


def test_a_finished_path_names_no_next_step_and_counts_what_is_done(engine: Engine) -> None:
    """A path with nothing actionable left answers `None` with a reason, not an empty view."""
    _store_plan(engine, _plan())
    learn = step_key_for(SKILL_LEARN, StepKind.LEARN)
    assess = step_key_for(SKILL_ASSESS, StepKind.ASSESS)
    validate = step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)
    for index, step_key in enumerate((learn, assess, validate), start=1):
        _append_step_event(
            engine,
            event_id=f"event:0400a000-0000-7000-8000-00000000018{index}",
            event_type=PATH_STEP_SKIPPED_EVENT,
            step_key=step_key,
        )
    _store_path(engine, _path())

    check = _fold(engine)

    assert check.next_step is None
    assert "skipped" in cast("str", check.reason)


# --- Purity: no write, no promotion, no clock -------------------------------------------------


def test_the_fold_writes_no_step_row_and_changes_no_skill_projection(engine: Engine) -> None:
    """Folding is a read: every family it could have written holds exactly the same rows."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000191", ACTIVITY_ASSESS)
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000192",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000192", attempt),
    )
    before = _family_counts(engine)

    check = _fold(engine)

    assert _family_counts(engine) == before
    # No `path_progress` projection row is filed either: the fold is derived per read.
    with read_transaction(engine) as connection:
        kinds = (
            connection.execute(
                select(PROJECTIONS.c.kind).where(PROJECTIONS.c.journey_id == JOURNEY)
            )
            .scalars()
            .all()
        )
    assert "path_progress" not in set(kinds)
    assert check.steps


def test_the_fold_is_byte_identical_at_the_same_watermark(engine: Engine) -> None:
    """Two folds of one record set serialise to the same bytes, clock or row order aside."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000201", ACTIVITY_ASSESS)
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000202",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000202", attempt),
    )
    _append_step_event(
        engine,
        event_id="event:0400a000-0000-7000-8000-000000000203",
        event_type=PATH_STEP_SKIPPED_EVENT,
        step_key=step_key_for(SKILL_VALIDATE, StepKind.VALIDATE),
        reason="Not applicable to this project.",
    )

    first = _fold(engine)
    second = _fold(engine)

    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert payload_content_hash(first.model_dump(mode="json")) == payload_content_hash(
        second.model_dump(mode="json")
    )
    # The document names the journal head its inputs were read through, and no instant.
    assert first.watermark > 0


# --- Scope ------------------------------------------------------------------------------------


def test_a_foreign_journey_and_an_absent_plan_are_refused_identically(engine: Engine) -> None:
    """A foreign journey and a journey whose plan is not stored refuse the same way."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    # The plan-less journey holds a path version but no plan record at the version its pointer
    # names, so its fold fails on the plan read rather than on the path read.
    _store_path(engine, _path(), journey_id=NO_PLAN_JOURNEY)

    with pytest.raises(NotFoundFailure) as foreign:
        _fold(engine, journey_id=FOREIGN_JOURNEY, owner_id=OTHER_OWNER)
    with pytest.raises(NotFoundFailure) as absent_plan:
        _fold(engine, journey_id=NO_PLAN_JOURNEY)

    assert (type(foreign.value), foreign.value.code, foreign.value.message) == (
        type(absent_plan.value),
        absent_plan.value.code,
        absent_plan.value.message,
    )
    assert dict(foreign.value.details) == dict(absent_plan.value.details) == {}
    # The owning journey folds exactly as before: a refusal elsewhere changes nothing here.
    assert _fold(engine).steps


def test_a_stored_path_version_is_pinned_by_the_fold(engine: Engine) -> None:
    """Pinning a path version folds that version; pinning an absent one is the same not-found."""
    _store_plan(engine, _plan())
    _store_path(engine, _path(version=1))
    _store_path(engine, _path(version=2))

    current = _fold(engine)
    pinned = _fold(engine, path_version=1)

    assert current.path_version == 2
    assert pinned.path_version == 1
    with pytest.raises(NotFoundFailure):
        _fold(engine, path_version=7)


def test_the_fold_reports_every_step_of_its_path_once(engine: Engine) -> None:
    """The document carries one entry per step key of the pinned path, in path order."""
    _store_plan(engine, _plan())
    path = _path()
    _store_path(engine, path)

    check = _fold(engine)

    assert [entry.step_key for entry in check.steps] == [step.step_key for step in path.steps]
    assert check.goal_version == path.goal_version


def test_the_service_binds_exactly_two_handlers(engine: Engine) -> None:
    """The closed handler mapping holds the fold and the one write beside it, and nothing else."""
    service = _service(engine)

    assert set(service.handlers()) == {"get_progress", SKIP_PATH_STEP}


# --- The one write beside the fold --------------------------------------------------------------


def test_a_skip_writes_one_event_and_the_fold_reads_it_as_skipped(engine: Engine) -> None:
    """A recorded skip appends one event carrying its key, version and reason, and reads back so."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    validate = step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)
    before = _family_counts(engine)

    check = _skip(engine, validate, reason="  I have already validated this at work.  ")

    rows = _step_event_rows(engine, validate)
    # Exactly one event, and it carries the step key, the path version and the learner's own words
    # trimmed rather than a state the caller claimed.
    assert len(rows) == 1
    assert rows[0] == {
        "step_key": validate,
        "path_version": 1,
        "reason": "I have already validated this at work.",
    }
    # The fold the write answers with reports the step as skipped, with the recorded reason.
    entry = _entry(check, validate)
    assert entry.state is StepState.SKIPPED
    assert entry.reason == "I have already validated this at work."
    # A skip writes one journal row and no other family: no step row, no evidence, no projection.
    after = _family_counts(engine)
    assert after[0] == before[0], "no projection row is written by a skip"
    assert after[1] == before[1], "no record row is written by a skip"
    assert after[2] == before[2] + 1, "exactly one journal row is appended"
    # The document names the watermark its inputs were read through, which now covers the event.
    assert check.watermark >= 1


def test_a_skip_without_a_reason_records_the_fixed_sentence(engine: Engine) -> None:
    """A skip nobody justified is recorded with one fixed sentence rather than an omission."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    validate = step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)

    check = _skip(engine, validate, reason=None)

    rows = _step_event_rows(engine, validate)
    assert len(rows) == 1
    # The event states the fixed sentence, and so does the fold that reads it.
    assert rows[0]["reason"] == SKIP_WITHOUT_REASON
    assert _entry(check, validate).reason == SKIP_WITHOUT_REASON
    assert "without giving a reason" in SKIP_WITHOUT_REASON


def test_a_repeated_skip_appends_no_second_event(engine: Engine) -> None:
    """A second call for the same path version and step is a replay, not a second skip."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    validate = step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)

    first = _skip(engine, validate, reason="Not applicable to this project.")
    events_after_first = _row_count(engine, EVENTS)
    second = _skip(engine, validate, reason="Not applicable to this project.")

    # One event stands, the count did not move, and the second call answered the same document
    # byte for byte: the replay is answered by the journal read, not by a uniqueness assumption.
    assert len(_step_event_rows(engine, validate)) == 1
    assert _row_count(engine, EVENTS) == events_after_first
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    assert first.watermark == second.watermark
    # And a replay with a different reason is still a replay: the recorded act does not change.
    third = _skip(engine, validate, reason="A different reason a retry happened to send.")
    assert _step_event_rows(engine, validate) == (
        {
            "step_key": validate,
            "path_version": 1,
            "reason": "Not applicable to this project.",
        },
    )
    assert third.model_dump(mode="json") == first.model_dump(mode="json")


def test_a_foreign_journey_and_an_unknown_step_key_are_refused_identically(
    engine: Engine,
) -> None:
    """A foreign journey and a step key the path does not carry answer one not-found."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    events_before = _row_count(engine, EVENTS)

    with pytest.raises(NotFoundFailure) as foreign:
        _skip(
            engine,
            step_key_for(SKILL_VALIDATE, StepKind.VALIDATE),
            journey_id=FOREIGN_JOURNEY,
            owner_id=OTHER_OWNER,
        )
    with pytest.raises(NotFoundFailure) as unknown_step:
        _skip(engine, step_key_for("skill:not-on-this-path", StepKind.VALIDATE))

    assert (type(foreign.value), foreign.value.code, foreign.value.message) == (
        type(unknown_step.value),
        unknown_step.value.code,
        unknown_step.value.message,
    )
    assert dict(foreign.value.details) == dict(unknown_step.value.details) == {}
    # Neither refusal appended anything, so a refused key cannot be probed for by its effect.
    assert _row_count(engine, EVENTS) == events_before


def test_a_stale_path_version_is_refused_and_writes_nothing(engine: Engine) -> None:
    """A skip filed against a path version that is not current is stale and appends nothing."""
    _store_plan(engine, _plan())
    _store_path(engine, _path(version=1))
    _store_path(engine, _path(version=2))
    validate = step_key_for(SKILL_VALIDATE, StepKind.VALIDATE)
    events_before = _row_count(engine, EVENTS)

    with pytest.raises(ConflictFailure) as raised:
        _skip(engine, validate, path_version=1)

    assert raised.value.code is ErrorCode.STALE_VERSION
    # Both versions travel in the allowlisted details, and nothing was written.
    assert dict(raised.value.details) == {"expected_version": 1, "actual_version": 2}
    assert _row_count(engine, EVENTS) == events_before
    assert _step_event_rows(engine, validate) == ()
    # The current version still records the skip, so the refusal is about the stale pin alone.
    current = _skip(engine, validate, path_version=2, reason="Already validated elsewhere.")
    assert _entry(current, validate).state is StepState.SKIPPED


def test_a_non_validate_step_cannot_be_skipped(engine: Engine) -> None:
    """A study, practice or assessment step is finished by its work, so a skip is refused."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    events_before = _row_count(engine, EVENTS)

    for step in _steps():
        if step.kind is StepKind.VALIDATE:
            continue
        with pytest.raises(PermissionFailure) as raised:
            _skip(engine, step.step_key, reason="I would rather not do this.")
        assert raised.value.code is ErrorCode.POLICY_REJECTED
        assert f"is a {step.kind.value} step" in raised.value.message

    # No refusal appended an event, so only the validation step is skippable at all.
    assert _row_count(engine, EVENTS) == events_before
    assert _step_event_rows(engine, step_key_for(SKILL_LEARN, StepKind.LEARN)) == ()
