"""I2.06 acceptance tests for the unmounted plan router and its transport contract.

These tests build a minimal authenticated application around `roleward.api.routes.plans.router` and
a `PlanSurface` implementation that answers from synthetic records, so nothing here needs the mount
card's SQLite adapters, the real factory or a sign-in. Each test proves one item of the card:

* **Unmounted but complete.** The router serves all five paths on a locally constructed application,
  every route publishes its own response model, and importing the real factory exposes no plan path
  in its routes or in the committed OpenAPI document — mounting stays the mount card's single
  decision.
* **Scope and CSRF before body.** A foreign journey, a missing session and a missing CSRF token are
  each refused for a body that is not even JSON, and the surface records no call. The same bytes on
  the caller's own journey are `INVALID_DOCUMENT`, which is the positive control proving the body
  gate exists and runs *after* scope.
* **Expected versions.** A generation whose stated journey version moved on is `STALE_VERSION` with
  both versions, and the surface is never called, so no run is pinned and no row is written. An
  approval goes through the real `approve_plan`: a commit that finds the draft moved on is the
  engine's own `STALE_VERSION` with both versions and no write, and a path and body that disagree
  are refused before any read.
* **Typed errors.** `STALE_VERSION`, `INVALID_MODEL_OUTPUT`, `BUDGET_EXCEEDED`, `POLICY_REJECTED`,
  `NOT_FOUND` and `IDEMPOTENCY_CONFLICT` reach the client with the statuses the central mapper
  assigns, in the shared failure envelope, with no route-local body and no second copy of the shape.
* **Operation status.** The status read reports a run's state in an allowlisted document: no plan
  text, no checkpoint payload, no lease holder. Another actor's run and an unknown one are the
  identical `NOT_FOUND`, status and headers.
* **No transport drift.** The committed `openapi.json` still renders byte-exactly and carries no
  plan path, which is what makes the mount card's regeneration mechanical.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the identifiers, journeys and plan records are invented, and no test opens a
socket, calls a provider or touches a real CV. The suite's autouse network guard stays in force.

The tests after the unmounted section serve the real factory over a migrated file. The
F-GOLDEN-01 ones drive the journey create route before the plan route, because the create route
writes a journey's contract record in a scope the plan routes must read it through. The
F-GOLDEN-09 ones add the approval half of that disagreement: the approval's pinned-constraints
check reads the same contract record, so a route-created journey must be approvable without
correcting its stored scope first. Every journey and plan there is minted by the mounted routes;
only the reviewed analysis a generation cannot proceed without is filed by the test, and it is
filed in the journey scope an analysis run writes it in.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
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
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import CODE_TO_STATUS, register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.plans import (
    PLAN_SURFACE_ATTRIBUTE,
    PlanActivitiesDocument,
    PlanActivityEntry,
    PlanApprovalDecision,
    PlanGenerationRequest,
    PlanRevisionProposal,
    PlanRunStatusDocument,
    PlanSurface,
    ScheduledPlanActivity,
    StoredPlanActivities,
    StoredPlanRevision,
    StoredPlanVersion,
)
from roleward.api.routes import plans
from roleward.api.settings import Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.dev import cli
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import ErrorCode, OperationStatus, RelationType
from roleward.engine.contracts.gap_analysis import (
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
)
from roleward.engine.contracts.ids import ActivityId, ObjectiveId, PlanId, RubricId, RunId
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
    Rubric,
    RubricCriterion,
    UncoveredObjective,
    validate_schedule,
)
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordType
from roleward.engine.runtime.errors import (
    ConflictFailure,
    NotFoundFailure,
    PermissionFailure,
    RolewardError,
)
from roleward.engine.runtime.plan_projection import build_plan_document
from roleward.engine.runtime.planning import (
    APPROVE_PLAN_OPERATION,
    PLAN_GENERATION_OPERATION,
    CommittedPlanApproval,
    CommittedPlanDraft,
    CommittedPlanRevision,
    PlanApproval,
    PlanApprovalCommit,
    PlanApprovalRequest,
    PlanApprovalStore,
    PlanDraft,
    PlanRevisionCommit,
    PlanRevisionRequest,
    PlanRevisionStore,
    approve_plan,
    propose_revision,
)
from roleward.engine.runtime.runner import RunCheckpoint, RunSnapshot

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: the fixture proves API behaviour, not session expiry, so it must outlive any clock
#: the suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: The instants the synthetic approval records; literal, so no test reads the wall clock.
APPROVAL_STARTED: Final[datetime] = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
APPROVAL_FINISHED: Final[datetime] = APPROVAL_STARTED + timedelta(seconds=1)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "planner@example.test"
STRANGER_EMAIL: Final[str] = "outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000001"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000002"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-0000000000ff"

#: F-GOLDEN-01's reviewed input: the one analysis a route-created journey is planned from.
ROUTE_GAP: Final[str] = "gap:0190f3a0-9000-7000-8000-000000000701"
ROUTE_REQUIREMENT: Final[str] = "requirement:0190f3a0-9000-7000-8000-000000000702"
ROUTE_SKILL: Final[str] = "skill:api-idempotency"

#: The second journey's reviewed input, under identifiers only that journey's scope may hold.
ROUTE_STRANGER_GAP: Final[str] = "gap:0190f3a0-9000-7000-8000-000000000703"
ROUTE_STRANGER_REQUIREMENT: Final[str] = "requirement:0190f3a0-9000-7000-8000-000000000704"

#: The US-04 form the create route accepts: eight weeks at ten hours a week.
ROUTE_JOURNEY_FORM: Final[Mapping[str, object]] = {
    "mode": "career_transition",
    "starts_on": "2026-01-05",
    "duration_weeks": 8,
    "hours_per_week": 10,
}

#: Replay keys the route-created journeys and their generations are committed under.
ROUTE_LEARNER_JOURNEY_KEY: Final[str] = "route-plan.journey.learner"
ROUTE_STRANGER_JOURNEY_KEY: Final[str] = "route-plan.journey.stranger"
ROUTE_PLAN_KEY: Final[str] = "route-plan.generate.learner"
ROUTE_FOREIGN_PLAN_KEY: Final[str] = "route-plan.generate.foreign"
ROUTE_UNKNOWN_PLAN_KEY: Final[str] = "route-plan.generate.unknown"

#: F-GOLDEN-09's further replay keys: a second decision about the same draft, a decision the
#: revised contract refuses, and the two refusals a foreign and an unknown journey answer.
ROUTE_STALE_PLAN_KEY: Final[str] = "route-plan.approve.stale-plan"
ROUTE_STALE_INPUT_KEY: Final[str] = "route-plan.approve.stale-input"
ROUTE_FOREIGN_APPROVAL_KEY: Final[str] = "route-plan.approve.foreign"
ROUTE_UNKNOWN_APPROVAL_KEY: Final[str] = "route-plan.approve.unknown"

#: F-GOLDEN-08's replay key, the version no plan of the fixture journeys ever held, and the two
#: plan identifiers it files directly: the other journey's lineage, and a second lineage of the
#: caller's own so one version can be held twice.
ROUTE_APPROVAL_KEY: Final[str] = "route-plan.approve.learner"
UNKNOWN_PLAN_VERSION: Final[int] = 9
SECOND_PLAN: Final[PlanId] = "plan:0190f3a0-9000-7000-8000-000000000602"
STRANGER_PLAN: Final[PlanId] = "plan:0190f3a0-9000-7000-8000-000000000603"

#: Owner and session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000011"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000012"
LEARNER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000021"
STRANGER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000022"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-planner-session-token"
STRANGER_TOKEN: Final[str] = "synthetic-outsider-session-token"
LEARNER_CSRF: Final[str] = "synthetic-planner-csrf-token"
STRANGER_CSRF: Final[str] = "synthetic-outsider-csrf-token"

#: The plan, objective, activity and run identifiers these fixtures pin.
PLAN: Final[PlanId] = "plan:0190f3a0-9000-7000-8000-000000000601"
OBJECTIVE: Final[ObjectiveId] = "objective:api-idempotency"
OPTIONAL_OBJECTIVE: Final[ObjectiveId] = "objective:distributed-coordination"
ACTIVITY_ONE: Final[ActivityId] = "activity:0190f3a0-9000-7000-8000-000000000605"
ACTIVITY_TWO: Final[ActivityId] = "activity:0190f3a0-9000-7000-8000-000000000606"
RUN: Final[RunId] = "run:0190f3a0-9000-7000-8000-000000000611"
APPROVAL_RUN: Final[RunId] = "run:0190f3a0-9000-7000-8000-000000000612"
STRANGER_RUN: Final[RunId] = "run:0190f3a0-9000-7000-8000-000000000613"
UNKNOWN_RUN: Final[RunId] = "run:0190f3a0-9000-7000-8000-0000000006ff"

#: The one frozen rubric the synthetic surface joins to `ACTIVITY_ONE`. `ACTIVITY_TWO` stays
#: unassessed, which is the `null` case the mounted proof exercises against a real reading activity.
RUBRIC: Final[RubricId] = "rubric:synthetic-replay-answer"

#: The pin the synthetic draft records: one analysis, one catalogue and one constraint version.
PIN: Final[tuple[PlanInputVersion, ...]] = (
    PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=2),
    PlanInputVersion(kind=PlanInputKind.ONTOLOGY, version=1),
    PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),
)

#: Replay keys inside the documented 8..128 character URL-safe set.
GENERATE_KEY: Final[str] = "synthetic-plan.generate.1"
APPROVE_KEY: Final[str] = "synthetic-plan.approve.1"

#: Body the transport must not parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"expected_journey_version": '

#: A body member a request must never be able to set, used to prove the models refuse unknown keys.
FORBIDDEN_MEMBER: Final[str] = "owner_id"

#: Text that would appear in the response if a payload, prompt or lease holder leaked.
SENTINEL: Final[str] = "synthetic-checkpoint-sentinel-never-returned"

#: The exact field set the status read may publish, sorted.
STATUS_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "attempt_count",
        "checkpoints",
        "error_code",
        "finished_at",
        "operation",
        "resumable",
        "result_available",
        "run_id",
        "schema_version",
        "stage",
        "started_at",
        "status",
    }
)

#: Every member the activities document may publish, sorted.
ACTIVITIES_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "activities",
        "plan_id",
        "plan_version",
        "schema_version",
    }
)

#: Every member one published activity entry may carry, sorted: the stored fields plus the week and
#: the two rubric references, and no criterion text.
ACTIVITY_ENTRY_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "activity_id",
        "activity_type",
        "deliverable",
        "depends_on",
        "minutes",
        "objective_ids",
        "rationale",
        "rubric_id",
        "rubric_version",
        "schema_version",
        "title",
        "week",
    }
)

#: Text the rubric criteria hold; an activities read must never publish it.
CRITERION_SENTINEL: Final[str] = "rubric:replay-rule-stated"

#: Header a 401 carries, per the error mapper's one challenge.
WWW_AUTHENTICATE_HEADER: Final[str] = "WWW-Authenticate"

#: Correlation header the failure renderer always sets; it differs per request, so a comparison of
#: two refusals excludes it while comparing every other header.
REQUEST_ID_HEADER: Final[str] = "X-Request-Id"

#: Every code the card names, with the status the one central mapping assigns it.
MAPPED_CODES: Final[tuple[tuple[ErrorCode, int], ...]] = (
    (ErrorCode.STALE_VERSION, 409),
    (ErrorCode.IDEMPOTENCY_CONFLICT, 409),
    (ErrorCode.INVALID_MODEL_OUTPUT, 502),
    (ErrorCode.BUDGET_EXCEEDED, 429),
    (ErrorCode.POLICY_REJECTED, 422),
    (ErrorCode.NOT_FOUND, 404),
)

#: Codes a generation start may answer with, which is what the start route documents.
GENERATION_CODES: Final[tuple[ErrorCode, ...]] = (
    ErrorCode.INVALID_MODEL_OUTPUT,
    ErrorCode.BUDGET_EXCEEDED,
    ErrorCode.IDEMPOTENCY_CONFLICT,
)

#: Codes an approval may answer with, which is what the approve route documents.
APPROVAL_CODES: Final[tuple[ErrorCode, ...]] = (
    ErrorCode.STALE_VERSION,
    ErrorCode.POLICY_REJECTED,
    ErrorCode.IDEMPOTENCY_CONFLICT,
)


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns.

    Attributes:
        email: Address the account was seeded with; never used to sign in.
        owner_id: Principal identifier every scoped row hangs off.
        session_id: Session row identifier.
        token: Cookie token presented as `__Host-roleward_session`.
        csrf: Token an unsafe request must echo in `X-CSRF-Token`.
        journey: Journey the principal owns.
    """

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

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
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


@dataclass(frozen=True, slots=True)
class _Principal:
    """One synthetic signed-in principal whose journey only the create route may mint.

    Attributes:
        email: Address the account is seeded with; never used to sign in.
        owner_id: Principal identifier every scoped row hangs off.
        session_id: Session row identifier.
        token: Cookie token presented as `__Host-roleward_session`.
        csrf: Token an unsafe request must echo in `X-CSRF-Token`.
    """

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str

    def headers(self) -> dict[str, str]:
        """Build the headers of one read request this principal presents.

        Returns:
            The `Cookie` header and the session's `X-CSRF-Token`.
        """
        return {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}", CSRF_HEADER_NAME: self.csrf}

    def write_headers(self, key: str) -> dict[str, str]:
        """Build the headers of one JSON write request this principal presents.

        Args:
            key: `Idempotency-Key` value the request is committed under.

        Returns:
            The request headers, including the declared JSON media type.
        """
        return {
            "Content-Type": "application/json",
            "Idempotency-Key": key,
            **self.headers(),
        }


#: F-GOLDEN-01's principals: each owns only the journey the create route mints in these tests.
ROUTE_LEARNER = _Principal(
    email="route-learner@example.test",
    owner_id="owner:0190f3a0-9000-7000-8000-000000000013",
    session_id="session:0190f3a0-9000-7000-8000-000000000023",
    token="synthetic-route-learner-session-token",
    csrf="synthetic-route-learner-csrf-token",
)

ROUTE_STRANGER = _Principal(
    email="route-outsider@example.test",
    owner_id="owner:0190f3a0-9000-7000-8000-000000000014",
    session_id="session:0190f3a0-9000-7000-8000-000000000024",
    token="synthetic-route-outsider-session-token",
    csrf="synthetic-route-outsider-csrf-token",
)


def _activity(identifier: ActivityId, objective: ObjectiveId, minutes: int) -> Activity:
    """Build one scheduled activity of the synthetic plan.

    Args:
        identifier: `activity:<uuid7>` identifier of the activity.
        objective: The plan objective it advances.
        minutes: Exact estimated effort.

    Returns:
        The activity, with the synthetic deliverable and rationale every test reuses.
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


def _rubric(activity_id: ActivityId) -> Rubric:
    """Build the one frozen rubric that judges a synthetic activity.

    Args:
        activity_id: Activity the rubric judges.

    Returns:
        The rubric at version 1 with two criteria, one of them critical.
    """
    return Rubric(
        id=RUBRIC,
        activity_id=activity_id,
        version="1",
        criteria=(
            RubricCriterion(
                id="rubric:replay-rule-stated",
                statement="States the rule a repeated request follows.",
                observable_evidence="The answer names the stored key and one effect.",
                required=True,
                critical=True,
            ),
            RubricCriterion(
                id="rubric:scope-limit-named",
                statement="Names the scope limit the note states.",
                observable_evidence="The answer names one boundary of the stored rule.",
                required=True,
                critical=False,
            ),
        ),
    )


def _objective(identifier: ObjectiveId, *, essential: bool) -> LearningObjective:
    """Build one stored objective record.

    Args:
        identifier: `objective:<slug>` identifier of the objective.
        essential: Whether the plan must cover it.

    Returns:
        The objective at version 1 with one observable criterion.
    """
    return LearningObjective(
        id=identifier,
        target_id="skill:api-idempotency",
        observable_action="Make a repeated request produce one effect.",
        depth="apply",
        essential=essential,
        evidence_criteria=("The endpoint answers a replay without a second write.",),
        version=1,
    )


def _plan(
    version: int = 1,
    *,
    state: PlanApprovalState = PlanApprovalState.PROPOSED,
    uncovered: Sequence[UncoveredObjective] = (),
) -> PlanVersion:
    """Build one version of the synthetic plan.

    Args:
        version: Record version of this plan version.
        state: Approval state the version carries.
        uncovered: Objectives the plan declares uncovered, each with a reason.

    Returns:
        A two-week plan with explicit capacities, two activities and the declared omissions.
    """
    return PlanVersion(
        id=PLAN,
        version=version,
        approval_state=state,
        input_versions=PIN,
        objective_ids=(OBJECTIVE, OPTIONAL_OBJECTIVE),
        weeks=(
            PlanWeek(week=1, activities=(_activity(ACTIVITY_ONE, OBJECTIVE, 60),)),
            PlanWeek(week=2, activities=(_activity(ACTIVITY_TWO, OPTIONAL_OBJECTIVE, 90),)),
        ),
        week_capacity_minutes=(600, 600),
        total_cap_minutes=1200,
        uncovered_objectives=tuple(uncovered),
    )


def _objectives() -> Mapping[ObjectiveId, LearningObjective]:
    """Build the two objective records the synthetic plan targets.

    Returns:
        One essential and one optional objective, keyed by identifier.
    """
    return {
        OBJECTIVE: _objective(OBJECTIVE, essential=True),
        OPTIONAL_OBJECTIVE: _objective(OPTIONAL_OBJECTIVE, essential=False),
    }


class _Approvals:
    """An in-memory `PlanApprovalStore` and `PlanRevisionStore` combined.

    It refuses exactly what storage would refuse, for both decisions. It exists so the approval and
    revision routes are proven through the real `approve_plan` and `propose_revision`: each
    commit's expected-version check runs inside the commit, against the version current in this
    store, and the writes land on a working copy published only when the whole decision succeeds.
    That is what makes "a stale decision names both versions and writes nothing" observable here
    while the SQLite implementations stay the commit path's own code.

    Attributes:
        plans: Committed plan versions per identifier, oldest first.
        objectives: The objective records this store holds.
        current_version: Version storage reports as current for the synthetic plan.
        receipts: Stored approvals keyed by replay key.
        revisions: Stored revision receipts keyed by replay key.
        writes: Writes a successful commit published.
        commits: Commits attempted, including refused ones.
    """

    def __init__(self, *, current_version: int = 1) -> None:
        """Seed the store with the synthetic plan's committed versions.

        Args:
            current_version: Version this store reports as current for the plan. A larger value
                stands in for a revision that landed after the learner opened the draft: the
                reviewed draft is still readable at its own version, and the commit's own check is
                what refuses the activation.
        """
        self.plans: dict[PlanId, list[PlanVersion]] = {
            PLAN: [
                _plan(
                    version,
                    state=PlanApprovalState.PROPOSED
                    if version == 1
                    else PlanApprovalState.APPROVED,
                )
                for version in range(1, current_version + 1)
            ]
        }
        self.objectives = dict(_objectives())
        self.current_version = current_version
        self.receipts: dict[str, CommittedPlanApproval] = {}
        self.revisions: dict[str, CommittedPlanRevision] = {}
        self.writes: list[str] = []
        self.commits = 0

    def stored_approval(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanApproval | None:
        """Read the approval this replay key already committed, if any.

        Args:
            scope: Owner and journey the key belongs to.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The stored receipt, or `None` for a key that has not committed.
        """
        del scope, operation
        return self.receipts.get(replay_key)

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: int) -> PlanVersion:
        """Read one exact plan version inside the scope.

        Args:
            scope: Owner and journey the plan belongs to.
            plan_id: Plan identifier to read.
            version: Exact version requested.

        Returns:
            The stored plan version.

        Raises:
            NotFoundFailure: If the identifier or the version is not visible in this scope.
        """
        del scope
        versions = self.plans.get(plan_id)
        if versions is None or not 1 <= version <= len(versions):
            raise NotFoundFailure()
        return versions[version - 1]

    def stored_objectives(
        self, scope: Scope, objective_ids: Sequence[ObjectiveId]
    ) -> Mapping[ObjectiveId, LearningObjective]:
        """Read the current version of each objective one plan version declares.

        Args:
            scope: Owner and journey the objectives belong to.
            objective_ids: Canonical identifiers the plan declares.

        Returns:
            One entry per identifier this store holds.
        """
        del scope
        return {
            identifier: self.objectives[identifier]
            for identifier in objective_ids
            if identifier in self.objectives
        }

    def commit_approval(self, scope: Scope, request: PlanApprovalCommit) -> CommittedPlanApproval:
        """Activate one plan version only if its expectations still hold.

        Args:
            scope: Journey the plan and its pointer belong to.
            request: The approved version, its expectations and the receipt's provenance.

        Returns:
            The committed activation, or the identical stored receipt on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` when the draft is no longer current, with both
                versions and nothing written.
        """
        self.commits += 1
        stored = self.receipts.get(request.replay_key)
        if stored is not None:
            return stored
        current = len(self.plans[request.plan.id])
        if current != request.expected_plan_version:
            # The commit's own check: the reader's expectation is compared with what storage holds
            # inside the transaction, so a revision that landed after the read is refused here.
            raise ConflictFailure(
                ErrorCode.STALE_VERSION,
                "the reviewed plan version is no longer current; nothing was written.",
                details={
                    "record_id": request.plan.id,
                    "expected_version": request.expected_plan_version,
                    "actual_version": current,
                },
                retryable=True,
            )
        self.plans[request.plan.id].append(request.plan)
        self.writes.append("plan_version")
        journey = scope.journey_id
        if journey is None:
            raise ValueError("an approval commit needs a journey-scoped scope")
        receipt = CommittedPlanApproval(
            run_id=request.run_id,
            journey_id=journey,
            plan_id=request.plan.id,
            plan_version=request.plan.version,
            previous_version=request.expected_plan_version,
            acknowledge_uncovered=request.acknowledge_uncovered,
        )
        self.receipts[request.replay_key] = receipt
        return receipt

    def stored_revision(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanRevision | None:
        """Read the revision this replay key already committed, if any.

        Args:
            scope: Owner and journey the key belongs to.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The stored receipt, or `None` for a key that has not committed.
        """
        del scope, operation
        return self.revisions.get(replay_key)

    def commit_revision(self, scope: Scope, commit: PlanRevisionCommit) -> CommittedPlanRevision:
        """Propose one plan version only if its base is still the current approved version.

        Args:
            scope: Owner and journey the plan belongs to.
            commit: The proposed version, its recorded diff and the request naming both versions.

        Returns:
            The recorded receipt, or the identical stored one on a replay. The journey pointer is
            deliberately not written, because a revision is a proposal until it is approved.

        Raises:
            ConflictFailure: `STALE_VERSION` when the base is no longer current, with both versions
                and nothing written.
            PermissionFailure: `POLICY_REJECTED` when the current version is not approved.
        """
        request = commit.request
        stored = self.revisions.get(request.replay_key)
        if stored is not None:
            return stored
        current = len(self.plans[request.plan_id])
        if current != request.base_version:
            raise ConflictFailure(
                ErrorCode.STALE_VERSION,
                "the plan moved on from the version the revision starts at; nothing was written.",
                details={
                    "record_id": request.plan_id,
                    "expected_version": request.base_version,
                    "actual_version": current,
                },
                retryable=True,
            )
        if self.plans[request.plan_id][-1].approval_state is not PlanApprovalState.APPROVED:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                "the stored plan version is not approved; the active plan is unchanged.",
                details={"record_id": request.plan_id, "field": "approval_state"},
            )
        journey = scope.journey_id
        if journey is None:
            raise ValueError("a revision commit needs a journey-scoped scope")
        receipt = CommittedPlanRevision(
            receipt_id=f"run:revision-{request.replay_key}",
            journey_id=journey,
            plan_id=request.plan_id,
            base_version=request.base_version,
            revised_version=request.revised.version,
            reason=request.reason,
        )
        self.plans[request.plan_id].append(request.revised)
        self.revisions[request.replay_key] = receipt
        self.writes.append("revision_version")
        return receipt


class _Surface:
    """A `PlanSurface` over synthetic records that records what the transport asked for.

    It applies the port's documented rule the transport depends on: every read is filtered on the
    caller's scope, so a plan, a version or a run of another journey is the identical
    `NotFoundFailure` an absent one raises. Approval is delegated to the real `approve_plan` and a
    real `PlanApprovalStore`, so the engine's own stale and policy refusals are what the route
    renders; the other operations answer from the fixtures or raise the error a test scripts.

    Attributes:
        journey: Journey that owns the synthetic plans and runs.
        plans: Current plan versions per identifier.
        runs: Stored run snapshots per run identifier.
        approvals: Store the approval operation reads and commits through.
        revisions: The same store seen through `PlanRevisionStore`, which the revision operation
            reads and commits through.
        objectives: Objective records the synthetic plan targets.
        rubrics: Frozen rubrics per activity, joined by `read_activities` exactly as the mounted
            surface joins the stored `RUBRIC` rows.
        calls: Port calls the transport made, in call order, with the scope it passed.
        generation_error: Error `start_generation` raises instead of answering, when set.
        document_filed: True while the version read has a document to answer with.
        list_error: Error `plan_versions` raises instead of answering, when set.
        read_error: Error `read_plan` raises instead of answering, when set.
        activities_error: Error `read_activities` raises instead of answering, when set.
        status_error: Error `run_status` raises instead of answering, when set.
        revision: The proposed version a revision answers with, built from the seeded plan.
        revision_replayed: True while a revision answers as a replay of a stored receipt.
        active_plan_version: Version the journey works through, as the revision result reports it.
    """

    def __init__(self) -> None:
        """Seed the surface with one draft plan, one stored generation run and one rubric."""
        self.journey: str = LEARNER_JOURNEY
        self.plans: dict[PlanId, PlanVersion] = {PLAN: _plan()}
        self.runs: dict[RunId, RunSnapshot] = {RUN: _snapshot(RUN)}
        self.objectives = _objectives()
        self.rubrics: dict[ActivityId, Rubric] = {ACTIVITY_ONE: _rubric(ACTIVITY_ONE)}
        # One store object serves both ports; the two attributes keep each port's type, so a test
        # can still substitute a failing approval store without also breaking the revision port.
        store: _Approvals = _Approvals()
        self.approvals: PlanApprovalStore = store
        self.revisions: PlanRevisionStore = store
        self.calls: list[tuple[str, Scope | None]] = []
        self.document_filed: bool = True
        self.generation_error: RolewardError | None = None
        self.list_error: RolewardError | None = None
        self.read_error: RolewardError | None = None
        self.activities_error: RolewardError | None = None
        self.status_error: RolewardError | None = None
        self.revision: PlanVersion = _plan(2, state=PlanApprovalState.PROPOSED)
        self.revision_replayed: bool = False
        self.active_plan_version: int | None = 1

    def start_generation(self, scope: Scope, *, replay_key: str) -> PlanDraft:
        """Answer one generation with the seeded draft, or the scripted error.

        Args:
            scope: Owner and journey the generation runs in.
            replay_key: Caller-supplied replay key.

        Returns:
            The committed draft the fixtures describe.

        Raises:
            RolewardError: The error a test scripted, when one is set.
        """
        del replay_key
        self.calls.append(("start_generation", scope))
        self._require(scope)
        if self.generation_error is not None:
            raise self.generation_error
        return _draft()

    def plan_versions(self, scope: Scope) -> tuple[PlanVersion, ...]:
        """Answer the collection read inside the caller's scope.

        Args:
            scope: Owner and journey to list inside.

        Returns:
            The current plan versions the fixtures hold.
        """
        self.calls.append(("plan_versions", scope))
        self._require(scope)
        if self.list_error is not None:
            raise self.list_error
        return tuple(self.plans.values())

    def read_plan(self, scope: Scope, version: int) -> StoredPlanVersion:
        """Answer one plan version read inside the caller's scope.

        Args:
            scope: Owner and journey the plan belongs to.
            version: Exact version requested.

        Returns:
            The stored plan version with the document filed for it.

        Raises:
            RolewardError: The error a test scripted, or `NOT_FOUND` for an absent version.
        """
        self.calls.append(("read_plan", scope))
        self._require(scope)
        if self.read_error is not None:
            raise self.read_error
        plan = self.plans[PLAN]
        if plan.version != version:
            raise NotFoundFailure()
        document = (
            build_plan_document(plan, objectives=tuple(self.objectives.values()))
            if self.document_filed
            else None
        )
        return StoredPlanVersion(plan=plan, document=document)

    def read_activities(self, scope: Scope, version: int) -> StoredPlanActivities:
        """Answer one plan's activities read inside the caller's scope.

        Args:
            scope: Owner and journey the plan belongs to.
            version: Exact version requested.

        Returns:
            The stored plan version with one entry per scheduled activity in plan order, each
            carrying the rubric the fixture froze for it, or `None` when it froze none.

        Raises:
            RolewardError: The error a test scripted, or `NOT_FOUND` for an absent version.
        """
        self.calls.append(("read_activities", scope))
        self._require(scope)
        if self.activities_error is not None:
            raise self.activities_error
        plan = self.plans[PLAN]
        if plan.version != version:
            raise NotFoundFailure()
        return StoredPlanActivities(
            plan=plan,
            activities=tuple(
                ScheduledPlanActivity(
                    week=week.week,
                    activity=activity,
                    rubric=self.rubrics.get(activity.id),
                )
                for week in plan.weeks
                for activity in week.activities
            ),
        )

    def approve(
        self,
        scope: Scope,
        *,
        version: int,
        acknowledge_uncovered: bool,
        replay_key: str,
    ) -> PlanApproval:
        """Approve one draft version through the real operation.

        Args:
            scope: Owner and journey the plan belongs to.
            version: Exact draft version the learner reviewed.
            acknowledge_uncovered: Whether the learner accepted the plan's omissions.
            replay_key: Caller-supplied replay key.

        Returns:
            The approved version with its receipt.
        """
        self.calls.append(("approve", scope))
        self._require(scope)
        return approve_plan(
            scope,
            PlanApprovalRequest(
                plan_id=PLAN,
                plan_version=version,
                acknowledge_uncovered=acknowledge_uncovered,
            ),
            approvals=self.approvals,
            idempotency_key=replay_key,
            run_id=APPROVAL_RUN,
            started_at=APPROVAL_STARTED,
            finished_at=APPROVAL_FINISHED,
        )

    def run_status(self, scope: Scope, run_id: RunId) -> RunSnapshot:
        """Answer one run status read inside the caller's scope.

        Args:
            scope: Owner and journey the run belongs to.
            run_id: Run to read.

        Returns:
            The stored run snapshot.

        Raises:
            RolewardError: The error a test scripted, or `NOT_FOUND` for an absent run.
        """
        self.calls.append(("run_status", scope))
        self._require(scope)
        if self.status_error is not None:
            raise self.status_error
        snapshot = self.runs.get(run_id)
        if snapshot is None:
            raise NotFoundFailure()
        return snapshot

    def propose_revision(
        self,
        scope: Scope,
        *,
        version: int,
        revised: PlanRevisionProposal,
        reason: str,
        replay_key: str,
    ) -> StoredPlanRevision:
        """Propose one revision through the real operation, over the seeded plan and objectives.

        The route's own contract is what this double is asked to satisfy here, so the revision is
        built the way the mounted surface builds it — the identifier, successor version, `PROPOSED`
        state and frozen pin come from the base version, and only the content comes from the body —
        and then handed to `propose_revision` with the seeded store. That keeps the engine's own
        schedule, diff and replay rules the ones under test rather than a second copy of them.

        Args:
            scope: Owner and journey the plan and the revision belong to.
            version: Exact approved version the learner is revising.
            revised: The proposed content, which may not name a plan, version or pin.
            reason: The learner's stated reason for the revision.
            replay_key: Caller-supplied replay key.

        Returns:
            The proposed version with its receipt, the recorded diff and the pointer the journey
            still works through.

        Raises:
            NotFoundFailure: If the version is not visible in the caller's scope.
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`, with nothing written.
            PermissionFailure: `POLICY_REJECTED` when the base is not approved.
            RolewardError: Any other typed failure the engine raises unchanged.
        """
        self.calls.append(("propose_revision", scope))
        self._require(scope)
        if version != 1:
            # The synthetic journey holds one approved version, so any other is the same not-found
            # a scoped read raises.
            raise NotFoundFailure()
        base = self.plans[PLAN]
        proposal = PlanRevisionRequest(
            replay_key=replay_key,
            plan_id=base.id,
            base_version=version,
            revised=PlanVersion(
                id=base.id,
                version=base.version + 1,
                approval_state=PlanApprovalState.PROPOSED,
                input_versions=base.input_versions,
                objective_ids=revised.objective_ids,
                weeks=revised.weeks,
                week_capacity_minutes=revised.week_capacity_minutes,
                total_cap_minutes=revised.total_cap_minutes,
                uncovered_objectives=revised.uncovered_objectives,
            ),
            reason=reason,
        )
        revision = propose_revision(
            scope,
            proposal,
            revisions=self.revisions,
            essential_objective_ids=tuple(
                identifier
                for identifier, objective in self.objectives.items()
                if objective.essential
            ),
        )
        self.revision = revision.plan
        self.revision_replayed = revision.replayed
        return StoredPlanRevision(revision=revision, active_plan_version=self.active_plan_version)

    def _require(self, scope: Scope) -> None:
        """Require the caller's scope to be this surface's owner and journey.

        Args:
            scope: Authorisation value the transport passed.

        Raises:
            NotFoundFailure: If the owner or journey is another one, which is the identical failure
                an absent identifier raises (D-06).
        """
        if scope.owner_id != LEARNER_OWNER or scope.journey_id != self.journey:
            raise NotFoundFailure()


def _draft() -> PlanDraft:
    """Build the draft a generation answers with.

    Returns:
        The synthetic plan at version 1, its records, its schedule verdict and its receipt.
    """
    plan = _plan()
    objectives = tuple(_objectives().values())
    activities = tuple(activity for week in plan.weeks for activity in week.activities)
    return PlanDraft(
        plan=plan,
        objectives=objectives,
        activities=activities,
        rubrics=(),
        schedule=validate_schedule(plan, essential_objective_ids=(OBJECTIVE,)),
        receipt=CommittedPlanDraft(
            run_id=RUN,
            plan_id=PLAN,
            plan_version=1,
            objective_versions={objective.id: objective.version for objective in objectives},
            activity_versions={activity.id: 1 for activity in activities},
            rubric_versions={},
        ),
        replayed=False,
    )


def _snapshot(run_id: RunId) -> RunSnapshot:
    """Build one stored generation run for the status read.

    Args:
        run_id: Run identifier the snapshot reports.

    Returns:
        A complete run with two checkpoints, one of which carries a payload the status document must
        never return.
    """
    return RunSnapshot(
        run_id=run_id,
        operation=PLAN_GENERATION_OPERATION,
        status=OperationStatus.COMPLETE,
        attempt_count=1,
        lease_holder=SENTINEL,
        lease_expires_at=None,
        result_hash="0" * 64,
        error_code=None,
        started_at=SEEDED_AT,
        finished_at=SEEDED_AT + timedelta(seconds=2),
        checkpoints=(
            RunCheckpoint(
                stage="inputs_pinned",
                sequence=1,
                payload={"input_versions": SENTINEL},
                created_at=SEEDED_AT,
            ),
            RunCheckpoint(
                stage="plan_scheduled",
                sequence=2,
                payload={"document": SENTINEL},
                created_at=SEEDED_AT + timedelta(seconds=1),
            ),
        ),
    )


@dataclass(frozen=True, slots=True)
class _Counts:
    """Row counts of the three tables a refused request must leave untouched."""

    records: int
    keys: int
    runs: int


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine, its surface and the principals the tests act as.

    Attributes:
        client: Client whose requests the in-process application answers.
        engine: This test's migrated database engine.
        app: The application the client drives.
        surface: The plan surface the application is bound to.
        learner: The principal that owns the fixture journey.
        stranger: A second principal owning the other journey.
    """

    client: httpx.Client
    engine: Engine
    app: FastAPI
    surface: _Surface
    learner: _Account
    stranger: _Account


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


def _build_app(engine: Engine, settings: Settings, surface: PlanSurface) -> FastAPI:
    """Build the minimal application these tests drive.

    The application carries exactly what the router depends on — the engine, the sign-in throttle
    the session dependency requires, a request-ID/logging/telemetry stack, the failure-envelope
    handlers and one bound plan surface — and the plan router alone. The real factory is
    deliberately not used: it does not mount the router, which is the property this suite also
    proves.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle is derived from.
        surface: The plan surface the application serves.

    Returns:
        The configured application.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, PLAN_SURFACE_ATTRIBUTE, surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(plans.router)
    return application


def _seed_principal(
    engine: Engine, *, owner_id: str, email: str, session_id: str, token: str, csrf: str
) -> None:
    """Seed one owner, its credential and its live session, and no journey.

    Args:
        engine: This test's engine.
        owner_id: Principal identifier to insert.
        email: Address the account is seeded with; never used to sign in.
        session_id: Session row identifier.
        token: Cookie token whose hash the session row stores.
        csrf: Token the session's unsafe requests must echo.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(sa.insert(OWNERS).values(owner_id=owner_id, created_at=issued_at))
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=owner_id,
                email=email,
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=session_id,
                owner_id=owner_id,
                token_hash=hash_session_token(token),
                csrf_token=csrf,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )


def _seed_account(engine: Engine, account: _Account) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
        account: Principal to insert, with the journey it owns.
    """
    _seed_principal(
        engine,
        owner_id=account.owner_id,
        email=account.email,
        session_id=account.session_id,
        token=account.token,
        csrf=account.csrf,
    )
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic plan journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. The context manager is what releases the engine's file handle, so on Windows
        the temporary directory can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    surface = _Surface()
    application = _build_app(engine, settings, surface)
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                surface=surface,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@dataclass(frozen=True, slots=True)
class _Mounted:
    """One real application served over this test's migrated file, and the engine it writes.

    Attributes:
        client: Client whose requests the real factory answers.
        engine: The application's own engine, used only to read what the routes wrote.
    """

    client: httpx.Client
    engine: Engine


@contextmanager
def _serve_the_factory(database_path: Path) -> Generator[_Mounted]:
    """Serve the real factory, with its real plan surface, over `database_path`.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The mounted application. The context manager runs the lifespan, which records the reviewed
        catalogue and disposes the engine, so Windows releases the file when the block exits.
    """
    application = create_app(_settings(database_path))
    engine = cast("Engine", application.state.engine)
    with TestClient(application, base_url=BASE_URL) as client:
        yield _Mounted(client=cast("httpx.Client", client), engine=engine)


def _create_journey(mounted: _Mounted, principal: _Principal, *, key: str) -> tuple[str, int]:
    """Create one journey through the mounted route and return what it committed.

    Args:
        mounted: The served application.
        principal: Signed-in owner the journey is created for.
        key: `Idempotency-Key` value for the create.

    Returns:
        The minted `journey:<uuid7>` identifier and the version the create committed.

    Raises:
        AssertionError: If the route refused the create.
    """
    response = mounted.client.post(
        "/api/v1/journeys",
        content=json.dumps(dict(ROUTE_JOURNEY_FORM)),
        headers=principal.write_headers(key),
    )
    assert response.status_code == 201, response.text
    document = response.json()["result"]
    return cast("str", document["journey_id"]), cast("int", document["version"])


def _seed_reviewed_analysis(engine: Engine, scope: Scope) -> None:
    """File the one accepted gap analysis a generation refuses to proceed without.

    Args:
        engine: This test's engine.
        scope: Owner and journey the analysis is stored in.

    Notes:
        The analysis is the synthetic reviewed input only; every journey this test plans is minted
        by the mounted create route, and the file names no claim, so its basis and classification
        agree as an `unknown` finding (IDD §5.2).
    """
    SqliteRecordStore(engine).put(
        scope,
        ROUTE_GAP,
        GapAnalysis(
            id=ROUTE_GAP,
            requirement=RequirementVersionRef(id=ROUTE_REQUIREMENT, version=1),
            skill_id=ROUTE_SKILL,
            classification=GapClassification.UNKNOWN,
            basis=GapBasis.UNKNOWN,
            rationale=(
                "No validated claim, transfer hypothesis or accepted evidence mentions "
                f"{ROUTE_SKILL}."
            ),
            mapping=GapMappingRef(
                relation_type=RelationType.MAPS_TO_SKILL,
                from_id=ROUTE_REQUIREMENT,
                to_id=ROUTE_SKILL,
            ),
            review_status=KnowledgeStatus.ACCEPTED,
        ),
        created_at=SEEDED_AT,
        expected_version=None,
    )


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the plan routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _collection_path(journey: str) -> str:
    """Build the collection path of one journey.

    Args:
        journey: Journey whose plans are listed.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/plans"


def _version_path(journey: str, version: int) -> str:
    """Build the path of one plan version.

    Args:
        journey: Journey the plan belongs to.
        version: Record version to read.

    Returns:
        The request path.
    """
    return f"{_collection_path(journey)}/{version}"


def _approve_path(journey: str, version: int) -> str:
    """Build the path of one plan version's approval.

    Args:
        journey: Journey the plan belongs to.
        version: Draft version to activate.

    Returns:
        The request path.
    """
    return f"{_version_path(journey, version)}/approve"


def _activities_path(journey: str, version: int) -> str:
    """Build the path of one plan version's activities read.

    Args:
        journey: Journey the plan belongs to.
        version: Exact version whose activities are read.

    Returns:
        The request path.
    """
    return f"{_version_path(journey, version)}/activities"


def _status_path(journey: str, run_id: str) -> str:
    """Build the path of one plan run's status read.

    Args:
        journey: Journey the run belongs to.
        run_id: Run to read.

    Returns:
        The request path.
    """
    return f"{_collection_path(journey)}/runs/{run_id}/status"


def _generation_body(expected_version: int = 1) -> dict[str, object]:
    """Build one generation request body.

    Args:
        expected_version: Journey version the caller states it planned from.

    Returns:
        The request body as it is serialised onto the wire.
    """
    return {"expected_journey_version": expected_version}


def _approval_body(expected_version: int = 1, *, acknowledge: bool = False) -> dict[str, object]:
    """Build one approval request body.

    Args:
        expected_version: Draft version the learner reviewed.
        acknowledge: Whether the learner accepted the plan's uncovered essential objectives.

    Returns:
        The request body as it is serialised onto the wire.
    """
    return {
        "expected_version": expected_version,
        "acknowledge_uncovered": acknowledge,
    }


def _start(
    harness: _Harness,
    *,
    journey: str,
    body: Mapping[str, object] | None = None,
    raw: bytes | None = None,
    account: _Account = LEARNER,
    key: str = GENERATE_KEY,
    csrf: bool = True,
    session: bool = True,
) -> httpx.Response:
    """Submit one generation start.

    Args:
        harness: The served application.
        journey: Journey the path names.
        body: JSON body to send; the default one states the seeded journey version.
        raw: Raw bytes to send instead of `body`, for the malformed-body proofs.
        account: Principal that presents the request.
        key: `Idempotency-Key` value.
        csrf: Whether to present the session's CSRF header.
        session: Whether to present the session cookie at all.

    Returns:
        The response.
    """
    payload = _generation_body() if body is None else body
    headers = account.write_headers(key, csrf=csrf)
    if not session:
        headers.pop("Cookie")
        headers.pop(CSRF_HEADER_NAME, None)
    content = json.dumps(payload).encode("utf-8") if raw is None else raw
    return harness.client.post(_collection_path(journey), content=content, headers=headers)


def _approve(
    harness: _Harness,
    *,
    journey: str,
    version: int = 1,
    body: Mapping[str, object] | None = None,
    raw: bytes | None = None,
    account: _Account = LEARNER,
    key: str = APPROVE_KEY,
    csrf: bool = True,
    session: bool = True,
) -> httpx.Response:
    """Submit one approval.

    Args:
        harness: The served application.
        journey: Journey the path names.
        version: Draft version the path names.
        body: JSON body to send; the default one names the same version.
        raw: Raw bytes to send instead of `body`, for the malformed-body proofs.
        account: Principal that presents the request.
        key: `Idempotency-Key` value.
        csrf: Whether to present the session's CSRF header.
        session: Whether to present the session cookie at all.

    Returns:
        The response.
    """
    decision = _approval_body(version) if body is None else body
    headers = account.write_headers(key, csrf=csrf)
    if not session:
        headers.pop("Cookie")
        headers.pop(CSRF_HEADER_NAME, None)
    content = json.dumps(decision).encode("utf-8") if raw is None else raw
    return harness.client.post(_approve_path(journey, version), content=content, headers=headers)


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
    """Count the tables a refused generation must leave untouched.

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


# --- Unmounted but complete ----------------------------------------------------------------


def test_the_router_serves_every_plan_path_on_a_minimal_application(harness: _Harness) -> None:
    """All six paths answer 2xx: generation, list, one version, its activities, approval, status."""
    started = _start(harness, journey=LEARNER_JOURNEY)
    collection = harness.client.get(
        _collection_path(LEARNER_JOURNEY), headers=harness.learner.headers()
    )
    version = harness.client.get(
        _version_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers()
    )
    activities = harness.client.get(
        _activities_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers()
    )
    approved = _approve(harness, journey=LEARNER_JOURNEY)
    run = harness.client.get(
        _status_path(LEARNER_JOURNEY, str(RUN)), headers=harness.learner.headers()
    )

    assert started.status_code == 201, started.text
    assert collection.status_code == 200, collection.text
    assert version.status_code == 200, version.text
    assert activities.status_code == 200, activities.text
    assert approved.status_code == 200, approved.text
    assert run.status_code == 200, run.text
    assert started.json()["operation"] == PLAN_GENERATION_OPERATION
    assert approved.json()["operation"] == APPROVE_PLAN_OPERATION


def test_the_real_factory_mounts_every_plan_route_exactly_once(tmp_path: Path) -> None:
    """The mounted application publishes each plan route once, and no other plan path."""
    settings = _settings(tmp_path / "mounted.sqlite3")
    mounted = create_app(settings)
    document = json.loads(json.dumps(mounted.openapi()))
    expected = {route.path for route in plans.router.routes if isinstance(route, APIRoute)}
    published = {path for path in document["paths"] if "/plans" in path}

    assert published == expected
    # The committed document is the fresh export of this mounted surface.
    assert cli.openapi_drift() == ()


def test_every_plan_route_publishes_its_own_response_model() -> None:
    """Each route names a response model here, which is what makes regeneration mechanical."""
    routes = [route for route in plans.router.routes if isinstance(route, APIRoute)]

    assert len(routes) == 7
    for route in routes:
        assert route.response_model is not None, route.path
        assert route.response_model.__module__ == "roleward.api.routes.plans", route.path


def test_the_committed_document_carries_every_plan_path() -> None:
    """The committed OpenAPI document describes every plan route the router declares."""
    document = json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8"))

    expected = {route.path for route in plans.router.routes if isinstance(route, APIRoute)}
    assert {path for path in document["paths"] if "/plans" in path} == expected


# --- Scope and CSRF before body ------------------------------------------------------------


def test_a_foreign_journey_is_refused_before_the_body_is_read(harness: _Harness) -> None:
    """A body that is not even JSON is answered with the identical 404 a missing journey gets."""
    foreign = _start(harness, journey=STRANGER_JOURNEY, raw=MALFORMED_BODY)
    unknown = _start(harness, journey=UNKNOWN_JOURNEY, raw=MALFORMED_BODY)

    for response in (foreign, unknown):
        assert response.status_code == 404
        assert _failure_code(response) == ErrorCode.NOT_FOUND.value
    assert foreign.content == unknown.content
    assert _headers_without_request_id(foreign) == _headers_without_request_id(unknown)
    # The body was never parsed and the surface was never called for either request.
    assert harness.surface.calls == []


def test_a_request_without_a_session_is_refused_before_the_body_is_read(harness: _Harness) -> None:
    """No cookie is `UNAUTHENTICATED` with the challenge header, and no surface call."""
    refused = _start(harness, journey=LEARNER_JOURNEY, raw=MALFORMED_BODY, session=False)

    assert refused.status_code == 401
    assert _failure_code(refused) == ErrorCode.UNAUTHENTICATED.value
    assert refused.headers[WWW_AUTHENTICATE_HEADER] == "Session"
    assert harness.surface.calls == []


def test_an_unsafe_request_without_the_csrf_token_is_refused_before_the_body(
    harness: _Harness,
) -> None:
    """A missing `X-CSRF-Token` is `ACCESS_DENIED` for the caller's own journey."""
    before = _counts(harness.engine)

    refused = _start(harness, journey=LEARNER_JOURNEY, raw=MALFORMED_BODY, csrf=False)

    assert refused.status_code == 403
    assert _failure_code(refused) == ErrorCode.ACCESS_DENIED.value
    assert harness.surface.calls == []
    assert _counts(harness.engine) == before


def test_the_same_malformed_body_on_the_own_journey_is_a_document_refusal(
    harness: _Harness,
) -> None:
    """The positive control: scope passed, so the body gate now answers `INVALID_DOCUMENT`."""
    refused = _start(harness, journey=LEARNER_JOURNEY, raw=MALFORMED_BODY)

    assert refused.status_code == 422
    assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value
    # A body that is not JSON names no field, and the rejected value is never echoed.
    assert refused.json()["result"]["details"] == {}
    assert MALFORMED_BODY not in refused.content
    assert harness.surface.calls == []


def test_a_foreign_journey_is_refused_for_an_approval_before_the_body_is_read(
    harness: _Harness,
) -> None:
    """Approval follows the same order: ownership first, then media type, cap and body."""
    foreign = _approve(harness, journey=STRANGER_JOURNEY, raw=MALFORMED_BODY)
    unknown = _approve(harness, journey=UNKNOWN_JOURNEY, raw=MALFORMED_BODY)

    for response in (foreign, unknown):
        assert response.status_code == 404
    assert foreign.content == unknown.content
    assert harness.surface.calls == []


def test_a_request_that_declares_another_media_type_is_refused_without_reading_it(
    harness: _Harness,
) -> None:
    """`UNSUPPORTED_MEDIA_TYPE` is answered before a byte of the body is read."""
    refused = harness.client.post(
        _collection_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={
            "Content-Type": "text/plain",
            "Idempotency-Key": GENERATE_KEY,
            **harness.learner.headers(),
        },
    )

    assert refused.status_code == 415
    assert _failure_code(refused) == ErrorCode.UNSUPPORTED_MEDIA_TYPE.value
    assert _details(refused) == {"field": "content_type"}
    assert harness.surface.calls == []


def test_a_generation_body_over_the_cap_is_refused_with_the_limit(
    harness: _Harness,
) -> None:
    """`PAYLOAD_TOO_LARGE` names the ceiling and nothing is generated."""
    oversized = b'{"expected_journey_version": 1, "padding": "' + b"x" * plans.MAX_PLAN_BODY_BYTES

    refused = _start(harness, journey=LEARNER_JOURNEY, raw=oversized)

    assert refused.status_code == 413
    assert _failure_code(refused) == ErrorCode.PAYLOAD_TOO_LARGE.value
    assert _details(refused) == {"field": "body", "limit": plans.MAX_PLAN_BODY_BYTES}
    assert harness.surface.calls == []


def test_a_generation_body_that_names_a_forbidden_member_is_refused(
    harness: _Harness,
) -> None:
    """An unknown member is `INVALID_DOCUMENT` with the field name and no echoed value."""
    body = {"expected_journey_version": 1, FORBIDDEN_MEMBER: LEARNER_OWNER}
    refused = _start(harness, journey=LEARNER_JOURNEY, body=body)

    assert refused.status_code == 422
    assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value
    assert _details(refused) == {"field": FORBIDDEN_MEMBER}
    assert LEARNER_OWNER not in refused.text
    assert harness.surface.calls == []


# --- Expected versions ---------------------------------------------------------------------


def test_a_stale_expected_journey_version_is_refused_with_both_versions_and_no_write(
    harness: _Harness,
) -> None:
    """The stated journey version is compared before dispatch, so nothing is pinned or written."""
    before = _counts(harness.engine)

    refused = _start(harness, journey=LEARNER_JOURNEY, body=_generation_body(2))

    assert refused.status_code == 409
    assert _failure_code(refused) == ErrorCode.STALE_VERSION.value
    assert _details(refused) == {
        "record_id": LEARNER_JOURNEY,
        "expected_version": 2,
        "actual_version": 1,
    }
    assert refused.json()["result"]["retryable"] is True
    # No run was pinned, no model was called and no row was written.
    assert harness.surface.calls == []
    assert _counts(harness.engine) == before


def test_a_current_expected_journey_version_starts_one_generation(harness: _Harness) -> None:
    """The same request with the stored version reaches the surface once, with the bound scope."""
    started = _start(harness, journey=LEARNER_JOURNEY)

    assert started.status_code == 201, started.text
    receipt = started.json()["result"]
    assert receipt["run_id"] == RUN
    assert receipt["plan_id"] == PLAN
    assert receipt["plan_version"] == 1
    assert receipt["week_count"] == 2
    assert receipt["activity_count"] == 2
    assert receipt["scheduled_minutes"] == 150
    assert receipt["replayed"] is False
    assert harness.surface.calls == [
        ("start_generation", Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY))
    ]


def test_a_plan_version_that_moved_on_is_a_stale_approval_with_both_versions_and_no_write(
    harness: _Harness,
) -> None:
    """The real approval commits through the engine, whose own check names both versions."""
    store = _Approvals(current_version=2)
    harness.surface.approvals = store

    refused = _approve(harness, journey=LEARNER_JOURNEY, version=1)

    assert refused.status_code == 409
    assert _failure_code(refused) == ErrorCode.STALE_VERSION.value
    assert _details(refused) == {
        "record_id": PLAN,
        "expected_version": 1,
        "actual_version": 2,
    }
    # One commit was attempted and it published no write.
    assert store.commits == 1
    assert store.writes == []


def test_an_approval_of_the_reviewed_draft_activates_it(harness: _Harness) -> None:
    """A current draft is approved at its successor version with the recorded acknowledgement."""
    approved = _approve(harness, journey=LEARNER_JOURNEY, version=1)

    assert approved.status_code == 200, approved.text
    receipt = approved.json()["result"]
    assert receipt["plan_id"] == PLAN
    assert receipt["previous_version"] == 1
    assert receipt["plan_version"] == 2
    assert receipt["acknowledge_uncovered"] is False
    assert receipt["replayed"] is False


def test_an_approval_whose_path_and_body_disagree_is_refused_before_any_read(
    harness: _Harness,
) -> None:
    """The version is stated twice on the wire, and the disagreement writes nothing."""
    refused = _approve(
        harness,
        journey=LEARNER_JOURNEY,
        version=1,
        body=_approval_body(2),
    )

    assert refused.status_code == 422
    assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value
    assert _details(refused) == {"field": "expected_version"}
    assert harness.surface.calls == []


def test_a_path_version_that_is_not_positive_is_refused(harness: _Harness) -> None:
    """A version outside the grammar is `INVALID_DOCUMENT` and reaches no surface."""
    read = harness.client.get(_version_path(LEARNER_JOURNEY, 0), headers=harness.learner.headers())
    approve = _approve(harness, journey=LEARNER_JOURNEY, version=0, body=_approval_body(0))

    for response in (read, approve):
        assert response.status_code == 422
        assert _failure_code(response) == ErrorCode.INVALID_DOCUMENT.value
    assert harness.surface.calls == []


# --- Typed errors --------------------------------------------------------------------------


@pytest.mark.parametrize(("code", "status_code"), MAPPED_CODES)
def test_a_generation_failure_uses_the_central_mapping(
    harness: _Harness, code: ErrorCode, status_code: int
) -> None:
    """Each engine code reaches the start route with the one table's status and envelope."""
    harness.surface.generation_error = _error(code)

    refused = _start(harness, journey=LEARNER_JOURNEY)

    _assert_mapped_failure(refused, code, status_code)


@pytest.mark.parametrize(("code", "status_code"), MAPPED_CODES)
def test_an_approval_failure_uses_the_central_mapping(
    harness: _Harness, code: ErrorCode, status_code: int
) -> None:
    """The same table renders an approval refusal, with no route-local body."""
    harness.surface.approvals = _Unavailable(code)

    refused = _approve(harness, journey=LEARNER_JOURNEY)

    _assert_mapped_failure(refused, code, status_code)


@pytest.mark.parametrize(("code", "status_code"), MAPPED_CODES)
def test_every_read_route_renders_the_same_mapping(
    harness: _Harness, code: ErrorCode, status_code: int
) -> None:
    """The three read routes answer an engine failure through the same renderer."""
    harness.surface.list_error = _error(code)
    harness.surface.read_error = _error(code)
    harness.surface.status_error = _error(code)

    responses = [
        harness.client.get(_collection_path(LEARNER_JOURNEY), headers=harness.learner.headers()),
        harness.client.get(_version_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers()),
        harness.client.get(
            _status_path(LEARNER_JOURNEY, str(RUN)), headers=harness.learner.headers()
        ),
    ]

    for response in responses:
        _assert_mapped_failure(response, code, status_code)


def _error(code: ErrorCode) -> RolewardError:
    """Build one typed failure of a code, with the details that code needs on the wire.

    Args:
        code: Closed code to raise.

    Returns:
        The failure, carrying a wait for `BUDGET_EXCEEDED` and nothing else.
    """
    details = {"retry_after_seconds": 30} if code is ErrorCode.BUDGET_EXCEEDED else None
    return RolewardError(code, "synthetic safe failure text", details=details)


def _assert_mapped_failure(response: httpx.Response, code: ErrorCode, status_code: int) -> None:
    """Assert one response is the shared envelope for a code, with the table's status.

    Args:
        response: Response to inspect.
        code: Code the raising site used.
        status_code: Status the central mapping assigns that code.
    """
    assert response.status_code == status_code, response.text
    assert status_code == CODE_TO_STATUS[code].status_code
    body = response.json()
    assert set(body) == {"status", "result", "schema_version"}
    assert body["status"] == OperationStatus.FAILED.value
    assert set(body["result"]) == {"code", "message", "details", "retryable", "schema_version"}
    assert body["result"]["code"] == code.value
    assert body["result"]["retryable"] is CODE_TO_STATUS[code].retryable
    if code is ErrorCode.BUDGET_EXCEEDED:
        assert response.headers["Retry-After"] == "30"


class _Unavailable(PlanApprovalStore):
    """A store whose every method raises one scripted typed failure.

    It exists so the approval route's rendering is proven for a code the real operation would only
    raise from inside its storage adapter. The failure is raised from the operation's first read, so
    no write is attempted and the route sees the same typed error the SQLite port raises.
    """

    def __init__(self, code: ErrorCode) -> None:
        """Bind the store to the code it raises.

        Args:
            code: Closed code every method raises.
        """
        self._error = _error(code)

    def stored_approval(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanApproval | None:
        """Raise the scripted failure instead of reading a receipt.

        Args:
            scope: Unused.
            operation: Unused.
            replay_key: Unused.

        Raises:
            RolewardError: The bound failure.
        """
        del scope, operation, replay_key
        raise self._error

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: int) -> PlanVersion:
        """Raise the scripted failure instead of reading a plan.

        Args:
            scope: Unused.
            plan_id: Unused.
            version: Unused.

        Raises:
            RolewardError: The bound failure.
        """
        del scope, plan_id, version
        raise self._error

    def stored_objectives(
        self, scope: Scope, objective_ids: Sequence[ObjectiveId]
    ) -> Mapping[ObjectiveId, LearningObjective]:
        """Raise the scripted failure instead of reading objectives.

        Args:
            scope: Unused.
            objective_ids: Unused.

        Raises:
            RolewardError: The bound failure.
        """
        del scope, objective_ids
        raise self._error

    def commit_approval(self, scope: Scope, request: PlanApprovalCommit) -> CommittedPlanApproval:
        """Raise the scripted failure instead of committing an activation.

        Args:
            scope: Unused.
            request: Unused.

        Raises:
            RolewardError: The bound failure.
        """
        del scope, request
        raise self._error


# --- Operation status ----------------------------------------------------------------------


def test_the_status_read_reports_the_run_without_its_payload_or_lease(harness: _Harness) -> None:
    """The status document is the allowlisted field set and nothing the run stores privately."""
    read = harness.client.get(
        _status_path(LEARNER_JOURNEY, str(RUN)), headers=harness.learner.headers()
    )

    assert read.status_code == 200, read.text
    result = read.json()["result"]
    assert set(result) == STATUS_FIELDS
    assert result["run_id"] == RUN
    assert result["operation"] == PLAN_GENERATION_OPERATION
    assert result["status"] == OperationStatus.COMPLETE.value
    assert result["stage"] == "plan_scheduled"
    assert result["checkpoints"] == 2
    assert result["attempt_count"] == 1
    assert result["resumable"] is False
    assert result["result_available"] is True
    assert SENTINEL not in read.text


def test_the_status_document_has_no_member_outside_its_allowlist() -> None:
    """The model itself holds exactly the allowlisted fields, so no route can widen it."""
    assert set(PlanRunStatusDocument.model_fields) | {"schema_version"} == STATUS_FIELDS


def test_another_actors_run_is_indistinguishable_from_an_unknown_one(harness: _Harness) -> None:
    """A run of another journey and an unknown run are one `NOT_FOUND`, byte for byte."""
    unknown = harness.client.get(
        _status_path(LEARNER_JOURNEY, str(UNKNOWN_RUN)), headers=harness.learner.headers()
    )
    foreign = harness.client.get(
        _status_path(LEARNER_JOURNEY, str(STRANGER_RUN)), headers=harness.learner.headers()
    )

    for response in (unknown, foreign):
        assert response.status_code == 404
        assert _failure_code(response) == ErrorCode.NOT_FOUND.value
        assert SENTINEL not in response.text
    assert unknown.content == foreign.content
    assert _headers_without_request_id(unknown) == _headers_without_request_id(foreign)


# --- Reads answer the stored version ------------------------------------------------------


def test_the_version_read_returns_the_stored_document_and_its_hash(harness: _Harness) -> None:
    """A version read carries the summary and the document filed for that exact version."""
    read = harness.client.get(_version_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers())

    assert read.status_code == 200, read.text
    result = read.json()["result"]
    assert result["plan"]["plan_id"] == PLAN
    assert result["plan"]["version"] == 1
    assert result["plan"]["approval_state"] == PlanApprovalState.PROPOSED.value
    assert result["plan"]["scheduled_minutes"] == 150
    assert result["document"]["plan_version"] == 1
    assert result["document"]["content_hash"] == content_hash_of(result["document"]["markdown"])
    assert result["document"]["markdown"].startswith("# Preparation plan")
    assert len(result["document"]["sections"]) == 8


def test_an_absent_version_is_not_found_and_the_collection_still_answers(
    harness: _Harness,
) -> None:
    """A version the journey does not hold is `NOT_FOUND`; the list still reports the draft."""
    absent = harness.client.get(
        _version_path(LEARNER_JOURNEY, 7), headers=harness.learner.headers()
    )
    listed = harness.client.get(
        _collection_path(LEARNER_JOURNEY), headers=harness.learner.headers()
    )

    assert absent.status_code == 404
    assert _failure_code(absent) == ErrorCode.NOT_FOUND.value
    assert listed.status_code == 200
    summaries = listed.json()["result"]["plans"]
    assert [summary["version"] for summary in summaries] == [1]
    assert summaries[0]["plan_id"] == PLAN


def test_neither_body_model_accepts_a_scope_member() -> None:
    """A body cannot name an owner, a journey, a plan or a replay key in either request."""
    for model in (PlanApprovalDecision, PlanGenerationRequest):
        members = set(model.model_fields)
        assert members.isdisjoint({"owner_id", "journey_id", "plan_id", "run_id", "replay_key"})
    assert set(PlanGenerationRequest.model_fields) == {"expected_journey_version", "schema_version"}
    assert set(PlanApprovalDecision.model_fields) == {
        "acknowledge_uncovered",
        "expected_version",
        "schema_version",
    }


def test_a_response_carrying_a_plan_is_never_cached(harness: _Harness) -> None:
    """Every success is `no-store`, because a plan is private preparation state."""
    responses = [
        _start(harness, journey=LEARNER_JOURNEY),
        harness.client.get(_collection_path(LEARNER_JOURNEY), headers=harness.learner.headers()),
        harness.client.get(_version_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers()),
        harness.client.get(_activities_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers()),
        _approve(harness, journey=LEARNER_JOURNEY),
        harness.client.get(
            _status_path(LEARNER_JOURNEY, str(RUN)), headers=harness.learner.headers()
        ),
    ]

    for response in responses:
        assert response.status_code < 300, response.text
        assert response.headers["Cache-Control"] == "no-store"


def test_a_document_is_absent_rather_than_invented_when_no_document_is_filed(
    harness: _Harness,
) -> None:
    """A version with no filed document reports `null` instead of being re-rendered for the read."""
    harness.surface.document_filed = False

    read = harness.client.get(_version_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers())

    assert read.status_code == 200, read.text
    assert read.json()["result"]["document"] is None
    assert read.json()["result"]["plan"]["version"] == 1


# --- F-WEB-09a: a plan's activities are published -----------------------------------------


def test_the_activities_read_publishes_every_activity_in_plan_order(harness: _Harness) -> None:
    """Every scheduled activity appears once, in plan order, with its week and stored fields."""
    read = harness.client.get(
        _activities_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers()
    )

    assert read.status_code == 200, read.text
    result = read.json()["result"]
    assert set(result) == ACTIVITIES_FIELDS
    assert result["plan_id"] == PLAN
    assert result["plan_version"] == 1
    stored = [(week.week, activity) for week in _plan().weeks for activity in week.activities]
    entries = result["activities"]
    assert [entry["activity_id"] for entry in entries] == [
        activity.id for _week, activity in stored
    ]
    assert [entry["week"] for entry in entries] == [week for week, _activity in stored]
    # The stored fields travel unchanged: the activity the plan holds is the activity published.
    for entry, (week, activity) in zip(entries, stored, strict=True):
        assert set(entry) == ACTIVITY_ENTRY_FIELDS
        assert entry["week"] == week
        assert entry["title"] == activity.title
        assert entry["activity_type"] == activity.activity_type
        assert entry["objective_ids"] == list(activity.objective_ids)
        assert entry["minutes"] == activity.minutes
        assert entry["deliverable"] == activity.deliverable
        assert entry["rationale"] == activity.rationale
        assert entry["depends_on"] == list(activity.depends_on)
    # The transport asked the mounted surface, in the caller's scope, and nothing else.
    assert [name for name, _scope in harness.surface.calls] == ["read_activities"]
    assert harness.surface.calls[0][1] is not None
    assert harness.surface.calls[0][1].journey_id == LEARNER_JOURNEY


def test_only_the_activity_with_a_frozen_rubric_publishes_one(harness: _Harness) -> None:
    """The assessed activity carries the frozen rubric; the unassessed one carries null."""
    read = harness.client.get(
        _activities_path(LEARNER_JOURNEY, 1), headers=harness.learner.headers()
    )

    assert read.status_code == 200, read.text
    assessed, unassessed = read.json()["result"]["activities"]
    assert assessed["rubric_id"] == RUBRIC
    assert assessed["rubric_version"] == "1"
    # No rubric is invented for an activity the plan froze none for, and none of the rubric's
    # judging text is published beside its reference.
    assert unassessed["rubric_id"] is None
    assert unassessed["rubric_version"] is None
    assert CRITERION_SENTINEL not in read.text


def test_the_activities_document_has_no_member_outside_its_allowlist() -> None:
    """The models themselves hold exactly the allowlisted fields, so no route can widen them."""
    assert set(PlanActivitiesDocument.model_fields) | {"schema_version"} == ACTIVITIES_FIELDS
    assert set(PlanActivityEntry.model_fields) | {"schema_version"} == ACTIVITY_ENTRY_FIELDS


def test_a_foreign_and_an_unknown_plan_version_refuse_an_activities_read_identically(
    harness: _Harness,
) -> None:
    """Another journey's version and a version that never existed are one 404, unwritten."""
    before = _counts(harness.engine)

    foreign = harness.client.get(
        _activities_path(LEARNER_JOURNEY, 1), headers=harness.stranger.headers()
    )
    unknown = harness.client.get(
        _activities_path(LEARNER_JOURNEY, UNKNOWN_PLAN_VERSION),
        headers=harness.learner.headers(),
    )

    for response in (foreign, unknown):
        assert response.status_code == 404, response.text
        assert _failure_code(response) == ErrorCode.NOT_FOUND.value
        assert SENTINEL not in response.text
    assert foreign.content == unknown.content
    assert _headers_without_request_id(foreign) == _headers_without_request_id(unknown)
    assert _counts(harness.engine) == before
    # The foreign journey was refused before the surface was asked; the unknown version was one
    # scoped read that found nothing, and neither wrote a row.
    assert [name for name, _scope in harness.surface.calls] == ["read_activities"]


# --- F-GOLDEN-01: a journey the route created can be planned -------------------------------


def _seed_field_principal(engine: Engine, principal: _Principal) -> None:
    """Seed the owner, credential and session of one route-driven principal.

    Args:
        engine: This test's engine.
        principal: Principal whose five seeded fields are inserted.
    """
    _seed_principal(
        engine,
        owner_id=principal.owner_id,
        email=principal.email,
        session_id=principal.session_id,
        token=principal.token,
        csrf=principal.csrf,
    )


def test_a_journey_created_through_the_route_generates_a_draft_plan(
    migrated_db_path: Path,
) -> None:
    """F-GOLDEN-01: the create route's journey is planned from and commits a readable draft."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, journey_version = _create_journey(
            mounted, ROUTE_LEARNER, key=ROUTE_LEARNER_JOURNEY_KEY
        )
        scope = Scope(owner_id=ROUTE_LEARNER.owner_id, journey_id=journey_id)
        _seed_reviewed_analysis(mounted.engine, scope)

        generated = mounted.client.post(
            _collection_path(journey_id),
            content=json.dumps(_generation_body(journey_version)),
            headers=ROUTE_LEARNER.write_headers(ROUTE_PLAN_KEY),
        )

        assert generated.status_code == 201, generated.text
        receipt = generated.json()["result"]
        plan_id = cast("PlanId", receipt["plan_id"])
        plan_version = cast("int", receipt["plan_version"])
        # A draft is committed, not an activation, and the run that made it is named.
        stored = SqliteRecordStore(mounted.engine).read(scope, plan_id, version=plan_version)
        assert isinstance(stored.payload, PlanVersion)
        assert stored.payload.approval_state is PlanApprovalState.PROPOSED
        assert receipt["replayed"] is False
        assert cast("str", receipt["run_id"]).startswith("run:")
        # The eight-section document is filed for the version the receipt names.
        version_read = mounted.client.get(
            _version_path(journey_id, plan_version), headers=ROUTE_LEARNER.headers()
        )
        assert version_read.status_code == 200, version_read.text
        document = cast("Mapping[str, object]", version_read.json()["result"]["document"])
        assert len(cast("str", document["content_hash"])) == 64


def test_a_foreign_or_unknown_journey_is_the_same_not_found_for_a_generation(
    migrated_db_path: Path,
) -> None:
    """Another owner's route-created journey and an unknown identifier are one 404, exactly."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        _seed_field_principal(mounted.engine, ROUTE_STRANGER)
        _, learner_version = _create_journey(mounted, ROUTE_LEARNER, key=ROUTE_LEARNER_JOURNEY_KEY)
        stranger_journey, stranger_version = _create_journey(
            mounted, ROUTE_STRANGER, key=ROUTE_STRANGER_JOURNEY_KEY
        )
        assert stranger_version == learner_version == 1
        before = _counts(mounted.engine)

        foreign = mounted.client.post(
            _collection_path(stranger_journey),
            content=json.dumps(_generation_body(learner_version)),
            headers=ROUTE_LEARNER.write_headers(ROUTE_FOREIGN_PLAN_KEY),
        )
        unknown = mounted.client.post(
            _collection_path(UNKNOWN_JOURNEY),
            content=json.dumps(_generation_body(learner_version)),
            headers=ROUTE_LEARNER.write_headers(ROUTE_UNKNOWN_PLAN_KEY),
        )

        for response in (foreign, unknown):
            assert response.status_code == 404, response.text
            assert _failure_code(response) == ErrorCode.NOT_FOUND.value
        assert foreign.content == unknown.content
        assert _headers_without_request_id(foreign) == _headers_without_request_id(unknown)
        # Both were refused before a run was pinned, a key recorded or a record written.
        assert _counts(mounted.engine) == before


# --- F-GOLDEN-08: an approval must not hide the draft it superseded -------------------------

#: The journey F-GOLDEN-08's proofs plan from: the US-04 shape, eight weeks of ten hours.
PLAN_JOURNEY_START: Final[date] = date(2026, 1, 5)
PLAN_JOURNEY_WEEKS: Final[int] = 8
PLAN_JOURNEY_WEEK_MINUTES: Final[int] = 600

#: The one journey each F-GOLDEN-08 principal owns, so a rerun seeds the same identifiers.
LEARNER_PLAN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000003"
STRANGER_PLAN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000004"


def _seed_plan_journey(engine: Engine, principal: _Principal, journey: str) -> Scope:
    """Seed one journey the plan routes can generate from and approve into.

    The journey is written twice, as the create route writes it: one `Journey` contract record and
    the `journeys` projection row the route reads the stated version from. The contract record is
    owner-scoped, which is the scope the create route commits it in, because both generation's
    frozen pin and the approval's pinned-constraints check resolve it through `contract_scope`
    (F-GOLDEN-01, F-GOLDEN-09). A journey-scoped seed would hide a regression in that read instead
    of exercising it.

    Args:
        engine: This test's engine.
        principal: Owner the journey belongs to.
        journey: `journey:<uuid7>` identifier to seed.

    Returns:
        The owner and journey scope the plan routes run in.
    """
    constraints = JourneyConstraints(
        mode=JourneyMode.CAREER_TRANSITION,
        starts_on=PLAN_JOURNEY_START,
        duration_weeks=PLAN_JOURNEY_WEEKS,
        week_capacity_minutes=(PLAN_JOURNEY_WEEK_MINUTES,) * PLAN_JOURNEY_WEEKS,
    )
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey,
                owner_id=principal.owner_id,
                mode=constraints.mode.value,
                status="active",
                title="Synthetic approval journey",
                target_date=None,
                hours_per_week=PLAN_JOURNEY_WEEK_MINUTES // 60,
                capacity_minutes=[PLAN_JOURNEY_WEEK_MINUTES] * PLAN_JOURNEY_WEEKS,
                updated_at=issued_at,
                version=1,
            )
        )
    SqliteRecordStore(engine).put(
        Scope(owner_id=principal.owner_id, journey_id=None),
        journey,
        Journey(id=journey, constraints=constraints, created_at=SEEDED_AT),
        created_at=SEEDED_AT,
        expected_version=None,
    )
    return Scope(owner_id=principal.owner_id, journey_id=journey)


def _generate_draft(
    mounted: _Mounted,
    principal: _Principal,
    journey: str,
    *,
    journey_version: int,
    key: str,
) -> tuple[PlanId, int]:
    """Generate one draft through the mounted route and return what it committed.

    Args:
        mounted: The served application.
        principal: Signed-in owner the generation runs as.
        journey: Journey the path names.
        journey_version: Journey version the body states the plan is made from.
        key: `Idempotency-Key` value the generation is committed under.

    Returns:
        The minted plan identifier and the draft version the receipt names.

    Raises:
        AssertionError: If the route refused the generation.
    """
    response = mounted.client.post(
        _collection_path(journey),
        content=json.dumps(_generation_body(journey_version)),
        headers=principal.write_headers(key),
    )
    assert response.status_code == 201, response.text
    receipt = response.json()["result"]
    return cast("PlanId", receipt["plan_id"]), cast("int", receipt["plan_version"])


def _read_version(
    mounted: _Mounted, principal: _Principal, journey: str, version: int
) -> httpx.Response:
    """Read one plan version through the mounted route.

    Args:
        mounted: The served application.
        principal: Signed-in owner the read is made as.
        journey: Journey the path names.
        version: Exact version to read.

    Returns:
        The response.
    """
    return mounted.client.get(_version_path(journey, version), headers=principal.headers())


def _approve_version(
    mounted: _Mounted, principal: _Principal, journey: str, version: int, *, key: str
) -> httpx.Response:
    """Approve one draft version through the mounted route.

    Args:
        mounted: The served application.
        principal: Signed-in owner the decision is made by.
        journey: Journey the path names.
        version: Draft version the path names; the body states the same one.
        key: `Idempotency-Key` value the decision is committed under.

    Returns:
        The response. The acknowledgement is always stated, so a plan with no omission is approved
        without the engine having to read the objectives to decide.
    """
    return mounted.client.post(
        _approve_path(journey, version),
        content=json.dumps(_approval_body(version, acknowledge=True)),
        headers=principal.write_headers(key),
    )


def _stored_pointer(engine: Engine, principal: _Principal, journey: str) -> tuple[object, object]:
    """Read the journey's approved-plan pointer from its projection row.

    Args:
        engine: This test's engine.
        principal: Owner the journey belongs to.
        journey: Journey whose pointer is read.

    Returns:
        The `active_plan_id` and `active_plan_version` columns, unchanged and untyped, so a test
        compares the stored pair rather than a decoded one.
    """
    statement = select(JOURNEYS.c.active_plan_id, JOURNEYS.c.active_plan_version).where(
        JOURNEYS.c.journey_id == journey,
        JOURNEYS.c.owner_id == principal.owner_id,
    )
    with read_transaction(engine) as connection:
        row = connection.execute(statement).one()
    return row[0], row[1]


def test_the_superseded_draft_still_reads_the_document_it_served(
    migrated_db_path: Path,
) -> None:
    """After approval, version 1 still answers with the draft document it answered before."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id = LEARNER_PLAN_JOURNEY
        scope = _seed_plan_journey(mounted.engine, ROUTE_LEARNER, journey_id)
        _seed_reviewed_analysis(mounted.engine, scope)
        plan_id, draft_version = _generate_draft(
            mounted,
            ROUTE_LEARNER,
            journey_id,
            journey_version=1,
            key=ROUTE_PLAN_KEY,
        )

        before = _read_version(mounted, ROUTE_LEARNER, journey_id, draft_version)
        assert before.status_code == 200, before.text

        approved = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["result"]["plan_version"] == draft_version + 1

        after = _read_version(mounted, ROUTE_LEARNER, journey_id, draft_version)
        assert after.status_code == 200, after.text
        # The read answers the same bytes it answered before approval: the document, its hash and
        # the draft's own proposed state are unchanged, because a superseded version is history.
        assert after.content == before.content
        result = after.json()["result"]
        assert result["plan"]["plan_id"] == plan_id
        assert result["plan"]["version"] == draft_version
        assert result["plan"]["approval_state"] == PlanApprovalState.PROPOSED.value
        assert result["document"]["plan_version"] == draft_version
        # The approved successor is readable too, and the journey now points at it.
        successor = _read_version(mounted, ROUTE_LEARNER, journey_id, draft_version + 1)
        assert successor.status_code == 200, successor.text
        assert successor.json()["result"]["plan"]["approval_state"] == (
            PlanApprovalState.APPROVED.value
        )
        assert _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id) == (
            plan_id,
            draft_version + 1,
        )


def test_an_approval_replay_returns_the_original_receipt_not_a_not_found(
    migrated_db_path: Path,
) -> None:
    """A retried approval answers the stored receipt, even though it superseded its own draft."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id = LEARNER_PLAN_JOURNEY
        scope = _seed_plan_journey(mounted.engine, ROUTE_LEARNER, journey_id)
        _seed_reviewed_analysis(mounted.engine, scope)
        _, draft_version = _generate_draft(
            mounted,
            ROUTE_LEARNER,
            journey_id,
            journey_version=1,
            key=ROUTE_PLAN_KEY,
        )

        first = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )
        replay = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )

        assert first.status_code == 200, first.text
        assert replay.status_code == 200, replay.text
        assert replay.json()["result"]["replayed"] is True
        assert first.json()["result"]["replayed"] is False
        # The replay is the first attempt's receipt, run and acknowledgement included.
        receipt = {**replay.json()["result"], "replayed": False}
        assert receipt == first.json()["result"]


def test_a_never_existing_version_and_a_foreign_lineage_read_the_same_not_found(
    migrated_db_path: Path,
) -> None:
    """The wider lookup stays inside the scope: absence and another journey are one `NOT_FOUND`."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        _seed_field_principal(mounted.engine, ROUTE_STRANGER)
        journey_id = LEARNER_PLAN_JOURNEY
        scope = _seed_plan_journey(mounted.engine, ROUTE_LEARNER, journey_id)
        stranger_journey = STRANGER_PLAN_JOURNEY
        _seed_reviewed_analysis(mounted.engine, scope)
        stranger_scope = _seed_plan_journey(mounted.engine, ROUTE_STRANGER, stranger_journey)
        # The other journey holds its own draft at the same version, so the refusal below is the
        # scope gate and not an empty journey. Its plan is filed directly: a second route
        # generation would re-mint the objective identifiers the first one already created, which
        # is a commit conflict rather than the read this test measures.
        SqliteRecordStore(mounted.engine).put(
            stranger_scope,
            STRANGER_PLAN,
            _plan().model_copy(update={"id": STRANGER_PLAN}),
            created_at=SEEDED_AT,
            expected_version=None,
        )
        _, draft_version = _generate_draft(
            mounted,
            ROUTE_LEARNER,
            journey_id,
            journey_version=1,
            key=ROUTE_PLAN_KEY,
        )
        approved = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )
        assert approved.status_code == 200, approved.text

        absent = _read_version(mounted, ROUTE_LEARNER, journey_id, UNKNOWN_PLAN_VERSION)
        foreign = _read_version(mounted, ROUTE_LEARNER, stranger_journey, draft_version)

        for response in (absent, foreign):
            assert response.status_code == 404, response.text
            assert _failure_code(response) == ErrorCode.NOT_FOUND.value
            assert SENTINEL not in response.text
        assert absent.content == foreign.content
        assert _headers_without_request_id(absent) == _headers_without_request_id(foreign)


def test_a_version_read_leaves_the_current_version_and_the_pointer_unchanged(
    migrated_db_path: Path,
) -> None:
    """Reading a superseded draft is a read: no row, no key, no run and no pointer move."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id = LEARNER_PLAN_JOURNEY
        scope = _seed_plan_journey(mounted.engine, ROUTE_LEARNER, journey_id)
        _seed_reviewed_analysis(mounted.engine, scope)
        plan_id, draft_version = _generate_draft(
            mounted,
            ROUTE_LEARNER,
            journey_id,
            journey_version=1,
            key=ROUTE_PLAN_KEY,
        )
        approved = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )
        assert approved.status_code == 200, approved.text

        counts_before = _counts(mounted.engine)
        pointer_before = _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id)
        listed_before = mounted.client.get(
            _collection_path(journey_id), headers=ROUTE_LEARNER.headers()
        )
        assert pointer_before == (plan_id, draft_version + 1)
        assert listed_before.status_code == 200, listed_before.text
        # The collection lists current versions only, so the approved successor is the one row.
        assert [entry["version"] for entry in listed_before.json()["result"]["plans"]] == [
            draft_version + 1
        ]

        read = _read_version(mounted, ROUTE_LEARNER, journey_id, draft_version)

        assert read.status_code == 200, read.text
        assert _counts(mounted.engine) == counts_before
        assert _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id) == pointer_before
        listed_after = mounted.client.get(
            _collection_path(journey_id), headers=ROUTE_LEARNER.headers()
        )
        assert listed_after.content == listed_before.content


def test_a_version_two_lineages_share_is_refused_as_ambiguous(
    migrated_db_path: Path,
) -> None:
    """A version is resolved to one lineage or named ambiguous, never silently given to one."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id = LEARNER_PLAN_JOURNEY
        scope = _seed_plan_journey(mounted.engine, ROUTE_LEARNER, journey_id)
        _seed_reviewed_analysis(mounted.engine, scope)
        _, first_draft = _generate_draft(
            mounted,
            ROUTE_LEARNER,
            journey_id,
            journey_version=1,
            key=ROUTE_PLAN_KEY,
        )
        approved = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, first_draft, key=ROUTE_APPROVAL_KEY
        )
        assert approved.status_code == 200, approved.text
        # A second lineage is filed at the same version, so version 1 is now held twice: once as
        # the first lineage's superseded draft and once as the second lineage's current draft. It
        # is filed directly because a second route generation would re-mint the objectives the
        # first one already created, which is a commit conflict rather than version resolution.
        SqliteRecordStore(mounted.engine).put(
            scope,
            SECOND_PLAN,
            _plan().model_copy(update={"id": SECOND_PLAN}),
            created_at=SEEDED_AT,
            expected_version=None,
        )

        ambiguous = _read_version(mounted, ROUTE_LEARNER, journey_id, first_draft)
        unique = _read_version(mounted, ROUTE_LEARNER, journey_id, first_draft + 1)

        assert ambiguous.status_code == 422, ambiguous.text
        assert _failure_code(ambiguous) == ErrorCode.AMBIGUOUS_ENTITY.value
        # The approved successor belongs to exactly one lineage, so it still resolves and reads.
        assert unique.status_code == 200, unique.text
        assert unique.json()["result"]["plan"]["approval_state"] == (
            PlanApprovalState.APPROVED.value
        )


# --- F-GOLDEN-09: a journey the route created can be approved --------------------------------


def _route_created_draft(
    mounted: _Mounted, principal: _Principal, *, journey_key: str, plan_key: str
) -> tuple[str, PlanId, int]:
    """Mint one journey through the create route and generate its first draft.

    The create route writes the journey's contract record owner-scoped, which is the write the
    approval's pinned-constraints check must resolve without a test correcting the stored scope.

    Args:
        mounted: The served application.
        principal: Signed-in owner the journey and its draft are minted for.
        journey_key: `Idempotency-Key` the create is committed under.
        plan_key: `Idempotency-Key` the generation is committed under.

    Returns:
        The minted journey identifier, the plan identifier and the draft version.

    Raises:
        AssertionError: If either route refused the request.
    """
    journey_id, journey_version = _create_journey(mounted, principal, key=journey_key)
    _seed_reviewed_analysis(
        mounted.engine, Scope(owner_id=principal.owner_id, journey_id=journey_id)
    )
    plan_id, draft_version = _generate_draft(
        mounted,
        principal,
        journey_id,
        journey_version=journey_version,
        key=plan_key,
    )
    return journey_id, plan_id, draft_version


def _journey_record_scope(engine: Engine, journey: str) -> object:
    """Read the scope column of the journey's current contract record.

    Args:
        engine: This test's engine.
        journey: Journey whose contract row is read.

    Returns:
        The stored `records.journey_id`: `None` when the record is owner-scoped, which is the
        write the create and update routes perform.
    """
    statement = (
        select(RECORDS.c.journey_id)
        .where(RECORDS.c.record_id == journey)
        .order_by(RECORDS.c.version.desc())
        .limit(1)
    )
    with read_transaction(engine) as connection:
        return connection.execute(statement).scalar_one()


def test_a_journey_created_through_the_route_is_approved_at_its_next_version(
    migrated_db_path: Path,
) -> None:
    """F-GOLDEN-09: the contract record's owner scope does not refuse the activation."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, plan_id, draft_version = _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        # The premise: the create route committed the contract record owner-scoped, so a
        # journey-scoped statement cannot see the constraints pin the draft records.
        assert _journey_record_scope(mounted.engine, journey_id) is None
        before = _counts(mounted.engine)
        pointer_before = _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id)
        assert pointer_before == (None, None)

        approved = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )

        assert approved.status_code == 200, approved.text
        result = approved.json()["result"]
        assert result["plan_id"] == plan_id
        assert result["plan_version"] == draft_version + 1
        assert result["previous_version"] == draft_version
        assert result["acknowledge_uncovered"] is True
        assert result["replayed"] is False
        assert cast("str", result["run_id"]).startswith("run:")
        # The pointer moved to the approved version and the activation wrote one plan version, one
        # receipt and the run row that carries it: nothing else about the journey changed.
        assert _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id) == (
            plan_id,
            draft_version + 1,
        )
        after = _counts(mounted.engine)
        assert after.records == before.records + 1
        assert after.keys == before.keys + 1
        assert after.runs == before.runs + 1
        # The journey's contract record was read, never rewritten by the activation.
        assert _journey_record_scope(mounted.engine, journey_id) is None
        approved_read = _read_version(mounted, ROUTE_LEARNER, journey_id, draft_version + 1)
        assert approved_read.status_code == 200, approved_read.text
        assert approved_read.json()["result"]["plan"]["approval_state"] == (
            PlanApprovalState.APPROVED.value
        )


def test_a_second_decision_about_the_same_draft_of_a_route_created_journey_is_stale(
    migrated_db_path: Path,
) -> None:
    """A genuinely stale expected plan version still names both versions and writes nothing."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, _, draft_version = _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        approved = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )
        assert approved.status_code == 200, approved.text
        before = _counts(mounted.engine)
        pointer_before = _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id)

        refused = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_STALE_PLAN_KEY
        )

        assert refused.status_code == 409, refused.text
        assert _failure_code(refused) == ErrorCode.STALE_VERSION.value
        # The draft is readable at its own version but no longer current: the commit's check is
        # what refuses it, and the pinned constraints no longer mask the planned version.
        assert _details(refused) == {
            "expected_version": draft_version,
            "actual_version": draft_version + 1,
        }
        assert _counts(mounted.engine) == before
        assert _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id) == pointer_before


def test_a_revised_contract_refuses_an_approval_with_both_input_versions_and_no_write(
    migrated_db_path: Path,
) -> None:
    """A moved constraints pin is refused inside the commit, not skipped because it was found."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, _, draft_version = _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        owner_scope = Scope(owner_id=ROUTE_LEARNER.owner_id, journey_id=None)
        stored = SqliteRecordStore(mounted.engine).read(owner_scope, journey_id, version=1)
        assert isinstance(stored.payload, Journey)
        # The update route revises the contract in the same owner scope the create route wrote it
        # in, so the revision shifts the version the draft pinned as `CONSTRAINTS`.
        revised = stored.payload.model_copy(
            update={
                "constraints": JourneyConstraints(
                    mode=JourneyMode.CAREER_TRANSITION,
                    starts_on=date(2026, 1, 12),
                    duration_weeks=8,
                    week_capacity_minutes=(600,) * 8,
                )
            }
        )
        SqliteRecordStore(mounted.engine).put(
            owner_scope, journey_id, revised, created_at=SEEDED_AT, expected_version=1
        )
        assert _journey_record_scope(mounted.engine, journey_id) is None
        before = _counts(mounted.engine)
        pointer_before = _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id)

        refused = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_STALE_INPUT_KEY
        )

        assert refused.status_code == 409, refused.text
        assert _failure_code(refused) == ErrorCode.STALE_VERSION.value
        # The draft pinned constraints version 1 and the contract now stands at version 2.
        assert _details(refused) == {"expected_version": 1, "actual_version": 2}
        assert _counts(mounted.engine) == before
        assert _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id) == pointer_before


def test_a_foreign_and_an_unknown_journey_refuse_an_approval_identically(
    migrated_db_path: Path,
) -> None:
    """Resolving the contract in the owner scope never widens the caller's journey."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        _seed_field_principal(mounted.engine, ROUTE_STRANGER)
        _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        stranger_journey, _ = _create_journey(
            mounted, ROUTE_STRANGER, key=ROUTE_STRANGER_JOURNEY_KEY
        )
        before = _counts(mounted.engine)

        foreign = mounted.client.post(
            _approve_path(stranger_journey, 1),
            content=json.dumps(_approval_body(1, acknowledge=True)),
            headers=ROUTE_LEARNER.write_headers(ROUTE_FOREIGN_APPROVAL_KEY),
        )
        unknown = mounted.client.post(
            _approve_path(UNKNOWN_JOURNEY, 1),
            content=json.dumps(_approval_body(1, acknowledge=True)),
            headers=ROUTE_LEARNER.write_headers(ROUTE_UNKNOWN_APPROVAL_KEY),
        )

        for response in (foreign, unknown):
            assert response.status_code == 404, response.text
            assert _failure_code(response) == ErrorCode.NOT_FOUND.value
            assert SENTINEL not in response.text
        assert foreign.content == unknown.content
        assert _headers_without_request_id(foreign) == _headers_without_request_id(unknown)
        assert _counts(mounted.engine) == before


def test_a_replayed_approval_of_a_route_created_journey_returns_the_first_receipt(
    migrated_db_path: Path,
) -> None:
    """The same key returns the original receipt, with no second version or pointer move."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, plan_id, draft_version = _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        first = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )
        assert first.status_code == 200, first.text
        before = _counts(mounted.engine)
        pointer_before = _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id)

        replay = _approve_version(
            mounted, ROUTE_LEARNER, journey_id, draft_version, key=ROUTE_APPROVAL_KEY
        )

        assert replay.status_code == 200, replay.text
        assert replay.json()["result"]["replayed"] is True
        # The replay is the first attempt's receipt, run and acknowledgement included.
        assert {**replay.json()["result"], "replayed": False} == first.json()["result"]
        assert _counts(mounted.engine) == before
        assert _stored_pointer(mounted.engine, ROUTE_LEARNER, journey_id) == pointer_before
        # No second activation version was written: the next version after the approved one is
        # still absent.
        assert _read_version(mounted, ROUTE_LEARNER, journey_id, draft_version + 2).status_code == (
            404
        )
        assert plan_id == first.json()["result"]["plan_id"]


# --- F-WEB-09a: the mounted read joins the rubrics a generation froze -----------------------

#: A second current rubric for one activity, which plan §7.1 forbids and the read refuses.
SECOND_RUBRIC: Final[RubricId] = "rubric:synthetic-second-judge"


def test_the_activities_read_repeats_the_stored_plan_in_plan_order(migrated_db_path: Path) -> None:
    """F-WEB-09a: every scheduled activity once, in plan order, with the stored fields unchanged."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, plan_id, draft_version = _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        scope = Scope(owner_id=ROUTE_LEARNER.owner_id, journey_id=journey_id)
        stored = SqliteRecordStore(mounted.engine).read(scope, plan_id, version=draft_version)
        assert isinstance(stored.payload, PlanVersion)
        plan = stored.payload
        scheduled = [(week.week, activity) for week in plan.weeks for activity in week.activities]
        assert scheduled, "the generated plan schedules at least one activity"
        before = _counts(mounted.engine)

        read = mounted.client.get(
            _activities_path(journey_id, draft_version), headers=ROUTE_LEARNER.headers()
        )

        assert read.status_code == 200, read.text
        result = read.json()["result"]
        assert set(result) == ACTIVITIES_FIELDS
        assert result["plan_id"] == plan_id
        assert result["plan_version"] == draft_version
        entries = result["activities"]
        assert [entry["activity_id"] for entry in entries] == [
            activity.id for _week, activity in scheduled
        ]
        # The stored plan is the only source: each published field equals the field it holds.
        for entry, (week, activity) in zip(entries, scheduled, strict=True):
            assert set(entry) == ACTIVITY_ENTRY_FIELDS
            assert entry["week"] == week
            assert entry["title"] == activity.title
            assert entry["activity_type"] == activity.activity_type
            assert entry["objective_ids"] == list(activity.objective_ids)
            assert entry["minutes"] == activity.minutes
            assert entry["deliverable"] == activity.deliverable
            assert entry["rationale"] == activity.rationale
            assert entry["depends_on"] == list(activity.depends_on)
        # A read writes nothing: no record, key or run row moved.
        assert _counts(mounted.engine) == before


def test_the_activities_read_joins_the_rubric_the_generation_froze(migrated_db_path: Path) -> None:
    """F-WEB-09a: assessed activities carry the frozen rubric; the reading one carries null."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, plan_id, draft_version = _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        scope = Scope(owner_id=ROUTE_LEARNER.owner_id, journey_id=journey_id)
        rubrics = [
            record.payload
            for record in SqliteRecordStore(mounted.engine).list(scope, RecordType.RUBRIC)
            if isinstance(record.payload, Rubric)
        ]
        assert rubrics, "the generation froze at least one rubric"
        frozen = {rubric.activity_id: rubric for rubric in rubrics}

        read = mounted.client.get(
            _activities_path(journey_id, draft_version), headers=ROUTE_LEARNER.headers()
        )

        assert read.status_code == 200, read.text
        assert read.json()["result"]["plan_id"] == plan_id
        assert read.json()["result"]["plan_version"] == draft_version
        entries = read.json()["result"]["activities"]
        # The join covers exactly the activities a rubric was frozen for, and no other.
        assert {entry["activity_id"] for entry in entries if entry["rubric_id"] is not None} == set(
            frozen
        )
        reading = [entry for entry in entries if entry["activity_type"] == "reading"]
        assert len(reading) == 1
        # The reading activity has no frozen rubric, so both members are null rather than a rubric
        # the read would have had to invent for it.
        assert reading[0]["rubric_id"] is None
        assert reading[0]["rubric_version"] is None
        assert reading[0]["activity_id"] not in frozen
        for entry in entries:
            rubric = frozen.get(entry["activity_id"])
            if rubric is None:
                continue
            assert entry["rubric_id"] == rubric.id
            assert entry["rubric_version"] == rubric.version
        # The criteria stay in the rubric record: the document publishes its reference, never its
        # judging text.
        published = read.text
        for rubric in rubrics:
            for criterion in rubric.criteria:
                assert criterion.statement not in published
                assert criterion.observable_evidence not in published


def test_a_second_current_rubric_for_one_activity_refuses_the_activities_read(
    migrated_db_path: Path,
) -> None:
    """Plan §7.1 keys one rubric per activity: two current rubrics are `INVALID_DOCUMENT`."""
    with _serve_the_factory(migrated_db_path) as mounted:
        _seed_field_principal(mounted.engine, ROUTE_LEARNER)
        journey_id, _plan_id, draft_version = _route_created_draft(
            mounted,
            ROUTE_LEARNER,
            journey_key=ROUTE_LEARNER_JOURNEY_KEY,
            plan_key=ROUTE_PLAN_KEY,
        )
        scope = Scope(owner_id=ROUTE_LEARNER.owner_id, journey_id=journey_id)
        store = SqliteRecordStore(mounted.engine)
        assessed = cast(
            "ActivityId",
            next(
                entry["activity_id"]
                for entry in mounted.client.get(
                    _activities_path(journey_id, draft_version),
                    headers=ROUTE_LEARNER.headers(),
                ).json()["result"]["activities"]
                if entry["rubric_id"] is not None
            ),
        )
        store.put(
            scope,
            SECOND_RUBRIC,
            Rubric(
                id=SECOND_RUBRIC,
                activity_id=assessed,
                version="1",
                criteria=(
                    RubricCriterion(
                        id="rubric:second-judge-rule",
                        statement="States the rule again.",
                        observable_evidence="The answer repeats the stored rule.",
                        required=True,
                        critical=False,
                    ),
                ),
            ),
            created_at=SEEDED_AT,
            expected_version=None,
        )
        after_write = _counts(mounted.engine)

        refused = mounted.client.get(
            _activities_path(journey_id, draft_version), headers=ROUTE_LEARNER.headers()
        )

        assert refused.status_code == 422, refused.text
        assert _failure_code(refused) == ErrorCode.INVALID_DOCUMENT.value
        assert _details(refused) == {"record_id": assessed, "field": "rubric"}
        # The refusal is a read: the second rubric is the test's own write and nothing else moved.
        assert _counts(mounted.engine) == after_write
