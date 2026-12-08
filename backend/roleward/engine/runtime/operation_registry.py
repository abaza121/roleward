"""The engine's closed operation catalogue and the one internal operation it registers.

Every operation the engine exposes is registered here by name, together with the strict payload
model that validates its input, the strict result model that validates its output and the handler
that does the work. The facade is the only caller: it looks the name up, validates both models and
builds the envelope, so a handler cannot widen the surface, invent an input field or return an
unvalidated result.

Registration is deliberately not open at import time. `INTERNAL_OPERATIONS` is the whole catalogue
this module itself ships, an unregistered name is a policy rejection (never a `KeyError` and never
a 500), and a duplicate name is refused when the registry is built rather than silently shadowing
an earlier operation.

An application composition adds the operations whose handlers need injected collaborators — a
store, a fixture adapter — without editing this module and without a global registry: it builds one
new registry from this catalogue plus its own triples through `OperationRegistry.with_operations`
and gives that instance to its own `OperationFacade`. `INTERNAL_OPERATIONS` therefore stays exactly
what an import of this module provides, which is what keeps the probe usable from a test with no
database and no adapter.

The analysis surface the I1 application composition registers is named here, once, even though the
catalogue above does not hold it. A name is the one thing a handler module, a registry, a route and
a status document all have to agree on, and five of the seven handlers already spell theirs in their
own module. Stating the closed tuple here gives the composition one import to register from and the
tests one place to compare against, so a handler renamed in its own module cannot silently leave an
operation unreachable: `tests/api/test_i1_analysis_service.py` pins each name to the handler's own
constant.

The I2–I4 surface (plan §7.3, card X.05) follows the same pattern one step further. The sixteen
operations are listed once as an `OperationSpec` — name, strict payload model, strict result model —
and `bind_i2_i4_operations` turns the specs a composition has handlers for into `Operation` triples.
A spec holds no handler because the handler needs collaborators (a store, a gateway, a clock) that
only the application composition owns; the payload and result models live here because they are the
engine boundary every lane codes against, and a lane cannot widen them by registering its own copy.
Binding is closed in both directions: a handler whose name no spec declares is refused, and an
operation with no handler stays unregistered and therefore a `POLICY_REJECTED` rather than a call
that reaches nothing. The result models name authoritative records and derived documents only, so a
provisional model proposal can never be committed as a result, and no payload declares an
identifier or an attempt ordinal for a model to mint: the runtime assigns both.

`describe_contracts` is the probe operation that proves the seam: it takes no input, reads the
versioned contract manifest and returns the schema version with the exported contract names. It
performs no I/O, opens no connection, reads no file and calls no gateway; it is pure data read from
`roleward.engine.contracts`, which is also what makes it safe to expose before any model or storage
adapter exists.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Final, Literal, Self

from pydantic import StringConstraints, model_validator

from roleward.engine.contracts.assessment import (
    Attempt,
    AttemptResponse,
    Evaluation,
    EvaluationReview,
    EvaluationReviewKind,
    EventWatermark,
    NextAction,
    ReadinessReport,
)
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, PlainProse, StrictModel
from roleward.engine.contracts.deletion import DeletionReceipt
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import AssistanceLevel, Evidence, RubricVersion
from roleward.engine.contracts.export import JourneyExport
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    EvaluationId,
    ObjectiveId,
    PlanId,
    ResourceId,
    RubricId,
    RunId,
    SessionId,
    SourceId,
)
from roleward.engine.contracts.notebook import (
    Lesson,
    LessonSourcePack,
    NotebookProse,
    NotebookSelectionRevision,
    RetrievalManifest,
    RetrievalQuery,
    SourcePackRef,
    StudySession,
    TurnIndex,
    TurnText,
    TutorTurn,
)
from roleward.engine.contracts.planning import PlanGenerationResult, PlanVersion
from roleward.engine.contracts.schema_manifest import SCHEMA_EXPORTS
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import PermissionFailure

#: Registered name of the read-only contract description operation.
DESCRIBE_CONTRACTS: Final[str] = "describe_contracts"

#: Registered name of the job-requirement extraction operation (Engine Spec §4.2 `analyse_job`).
ANALYSE_JOB: Final[str] = "analyse_job"

#: Registered name of the candidate claim and experience extraction operation.
ANALYSE_CANDIDATE: Final[str] = "analyse_candidate"

#: Registered name of the reviewed-catalog mention resolution operation.
RESOLVE_ENTITY: Final[str] = "resolve_entity"

#: Registered name of the proposed graph-change validation operation.
VALIDATE_GRAPH_CHANGES: Final[str] = "validate_graph_changes"

#: Registered name of the bounded public-topic research operation.
RESEARCH_TOPIC: Final[str] = "research_topic"

#: Registered name of the review-only knowledge extraction operation.
EXTRACT_KNOWLEDGE: Final[str] = "extract_knowledge"

#: Registered name of the deterministic requirement-to-candidate gap operation.
ANALYSE_GAPS: Final[str] = "analyse_gaps"

#: The closed analysis surface an I1 application composition registers, in registration order.
#:
#: The tuple is the analysis half of the catalogue and deliberately excludes `describe_contracts`,
#: which the instance registry already carries from `INTERNAL_OPERATIONS`. It is data, not a second
#: registry: the composition still registers each triple with `Operation`, so the facade stays the
#: only dispatch path and an unregistered name stays a policy rejection.
ANALYSIS_OPERATIONS: Final[tuple[str, ...]] = (
    ANALYSE_JOB,
    ANALYSE_CANDIDATE,
    RESOLVE_ENTITY,
    VALIDATE_GRAPH_CHANGES,
    RESEARCH_TOPIC,
    EXTRACT_KNOWLEDGE,
    ANALYSE_GAPS,
)

#: Safe text an unregistered operation reports. It names no caller-supplied text and no server
#: state: the name the caller asked for travels separately in the allowlisted `operation` detail.
UNREGISTERED_OPERATION_MESSAGE: Final[str] = "The requested operation is not available."

#: Shape a requested name must have before the rejection may echo it back.
#:
#: A registered name is a lowercase identifier, so anything else cannot name an operation and is
#: dropped rather than restated. The rule keeps the detail to identifiers and codes (D-06) even
#: though the value is the caller's own input. The text form is exported so a telemetry field can
#: carry an operation name under exactly the same grammar instead of restating it.
OPERATION_NAME_RULE: Final[str] = r"^[a-z][a-z0-9_]{0,63}$"
OPERATION_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(OPERATION_NAME_RULE)

#: A handler receives one already-validated request and returns its operation's result model.
#:
#: The facade validated `request.payload` with `Operation.payload_model` before calling, so a
#: handler that reads a field narrows the payload with an `isinstance` check against its own model.
#: Handlers raise `roleward.engine.runtime.errors.RolewardError` subclasses for documented outcomes;
#: the facade owns the envelope, the run identifier and the status.
type OperationHandler = Callable[["OperationRequest"], StrictModel]


@dataclass(frozen=True, slots=True)
class OperationRequest:
    """One validated invocation handed to a handler.

    A plain frozen dataclass, not a contract model: this value never crosses the wire, carries no
    `schema_version` and is never serialised, so it cannot coerce the payload into another model.

    Attributes:
        operation: Registered operation name the caller executed.
        run_id: Envelope run identifier, minted by the injected ID source before the handler runs so
            a handler can record it on an event or a log line.
        scope: Authorisation scope supplied by the runtime as its own argument, never read from the
            payload. A payload carrying an owner or journey field fails validation before arrival.
        payload: The caller's payload already validated by the registered payload model. Its class
            is the operation's own payload model, which is what makes narrowing safe.
        options: The caller's options already validated by the closed
            `roleward.engine.runtime.facade.OperationOptions` model. It has no fields at this
            milestone, so a handler cannot read an option an operation has not declared.
    """

    operation: str
    run_id: RunId
    scope: Scope
    payload: StrictModel
    options: StrictModel


@dataclass(frozen=True, slots=True)
class Operation:
    """One registered operation: its name, its two strict models and its handler.

    Attributes:
        name: Registered operation name; unique within a registry.
        payload_model: Strict model the facade validates the caller's input with. It has no owner or
            journey field, so a scope smuggled into the payload is an unknown field and rejected.
        result_model: Strict model the facade validates the handler's return value with before the
            envelope is built.
        handler: Pure engine function implementing the operation.
    """

    name: str
    payload_model: type[StrictModel]
    result_model: type[StrictModel]
    handler: OperationHandler


class OperationRegistry:
    """Immutable name-to-operation table with one typed, closed rejection path.

    The registry is built once from a frozen tuple, so an operation cannot be added after the
    facade has started serving traffic and two registry instances in one process cannot disagree.
    Looking up an unknown name raises `PermissionFailure` with `POLICY_REJECTED`, which is the D-06
    rejection for a request the operation catalogue refuses: the API maps it to a 422 rather than a
    500, and no caller ever sees a bare `KeyError`.
    """

    def __init__(self, operations: Iterable[Operation]) -> None:
        """Build a registry from a fixed set of operations.

        Args:
            operations: Operations to register; the order is preserved for `names`.

        Raises:
            ValueError: If an operation name is blank or registered twice. Both are programmer
                errors: a duplicate name would silently shadow the earlier operation.
        """
        registered: dict[str, Operation] = {}
        for operation in operations:
            if not operation.name.strip():
                raise ValueError("an operation needs a non-empty registered name")
            if operation.name in registered:
                raise ValueError(f"operation {operation.name!r} is registered twice")
            registered[operation.name] = operation
        self._operations: MappingProxyType[str, Operation] = MappingProxyType(registered)

    def __contains__(self, name: object) -> bool:
        """Report whether a name is registered, without raising.

        Args:
            name: Candidate name; any object is accepted so `in` never raises.

        Returns:
            True when the name is a registered operation.
        """
        return name in self._operations

    def names(self) -> tuple[str, ...]:
        """Return the registered operation names in registration order.

        Returns:
            A tuple of names, suitable for a deterministic catalogue listing.
        """
        return tuple(self._operations)

    def with_operations(self, operations: Iterable[Operation]) -> OperationRegistry:
        """Return a new registry holding this catalogue plus these operations, in order.

        The method is how an application composition registers the operations whose handlers need
        its injected ports (`I1.17`'s intake service is the first). The receiver is unchanged, so
        `INTERNAL_OPERATIONS` remains the catalogue an import of this module provides and a second
        composition cannot widen another caller's surface. Handlers are bound to the composing
        instance, so no global registry and no module-level handler table is involved.

        Args:
            operations: Triples to append after the registered ones; the order is preserved for
                `names`.

        Returns:
            A separate registry. Its names are this catalogue's names followed by the added ones.

        Raises:
            ValueError: If an added operation repeats a name already registered here. A duplicate
                would silently shadow the earlier operation, so it is refused while the registry
                is built rather than when a call happens to reach it.
        """
        return OperationRegistry((*self._operations.values(), *operations))

    def require(self, name: str) -> Operation:
        """Return one registered operation, or raise the typed policy rejection.

        Args:
            name: Registered operation name.

        Returns:
            The registered operation entry.

        Raises:
            PermissionFailure: With `POLICY_REJECTED` when the name is not registered. This is the
                documented outcome for an unknown operation; it is deliberately not a `KeyError`,
                which would surface as an unhandled 500.
        """
        try:
            return self._operations[name]
        except KeyError:
            details = {"operation": name} if OPERATION_NAME_PATTERN.fullmatch(name) else None
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                UNREGISTERED_OPERATION_MESSAGE,
                details=details,
            ) from None


class DescribeContractsPayload(StrictModel):
    """Input of `describe_contracts`: no fields, because the operation reads the manifest only.

    An empty `StrictModel` still rejects unknown fields, so a payload that adds `owner_id`,
    `journey_id` or anything else fails validation before the handler runs. That is the scope rule
    made structural: the operation cannot be told whose data to describe.
    """


class DescribeContractsResult(StrictModel):
    """Output of `describe_contracts`: the contract version and the exported contract names.

    Attributes:
        contract_schema_version: The single wire-contract version this build speaks.
        exported_models: Contract names in `SCHEMA_EXPORTS` order — every model and closed enum the
            committed `schema/v1/` set contains, so a caller can verify it holds the same set.
    """

    contract_schema_version: Literal[1] = CONTRACT_SCHEMA_VERSION
    exported_models: tuple[str, ...]


def describe_contracts(request: OperationRequest) -> DescribeContractsResult:
    """Report the contract schema version and the names in the committed schema manifest.

    The operation is read-only and pure: it reads module data from
    `roleward.engine.contracts.schema_manifest`, opens no connection, reads no fixture, calls no
    gateway and writes nothing, so it can run with no adapter configured at all. It ignores the
    request's scope because the contract set is shared knowledge, identical for every owner.

    Args:
        request: The validated invocation; unused, because the payload carries no input.

    Returns:
        The contract version and the exported contract names in manifest order.
    """
    return DescribeContractsResult(
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        exported_models=tuple(target.__name__ for target in SCHEMA_EXPORTS),
    )


#: The closed catalogue of internal operations this module registers.
#:
#: An operation whose handler needs injected collaborators is registered by the application
#: composition that owns those collaborators, through `with_operations`; it is not added here,
#: because a module-level handler would need module-level state to reach a store or an adapter.
#: Either way the facade, the API and the tests address an operation by name without a second
#: entry point.
INTERNAL_OPERATIONS: Final[OperationRegistry] = OperationRegistry(
    (
        Operation(
            name=DESCRIBE_CONTRACTS,
            payload_model=DescribeContractsPayload,
            result_model=DescribeContractsResult,
            handler=describe_contracts,
        ),
    )
)


# --- The I2–I4 operation catalogue (plan §7.3; card X.05) --------------------------------------
#
# One registered name per operation, then one payload/result pair, then the catalogue that binds
# the two together. The names are constants for the same reason the I1 analysis names are: a
# handler module, a registry, a route and a status document all have to agree on one spelling.

#: Registered name of the plan-draft generation operation.
GENERATE_PLAN: Final[str] = "generate_plan"

#: Registered name of the plan approval operation.
APPROVE_PLAN: Final[str] = "approve_plan"

#: Registered name of the immutable source-pack preparation operation.
PREPARE_SOURCE_PACK: Final[str] = "prepare_source_pack"

#: Registered name of the notebook source-selection operation.
SELECT_NOTEBOOK_SOURCES: Final[str] = "select_notebook_sources"

#: Registered name of the scoped passage-retrieval operation.
RETRIEVE_PASSAGES: Final[str] = "retrieve_passages"

#: Registered name of the lesson materialisation and freeze operation.
MATERIALISE_LESSON: Final[str] = "materialise_lesson"

#: Registered name of the study-session start and resume operation.
START_SESSION: Final[str] = "start_session"

#: Registered name of the tutor-turn operation. It has one validated final result; a provisional
#: streamed answer is a session draft and never a result (ADR-010; plan §7.3).
TUTOR_TURN: Final[str] = "tutor_turn"

#: Registered name of the attempt-submission operation.
SUBMIT_ATTEMPT: Final[str] = "submit_attempt"

#: Registered name of the rubric-bound attempt-assessment operation.
ASSESS_ATTEMPT: Final[str] = "assess_attempt"

#: Registered name of the evaluation review (dispute or correction) operation.
REVIEW_EVALUATION: Final[str] = "review_evaluation"

#: Registered name of the focused next-activity recommendation operation.
GET_NEXT_ACTION: Final[str] = "get_next_action"

#: Registered name of the readiness-report operation.
GET_READINESS: Final[str] = "get_readiness"

#: Registered name of the journey export operation.
EXPORT_JOURNEY: Final[str] = "export_journey"

#: Registered name of the journey deletion operation.
DELETE_JOURNEY: Final[str] = "delete_journey"

#: Registered name of the exposure-recording operation.
RECORD_EXPOSURE: Final[str] = "record_exposure"

#: The closed I2–I4 operation surface plan §7.3 freezes, in registration order.
I2_I4_OPERATIONS: Final[tuple[str, ...]] = (
    GENERATE_PLAN,
    APPROVE_PLAN,
    PREPARE_SOURCE_PACK,
    SELECT_NOTEBOOK_SOURCES,
    RETRIEVE_PASSAGES,
    MATERIALISE_LESSON,
    START_SESSION,
    TUTOR_TURN,
    SUBMIT_ATTEMPT,
    ASSESS_ATTEMPT,
    REVIEW_EVALUATION,
    GET_NEXT_ACTION,
    GET_READINESS,
    EXPORT_JOURNEY,
    DELETE_JOURNEY,
    RECORD_EXPOSURE,
)

#: Shortest accepted replay key, in characters.
#:
#: The transport's `Idempotency-Key` header rule is the same one, restated rather than imported:
#: the engine must not import `roleward.api` (ADR-001), and a shared home would be a contract change
#: nobody scheduled. A key valid for the header therefore validates identically here.
REPLAY_KEY_MIN_LENGTH: Final[int] = 8

#: Longest accepted replay key, in characters.
REPLAY_KEY_MAX_LENGTH: Final[int] = 128

#: Characters a replay key may use: the URL-safe set the idempotency table stores.
REPLAY_KEY_RULE: Final[str] = r"^[A-Za-z0-9._~-]+$"

#: Caller-chosen replay key of one mutating operation, unique per owner, journey and operation.
type ReplayKey = Annotated[
    str,
    StringConstraints(
        min_length=REPLAY_KEY_MIN_LENGTH,
        max_length=REPLAY_KEY_MAX_LENGTH,
        pattern=REPLAY_KEY_RULE,
    ),
]


class GeneratePlanPayload(StrictModel):
    """Input of `generate_plan`: the replay key only.

    The reviewed journey, gap analysis, profile and job records are read from the store inside the
    caller's scope, so the payload cannot name a journey, a source record or a model. Generation
    proposes; it never approves and never mints a record identifier (D-11; PRD US-09).

    Attributes:
        replay_key: Caller-chosen replay key, unique per owner, journey and operation.
    """

    replay_key: ReplayKey


class ApprovePlanPayload(StrictModel):
    """Input of `approve_plan`: the exact plan version the learner reviewed.

    Attributes:
        replay_key: Caller-chosen replay key for this decision.
        plan_id: `plan:<uuid7>` plan being approved.
        plan_version: Exact plan version the learner saw, so the active version is never guessed
            (PRD US-09; IDD §7.2).
        acknowledge_uncovered: True when the learner accepted a valid plan that lists uncovered
            essential objectives. IDD §7.2 allows such a plan to be approved "only when uncovered
            essentials are clearly displayed", so the acceptance is explicit rather than implied.
    """

    replay_key: ReplayKey
    plan_id: PlanId
    plan_version: RecordVersion
    acknowledge_uncovered: bool = False


class PrepareSourcePackPayload(StrictModel):
    """Input of `prepare_source_pack`: the plan version and activity a pack is prepared for.

    LKRES §3 makes one pack a selection for one activity and objective, built against exact
    objective versions, so the payload names the approved plan version rather than trusting a
    client-supplied objective version.

    Attributes:
        replay_key: Caller-chosen replay key for this preparation.
        plan_id: `plan:<uuid7>` approved plan the activity belongs to.
        plan_version: Exact approved plan version, so a later revision cannot be read as covered.
        activity_id: `activity:<uuid7>` activity the pack is prepared for.
    """

    replay_key: ReplayKey
    plan_id: PlanId
    plan_version: RecordVersion
    activity_id: ActivityId


class SelectNotebookSourcesPayload(StrictModel):
    """Input of `select_notebook_sources`: one add-and-exclude revision of the notebook.

    I3.03 writes both halves in one commit with disjoint sets and a new notebook version, so the
    payload refuses a duplicate or contradictory selection before a handler reads it. There is no
    journey field: the scope supplies it, and the notebook belongs to exactly that journey.

    Attributes:
        replay_key: Caller-chosen replay key for this revision.
        plan_id: `plan:<uuid7>` plan the notebook works against.
        plan_version: Exact approved plan version the selection was made under.
        expected_notebook_version: Version the learner last saw, or `None` for the first revision.
            A stale expectation is a `STALE_VERSION` refusal rather than a silent overwrite.
        selected_snapshot_ids: Sources selected after the revision, each once.
        excluded_snapshot_ids: Sources excluded after the revision, each once and disjoint from
            the selected ones (LKRES §6).
        reason: Why the selection changed, one paragraph the learner can read.
    """

    replay_key: ReplayKey
    plan_id: PlanId
    plan_version: RecordVersion
    expected_notebook_version: RecordVersion | None = None
    selected_snapshot_ids: tuple[SourceId, ...] = ()
    excluded_snapshot_ids: tuple[SourceId, ...] = ()
    reason: NotebookProse

    @model_validator(mode="after")
    def _selection_is_an_actual_disjoint_change(self) -> Self:
        """Require one real, non-contradictory selection change.

        Returns:
            The validated payload unchanged.

        Raises:
            ValueError: If a source is listed twice on one side, if a source is both selected and
                excluded, or if the revision changes nothing. The first two would make the stored
                notebook ambiguous; the third would create a version with no decision in it.
        """
        for label, identifiers in (
            ("selects", self.selected_snapshot_ids),
            ("excludes", self.excluded_snapshot_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"a notebook revision {label} each source snapshot once; a repeated ID would "
                    "count one decision twice (LKRES §3)."
                )
        overlap = set(self.selected_snapshot_ids) & set(self.excluded_snapshot_ids)
        if overlap:
            raise ValueError(
                "a notebook revision cannot select and exclude the same source snapshot; LKRES §6 "
                "requires an explicitly deselected source to stay excluded."
            )
        if not (self.selected_snapshot_ids or self.excluded_snapshot_ids):
            raise ValueError(
                "a notebook revision selects or excludes at least one source; I3.03 writes a new "
                "notebook version per selection change, and an empty change would mint a version "
                "that records no decision."
            )
        return self


class RetrievePassagesPayload(StrictModel):
    """Input of `retrieve_passages`: the lesson retrieval is scoped to and the query.

    The retrieval ceiling is a server setting, not a caller field: a caller cannot ask for more
    passages than the server allows, and the ceiling is applied before ranking (LKRES §4; D-15).

    Attributes:
        activity_id: `activity:<uuid7>` activity the retrieval serves.
        lesson_version: Exact lesson version whose pack authorises the retrieval.
        pack: The frozen pack version the lesson reads (LKRES §3).
        query: The retrieval query. It is untrusted text and never becomes a citation.
    """

    activity_id: ActivityId
    lesson_version: RecordVersion
    pack: SourcePackRef
    query: RetrievalQuery


class MaterialiseLessonPayload(StrictModel):
    """Input of `materialise_lesson`: the activity and the frozen pack it reads.

    Attributes:
        replay_key: Caller-chosen replay key for this materialisation.
        activity_id: `activity:<uuid7>` activity the lesson teaches.
        pack: The pack version the lesson must pin (LKRES §3).
        accept_limited_pack: True only when the learner explicitly accepted a `limited` pack. A
            `blocked` pack is never accepted: I3.05 materialises from a `ready` or explicitly
            accepted `limited` pack and from nothing else.
    """

    replay_key: ReplayKey
    activity_id: ActivityId
    pack: SourcePackRef
    accept_limited_pack: bool = False


class StartSessionPayload(StrictModel):
    """Input of `start_session`: the activity and the exact lesson version to resume or start.

    Attributes:
        replay_key: Caller-chosen replay key, so a retried start resumes rather than duplicates.
        activity_id: `activity:<uuid7>` activity the learner is working on.
        lesson_version: Exact lesson version the session works through.
        pack: The pack version the session is allowed to retrieve from (LKRES §3).
    """

    replay_key: ReplayKey
    activity_id: ActivityId
    lesson_version: RecordVersion
    pack: SourcePackRef


class TutorTurnPayload(StrictModel):
    """Input of `tutor_turn`: one learner message in a session, with the turn index it expects.

    The payload is smaller than the committed turn on purpose. It carries no answer, no citation
    and no manifest: those are produced and validated by the runtime, and the model proposal is
    never a result (ADR-010; LKRES §7).

    Attributes:
        replay_key: Caller-chosen replay key for this turn.
        session_id: `session:<uuid7>` session the turn belongs to.
        expected_turn_index: One-based index the learner turn will occupy. The value the session
            currently expects is the last completed turn's index plus one, or 1 before any turn,
            so a concurrent or replayed message is refused rather than interleaved.
        message: The learner's message exactly as submitted; untrusted quoted data to the model.
        requested_assistance: How much help the learner asks the tutor to give. A skip or a
            revealed solution updates assistance metadata, never mastery (IDD §5.3).
    """

    replay_key: ReplayKey
    session_id: SessionId
    expected_turn_index: TurnIndex
    message: TurnText
    requested_assistance: AssistanceLevel = AssistanceLevel.UNASSISTED


class SubmitAttemptPayload(StrictModel):
    """Input of `submit_attempt`: the learner's work, pinned to the frozen lesson and rubric.

    The attempt's identifier and its one-based ordinal are runtime-owned, so the payload cannot
    mint either. The rubric identifier and version are carried because PRD §5 rule 1 makes the
    rubric part of the attempt's immutable provenance and a later rubric version must not judge an
    earlier answer (IDD §7.2).

    Attributes:
        replay_key: Caller-chosen replay key for this submission. The same key with the same text is
            a retry of one attempt; different text under the same key is an `IDEMPOTENCY_CONFLICT`.
        activity_id: `activity:<uuid7>` activity the submission answers.
        session_id: Session it was submitted in, or `None` for an attempt outside a session.
        lesson_version: Exact lesson version the learner worked through.
        rubric_id: `rubric:<slug>` rubric record frozen for the activity (plan §7.1).
        rubric_version: Exact rubric version frozen before submission.
        response: Submitted text: an explanation, pasted code reviewed statically, or an artefact
            reference. It is never executed and never sent to a shell.
        assistance: Assistance the learner received, recorded so an assisted answer stays
            distinguishable from an independent one (Engine Spec §5.3).
    """

    replay_key: ReplayKey
    activity_id: ActivityId
    session_id: SessionId | None = None
    lesson_version: RecordVersion
    rubric_id: RubricId
    rubric_version: RubricVersion
    response: AttemptResponse
    assistance: AssistanceLevel


class AssessAttemptPayload(StrictModel):
    """Input of `assess_attempt`: which saved attempt to judge.

    The rubric and its version are read from the attempt rather than supplied again, so a caller
    cannot re-judge an answer against a different rubric by resubmitting one field.

    Attributes:
        replay_key: Caller-chosen replay key for this assessment.
        attempt_id: `attempt:<uuid7>` saved attempt to judge.
    """

    replay_key: ReplayKey
    attempt_id: AttemptId


class ReviewEvaluationPayload(StrictModel):
    """Input of `review_evaluation`: the learner's dispute or correction.

    Attributes:
        replay_key: Caller-chosen replay key for this review.
        evaluation_id: `evaluation:<uuid7>` evaluation under review.
        kind: Whether the learner disputes the judgement or supplies a correction (I4.04).
        rationale: What the learner says, one paragraph. IDD §5.2 preserves the original; the
            payload cannot delete it.
        material: Whether the review is material enough to send the affected projection to review.
    """

    replay_key: ReplayKey
    evaluation_id: EvaluationId
    kind: EvaluationReviewKind
    rationale: PlainProse
    material: bool


class GetNextActionPayload(StrictModel):
    """Input of `get_next_action`: an optional plan version to answer from.

    Attributes:
        plan_version: Exact approved plan version to recommend from, or `None` for the journey's
            active version. Pinning it lets a caller re-read the recommendation it is looking at.
    """

    plan_version: RecordVersion | None = None


class GetReadinessPayload(StrictModel):
    """Input of `get_readiness`: an optional plan version to report on.

    Attributes:
        plan_version: Exact approved plan version to report on, or `None` for the active version.
    """

    plan_version: RecordVersion | None = None


class ExportJourneyPayload(StrictModel):
    """Input of `export_journey`: the plan version to render, or the active one.

    Attributes:
        replay_key: Caller-chosen replay key for this export.
        plan_version: Exact approved plan version to render, or `None` for the active version.
    """

    replay_key: ReplayKey
    plan_version: RecordVersion | None = None


class DeleteJourneyPayload(StrictModel):
    """Input of `delete_journey`: one confirmed journey deletion at an expected version.

    The journey itself comes from the authorisation scope, never from the payload, and an account
    deletion is a separate operation (I4.09) rather than a flag here.

    Attributes:
        expected_version: Version the learner last saw, so a delete cannot remove a journey that
            changed after the decision (I4.07).
        confirmed: Always true. The route refuses an unconfirmed request before it reaches this
            model, so an unconfirmed deletion is not representable (I4.09).
    """

    expected_version: RecordVersion
    confirmed: Literal[True]


class RecordExposurePayload(StrictModel):
    """Input of `record_exposure`: reading-only exposure to one objective's material.

    D-13 mints evidence only from a judged evaluation or an explicit exposure event, and reading
    completion can at most make a skill `familiar` (IDD §5.2). The payload must name what was
    observed, because an unreferenced exposure is an opinion (IDD §5.1).

    Attributes:
        replay_key: Caller-chosen replay key for this record.
        objective_id: `objective:<slug>` objective the exposure was for.
        source_ids: Sources the learner was exposed to, each once.
        resource_ids: Resources (a lesson, a passage set) the learner was exposed to, each once.
    """

    replay_key: ReplayKey
    objective_id: ObjectiveId
    source_ids: tuple[SourceId, ...] = ()
    resource_ids: tuple[ResourceId, ...] = ()

    @model_validator(mode="after")
    def _exposure_names_what_was_observed(self) -> Self:
        """Require at least one reference and no duplicates.

        Returns:
            The validated payload unchanged.

        Raises:
            ValueError: If neither a source nor a resource is named, or a reference is repeated. An
                exposure that names nothing cannot become evidence (IDD §5.1); a repeated reference
                would count one observation twice.
        """
        if not (self.source_ids or self.resource_ids):
            raise ValueError(
                "an exposure names the source or the resource it observed; IDD §5.1 requires an "
                "evidence record to point at what was observed, and reading completion with no "
                "referent is an opinion."
            )
        for label, identifiers in (
            ("sources", self.source_ids),
            ("resources", self.resource_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"an exposure lists each of its {label} once; a repeated reference would count "
                    "one observation twice."
                )
        return self


class ReviewEvaluationResult(StrictModel):
    """Result of `review_evaluation`: the recorded review and its superseding evaluation.

    Attributes:
        review: The committed dispute or correction.
        superseding_evaluation: The evaluation that replaced the reviewed one when the review
            changed the judgement, or `None` while the review is unresolved. IDD §5.2 preserves
            both evaluations, so this is a second record rather than an edit.
    """

    review: EvaluationReview
    superseding_evaluation: Evaluation | None = None

    @model_validator(mode="after")
    def _superseding_evaluation_judges_the_same_attempt(self) -> Self:
        """Require a replacement evaluation to judge the reviewed attempt.

        Returns:
            The validated result unchanged.

        Raises:
            ValueError: If the replacement judges another attempt, or is the reviewed record
                itself. A review that replaced its subject would erase the history IDD §5.2 keeps.
        """
        replacement = self.superseding_evaluation
        if replacement is None:
            return self
        if replacement.attempt_id != self.review.attempt_id:
            raise ValueError(
                f"the superseding evaluation judges attempt {replacement.attempt_id} but the "
                f"review concerns {self.review.attempt_id}; I4.04 creates a replacement for the "
                "reviewed judgement, not a judgement of another submission."
            )
        if replacement.id == self.review.evaluation_id:
            raise ValueError(
                "a review's superseding evaluation is a different record from the one it reviews; "
                "IDD §5.2 preserves both the original and the revised evaluation."
            )
        return self


class NextActionReport(StrictModel):
    """Result of `get_next_action`: one recommendation pinned to a plan version and watermark.

    Attributes:
        plan_id: `plan:<uuid7>` approved plan the recommendation comes from.
        plan_version: Exact approved plan version it was selected in.
        watermark: Event watermark the recommendation was projected at, so a later rebuild can be
            compared with it (Engine Spec §3.1).
        next_action: The recommended activity, or `None` when nothing in the plan is schedulable
            within the remaining time (IDD §7.3).
    """

    plan_id: PlanId
    plan_version: RecordVersion
    watermark: EventWatermark
    next_action: NextAction | None = None


@dataclass(frozen=True, slots=True)
class OperationSpec:
    """One catalogue entry before a handler is bound: its name and its two strict models.

    Attributes:
        name: Registered operation name; unique within the I2–I4 catalogue.
        payload_model: Strict model the facade validates the caller's input with. It has no owner
            or journey field, so a scope smuggled into the payload is an unknown field.
        result_model: Strict model the facade validates the handler's return value with. It names
            an authoritative record or derived document, never a provisional model proposal.
    """

    name: str
    payload_model: type[StrictModel]
    result_model: type[StrictModel]


def _checked_specs(specs: Sequence[OperationSpec]) -> tuple[OperationSpec, ...]:
    """Verify the catalogue is exactly the closed I2–I4 surface, once each, in plan order.

    Args:
        specs: Candidate catalogue, in intended registration order.

    Returns:
        The same specs as a tuple, after proving they can serve as the catalogue.

    Raises:
        ValueError: If a name is not identifier-shaped, or the names are not exactly
            `I2_I4_OPERATIONS` in order. Both are programmer errors that would otherwise register a
            widened or unreachable surface, so they fail at import rather than at the first call
            that needed the missing entry. A model that is not a `StrictModel` is already a type
            error, because `OperationSpec` types both fields as `type[StrictModel]`.
    """
    for spec in specs:
        if OPERATION_NAME_PATTERN.fullmatch(spec.name) is None:
            raise ValueError(f"operation name {spec.name!r} is not identifier-shaped")
    if tuple(spec.name for spec in specs) != I2_I4_OPERATIONS:
        raise ValueError(
            "the I2–I4 catalogue must name every plan §7.3 operation exactly once, in plan order"
        )
    return tuple(specs)


#: The closed I2–I4 catalogue: one entry per registered operation, with no handler yet.
#:
#: A composition turns the entries it has handlers for into `Operation` triples through
#: `bind_i2_i4_operations`. Keeping the handler out of the spec is what lets this module own the
#: boundary models while the application owns the collaborators.
I2_I4_OPERATION_SPECS: Final[tuple[OperationSpec, ...]] = _checked_specs(
    (
        OperationSpec(GENERATE_PLAN, GeneratePlanPayload, PlanGenerationResult),
        OperationSpec(APPROVE_PLAN, ApprovePlanPayload, PlanVersion),
        OperationSpec(PREPARE_SOURCE_PACK, PrepareSourcePackPayload, LessonSourcePack),
        OperationSpec(
            SELECT_NOTEBOOK_SOURCES, SelectNotebookSourcesPayload, NotebookSelectionRevision
        ),
        OperationSpec(RETRIEVE_PASSAGES, RetrievePassagesPayload, RetrievalManifest),
        OperationSpec(MATERIALISE_LESSON, MaterialiseLessonPayload, Lesson),
        OperationSpec(START_SESSION, StartSessionPayload, StudySession),
        OperationSpec(TUTOR_TURN, TutorTurnPayload, TutorTurn),
        OperationSpec(SUBMIT_ATTEMPT, SubmitAttemptPayload, Attempt),
        OperationSpec(ASSESS_ATTEMPT, AssessAttemptPayload, Evaluation),
        OperationSpec(REVIEW_EVALUATION, ReviewEvaluationPayload, ReviewEvaluationResult),
        OperationSpec(GET_NEXT_ACTION, GetNextActionPayload, NextActionReport),
        OperationSpec(GET_READINESS, GetReadinessPayload, ReadinessReport),
        OperationSpec(EXPORT_JOURNEY, ExportJourneyPayload, JourneyExport),
        OperationSpec(DELETE_JOURNEY, DeleteJourneyPayload, DeletionReceipt),
        OperationSpec(RECORD_EXPOSURE, RecordExposurePayload, Evidence),
    )
)


def bind_i2_i4_operations(handlers: Mapping[str, OperationHandler]) -> tuple[Operation, ...]:
    """Bind one handler per catalogue entry that has one, in catalogue order.

    Partial binding is deliberate: the catalogue ships before every vertical exists, so a
    composition can serve the entries it has handlers for and leave the rest unregistered. An
    unregistered name stays a `POLICY_REJECTED`, which is the visible gap the transport card closes
    rather than a route that reaches nothing.

    Args:
        handlers: Handler per registered name. A name no catalogue entry declares is refused.

    Returns:
        One `Operation` per handler, in catalogue order, ready for
        `OperationRegistry.with_operations`.

    Raises:
        ValueError: If a supplied name is not in the catalogue. Registering it would widen the
            surface beyond plan §7.3, and silently ignoring it would leave a handler unreachable.
    """
    unknown = sorted(set(handlers) - set(I2_I4_OPERATIONS))
    if unknown:
        raise ValueError(
            f"no I2–I4 catalogue entry declares {', '.join(repr(name) for name in unknown)}"
        )
    return tuple(
        Operation(
            name=spec.name,
            payload_model=spec.payload_model,
            result_model=spec.result_model,
            handler=handlers[spec.name],
        )
        for spec in I2_I4_OPERATION_SPECS
        if spec.name in handlers
    )
