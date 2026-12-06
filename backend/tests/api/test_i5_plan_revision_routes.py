"""P.04-ROUTE: the plan revision surface, mounted over real SQLite storage.

`propose_revision` and its `PlanRevisionStore` port are merged engine code with no route and no
adapter, so a learner cannot propose a revision and the P.07 review page has nothing to call. This
card mounts exactly that one operation, the way `I2.04` mounted approval: a SQLite adapter beside
the approval store, one CSRF-protected and replayable route, and the smallest surface binding that
wires the two together.

Every test drives the **real factory** over a migrated file, so storage, the commit path, the
adapter and the route are all the production ones. What is synthetic is the data: the journey, the
reviewed analysis and the plan are minted by the routes themselves from fixtures, and no test reads
a clock, calls a provider or touches a real CV.

What each clause of the card is proven by
-----------------------------------------
* **A proposal is a proposal.** `test_a_learner_proposes_a_revision_and_reads_the_diff` proposes one
  revision and asserts the published diff against the base version — added, removed, moved and
  resized activities with their exact minutes, the per-week totals before and after, and the
  learner's reason on every record — while `test_the_active_plan_is_unchanged_until_approval` reads
  the journey's own pointer columns to prove the proposal activated nothing.
* **Approval is what activates a revision.** `test_approving_the_proposal_then_activates_it` drives
  the approval route against the `proposed` version the revision wrote and then reads the pointer.
* **A moved base is refused.** `test_a_stale_base_is_refused_with_both_versions_and_no_write`
  revises the same base twice: the second attempt finds the plan a version further on, is
  `STALE_VERSION` with both versions in its allowlisted details, and writes nothing.
* **Scope is server-side.** `test_a_foreign_and_an_unknown_journey_are_one_not_found` compares a
  journey of another owner with an identifier that never existed: same content, same status, same
  headers, and no row written for either.
* **The unsafe route is authenticated and CSRF-protected.** Two tests present no session and no
  `X-CSRF-Token` and get `UNAUTHENTICATED` and `ACCESS_DENIED` for a body that is not even JSON, so
  the refusal provably happens before the body is read.
* **A replay is a replay.** `test_a_replay_returns_the_stored_receipt_and_writes_no_second_version`
  submits the same request under the same `Idempotency-Key` twice and asserts one stored version,
  one receipt and an identical published result.
* **The operation is published.** `test_the_published_operation_appears_in_the_openapi_document`
  reads the committed `openapi.json` and asserts the path, its operation identifier, its request
  schema and the members of its result, so a client can be generated from the document alone.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
    SESSIONS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME, SESSION_COOKIE_NAME, hash_session_token
from roleward.api.settings import Settings, TelemetryMode
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.gap_analysis import (
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
)
from roleward.engine.contracts.ids import ActivityId, ObjectiveId, PlanId
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.planning import (
    Activity,
    ActivityChangeKind,
    PlanApprovalState,
    PlanVersion,
)
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordType
from roleward.engine.runtime.planning import PROPOSE_PLAN_REVISION_OPERATION

#: Environment the served application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the client uses. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session, at the end of the representable clock rather than at a finite
#: pin: this suite proves API behaviour, not session expiry, and a finite pin rots into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: The one journey and owner the learner's tests use.
LEARNER_EMAIL: Final[str] = "reviser@example.test"
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9100-7000-8000-000000000011"
LEARNER_SESSION: Final[str] = "session:0190f3a0-9100-7000-8000-000000000012"
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9100-7000-8000-000000000013"

#: The second owner's journey, which the learner must never reach.
STRANGER_EMAIL: Final[str] = "outsider@example.test"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9100-7000-8000-000000000021"
STRANGER_SESSION: Final[str] = "session:0190f3a0-9100-7000-8000-000000000022"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9100-7000-8000-000000000023"

#: A journey identifier that never existed, for the indistinguishable-not-found proof.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9100-7000-8000-0000000000ff"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-reviser-session-token"
STRANGER_TOKEN: Final[str] = "synthetic-outsider-session-token"
LEARNER_CSRF: Final[str] = "synthetic-reviser-csrf-token"
STRANGER_CSRF: Final[str] = "synthetic-outsider-csrf-token"

#: The reviewed analysis each journey is planned from: the one input a generation cannot proceed
#: without. Its identifiers are per-journey so one scope cannot read the other's.
LEARNER_GAP: Final[str] = "gap:0190f3a0-9100-7000-8000-000000000031"
LEARNER_REQUIREMENT: Final[str] = "requirement:0190f3a0-9100-7000-8000-000000000032"
STRANGER_GAP: Final[str] = "gap:0190f3a0-9100-7000-8000-000000000033"
STRANGER_REQUIREMENT: Final[str] = "requirement:0190f3a0-9100-7000-8000-000000000034"

#: The skill the reviewed analysis records as uncovered, so the fixture planner schedules around it.
PLANNED_SKILL: Final[str] = "skill:api-idempotency"

#: The US-04 journey shape: eight weeks of ten hours, which is what the fixture planner schedules.
JOURNEY_START: Final[date] = date(2026, 1, 5)
JOURNEY_WEEKS: Final[int] = 8
JOURNEY_WEEK_MINUTES: Final[int] = 600

#: Replay keys inside the documented 8..128 character URL-safe set, one per reviewed decision.
GENERATE_KEY: Final[str] = "revision-route.generate.1"
REVISION_KEY: Final[str] = "revision-route.propose.1"
OTHER_REVISION_KEY: Final[str] = "revision-route.propose.2"
STRANGER_REVISION_KEY: Final[str] = "revision-route.propose.stranger"
APPROVAL_KEY: Final[str] = "revision-route.approve.1"

#: The learner's reason for the revision, and the reason a dropped objective carries.
REASON: Final[str] = "I want the reading done before the design work, so week one is lighter."
DROPPED_REASON: Final[str] = (
    "Coordination now comes after the design work, so it moves out of scope."
)

#: The minutes a resized activity carries after a revision. It is positive and smaller than every
#: activity the fixture planner schedules, so a resize is always a real reduction rather than a
#: change the plan could not express.
RESIZE_TO_MINUTES: Final[int] = 15

#: Body the transport must not parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"revised": '

#: Text that must never appear in a log line or a response body this suite inspects.
SENTINEL: Final[str] = "synthetic-learner-text-never-echoed"

#: Header the 401 challenge carries, per the error mapper's one challenge.
WWW_AUTHENTICATE_HEADER: Final[str] = "WWW-Authenticate"

#: Correlation header the failure renderer always sets; it differs per request, so a comparison of
#: two refusals excludes it while comparing every other header.
REQUEST_ID_HEADER: Final[str] = "X-Request-Id"

#: The published operation, as the API document names it.
REVISION_OPERATION_ID: Final[str] = "proposeJourneyPlanRevision"

#: Every member the published revision result may carry: the version, its diff, its receipt and the
#: pointer a client reads to prove nothing was activated. No prompt, no model text, no lease holder.
REVISION_RESULT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "active_plan_version",
        "diff",
        "plan",
        "receipt",
        "replayed",
        "schema_version",
    }
)

#: Every member a published diff record may carry, sorted.
DIFF_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "after_minutes",
        "base_version",
        "before_minutes",
        "changes",
        "postponed_objectives",
        "revised_version",
        "schema_version",
    }
)


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns.

    Attributes:
        email: Address the account is seeded with; never used to sign in.
        owner_id: Principal identifier every scoped row hangs off.
        session_id: Session row identifier.
        token: Cookie token presented as `__Host-roleward_session`.
        csrf: Token an unsafe request must echo in `X-CSRF-Token`.
        journey: Journey the principal owns.
        gap: The reviewed analysis its journey is planned from.
        requirement: Requirement the analysis names.
    """

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str
    gap: str
    requirement: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the request headers this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header. A test that omits it proves the
                unsafe route's refusal.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers

    def write_headers(self, key: str, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one JSON write request.

        Args:
            key: `Idempotency-Key` value the request is committed under.
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared JSON media type.
        """
        headers = {"Content-Type": "application/json", **self.headers(csrf=csrf)}
        headers["Idempotency-Key"] = key
        return headers


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
    gap=LEARNER_GAP,
    requirement=LEARNER_REQUIREMENT,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
    gap=STRANGER_GAP,
    requirement=STRANGER_REQUIREMENT,
)


@dataclass(frozen=True, slots=True)
class _Counts:
    """Row counts of the three tables a refused or replayed revision must leave untouched.

    Attributes:
        records: Committed record versions.
        keys: Recorded idempotency keys.
        runs: Recorded operation runs.
    """

    records: int
    keys: int
    runs: int


@dataclass(frozen=True, slots=True)
class _Mounted:
    """One real application served over this test's migrated file, and the engine it writes.

    Attributes:
        client: Client whose requests the real factory answers.
        engine: The application's own engine, read back to prove what the routes wrote.
    """

    client: httpx.Client
    engine: Engine


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


@contextmanager
def _serve(database_path: Path) -> Generator[_Mounted]:
    """Serve the real factory, with its real surfaces, over `database_path`.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The mounted application. The context manager runs the lifespan, which records the reviewed
        catalogue and disposes the engine, so Windows releases the file when the block exits.
    """
    application = create_app(_settings(database_path))
    engine = cast("Engine", application.state.engine)
    with TestClient(application, base_url=BASE_URL) as client:
        # Starlette types `TestClient` against `httpx2`, which this project does not install; the
        # cast restores the base its response members come from, as the other API tests do.
        yield _Mounted(client=cast("httpx.Client", client), engine=engine)


def _seed_account(engine: Engine, account: _Account) -> Scope:
    """Seed one owner, its credential, its live session, its journey and its reviewed analysis.

    Args:
        engine: This test's engine.
        account: Principal to insert, with the journey and the reviewed input it owns.

    Returns:
        The owner and journey scope the plan routes run in.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=account.owner_id, created_at=issued_at)
        )
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=account.owner_id,
                email=account.email,
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=account.session_id,
                owner_id=account.owner_id,
                token_hash=hash_session_token(account.token),
                csrf_token=account.csrf,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                mode=JourneyMode.CAREER_TRANSITION.value,
                status="active",
                title="Synthetic revision journey",
                target_date=None,
                hours_per_week=JOURNEY_WEEK_MINUTES // 60,
                capacity_minutes=[JOURNEY_WEEK_MINUTES] * JOURNEY_WEEKS,
                updated_at=issued_at,
                version=1,
            )
        )
    scope = Scope(owner_id=account.owner_id, journey_id=account.journey)
    # The journey's contract record is owner-scoped, which is the scope the create route commits it
    # in: both generation's frozen pin and the approval's pinned-constraints check resolve it
    # through `contract_scope`. A journey-scoped seed would hide a regression in that read.
    SqliteRecordStore(engine).put(
        Scope(owner_id=account.owner_id, journey_id=None),
        account.journey,
        Journey(
            id=account.journey,
            constraints=JourneyConstraints(
                mode=JourneyMode.CAREER_TRANSITION,
                starts_on=JOURNEY_START,
                duration_weeks=JOURNEY_WEEKS,
                week_capacity_minutes=(JOURNEY_WEEK_MINUTES,) * JOURNEY_WEEKS,
            ),
            created_at=SEEDED_AT,
        ),
        created_at=SEEDED_AT,
        expected_version=None,
    )
    SqliteRecordStore(engine).put(
        scope,
        account.gap,
        GapAnalysis(
            id=account.gap,
            requirement=RequirementVersionRef(id=account.requirement, version=1),
            skill_id=PLANNED_SKILL,
            # The analysis asserts nothing about the candidate: no claim, transfer hypothesis or
            # accepted evidence mentions the skill, which is the one classification a fixture can
            # state without also filing candidate evidence (IDD §5.1; T04).
            classification=GapClassification.UNKNOWN,
            basis=GapBasis.UNKNOWN,
            rationale=(
                "No validated claim, transfer hypothesis or accepted evidence mentions "
                f"{PLANNED_SKILL}."
            ),
            mapping=GapMappingRef(
                relation_type=RelationType.MAPS_TO_SKILL,
                from_id=account.requirement,
                to_id=PLANNED_SKILL,
            ),
            review_status=KnowledgeStatus.ACCEPTED,
        ),
        created_at=SEEDED_AT,
        expected_version=None,
    )
    return scope


@pytest.fixture()
def mounted(migrated_db_path: Path) -> Iterator[_Mounted]:
    """Serve the factory over this test's private migrated database, with both principals seeded.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        _seed_account(served.engine, LEARNER)
        _seed_account(served.engine, STRANGER)
        yield served


def _collection_path(journey: str) -> str:
    """Build the collection path of one journey.

    Args:
        journey: Journey whose plans are listed.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/plans"


def _revision_path(journey: str, version: int) -> str:
    """Build the path of one plan version's revision collection.

    Args:
        journey: Journey the plan belongs to.
        version: Base version the learner is revising.

    Returns:
        The request path.
    """
    return f"{_collection_path(journey)}/{version}/revisions"


def _approve_path(journey: str, version: int) -> str:
    """Build the path of one plan version's approval.

    Args:
        journey: Journey the plan belongs to.
        version: Draft version to activate.

    Returns:
        The request path.
    """
    return f"{_collection_path(journey)}/{version}/approve"


def _generate_draft(
    mounted_application: _Mounted, account: _Account, *, key: str
) -> tuple[PlanId, int]:
    """Generate one draft through the mounted route and return what it committed.

    Args:
        mounted_application: The served application.
        account: Signed-in owner the generation runs as.
        key: `Idempotency-Key` value the generation is committed under.

    Returns:
        The minted plan identifier and the draft version the receipt names.

    Raises:
        AssertionError: If the route refused the generation.
    """
    response = mounted_application.client.post(
        _collection_path(account.journey),
        content=json.dumps({"expected_journey_version": 1}),
        headers=account.write_headers(key),
    )
    assert response.status_code == 201, response.text
    receipt = response.json()["result"]
    return cast("PlanId", receipt["plan_id"]), cast("int", receipt["plan_version"])


def _approve(
    mounted_application: _Mounted, account: _Account, version: int, *, key: str
) -> httpx.Response:
    """Approve one draft version through the mounted route.

    Args:
        mounted_application: The served application.
        account: Signed-in owner the decision is made by.
        version: Draft version the path names; the body states the same one.
        key: `Idempotency-Key` value the decision is committed under.

    Returns:
        The response. The acknowledgement is always stated, so a plan with no omission is approved
        without the engine having to read the objectives to decide.
    """
    return mounted_application.client.post(
        _approve_path(account.journey, version),
        content=json.dumps({"expected_version": version, "acknowledge_uncovered": True}),
        headers=account.write_headers(key),
    )


def _read_plan(mounted_application: _Mounted, account: _Account, version: int) -> PlanVersion:
    """Read one plan version back from storage in the account's scope.

    Args:
        mounted_application: The served application.
        account: Signed-in owner the version belongs to.
        version: Exact version to read. The read resolves the plan lineage from the current record
            the journey holds, which is enough because every plan this suite makes is one lineage.

    Returns:
        The stored plan version.

    Raises:
        InvalidDocumentFailure: If the stored payload is not a plan version.
    """
    scope = Scope(owner_id=account.owner_id, journey_id=account.journey)
    records = SqliteRecordStore(mounted_application.engine)
    lineages = records.list(scope, RecordType.PLAN)
    assert lineages, "the journey holds no plan lineage"
    # One lineage is enough for this suite: every plan it makes is the plan the fixture planner
    # generated for the journey, and a second lineage would be a different card's proof.
    stored = records.read(scope, lineages[0].record_id, version)
    assert isinstance(stored.payload, PlanVersion)
    return stored.payload


def _revision_body(
    base: PlanVersion,
    *,
    move_activity: ActivityId | None = None,
    to_week: int = 2,
    resize_activity: ActivityId | None = None,
    to_minutes: int = 15,
    drop_objective: ObjectiveId | None = None,
    state_dropped_reason: bool = True,
    reason: str = REASON,
    dropped_reason: str = DROPPED_REASON,
) -> dict[str, object]:
    """Build one revision body from the stored base version, changing exactly what is asked for.

    Every activity field but the ones a test names is echoed exactly as the base version carries it,
    including `depends_on`. That matters: a body that dropped a prerequisite would differ from the
    base in a way no diff describes, so the "changes nothing" proof has to reproduce the stored plan
    faithfully rather than nearly.

    Args:
        base: The approved version the body revises, read from storage.
        move_activity: Activity to move into `to_week`, or `None` to leave placement alone. A test
            picks one whose dependents stay put, because a move that broke dependency order would be
            refused as a schedule rather than accepted as a revision.
        to_week: Week the moved activity is placed in.
        resize_activity: Activity whose minutes change, or `None`.
        to_minutes: Minutes the resized activity carries after the revision.
        drop_objective: Objective whose coverage the revision removes, or `None`. Every activity
            stops targeting it, and an activity left targeting nothing is removed, which is what
            makes the removal a real omission.
        state_dropped_reason: Whether the revision lists the dropped objective as uncovered with its
            reason. False is the silent omission the engine must refuse.
        reason: The learner's stated reason for the revision.
        dropped_reason: Reason the revision states for dropping `drop_objective`.

    Returns:
        The request body as it is serialised onto the wire: the revised content and the reason, and
        no plan identifier, version, approval state or input pin.
    """
    weeks: list[dict[str, object]] = []
    for week in base.weeks:
        activities: list[dict[str, object]] = []
        for activity in week.activities:
            objective_ids = [
                objective_id
                for objective_id in activity.objective_ids
                if objective_id != drop_objective
            ]
            if drop_objective is not None and not objective_ids:
                # The activity advanced only the dropped objective, so it goes with it: leaving it
                # behind would target an objective the plan no longer declares, which is an
                # `UNKNOWN_REFERENCE` refusal rather than the omission this test is about.
                continue
            minutes = activity.minutes
            if resize_activity is not None and activity.id == resize_activity:
                minutes = to_minutes
            activities.append(
                {
                    "id": activity.id,
                    "title": activity.title,
                    "activity_type": activity.activity_type,
                    "objective_ids": objective_ids,
                    "minutes": minutes,
                    "deliverable": activity.deliverable,
                    "rationale": activity.rationale,
                    "resource_ids": list(activity.resource_ids),
                    "depends_on": list(activity.depends_on),
                }
            )
        weeks.append({"week": week.week, "activities": activities})
    if move_activity is not None:
        moved = _take_activity(weeks, move_activity)
        _place_activity(weeks, moved, to_week)
    uncovered: list[dict[str, object]] = []
    if drop_objective is not None and state_dropped_reason:
        uncovered.append({"objective_id": drop_objective, "reason": dropped_reason})
    return {
        "revised": {
            "objective_ids": list(base.objective_ids),
            "weeks": weeks,
            "week_capacity_minutes": list(base.week_capacity_minutes),
            "total_cap_minutes": base.total_cap_minutes,
            "uncovered_objectives": uncovered,
        },
        "reason": reason,
    }


def _movable_activity(base: PlanVersion) -> ActivityId:
    """Return an activity that can be moved to another week without breaking dependency order.

    Args:
        base: The plan version being revised.

    Returns:
        The identifier of a week-1 activity nothing else depends on, so placing it in a later week
        keeps every prerequisite ahead of its dependent.
    """
    dependents = {
        dependency for activity in base.weeks[0].activities for dependency in activity.depends_on
    }
    for activity in reversed(base.weeks[0].activities):
        if activity.id not in dependents:
            return activity.id
    raise AssertionError("every scheduled activity has a dependent, so none can be moved")


def _droppable_objective(base: PlanVersion) -> ObjectiveId:
    """Return an objective whose coverage one removable activity carries.

    Args:
        base: The plan version being revised.

    Returns:
        The identifier of an objective that exactly one week-1 activity targets, so dropping that
        activity really leaves the objective uncovered.

    Raises:
        AssertionError: If the plan has no such objective, which would make the omission unprovable.
    """
    dependents = {
        dependency for activity in base.weeks[0].activities for dependency in activity.depends_on
    }
    for activity in base.weeks[0].activities:
        if activity.id in dependents or len(activity.objective_ids) != 1:
            continue
        objective_id = activity.objective_ids[0]
        carriers = [
            other
            for week in base.weeks
            for other in week.activities
            if objective_id in other.objective_ids
        ]
        if len(carriers) == 1:
            return objective_id
    raise AssertionError("no objective is carried by exactly one removable activity")


def _take_activity(weeks: list[dict[str, object]], activity_id: ActivityId) -> dict[str, object]:
    """Remove one activity from the week list and return it.

    Args:
        weeks: Mutable week documents being assembled.
        activity_id: Activity to remove from wherever it currently sits.

    Returns:
        The activity document that was removed.

    Raises:
        AssertionError: If no week scheduled the activity, which would make the test's premise
            wrong rather than the route's behaviour.
    """
    for week in weeks:
        activities = cast("list[dict[str, object]]", week["activities"])
        for position, activity in enumerate(activities):
            if activity["id"] == activity_id:
                return activities.pop(position)
    raise AssertionError(f"the base version schedules no activity {activity_id}")


def _place_activity(
    weeks: list[dict[str, object]], activity: dict[str, object], week_number: int
) -> None:
    """Append one activity to a numbered week.

    Args:
        weeks: Mutable week documents being assembled.
        activity: Activity document to place.
        week_number: One-based week to append it to.
    """
    for week in weeks:
        if week["week"] == week_number:
            cast("list[dict[str, object]]", week["activities"]).append(activity)
            return
    raise AssertionError(f"the revision has no week {week_number}")


def _propose(
    mounted_application: _Mounted,
    account: _Account,
    *,
    journey: str,
    version: int,
    body: Mapping[str, object] | None = None,
    raw: bytes | None = None,
    key: str = REVISION_KEY,
    csrf: bool = True,
    session: bool = True,
) -> httpx.Response:
    """Submit one revision request.

    Args:
        mounted_application: The served application.
        account: Principal that presents the request.
        journey: Journey the path names.
        version: Base version the path names.
        body: JSON body to send.
        raw: Raw bytes to send instead of `body`, for the malformed-body proofs.
        key: `Idempotency-Key` value.
        csrf: Whether to present the session's CSRF header.
        session: Whether to present the session cookie at all.

    Returns:
        The response.
    """
    assert body is not None or raw is not None
    headers = account.write_headers(key, csrf=csrf)
    if not session:
        headers.pop("Cookie")
        headers.pop(CSRF_HEADER_NAME, None)
    content = json.dumps(body).encode("utf-8") if raw is None else raw
    return mounted_application.client.post(
        _revision_path(journey, version), content=content, headers=headers
    )


def _failure_code(response: httpx.Response) -> str:
    """Return the typed failure code one response carries.

    Args:
        response: Response expected to be the shared failure envelope.

    Returns:
        The `result.code` text.
    """
    return cast("str", response.json()["result"]["code"])


def _details(response: httpx.Response) -> Mapping[str, object]:
    """Return the allowlisted details of one failure response.

    Args:
        response: Response expected to be the shared failure envelope.

    Returns:
        The `result.details` mapping.
    """
    return cast("Mapping[str, object]", response.json()["result"]["details"])


def _headers_without_request_id(response: httpx.Response) -> dict[str, str]:
    """Return one response's headers without the per-request correlation header.

    Args:
        response: Response to read.

    Returns:
        The remaining headers, lowercased by the client, so two refusals are comparable.
    """
    return {
        name: value
        for name, value in response.headers.items()
        if name.lower() != REQUEST_ID_HEADER.lower()
    }


def _count(table: Table, engine: Engine) -> int:
    """Count the rows of one table.

    Args:
        table: Table to count.
        engine: This test's engine.

    Returns:
        The row count.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _counts(engine: Engine) -> _Counts:
    """Count the tables a refused or replayed revision must leave untouched.

    Args:
        engine: This test's engine.

    Returns:
        Record, idempotency-key and operation-run row counts.
    """
    return _Counts(
        records=_count(RECORDS, engine),
        keys=_count(IDEMPOTENCY_KEYS, engine),
        runs=_count(OPERATION_RUNS, engine),
    )


def _stored_pointer(engine: Engine, account: _Account) -> tuple[object, object]:
    """Read the journey's approved-plan pointer from its projection row.

    Args:
        engine: This test's engine.
        account: Owner the journey belongs to.

    Returns:
        The `active_plan_id` and `active_plan_version` columns, untyped, so a test compares the
        stored pair rather than a decoded one.
    """
    statement = select(JOURNEYS.c.active_plan_id, JOURNEYS.c.active_plan_version).where(
        JOURNEYS.c.journey_id == account.journey,
        JOURNEYS.c.owner_id == account.owner_id,
    )
    with read_transaction(engine) as connection:
        row = connection.execute(statement).one()
    return row[0], row[1]


def _stored_revision_versions(
    engine: Engine, account: _Account, plan_id: PlanId
) -> tuple[int, ...]:
    """Read every stored version of one plan lineage, oldest first.

    Args:
        engine: This test's engine.
        account: Owner the plan belongs to.
        plan_id: Plan lineage to list.

    Returns:
        The versions written for that identifier, so a test can prove a commit wrote exactly one.
    """
    statement = (
        select(RECORDS.c.version)
        .where(
            RECORDS.c.owner_id == account.owner_id,
            RECORDS.c.journey_id == account.journey,
            RECORDS.c.record_id == plan_id,
        )
        .order_by(RECORDS.c.version)
    )
    with read_transaction(engine) as connection:
        return tuple(int(cast(int, value)) for value in connection.execute(statement).scalars())


def _an_approved_base(mounted_application: _Mounted, account: _Account) -> PlanVersion:
    """Mint one journey's draft, approve it, and read the approved version back.

    Args:
        mounted_application: The served application.
        account: Signed-in owner the plan belongs to.

    Returns:
        The approved plan version a revision starts from.

    Raises:
        AssertionError: If either route refused its request.
    """
    _, draft_version = _generate_draft(mounted_application, account, key=GENERATE_KEY)
    approved = _approve(mounted_application, account, draft_version, key=APPROVAL_KEY)
    assert approved.status_code == 200, approved.text
    return _read_plan(mounted_application, account, draft_version + 1)


# --- A revision is a proposal, and its diff is published -------------------------------------


def test_a_learner_proposes_a_revision_and_reads_the_diff(mounted: _Mounted) -> None:
    """A revision publishes the version, its diff and the learner's reason."""
    base = _an_approved_base(mounted, LEARNER)
    # The fixture plan schedules every activity in week 1. Moving one out of that week and resizing
    # another gives the diff one change of each kind the review page must render.
    moved = _movable_activity(base)
    resized = next(
        activity.id
        for activity in base.weeks[0].activities
        if activity.id != moved and activity.minutes > RESIZE_TO_MINUTES
    )
    before = _counts(mounted.engine)

    response = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(
            base,
            move_activity=moved,
            to_week=2,
            resize_activity=resized,
            to_minutes=RESIZE_TO_MINUTES,
        ),
    )

    assert response.status_code == 201, response.text
    envelope = response.json()
    assert envelope["operation"] == PROPOSE_PLAN_REVISION_OPERATION
    assert envelope["status"] == "complete"
    result = envelope["result"]
    # The published result is an allowlist: no prompt, no model text, no run of a model call.
    assert set(result) == REVISION_RESULT_FIELDS
    assert result["replayed"] is False
    # The committed version is the base's successor and is still a proposal.
    assert result["plan"]["plan_id"] == base.id
    assert result["plan"]["version"] == base.version + 1
    assert result["plan"]["approval_state"] == PlanApprovalState.PROPOSED.value
    before_minutes = [sum(activity.minutes for activity in week.activities) for week in base.weeks]
    moved_minutes = next(
        activity.minutes for activity in base.weeks[0].activities if activity.id == moved
    )
    resized_minutes = next(
        activity.minutes for activity in base.weeks[0].activities if activity.id == resized
    )
    assert result["plan"]["scheduled_minutes"] == (
        sum(before_minutes) - (resized_minutes - RESIZE_TO_MINUTES)
    )
    # The diff is the engine's own contract, published unchanged: a resize changes one week's total
    # and a move transfers an activity's minutes from one week to another.
    diff = result["diff"]
    assert set(diff) == DIFF_FIELDS
    assert diff["base_version"] == base.version
    assert diff["revised_version"] == base.version + 1
    assert diff["before_minutes"] == before_minutes
    assert diff["after_minutes"] == [
        before_minutes[0] - moved_minutes - (resized_minutes - RESIZE_TO_MINUTES),
        moved_minutes,
        *before_minutes[2:],
    ]
    assert sum(diff["after_minutes"]) - sum(diff["before_minutes"]) == (
        RESIZE_TO_MINUTES - resized_minutes
    )
    kinds = {change["kind"] for change in diff["changes"]}
    assert kinds == {ActivityChangeKind.MOVED.value, ActivityChangeKind.RESIZED.value}
    for change in diff["changes"]:
        assert change["reason"] == REASON
    # The receipt names both versions and the learner's reason.
    assert result["receipt"]["plan_id"] == base.id
    assert result["receipt"]["base_version"] == base.version
    assert result["receipt"]["revised_version"] == base.version + 1
    assert result["receipt"]["reason"] == REASON
    assert cast("str", result["receipt"]["receipt_id"]).startswith("run:")
    # Exactly one plan version, one idempotency key and one receipt row were written.
    after = _counts(mounted.engine)
    assert after.records == before.records + 1
    assert after.keys == before.keys + 1
    assert after.runs == before.runs + 1
    # The lineage gained exactly the version the receipt names: one per version number, no gaps and
    # no second write of the base.
    assert _stored_revision_versions(mounted.engine, LEARNER, base.id) == tuple(
        range(1, base.version + 2)
    )
    # The response is private preparation state, so it is never cached.
    assert response.headers["cache-control"] == "no-store"


def test_the_active_plan_is_unchanged_until_approval(mounted: _Mounted) -> None:
    """Proposing a revision never moves the journey's active plan pointer."""
    base = _an_approved_base(mounted, LEARNER)
    pointer_before = _stored_pointer(mounted.engine, LEARNER)
    assert pointer_before == (base.id, base.version)

    response = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(base, move_activity=_movable_activity(base)),
    )

    assert response.status_code == 201, response.text
    # The route publishes the pointer it read after the commit, and the stored pair is identical to
    # the one read before it: a revision is a proposal until `approve_plan` approves it (US-10).
    assert response.json()["result"]["active_plan_version"] == base.version
    assert _stored_pointer(mounted.engine, LEARNER) == pointer_before
    # The base version stays readable exactly as it was approved.
    assert _read_plan(mounted, LEARNER, base.version).approval_state is PlanApprovalState.APPROVED


def test_approving_the_proposal_then_activates_it(mounted: _Mounted) -> None:
    """The proposal becomes the active plan only when the learner approves that version."""
    base = _an_approved_base(mounted, LEARNER)
    moved = _movable_activity(base)
    proposed = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(base, move_activity=moved),
    )
    assert proposed.status_code == 201, proposed.text
    revised_version = cast("int", proposed.json()["result"]["plan"]["version"])
    assert _stored_pointer(mounted.engine, LEARNER) == (base.id, base.version)

    approved = _approve(mounted, LEARNER, revised_version, key=f"{APPROVAL_KEY}.revision")

    assert approved.status_code == 200, approved.text
    assert approved.json()["result"]["previous_version"] == revised_version
    assert _stored_pointer(mounted.engine, LEARNER) == (base.id, revised_version + 1)
    # Reading the version the learner is now working through answers an approved version whose
    # content is the one they revised, not the base they started from.
    active = _read_plan(mounted, LEARNER, revised_version + 1)
    assert active.approval_state is PlanApprovalState.APPROVED
    assert [activity.id for activity in active.weeks[1].activities] == [moved]


# --- Refusals write nothing ----------------------------------------------------------------


def test_a_stale_base_is_refused_with_both_versions_and_no_write(mounted: _Mounted) -> None:
    """A revision of a base the plan has moved past is `STALE_VERSION`, and nothing is written."""
    base = _an_approved_base(mounted, LEARNER)
    first = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(base, move_activity=_movable_activity(base)),
        key=REVISION_KEY,
    )
    assert first.status_code == 201, first.text
    before = _counts(mounted.engine)

    # The same base again, under a different key, so this is a second decision rather than a replay.
    stale = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(base, resize_activity=base.weeks[0].activities[1].id),
        key=OTHER_REVISION_KEY,
    )

    assert stale.status_code == 409, stale.text
    assert _failure_code(stale) == ErrorCode.STALE_VERSION.value
    details = _details(stale)
    assert details["expected_version"] == base.version
    assert details["actual_version"] == base.version + 1
    # No second version, key or run: the refusal happens inside the commit transaction.
    assert _counts(mounted.engine) == before
    assert _stored_revision_versions(mounted.engine, LEARNER, base.id) == tuple(
        range(1, base.version + 2)
    )


def test_a_revision_of_a_draft_is_refused_and_writes_nothing(mounted: _Mounted) -> None:
    """A revision starts from the approved plan, so a draft base is a policy refusal."""
    _, draft_version = _generate_draft(mounted, LEARNER, key=GENERATE_KEY)
    draft = _read_plan(mounted, LEARNER, draft_version)
    before = _counts(mounted.engine)

    refused = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=draft_version,
        body=_revision_body(draft, resize_activity=draft.weeks[0].activities[0].id),
    )

    assert refused.status_code == 422, refused.text
    assert _failure_code(refused) == ErrorCode.POLICY_REJECTED.value
    assert _details(refused)["field"] == "approval_state"
    assert _counts(mounted.engine) == before


def test_a_revision_that_changes_nothing_is_refused(mounted: _Mounted) -> None:
    """A version that describes no difference would add a review with nothing in it (T25)."""
    base = _an_approved_base(mounted, LEARNER)
    before = _counts(mounted.engine)

    refused = _propose(
        mounted, LEARNER, journey=LEARNER_JOURNEY, version=base.version, body=_revision_body(base)
    )

    assert refused.status_code == 422, refused.text
    assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value
    assert _counts(mounted.engine) == before


def test_dropping_an_objective_without_a_reason_is_refused(mounted: _Mounted) -> None:
    """An omission must state its reason, so no revision drops coverage silently."""
    base = _an_approved_base(mounted, LEARNER)
    before = _counts(mounted.engine)
    # The omission is real — no activity targets the objective any more — and the revision states no
    # reason for it, which is the silent drop the engine must refuse rather than record.
    body = _revision_body(
        base, drop_objective=_droppable_objective(base), state_dropped_reason=False
    )

    refused = _propose(mounted, LEARNER, journey=LEARNER_JOURNEY, version=base.version, body=body)

    assert refused.status_code == 422, refused.text
    assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value
    assert _counts(mounted.engine) == before


def test_a_revision_that_changes_the_number_of_weeks_is_refused(mounted: _Mounted) -> None:
    """A plan of another length is a new plan, never a revision of this one (PRD US-09)."""
    base = _an_approved_base(mounted, LEARNER)
    body = _revision_body(base, move_activity=_movable_activity(base))
    revised = cast("Mapping[str, object]", body["revised"])
    weeks = cast("list[dict[str, object]]", revised["weeks"])
    weeks.pop()
    before = _counts(mounted.engine)

    refused = _propose(mounted, LEARNER, journey=LEARNER_JOURNEY, version=base.version, body=body)

    assert refused.status_code == 422, refused.text
    assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value
    assert _details(refused)["field"] == "weeks"
    assert _counts(mounted.engine) == before


def test_a_body_member_the_route_owns_is_refused(mounted: _Mounted) -> None:
    """A caller cannot state a plan, a version, an approval state or a pin in the body."""
    base = _an_approved_base(mounted, LEARNER)
    body = _revision_body(base, move_activity=_movable_activity(base))
    # Every one of these is derived by the route from the path and the base version. A body that
    # could set one could revise a plan the learner never read, or claim an approval they never
    # gave.
    for member, value in (
        ("plan_id", base.id),
        ("base_version", base.version),
        ("approval_state", PlanApprovalState.APPROVED.value),
        ("input_versions", [entry.model_dump(mode="json") for entry in base.input_versions]),
        ("owner_id", LEARNER.owner_id),
    ):
        refused = _propose(
            mounted,
            LEARNER,
            journey=LEARNER_JOURNEY,
            version=base.version,
            body={**body, member: value},
            key=f"{REVISION_KEY}.{member}",
        )
        assert refused.status_code == 422, (member, refused.text)
        assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value


# --- Server-scoped authorisation -----------------------------------------------------------


def test_a_foreign_and_an_unknown_journey_are_one_not_found(mounted: _Mounted) -> None:
    """Another owner's journey and an identifier that never existed answer identically."""
    base = _an_approved_base(mounted, LEARNER)
    body = _revision_body(base, move_activity=_movable_activity(base))
    before = _counts(mounted.engine)

    foreign = _propose(
        mounted,
        LEARNER,
        journey=STRANGER_JOURNEY,
        version=base.version,
        body=body,
        key=STRANGER_REVISION_KEY,
    )
    unknown = _propose(
        mounted,
        LEARNER,
        journey=UNKNOWN_JOURNEY,
        version=base.version,
        body=body,
        key=STRANGER_REVISION_KEY,
    )

    for response in (foreign, unknown):
        assert response.status_code == 404, response.text
        assert _failure_code(response) == ErrorCode.NOT_FOUND.value
    assert foreign.content == unknown.content
    assert _headers_without_request_id(foreign) == _headers_without_request_id(unknown)
    # Both were refused before the body was parsed or a row was written.
    assert _counts(mounted.engine) == before


def test_a_request_without_a_session_is_refused_before_the_body_is_read(mounted: _Mounted) -> None:
    """A session-less request is a `401` for a body that is not even JSON."""
    base = _an_approved_base(mounted, LEARNER)
    before = _counts(mounted.engine)

    refused = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        raw=MALFORMED_BODY,
        session=False,
    )

    assert refused.status_code == 401, refused.text
    assert _failure_code(refused) == ErrorCode.UNAUTHENTICATED.value
    assert WWW_AUTHENTICATE_HEADER in refused.headers
    assert _counts(mounted.engine) == before


def test_an_unsafe_request_without_the_csrf_token_is_refused_before_the_body(
    mounted: _Mounted,
) -> None:
    """A request that presents the session but not its CSRF token is refused unparsed."""
    base = _an_approved_base(mounted, LEARNER)
    before = _counts(mounted.engine)

    refused = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        raw=MALFORMED_BODY,
        csrf=False,
    )

    assert refused.status_code == 403, refused.text
    assert _failure_code(refused) == ErrorCode.ACCESS_DENIED.value
    assert _counts(mounted.engine) == before


def test_the_same_malformed_body_on_the_own_journey_is_a_document_refusal(
    mounted: _Mounted,
) -> None:
    """The positive control: on the caller's own journey the body gate is what answers."""
    base = _an_approved_base(mounted, LEARNER)

    refused = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        raw=MALFORMED_BODY,
    )

    assert refused.status_code == 422, refused.text
    assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value


def test_a_request_that_declares_another_media_type_is_refused_without_reading_it(
    mounted: _Mounted,
) -> None:
    """A form-encoded body never reaches the surface, and the refusal names the media type."""
    base = _an_approved_base(mounted, LEARNER)
    before = _counts(mounted.engine)

    refused = mounted.client.post(
        _revision_path(LEARNER_JOURNEY, base.version),
        content=b"revised=...",
        headers={
            **LEARNER.headers(),
            "Content-Type": "application/x-www-form-urlencoded",
            "Idempotency-Key": REVISION_KEY,
        },
    )

    assert refused.status_code == 415, refused.text
    assert _failure_code(refused) == ErrorCode.UNSUPPORTED_MEDIA_TYPE.value
    assert _details(refused)["field"] == "content_type"
    assert _counts(mounted.engine) == before


def test_a_revision_body_over_the_cap_is_refused_with_the_limit(mounted: _Mounted) -> None:
    """An oversized revision is refused before it reaches the surface, naming its own ceiling."""
    from roleward.api.routes.plans import MAX_REVISION_BODY_BYTES  # noqa: PLC0415 - one use

    base = _an_approved_base(mounted, LEARNER)
    before = _counts(mounted.engine)
    body = _revision_body(base, move_activity=_movable_activity(base))
    body["reason"] = "x" * (MAX_REVISION_BODY_BYTES + 1)

    refused = _propose(mounted, LEARNER, journey=LEARNER_JOURNEY, version=base.version, body=body)

    assert refused.status_code == 413, refused.text
    assert _failure_code(refused) == ErrorCode.PAYLOAD_TOO_LARGE.value
    assert _details(refused)["limit"] == MAX_REVISION_BODY_BYTES
    assert _counts(mounted.engine) == before


# --- Replay -------------------------------------------------------------------------------


def test_a_replay_returns_the_stored_receipt_and_writes_no_second_version(
    mounted: _Mounted,
) -> None:
    """The same request under the same key answers the first commit, and writes nothing."""
    base = _an_approved_base(mounted, LEARNER)
    body = _revision_body(base, move_activity=_movable_activity(base))

    first = _propose(mounted, LEARNER, journey=LEARNER_JOURNEY, version=base.version, body=body)
    assert first.status_code == 201, first.text
    after_first = _counts(mounted.engine)
    pointer = _stored_pointer(mounted.engine, LEARNER)

    second = _propose(mounted, LEARNER, journey=LEARNER_JOURNEY, version=base.version, body=body)

    assert second.status_code == 201, second.text
    stored = first.json()["result"]
    replayed = second.json()["result"]
    assert replayed["replayed"] is True
    assert stored["replayed"] is False
    # The receipt, the diff, the version and the pointer are identical: a replay is the same
    # decision, not a second one.
    assert replayed["receipt"] == stored["receipt"]
    assert replayed["diff"] == stored["diff"]
    assert replayed["plan"] == stored["plan"]
    assert replayed["active_plan_version"] == stored["active_plan_version"]
    assert _counts(mounted.engine) == after_first
    assert _stored_pointer(mounted.engine, LEARNER) == pointer
    assert _stored_revision_versions(mounted.engine, LEARNER, base.id) == tuple(
        range(1, base.version + 2)
    )


def test_the_same_key_with_a_different_revision_is_a_conflict(mounted: _Mounted) -> None:
    """A key names one decision, so a different revision under it is not a replay."""
    base = _an_approved_base(mounted, LEARNER)
    first = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(base, move_activity=_movable_activity(base)),
    )
    assert first.status_code == 201, first.text
    after_first = _counts(mounted.engine)

    # A key names one decision: the plan, the base version and the learner's reason. The same key
    # under another reason is therefore a second decision, and the engine refuses it rather than
    # answering with the first revision.
    conflicting = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(
            base,
            resize_activity=base.weeks[0].activities[1].id,
            reason="A different reason for a different decision.",
        ),
    )

    assert conflicting.status_code == 409, conflicting.text
    assert _failure_code(conflicting) == ErrorCode.IDEMPOTENCY_CONFLICT.value
    assert _details(conflicting)["operation"] == PROPOSE_PLAN_REVISION_OPERATION
    assert _counts(mounted.engine) == after_first


# --- The published document ---------------------------------------------------------------


def test_the_published_operation_appears_in_the_openapi_document() -> None:
    """The committed document carries the route, its request schema and its result members."""
    document = json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8"))
    revision_path = "/api/v1/journeys/{journey_id}/plans/{plan_version}/revisions"

    assert revision_path in document["paths"]
    operation = document["paths"][revision_path]["post"]
    assert operation["operationId"] == REVISION_OPERATION_ID
    assert "201" in operation["responses"]
    # The request body is the revision contract, inlined beside the route as every hand-read body
    # is. It names no scope, plan, version or pin; the nested proposal is a component because the
    # same model is reachable from the result, so it is described once.
    request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert request_schema["title"] == "PlanRevisionRequest"
    assert set(request_schema["properties"]) == {"reason", "revised", "schema_version"}
    assert request_schema["additionalProperties"] is False
    assert set(document["components"]["schemas"]["PlanRevisionProposal"]["properties"]) == {
        "objective_ids",
        "schema_version",
        "total_cap_minutes",
        "uncovered_objectives",
        "week_capacity_minutes",
        "weeks",
    }
    # The published result is the version, the diff, the receipt and the pointer.
    result_schema = document["components"]["schemas"]["PlanRevisionResult"]
    assert set(result_schema["properties"]) == REVISION_RESULT_FIELDS
    assert "PlanRevisionDiff" in document["components"]["schemas"]
    # No refusal echoes a submitted value, so every documented response is the shared envelope.
    assert operation["responses"]["422"]["content"]["application/json"]["schema"]["$ref"].endswith(
        "/FailureEnvelope"
    )


def test_the_published_document_is_the_fresh_export_of_this_surface() -> None:
    """The committed `openapi.json` is exactly what this application exports."""
    assert cli.openapi_drift() == ()


def test_a_response_carrying_a_revision_is_never_cached(mounted: _Mounted) -> None:
    """A revision is private preparation state, so no success is cacheable."""
    base = _an_approved_base(mounted, LEARNER)

    response = _propose(
        mounted,
        LEARNER,
        journey=LEARNER_JOURNEY,
        version=base.version,
        body=_revision_body(base, resize_activity=base.weeks[0].activities[0].id),
    )

    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    assert SENTINEL not in response.text


def test_the_revision_request_model_refuses_a_scope_member() -> None:
    """The request model itself rejects every member the route owns, before any handler runs."""
    from pydantic import ValidationError  # noqa: PLC0415 - one use

    from roleward.api.plans import PlanRevisionRequest  # noqa: PLC0415 - one use

    with pytest.raises(ValidationError):
        PlanRevisionRequest.model_validate(
            {
                "revised": {
                    "objective_ids": ["objective:api-idempotency"],
                    "weeks": [{"week": 1, "activities": []}],
                    "week_capacity_minutes": [600],
                },
                "reason": REASON,
                "owner_id": LEARNER_OWNER,
            }
        )


def test_the_journey_analysis_is_the_only_seeded_input(mounted: _Mounted) -> None:
    """The suite's premise: the fixture plan is scheduled around the one reviewed analysis."""
    scope = Scope(owner_id=LEARNER.owner_id, journey_id=LEARNER_JOURNEY)
    stored = SqliteRecordStore(mounted.engine).read(scope, LEARNER_GAP)
    assert isinstance(stored.payload, GapAnalysis)
    assert stored.payload.skill_id == PLANNED_SKILL


def test_the_scheduled_activities_come_from_the_reviewed_analysis(mounted: _Mounted) -> None:
    """The draft the revision starts from schedules the skill the reviewed analysis names."""
    _, draft_version = _generate_draft(mounted, LEARNER, key=GENERATE_KEY)
    draft = _read_plan(mounted, LEARNER, draft_version)
    scheduled: Sequence[Activity] = tuple(
        activity for week in draft.weeks for activity in week.activities
    )

    assert scheduled
    # The plan targets the skill the reviewed analysis recorded, which is what makes the schedule
    # this suite revises the one the fixture planner produced from that analysis. An objective is
    # `objective:<slug>` and the skill is `skill:<slug>`, so the two are compared by slug.
    planned_slug = PLANNED_SKILL.split(":", 1)[1]
    assert any(
        objective_id.split(":", 1)[1] == planned_slug
        for activity in scheduled
        for objective_id in activity.objective_ids
    )
