"""Mint scoped evidence from accepted evaluations, project one skill state, and review a judgement.

IDD §5.2 keeps the five public skill states and the deterministic projection rule apart from the
assessment vocabulary, and Engine Spec §5.4 publishes the rule set this module implements. Four
things happen here, and nothing else does.

**Evidence is minted, never inferred.** `mint_evaluation_evidence` turns one committed `Evaluation`
into one `Evidence` record per required objective of the activity it judged, at one stated scope.
Each record carries the method I4.01 derives from the stored answer (`submission_method`), the
assistance the attempt recorded, the demonstration tier those two fields earn
(`demonstration_tier_for`), the rubric version the judgement was made under, the attempt it came
from and the scope the claim is limited to (IDD §5.1). Evidence is minted from an *accepted*
evaluation only: a judgement whose aggregate is `insufficient_evidence` decided nothing about the
skill, so it mints no record at all (`evaluation_claim_direction` returns `None`), and a refused
proposal never became an evaluation in the first place. A replay of the same accepted evaluation
reuses the records the attempt already minted (`record_evaluation_evidence`) instead of writing a
second one.

**Observations are suspected only.** `mint_observations` has no status parameter, so a single answer
cannot confirm its own suspicion: every record it builds is `suspected`, rests on the attempt and,
when the evaluation was accepted, the evidence minted beside it (IDD §5.3).

**The projection is a fold.** `build_skill_state` folds the accepted evidence of one skill at one
scope into the IDD §5.2 state, purely: no clock, no store, no model, no arithmetic over scores. The
truth table it implements, weakest first:

============================  ==============================================================
State                         Rule
============================  ==============================================================
`not_assessed`                No accepted evidence supports the skill at this scope.
`familiar`                    Only documented or self-reported exposure supports it: a CV
                              export, a candidate correction, an external artefact link or a
                              reading/lesson completion.
`practising`                  Judged practice that is not demonstration: an unlabelled
                              assisted answer, a partial result, a failed attempt, or a
                              demonstrated objective while another required objective is
                              still missing.
`demonstrated`                Every required objective at this scope is demonstrated by
                              accepted evidence from a judged method whose published
                              aggregate is `met` and which `can_support_demonstration` admits
                              — unassisted, or hints-assisted and labelled
                              `assisted_validated` (ADR-017 decision 3) — with no material
                              conflict.
`needs_review`                Material disagreement: an accepted evaluation contradicting an
                              established demonstration, or a live suspected/confirmed
                              misconception observation about a demonstrated skill.
============================  ==============================================================

A later independent result supersedes an earlier failure
----------------------------------------------------------
An earlier judged `not_met` and a later independent, unassisted `met` are observations of one
objective at different times, not two claims about the same moment: the learner sat an attempt,
failed it, practised and then passed a new one. The fold therefore compares each judged failure
with the demonstrations of its objective. A demonstration observed strictly later, from another
attempt, replaces the failure for this projection, so the fold can reach `demonstrated` without
averaging and without deleting anything: the failed attempt, its judgement and its evidence stay
stored and readable, and the failure keeps contributing assessed practice when nothing demonstrates
(IDD §5.2 rows 3 and 4; US-01's core loop). A second judgement of the *same* attempt is still two
claims about one answer at one time, and a failure that comes after the latest demonstration is
still something this scope cannot answer, so both stay material and send the projection to
`needs_review`. Only a judged `not_met` record is replaced this way: the self-reported contradiction
a material review raises needs the explicit resolution (`resolve_evaluation_review`) to withdraw
it, so a learner's dispute is never outvoted by a later assessment behind their back.

**A review argues, an explicit resolution decides.** `review_evaluation` records a learner's
dispute or correction beside the judgement it concerns and folds the affected projections again: the
words and the review's key become one observation record, a *material* review raises one
self-reported contradicting record per judged objective (`dispute_evidence`), and the fold then
decides whether that contradiction is material to *this* state. `resolve_evaluation_review` is the
one superseding event and is never implicit: it requires a later, unassisted attempt of the same
activity whose own judgement published `met`, names that judgement as the authority that replaced
the reviewed one, and withdraws the contradiction the review raised. The original attempt, the
original judgement and the version-1 review note all stay stored and readable by version, so a
review never rewrites history and never grants mastery from a self-report.

Two rules keep the table honest. A completion is exposure, never mastery: `METHOD_CEILINGS` is the
published cap each evidence method can support, and only a judged method whose evaluation published
`met` **and** which `can_support_demonstration` accepts can lift its cap to `demonstrated`. And an
assisted answer is never independent mastery: IDD §5.2 and Engine Spec §5.3 forbid reading hints, a
direct solution or unrecorded assistance as unassisted work, so the one assisted success the table
admits is the labelled `assisted_validated` tier of a hints-assisted attempt whose every required
criterion was met (ADR-017 decision 3). A direct solution, an unrecorded level and a partial verdict
all stay practice, and the labelled record never widens the scope it was recorded at.

No averaging
------------
The state is a fold over a set, not a mean of scores: each objective's state is the strongest state
its supporting evidence can establish (`SUPPORT_LADDER`), the scope state is the strongest objective
state, and a contradiction is a conflict rather than a subtraction. The payload carries no numeric
field besides the contract version and the watermark. A weaker later attempt therefore cannot move a
demonstrated state — it contributes practice the demonstration already outranks — and cannot raise a
practising state either, because only a `met`, judged record the policy gate admits can establish
demonstration — unassisted or a labelled assisted pass (ADR-017 decision 3). It is not
silently averaged away: Engine Spec §5.4 keeps the weak attempt as history, and a contradiction on a
required criterion still sends the projection to review.

Conflict is review, never a winner
----------------------------------
`needs_review` is the one state produced by disagreement rather than by strength. A contradicting
accepted evaluation (`not_met`) that lands on an objective the scope already demonstrates — and that
no later demonstration superseded — or a live `suspected`/`confirmed`
`possible_misconception` observation about a demonstrated skill, names its parties in
`conflict_evidence_ids` and `conflict_observation_ids` while `evidence_ids` keeps the supporting
records. Only a demonstration can be contradicted: a failed attempt beside practice is a
weak response rather than a conflict (IDD §5.2 row 4), and it stays practice at that objective.
Neither side of a review is deleted, replaced or outvoted, which is why the projection can be
reviewed instead of trusted. A `resolved` or `superseded` observation no longer conflicts, and a
retired review note also withdraws the self-reported contradiction it raised (`retracted_evidence`),
which is how an explicit resolution returns the projection to the state the surviving evidence
justifies (IDD §5.3; Engine Spec §5.4) without rewriting the history that produced it.

Watermark, persistence and rebuild
----------------------------------
The `projections` table stores one derived row per `(owner, journey, kind, key)` with the event
watermark it was built through, its payload and a content hash (migration 0005; plan §7.2).
`SkillStateProjection.watermark` is the `events.event_seq` head the fold's records were read at; the
journal does not yet record an `evaluation_accepted` milestone outside this card's scope, so a
per-record sequence does not exist and the projection stamps the head of the read that produced its
inputs instead of inventing one. `SkillStateProjection.content_hash` is the SHA-256 of the payload's
own canonical bytes, so the same records rebuild the same bytes and a changed payload cannot be
served under an unchanged hash.

`SkillProjectionStore` is the port X.10 implements over SQLite (`roleward.adapters.persistence.
projections`): the accepted evidence and observations of one scope together with the watermark they
were read at, one stored row read, and one idempotent store. `project_skill_state` folds what the
store read and writes the row when its content changed; `rebuild_skill_state` folds the same records
without consulting the stored row. The port makes a rebuild equal the incremental projection at the
same watermark, and an identical content hash is no write at all, so a replay produces no second
evidence record and no projection version.

What this module does not do
----------------------------
It writes no SQL, opens no connection, mints no identifier of its own, calls no model and reads no
clock beyond the one its caller injects. It does not decide readiness, coverage, next actions or
exports (I4.05 owns those derived views), does not re-judge the disputed answer (a re-assessment is
I4.02's, and a review raises no second judgement of the same text), and does not mark an observation
confirmed.

A review has no identifier and no record type of its own (D-04 defines no `review:` prefix), so it
is carried by the two registered records that can hold it honestly: one `Observation` per reviewed
skill, whose `applicability` is the canonical review key from
`roleward.engine.runtime.assessment`, and — when the learner claims it is material — one
`candidate_correction` `Evidence` record per judged objective. The registered
`ReviewEvaluationPayload` carries a replay key that this module validates but does not consume: the
review is keyed by the
judgement it reviews plus its kind, so a replay is recognised by its own records, and binding the
transport's `Idempotency-Key` header to a receipt stays the mounting card's job (X.10), exactly as
the assessment replay guard does.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final, Protocol, Self

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from roleward.engine.contracts.assessment import (
    Attempt,
    Evaluation,
    EvaluationReview,
    EvaluationReviewKind,
    EventWatermark,
    Observation,
    ObservationKind,
    ObservationProposal,
    ObservationStatus,
    ProjectionState,
)
from roleward.engine.contracts.base import PolicyVersion, StrictModel
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome, SkillState
from roleward.engine.contracts.evidence import (
    ASSISTED_TIER_ASSISTANCE,
    DEMONSTRATION_METHODS,
    EVIDENCE_POLICY_VERSION,
    DemonstrationTier,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
    EvidenceScope,
    can_support_demonstration,
)
from roleward.engine.contracts.ids import (
    AttemptId,
    EvaluationId,
    EvidenceId,
    ObjectiveId,
    ObservationId,
    SkillId,
)
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordStore,
    RecordType,
    StoredRecord,
    payload_content_hash,
)
from roleward.engine.runtime.assessment import (
    REVIEW_NOTE_KIND,
    AttemptStore,
    ReviewNoteKey,
    attempt_can_demonstrate,
    dispute_evidence,
    review_note_applicability,
    review_note_key,
    submission_method,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.operation_registry import (
    REVIEW_EVALUATION,
    ReviewEvaluationPayload,
    ReviewEvaluationResult,
)

#: Value the `projections.kind` column holds for a skill-state projection (migration 0005).
#:
#: The migration names the family without freezing a CHECK constraint, so the closed vocabulary
#: lives in the engine: the adapter imports this constant rather than spelling the string twice.
SKILL_STATE_PROJECTION_KIND: Final[str] = "skill_state"

#: Watermark of a projection folded from a scope with no journal event yet (migration 0005).
#:
#: Zero is a legitimate empty journal rather than a missing value, so an empty scope still produces
#: a stored projection whose watermark is a real claim instead of `NULL`.
EMPTY_WATERMARK: Final[int] = 0

#: Strongest state one supporting evidence record can establish, by its method (IDD §5.1).
#:
#: This is the published ceiling that makes "completion is not mastery" structural rather than a
#: branch: a documented claim, a self-report, an unassessed artefact link and a reading/lesson
#: completion can state familiarity only, while the three judged methods (written explanation,
#: pasted code, objective test or human review) can support practice. Only `build_skill_state`'s
#: demonstration rule lifts a judged record past its ceiling, and only for an evaluation that
#: published `met` on independent evidence. The mapping is total over `EvidenceMethod` and a test
#: pins that, so a new method cannot be added without stating its ceiling.
METHOD_CEILINGS: Final[Mapping[EvidenceMethod, SkillState]] = MappingProxyType(
    {
        EvidenceMethod.CV_LINKEDIN_EXPORT: SkillState.FAMILIAR,
        EvidenceMethod.CANDIDATE_CORRECTION: SkillState.FAMILIAR,
        EvidenceMethod.EXTERNAL_ARTEFACT_LINK: SkillState.FAMILIAR,
        EvidenceMethod.READING_OR_LESSON_COMPLETION: SkillState.FAMILIAR,
        EvidenceMethod.WRITTEN_EXPLANATION: SkillState.PRACTISING,
        EvidenceMethod.PASTED_CODE: SkillState.PRACTISING,
        EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW: SkillState.PRACTISING,
    }
)

#: Order of supporting states, weakest first. `needs_review` is deliberately absent: it is produced
#: by disagreement, never by strength, so it can never be the maximum of two supports.
SUPPORT_LADDER: Final[tuple[SkillState, ...]] = (
    SkillState.NOT_ASSESSED,
    SkillState.FAMILIAR,
    SkillState.PRACTISING,
    SkillState.DEMONSTRATED,
)

#: Observation statuses that still claim something about the learner (IDD §5.3).
#:
#: A `resolved` or `superseded` observation is history and contributes nothing, which is how a
#: later adequate answer lifts review without rewriting the record that triggered it.
LIVE_OBSERVATION_STATUSES: Final[frozenset[ObservationStatus]] = frozenset(
    {ObservationStatus.SUSPECTED, ObservationStatus.CONFIRMED}
)

#: Aggregates that decide the skill one way or the other; `insufficient_evidence` is absent because
#: it decided nothing and therefore mints nothing (IDD §5.2 "never promotes a skill").
SUPPORTING_AGGREGATES: Final[frozenset[RubricOutcome]] = frozenset(
    {RubricOutcome.MET, RubricOutcome.PARTIALLY_MET}
)

#: Aggregates that argue against the claim a supporting record would make.
CONTRADICTING_AGGREGATES: Final[frozenset[RubricOutcome]] = frozenset({RubricOutcome.NOT_MET})

#: First version of a review note, the version a learner's first review is written at.
FIRST_REVIEW_VERSION: Final[int] = 1

#: Review-note status a newly filed review carries: one unresolved signal, never a trait (IDD §5.3).
UNRESOLVED_REVIEW_STATUS: Final[ObservationStatus] = ObservationStatus.SUSPECTED

#: Review-note status an explicit resolution writes: a later adequate answer resolved the review.
RESOLVED_REVIEW_STATUS: Final[ObservationStatus] = ObservationStatus.RESOLVED

#: Adapter proving a minted identifier is a D-04 `evidence:<uuid7>` value.
_EVIDENCE_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(EvidenceId)

#: Adapter proving a minted identifier is a D-04 `observation:<uuid7>` value.
_OBSERVATION_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(ObservationId)

#: Adapter proving a named identifier is a D-04 `evaluation:<uuid7>` value.
_EVALUATION_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(EvaluationId)

#: Adapter proving a named identifier is a D-04 `attempt:<uuid7>` value.
_ATTEMPT_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(AttemptId)


@dataclass(frozen=True, slots=True)
class AcceptedEvidence:
    """One accepted evidence record and the aggregate of the evaluation that minted it.

    The record alone cannot say how strong its support is: `claimed` carries the direction and the
    method, while whether the required criteria were met is the evaluation's published aggregate.
    Both are authoritative-record facts, so a rebuild joins each evidence record to the evaluation
    of the attempt it names and reaches the same fold input (Engine Spec §5.4 "rebuild only from
    non-retracted, non-superseded evidence").

    Attributes:
        evidence: Accepted evidence record, already scoped and immutable.
        aggregate: Aggregate `RubricOutcome` of the evaluation that minted the record, or `None`
            for evidence that did not come from an evaluation, for example a reviewed correction.
    """

    evidence: Evidence
    aggregate: RubricOutcome | None = None


@dataclass(frozen=True, slots=True)
class ProjectionRecords:
    """The accepted records one skill-scope projection folds, and the watermark they were read at.

    A store returns this from one read transaction: the watermark is the scope's `events.event_seq`
    head, and every record in `evidence` and `observations` was committed at or below it. Keeping
    the two together is what lets the projection claim the watermark it was actually built through.

    Attributes:
        watermark: `events.event_seq` head the records were read at; zero for an empty journal.
        evidence: Accepted evidence of the projected skill at the projected scope.
        observations: Observations about the projected skill, whatever their status; the fold
            decides what a status and a kind are worth.
    """

    watermark: EventWatermark
    evidence: tuple[AcceptedEvidence, ...]
    observations: tuple[Observation, ...] = ()


class SkillStateProjection(StrictModel):
    """One stored skill-state projection: the IDD §5.2 state at one scope, with its parties.

    Engine Spec §3.1 makes a projection derived data — "event watermark, policy version, relevant
    record versions, coverage and supporting evidence IDs" — so this payload names the watermark and
    policy it was computed under, the evidence supporting its state, and the required objectives it
    still cannot demonstrate. It carries no owner or journey: authorisation scope is runtime-owned
    and the row's own key is written from the caller's `Scope`, never from payload JSON.

    The contract's `SkillProjection` is the *reporting* shape for a shell or readiness read, which
    spells an unsupported skill `unknown`; this payload is the evidence-layer state the IDD §5.2
    truth table names, and `reported_state` is the one mapping between them. A projection that
    reports `not_assessed` therefore renders as `unknown` to a learner, and a projection that names
    its missing objectives cannot lose them on the way to a report.

    Attributes:
        skill_id: Canonical skill the projection reports.
        state: IDD §5.2 state; `needs_review` when material conflict prevents a reliable conclusion.
        scope: Stated scope of the claim; IDD §5.2 allows `demonstrated` only at a stated scope.
        policy_version: Evidence policy the fold was computed under (plan §5 independent versions).
        watermark: `events.event_seq` head the folded records were read at.
        required_objective_ids: Objectives that must all be demonstrated at this scope, each once.
        demonstrated_objective_ids: Required objectives an accepted, independent, judged record
            demonstrated; empty while nothing is demonstrated.
        missing_objective_ids: Required objectives without a demonstration, each once. It is the
            complement of `demonstrated_objective_ids` inside `required_objective_ids`, so the
            projection names exactly what is still missing (I4.03 acceptance 4).
        evidence_ids: Supporting records the state rests on, each once. `demonstrated` reports only
            the records that establish the demonstration, so adding weaker practice cannot change
            the supporting set a learner sees; a review's contradicting party is named in
            `conflict_evidence_ids` instead, because it argues against the state, not for it.
        conflict_evidence_ids: Contradicting records that caused `needs_review`, each once.
        conflict_observation_ids: Live misconception observations that caused `needs_review`.
    """

    skill_id: SkillId
    state: SkillState
    scope: EvidenceScope
    policy_version: PolicyVersion
    watermark: EventWatermark
    required_objective_ids: tuple[ObjectiveId, ...] = Field(min_length=1)
    demonstrated_objective_ids: tuple[ObjectiveId, ...] = ()
    missing_objective_ids: tuple[ObjectiveId, ...] = ()
    evidence_ids: tuple[EvidenceId, ...] = ()
    conflict_evidence_ids: tuple[EvidenceId, ...] = ()
    conflict_observation_ids: tuple[ObservationId, ...] = ()

    @model_validator(mode="after")
    def _names_each_record_once(self) -> Self:
        """Require every identifier tuple to be ordered, duplicate-free and disjoint.

        Returns:
            The validated projection unchanged.

        Raises:
            ValueError: If an objective or evidence identifier repeats, or if one identifier is
                carried by two fields: a record counted twice would describe a state the evidence
                does not support. Sorted tuples are also what makes two folds of one record set
                hash equal whatever order their inputs arrived in.
        """
        for label, identifiers in (
            ("required objective", self.required_objective_ids),
            ("demonstrated objective", self.demonstrated_objective_ids),
            ("missing objective", self.missing_objective_ids),
            ("evidence", self.evidence_ids),
            ("conflicting evidence", self.conflict_evidence_ids),
            ("conflicting observation", self.conflict_observation_ids),
        ):
            if list(identifiers) != sorted(set(identifiers)):
                raise ValueError(
                    f"a projection names each {label} record once, in identifier order; a repeated "
                    f"or unordered {label} list would make a projection depend on input order."
                )
        spread = (
            set(self.required_objective_ids),
            set(self.demonstrated_objective_ids),
            set(self.missing_objective_ids),
        )
        if spread[0] != spread[1] | spread[2] or spread[1] & spread[2]:
            raise ValueError(
                f"skill {self.skill_id} must split its required objectives into demonstrated and "
                "missing ones exactly once; I4.03 names what is missing without restating a met "
                "objective as missing."
            )
        if set(self.evidence_ids) & (
            set(self.conflict_evidence_ids) | set(self.conflict_observation_ids)
        ):
            raise ValueError(
                f"skill {self.skill_id} lists one record as both supporting and conflicting; a "
                "record argues for one side, and a projection that used it twice would describe a "
                "state the evidence does not support."
            )
        return self

    @model_validator(mode="after")
    def _state_matches_its_parties(self) -> Self:
        """Require the reported state to agree with the records it carries.

        Returns:
            The validated projection unchanged.

        Raises:
            ValueError: If `demonstrated` lacks full coverage or evidence, if `not_assessed` claims
                an objective or evidence, if `needs_review` names no conflicting party, or if
                `practising`/`familiar` claims every required objective is demonstrated. Each case
                is a projection contradicting its own truth table (IDD §5.2; T19, T20).
        """
        all_required = set(self.demonstrated_objective_ids) == set(self.required_objective_ids)
        if self.state is SkillState.DEMONSTRATED:
            if not all_required or self.missing_objective_ids:
                raise ValueError(
                    f"skill {self.skill_id} is projected as demonstrated without every required "
                    "objective at this scope; IDD §5.2 requires all of them, and the projection "
                    "must name the objective it cannot show instead of claiming the state."
                )
            if not self.evidence_ids:
                raise ValueError(
                    f"skill {self.skill_id} is projected as demonstrated with no supporting "
                    "evidence; IDD §5.2 requires accepted evidence and T19 forbids a promotion "
                    "from completion alone."
                )
        if self.state is SkillState.NOT_ASSESSED and (
            self.evidence_ids or self.demonstrated_objective_ids or self.conflict_evidence_ids
        ):
            raise ValueError(
                f"skill {self.skill_id} is projected as not assessed while naming evidence; "
                "IDD §5.1 treats an unsupported skill as unknown, so a projection that claims "
                "both is contradicting itself."
            )
        if self.state is SkillState.NEEDS_REVIEW and not (
            self.conflict_evidence_ids or self.conflict_observation_ids
        ):
            raise ValueError(
                f"skill {self.skill_id} is projected as needing review without naming the "
                "disagreement; IDD §5.2 row 5 sends a state to review because of specific "
                "conflicting evidence, and a review that says nothing cannot be reviewed."
            )
        if self.state in {SkillState.PRACTISING, SkillState.FAMILIAR} and all_required:
            raise ValueError(
                f"skill {self.skill_id} is projected as {self.state.value} while every required "
                "objective is demonstrated; IDD §5.2 reserves demonstrated for exactly that case, "
                "so the weaker state would misstate the evidence."
            )
        return self

    def as_state(self) -> dict[str, object]:
        """Return the projection as the JSON-shaped payload the hash and the row carry.

        Returns:
            The validated model dump in JSON mode: tuples become lists, enums become their values
            and nothing but JSON primitives remains, so the same fold encodes the same bytes.
        """
        return self.model_dump(mode="json")

    @property
    def content_hash(self) -> str:
        """Return the SHA-256 of this projection's canonical payload bytes.

        Returns:
            Sixty-four lowercase hexadecimal characters. Two folds of the same record set at the
            same watermark return the same value, which is the rebuild identity I4.03 proves; a
            changed payload cannot keep an unchanged hash.
        """
        return payload_content_hash(self.as_state())

    @property
    def reported_state(self) -> ProjectionState:
        """Return the reporting vocabulary's value for this projection's state.

        Returns:
            `ProjectionState.for_skill_state(self.state)`: `not_assessed` is reported as `unknown`,
            and the other four states keep their name. The mapping lives in the contract so a
            report and this projection cannot drift apart.
        """
        return ProjectionState.for_skill_state(self.state)


@dataclass(frozen=True, slots=True)
class StoredProjection:
    """One stored skill-state row, as the projection port reads it back.

    Attributes:
        projection: Decoded payload; its content hash was re-verified against the stored value.
        content_hash: Stored SHA-256 of the canonical payload bytes.
        updated_at: Instant the row was last written, timezone-aware.
    """

    projection: SkillStateProjection
    content_hash: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ProjectionWrite:
    """Outcome of storing one projection.

    Attributes:
        stored: The row now visible for the key, whether it was written or already matched.
        written: True when this call inserted or replaced the row; False when the stored projection
            already had this payload, which is what "a replay produces no projection version" means.
    """

    stored: StoredProjection
    written: bool


class SkillProjectionStore(Protocol):
    """The scoped reads and one idempotent write behind a skill-state projection (X.10: SQLite).

    The protocol lives in the engine so the runtime holds no SQL: `roleward.adapters.persistence.
    projections` implements it over the frozen `projections` table, and a test fake implements the
    same three methods. Every method takes the caller's `Scope` first and applies it inside the read
    or write, and every one of them refuses an owner-scoped `Scope`, because a projection belongs to
    a journey (the table's `journey_id` is `NOT NULL`).
    """

    def projection_records(
        self, scope: Scope, skill_id: SkillId, projection_scope: EvidenceScope
    ) -> ProjectionRecords:
        """Read one skill's accepted records at one scope, with the watermark they were read at.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads nothing.
            skill_id: Canonical skill whose evidence and observations are folded.
            projection_scope: Stated scope of the claim; evidence at another scope is not read.

        Returns:
            The watermark and the fold inputs, read in one transaction so the watermark covers
            exactly the records returned.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If a stored record no longer decodes as its contract.
        """
        ...

    def stored_projection(
        self, scope: Scope, skill_id: SkillId, projection_scope: EvidenceScope
    ) -> StoredProjection | None:
        """Read the projection filed for one skill at one scope, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey is denied like a missing one.
            skill_id: Canonical skill the projection reports.
            projection_scope: Stated scope of the claim.

        Returns:
            The stored projection with its hash and update instant, or `None` when this scope holds
            no projection for the key.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored payload no longer matches its contract or its
                content hash.
        """
        ...

    def store_projection(
        self, scope: Scope, projection: SkillStateProjection, *, stored_at: datetime
    ) -> ProjectionWrite:
        """File one projection under its skill and scope, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            projection: The folded projection; its own fields are the row's watermark and payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The stored row and whether this call wrote it. An existing row with an identical
            content hash is returned unchanged, so a replay adds no projection version.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` if the stored row's watermark is newer than the
                projection's; a derived row never moves back to an older journal head.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        ...


def evaluation_claim_direction(evaluation: Evaluation) -> EvidenceClaimDirection | None:
    """Decide which way one committed evaluation argues, or that it decided nothing.

    Pure and total over the closed `RubricOutcome`. IDD §5.2's table lets a met or partially met
    judgement support a claim and a failed one contradict it; `insufficient_evidence` is neither, so
    an evaluation that could not judge the work mints no evidence at all (IDD §5.2 "never promotes a
    skill"; I4.03 "a rejected or unaccepted evaluation mints nothing").

    Args:
        evaluation: Committed evaluation, already validated against its rubric.

    Returns:
        `SUPPORTS` for `met` and `partially_met`, `CONTRADICTS` for `not_met`, and `None` for
        `insufficient_evidence`, which is not an accepted judgement of the skill.
    """
    if evaluation.aggregate in SUPPORTING_AGGREGATES:
        return EvidenceClaimDirection.SUPPORTS
    if evaluation.aggregate in CONTRADICTING_AGGREGATES:
        return EvidenceClaimDirection.CONTRADICTS
    return None


def demonstration_tier_for(
    evaluation: Evaluation,
    attempt: Attempt,
    *,
    method: EvidenceMethod,
    direction: EvidenceClaimDirection,
) -> DemonstrationTier:
    """Decide which demonstration claim one accepted evaluation's record may carry.

    ADR-017 decision 3 adds exactly one assisted route to `demonstrated`, and this is the only place
    the runtime decides which accepted evaluations earn it. The conditions are read, never
    recomputed: the aggregate is the evaluation's published verdict, which
    `aggregate_criterion_results` already computed from the frozen rubric, so the required-criterion
    rule is asked once and nowhere restated. The other three conditions are the ones the record's
    own validator and `can_support_demonstration` already publish — hints rather than a direct
    solution, a supporting direction, and a method a rubric can judge — and they are read from the
    same published constants rather than copied, so a record this function labels can never be one
    the contract refuses.

    Args:
        evaluation: Committed evaluation of `attempt`, carrying its published aggregate.
        attempt: The immutable attempt the evaluation judged, carrying its recorded assistance.
        method: Method the runtime derived from the attempt's stored answer (I4.01).
        direction: Claim direction `evaluation_claim_direction` published for the evaluation.

    Returns:
        `ASSISTED_VALIDATED` only for a hints-assisted attempt whose evaluation published `met` in
        the supporting direction on a judged method; `INDEPENDENT` in every other case, which is the
        tier a record keeps when it claims nothing extra.
    """
    # The tier is one conjunction, so a partial verdict, a contradicting direction, a direct
    # solution and an unjudgeable method each fall through to the stronger, default claim.
    if (
        evaluation.aggregate is RubricOutcome.MET
        and direction is EvidenceClaimDirection.SUPPORTS
        and attempt.assistance is ASSISTED_TIER_ASSISTANCE
        and method in DEMONSTRATION_METHODS
    ):
        return DemonstrationTier.ASSISTED_VALIDATED
    return DemonstrationTier.INDEPENDENT


def mint_evidence(
    *,
    evaluation: Evaluation,
    attempt: Attempt,
    objective: LearningObjective,
    projection_scope: EvidenceScope,
    evidence_id: EvidenceId,
) -> Evidence | None:
    """Mint the one evidence record an accepted evaluation contributes to one objective.

    The record is provenance, not a verdict: the method is I4.01's derivation from the stored
    answer, the assistance is the level the attempt recorded, the demonstration tier is what those
    fields and the published aggregate earn (`demonstration_tier_for`), the rubric version is the
    one the judgement was made under, and the attempt is named so a reviewer reaches the exact text
    the evidence came from (IDD §5.1). The caller supplies the identifier so this function stays
    pure: no factory, clock or store is called here.

    Args:
        evaluation: Committed evaluation of `attempt`.
        attempt: The immutable attempt the evaluation judged.
        objective: Required objective of the activity; its target must be a canonical skill.
        projection_scope: Stated scope the evidence is limited to (IDD §5.2).
        evidence_id: Identifier minted for this record by the caller's identity authority (D-04).

    Returns:
        The evidence record, or `None` when the evaluation decided nothing and therefore mints
        nothing.

    Raises:
        InvalidDocumentFailure: If the evaluation does not describe this attempt (another attempt,
            activity or rubric version), or if the objective targets a concept rather than a skill
            and so cannot back skill evidence. Nothing is minted.
    """
    _require_evaluation_judged_attempt(evaluation, attempt)
    direction = evaluation_claim_direction(evaluation)
    if direction is None:
        return None
    return _evidence_for_objective(
        direction=direction,
        evaluation=evaluation,
        attempt=attempt,
        objective=objective,
        projection_scope=projection_scope,
        evidence_id=evidence_id,
    )


def mint_evaluation_evidence(
    *,
    evaluation: Evaluation,
    attempt: Attempt,
    objectives: Sequence[LearningObjective],
    projection_scope: EvidenceScope,
    new_evidence_id: Callable[[], EvidenceId],
) -> tuple[Evidence, ...]:
    """Mint one evidence record per required objective for one accepted evaluation.

    An activity with one objective — the prototype's normal case — receives exactly one record. An
    activity that advances several objectives receives one record per objective, because `Evidence`
    names a single `objective_id` and `skill_id`, and I4.03's demonstration rule is decided per
    objective: a single skill-level record could not say which objective was met and would let a
    met objective stand in for an unassessed one. Records are emitted in objective-identifier order
    so the result is deterministic whatever order the activity listed its objectives in.

    Args:
        evaluation: Committed evaluation of `attempt`.
        attempt: The immutable attempt the evaluation judged.
        objectives: The objectives the attempt's activity advances, each once.
        projection_scope: Stated scope every record is limited to.
        new_evidence_id: Authority that mints each `evidence:<uuid7>` identifier. It is called once
            per minted record and never for an evaluation that minted nothing.

    Returns:
        The minted records, in objective order; empty when the evaluation decided nothing.

    Raises:
        ValueError: If `objectives` repeats an objective or is empty; an evaluation of no objective
            would mint nothing and claim acceptance.
        InvalidDocumentFailure: If the evaluation does not describe the attempt, or an objective
            targets a concept rather than a skill.
    """
    ordered = _ordered_objectives(objectives)
    _require_evaluation_judged_attempt(evaluation, attempt)
    direction = evaluation_claim_direction(evaluation)
    if direction is None:
        # Unaccepted: no record and, deliberately, no identifier consumed, so a replay of a refused
        # judgement cannot advance the identity space or look like a write.
        return ()
    return tuple(
        _evidence_for_objective(
            direction=direction,
            evaluation=evaluation,
            attempt=attempt,
            objective=objective,
            projection_scope=projection_scope,
            evidence_id=new_evidence_id(),
        )
        for objective in ordered
    )


def record_evaluation_evidence(
    *,
    records: RecordStore,
    scope: Scope,
    evaluation: Evaluation,
    attempt: Attempt,
    objectives: Sequence[LearningObjective],
    projection_scope: EvidenceScope,
    new_evidence_id: Callable[[], EvidenceId],
    recorded_at: datetime,
) -> tuple[Evidence, ...]:
    """Mint and commit the evidence an accepted evaluation contributes, reusing a replay's records.

    The record store is the authoritative evidence path (`RecordType.EVIDENCE`), so this function
    writes immutable `evidence:<uuid7>` rows and nothing else. A replay of the same evaluation is
    recognised by the attempt it already minted for: the existing records are returned unchanged and
    the identifier factory is never called, so a retry cannot produce a second evidence record.

    Args:
        records: Scope-filtered record store the evidence is read from and written through.
        scope: Journey-scoped authorisation the records belong to.
        evaluation: Committed evaluation of `attempt`.
        attempt: The immutable attempt the evaluation judged.
        objectives: The objectives the attempt's activity advances, each once.
        projection_scope: Stated scope every record is limited to.
        new_evidence_id: Authority that mints each identifier, called only for a record not stored.
        recorded_at: Commit instant supplied by the caller's clock.

    Returns:
        The accepted evidence of this attempt at this scope, in objective order: the rows already
        stored and the ones this call minted. Empty when the evaluation decided nothing and nothing
        was stored before.

    Raises:
        ValueError: If `objectives` repeats an objective or is empty.
        InvalidDocumentFailure: If the evaluation does not describe the attempt, an objective
            targets a concept, or a stored record of the scope no longer decodes as evidence.
    """
    ordered = _ordered_objectives(objectives)
    _require_evaluation_judged_attempt(evaluation, attempt)
    stored = _evidence_by_objective(records, scope, attempt.id, projection_scope)
    direction = evaluation_claim_direction(evaluation)
    if direction is None:
        # An unaccepted evaluation mints nothing; records a repair already wrote stay readable, so a
        # retry after a superseding decision returns them rather than deleting authoritative rows.
        return tuple(stored[objective.id] for objective in ordered if objective.id in stored)
    result: list[Evidence] = []
    for objective in ordered:
        existing = stored.get(objective.id)
        if existing is not None:
            result.append(existing)
            continue
        evidence = _evidence_for_objective(
            direction=direction,
            evaluation=evaluation,
            attempt=attempt,
            objective=objective,
            projection_scope=projection_scope,
            evidence_id=new_evidence_id(),
        )
        records.put(
            scope,
            evidence.id,
            evidence,
            created_at=recorded_at,
            expected_version=None,
        )
        result.append(evidence)
    return tuple(result)


def mint_observations(
    *,
    evaluation: Evaluation,
    attempt: Attempt,
    proposals: Sequence[ObservationProposal],
    evidence_ids: Sequence[EvidenceId],
    applicability: str,
    new_observation_id: Callable[[], ObservationId],
) -> tuple[Observation, ...]:
    """Mint one suspected observation per validated proposal (IDD §5.3).

    A single answer never establishes a trait, so there is no status parameter: every record is
    `suspected`, the attempt it was noticed in is recorded, and the evidence minted for the same
    evaluation is linked when there is any. Linking to the attempt alone is what lets an undecided
    judgement still leave a reviewable signal, and is why a suspected misconception can later be
    resolved rather than silently forgotten.

    Args:
        evaluation: Committed evaluation the proposals came from.
        attempt: The immutable attempt the evaluation judged.
        proposals: Validated observation proposals, in the order the judgement stated them.
        evidence_ids: Evidence minted for this evaluation, each once; empty when it minted none.
        applicability: Where the observations apply (IDD §5.3 "applicability").
        new_observation_id: Authority that mints each `observation:<uuid7>` identifier.

    Returns:
        One `suspected` observation per proposal, in proposal order.

    Raises:
        InvalidDocumentFailure: If the evaluation does not describe the attempt.
        ValueError: If `evidence_ids` repeats an identifier.
    """
    _require_evaluation_judged_attempt(evaluation, attempt)
    if len(set(evidence_ids)) != len(evidence_ids):
        raise ValueError(
            "an observation links each evidence record once; a repeated reference would count one "
            "signal twice and make the observation look better supported than it is (IDD §5.3)."
        )
    ordered_evidence = tuple(sorted(evidence_ids))
    return tuple(
        Observation(
            id=new_observation_id(),
            kind=proposal.kind,
            statement=proposal.statement,
            concept_id=proposal.concept_id,
            skill_id=proposal.skill_id,
            # A single signal is suspected. IDD §5.3 forbids a permanent trait from one answer.
            status=ObservationStatus.SUSPECTED,
            evidence_ids=ordered_evidence,
            attempt_ids=(attempt.id,),
            applicability=applicability,
            superseded_by=None,
        )
        for proposal in proposals
    )


def retracted_evidence(records: ProjectionRecords) -> frozenset[EvidenceId]:
    """Collect the records an explicit resolution withdrew from one fold's input.

    Engine Spec §5.4 rebuilds "only from non-retracted, non-superseded evidence". Retraction is an
    explicit event rather than an edit: a review note that is no longer live (resolved or
    superseded, IDD §5.3) stops arguing against the judgement it disputed, and the self-reported
    contradictions it raised stop counting. The records stay stored and readable by version, which
    is how the dispute stays in the history; only the projection stops resting on them.

    The predicate is deliberately narrow. A note may name any evidence, and a judged record — the
    failed attempt another judgement minted, for instance — is history the projection must keep
    arguing about, so only a `candidate_correction` record that contradicts the claim is
    retractable.

    Args:
        records: The fold's input, including the observations read for the same skill.

    Returns:
        The retracted evidence identifiers; empty when every note is still live, which is the
        ordinary state of a scope that has not resolved a review.
    """
    contradictions = {
        accepted.evidence.id
        for accepted in records.evidence
        if accepted.evidence.method is EvidenceMethod.CANDIDATE_CORRECTION
        and accepted.evidence.claim_direction is EvidenceClaimDirection.CONTRADICTS
    }
    return frozenset(
        evidence_id
        for observation in records.observations
        if observation.status not in LIVE_OBSERVATION_STATUSES
        for evidence_id in observation.evidence_ids
        if evidence_id in contradictions
    )


def build_skill_state(
    *,
    skill_id: SkillId,
    projection_scope: EvidenceScope,
    required_objective_ids: Sequence[ObjectiveId],
    records: ProjectionRecords,
) -> SkillStateProjection:
    """Fold one skill's accepted records into its state at one scope, purely.

    Args:
        skill_id: Canonical skill the projection reports.
        projection_scope: Stated scope of the claim; IDD §5.2 allows demonstration only there.
        required_objective_ids: Objectives that must all be demonstrated at this scope, each once.
        records: Accepted evidence and observations with the watermark they were read at.

    Returns:
        The projection whose `watermark` is `records.watermark`, whose state follows the module's
        truth table, and whose `missing_objective_ids` names every required objective without a
        demonstration.

    Raises:
        ValueError: If `required_objective_ids` is empty or repeats an objective, if a record names
            another skill or scope, or if evidence names an objective outside the required set. Each
            case means the caller folded records that do not belong to this projection, which would
            silently widen the claim.
    """
    required = tuple(sorted(required_objective_ids))
    if not required:
        raise ValueError(
            "a skill projection names at least one required objective; with none there is nothing "
            "to demonstrate, and a vacuous 'every required objective met' would promote a skill "
            "nothing assessed (IDD §5.2)."
        )
    if len(set(required)) != len(required):
        raise ValueError(
            "a skill projection names each required objective once; a repeated objective would "
            "count one requirement twice in the missing list (I4.03 acceptance 4)."
        )
    fold = _Fold(
        skill_id,
        projection_scope,
        required,
        retracted=retracted_evidence(records),
    )
    for accepted in sorted(records.evidence, key=lambda item: item.evidence.id):
        fold.apply_evidence(accepted)
    for observation in sorted(records.observations, key=lambda item: item.id):
        fold.apply_observation(observation)
    return fold.freeze(
        policy_version=EVIDENCE_POLICY_VERSION,
        watermark=records.watermark,
    )


def project_skill_state(
    store: SkillProjectionStore,
    scope: Scope,
    *,
    skill_id: SkillId,
    projection_scope: EvidenceScope,
    required_objective_ids: Sequence[ObjectiveId],
    stored_at: datetime,
) -> ProjectionWrite:
    """Fold one skill projection from the store's records and file it when its content changed.

    Args:
        store: Projection port the records are read through and the row is written through.
        scope: Journey-scoped authorisation; one projection belongs to one journey.
        skill_id: Canonical skill the projection reports.
        projection_scope: Stated scope of the claim.
        required_objective_ids: Objectives that must all be demonstrated at this scope.
        stored_at: Commit instant supplied by the caller's clock.

    Returns:
        The stored row and whether this call wrote it. A projection whose payload the row already
        holds is returned unchanged, so a replay writes no second version.

    Raises:
        ValueError: If the scope names no journey or a fold input does not belong to the
            projection.
        ConflictFailure: `STALE_VERSION` if the stored row is newer than this fold's watermark.
    """
    records = store.projection_records(scope, skill_id, projection_scope)
    projection = build_skill_state(
        skill_id=skill_id,
        projection_scope=projection_scope,
        required_objective_ids=required_objective_ids,
        records=records,
    )
    return store.store_projection(scope, projection, stored_at=stored_at)


def rebuild_skill_state(
    store: SkillProjectionStore,
    scope: Scope,
    *,
    skill_id: SkillId,
    projection_scope: EvidenceScope,
    required_objective_ids: Sequence[ObjectiveId],
) -> SkillStateProjection:
    """Rebuild one projection from the authoritative records, ignoring the stored row.

    This is the rebuild half of the I4.03 equality claim: the fold reads only the records the store
    returns and never consults `stored_projection`, so its result is the projection the records
    imply at their watermark. Comparing it with the stored row proves the row is derived rather than
    accumulated.

    Args:
        store: Projection port the records are read through.
        scope: Journey-scoped authorisation.
        skill_id: Canonical skill the projection reports.
        projection_scope: Stated scope of the claim.
        required_objective_ids: Objectives that must all be demonstrated at this scope.

    Returns:
        The projection the authoritative records imply at the watermark they were read at.

    Raises:
        ValueError: If the scope names no journey or a fold input does not belong to the projection.
    """
    records = store.projection_records(scope, skill_id, projection_scope)
    return build_skill_state(
        skill_id=skill_id,
        projection_scope=projection_scope,
        required_objective_ids=required_objective_ids,
        records=records,
    )


@dataclass(frozen=True, slots=True)
class _Claim:
    """When one folded record was observed, and whether a later result may replace it.

    The fold needs two facts the record itself does not answer once it has been applied: whether a
    contradiction is a judged failure that a later independent demonstration can supersede, and the
    moment each demonstration was observed, so "later" is decided from the records rather than from
    the order they happened to arrive in. Nothing here is inferred: both facts are read off the
    record and the aggregate of the evaluation that minted it.

    Attributes:
        observed_at: The record's own observation instant (`Evidence.observed_at`), timezone-aware.
        attempt_id: Attempt the record came from, or `None` for a record with no attempt.
        judged_failure: True only for a judged `not_met` record from a named attempt: an earlier
            independent result a later independent demonstration can supersede. A self-reported
            contradiction is never marked this way; only an explicit resolution retires it.
    """

    observed_at: datetime
    attempt_id: AttemptId | None
    judged_failure: bool


class _Fold:
    """Accumulator behind one `build_skill_state` call; mutable and private to this module.

    Attributes:
        _skill_id: Skill every folded record must be about.
        _scope: Stated scope every folded record must be limited to.
        _required: Required objectives, sorted, each once.
        _objective_states: Strongest supporting state per required objective.
        _supporting: Supporting evidence identifier per required objective.
        _demonstrated: Evidence identifier that established each objective's demonstration.
        _contradictions: Contradicting evidence identifier per required objective.
        _claims: The moment and provenance of every folded record, so an earlier judged failure can
            be compared with the demonstrations that came after it.
        _skill_support: Supporting evidence identifier about the skill rather than one objective.
        _skill_state: Strongest supporting state of skill-level evidence.
        _skill_contradictions: Contradicting evidence identifier about the skill itself.
        _misconceptions: Live misconception observations about the skill.
        _parties: Live observations with the evidence they name, so a review note can be named as
            one party to the disagreement it caused.
        _retracted: Evidence identifiers a retired review withdrew from the fold.
    """

    def __init__(
        self,
        skill_id: SkillId,
        projection_scope: EvidenceScope,
        required: tuple[ObjectiveId, ...],
        *,
        retracted: frozenset[EvidenceId] = frozenset(),
    ) -> None:
        """Start an empty fold for one skill at one scope.

        Args:
            skill_id: Canonical skill the projection reports.
            projection_scope: Stated scope of the claim.
            required: Required objectives, sorted and duplicate-free.
            retracted: Evidence a retired review withdrew (Engine Spec §5.4). The records stay
                stored; this fold stops resting on them.
        """
        self._skill_id = skill_id
        self._scope = projection_scope
        self._required = required
        self._objective_states: dict[ObjectiveId, SkillState] = {
            objective_id: SkillState.NOT_ASSESSED for objective_id in required
        }
        self._supporting: dict[ObjectiveId, set[EvidenceId]] = {
            objective_id: set() for objective_id in required
        }
        self._demonstrated: dict[ObjectiveId, set[EvidenceId]] = {
            objective_id: set() for objective_id in required
        }
        self._contradictions: dict[ObjectiveId, set[EvidenceId]] = {
            objective_id: set() for objective_id in required
        }
        self._claims: dict[EvidenceId, _Claim] = {}
        self._skill_support: set[EvidenceId] = set()
        self._skill_state = SkillState.NOT_ASSESSED
        self._skill_contradictions: set[EvidenceId] = set()
        self._misconceptions: set[ObservationId] = set()
        self._parties: list[tuple[ObservationId, frozenset[EvidenceId]]] = []
        self._retracted = retracted

    def apply_evidence(self, accepted: AcceptedEvidence) -> None:
        """Fold one accepted evidence record into the objective or skill it supports or contradicts.

        Args:
            accepted: The record with the aggregate of the evaluation that minted it.

        Raises:
            ValueError: If the record names another skill or scope, or an objective outside the
                required set. The caller selected the fold's input, so a mismatch is a caller defect
                rather than a learner outcome (D-06).
        """
        evidence = accepted.evidence
        if evidence.skill_id != self._skill_id:
            raise ValueError(
                f"evidence {evidence.id} is about another skill; a projection folds only the "
                f"evidence of {self._skill_id}."
            )
        if evidence.scope != self._scope:
            raise ValueError(
                f"evidence {evidence.id} is stated at another scope; IDD §5.2 allows a state only "
                "at the scope its evidence was gathered for."
            )
        if (
            evidence.objective_id is not None
            and evidence.objective_id not in self._objective_states
        ):
            raise ValueError(
                f"evidence {evidence.id} is about {evidence.objective_id}, which this projection's "
                "scope does not require; folding it would decide an objective the scope never "
                "stated."
            )
        if evidence.id in self._retracted:
            # Engine Spec §5.4 folds only non-retracted evidence. The membership checks above run
            # first, so a retracted record that belongs elsewhere still raises instead of being
            # silently dropped; a record that belongs here was withdrawn by an explicit resolution
            # and is now history the projection no longer rests on.
            return
        contradicted = evidence.claim_direction is EvidenceClaimDirection.CONTRADICTS
        # Keep the moment and provenance of every folded claim: whether a failure was superseded
        # is decided over the whole input, never by the order the caller happened to pass it in.
        self._claims[evidence.id] = _Claim(
            observed_at=evidence.observed_at,
            attempt_id=evidence.attempt_id,
            judged_failure=_is_judged_failure(accepted),
        )
        if evidence.objective_id is None:
            self._skill_support.add(evidence.id)
            if contradicted:
                self._skill_contradictions.add(evidence.id)
                self._skill_state = _stronger(self._skill_state, _contradicted_state(accepted))
                return
            self._skill_state = _stronger(self._skill_state, _supported_state(accepted))
            return
        objective_id = evidence.objective_id
        self._supporting[objective_id].add(evidence.id)
        if contradicted:
            self._contradictions[objective_id].add(evidence.id)
            self._objective_states[objective_id] = _stronger(
                self._objective_states[objective_id], _contradicted_state(accepted)
            )
            return
        supported = _supported_state(accepted)
        self._objective_states[objective_id] = _stronger(
            self._objective_states[objective_id], supported
        )
        if supported is SkillState.DEMONSTRATED:
            self._demonstrated[objective_id].add(evidence.id)

    def apply_observation(self, observation: Observation) -> None:
        """Fold one observation as a possible conflict, never as support.

        IDD §5.3 makes an observation a private note with a lifecycle, and only the assessment
        workflow may promote a skill, so an observation never raises a state here. A live
        misconception is the one kind that can *contradict* a demonstration: a learner who has
        independently met every required criterion is not, on that scope's evidence, confused about
        the same skill, and Engine Spec §5.4 sends material disagreement to review.

        Args:
            observation: Observation read for the projected skill.

        Raises:
            ValueError: If the observation names another skill; the caller selected the fold's
                input, so a mismatch is a caller defect.
        """
        if observation.skill_id is None:
            # The observation names a concept only, so it says nothing about this skill and cannot
            # agree or disagree with a demonstration of it.
            return
        if observation.skill_id != self._skill_id:
            raise ValueError(
                f"observation {observation.id} is about another skill; a projection folds only the "
                f"observations of {self._skill_id}."
            )
        if (
            observation.kind is ObservationKind.POSSIBLE_MISCONCEPTION
            and observation.status in LIVE_OBSERVATION_STATUSES
        ):
            self._misconceptions.add(observation.id)
        if observation.status in LIVE_OBSERVATION_STATUSES:
            self._parties.append((observation.id, frozenset(observation.evidence_ids)))

    def freeze(
        self, *, policy_version: PolicyVersion, watermark: EventWatermark
    ) -> SkillStateProjection:
        """Return the folded state as one validated projection.

        Args:
            policy_version: Evidence policy the fold was computed under.
            watermark: Journal head the folded records were read at.

        Returns:
            The projection with its objective partition, supporting evidence and conflict parties.
        """
        demonstrated = tuple(
            sorted(
                objective_id
                for objective_id in self._required
                if self._objective_states[objective_id] is SkillState.DEMONSTRATED
            )
        )
        missing = tuple(sorted(set(self._required) - set(demonstrated)))
        # Only a demonstration can be contradicted. A failed attempt beside practice is a weak
        # response, not a conflict (IDD §5.2 row 4), and a live misconception beside practice is
        # consistent with it; either is material only against something the records demonstrate.
        demonstrates_something = bool(demonstrated) or self._skill_state is SkillState.DEMONSTRATED
        conflict_evidence: set[EvidenceId] = (
            set(self._skill_contradictions) if demonstrates_something else set()
        )
        for objective_id in demonstrated:
            conflict_evidence |= self._unreplaced_contradictions(objective_id)
        conflict_observations: set[ObservationId] = (
            set(self._misconceptions) if demonstrates_something else set()
        )
        if conflict_evidence:
            # A review note is a party to the review it caused: a learner's dispute names the
            # contradicting record it raised, so the projection states the agreement's other side
            # instead of reporting a contradiction nobody filed.
            conflict_observations |= {
                observation_id
                for observation_id, evidence_ids in self._parties
                if evidence_ids & conflict_evidence
            }
        state = self._state(demonstrated=demonstrated)
        if conflict_evidence or conflict_observations:
            state = SkillState.NEEDS_REVIEW
        return SkillStateProjection(
            skill_id=self._skill_id,
            state=state,
            scope=self._scope,
            policy_version=policy_version,
            watermark=watermark,
            required_objective_ids=self._required,
            demonstrated_objective_ids=demonstrated,
            missing_objective_ids=missing,
            evidence_ids=self._supporting_ids(state, conflicts=conflict_evidence),
            conflict_evidence_ids=tuple(sorted(conflict_evidence)),
            conflict_observation_ids=tuple(sorted(conflict_observations)),
        )

    def _unreplaced_contradictions(self, objective_id: ObjectiveId) -> set[EvidenceId]:
        """Return one objective's contradicting records that no later result replaced.

        A judged `not_met` followed by a later `met` from a new attempt is the learner's own
        progress, not two claims about one moment: the failure describes an earlier attempt and the
        later demonstration describes a retry, unassisted or a labelled assisted pass (ADR-017
        decision 3). Such a failure is left out of this projection's conflict parties, which is what
        lets fail → practise → pass reach `demonstrated`; the record itself stays stored and
        unchanged (IDD §5.2 rows 3 and 4, US-01).
        Everything else stays material: a second judgement of the same attempt, a self-reported
        contradiction a review raised, a failure the fold cannot order by time, and a failure that
        came after the latest demonstration.

        Args:
            objective_id: Required objective whose failures and demonstrations are compared.

        Returns:
            The contradiction identifiers that still argue against this objective's demonstration.
        """
        demonstrations = tuple(
            self._claims[evidence_id] for evidence_id in self._demonstrated[objective_id]
        )
        material: set[EvidenceId] = set()
        for contradiction_id in self._contradictions[objective_id]:
            contradiction = self._claims[contradiction_id]
            if contradiction.judged_failure and any(
                self._later_result(demonstration, contradiction) for demonstration in demonstrations
            ):
                continue
            material.add(contradiction_id)
        return material

    @staticmethod
    def _later_result(demonstration: _Claim, contradiction: _Claim) -> bool:
        """Report whether one demonstration replaced an earlier judged failure.

        Two conditions, both read from the records. The demonstration must have been observed
        strictly later than the failure, so two results filed for the same moment stay a
        disagreement rather than a sequence. It must also come from a different attempt: two
        judgements of one answer disagree about the same text however far apart they were filed,
        so a clock ordering alone would let one submission be both failed and passed. A retry is a
        new attempt, and that is what supersedes the older result.

        Args:
            demonstration: Claim of a record that established the objective's demonstration.
            contradiction: Claim of the judged failure it is compared with.

        Returns:
            True when the demonstration is the later of the two independent results.
        """
        if demonstration.attempt_id == contradiction.attempt_id:
            return False
        return demonstration.observed_at > contradiction.observed_at

    def _state(self, *, demonstrated: tuple[ObjectiveId, ...]) -> SkillState:
        """Return the state the supporting evidence establishes, ignoring disagreement.

        Args:
            demonstrated: Required objectives a demonstration established.

        Returns:
            `demonstrated` when every required objective is demonstrated, otherwise the strongest
            supporting state of the objectives and of the skill-level records: a proper subset of
            demonstrated objectives is practice, not a demonstration.
        """
        if len(demonstrated) == len(self._required):
            return SkillState.DEMONSTRATED
        strongest = self._skill_state
        for objective_id in self._required:
            strongest = _stronger(strongest, self._objective_states[objective_id])
        if strongest is SkillState.DEMONSTRATED:
            # Some objectives are demonstrated while others are missing: the scope is not shown.
            return SkillState.PRACTISING
        return strongest

    def _supporting_ids(
        self, state: SkillState, *, conflicts: set[EvidenceId]
    ) -> tuple[EvidenceId, ...]:
        """Return the evidence the reported state rests on, in identifier order.

        Args:
            state: State the projection reports.
            conflicts: Contradicting records that caused review; they are parties to the review,
                not support for the state, so they are listed in `conflict_evidence_ids` instead.

        Returns:
            The demonstrating records only when the state is `demonstrated`, so adding weaker
            practice cannot change the supporting set; no record for `not_assessed`; and every
            supporting record otherwise, because practice and familiarity rest on all of them and a
            review names its supporting side separately from its contradicting side.
        """
        if state is SkillState.NOT_ASSESSED:
            return ()
        if state is SkillState.DEMONSTRATED:
            demonstrated: set[EvidenceId] = set()
            for identifiers in self._demonstrated.values():
                demonstrated |= identifiers
            return tuple(sorted(demonstrated))
        supporting = set(self._skill_support)
        for identifiers in self._supporting.values():
            supporting |= identifiers
        return tuple(sorted(supporting - conflicts))


def _supported_state(accepted: AcceptedEvidence) -> SkillState:
    """Return the strongest state one supporting evidence record can establish.

    Args:
        accepted: Record and the aggregate of the evaluation that minted it.

    Returns:
        `demonstrated` only for a judged method whose evaluation published `met` and whose
        provenance `can_support_demonstration` accepts — unassisted, or hints-assisted on a record
        labelled `assisted_validated` (ADR-017 decision 3); the method's published ceiling
        (`familiar` or `practising`) otherwise. A record that contradicts the claim never reaches
        this function.
    """
    evidence = accepted.evidence
    if evidence.claim_direction is not EvidenceClaimDirection.SUPPORTS:
        raise ValueError(
            f"evidence {evidence.id} contradicts the claim, so it establishes no state; a "
            "contradiction is folded as a conflict party, never as support."
        )
    ceiling = METHOD_CEILINGS[evidence.method]
    if (
        ceiling is SkillState.PRACTISING
        and accepted.aggregate is RubricOutcome.MET
        and can_support_demonstration(evidence)
    ):
        return SkillState.DEMONSTRATED
    return ceiling


def _contradicted_state(accepted: AcceptedEvidence) -> SkillState:
    """Return the state one contradicting record still establishes.

    A judged attempt is assessed practice whatever its verdict: IDD §5.2 row 4 keeps a weak or
    incomplete response at "practising or unknown" rather than failing the skill globally. A claim
    that contradicts — a self-report, a documented claim or an unassessed link — establishes
    nothing by arguing against a judgement, so it leaves the objective unassessed.

    Args:
        accepted: Contradicting record and the aggregate of the evaluation that minted it.

    Returns:
        `practising` for a judged method, `not_assessed` for a method whose ceiling is familiarity.
    """
    return (
        SkillState.PRACTISING
        if METHOD_CEILINGS[accepted.evidence.method] is SkillState.PRACTISING
        else SkillState.NOT_ASSESSED
    )


def _is_judged_failure(accepted: AcceptedEvidence) -> bool:
    """Report whether one folded record is a judged failure a later result may replace.

    The fold supersedes a failure only when the record is an independent result the learner's own
    sequence of attempts produced: its evaluation published `not_met`, the method is a judged one
    and the record names the attempt whose text failed, so the next attempt is demonstrably a
    different answer observed later. A self-reported contradiction is never eligible — only the
    explicit resolution withdraws a review's `candidate_correction` — and a record with no attempt
    cannot be placed in that sequence at all.

    Args:
        accepted: The record with the aggregate of the evaluation that minted it.

    Returns:
        True only for a contradicting judged `not_met` record from a named attempt.
    """
    evidence = accepted.evidence
    return (
        evidence.claim_direction is EvidenceClaimDirection.CONTRADICTS
        and accepted.aggregate is RubricOutcome.NOT_MET
        and evidence.attempt_id is not None
        and METHOD_CEILINGS[evidence.method] is SkillState.PRACTISING
    )


def _stronger(left: SkillState, right: SkillState) -> SkillState:
    """Return whichever of two supporting states is stronger on the published ladder.

    Args:
        left: Current strongest supporting state.
        right: State one more piece of evidence establishes.

    Returns:
        The stronger state; ties return `left` so the result does not depend on argument order.
    """
    return left if SUPPORT_LADDER.index(left) >= SUPPORT_LADDER.index(right) else right


def _evidence_for_objective(
    *,
    direction: EvidenceClaimDirection,
    evaluation: Evaluation,
    attempt: Attempt,
    objective: LearningObjective,
    projection_scope: EvidenceScope,
    evidence_id: EvidenceId,
) -> Evidence:
    """Build the one evidence record for an accepted evaluation and one objective.

    The record keeps the facts the accepted judgement and the attempt already hold: the method
    derived from the stored answer, the assistance the attempt recorded, the rubric version the
    judgement was made under and the tier `demonstration_tier_for` reads from those fields. Nothing
    is rescored here, and the aggregate is the evaluation's own published verdict.

    Args:
        direction: The claim direction the evaluation published.
        evaluation: Committed evaluation of `attempt`.
        attempt: The immutable attempt the evaluation judged.
        objective: Objective the record is attributed to.
        projection_scope: Stated scope the record is limited to.
        evidence_id: Identifier minted for this record.

    Returns:
        The evidence record; construction proves it references its attempt, names a rubric version
        and carries a demonstration tier the contract admits.

    Raises:
        InvalidDocumentFailure: If the evaluation does not describe the attempt, or the objective
            targets a concept rather than a skill.
    """
    _require_evaluation_judged_attempt(evaluation, attempt)
    method = submission_method(attempt)
    return Evidence(
        id=evidence_id,
        skill_id=_skill_target(objective),
        objective_id=objective.id,
        scope=projection_scope,
        method=method,
        claim_direction=direction,
        assistance_level=attempt.assistance,
        demonstration_tier=demonstration_tier_for(
            evaluation, attempt, method=method, direction=direction
        ),
        attempt_id=attempt.id,
        rubric_version=evaluation.rubric_version,
        observed_at=evaluation.evaluated_at,
    )


def _require_evaluation_judged_attempt(evaluation: Evaluation, attempt: Attempt) -> None:
    """Refuse an evaluation and an attempt that do not describe one judgement.

    Args:
        evaluation: Committed evaluation about to be turned into evidence.
        attempt: Attempt the caller says the evaluation judged.

    Raises:
        InvalidDocumentFailure: If the evaluation names another attempt, another activity or another
            rubric version than the attempt froze. Minting then would attribute evidence to text the
            judgement never saw, and IDD §5.1 requires a criterion judgement to point at the answer
            it judged. The failure names the identifiers, never response text (D-06).
    """
    if evaluation.attempt_id != attempt.id:
        raise InvalidDocumentFailure(
            f"evaluation {evaluation.id} judges attempt {evaluation.attempt_id}, not "
            f"{attempt.id}; evidence is minted for the attempt the judgement was made from.",
            record_id=evaluation.id,
            field="attempt_id",
        )
    if evaluation.activity_id != attempt.activity_id:
        raise InvalidDocumentFailure(
            f"evaluation {evaluation.id} judges activity {evaluation.activity_id} but attempt "
            f"{attempt.id} answers {attempt.activity_id}; an evaluation cannot be read as evidence "
            "for another activity.",
            record_id=evaluation.id,
            field="activity_id",
        )
    if evaluation.rubric_version != attempt.rubric_version:
        raise InvalidDocumentFailure(
            f"evaluation {evaluation.id} names rubric version {evaluation.rubric_version} but "
            f"attempt {attempt.id} froze {attempt.rubric_version}; PRD §5 rule 1 keeps the version "
            "the learner saw in the evidence.",
            record_id=evaluation.id,
            field="rubric_version",
        )


def _skill_target(objective: LearningObjective) -> SkillId:
    """Return the canonical skill an objective targets, refusing a concept target.

    Args:
        objective: Objective the evidence is attributed to.

    Returns:
        The objective's `skill:` target, typed as a `SkillId`.

    Raises:
        InvalidDocumentFailure: If the objective targets a concept. `Evidence.skill_id` is a skill,
            and recording concept-level work as skill evidence would claim a competency the
            objective never stated (IDD §3.3 `TARGETS`).
    """
    target = objective.target_id
    if not target.startswith("skill:"):
        raise InvalidDocumentFailure(
            f"objective {objective.id} targets a {target.split(':', 1)[0]}, so it cannot back "
            "skill evidence; IDD §3.3 lets an objective target a skill or a concept, and only a "
            "skill target can support a skill projection.",
            record_id=objective.id,
            field="target_id",
        )
    return target


def _ordered_objectives(objectives: Sequence[LearningObjective]) -> tuple[LearningObjective, ...]:
    """Return the activity's objectives in identifier order, each exactly once.

    Args:
        objectives: Objectives the attempt's activity advances.

    Returns:
        The objectives sorted by identifier, so the minted records and the evidence identifiers are
        deterministic whatever order the activity listed them in.

    Raises:
        ValueError: If the sequence is empty or repeats an objective; both are caller defects, since
            an activity declares at least one objective and one objective is one record.
    """
    if not objectives:
        raise ValueError(
            "an accepted evaluation mints evidence for at least one objective of its activity; an "
            "evaluation of no objective would claim acceptance and record nothing."
        )
    ordered = tuple(sorted(objectives, key=lambda objective: objective.id))
    identifiers = [objective.id for objective in ordered]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError(
            "an activity's objectives are minted once each; a repeated objective would mint two "
            "records for one requirement."
        )
    return ordered


def _evidence_by_objective(
    records: RecordStore,
    scope: Scope,
    attempt_id: AttemptId,
    projection_scope: EvidenceScope,
) -> Mapping[ObjectiveId, Evidence]:
    """Index the evidence one attempt already minted at one scope, by objective.

    Args:
        records: Scope-filtered record store the evidence is read from.
        scope: Journey-scoped authorisation.
        attempt_id: Attempt whose accepted evidence is looked up.
        projection_scope: Stated scope the records must be limited to.

    Returns:
        Objective identifier to the stored record; a record without an objective is not indexed
        because the minting path always attributes one.

    Raises:
        InvalidDocumentFailure: If a stored record of the scope does not decode as evidence.
    """
    indexed: dict[ObjectiveId, Evidence] = {}
    for stored in records.list(scope, RecordType.EVIDENCE):
        payload = stored.payload
        if not isinstance(payload, Evidence):
            raise InvalidDocumentFailure(
                "a stored evidence row did not decode as an evidence record, so the evidence an "
                "attempt already minted cannot be reused",
                record_id=stored.record_id,
                field="payload",
            )
        if payload.attempt_id != attempt_id or payload.scope != projection_scope:
            continue
        if payload.objective_id is None:
            continue
        indexed[payload.objective_id] = payload
    return MappingProxyType(indexed)


# ---------------------------------------------------------------------------------------------
# I4.04: reviewing, disputing and explicitly resolving one judgement.
# ---------------------------------------------------------------------------------------------
#
# The state machine this section implements, and the one the delivery card names:
#
#   evaluation (immutable)                       attempt (immutable)
#        |                                            |
#        +---------------- review_evaluation ---------+
#        |          (dispute or correction)           |
#        v                                            v
#   review note at version 1 + (when material) one contradicting evidence record per judged
#   objective, and the affected skill projection is folded again: a contradiction material to a
#   demonstrated state makes it `needs_review`, and a review the projection does not demonstrate is
#   recorded without changing it.
#
#   review note at version 1
#        |
#        +---------------- resolve_evaluation_review (explicit, never implicit) -------------+
#        |          requires a LATER, INDEPENDENT attempt of the same activity whose own      |
#        |          evaluation published `met`, and names that evaluation as the authority    |
#        v                                                                                    v
#   review note at version 2 (status `resolved`, resolution named) and the retracted
#   contradiction: the projection folds the surviving evidence again and reports the state the new
#   evidence implies. The original attempt, the original evaluation and the version-1 note all stay
#   stored, readable by their exact version.
#
# Nothing here rewrites a judgement, deletes a record, blends two verdicts or lets a self-report
# establish a state: a review can lower a projection to review, never raise one.


@dataclass(frozen=True, slots=True)
class EvaluationReviewRequest:
    """One learner review of one judgement, with the review version the caller expects to find.

    A plain value: no connection, no clock and no callback, so `review_evaluation` validates it
    before any read happens. It validates every public field through the registered
    `ReviewEvaluationPayload`, so a rationale that is not one paragraph or a replay key outside the
    transport's grammar is refused here exactly as the operation surface refuses it.
    `expected_version` travels beside that payload because a review is keyed by the judgement it
    reviews plus its kind — the registered payload has no version field — so the optimistic guard is
    the caller's own statement about the review note it read.

    Attributes:
        replay_key: Caller-chosen replay key of this review, validated as the registered payload
            validates it. The runtime recognises a replay by the review's own key (judgement and
            kind) and the facts the learner stated, so this value is not stored: binding the
            transport's `Idempotency-Key` to a receipt belongs to the mounting card (X.10).
        evaluation_id: `evaluation:<uuid7>` judgement under review.
        kind: Whether the learner disputes the judgement or supplies a correction (I4.04).
        rationale: What the learner says, one paragraph. It becomes the stored review note's
            statement, so it must satisfy `PlainProse`.
        material: Whether the learner claims the review is material to the state they saw. The fold
            decides separately whether it is material to this projection, so a claim is recorded
            rather than trusted.
        expected_version: Review-note version the caller asserts exists, `0` meaning "no review of
            this judgement and kind exists yet". A different stored version is `STALE_VERSION` and
            nothing is written.
    """

    replay_key: str
    evaluation_id: EvaluationId
    kind: EvaluationReviewKind
    rationale: str
    material: bool
    expected_version: int

    def __post_init__(self) -> None:
        """Refuse a request the operation cannot act on.

        Raises:
            ValueError: If the expected version is not a non-negative integer, or any public field
                fails the registered `ReviewEvaluationPayload` contract. Both are caller defects,
                refused before anything is read or written.
        """
        if type(self.expected_version) is not int:
            raise ValueError(
                "a review names the integer review-note version it expects, 0 asserting none exists"
            )
        if self.expected_version < 0:
            raise ValueError("a review-note version is zero or one-based, never negative")
        if type(self.material) is not bool:
            raise ValueError("a review records materiality as a boolean, never a truthy value")
        try:
            payload = ReviewEvaluationPayload(
                replay_key=self.replay_key,
                evaluation_id=self.evaluation_id,
                kind=self.kind,
                rationale=self.rationale,
                material=self.material,
            )
        except ValidationError as error:
            raise ValueError(
                "a review must satisfy the registered ReviewEvaluationPayload: a valid replay key, "
                "an evaluation identifier, a review kind, one paragraph of rationale and a boolean "
                "materiality claim"
            ) from error
        # The contract strips surrounding whitespace; storing the same value keeps a replayed
        # request identical to the note it filed.
        object.__setattr__(self, "rationale", payload.rationale)


@dataclass(frozen=True, slots=True)
class EvaluationReviewResolutionRequest:
    """What one caller asks a resolution to do: resolve one review with one later assessment.

    Attributes:
        evaluation_id: `evaluation:<uuid7>` reviewed judgement whose review is resolved.
        kind: Which review of that judgement is resolved (`dispute` or `correction`).
        expected_version: Review-note version the caller read. It must be the stored current one;
            a resolution never rewinds a review, so an already resolved note is `STALE_VERSION`.
        resolving_attempt_id: `attempt:<uuid7>` later, independent attempt that resolves it.
        resolving_evaluation_id: `evaluation:<uuid7>` accepted judgement of that attempt, whose
            evidence becomes the authority the projection folds.
    """

    evaluation_id: EvaluationId
    kind: EvaluationReviewKind
    expected_version: int
    resolving_attempt_id: AttemptId
    resolving_evaluation_id: EvaluationId

    def __post_init__(self) -> None:
        """Refuse a resolution request that names something no record could be.

        Raises:
            ValueError: If any identifier is not its D-04 value, the kind is not one
                `EvaluationReviewKind` member, or the expected version is not positive. The
                identifier checks are repeated by every read, but refusing them here keeps a
                malformed request out of the read path entirely.
        """
        _EVALUATION_ID_ADAPTER.validate_python(self.evaluation_id)
        _EVALUATION_ID_ADAPTER.validate_python(self.resolving_evaluation_id)
        _ATTEMPT_ID_ADAPTER.validate_python(self.resolving_attempt_id)
        if type(self.kind) is not EvaluationReviewKind:
            raise ValueError("a resolution names one EvaluationReviewKind member")
        if type(self.expected_version) is not int:
            raise ValueError("a resolution names the integer review-note version it read")
        if self.expected_version < FIRST_REVIEW_VERSION:
            raise ValueError(
                "a resolution names the positive review-note version it read; a resolution never "
                "asserts that no review exists"
            )


@dataclass(frozen=True, slots=True)
class EvaluationReviewResolution:
    """What one resolution committed: the resolved review, its authority and its projections.

    Attributes:
        review: The review as it now stands, with `superseding_evaluation_id` naming the accepted
            judgement whose evidence replaced the reviewed one.
        review_version: Version of the review note this resolution wrote; the version-1 note stays
            stored as history.
        reviewed_evaluation: The immutable judgement the learner reviewed. It is reported so a
            caller can prove it was neither rewritten nor deleted by the resolution.
        resolving_evaluation: The accepted `met` judgement of the later independent attempt.
        retracted_evidence_ids: Contradicting records the resolution withdrew from the fold, each
            once. They stay stored; only the projection stops resting on them (Engine Spec §5.4).
        projections: The projection rows this resolution folded again, in skill then scope order.
    """

    review: EvaluationReview
    review_version: int
    reviewed_evaluation: Evaluation
    resolving_evaluation: Evaluation
    retracted_evidence_ids: tuple[EvidenceId, ...]
    projections: tuple[ProjectionWrite, ...]


def review_evaluation(
    scope: Scope,
    request: EvaluationReviewRequest,
    *,
    records: RecordStore,
    attempts: AttemptStore,
    projections: SkillProjectionStore,
    clock: Callable[[], datetime],
    new_evidence_id: Callable[[], EvidenceId],
    new_observation_id: Callable[[], ObservationId],
) -> ReviewEvaluationResult:
    """Record one learner dispute or correction against one stored judgement.

    The order is observable and is the card's contract: refuse a caller defect, read the judgement
    and the attempt it judged, find the review already filed for that judgement and kind, return it
    when this request repeats it and refuse it as stale when it does not, then build every record
    before writing any of them, then write the contradiction (when the review is material), then the
    review note, then fold the affected projections again. Nothing is written before every refusal
    has passed, and a replay writes nothing at all.

    The original is never touched. The reviewed evaluation, the attempt it judged and their records
    are read, never rewritten: a review is a second record beside them, and a material review adds a
    third one that *argues* rather than asserts (`dispute_evidence`).

    Args:
        scope: Journey-scoped authorisation; a review belongs to the journey its judgement does.
        request: The review, its kind, the learner's words, their materiality claim and the
            review-note version they expect.
        records: Scope-filtered record store the judgement and the attempt's evidence are read from
            and the review's records are written through.
        attempts: Scope-filtered attempt reads; the reviewed attempt is read by the identifier the
            judgement names.
        projections: The I4.03 projection port; every affected skill-scope projection is folded
            again from the records after the review is stored.
        clock: Callable returning the filing instant; it must be timezone-aware.
        new_evidence_id: Authority minting each `evidence:<uuid7>` contradiction identifier. It is
            called only for a material review and never for a replay.
        new_observation_id: Authority minting each `observation:<uuid7>` review-note identifier. It
            is called only when the review will be written, never for a replay.

    Returns:
        The committed review and, always for a filing, no superseding evaluation: a review argues
        about a judgement rather than replacing it. `ReviewEvaluationResult.superseding_evaluation`
        is therefore `None`, and an authority that does replace the judgement is recorded only by
        `resolve_evaluation_review`.

    Raises:
        ValueError: If the scope is not journey-scoped, the request is not one
            `EvaluationReviewRequest`, the clock is not callable or a minted identifier is not its
            D-04 value. Caller defects, refused before anything is read.
        NotFoundFailure: If the judgement or the attempt it judged is not visible in the scope. A
            foreign judgement and an unknown one raise the identical failure.
        ConflictFailure: `STALE_VERSION` when the review already filed for this judgement and kind
            does not describe this request, or when the expected version is not the stored one. Both
            versions travel in the details and nothing is written.
        InvalidDocumentFailure: If a stored record does not decode as the contract it claims, or the
            judgement does not describe the attempt it is read with.

    Notes:
        A judgement that decided nothing minted no evidence, so a review of it targets no
        projection: its note is stored without a skill and no projection is folded, which is why a
        material claim about such a judgement records itself without downgrading anything.
    """
    if scope.journey_id is None:
        raise ValueError("review_evaluation needs a journey-scoped Scope")
    if type(request) is not EvaluationReviewRequest:
        raise ValueError("review_evaluation needs one EvaluationReviewRequest")
    instant = _clock_value(clock, operation=REVIEW_EVALUATION)

    evaluation, reviewed_version, attempt = _reviewed_judgement(
        records, attempts, scope, request.evaluation_id
    )
    targets = _disputed_targets(records, scope, evaluation, attempt)
    filed = _stored_review_notes(records, scope, evaluation.id, request.kind)
    if filed:
        current = _review_note_version(filed)
        if _repeats_filed_review(
            filed,
            request=request,
            attempt_id=attempt.id,
            targets=targets,
        ):
            return ReviewEvaluationResult(
                review=_filed_review(filed, request=request, attempt_id=attempt.id),
                superseding_evaluation=None,
            )
        raise ConflictFailure(
            expected_version=request.expected_version,
            actual_version=current,
        )
    if request.expected_version != 0:
        # The caller asserted a review version that no review of this judgement holds.
        raise ConflictFailure(expected_version=request.expected_version, actual_version=0)

    planned_evidence = _planned_contradictions(
        request=request,
        evaluation=evaluation,
        attempt=attempt,
        targets=targets,
        observed_at=instant,
        new_evidence_id=new_evidence_id,
    )
    planned_notes = _planned_review_notes(
        request=request,
        attempt=attempt,
        targets=targets,
        evidence=planned_evidence,
        requested_at=instant,
        reviewed_version=reviewed_version,
        new_observation_id=new_observation_id,
    )

    for contradiction in planned_evidence:
        _commit_review_record(records, scope, contradiction, instant)
    for note in planned_notes:
        _commit_review_record(records, scope, note, instant)
    _reproject_reviewed_targets(projections, scope, targets, stored_at=instant)
    return ReviewEvaluationResult(
        # A filing reports the review as filed: the resolution's authority is reported by
        # `resolve_evaluation_review`, so the registered result keeps its own same-attempt rule.
        review=EvaluationReview(
            evaluation_id=evaluation.id,
            attempt_id=attempt.id,
            kind=request.kind,
            rationale=planned_notes[0].statement,
            material=request.material,
            superseding_evaluation_id=None,
            requested_at=instant,
        ),
        superseding_evaluation=None,
    )


def resolve_evaluation_review(
    scope: Scope,
    request: EvaluationReviewResolutionRequest,
    *,
    records: RecordStore,
    attempts: AttemptStore,
    projections: SkillProjectionStore,
    clock: Callable[[], datetime],
) -> EvaluationReviewResolution:
    """Resolve one review explicitly, through a later independent acknowledgement of the skill.

    Engine Spec §5.4: "A later adequate independent attempt may resolve an observation, with an
    explicit superseding event." This function *is* that event. It is never called implicitly by a
    later assessment, it refuses anything short of a later unassisted attempt whose own judgement
    published `met`, and it records which judgement replaced the reviewed one. Nothing is averaged:
    the fold either rests on a record or does not (there is no score anywhere in the payload), and
    after the resolution the contradiction this review raised is retracted while every record stays
    stored.

    Args:
        scope: Journey-scoped authorisation; the review and both attempts belong to its journey.
        request: The reviewed judgement and review kind, the review-note version the caller read,
            and the later attempt plus its accepted judgement.
        records: Scope-filtered record store the notes, both judgements and their evidence are read
            from and the resolved note is written through.
        attempts: Scope-filtered attempt reads for the reviewed and the resolving attempt.
        projections: The I4.03 projection port; the affected projections are folded again after the
            resolved note is stored.
        clock: Callable returning the resolution instant; it must be timezone-aware.

    Returns:
        The resolved review, its note version, both judgements, the retracted records and the
        projections folded again.

    Raises:
        ValueError: If the scope is not journey-scoped, the request is not one
            `EvaluationReviewResolutionRequest` or the clock is not callable.
        NotFoundFailure: If the reviewed judgement, its attempt, the review note, the resolving
            attempt or the resolving judgement is not visible in the scope, or the resolving
            judgement minted no evidence. Every case is the identical failure a read raises.
        ConflictFailure: `STALE_VERSION` when the review note's stored version is not the expected
            one, so a second resolution or a concurrent filing cannot be silently overwritten, and
            when the reviewed judgement's record version moved after the review was filed.
        InvalidDocumentFailure: If a stored note is not a review note, a record does not decode as
            the contract it claims, or a judgement does not describe its attempt.
        ValidationFailure: `POLICY_REJECTED` when the resolving attempt is not a later, independent
            attempt of the same activity, or its judgement is not a `met` verdict. A resolution
            never grants mastery from a self-report or from a repeated, assisted or failed answer.
    """
    if scope.journey_id is None:
        raise ValueError("resolve_evaluation_review needs a journey-scoped Scope")
    if type(request) is not EvaluationReviewResolutionRequest:
        raise ValueError("resolve_evaluation_review needs one EvaluationReviewResolutionRequest")
    instant = _clock_value(clock, operation=REVIEW_EVALUATION)

    evaluation, reviewed_version, reviewed_attempt = _reviewed_judgement(
        records, attempts, scope, request.evaluation_id
    )
    filed = _stored_review_notes(records, scope, evaluation.id, request.kind)
    if not filed:
        raise NotFoundFailure()
    current = _review_note_version(filed)
    if request.expected_version != current:
        raise ConflictFailure(expected_version=request.expected_version, actual_version=current)
    review_key = _review_key_of_notes(filed)
    if review_key.reviewed_version != reviewed_version:
        # The judgement moved under the review: an evaluator override rewrote it, so the review
        # argues about a version that no longer stands. Refusals precede every write.
        raise ConflictFailure(
            expected_version=review_key.reviewed_version,
            actual_version=reviewed_version,
        )

    resolving_attempt = attempts.stored_attempt(scope, request.resolving_attempt_id)
    resolving_evaluation, _ = _read_evaluation(records, scope, request.resolving_evaluation_id)
    _require_resolving_assessment(
        resolving_evaluation,
        resolving_attempt,
        reviewed_evaluation=evaluation,
        reviewed_attempt=reviewed_attempt,
    )
    resolving_evidence = _attempt_evidence(
        records, scope, resolving_attempt.id, resolving_evaluation.rubric_version
    )
    if not resolving_evidence:
        raise NotFoundFailure()
    filed_notes = tuple(_review_note(stored) for stored in filed)
    raised_ids = tuple(
        sorted({evidence_id for note in filed_notes for evidence_id in note.evidence_ids})
    )
    raised = _named_evidence(records, scope, raised_ids)
    # Only a self-reported contradiction may be retracted. A judged record — a failed attempt,
    # say — is history the projection must keep arguing about, so the predicate is narrow on
    # purpose and matches the one the fold applies.
    retracted = tuple(
        sorted(
            record.id
            for record in raised
            if record.claim_direction is EvidenceClaimDirection.CONTRADICTS
            and record.method is EvidenceMethod.CANDIDATE_CORRECTION
        )
    )
    targets = _evidence_targets((*raised, *resolving_evidence))

    resolved_versions: list[int] = []
    for stored, note in zip(filed, filed_notes, strict=True):
        note_key = _required_review_key(stored)
        if note_key != review_key:
            raise InvalidDocumentFailure(
                "the review notes of one judgement disagree on their key, so one resolved review "
                "cannot describe both.",
                record_id=note.id,
                field="applicability",
            )
        resolving_ids = tuple(
            sorted(
                record.id
                for record in resolving_evidence
                if note.skill_id is None or record.skill_id == note.skill_id
            )
        )
        resolved = Observation(
            id=note.id,
            kind=note.kind,
            statement=note.statement,
            concept_id=note.concept_id,
            skill_id=note.skill_id,
            status=RESOLVED_REVIEW_STATUS,
            evidence_ids=tuple(sorted(set(note.evidence_ids) | set(resolving_ids))),
            attempt_ids=tuple(sorted(set(note.attempt_ids) | {resolving_attempt.id})),
            applicability=review_note_applicability(
                ReviewNoteKey(
                    evaluation_id=note_key.evaluation_id,
                    kind=note_key.kind,
                    material=note_key.material,
                    requested_at=note_key.requested_at,
                    reviewed_version=note_key.reviewed_version,
                    resolved_by=resolving_evaluation.id,
                )
            ),
            superseded_by=None,
        )
        version = records.put(
            scope,
            note.id,
            resolved,
            created_at=instant,
            expected_version=stored.version,
        )
        if version != stored.version + 1:
            raise InvalidDocumentFailure(
                "the resolved review note is not the next version of the note it resolves",
                record_id=note.id,
                field="version",
            )
        resolved_versions.append(version)

    written = _reproject_reviewed_targets(projections, scope, targets, stored_at=instant)
    return EvaluationReviewResolution(
        review=EvaluationReview(
            evaluation_id=review_key.evaluation_id,
            attempt_id=reviewed_attempt.id,
            kind=review_key.kind,
            rationale=filed_notes[0].statement,
            material=review_key.material,
            superseding_evaluation_id=resolving_evaluation.id,
            requested_at=review_key.requested_at,
        ),
        review_version=max(resolved_versions),
        reviewed_evaluation=evaluation,
        resolving_evaluation=resolving_evaluation,
        retracted_evidence_ids=retracted,
        projections=written,
    )


@dataclass(frozen=True, slots=True)
class _ReviewTarget:
    """One judged objective of the reviewed judgement, at the scope its evidence was minted for.

    Attributes:
        skill_id: Canonical skill the objective targets; the projection that folds it is filed
            per skill and scope.
        objective_id: Objective whose evidence the judgement minted.
        projection_scope: Stated scope the evidence was gathered for.
    """

    skill_id: SkillId
    objective_id: ObjectiveId
    projection_scope: EvidenceScope


def _reviewed_judgement(
    records: RecordStore,
    attempts: AttemptStore,
    scope: Scope,
    evaluation_id: EvaluationId,
) -> tuple[Evaluation, int, Attempt]:
    """Read one stored judgement and the immutable attempt it judged, proving they agree.

    Args:
        records: Scope-filtered record store the judgement is read from.
        attempts: Scope-filtered attempt reads.
        scope: Owner and journey the judgement must be visible in.
        evaluation_id: `evaluation:<uuid7>` judgement under review.

    Returns:
        The judgement, the record version that was read and the attempt it names.

    Raises:
        NotFoundFailure: If the judgement or its attempt is not visible in the scope. A foreign
            judgement and an unknown one raise the identical failure.
        InvalidDocumentFailure: If the record is not an `Evaluation` naming this identifier, or the
            judgement does not describe the attempt it is read with.
    """
    evaluation, version = _read_evaluation(records, scope, evaluation_id)
    attempt = attempts.stored_attempt(scope, evaluation.attempt_id)
    _require_evaluation_judged_attempt(evaluation, attempt)
    return evaluation, version, attempt


def _read_evaluation(
    records: RecordStore, scope: Scope, evaluation_id: EvaluationId
) -> tuple[Evaluation, int]:
    """Read one stored judgement and prove it is the evaluation its identifier names.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the judgement must be visible in.
        evaluation_id: `evaluation:<uuid7>` judgement to read.

    Returns:
        The current version of the judgement and that version's number, which a review names.

    Raises:
        NotFoundFailure: If the judgement is not visible in the scope.
        InvalidDocumentFailure: If the row is not a judgement, names another identifier or is filed
            under another record type.
    """
    stored = records.read(scope, evaluation_id)
    payload = stored.payload
    if stored.record_type is not RecordType.EVALUATION or not isinstance(payload, Evaluation):
        raise InvalidDocumentFailure(
            "the reviewed record is not an Evaluation contract",
            record_id=evaluation_id,
            field="payload",
        )
    if payload.id != evaluation_id:
        raise InvalidDocumentFailure(
            "the reviewed record names another identifier than the one reviewed",
            record_id=evaluation_id,
            field="id",
        )
    return payload, stored.version


def _attempt_evidence(
    records: RecordStore, scope: Scope, attempt_id: AttemptId, rubric_version: str
) -> tuple[Evidence, ...]:
    """Read the evidence one evaluated attempt minted under one rubric version.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the evidence must be visible in.
        attempt_id: Attempt whose accepted evidence is read.
        rubric_version: Rubric version the reviewed judgement was made under, so a later judgement
            of the same attempt cannot be mistaken for the reviewed one.

    Returns:
        The records in identifier order.

    Raises:
        InvalidDocumentFailure: If a stored evidence row does not decode as an evidence record.
    """
    found: list[Evidence] = []
    for stored in records.list(scope, RecordType.EVIDENCE):
        payload = stored.payload
        if not isinstance(payload, Evidence):
            raise InvalidDocumentFailure(
                "a stored evidence row did not decode as an evidence record",
                record_id=stored.record_id,
                field="payload",
            )
        if payload.attempt_id == attempt_id and payload.rubric_version == rubric_version:
            found.append(payload)
    return tuple(sorted(found, key=lambda record: record.id))


def _disputed_targets(
    records: RecordStore, scope: Scope, evaluation: Evaluation, attempt: Attempt
) -> tuple[_ReviewTarget, ...]:
    """Collect the judged objectives one review argues about, in skill then objective order.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the evidence must be visible in.
        evaluation: The reviewed judgement.
        attempt: The immutable attempt it judged.

    Returns:
        One target per (skill, objective, scope) the judgement minted evidence for. A judgement
        that decided nothing minted nothing, so a review of it targets nothing and only records
        itself.
    """
    evidence = _attempt_evidence(records, scope, attempt.id, evaluation.rubric_version)
    targets = {
        _ReviewTarget(
            skill_id=record.skill_id,
            objective_id=record.objective_id,
            projection_scope=record.scope,
        )
        for record in evidence
        if record.objective_id is not None
    }
    return tuple(
        sorted(
            targets,
            key=lambda target: (target.skill_id, target.objective_id, target.projection_scope),
        )
    )


def _evidence_targets(evidence: Sequence[Evidence]) -> tuple[_ReviewTarget, ...]:
    """Collect the judged objectives a set of evidence records covers, in identifier order.

    Args:
        evidence: Evidence records whose objectives are folded.

    Returns:
        One target per (skill, objective, scope), each once, in identifier order.
    """
    targets = {
        _ReviewTarget(
            skill_id=record.skill_id,
            objective_id=record.objective_id,
            projection_scope=record.scope,
        )
        for record in evidence
        if record.objective_id is not None
    }
    return tuple(
        sorted(
            targets,
            key=lambda target: (target.skill_id, target.objective_id, target.projection_scope),
        )
    )


def _stored_review_notes(
    records: RecordStore, scope: Scope, evaluation_id: EvaluationId, kind: EvaluationReviewKind
) -> tuple[StoredRecord[StrictModel], ...]:
    """Read the current version of every review note one judgement already carries for one kind.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the notes must be visible in.
        evaluation_id: Judgement whose reviews are looked up.
        kind: Review kind looked up; one judgement carries at most one review of each kind.

    Returns:
        The stored notes in identifier order; empty when this judgement holds none.

    Raises:
        InvalidDocumentFailure: If a stored observation row does not decode as an observation.
    """
    found: list[StoredRecord[StrictModel]] = []
    for stored in records.list(scope, RecordType.OBSERVATION):
        payload = stored.payload
        if not isinstance(payload, Observation):
            raise InvalidDocumentFailure(
                "a stored observation row did not decode as an observation record",
                record_id=stored.record_id,
                field="payload",
            )
        key = review_note_key(payload)
        if key is None or key.evaluation_id != evaluation_id or key.kind is not kind:
            continue
        found.append(stored)
    return tuple(found)


def _review_note(stored: StoredRecord[StrictModel]) -> Observation:
    """Return the observation payload of one stored review note.

    Args:
        stored: Stored record already selected as a review note.

    Returns:
        The observation payload.

    Raises:
        InvalidDocumentFailure: If the row did not decode as an observation, which would mean the
            selection and the record disagree.
    """
    payload = stored.payload
    if not isinstance(payload, Observation):
        raise InvalidDocumentFailure(
            "the stored review note is not an Observation contract",
            record_id=stored.record_id,
            field="payload",
        )
    return payload


def _required_review_key(stored: StoredRecord[StrictModel]) -> ReviewNoteKey:
    """Return the review key of one stored review note, refusing a note without one.

    Args:
        stored: Stored review note.

    Returns:
        The decoded review key.

    Raises:
        InvalidDocumentFailure: If the note carries no review key. The record is selected by that
            key, so a missing one is a stored-content or routing defect rather than a learner
            outcome.
    """
    key = review_note_key(_review_note(stored))
    if key is None:
        raise InvalidDocumentFailure(
            "the stored review note does not carry this runtime's review key",
            record_id=stored.record_id,
            field="applicability",
        )
    return key


def _review_key_of_notes(filed: Sequence[StoredRecord[StrictModel]]) -> ReviewNoteKey:
    """Return the one review key the notes of one judgement and kind share.

    A review is one learner's statement about one judgement, so its notes were written together and
    carry one key. Disagreement means the notes were written by different requests, and resolving or
    replaying them as one review would misdescribe both.

    Args:
        filed: Stored review notes of one judgement and kind.

    Returns:
        Their common review key.

    Raises:
        InvalidDocumentFailure: If the notes disagree, which no legal write path can produce.
    """
    keys = {_required_review_key(stored) for stored in filed}
    if len(keys) != 1:
        raise InvalidDocumentFailure(
            "the review notes of one judgement carry different review keys, so they are not one "
            "review",
            field="applicability",
        )
    return next(iter(keys))


def _review_note_version(filed: Sequence[StoredRecord[StrictModel]]) -> int:
    """Return the version the review notes of one judgement share.

    Args:
        filed: Stored review notes of one judgement and kind.

    Returns:
        Their one common version; a review's notes are written together and resolved together.

    Raises:
        InvalidDocumentFailure: If the notes disagree on their version, which no legal write path
            can produce.
    """
    versions = {stored.version for stored in filed}
    if len(versions) != 1:
        raise InvalidDocumentFailure(
            "the review notes of one judgement carry different versions, so no single review "
            "version can be reported",
            field="version",
        )
    return filed[0].version


def _reviewed_skills(targets: Sequence[_ReviewTarget]) -> tuple[SkillId | None, ...]:
    """Return the skills one review's notes are filed for, or `(None,)` when it disputed nothing.

    Args:
        targets: Judged objectives the review argues about.

    Returns:
        The distinct skills in identifier order; a review of a judgement that minted no evidence
        carries one note without a skill, because IDD §5.3 files an observation about a learner
        either way and the review still has to be stored and reviewable.
    """
    skills = tuple(sorted({target.skill_id for target in targets}))
    return skills if skills else (None,)


def _repeats_filed_review(
    filed: Sequence[StoredRecord[StrictModel]],
    *,
    request: EvaluationReviewRequest,
    attempt_id: AttemptId,
    targets: Sequence[_ReviewTarget],
) -> bool:
    """Report whether the review already filed describes this request exactly.

    A replay is recognised by the review's own key plus the facts the learner stated: the
    materiality claim, the words and the reviewed attempt, and the set of skills its notes are filed
    for. The contradiction records a material review raised are derived from the judgement's
    evidence at filing time, so they are not compared: a judgement that has since minted more
    evidence for the same attempt cannot turn a different review into this one, because every stated
    fact has to match as well.

    Args:
        filed: Stored review notes already filed for this judgement and kind.
        request: The request being compared.
        attempt_id: Immutable attempt the reviewed judgement judged.
        targets: Judged objectives the request would argue about.

    Returns:
        True when this request is the review the notes already record.
    """
    notes = tuple(_review_note(stored) for stored in filed)
    keys = tuple(_required_review_key(stored) for stored in filed)
    if any(key.material is not request.material for key in keys):
        return False
    if {note.skill_id for note in notes} != set(_reviewed_skills(targets)):
        return False
    return all(
        note.statement == request.rationale and note.attempt_ids == (attempt_id,) for note in notes
    )


def _filed_review(
    filed: Sequence[StoredRecord[StrictModel]],
    *,
    request: EvaluationReviewRequest,
    attempt_id: AttemptId,
) -> EvaluationReview:
    """Build the contract view of a review that was already filed, exactly as it was filed.

    Args:
        filed: Stored review notes of this judgement and kind.
        request: The replaying request, which names the kind under review.
        attempt_id: Immutable attempt the reviewed judgement judged.

    Returns:
        The review as filed: its stored words, its recorded claim and its filing instant, with no
        superseding evaluation, because a filing never replaces the judgement it reviews.
    """
    key = _review_key_of_notes(filed)
    return EvaluationReview(
        evaluation_id=key.evaluation_id,
        attempt_id=attempt_id,
        kind=request.kind,
        rationale=_review_note(filed[0]).statement,
        material=key.material,
        superseding_evaluation_id=None,
        requested_at=key.requested_at,
    )


def _planned_contradictions(
    *,
    request: EvaluationReviewRequest,
    evaluation: Evaluation,
    attempt: Attempt,
    targets: Sequence[_ReviewTarget],
    observed_at: datetime,
    new_evidence_id: Callable[[], EvidenceId],
) -> tuple[Evidence, ...]:
    """Build every contradicting record one material review raises, before any of them is written.

    Args:
        request: The review being filed.
        evaluation: The reviewed judgement.
        attempt: The immutable attempt it judged.
        targets: Judged objectives the review argues about.
        observed_at: Filing instant from the caller's clock.
        new_evidence_id: Authority minting each identifier; called only for a material review.

    Returns:
        One record per target, in target order; empty for an immaterial review, which argues about
        nothing and therefore lowers nothing.

    Raises:
        ValueError: If the identifier factory is not callable.
        InvalidDocumentFailure: If the judgement does not describe the attempt.
    """
    if not request.material:
        return ()
    if not callable(new_evidence_id):
        raise ValueError("review_evaluation needs a callable evidence identifier factory")
    return tuple(
        dispute_evidence(
            evaluation=evaluation,
            attempt=attempt,
            objective_id=target.objective_id,
            skill_id=target.skill_id,
            scope=target.projection_scope,
            evidence_id=_minted_evidence_id(new_evidence_id),
            observed_at=observed_at,
        )
        for target in targets
    )


def _planned_review_notes(
    *,
    request: EvaluationReviewRequest,
    attempt: Attempt,
    targets: Sequence[_ReviewTarget],
    evidence: Sequence[Evidence],
    requested_at: datetime,
    reviewed_version: int,
    new_observation_id: Callable[[], ObservationId],
) -> tuple[Observation, ...]:
    """Build every review note one filed review writes, before any of them is written.

    Args:
        request: The review being filed.
        attempt: The immutable attempt the reviewed judgement judged.
        targets: Judged objectives the review argues about.
        evidence: The contradicting records the review raises, in target order.
        requested_at: Filing instant from the caller's clock.
        reviewed_version: Record version of the judgement the learner read, which the key records.
        new_observation_id: Authority minting each note identifier.

    Returns:
        One note per reviewed skill, or one note without a skill when the judgement decided nothing.
        Each note is `suspected`: one disagreement is one signal, never a trait (IDD §5.3).

    Raises:
        ValueError: If the identifier factory is not callable; a note cannot be stored without one.
    """
    if not callable(new_observation_id):
        raise ValueError("review_evaluation needs a callable observation identifier factory")
    applicability = review_note_applicability(
        ReviewNoteKey(
            evaluation_id=request.evaluation_id,
            kind=request.kind,
            material=request.material,
            requested_at=requested_at,
            reviewed_version=reviewed_version,
        )
    )
    notes: list[Observation] = []
    for skill_id in _reviewed_skills(targets):
        notes.append(
            Observation(
                id=_minted_observation_id(new_observation_id),
                kind=REVIEW_NOTE_KIND,
                statement=request.rationale,
                skill_id=skill_id,
                status=UNRESOLVED_REVIEW_STATUS,
                evidence_ids=tuple(
                    sorted(
                        record.id
                        for record in evidence
                        if skill_id is None or record.skill_id == skill_id
                    )
                ),
                attempt_ids=(attempt.id,),
                applicability=applicability,
                superseded_by=None,
            )
        )
    return tuple(notes)


def _commit_review_record(
    records: RecordStore, scope: Scope, payload: Evidence | Observation, instant: datetime
) -> None:
    """Write one immutably filed review record at version 1 of its own identifier.

    Args:
        records: Scope-filtered record store; the only write route (ADR-002).
        scope: Journey-scoped authorisation the row belongs to.
        payload: The contradiction or the review note to store.
        instant: Commit instant from the caller's clock, timezone-aware.

    Raises:
        ConflictFailure: If the identifier already exists, which a fresh minted identifier cannot
            legitimately do.
        InvalidDocumentFailure: If the committed row is not the first version of its identifier.
    """
    version = records.put(scope, payload.id, payload, created_at=instant, expected_version=None)
    if version != FIRST_REVIEW_VERSION:
        raise InvalidDocumentFailure(
            "the committed review record is not the first version of its own identifier",
            record_id=payload.id,
            field="version",
        )


def _reproject_reviewed_targets(
    projections: SkillProjectionStore,
    scope: Scope,
    targets: Sequence[_ReviewTarget],
    *,
    stored_at: datetime,
) -> tuple[ProjectionWrite, ...]:
    """Fold every affected skill-scope projection again from the records just written.

    Args:
        projections: The I4.03 projection port.
        scope: Journey-scoped authorisation.
        targets: Judged objectives whose projections are affected.
        stored_at: Commit instant for the derived rows.

    Returns:
        The projection writes, in skill then scope order. A review that changes nothing decidable
        produces identical payload bytes, so the port reports it as no write.

    Raises:
        ValueError: If a projection's required objectives cannot be established.
        ConflictFailure: `STALE_VERSION` if a stored row is newer than the fold's watermark.
    """
    pairs = tuple(sorted({(target.skill_id, target.projection_scope) for target in targets}))
    return tuple(
        project_skill_state(
            projections,
            scope,
            skill_id=skill_id,
            projection_scope=projection_scope,
            required_objective_ids=_required_objectives(
                projections, scope, skill_id, projection_scope, targets
            ),
            stored_at=stored_at,
        )
        for skill_id, projection_scope in pairs
    )


def _required_objectives(
    projections: SkillProjectionStore,
    scope: Scope,
    skill_id: SkillId,
    projection_scope: EvidenceScope,
    targets: Sequence[_ReviewTarget],
) -> tuple[ObjectiveId, ...]:
    """Return the required objectives the projection of one skill at one scope folds.

    A stored projection already states the requirement set it was built under, and a review must not
    narrow it: folding a demonstrated row with a smaller required set would silently promote an
    objective nobody demonstrated. Only when no row exists yet is the set derived from the evidence
    the reviewed judgement minted.

    Args:
        projections: The I4.03 projection port.
        scope: Journey-scoped authorisation.
        skill_id: Canonical skill whose projection is folded.
        projection_scope: Stated scope of the claim.
        targets: Judged objectives the review argues about.

    Returns:
        The required objective identifiers, sorted.

    Raises:
        ValueError: If no row exists and no target names this skill at this scope; there would be
            nothing to project, and a vacuous requirement set is refused by `build_skill_state`.
    """
    stored = projections.stored_projection(scope, skill_id, projection_scope)
    if stored is not None:
        return stored.projection.required_objective_ids
    required = tuple(
        sorted(
            {
                target.objective_id
                for target in targets
                if target.skill_id == skill_id and target.projection_scope == projection_scope
            }
        )
    )
    if not required:
        raise ValueError(
            f"a review of {skill_id} at scope {projection_scope} has no required objective to "
            "project; I4.05 owns the wider requirement set a stored row would state."
        )
    return required


def _named_evidence(
    records: RecordStore, scope: Scope, evidence_ids: Sequence[EvidenceId]
) -> tuple[Evidence, ...]:
    """Read the evidence records one stored note names.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the records must be visible in.
        evidence_ids: Evidence identifiers the note links, in identifier order.

    Returns:
        The records, in the order given.

    Raises:
        NotFoundFailure: If one of them is not visible in the scope.
        InvalidDocumentFailure: If a row is not filed under the evidence record type or does not
            decode as an evidence record.
    """
    found: list[Evidence] = []
    for evidence_id in evidence_ids:
        stored = records.read(scope, evidence_id)
        payload = stored.payload
        if stored.record_type is not RecordType.EVIDENCE or not isinstance(payload, Evidence):
            raise InvalidDocumentFailure(
                "the review note names a record that is not an evidence record",
                record_id=evidence_id,
                field="payload",
            )
        found.append(payload)
    return tuple(found)


def _require_resolving_assessment(
    resolving_evaluation: Evaluation,
    resolving_attempt: Attempt,
    *,
    reviewed_evaluation: Evaluation,
    reviewed_attempt: Attempt,
) -> None:
    """Prove the resolving judgement is a later, independent, adequate assessment of one activity.

    Engine Spec §5.4 allows a later *adequate independent* attempt to resolve an observation, and
    IDD §5.2 forbids treating assistance, a repeated answer or a weak result as one. Every condition
    is checked here, so no caller can resolve a review by naming any record it happens to hold.

    Args:
        resolving_evaluation: Judgement the caller names as the authority.
        resolving_attempt: The attempt that judgement judged.
        reviewed_evaluation: The reviewed judgement, read so its attempt is known.
        reviewed_attempt: The attempt the reviewed judgement judged.

    Raises:
        InvalidDocumentFailure: If the resolving judgement does not describe the resolving attempt,
            or the two attempts answer different activities.
        ValidationFailure: `POLICY_REJECTED` when the resolving attempt is the reviewed attempt, is
            not later, was assisted or is of a method that cannot support demonstration, or when its
            judgement did not publish `met`. A resolution never promotes a self-report.
    """
    _require_evaluation_judged_attempt(resolving_evaluation, resolving_attempt)
    if reviewed_evaluation.activity_id != reviewed_attempt.activity_id:
        raise InvalidDocumentFailure(
            "the reviewed judgement names another activity than its attempt answers",
            record_id=reviewed_evaluation.id,
            field="activity_id",
        )
    if resolving_attempt.activity_id != reviewed_attempt.activity_id:
        raise ValidationFailure(
            ErrorCode.POLICY_REJECTED,
            "the resolving attempt answers another activity than the reviewed judgement; Engine "
            "Spec §5.4 resolves a review with a later attempt of the same activity.",
            details={"field": "activity_id", "record_id": resolving_attempt.id},
        )
    if resolving_attempt.id == reviewed_attempt.id:
        raise ValidationFailure(
            ErrorCode.POLICY_REJECTED,
            "a review is resolved by a later attempt, not by the answer it judged; re-assessing "
            "one attempt supersedes evidence rather than resolving a dispute about it.",
            details={"field": "attempt_id", "record_id": resolving_attempt.id},
        )
    if resolving_attempt.attempt_number <= reviewed_attempt.attempt_number:
        raise ValidationFailure(
            ErrorCode.POLICY_REJECTED,
            "the resolving attempt is not later than the attempt under review; Engine Spec §5.4 "
            "requires a later independent attempt.",
            details={"field": "attempt_number", "record_id": resolving_attempt.id},
        )
    if not attempt_can_demonstrate(resolving_attempt):
        raise ValidationFailure(
            ErrorCode.POLICY_REJECTED,
            "the resolving attempt was assisted or of a method that cannot support demonstration; "
            "IDD §5.2 keeps an assisted answer to practice, so it cannot resolve a dispute.",
            details={"field": "assistance", "record_id": resolving_attempt.id},
        )
    if resolving_evaluation.aggregate is not RubricOutcome.MET:
        raise ValidationFailure(
            ErrorCode.POLICY_REJECTED,
            "the resolving judgement did not publish `met`; Engine Spec §5.4 resolves a review "
            "with an adequate assessment, and a partial or failed answer resolves nothing.",
            details={"field": "aggregate", "record_id": resolving_evaluation.id},
        )


def _clock_value(clock: Callable[[], datetime], *, operation: str) -> datetime:
    """Read the injected clock once and prove it returned a usable instant.

    Args:
        clock: Callable returning the instant the review records.
        operation: Operation name used in the refusal.

    Returns:
        The timezone-aware instant.

    Raises:
        ValueError: If the clock is not callable, or returned a naive datetime. A naive instant
            would compare as local time on one machine and UTC on another.
    """
    if not callable(clock):
        raise ValueError(f"{operation} needs a callable clock")
    instant = clock()
    if instant.utcoffset() is None:
        raise ValueError(f"the {operation} clock must return a timezone-aware datetime")
    return instant


def _minted_evidence_id(new_evidence_id: Callable[[], EvidenceId]) -> EvidenceId:
    """Mint one contradiction identifier through the injected factory and prove its shape.

    Args:
        new_evidence_id: Authority that mints the identifier.

    Returns:
        The validated `evidence:<uuid7>` identifier.

    Raises:
        ValueError: If the factory returns a value D-04 does not allow.
    """
    try:
        return _EVIDENCE_ID_ADAPTER.validate_python(new_evidence_id())
    except ValidationError as error:
        raise ValueError(
            "the evidence identifier factory returned a value D-04 does not allow"
        ) from error


def _minted_observation_id(new_observation_id: Callable[[], ObservationId]) -> ObservationId:
    """Mint one review-note identifier through the injected factory and prove its shape.

    Args:
        new_observation_id: Authority that mints the identifier.

    Returns:
        The validated `observation:<uuid7>` identifier.

    Raises:
        ValueError: If the factory returns a value D-04 does not allow.
    """
    try:
        return _OBSERVATION_ID_ADAPTER.validate_python(new_observation_id())
    except ValidationError as error:
        raise ValueError(
            "the observation identifier factory returned a value D-04 does not allow"
        ) from error
