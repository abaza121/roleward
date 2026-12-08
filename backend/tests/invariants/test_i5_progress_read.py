"""I5.08 invariants: the US-14 progress read keeps three separate metrics and one watermark.

US-14's first acceptance criterion asks for "learning time, tasks completed and skill evidence as
separate metrics" and IDD §5.2 refuses a numeric skill score, so every test below pins one rule of
the read rather than one function it calls.

* **Three metrics, never one.** Minutes, activity/attempt counts and the skill rows are three
  separate members, no member is a percentage, rate, average or score, and no field is a float.
* **Learning time is recorded estimated effort.** A completed activity contributes its plan estimate
  and a started one contributes nothing, so no stopwatch and no unrecorded work reaches the figure.
* **Counts are counts of rows.** Completed activities are counted from the plan's own schedule and
  not from attempts, and an `insufficient_evidence` judgement is not an accepted evaluation.
* **Skill evidence is the stored fold.** A `demonstrated` row names the records that proved it, a
  `needs_review` row is counted distinctly and never merged, and a self-report or an assisted pass
  stays what the stored fold said because this read folds nothing.
* **One watermark.** The report names the greater of the two reads' heads, every row states a
  watermark at or below it, and a row folded above it is refused rather than served.
* **Refusals are identical.** A journey with no approved plan, a journey with no plan pointer and a
  foreign journey all raise the same argument-less not-found.
* **No write, no clock.** The read writes no row of any family, adds no projection kind, holds no
  clock, and two reads at one watermark serialise to the same bytes.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, records are written through the store's own `put`, exposures through the
journal's own `append`, and skill-state rows through
`SqliteProjectionStore.store_projection`, so the read sees exactly the rows a deployment holds.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.persistence.projections import (
    SqlitePathProgressStore,
    SqliteProjectionStore,
)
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
    EventWatermark,
    ResponseExcerpt,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import RubricOutcome, SkillState
from roleward.engine.contracts.evidence import (
    EVIDENCE_POLICY_VERSION,
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
    can_support_demonstration,
)
from roleward.engine.contracts.ids import EvidenceId, ObjectiveId
from roleward.engine.contracts.notebook import (
    SourcePackRef,
    StudySession,
    StudySessionStatus,
)
from roleward.engine.contracts.path import (
    PathStep,
    SkillPathVersion,
    StepKind,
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
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    payload_content_hash,
)
from roleward.engine.runtime import progress as progress_module
from roleward.engine.runtime.evidence import SkillStateProjection
from roleward.engine.runtime.goal_gap import GOAL_GAP_EVIDENCE_SCOPE
from roleward.engine.runtime.path_progress import SKILL_PATH_PROJECTION_KIND
from roleward.engine.runtime.progress import (
    COUNTED_SKILL_STATES,
    ProgressReport,
    ProgressReportService,
    SkillEvidenceRow,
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
OWNER: Final[str] = "owner-i5-progress-read-lane-a"

#: A second owner, used only to prove a read cannot cross accounts.
OTHER_OWNER: Final[str] = "owner-i5-progress-read-lane-a-other"

#: The journey the reads are scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000003001"

#: A journey of `OWNER` whose active plan pointer names a version no record carries.
NO_PLAN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000003002"

#: A journey of `OWNER` that has never held an approved plan pointer at all.
NO_POINTER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000003003"

#: A journey of `OTHER_OWNER`, which carries no path of this owner's.
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000003004"

#: A journey identifier no row anywhere names, used as the unknown-journey control.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000003005"

#: The approved plan every activity is resolved against.
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-000000003011"

#: The plan version the activities belong to.
PLAN_VERSION: Final[int] = 1

#: The canonical skills the synthetic plan and rows name.
SKILL_LEARN: Final[str] = "skill:progress-read-learn"
SKILL_ASSESS: Final[str] = "skill:progress-read-assess"
SKILL_VALIDATE: Final[str] = "skill:progress-read-validate"
SKILL_REVIEW: Final[str] = "skill:progress-read-review"
SKILL_SELF: Final[str] = "skill:progress-read-self-report"

#: The activities the synthetic plan schedules, each with the estimate the tests sum.
ACTIVITY_LEARN: Final[str] = "activity:0400a000-0000-7000-8000-000000000401"
ACTIVITY_ASSESS: Final[str] = "activity:0400a000-0000-7000-8000-000000000402"
ACTIVITY_VALIDATE: Final[str] = "activity:0400a000-0000-7000-8000-000000000403"

#: Estimated minutes of each scheduled activity, chosen so a partial sum is unambiguous.
MINUTES_LEARN: Final[int] = 45
MINUTES_ASSESS: Final[int] = 30
MINUTES_VALIDATE: Final[int] = 60

#: The one objective the synthetic activities advance.
OBJECTIVE: Final[str] = "objective:progress-read-ship-the-endpoint"

#: A second objective, so a review row can name a required objective it did not demonstrate.
OBJECTIVE_OTHER: Final[str] = "objective:progress-read-explain-the-endpoint"

#: The frozen rubric the synthetic attempts name.
RUBRIC: Final[str] = "rubric:progress-read-endpoint"

#: The rubric version every judged record names.
RUBRIC_VERSION: Final[str] = "progress-read-rubric-v1"

#: The path policy version the synthetic path pins.
POLICY_VERSION: Final[str] = "path-policy/v1"

#: The reviewed graph version the synthetic path pins.
GRAPH_VERSION: Final[str] = "kg-test-v1"

#: First commit instant every seeded row uses.
FIRST_INSTANT: Final[datetime] = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)

#: Fixed instant the synthetic records claim they were observed at.
OBSERVED_AT: Final[datetime] = datetime(2026, 12, 8, 11, 0, tzinfo=UTC)

#: Stored text an anchor row records; the value is irrelevant to the read.
ANCHOR_CREATED_AT: Final[str] = FIRST_INSTANT.isoformat()

#: Member name fragments no report may carry, because each would be the blended figure US-14
#: refuses. `demonstrated` is a state name rather than a rate, so the probe is by fragment on the
#: names that can only be a derived ratio.
_FORBIDDEN_MEMBER_FRAGMENTS: Final[tuple[str, ...]] = (
    "percent",
    "_rate",
    "rate_",
    "ratio",
    "score",
    "average",
    "mean",
    "mastery",
    "readiness",
    "probability",
)

#: Source tokens that would prove the module reads an instant or mints an identifier.
_CLOCK_TOKENS: Final[tuple[str, ...]] = (
    "datetime",
    "monotonic",
    "perf_counter",
    "time.time",
    "random",
    "uuid",
)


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
        title: Human-readable title; no read here reads it.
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
        The engine, holding two owners and four journeys: the journey under test with an approved
        plan pointer, a journey whose pointer names no stored plan version, a journey with no plan
        pointer at all, and a journey of `OTHER_OWNER`. It is disposed afterwards so the file and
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
                    _journey_row(
                        JOURNEY, OWNER, "Progress read journey", plan_version=PLAN_VERSION
                    ),
                    # One active journey per owner is the migration's partial unique index, so the
                    # other journeys of this owner are archived; no read here reads their status.
                    _journey_row(
                        NO_PLAN_JOURNEY,
                        OWNER,
                        "Plan-less journey",
                        status="archived",
                        plan_version=PLAN_VERSION,
                    ),
                    _journey_row(
                        NO_POINTER_JOURNEY,
                        OWNER,
                        "Pointer-less journey",
                        status="archived",
                        plan_version=None,
                    ),
                    _journey_row(
                        FOREIGN_JOURNEY,
                        OTHER_OWNER,
                        "Foreign journey",
                        plan_version=PLAN_VERSION,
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


def _activity(activity_id: str, title: str, *, minutes: int) -> Activity:
    """Build one scheduled activity that advances the synthetic objective.

    Args:
        activity_id: `activity:<uuid7>` identifier of the activity.
        title: Human-readable title recorded on the activity.
        minutes: Estimated effort of the activity, in exact minutes.

    Returns:
        The activity, with no resources and no dependency.
    """
    return Activity(
        id=activity_id,
        title=title,
        activity_type="practice",
        objective_ids=(OBJECTIVE,),
        minutes=minutes,
        deliverable="One written explanation checked against the criterion.",
        rationale="The objective is not demonstrated yet.",
    )


def _plan(
    activities: Sequence[Activity] | None = None,
    *,
    state: PlanApprovalState = PlanApprovalState.APPROVED,
    version: int = PLAN_VERSION,
) -> PlanVersion:
    """Build one version of the synthetic plan.

    Args:
        activities: Activities the plan schedules, or `None` for the three synthetic ones.
        state: Whether this version is a draft or the approved plan.
        version: Record version the payload declares.

    Returns:
        The plan with exactly one week carrying the given activities.
    """
    scheduled = (
        (
            _activity(ACTIVITY_LEARN, "Study the endpoint", minutes=MINUTES_LEARN),
            _activity(ACTIVITY_ASSESS, "Demonstrate the endpoint", minutes=MINUTES_ASSESS),
            _activity(ACTIVITY_VALIDATE, "Validate the endpoint work", minutes=MINUTES_VALIDATE),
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


def _steps() -> tuple[PathStep, ...]:
    """Build the synthetic path's three steps, chained in path order.

    Returns:
        One `learn`, one `assess` and one `validate` step, each naming the previous one as its
        prerequisite.
    """
    kinds = (StepKind.LEARN, StepKind.ASSESS, StepKind.VALIDATE)
    skills = (SKILL_LEARN, SKILL_ASSESS, SKILL_VALIDATE)
    activities = (ACTIVITY_LEARN, ACTIVITY_ASSESS, ACTIVITY_VALIDATE)
    keys = tuple(step_key_for(skill, kind) for skill, kind in zip(skills, kinds, strict=True))
    dependencies = ((), (keys[0],), (keys[1],))
    return tuple(
        PathStep(
            step_key=key,
            skill_id=skill,
            kind=kind,
            prerequisite_step_keys=dependencies[index],
            activity_id=activities[index],
        )
        for index, (key, skill, kind) in enumerate(zip(keys, skills, kinds, strict=True))
    )


def _path(*, version: int = 1) -> SkillPathVersion:
    """Build one path version over the synthetic steps.

    Args:
        version: Path version number the document declares.

    Returns:
        The path document whose content hash is the digest of exactly its steps.
    """
    steps = _steps()
    return SkillPathVersion(
        version=version,
        goal_version=1,
        graph_version=GRAPH_VERSION,
        profile_version=1,
        policy_version=POLICY_VERSION,
        steps=steps,
        content_hash=path_content_hash(steps),
    )


def _store_path(engine: Engine, path: SkillPathVersion, *, journey_id: str = JOURNEY) -> None:
    """File one path version as a `skill_path` projection row, as the derivation's commit would.

    Args:
        engine: This test's engine.
        path: Path document to store.
        journey_id: Journey the row belongs to.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(PROJECTIONS).values(
                owner_id=OWNER,
                journey_id=journey_id,
                kind=SKILL_PATH_PROJECTION_KIND,
                key=f"path-version-{path.version}",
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
    return Evaluation(
        id=evaluation_id,
        attempt_id=attempt.id,
        activity_id=attempt.activity_id,
        rubric_id=RUBRIC,
        rubric_version=RUBRIC_VERSION,
        criterion_results=(
            CriterionResult(
                criterion_id="rubric:progress-read-criterion",
                outcome=aggregate,
                response_excerpt=excerpt,
                rationale="The answer shows the stored key and the outcome it replays.",
            ),
        ),
        aggregate=aggregate,
        feedback="The answer names the shared key and the outcome a duplicate request replays.",
        provenance=EvaluatorProvenance(
            prompt_version="assessor/v1",
            model="scripted-assessor",
            run_id="run:0400a000-0000-7000-8000-000000000491",
        ),
        evaluated_at=OBSERVED_AT,
    )


def _evidence(
    evidence_id: str,
    skill_id: str,
    *,
    attempt: Attempt | None = None,
    method: EvidenceMethod = EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    objective_id: str = OBJECTIVE,
    resource_ids: Sequence[str] = (),
) -> Evidence:
    """Build one evidence record about one skill of the synthetic journey.

    Args:
        evidence_id: `evidence:<uuid7>` identifier of the record.
        skill_id: Canonical skill the record is about.
        attempt: Attempt the record came from, or `None` for a record with no attempt.
        method: How the evidence was obtained.
        assistance: Assistance the learner recorded.
        objective_id: Objective the record was gathered for.
        resource_ids: Resources the record references, for a record with no attempt.

    Returns:
        The evidence record, supporting its claim at the journey's evidence scope.
    """
    return Evidence(
        id=evidence_id,
        skill_id=skill_id,
        objective_id=objective_id,
        scope=GOAL_GAP_EVIDENCE_SCOPE,
        method=method,
        claim_direction=EvidenceClaimDirection.SUPPORTS,
        assistance_level=assistance,
        resource_ids=tuple(resource_ids),
        attempt_id=None if attempt is None else attempt.id,
        rubric_version=None if attempt is None else RUBRIC_VERSION,
        observed_at=OBSERVED_AT,
    )


def _resource() -> str:
    """Return the one resource identifier a record the tests do not judge references.

    Returns:
        A `resource:` identifier, so evidence built without an attempt still points at what it was
        observed from, as the contract requires.
    """
    return "resource:progress-read-endpoint-lesson"


def _session(session_id: str, activity_id: str, *, status: StudySessionStatus) -> StudySession:
    """Build one study-session record for an activity.

    Args:
        session_id: `session:<uuid7>` identifier of the record.
        activity_id: Activity the learner is working on.
        status: Whether the session's work is finished.

    Returns:
        The session record pinning lesson version 1 and one pack version.
    """
    return StudySession(
        id=session_id,
        activity_id=activity_id,
        lesson_version=1,
        pack=SourcePackRef(pack_id="pack:0400a000-0000-7000-8000-000000000431", version=1),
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
        session_id="session:0400a000-0000-7000-8000-000000000441",
        activity_id=activity_id,
        lesson_version=1,
        objective_id=OBJECTIVE,
        objective_version=1,
        kind=kind,
        assistance=EXPOSURE_ASSISTANCE[kind],
    )


class _ExposureRecorded(StrEnum):
    """The documented `exposure_recorded` journal step, named locally.

    `JourneyMilestone` folds only the three journey steps a progress list shows, so this module
    cannot add a member to it; `append` reads the value's `.value` alone.
    """

    EXPOSURE_RECORDED = EXPOSURE_EVENT_TYPE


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


def _skill_projection(
    skill_id: str,
    state: SkillState,
    *,
    required: Sequence[ObjectiveId] = (OBJECTIVE,),
    demonstrated: Sequence[ObjectiveId] = (),
    evidence: Sequence[EvidenceId] = (),
    conflict_evidence: Sequence[EvidenceId] = (),
    watermark: EventWatermark = 0,
    scope_name: str = GOAL_GAP_EVIDENCE_SCOPE,
) -> SkillStateProjection:
    """Build one stored skill projection whose shape its state requires.

    Args:
        skill_id: Canonical skill the projection reports.
        state: IDD §5.2 state the fold decided.
        required: Objectives that must all be demonstrated at this scope.
        demonstrated: Objectives accepted evidence demonstrates.
        evidence: Supporting records the state rests on.
        conflict_evidence: Contradicting records behind a review, when any.
        watermark: Journal head the projection was folded through.
        scope_name: Stated scope of the claim.

    Returns:
        A validated `SkillStateProjection` with the partition the contract enforces.
    """
    missing = tuple(sorted(set(required) - set(demonstrated)))
    return SkillStateProjection(
        skill_id=skill_id,
        state=state,
        scope=scope_name,
        policy_version=EVIDENCE_POLICY_VERSION,
        watermark=watermark,
        required_objective_ids=tuple(sorted(required)),
        demonstrated_objective_ids=tuple(sorted(demonstrated)),
        missing_objective_ids=missing,
        evidence_ids=tuple(sorted(evidence)),
        conflict_evidence_ids=tuple(sorted(conflict_evidence)),
    )


def _store_skill(engine: Engine, projection: SkillStateProjection) -> None:
    """File one skill-state projection through the I4.03 adapter.

    Args:
        engine: This test's engine.
        projection: The validated projection to store.
    """
    SqliteProjectionStore(engine).store_projection(_scope(), projection, stored_at=FIRST_INSTANT)


def _service(engine: Engine) -> ProgressReportService:
    """Build one frozen progress-report service over the real adapters.

    Args:
        engine: This test's engine.

    Returns:
        The service over the path-progress store and the projection store.
    """
    return ProgressReportService(
        paths=SqlitePathProgressStore(engine),
        skills=SqliteProjectionStore(engine),
    )


def _read(
    engine: Engine,
    *,
    journey_id: str = JOURNEY,
    owner_id: str = OWNER,
) -> ProgressReport:
    """Read one journey's US-14 progress report through the composed service.

    Args:
        engine: This test's engine.
        journey_id: Journey to report.
        owner_id: Owner the read is authorised for.

    Returns:
        The progress report.
    """
    return _service(engine).read(Scope(owner_id=owner_id, journey_id=journey_id))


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
    """Count every family the read must leave exactly as it was.

    Args:
        engine: This test's engine.

    Returns:
        One count per family, in a fixed order, so two snapshots compare in one assertion.
    """
    tables = (PROJECTIONS, RECORDS, EVENTS, JOURNEYS, OWNERS)
    return tuple(_row_count(engine, table) for table in tables)


def _seeded(engine: Engine) -> None:
    """Store the plan and the path every progress read needs.

    Args:
        engine: This test's engine.
    """
    _store_plan(engine, _plan())
    _store_path(engine, _path())


def _assert_identical_refusal(failure: NotFoundFailure, other: NotFoundFailure) -> None:
    """Prove two not-found failures cannot be told apart.

    Args:
        failure: Refusal raised by one call.
        other: Refusal raised by the call it must match.
    """
    assert (type(failure), failure.code, failure.message) == (
        type(other),
        other.code,
        other.message,
    )
    assert dict(failure.details) == dict(other.details) == {}


# --- Learning time ---------------------------------------------------------------------------


def test_a_completed_activity_contributes_its_estimated_minutes_and_a_started_one_does_not(
    engine: Engine,
) -> None:
    """Learning time sums the plan estimate of completed activities only, never a clock."""
    _seeded(engine)
    _append_exposure(
        engine,
        _exposure(ACTIVITY_LEARN, kind=ExposureKind.READING_COMPLETED),
        event_id="event:0400a000-0000-7000-8000-000000000501",
    )
    # The second activity is started and unfinished: an active session is recorded work, not a
    # completion, so its estimate must not reach the learned total.
    _put(
        engine,
        "session:0400a000-0000-7000-8000-000000000502",
        _session(
            "session:0400a000-0000-7000-8000-000000000502",
            ACTIVITY_ASSESS,
            status=StudySessionStatus.ACTIVE,
        ),
    )

    report = _read(engine)

    assert report.learned_minutes == MINUTES_LEARN
    assert report.planned_minutes == MINUTES_LEARN + MINUTES_ASSESS + MINUTES_VALIDATE
    assert report.counts.completed_activities == 1
    assert report.counts.planned_activities == 3

    # A completed session is the other recorded completion, so the same estimate is learned from
    # the session rather than from a second exposure.
    _put(
        engine,
        "session:0400a000-0000-7000-8000-000000000503",
        _session(
            "session:0400a000-0000-7000-8000-000000000503",
            ACTIVITY_ASSESS,
            status=StudySessionStatus.COMPLETE,
        ),
    )

    finished = _read(engine)

    assert finished.learned_minutes == MINUTES_LEARN + MINUTES_ASSESS
    assert finished.counts.completed_activities == 2


# --- The three metrics -----------------------------------------------------------------------


def test_the_three_us14_metrics_are_separate_members_and_no_percentage_exists(
    engine: Engine,
) -> None:
    """Learning time, tasks completed and skill evidence are three members, with no score."""
    _seeded(engine)

    report = _read(engine)

    members = {field.name for field in dataclasses.fields(ProgressReport)}
    assert {
        "learned_minutes",
        "planned_minutes",
        "counts",
        "skills",
        "demonstrated",
        "needs_review",
        "not_assessed",
    } <= members
    # No blended figure: no member name suggests a percentage, average, score or prediction, and no
    # field is a float, which every one of those numbers would need.
    for name in members:
        assert not any(fragment in name for fragment in _FORBIDDEN_MEMBER_FRAGMENTS), name
    for field in dataclasses.fields(ProgressReport):
        assert "float" not in str(field.type), field.name
    assert isinstance(report.learned_minutes, int)
    assert isinstance(report.planned_minutes, int)
    assert isinstance(report.counts.completed_activities, int)
    assert isinstance(report.skills, tuple)
    # The three metrics are three answers about one journey, each readable on its own.
    assert report.planned_minutes > 0
    assert report.counts.planned_activities > 0
    assert report.skills == ()
    assert COUNTED_SKILL_STATES == (
        SkillState.DEMONSTRATED,
        SkillState.NEEDS_REVIEW,
        SkillState.NOT_ASSESSED,
    )


def test_tasks_completed_counts_completed_activities_not_attempts(engine: Engine) -> None:
    """Completed tasks are the plan's finished activities, not the answers judged about them."""
    _seeded(engine)
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000511", ACTIVITY_ASSESS)
    _put(engine, attempt.id, attempt)
    first = _evaluation("evaluation:0400a000-0000-7000-8000-000000000512", attempt)
    _put(engine, first.id, first)
    second = _attempt("attempt:0400a000-0000-7000-8000-000000000513", ACTIVITY_ASSESS, number=2)
    _put(engine, second.id, second)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000514",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000514", second),
    )

    report = _read(engine)

    # Two attempts and two judgements completed no scheduled activity, so the task metric stays 0.
    assert report.counts.completed_activities == 0
    assert report.counts.planned_activities == 3
    assert report.counts.attempts == 2
    assert report.learned_minutes == 0
    assert report.planned_minutes == MINUTES_LEARN + MINUTES_ASSESS + MINUTES_VALIDATE


def test_attempts_count_recorded_attempts_and_accepted_evaluations_are_separate(
    engine: Engine,
) -> None:
    """An attempted answer and an accepted judgement are two counts, not one ratio."""
    _seeded(engine)
    judged = _attempt("attempt:0400a000-0000-7000-8000-000000000521", ACTIVITY_ASSESS)
    _put(engine, judged.id, judged)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000522",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000522", judged),
    )
    # A judgement that decided nothing is not an accepted evaluation: `insufficient_evidence`
    # promotes nothing and mints nothing (I4.03).
    undecided = _attempt("attempt:0400a000-0000-7000-8000-000000000523", ACTIVITY_VALIDATE)
    _put(engine, undecided.id, undecided)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000524",
        _evaluation(
            "evaluation:0400a000-0000-7000-8000-000000000524",
            undecided,
            aggregate=RubricOutcome.INSUFFICIENT_EVIDENCE,
        ),
    )

    report = _read(engine)

    assert report.counts.attempts == 2
    assert report.counts.accepted_evaluations == 1
    assert report.counts.completed_activities == 0
    assert report.learned_minutes == 0


# --- Skill evidence --------------------------------------------------------------------------


def test_a_demonstrated_skill_names_the_evidence_that_proved_it(engine: Engine) -> None:
    """A demonstrated row links to the records and objectives the stored fold rests on."""
    _seeded(engine)
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000531", ACTIVITY_VALIDATE)
    _put(engine, attempt.id, attempt)
    record = _evidence(
        "evidence:0400a000-0000-7000-8000-000000000532", SKILL_VALIDATE, attempt=attempt
    )
    _put(engine, record.id, record)
    _store_skill(
        engine,
        _skill_projection(
            SKILL_VALIDATE,
            SkillState.DEMONSTRATED,
            demonstrated=(OBJECTIVE,),
            evidence=(record.id,),
        ),
    )

    report = _read(engine)

    row = report.skills[0]
    assert row.state is SkillState.DEMONSTRATED
    assert row.evidence_ids == (record.id,)
    assert row.objective_ids == (OBJECTIVE,)
    assert report.demonstrated == 1
    assert report.needs_review == 0
    assert report.not_assessed == 0


def test_needs_review_is_reported_distinctly_and_never_as_demonstrated(engine: Engine) -> None:
    """A contradiction creates its own state and its own count, never a rounding of another."""
    _seeded(engine)
    supporting = _evidence(
        "evidence:0400a000-0000-7000-8000-000000000541",
        SKILL_REVIEW,
        resource_ids=(_resource(),),
    )
    contradiction = _evidence(
        "evidence:0400a000-0000-7000-8000-000000000542",
        SKILL_REVIEW,
        resource_ids=(_resource(),),
    )
    _store_skill(
        engine,
        _skill_projection(
            SKILL_REVIEW,
            SkillState.NEEDS_REVIEW,
            required=(OBJECTIVE, OBJECTIVE_OTHER),
            demonstrated=(OBJECTIVE,),
            evidence=(supporting.id,),
            conflict_evidence=(contradiction.id,),
        ),
    )

    report = _read(engine)

    row = report.skills[0]
    assert row.state is SkillState.NEEDS_REVIEW
    # The support stays readable and the contradiction stays named on the stored row, so a reviewer
    # reaches both sides; the review is neither a demonstration nor an absence.
    assert row.evidence_ids == (supporting.id,)
    assert report.needs_review == 1
    assert report.demonstrated == 0
    assert report.not_assessed == 0


def test_a_self_reported_skill_is_never_demonstrated(engine: Engine) -> None:
    """A self-report reaches `familiar`, and this read re-folds nothing that could raise it."""
    _seeded(engine)
    self_report = _evidence(
        "evidence:0400a000-0000-7000-8000-000000000551",
        SKILL_SELF,
        method=EvidenceMethod.CANDIDATE_CORRECTION,
    )
    # The published structural gate already refuses this record for demonstration, and the stored
    # fold has therefore reported familiarity; the read must restate that rather than decide it.
    assert not can_support_demonstration(self_report)
    _store_skill(
        engine,
        _skill_projection(SKILL_SELF, SkillState.FAMILIAR, evidence=(self_report.id,)),
    )

    report = _read(engine)

    row = report.skills[0]
    assert row.state is SkillState.FAMILIAR
    assert row.objective_ids == ()
    assert report.demonstrated == 0
    assert report.not_assessed == 0
    # The read exposes no evidence-folding API at all, so no state can be re-derived here: the
    # module imports no fold and names no policy gate.
    for folded in (
        "build_skill_state",
        "project_skill_state",
        "rebuild_skill_state",
        "can_support_demonstration",
        "SUPPORT_LADDER",
    ):
        assert not hasattr(progress_module, folded), folded


def test_a_done_assisted_step_never_promotes_the_skill_or_the_metric(engine: Engine) -> None:
    """A hinted, accepted pass is practice: it is not a demonstration and completes nothing."""
    _seeded(engine)
    attempt = _attempt(
        "attempt:0400a000-0000-7000-8000-000000000561",
        ACTIVITY_VALIDATE,
        assistance=AssistanceLevel.HINTS,
    )
    _put(engine, attempt.id, attempt)
    judgement = _evaluation("evaluation:0400a000-0000-7000-8000-000000000562", attempt)
    _put(engine, judgement.id, judgement)
    assisted = _evidence(
        "evidence:0400a000-0000-7000-8000-000000000563",
        SKILL_VALIDATE,
        attempt=attempt,
        assistance=AssistanceLevel.HINTS,
    )
    _put(engine, assisted.id, assisted)
    _store_skill(
        engine,
        _skill_projection(SKILL_VALIDATE, SkillState.PRACTISING, evidence=(assisted.id,)),
    )

    report = _read(engine)

    row = report.skills[0]
    assert row.state is SkillState.PRACTISING
    assert report.demonstrated == 0
    # The accepted judgement is recorded work, so it counts as a judgement and an attempt, while the
    # activity it judged is still not completed and contributes no minute.
    assert report.counts.attempts == 1
    assert report.counts.accepted_evaluations == 1
    assert report.counts.completed_activities == 0
    assert report.learned_minutes == 0


def test_skill_rows_are_ordered_by_skill_id_and_carry_no_duplicate(engine: Engine) -> None:
    """Rows arrive in skill order, one per stored projection, and none repeats another."""
    _seeded(engine)
    first = _evidence(
        "evidence:0400a000-0000-7000-8000-000000000571",
        SKILL_ASSESS,
        resource_ids=(_resource(),),
    )
    for skill_id, state in (
        (SKILL_VALIDATE, SkillState.NOT_ASSESSED),
        (SKILL_ASSESS, SkillState.PRACTISING),
        (SKILL_LEARN, SkillState.NOT_ASSESSED),
    ):
        evidence = () if state is SkillState.NOT_ASSESSED else (first.id,)
        _store_skill(engine, _skill_projection(skill_id, state, evidence=evidence))
    # One skill stored at a second scope is a second row, not a duplicate of the first.
    _store_skill(
        engine,
        _skill_projection(
            SKILL_ASSESS,
            SkillState.DEMONSTRATED,
            demonstrated=(OBJECTIVE,),
            evidence=(first.id,),
            scope_name="capstone",
        ),
    )

    report = _read(engine)

    identifiers = [row.skill_id for row in report.skills]
    assert identifiers == sorted(identifiers)
    assert identifiers.count(SKILL_ASSESS) == 2
    assert len(set(report.skills)) == len(report.skills)
    assert all(isinstance(row, SkillEvidenceRow) for row in report.skills)
    # A `not_assessed` row is reported, never dropped, so an unassessed skill stays visible.
    assert report.not_assessed == 2
    assert report.demonstrated == 1


def test_the_report_names_one_watermark_at_or_after_every_row(engine: Engine) -> None:
    """One watermark covers both reads, and a row folded above it is refused, not served."""
    _seeded(engine)
    _append_exposure(
        engine,
        _exposure(ACTIVITY_LEARN, kind=ExposureKind.READING_COMPLETED),
        event_id="event:0400a000-0000-7000-8000-000000000581",
    )
    _store_skill(
        engine,
        _skill_projection(SKILL_LEARN, SkillState.NOT_ASSESSED),
    )

    report = _read(engine)

    assert report.watermark > 0
    assert all(row.watermark <= report.watermark for row in report.skills)

    # A stored row whose own fold ran through a later journal head than the journal actually holds
    # contradicts the report it would appear in, so the read refuses it as a document failure.
    _store_skill(
        engine,
        _skill_projection(SKILL_ASSESS, SkillState.NOT_ASSESSED, watermark=report.watermark + 5),
    )

    with pytest.raises(InvalidDocumentFailure) as refused:
        _read(engine)

    assert refused.value.code.value == "INVALID_DOCUMENT"
    assert dict(refused.value.details)["field"] == "watermark"


# --- Refusals --------------------------------------------------------------------------------


def test_a_journey_with_no_approved_plan_is_refused_like_an_unknown_journey(
    engine: Engine,
) -> None:
    """No approved plan means no progress, refused exactly as an unknown identifier is."""
    _store_plan(engine, _plan())
    _store_path(engine, _path())
    # Both plan-less journeys hold a path version, so each read fails on the plan rather than on the
    # path: one pointer names a version no record carries, the other names no plan at all.
    _store_path(engine, _path(), journey_id=NO_PLAN_JOURNEY)
    _store_path(engine, _path(), journey_id=NO_POINTER_JOURNEY)

    with pytest.raises(NotFoundFailure) as absent_version:
        _read(engine, journey_id=NO_PLAN_JOURNEY)
    with pytest.raises(NotFoundFailure) as absent_pointer:
        _read(engine, journey_id=NO_POINTER_JOURNEY)
    with pytest.raises(NotFoundFailure) as unknown:
        _read(engine, journey_id=UNKNOWN_JOURNEY)

    _assert_identical_refusal(absent_version.value, unknown.value)
    _assert_identical_refusal(absent_pointer.value, unknown.value)
    # The owning journey still reports, so one refusal changes nothing about another journey.
    assert _read(engine).planned_minutes > 0


def test_a_foreign_journey_reads_nothing_and_is_refused_identically(engine: Engine) -> None:
    """Another owner's journey is the same not-found as an absent one, and leaks no row."""
    _seeded(engine)
    _store_skill(engine, _skill_projection(SKILL_LEARN, SkillState.NOT_ASSESSED))
    before = _family_counts(engine)

    with pytest.raises(NotFoundFailure) as foreign:
        _read(engine, journey_id=FOREIGN_JOURNEY, owner_id=OTHER_OWNER)
    # The owner who does not hold the journey cannot borrow it by naming its owner instead.
    with pytest.raises(NotFoundFailure) as borrowed:
        _read(engine, journey_id=JOURNEY, owner_id=OTHER_OWNER)
    with pytest.raises(NotFoundFailure) as unknown:
        _read(engine, journey_id=UNKNOWN_JOURNEY)

    _assert_identical_refusal(foreign.value, unknown.value)
    _assert_identical_refusal(borrowed.value, unknown.value)
    assert _family_counts(engine) == before
    # The owning journey reports with its own skill row, unaffected by the refusals.
    owned = _read(engine)
    assert [row.skill_id for row in owned.skills] == [SKILL_LEARN]


# --- Purity ----------------------------------------------------------------------------------


def test_the_read_writes_no_row_and_reads_no_clock(engine: Engine) -> None:
    """The read is a read: no family changes, no projection kind appears, and no instant is read."""
    _seeded(engine)
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000591", ACTIVITY_ASSESS)
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000592",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000592", attempt),
    )
    _store_skill(engine, _skill_projection(SKILL_ASSESS, SkillState.PRACTISING))
    before = _family_counts(engine)

    report = _read(engine)

    assert _family_counts(engine) == before
    with read_transaction(engine) as connection:
        kinds = {
            kind
            for kind in connection.execute(
                select(PROJECTIONS.c.kind).where(PROJECTIONS.c.journey_id == JOURNEY)
            )
            .scalars()
            .all()
        }
    # No `progress` family is filed: the report is derived per read, exactly as I5.07's fold is.
    assert kinds == {SKILL_PATH_PROJECTION_KIND, "skill_state"}
    # The report is JSON-serialisable without a `default`, so it carries no instant at all.
    assert json.dumps(asdict(report), sort_keys=True)
    # The service holds no clock and the module names no clock-reading or identity-minting token.
    assert {field.name for field in dataclasses.fields(ProgressReportService)} == {
        "paths",
        "skills",
    }
    source = Path(str(progress_module.__file__)).read_text(encoding="utf-8")
    for token in _CLOCK_TOKENS:
        assert token not in source, token
    # The engine holds no SQL and no driver: the listing is the adapter's, and the read reaches it
    # only through the engine-side protocol.
    for token in ("sqlalchemy", "import sqlite3", "SELECT "):
        assert token not in source, token
    assert hasattr(SqliteProjectionStore, "journey_skill_states")
    assert "journey_skill_states" in progress_module.SkillStateStore.__dict__


def test_two_reads_at_one_watermark_are_byte_identical(engine: Engine) -> None:
    """Two reads of one record set serialise to the same bytes, so no time leaks into a report."""
    _seeded(engine)
    _append_exposure(
        engine,
        _exposure(ACTIVITY_LEARN, kind=ExposureKind.READING_COMPLETED),
        event_id="event:0400a000-0000-7000-8000-000000000601",
    )
    attempt = _attempt("attempt:0400a000-0000-7000-8000-000000000602", ACTIVITY_ASSESS)
    _put(engine, attempt.id, attempt)
    _put(
        engine,
        "evaluation:0400a000-0000-7000-8000-000000000603",
        _evaluation("evaluation:0400a000-0000-7000-8000-000000000603", attempt),
    )
    record = _evidence(
        "evidence:0400a000-0000-7000-8000-000000000604", SKILL_ASSESS, attempt=attempt
    )
    _put(engine, record.id, record)
    _store_skill(
        engine,
        _skill_projection(
            SKILL_ASSESS,
            SkillState.DEMONSTRATED,
            demonstrated=(OBJECTIVE,),
            evidence=(record.id,),
        ),
    )

    first = _read(engine)
    second = _read(engine)

    assert asdict(first) == asdict(second)
    assert json.dumps(asdict(first), sort_keys=True) == json.dumps(asdict(second), sort_keys=True)
    assert first.watermark > 0
    # The minutes, the counts and the evidence fold are all present at that one watermark, so the
    # identity above is not the identity of an empty document.
    assert first.learned_minutes == MINUTES_LEARN
    assert first.counts.attempts == 1
    assert first.demonstrated == 1
