"""The plan surface's wire documents and the one seam X.10 binds.

This module owns everything a plan route says on the wire and nothing about how a plan is stored.
Seven transport paths reach it — generate, list, read one version, read one version's activities,
approve, propose a revision, read one run's status — and the response and request models here are
the contract `routes/plans.py` publishes, so the mount card's `export-openapi` regeneration is
mechanical: no route builds a document of its own and no schema is declared in two places.

**The seam, and why it is a protocol.** Plan generation and approval already exist in
`roleward.engine.runtime.planning` (I2.03, I2.04) and the eight-section projection in
`roleward.engine.runtime.plan_projection` (I2.05). What does not exist yet — and what this card is
forbidden to add — is their SQLite implementation: `PlanDraftCommitter`, `PlanApprovalStore`,
`PlanDocumentStore`, the pre-dispatch run row and the handler binding all belong to the card that
mounts the surface (X.10). `PlanSurface` is therefore the boundary the routes call and X.10
implements: every method is stated in the engine's own vocabulary (`Scope` in, `PlanVersion`,
`PlanDraft`, `PlanApproval`, `RunSnapshot` out) and every refusal is a typed `RolewardError`, so no
route needs to know which adapter answered and the transport never re-implements a rule the engine
already enforces. The implementation is composed onto the application as
`app.state.plan_surface`; `application_plan_surface` is the one accessor that reads it.

**What the transport adds, and only this.** Ordering, byte bounds, the journey's expected version,
the closed error rendering and the wire documents. The expected-version checks the operations
already perform stay where they are: `approve` states the draft version the learner reviewed and
the engine's commit refuses a moved version with `STALE_VERSION` naming both versions and nothing
written (I2.04). Generation states the journey version it planned from and refuses a moved one
before anything is dispatched, because the plan pins the journey record's version as its frozen
constraint input.

**Every document is an allowlist.** A plan summary carries identifiers, versions, counts, minutes
and closed states; a run status carries the run's identity, closed status, closed error code,
instants, checkpoint count, last stage and two booleans. Neither carries a prompt, a provider
message, a narrative the learner did not store, or the lease holder the runner records internally —
a status read answers "where is this run", never "what did the model say" or "which process holds
it". The plan's own Markdown is read from the version route because that is the document the learner
reviews, and it is the one rendered document this module exposes.

**A plan's activities are published, not invented.** The plan generation freezes one rubric per
assessable activity and the lesson route refuses an activity that has none (`422 INVALID_DOCUMENT`),
so a client that cannot see which activities exist and which carry a rubric cannot offer an
assessable one. The activities read answers that: every scheduled activity of the exact version,
in plan order, with the stored fields unchanged and the rubric frozen for it as an identifier and a
version — a reference, never the criteria, which are read from the rubric record by the lesson and
assessment paths. The read joins the journey's current `RUBRIC` records by `activity_id` and
creates nothing, so an activity without a rubric answers `null` for both members rather than a
rubric invented for it, and an activity judged by two current rubrics is `INVALID_DOCUMENT` because
the version a client would name is ambiguous (plan §7.1 keys one rubric per activity).

**Identifiers are never inferred by the transport.** A plan version is read through the surface,
which resolves it inside the caller's owner and journey, so a version of another account, of another
journey and a version that does not exist are the same `NOT_FOUND` a scoped statement raises.
`PlanVersionSummary` reports the plan's own identifier, so a client learns it from the response it
already received rather than from a path segment that would have to be guessed.

**A revision carries content, never authority.** `PlanRevisionProposal` is the part of a proposed
version the learner decides: the objectives, the weeks, the capacities and the declared omissions.
The plan identifier, the version number, the approval state and the frozen input pin are all taken
from the base version the route resolved, so a body cannot revise another plan, write a later
version than the base's successor, claim to be approved, or change the inputs an approved plan was
scheduled against. The diff the response publishes is the engine's own `PlanRevisionDiff` rather
than a second wire shape, so the plan revision and the I5 path change read one vocabulary (D-40).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Final, Protocol, cast

from fastapi import Request
from pydantic import AwareDatetime, Field, StringConstraints

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import RubricVersion
from roleward.engine.contracts.ids import ActivityId, ObjectiveId, PlanId, RubricId, RunId
from roleward.engine.contracts.journey import TotalCapMinutes, WeeklyCapacityMinutes
from roleward.engine.contracts.planning import (
    Activity,
    ActivityDeliverable,
    ActivityMinutes,
    ActivityRationale,
    ActivityTitle,
    ActivityType,
    PlanApprovalState,
    PlanDocument,
    PlanInputVersion,
    PlanRevisionDiff,
    PlanVersion,
    PlanWeek,
    Rubric,
    UncoveredObjective,
    WeekNumber,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.planning import PlanApproval, PlanDraft, PlanRevision
from roleward.engine.runtime.runner import RunSnapshot

#: Application-state attribute the composed plan surface is published under.
#:
#: X.10 composes the SQLite-backed implementation and sets this attribute in the application
#: factory. The attribute is named here, beside the protocol it holds, so the binding and the
#: reader cannot drift apart.
PLAN_SURFACE_ATTRIBUTE: Final[str] = "plan_surface"

#: Text a request that reached a plan route through an unbound application is answered with.
#:
#: It names a composition defect, never a learner outcome: a router mounted without its surface is
#: an application `create_app` built wrongly, so it fails loudly instead of pretending a plan
#: operation is unavailable for this caller.
MISSING_PLAN_SURFACE_MESSAGE: Final[str] = (
    "this application holds no plan surface; the mount card composes the storage-backed "
    "implementation onto app.state before the plan router is included"
)

#: One non-blank wire string; every rendered operation name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

#: Longest learner-stated reason a revision may carry, in characters.
#:
#: The reason is recorded with every change the diff lists and is shown beside the revision, so
#: it is one sentence or two rather than a document. The ceiling keeps a revision body bounded even
#: when the proposal itself is large, and 500 characters admits a specific reason without admitting
#: an essay the learner did not mean as one.
MAX_REVISION_REASON_LENGTH: Final[int] = 500


class PlanGenerationRequest(StrictModel):
    """One curriculum-generation start: the journey version the caller planned from.

    The model carries no owner, journey, plan, run or replay-key field. The scope comes from the
    session and the path, and the replay key from the `Idempotency-Key` header, so a body cannot
    choose whose plan is generated, which attempt it joins or which constraint version it freezes.
    `StrictModel` refuses every unknown key, including one that tries to carry goals, notes or a
    model instruction the planner would read as learner content.

    Attributes:
        expected_journey_version: Version of the journey record the caller last read. The journey's
            constraints are the capacity a plan is scheduled against, so a version that has moved on
            is `STALE_VERSION` with both versions and nothing generated.
    """

    expected_journey_version: RecordVersion


class PlanApprovalDecision(StrictModel):
    """One learner decision: activate the draft version this request names.

    The version is stated twice on the wire — in the path and here — and the two must agree. That
    is deliberate: the path is what a client links to and the body is what it submits, so a
    disagreement is a request defect refused before any read, rather than an approval of a version
    the learner did not open. The engine's own `PlanApprovalRequest` is built from these two facts
    and the scope, never from anything the caller could use to widen them.

    Attributes:
        expected_version: Draft version the learner reviewed. The path must name the same one.
        acknowledge_uncovered: True when the learner explicitly accepted the plan's uncovered
            essential objectives; IDD §7.2 requires that acknowledgement before an incomplete plan
            may be activated.
    """

    expected_version: RecordVersion
    acknowledge_uncovered: bool = False


class PlanRevisionProposal(StrictModel):
    """The proposed content of one plan revision: everything the learner decides, and nothing more.

    The body carries no plan identifier, no version number, no approval state and no input pin. The
    route resolves the plan from the path and the base version it revises, the engine writes exactly
    that base's successor, the state is always `PROPOSED`, and the pin is the base version's own: a
    learner who could state any of them could revise a plan they did not read, or claim an approval
    they never gave. `StrictModel` refuses every unknown key, so a body cannot smuggle a scope, a
    reason for the engine or a model instruction past these fields either.

    Attributes:
        objective_ids: Objectives the revision targets, in the plan's own order. A revision keeps
            identifiers stable (IDD §7.2), so this is the set the base version declares.
        weeks: The revised study weeks, numbered 1..n in order. A week may be empty when its
            approved capacity is spent elsewhere.
        week_capacity_minutes: Effective capacity of each revised week, one entry per week.
        total_cap_minutes: Hard total ceiling for the plan, when it declares one.
        uncovered_objectives: Objectives the revision deliberately does not cover, each with the
            reason the learner is shown. A dropped essential objective must appear here, which is
            what keeps an omission from being silent (Engine Spec §5.2 step 9).
    """

    objective_ids: tuple[ObjectiveId, ...] = Field(min_length=1)
    weeks: tuple[PlanWeek, ...] = Field(min_length=1)
    week_capacity_minutes: tuple[WeeklyCapacityMinutes, ...] = Field(min_length=1)
    total_cap_minutes: TotalCapMinutes | None = None
    uncovered_objectives: tuple[UncoveredObjective, ...] = ()


class PlanRevisionRequest(StrictModel):
    """One learner request to revise an approved plan version.

    The path names the journey and the base version, the header names the replay key, and this body
    states only the revised content and the learner's reason. Nothing here can name an owner, a
    journey, a plan, a version, an approval state or a pin, which is what makes the route's own
    resolution of those facts the only source of them.

    Attributes:
        revised: The proposed content, validated as a schedule by the engine before it is written.
        reason: Why the learner asked for this revision, at most `MAX_REVISION_REASON_LENGTH`
            characters. It is recorded with every change the diff lists, so a later reader can tell
            what the revision was for without re-deriving it.
    """

    revised: PlanRevisionProposal
    reason: Annotated[
        str,
        StringConstraints(
            min_length=1,
            max_length=MAX_REVISION_REASON_LENGTH,
            strip_whitespace=True,
        ),
    ]


class PlanVersionSummary(StrictModel):
    """One plan version as a list or a read reports it, without the rendered document.

    Every field is a version, an identifier, a count, a minute figure or a closed state, so a
    summary can be listed without carrying the eight-section Markdown. Coverage is reported as the
    plan recorded it: an uncovered objective travels with the reason the plan gave, and nothing here
    recomputes or fills a reason in.

    Attributes:
        plan_id: `plan:<uuid7>` identifier of the plan this version belongs to.
        version: Exact record version described.
        approval_state: `proposed` for a draft awaiting the learner's decision, `approved` for the
            version the journey works through.
        input_versions: Frozen planning inputs, one version per kind, as the plan recorded them.
        week_count: Number of study weeks in the plan.
        activity_count: Number of scheduled activities across every week.
        scheduled_minutes: Exact minutes the plan schedules, summed from its activities.
        total_cap_minutes: The journey's hard total ceiling, when it declared one.
        week_capacity_minutes: Effective capacity of each week, in plan order.
        uncovered_objectives: Objectives the plan deliberately does not cover, with its reasons.
    """

    plan_id: PlanId
    version: RecordVersion
    approval_state: PlanApprovalState
    input_versions: tuple[PlanInputVersion, ...]
    week_count: Annotated[int, Field(ge=1)]
    activity_count: Annotated[int, Field(ge=0)]
    scheduled_minutes: Annotated[int, Field(ge=0)]
    total_cap_minutes: Annotated[int, Field(ge=1)] | None = None
    week_capacity_minutes: tuple[Annotated[int, Field(ge=0)], ...]
    uncovered_objectives: tuple[UncoveredObjective, ...] = ()


class PlanVersionRead(StrictModel):
    """One plan version with the eight-section document rendered for it, when it is filed.

    The document is read from storage and never re-rendered by a read, so a version shows exactly
    the bytes it was committed with; `document` is `None` only when no document is filed for that
    version, which a read reports honestly instead of projecting a different one.

    Attributes:
        plan: The version's summary.
        document: The stored projection of this version, or `None` when none is filed.
    """

    plan: PlanVersionSummary
    document: PlanDocument | None = None


class PlanActivityEntry(StrictModel):
    """One scheduled activity as the activities read publishes it.

    Every member is the stored activity field exactly as the plan carries it, plus the week that
    schedules it and the rubric the plan generation froze for it. The rubric travels as its
    identifier and version only: the criteria stay in the rubric record, which is what the lesson
    and assessment paths read, so this document cannot become a second copy of the judging rules.

    Attributes:
        activity_id: `activity:<uuid7>` identifier of the scheduled activity.
        week: One-based week of the plan that schedules it, as the plan orders weeks.
        title: The stored activity title.
        activity_type: The stored, unenumerated activity type string, for example `reading` or
            `project`. It is never narrowed here, because a client decides what it can assess.
        objective_ids: Objectives the activity advances, as the plan recorded them.
        minutes: Exact estimated effort the plan schedules.
        deliverable: The stored deliverable the learner produces.
        rationale: The stored reason the activity is scheduled.
        depends_on: Activities that must be done first, as the plan recorded them.
        rubric_id: `rubric:<slug>` identifier of the rubric frozen for this activity, or `None`
            when the plan generation froze none, which is the case for a reading activity.
        rubric_version: Version of that rubric record, or `None` beside a `None` identifier.
    """

    activity_id: ActivityId
    week: WeekNumber
    title: ActivityTitle
    activity_type: ActivityType
    objective_ids: tuple[ObjectiveId, ...]
    minutes: ActivityMinutes
    deliverable: ActivityDeliverable
    rationale: ActivityRationale
    depends_on: tuple[ActivityId, ...] = ()
    rubric_id: RubricId | None = None
    rubric_version: RubricVersion | None = None


class PlanActivitiesDocument(StrictModel):
    """One plan version's scheduled activities, in plan order, with their rubric references.

    The document names the exact version it was read from, so a client can tell a draft's activities
    from the approved version's and never has to guess which version it holds. It is an allowlist:
    identity, versions and the stored activity fields — no plan Markdown, no narrative, no rubric
    criteria, no prompt and no model output.

    Attributes:
        plan_id: `plan:<uuid7>` identifier of the plan the version belongs to.
        plan_version: Exact record version whose activities these are.
        schema_version: Wire contract version inherited from `StrictModel`; always `1`.
        activities: One entry per scheduled activity, weeks in plan order and activities in the
            order each week schedules them.
    """

    plan_id: PlanId
    plan_version: RecordVersion
    activities: tuple[PlanActivityEntry, ...] = ()


class PlanCollection(StrictModel):
    """The plan versions visible in the caller's journey, in identifier order.

    A journey may hold more than one plan lineage, so the read states each version's own plan
    identifier rather than implying that one collection entry supersedes another. Which version is
    active is stated by `approval_state` and by the journey, not recomputed here.

    Attributes:
        plans: One summary per current plan version the journey holds.
    """

    plans: tuple[PlanVersionSummary, ...] = ()


class PlanGenerationReceipt(StrictModel):
    """What one generation committed, without the plan document itself.

    The receipt names the durable run, the plan it produced and its version, so a client can poll
    the status route and read the draft from the version route. It carries counts and minutes rather
    than content, because the draft's text is read from the version the receipt names.

    Attributes:
        run_id: `run:<uuid7>` identifier of the generation run; on a replay, the first attempt's.
        plan_id: `plan:<uuid7>` identifier the generation committed.
        plan_version: Version the generation assigned the draft.
        week_count: Number of study weeks proposed.
        activity_count: Number of scheduled activities proposed.
        scheduled_minutes: Exact minutes the draft schedules.
        replayed: True when this call returned a stored receipt instead of generating a draft.
    """

    run_id: RunId
    plan_id: PlanId
    plan_version: RecordVersion
    week_count: Annotated[int, Field(ge=1)]
    activity_count: Annotated[int, Field(ge=0)]
    scheduled_minutes: Annotated[int, Field(ge=0)]
    replayed: bool


class PlanApprovalReceipt(StrictModel):
    """What one activation committed: the two versions and the acknowledgement it recorded.

    Attributes:
        run_id: `run:<uuid7>` identifier of the approval's own run; on a replay, the first
            attempt's.
        plan_id: `plan:<uuid7>` identifier the activation approved.
        plan_version: Approved version the journey now points at.
        previous_version: Draft version the learner reviewed and this approval superseded.
        acknowledge_uncovered: The acknowledgement the receipt recorded, so a replay proves it
            returned the same decision.
        replayed: True when this call returned a stored receipt instead of committing an activation.
    """

    run_id: RunId
    plan_id: PlanId
    plan_version: RecordVersion
    previous_version: RecordVersion
    acknowledge_uncovered: bool
    replayed: bool


class PlanRevisionReceipt(StrictModel):
    """What one revision commit recorded: which version it revised, and why.

    Every member is an identifier, a version or the learner's own stated reason. There is no
    `run_id` because a revision makes no model call, and no second copy of the diff: the diff
    travels once, under the result.

    Attributes:
        receipt_id: Identifier the commit filed its receipt under, stable across a replay.
        plan_id: `plan:<uuid7>` identifier the revision wrote a version of.
        base_version: Approved version the learner revised.
        revised_version: Proposed version the commit wrote, always `base_version + 1`.
        reason: The learner's stated reason, exactly as it was recorded.
    """

    receipt_id: Annotated[str, StringConstraints(min_length=1)]
    plan_id: PlanId
    base_version: RecordVersion
    revised_version: RecordVersion
    reason: Annotated[str, StringConstraints(min_length=1)]


class PlanRevisionResult(StrictModel):
    """One proposed revision: the committed version, its recorded diff and the active plan version.

    The diff is the engine's own `PlanRevisionDiff`, published unchanged rather than re-shaped here,
    so the plan revision and the I5 path change read one vocabulary of added, removed, moved and
    resized activities with exact minutes (D-40). `active_plan_version` is read after the commit and
    is what proves the proposal did not activate anything: it stays the version the learner is
    working through until they approve the revision.

    Attributes:
        plan: The committed version's summary, whose `approval_state` is always `proposed`.
        diff: The recorded difference between the base version and this revision.
        receipt: The revision receipt naming both versions and the learner's reason.
        active_plan_version: Version the journey works through after the commit, or `None` while it
            has no approved plan.
        replayed: True when this call returned a stored receipt instead of writing a revision.
    """

    plan: PlanVersionSummary
    diff: PlanRevisionDiff
    receipt: PlanRevisionReceipt
    active_plan_version: RecordVersion | None = None
    replayed: bool


class PlanRunStatusDocument(StrictModel):
    """One plan operation run as a status read reports it: identity, state and counts only.

    It is what a client polls after a generation start, after a restart or while another request is
    still working. The document is an allowlist: a run identifier, the registered operation, a
    closed status, the attempt and checkpoint counts, the last committed stage, a closed error code,
    two instants and two booleans. It never carries the plan document, a proposal, a pin payload, a
    prompt, a provider message or the process that holds the lease, so a status read cannot leak
    private preparation content or operational detail.

    Attributes:
        run_id: Durable run identifier.
        operation: Registered operation name the run belongs to.
        status: `needs_input`, `complete`, `partial` or `failed`.
        attempt_count: Claims the run has taken.
        stage: Last committed checkpoint stage, or `None` before the first step finished.
        checkpoints: How many checkpoints the run holds.
        error_code: Closed code a failed run ended with, or `None`.
        started_at: Instant the run was pinned.
        finished_at: Instant the run reached a terminal state, or `None` while it is in progress.
        resumable: True while the run can still be claimed for another attempt.
        result_available: True when the run committed its result, so a retry replays instead of
            running again; the result itself is read from the plan routes.
    """

    run_id: RunId
    operation: Annotated[str, StringConstraints(min_length=1)]
    status: OperationStatus
    attempt_count: Annotated[int, Field(ge=0)]
    stage: Annotated[str, StringConstraints(min_length=1)] | None = None
    checkpoints: Annotated[int, Field(ge=0)]
    error_code: ErrorCode | None = None
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    resumable: bool
    result_available: bool


@dataclass(frozen=True, slots=True)
class ScheduledPlanActivity:
    """One activity the plan schedules, with the rubric frozen for it.

    Attributes:
        week: One-based week that schedules the activity.
        activity: The stored activity, at the version the plan record carries.
        rubric: The current rubric the plan generation froze for this activity, or `None` when none
            exists. A read never creates one.
    """

    week: int
    activity: Activity
    rubric: Rubric | None


@dataclass(frozen=True, slots=True)
class StoredPlanActivities:
    """One plan version read as its scheduled activities in plan order.

    Attributes:
        plan: The stored plan version at the exact version requested.
        activities: One entry per scheduled activity, weeks in plan order and activities in the
            order each week schedules them.
    """

    plan: PlanVersion
    activities: tuple[ScheduledPlanActivity, ...]


@dataclass(frozen=True, slots=True)
class StoredPlanVersion:
    """One plan version with the document filed for it, if any.

    Attributes:
        plan: The stored plan version, at the exact version requested.
        document: The stored eight-section projection of that version, or `None` when no document is
            filed for it.
    """

    plan: PlanVersion
    document: PlanDocument | None


@dataclass(frozen=True, slots=True)
class StoredPlanRevision:
    """One committed revision with the pointer that proves it stayed a proposal.

    Attributes:
        revision: The proposed version, its receipt and the recorded diff, read back from the exact
            version the receipt names.
        active_plan_version: Version the journey works through after the commit, or `None` while it
            has none. Read after the commit, so a revision that had moved the pointer could not
            hide behind the value read before it.
    """

    revision: PlanRevision
    active_plan_version: RecordVersion | None


class PlanSurface(Protocol):
    """The plan operations and reads the transport calls (X.10 implements this over SQLite).

    Every method takes the caller's `Scope` first and applies it inside the statement or commit it
    runs, so a plan, a plan version, a run or a document belonging to another owner or journey is
    the identical `NotFoundFailure` an absent one raises. No method takes an owner, a journey or a
    replay key from a body: the scope is the session and the path, and the key is the header.

    Every refusal is a typed `RolewardError` (`ConflictFailure` for `STALE_VERSION` and
    `IDEMPOTENCY_CONFLICT`, `ProviderFailure` for `INVALID_MODEL_OUTPUT`, `BudgetFailure` for
    `BUDGET_EXCEEDED`, `PermissionFailure` for `POLICY_REJECTED`, `NotFoundFailure` for absence), so
    the one central error mapper renders each status and no route invents an envelope.
    """

    def start_generation(self, scope: Scope, *, replay_key: str) -> PlanDraft:
        """Generate and commit one draft plan for the journey the scope names.

        The implementation pins the durable run before dispatch, freezes the reviewed inputs, calls
        the planner outside any write transaction, and commits the draft with its receipt under the
        replay key. A key that already committed a draft returns the stored receipt and writes
        nothing.

        Args:
            scope: Owner and journey the generation runs in; the journey must be set.
            replay_key: `Idempotency-Key` value that makes the start replayable.

        Returns:
            The committed draft, read back from the exact versions its receipt names.

        Raises:
            NotFoundFailure: If the journey or a reviewed input is not visible in the scope.
            ValidationFailure: If the journey, its constraints or the reviewed analysis cannot
                support a plan.
            ProviderFailure: `INVALID_MODEL_OUTPUT` after the accepted proposal and its single
                repair were both refused.
            BudgetFailure: `BUDGET_EXCEEDED` when the priced budget cannot serve the attempt.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed a different
                request.
        """
        ...

    def plan_versions(self, scope: Scope) -> tuple[PlanVersion, ...]:
        """List the current plan versions the journey holds.

        Args:
            scope: Owner and journey to list inside.

        Returns:
            One entry per current plan version, ordered by plan identifier so two reads of the same
            state answer the same tuple.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If a stored row no longer decodes as a plan version.
            RolewardError: `AMBIGUOUS_ENTITY` if the journey holds more than one plan at a version;
                the list never collapses one lineage into another.
        """
        ...

    def read_plan(self, scope: Scope, version: RecordVersion) -> StoredPlanVersion:
        """Read one exact plan version and the document filed for it.

        Args:
            scope: Owner and journey the plan belongs to; a foreign plan is not found.
            version: Exact version to read. It is never "the current version", because the caller
                asked for the version they reviewed.

        Returns:
            The stored plan version, with the document filed under that version or `None` when none
            is.

        Raises:
            NotFoundFailure: If the version is not visible in the scope, identical to an absent one.
            RolewardError: `AMBIGUOUS_ENTITY` if more than one body of plan records in the journey
                holds that version. The read names the ambiguity instead of choosing one, because a
                plan a learner did not open must never be shown in its place.
            InvalidDocumentFailure: If a stored plan or document no longer decodes, or a document's
                content hash disagrees with the Markdown it carries.
        """
        ...

    def read_activities(self, scope: Scope, version: RecordVersion) -> StoredPlanActivities:
        """Read one exact plan version's scheduled activities with their rubric references.

        The rubrics are joined from the journey's current `RecordType.RUBRIC` records by
        `activity_id`, which is the key plan §7.1 gives them. Nothing is written or frozen here: an
        activity with no rubric answers `None` rather than a rubric this read would have invented.

        Args:
            scope: Owner and journey the plan and its rubrics belong to; a foreign plan is not
                found.
            version: Exact version to read, never "the current version".

        Returns:
            The stored plan version with one entry per scheduled activity in plan order, each
            carrying the rubric the generation froze for it or `None` when none exists.

        Raises:
            NotFoundFailure: If the version is not visible in the scope, identical to an absent one.
            RolewardError: `AMBIGUOUS_ENTITY` if more than one plan in the journey holds that
                version; the read names the ambiguity instead of choosing a lineage.
            InvalidDocumentFailure: If a stored plan or rubric row no longer decodes, or one
                activity is judged by two current rubrics: plan §7.1 keys one rubric per activity,
                so the version a client would name would be ambiguous.
        """
        ...

    def approve(
        self,
        scope: Scope,
        *,
        version: RecordVersion,
        acknowledge_uncovered: bool,
        replay_key: str,
    ) -> PlanApproval:
        """Activate one reviewed draft version, idempotently and under its expected versions.

        Args:
            scope: Owner and journey the plan and the journey pointer belong to.
            version: Exact draft version the learner reviewed; the activation writes its successor.
            acknowledge_uncovered: Whether the learner explicitly accepted the plan's uncovered
                essential objectives.
            replay_key: `Idempotency-Key` value that makes the decision replayable.

        Returns:
            The approved version read back from the record its receipt names, with its receipt.

        Raises:
            ConflictFailure: `STALE_VERSION` with both versions when the draft or a pinned input
                moved on, and `IDEMPOTENCY_CONFLICT` when the key already recorded another decision;
                nothing is written either way.
            PermissionFailure: `POLICY_REJECTED` when the named version is not a draft or an
                uncovered essential objective was not acknowledged.
            NotFoundFailure: If the plan, its objectives or the journey are not visible in the
                scope.
            RolewardError: `AMBIGUOUS_ENTITY` if more than one body of plan records in the journey
                holds that version; an activation never picks one of them.
        """
        ...

    def propose_revision(
        self,
        scope: Scope,
        *,
        version: RecordVersion,
        revised: PlanRevisionProposal,
        reason: str,
        replay_key: str,
    ) -> StoredPlanRevision:
        """Propose one revision of an approved plan version, without activating it.

        The implementation resolves the exact base version through the same scoped read an approval
        uses, builds the proposed version from that base and the body's content, reads the
        objectives the content declares so the schedule can be validated against them, and commits
        the revision with its diff under the replay key. It writes no journey pointer: the
        revision stays `PROPOSED` until `approve` activates it.

        Args:
            scope: Owner and journey the plan and the revision belong to.
            version: Exact approved version the learner is revising.
            revised: The proposed content. The plan identifier, version, approval state and frozen
                input pin come from the base version, never from this value.
            reason: The learner's stated reason for the revision.
            replay_key: `Idempotency-Key` value that makes the proposal replayable.

        Returns:
            The proposed version read back from the record its receipt names, with the receipt, the
            recorded diff and the version the journey still works through.

        Raises:
            ConflictFailure: `STALE_VERSION` with both versions when the base moved on, and
                `IDEMPOTENCY_CONFLICT` when the key already recorded another revision; nothing is
                written either way.
            PermissionFailure: `POLICY_REJECTED` when the base is not approved or the revised
                content is not schedulable against the objectives it declares.
            ValidationFailure: `INVALID_DOCUMENT` when the two versions are not one revision of one
                plan, the revision changes nothing, it drops an objective without a reason, or it
                declares an objective this scope does not hold.
            NotFoundFailure: If the plan or the journey is not visible in the scope.
            RolewardError: `AMBIGUOUS_ENTITY` if more than one body of plan records in the journey
                holds that version; a revision never picks one of them.
        """
        ...

    def run_status(self, scope: Scope, run_id: RunId) -> RunSnapshot:
        """Read one plan run's persisted lifecycle state inside the caller's scope.

        Args:
            scope: Owner and journey the run belongs to; another actor's run is not found.
            run_id: Run to read, validated as a `run:<uuid7>` value by the path.

        Returns:
            The stored run with its checkpoint history, exactly as a restart reads it.

        Raises:
            NotFoundFailure: If the run is not visible in this owner and journey, identical to an
                unknown identifier.
            InvalidDocumentFailure: If a stored run row cannot be decoded.
        """
        ...


def application_plan_surface(request: Request) -> PlanSurface:
    """Return the plan surface the application was composed with.

    Args:
        request: Request being handled. X.10 stores the composed surface on `app.state` beside the
            engine, so no module-level surface exists and one process cannot serve two databases.

    Returns:
        The application's plan surface. Reading the attribute opens no connection and calls no
        model.

    Raises:
        RuntimeError: If the application holds no surface, which means the router was included by an
            application that did not compose one. That is a start-up defect reported as `INTERNAL`,
            not a learner outcome.

    Notes:
        The returned value is a `cast` rather than an `isinstance` check because `PlanSurface` is a
        structural protocol: a runtime check would assert method names, not their contracts, and
        would still let a wrong implementation through. The dependency is the binding point X.10's
        mounting test exercises; a test app installs its own implementation on the same attribute.
    """
    surface: object = getattr(request.app.state, PLAN_SURFACE_ATTRIBUTE, None)
    if surface is None:
        raise RuntimeError(MISSING_PLAN_SURFACE_MESSAGE)
    return cast("PlanSurface", surface)


def summarise_plan(plan: PlanVersion) -> PlanVersionSummary:
    """Derive the wire summary of one plan version from the record itself.

    Args:
        plan: Stored plan version. Every figure is read from it; nothing is looked up beside it, so
            a summary cannot describe a plan the caller did not read.

    Returns:
        The summary, with minutes summed from the plan's own activities and its coverage reported
        exactly as the plan recorded it.
    """
    activities = tuple(activity for week in plan.weeks for activity in week.activities)
    return PlanVersionSummary(
        plan_id=plan.id,
        version=plan.version,
        approval_state=plan.approval_state,
        input_versions=plan.input_versions,
        week_count=len(plan.weeks),
        activity_count=len(activities),
        scheduled_minutes=sum(activity.minutes for activity in activities),
        total_cap_minutes=plan.total_cap_minutes,
        week_capacity_minutes=plan.week_capacity_minutes,
        uncovered_objectives=plan.uncovered_objectives,
    )


def plan_read(stored: StoredPlanVersion) -> PlanVersionRead:
    """Render one stored plan version and its document for the version route.

    Args:
        stored: Plan version with the document filed for it, if any.

    Returns:
        The read result carrying the summary and the stored document.
    """
    return PlanVersionRead(plan=summarise_plan(stored.plan), document=stored.document)


def plan_activities(stored: StoredPlanActivities) -> PlanActivitiesDocument:
    """Render one stored plan's activities as the document the activities route returns.

    Args:
        stored: Plan version and its scheduled activities, already read inside the caller's scope.
            Every member is copied from it; nothing is looked up beside it and no field is defaulted
            in, so the document cannot describe a plan the caller did not read.

    Returns:
        The document: the plan identity and version, then one entry per scheduled activity in plan
        order, with the stored fields unchanged and the rubric reference frozen for it, if any.
    """
    return PlanActivitiesDocument(
        plan_id=stored.plan.id,
        plan_version=stored.plan.version,
        activities=tuple(
            PlanActivityEntry(
                activity_id=scheduled.activity.id,
                week=scheduled.week,
                title=scheduled.activity.title,
                activity_type=scheduled.activity.activity_type,
                objective_ids=scheduled.activity.objective_ids,
                minutes=scheduled.activity.minutes,
                deliverable=scheduled.activity.deliverable,
                rationale=scheduled.activity.rationale,
                depends_on=scheduled.activity.depends_on,
                rubric_id=None if scheduled.rubric is None else scheduled.rubric.id,
                rubric_version=None if scheduled.rubric is None else scheduled.rubric.version,
            )
            for scheduled in stored.activities
        ),
    )


def generation_receipt(draft: PlanDraft) -> PlanGenerationReceipt:
    """Render one committed draft as the receipt the start route returns.

    Args:
        draft: Draft the surface read back from its receipt.

    Returns:
        The receipt naming the run, the plan and its version, with the counts and minutes a learner
        needs to decide whether to open the draft.
    """
    summary = summarise_plan(draft.plan)
    return PlanGenerationReceipt(
        run_id=draft.receipt.run_id,
        plan_id=summary.plan_id,
        plan_version=summary.version,
        week_count=summary.week_count,
        activity_count=summary.activity_count,
        scheduled_minutes=summary.scheduled_minutes,
        replayed=draft.replayed,
    )


def approval_receipt(approval: PlanApproval) -> PlanApprovalReceipt:
    """Render one activation as the receipt the approve route returns.

    Args:
        approval: Approved version and the receipt it was read back from.

    Returns:
        The receipt naming both versions, the run and the acknowledgement the commit recorded.
    """
    return PlanApprovalReceipt(
        run_id=approval.receipt.run_id,
        plan_id=approval.receipt.plan_id,
        plan_version=approval.receipt.plan_version,
        previous_version=approval.receipt.previous_version,
        acknowledge_uncovered=approval.receipt.acknowledge_uncovered,
        replayed=approval.replayed,
    )


def revision_result(stored: StoredPlanRevision) -> PlanRevisionResult:
    """Render one stored revision as the result the revision route returns.

    Args:
        stored: Revision and the journey pointer read after the commit, both already scoped.

    Returns:
        The result: the committed version's summary, the engine's own recorded diff, the receipt
        naming both versions and the version the journey still works through.
    """
    receipt = stored.revision.receipt
    return PlanRevisionResult(
        plan=summarise_plan(stored.revision.plan),
        diff=stored.revision.diff,
        receipt=PlanRevisionReceipt(
            receipt_id=receipt.receipt_id,
            plan_id=receipt.plan_id,
            base_version=receipt.base_version,
            revised_version=receipt.revised_version,
            reason=receipt.reason,
        ),
        active_plan_version=stored.active_plan_version,
        replayed=stored.revision.replayed,
    )


def run_status_document(snapshot: RunSnapshot) -> PlanRunStatusDocument:
    """Render one stored run as the allowlisted status document the status route returns.

    Args:
        snapshot: Stored run and its checkpoints, read inside the caller's scope.

    Returns:
        The status document: identity, closed state, counts, last stage, error code, instants and
        the two booleans. The lease holder and every checkpoint payload stay behind — the first is
        operational detail about the process, the second is where the pinned inputs live.
    """
    checkpoint = snapshot.latest_checkpoint
    return PlanRunStatusDocument(
        run_id=snapshot.run_id,
        operation=snapshot.operation,
        status=snapshot.status,
        attempt_count=snapshot.attempt_count,
        stage=None if checkpoint is None else checkpoint.stage,
        checkpoints=len(snapshot.checkpoints),
        error_code=snapshot.error_code,
        started_at=snapshot.started_at,
        finished_at=snapshot.finished_at,
        resumable=not snapshot.is_terminal,
        result_available=snapshot.result_hash is not None,
    )


__all__ = [
    "MAX_REVISION_REASON_LENGTH",
    "PLAN_SURFACE_ATTRIBUTE",
    "PlanActivitiesDocument",
    "PlanActivityEntry",
    "PlanApprovalDecision",
    "PlanApprovalReceipt",
    "PlanCollection",
    "PlanGenerationReceipt",
    "PlanGenerationRequest",
    "PlanRevisionProposal",
    "PlanRevisionReceipt",
    "PlanRevisionRequest",
    "PlanRevisionResult",
    "PlanRunStatusDocument",
    "PlanSurface",
    "PlanVersionRead",
    "PlanVersionSummary",
    "ScheduledPlanActivity",
    "StoredPlanActivities",
    "StoredPlanRevision",
    "StoredPlanVersion",
    "application_plan_surface",
    "approval_receipt",
    "generation_receipt",
    "plan_activities",
    "plan_read",
    "revision_result",
    "run_status_document",
    "summarise_plan",
]
