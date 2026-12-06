"""Mint scoped evidence from accepted evaluations and project one skill state from it.

IDD §5.2 keeps the five public skill states and the deterministic projection rule apart from the
assessment vocabulary, and Engine Spec §5.4 publishes the rule set this module implements. Three
things happen here, and nothing else does.

**Evidence is minted, never inferred.** `mint_evaluation_evidence` turns one committed `Evaluation`
into one `Evidence` record per required objective of the activity it judged, at one stated scope.
Each record carries the method I4.01 derives from the stored answer (`submission_method`), the
assistance the attempt recorded, the rubric version the judgement was made under, the attempt it
came from and the scope the claim is limited to (IDD §5.1). Evidence is minted from an *accepted*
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
`practising`                  Judged practice that is not demonstration: an assisted answer,
                              a partial result, a failed attempt, or a demonstrated objective
                              while another required objective is still missing.
`demonstrated`                Every required objective at this scope is demonstrated by
                              accepted, independent evidence from a judged method whose
                              published aggregate is `met`, with no material conflict.
`needs_review`                Material disagreement: an accepted evaluation contradicting an
                              established demonstration, or a live suspected/confirmed
                              misconception observation about a demonstrated skill.
============================  ==============================================================

Two rules keep the table honest. A completion is exposure, never mastery: `METHOD_CEILINGS` is the
published cap each evidence method can support, and only a judged method whose evaluation published
`met` **and** which `can_support_demonstration` accepts as independent can lift its cap to
`demonstrated`. And an assisted answer stays practice: IDD §5.2 and Engine Spec §5.3 forbid treating
hints, a direct solution or unrecorded assistance as independent mastery, so an assisted success
projects `practising` at most.

No averaging
------------
The state is a fold over a set, not a mean of scores: each objective's state is the strongest state
its supporting evidence can establish (`SUPPORT_LADDER`), the scope state is the strongest objective
state, and a contradiction is a conflict rather than a subtraction. The payload carries no numeric
field besides the contract version and the watermark. A weaker later attempt therefore cannot move a
demonstrated state — it contributes practice the demonstration already outranks — and cannot raise a
practising state either, because only a `met`, independent, judged record can establish
demonstration. It is not
silently averaged away: Engine Spec §5.4 keeps the weak attempt as history, and a contradiction on a
required criterion still sends the projection to review.

Conflict is review, never a winner
----------------------------------
`needs_review` is the one state produced by disagreement rather than by strength. A contradicting
accepted evaluation (`not_met`) that lands on an objective the scope already demonstrates, or a live
`suspected`/`confirmed` `possible_misconception` observation about a demonstrated skill, names its
parties in `conflict_evidence_ids` and `conflict_observation_ids` while `evidence_ids` keeps the
supporting records. Only a demonstration can be contradicted: a failed attempt beside practice is a
weak response rather than a conflict (IDD §5.2 row 4), and it stays practice at that objective.
Neither side of a review is deleted, replaced or outvoted, which is why the projection can be
reviewed instead of trusted. A `resolved` or `superseded` observation no longer conflicts, which
is how a later adequate answer resolves a review (IDD §5.3) without rewriting the history that
produced it.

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
It writes no SQL, opens no connection, reads no clock, mints no identifier of its own and calls no
model. It does not decide readiness, coverage, next actions or exports (I4.05 owns those derived
views), does not handle a learner dispute or a superseding re-assessment (I4.04 owns both, and a
re-assessment of one attempt supersedes evidence explicitly rather than minting a second record for
the same answer), and does not mark an observation confirmed.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final, Protocol, Self

from pydantic import Field, model_validator

from roleward.engine.contracts.assessment import (
    Attempt,
    Evaluation,
    EventWatermark,
    Observation,
    ObservationKind,
    ObservationProposal,
    ObservationStatus,
    ProjectionState,
)
from roleward.engine.contracts.base import PolicyVersion, StrictModel
from roleward.engine.contracts.enums import RubricOutcome, SkillState
from roleward.engine.contracts.evidence import (
    EVIDENCE_POLICY_VERSION,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
    EvidenceScope,
    can_support_demonstration,
)
from roleward.engine.contracts.ids import (
    AttemptId,
    EvidenceId,
    ObjectiveId,
    ObservationId,
    SkillId,
)
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    RecordStore,
    RecordType,
    payload_content_hash,
)
from roleward.engine.runtime.assessment import submission_method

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
    answer, the assistance is the level the attempt recorded, the rubric version is the one the
    judgement was made under, and the attempt is named so a reviewer reaches the exact text the
    evidence came from (IDD §5.1). The caller supplies the identifier so this function stays pure:
    no factory, clock or store is called here.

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
    fold = _Fold(skill_id, projection_scope, required)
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
        _skill_support: Supporting evidence identifier about the skill rather than one objective.
        _skill_state: Strongest supporting state of skill-level evidence.
        _skill_contradictions: Contradicting evidence identifier about the skill itself.
        _misconceptions: Live misconception observations about the skill.
    """

    def __init__(
        self,
        skill_id: SkillId,
        projection_scope: EvidenceScope,
        required: tuple[ObjectiveId, ...],
    ) -> None:
        """Start an empty fold for one skill at one scope.

        Args:
            skill_id: Canonical skill the projection reports.
            projection_scope: Stated scope of the claim.
            required: Required objectives, sorted and duplicate-free.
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
        self._skill_support: set[EvidenceId] = set()
        self._skill_state = SkillState.NOT_ASSESSED
        self._skill_contradictions: set[EvidenceId] = set()
        self._misconceptions: set[ObservationId] = set()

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
        contradicted = evidence.claim_direction is EvidenceClaimDirection.CONTRADICTS
        if evidence.objective_id is None:
            self._skill_support.add(evidence.id)
            if contradicted:
                self._skill_contradictions.add(evidence.id)
                self._skill_state = _stronger(self._skill_state, _contradicted_state(accepted))
                return
            self._skill_state = _stronger(self._skill_state, _supported_state(accepted))
            return
        objective_id = evidence.objective_id
        if objective_id not in self._objective_states:
            raise ValueError(
                f"evidence {evidence.id} is about {objective_id}, which this projection's scope "
                "does not require; folding it would decide an objective the scope never stated."
            )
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
            conflict_evidence |= self._contradictions[objective_id]
        conflict_observations: set[ObservationId] = (
            set(self._misconceptions) if demonstrates_something else set()
        )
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
        provenance `can_support_demonstration` accepts as independent and unassisted; the method's
        published ceiling (`familiar` or `practising`) otherwise. A record that contradicts the
        claim never reaches this function.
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

    Args:
        direction: The claim direction the evaluation published.
        evaluation: Committed evaluation of `attempt`.
        attempt: The immutable attempt the evaluation judged.
        objective: Objective the record is attributed to.
        projection_scope: Stated scope the record is limited to.
        evidence_id: Identifier minted for this record.

    Returns:
        The evidence record; construction proves it references its attempt and names a rubric
        version, as the contract requires.

    Raises:
        InvalidDocumentFailure: If the evaluation does not describe the attempt, or the objective
            targets a concept rather than a skill.
    """
    _require_evaluation_judged_attempt(evaluation, attempt)
    return Evidence(
        id=evidence_id,
        skill_id=_skill_target(objective),
        objective_id=objective.id,
        scope=projection_scope,
        method=submission_method(attempt),
        claim_direction=direction,
        assistance_level=attempt.assistance,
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
