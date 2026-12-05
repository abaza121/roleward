"""Attempt, evaluation, observation, skill projection and readiness contracts (plan §7.1).

IDD §5 draws the line this module keeps. Documented experience, assessed ability and evidence
quality stay independent (IDD §5.1), so nothing here can promote a skill from a completion, a
self-report or a model's own summary: an `Attempt` is the learner's frozen submission, an
`Evaluation` is a per-criterion judgement whose aggregate the *runtime* computes, and a
`SkillProjection` is a derived state that only accepted evidence can move (IDD §5.2).

Three rules are enforced structurally rather than described.

**The rubric is frozen before the attempt.** IDD §7.2 requires the rubric to be frozen before the
learner submits work and PRD §5 rule 1 makes its version part of an attempt's immutable provenance,
so `Attempt` requires both a `lesson_version` and a `rubric_version` with no default, and
`require_rubric_matches_attempt` refuses an attempt judged against any other rubric record or
version of its activity.

**A judgement points at exact text.** IDD §5.1 requires a criterion judgement to "point to the
actual response excerpt or artefact observation", and IDD §5.3 adds that the application rather than
the model "checks the actual excerpt". A `ResponseExcerpt` is therefore a typed range — offsets plus
the exact excerpt they address — never free text: construction proves the width, and `verify` proves
the content against the submitted response, rejecting a fabricated or out-of-range span.

**The aggregate is published, not generated.** IDD §7.3 requires the runtime to "Aggregate using
published rules rather than a new LLM-generated threshold", so `AssessorProposal` has no aggregate
field at all and `aggregate_criterion_results` is the one deterministic rule set. The model proposes
per-criterion outcomes and observations; the runtime computes the verdict, mints the evidence and
decides what the projection may show (I4.02/I4.03).

Projection vocabulary is closed and separate from the assessment vocabulary. IDD §5.2's public
states are reported through `ProjectionState`, where a skill the engine knows nothing about is
`unknown` rather than asserted, and readiness coverage uses IDD §7.3's `adequate`, `partial` and
`missing`. Neither vocabulary has a percentage, a confidence score or a hiring probability, because
IDD §5.1 rejects invented confidence percentages and IDD §7.3 forbids reporting hiring likelihood at
all.

Timestamps (`submitted_at`, `evaluated_at`) are supplied by the caller's injected clock rather than
read here, so a contract stays pure and a test is reproducible. Nothing in this module performs I/O,
selects an identifier or reads a clock.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Self

from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from .base import ModelIdentifier, PlainProse, PolicyVersion, PromptVersion, StrictModel
from .enums import ErrorCode, RubricOutcome, SkillState
from .envelope import RecordVersion
from .evidence import AssistanceLevel, EvidenceScope, RubricVersion
from .ids import (
    ActivityId,
    AttemptId,
    ConceptId,
    EvaluationId,
    EvidenceId,
    ObjectiveId,
    ObservationId,
    PlanId,
    RequirementId,
    RubricId,
    RunId,
    SessionId,
    SkillId,
)
from .knowledge import ContractValidationError
from .planning import Rubric, RubricCriterionId
from .requirements import RequirementPriority

#: Zero-based Unicode code-point offset into a submitted response (Engine Spec §3.2 convention).
ResponseOffset = Annotated[int, Field(ge=0, strict=True)]

#: The exact submitted text one criterion judgement points at.
ResponseExcerptText = Annotated[str, StringConstraints(min_length=1)]

#: Submitted answer text. IDD §7.3 and I4.01 make a response text, never executed code.
#:
#: `pattern=r"\S"` rejects a whitespace-only submission without changing what is stored, the same
#: rule a session turn follows: an answer of spaces asserts nothing and would still be judged.
AttemptResponse = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]

#: One-based ordinal of an attempt within its activity (I4.01 "attempt number").
AttemptNumber = Annotated[int, Field(ge=1, strict=True)]

#: The event watermark a projection was rebuilt to (Engine Spec §3.1 `ProgressProjection`).
EventWatermark = Annotated[int, Field(ge=0, strict=True)]

#: Applicability of one observation, for example the lesson it was noticed in (IDD §5.3).
ObservationApplicability = Annotated[str, StringConstraints(min_length=1)]


class ResponseExcerpt(StrictModel):
    """One exact range of a submitted response, with the text it addresses.

    It is the assessment counterpart of `SourceSpan`: offsets are zero-based Unicode code-point
    indices with an exclusive end, `start < end`, and the excerpt is exactly `response[start:end]`.
    Construction proves the width, which catches a retyped passage immediately; `verify` proves the
    content against the stored response, which is the check IDD §5.3 assigns to the application.

    Attributes:
        start: Code-point offset of the first excerpt character.
        end: Exclusive code-point offset of the last excerpt character; strictly greater than
            `start`.
        excerpt: The exact response text; at construction it must be `end - start` code points
            wide, and `verify` proves it is the slice at those offsets.
    """

    start: ResponseOffset
    end: ResponseOffset
    excerpt: ResponseExcerptText

    @model_validator(mode="after")
    def _excerpt_matches_its_width(self) -> Self:
        """Require an ordered, non-empty range whose excerpt is exactly as wide as the span.

        Returns:
            The validated excerpt unchanged.

        Raises:
            ValueError: If the span is empty or inverted, or if the excerpt width disagrees with
                the offsets — the first sign of an excerpt that was typed rather than sliced.
        """
        if self.start >= self.end:
            raise ValueError(
                "a response excerpt must satisfy start < end with an exclusive end; got "
                f"start={self.start} and end={self.end}. IDD §5.1 requires a judgement to point at "
                "response text, and an empty span points at nothing."
            )
        if len(self.excerpt) != self.end - self.start:
            raise ValueError(
                f"response excerpt is {len(self.excerpt)} code points but "
                f"[{self.start}:{self.end}] is {self.end - self.start}; the excerpt must equal the "
                "slice of the submitted response it addresses."
            )
        return self

    @classmethod
    def build(cls, *, response_text: str, start: int, end: int) -> ResponseExcerpt:
        """Build an excerpt by slicing the submitted response at the given offsets.

        Args:
            response_text: The stored response text, exactly as the learner submitted it.
            start: Code-point offset of the first excerpt character.
            end: Exclusive code-point offset of the last excerpt character.

        Returns:
            The excerpt whose text equals `response_text[start:end]`, so a caller never retypes it.

        Raises:
            ContractValidationError: If the offsets fall outside the response text. The message
                reports offsets and lengths only: the response is learner content and never appears
                in an error (D-06).
        """
        if end > len(response_text):
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"response excerpt [{start}:{end}] ends after the {len(response_text)}-code-point "
                "response; IDD §5.3 requires the application to check the excerpt against the "
                "stored answer.",
            )
        return cls(start=start, end=end, excerpt=response_text[start:end])

    def verify(self, response_text: str) -> ResponseExcerpt:
        """Prove that `excerpt` is the slice of the response at this excerpt's offsets.

        Args:
            response_text: The stored response text, exactly as the learner submitted it.

        Returns:
            This excerpt, so a verification can be chained into an evaluation.

        Raises:
            ContractValidationError: If the range runs past the end of the response, or if the
                slice differs from `excerpt` (a fabricated or edited excerpt). The message reports
                offsets and lengths only, never the response or the excerpt text.
        """
        if self.end > len(response_text):
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"response excerpt [{self.start}:{self.end}] ends after the "
                f"{len(response_text)}-code-point response; IDD §5.3 requires the excerpt to "
                "address the submitted answer.",
            )
        slice_text = response_text[self.start : self.end]
        if slice_text != self.excerpt:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"response excerpt does not equal response_text[{self.start}:{self.end}] "
                f"(excerpt {len(self.excerpt)} code points, slice {len(slice_text)}); IDD §5.3 "
                "requires the judgement to quote the exact submitted text.",
            )
        return self


class CriterionResult(StrictModel):
    """One criterion's outcome, with the response text it rests on and the reason for it.

    IDD §5.3's illustrative assessment event gives each criterion result three parts — the result,
    the response excerpt and the rationale — and IDD §5.1 requires qualitative reasons rather than
    an invented confidence percentage. A result is therefore always a closed `RubricOutcome` plus
    the exact excerpt and a reason; there is no numeric score field to average.

    Attributes:
        criterion_id: Criterion of the frozen rubric this result judges (I4.02 "known criterion
            IDs").
        outcome: Closed rubric outcome; never a satisfaction or confidence score (IDD §5.2, §5.1).
        response_excerpt: Exact submitted text the judgement points at (IDD §5.1, §5.3).
        rationale: Why the outcome was given, one paragraph (IDD §5.1 "with reasons").
    """

    criterion_id: RubricCriterionId
    outcome: RubricOutcome
    response_excerpt: ResponseExcerpt
    rationale: PlainProse


class EvaluatorProvenance(StrictModel):
    """Which prompt, model and run produced one evaluation (IDD §5.3; Engine Spec §3.1).

    IDD §5.3 requires the evaluation record to store "model and prompt versions, run ID", because
    IDD §6.4 forbids silently changing old grades when the provider changes. It records provenance
    only: no key, endpoint or prompt text, so a stored evaluation is safe to read and cannot
    redirect a later call.

    Attributes:
        prompt_version: Version of the assessor prompt, for example `assessor/v1`.
        model: Provider model identifier recorded for provenance.
        run_id: `run:<uuid7>` operation run the evaluation belongs to.
    """

    prompt_version: PromptVersion
    model: ModelIdentifier
    run_id: RunId


class Attempt(StrictModel):
    """One immutable submission of a learner's work (Engine Spec §3.1; I4.01; plan §7.1).

    Engine Spec §4.5 makes an attempt immutable and versioned: "A new attempt is a new ID even when
    the answer is identical. A retry of the same submission is the same ID." I4.01 adds the fields
    that make it reviewable — an expected lesson and rubric version, bounded text, an attempt
    the activity and session it belongs to, and an assistance classification. Submitted code is
    text reviewed statically, never executed, and the assistance level keeps an assisted answer from
    ever counting as independent demonstration (IDD §5.2).

    Attributes:
        id: `attempt:<uuid7>` identifier (D-04).
        activity_id: Activity the submission answers.
        session_id: Session it was submitted in, or `None` for an attempt submitted outside one.
        lesson_version: Exact lesson version the learner worked through. Required, so a later
            lesson revision cannot be read as the one the answer was written for (LKRES §3).
        rubric_id: Rubric record the attempt is judged against (plan §7.1: the rubric is keyed by
            activity).
        rubric_version: Exact rubric version frozen before submission (PRD §5 rule 1; IDD §7.2).
            Required, and `require_rubric_matches_attempt` proves it is the rubric's own version.
        attempt_number: One-based ordinal of this attempt within the activity.
        response: The submitted work as text: a written explanation, pasted code or an artefact
            reference (IDD §5.1). Never executed and never sent to a shell.
        assistance: Assistance the learner received, recorded so an assisted answer stays
            distinguishable from an independent one (Engine Spec §5.3; IDD §5.2).
        submitted_at: Submission instant, supplied by the caller's clock; must carry a timezone.
    """

    id: AttemptId
    activity_id: ActivityId
    session_id: SessionId | None = None
    lesson_version: RecordVersion
    rubric_id: RubricId
    rubric_version: RubricVersion
    attempt_number: AttemptNumber
    response: AttemptResponse
    assistance: AssistanceLevel
    submitted_at: AwareDatetime


def require_rubric_matches_attempt(rubric: Rubric, attempt: Attempt) -> None:
    """Refuse an attempt that is not judged by the rubric record frozen for its activity.

    Pure: no I/O and no clock. IDD §7.2 freezes the rubric before submission and PRD §5 rule 1 makes
    its version part of the attempt's provenance, so the two must agree on both the record and the
    version. A single model cannot check this from its own fields: the attempt names the rubric by
    reference, so the rubric is the second argument.

    Args:
        rubric: Frozen rubric record read for the attempt's activity.
        attempt: Submitted attempt about to be judged.

    Raises:
        ContractValidationError: With `UNKNOWN_REFERENCE` when the rubric judges another activity
            and with `STALE_VERSION` when the attempt names another rubric version. Neither message
            carries response text (D-06).
    """
    if rubric.activity_id != attempt.activity_id:
        raise ContractValidationError(
            ErrorCode.UNKNOWN_REFERENCE,
            f"rubric {rubric.id} judges activity {rubric.activity_id} but the attempt answers "
            f"{attempt.activity_id}; plan §7.1 keys each rubric by the activity it judges.",
        )
    if rubric.version != attempt.rubric_version:
        raise ContractValidationError(
            ErrorCode.STALE_VERSION,
            f"attempt names rubric version {attempt.rubric_version} but the frozen rubric "
            f"{rubric.id} is version {rubric.version}; PRD §5 rule 1 freezes the rubric before "
            "submission, so an attempt cannot be judged by a later version.",
        )


class ObservationKind(StrEnum):
    """What kind of memory one observation records (IDD §5.3).

    IDD §5.3 names the useful kinds in one sentence: "a preferred explanation style, a specific
    confusion, a successful reasoning pattern or a prior exercise outcome". Each member is one of
    those, and none is a psychological profile — IDD §5.3 forbids "psychological profiling and
    unnecessary sensitive attributes".

    Attributes:
        LEARNING_PREFERENCE: A preferred explanation style (IDD §5.3).
        POSSIBLE_MISCONCEPTION: A specific confusion the answer suggests (IDD §5.3).
        SUCCESSFUL_REASONING_PATTERN: A reasoning pattern that worked (IDD §5.3).
        EXERCISE_OUTCOME: The outcome of a prior exercise (IDD §5.3).
    """

    LEARNING_PREFERENCE = "learning_preference"  # IDD §5.3 "preferred explanation style".
    POSSIBLE_MISCONCEPTION = "possible_misconception"  # IDD §5.3 "a specific confusion".
    SUCCESSFUL_REASONING_PATTERN = "successful_reasoning_pattern"  # IDD §5.3 "successful pattern".
    EXERCISE_OUTCOME = "exercise_outcome"  # IDD §5.3 "a prior exercise outcome".


class ObservationStatus(StrEnum):
    """Lifecycle of one observation (IDD §5.3).

    IDD §5.3 fixes the vocabulary: observations are stored with "status (`suspected`, `confirmed`,
    `resolved`, `superseded`)". It also fixes the default: "A single ambiguous answer creates a
    suspected misconception, not a permanent trait", and later correct answers resolve it without
    rewriting the history.

    Attributes:
        SUSPECTED: A single signal; never a permanent label (IDD §5.3).
        CONFIRMED: Established by accepted evidence (IDD §5.3).
        RESOLVED: A later answer resolved it (IDD §5.3 "Later correct answers may resolve it").
        SUPERSEDED: Replaced by another observation, which the record names (IDD §5.3).
    """

    SUSPECTED = "suspected"  # IDD §5.3.
    CONFIRMED = "confirmed"  # IDD §5.3.
    RESOLVED = "resolved"  # IDD §5.3.
    SUPERSEDED = "superseded"  # IDD §5.3.


class ObservationProposal(StrictModel):
    """One observation a model proposes, before the runtime assigns it a status and evidence.

    IDD §5.3's illustrative event carries `proposed_observations` with a `suspected` status, and
    mints "suspected observations only". The proposal therefore has no status and no identifier: a
    model cannot confirm its own suspicion, and the runtime decides what a single signal is worth.

    Attributes:
        kind: What kind of memory this is (IDD §5.3).
        statement: The observation, one paragraph a reviewer can read.
        concept_id: Canonical concept the observation is about, when it names one (IDD §3.2
            `Observation` "concept ID").
        skill_id: Canonical skill the observation is about, when it names one.
        applicability: Where the observation applies, for example the lesson it was noticed in
            (IDD §5.3 "applicability").
    """

    kind: ObservationKind
    statement: PlainProse
    concept_id: ConceptId | None = None
    skill_id: SkillId | None = None
    applicability: ObservationApplicability


class Observation(StrictModel):
    """One typed, scoped observation with its evidence and lifecycle (IDD §3.2, §5.3).

    IDD §5.3 requires observations to be stored "as typed observations with evidence, applicability
    and status", and IDD §3.2 makes them private learner records with a concept reference. The model
    enforces the two lifecycle rules a single record can prove: a superseded observation names its
    successor, and a confirmed observation rests on evidence rather than on one ambiguous answer.

    Attributes:
        id: `observation:<uuid7>` identifier (D-04).
        kind: What kind of memory this is (IDD §5.3).
        statement: The observation, one paragraph.
        concept_id: Canonical concept it is about, when it names one (IDD §3.2).
        skill_id: Canonical skill it is about, when it names one.
        status: Lifecycle state (IDD §5.3).
        evidence_ids: Accepted evidence records it rests on, each once (IDD §5.3 "with evidence").
        attempt_ids: Attempts it was noticed in, each once; a suspected observation may rest on an
            attempt alone (IDD §5.3).
        applicability: Where the observation applies (IDD §5.3).
        superseded_by: The observation that replaced it, required exactly when the status is
            `superseded` (IDD §5.3).
    """

    id: ObservationId
    kind: ObservationKind
    statement: PlainProse
    concept_id: ConceptId | None = None
    skill_id: SkillId | None = None
    status: ObservationStatus
    evidence_ids: tuple[EvidenceId, ...] = ()
    attempt_ids: tuple[AttemptId, ...] = ()
    applicability: ObservationApplicability
    superseded_by: ObservationId | None = None

    @model_validator(mode="after")
    def _rests_on_something_it_was_noticed_in(self) -> Self:
        """Require at least one evidence or attempt reference.

        Returns:
            The validated observation unchanged.

        Raises:
            ValueError: If the observation names neither evidence nor an attempt. IDD §5.3 stores
                observations with evidence and applicability, so an unreferenced observation would
                be an opinion about the learner with nothing to check.
        """
        if not self.evidence_ids and not self.attempt_ids:
            raise ValueError(
                "an observation references the evidence or attempt it was noticed in; IDD §5.3 "
                "stores observations with evidence, and an unreferenced one could not be reviewed "
                "or withdrawn when the source record is deleted."
            )
        return self

    @model_validator(mode="after")
    def _lists_each_reference_once(self) -> Self:
        """Refuse duplicate evidence or attempt references.

        Returns:
            The validated observation unchanged.

        Raises:
            ValueError: If an evidence or attempt reference is repeated, which would count one
                signal twice and make the observation look better supported than it is.
        """
        for label, identifiers in (
            ("evidence", self.evidence_ids),
            ("attempts", self.attempt_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"an observation references each {label} record once; IDD §5.3 keeps the "
                    "history exact, and a repeated reference would double-count one signal."
                )
        return self

    @model_validator(mode="after")
    def _lifecycle_is_coherent(self) -> Self:
        """Require the supersession and confirmation rules to hold.

        Returns:
            The validated observation unchanged.

        Raises:
            ValueError: If the status is `superseded` without a successor, if a successor is named
                by any other status, if the successor is the observation itself, or if a `confirmed`
                observation rests on attempts alone. IDD §5.3 resolves an observation with a later
                one and keeps a single ambiguous answer suspected.
        """
        if self.status is ObservationStatus.SUPERSEDED:
            if self.superseded_by is None:
                raise ValueError(
                    f"observation {self.id} is superseded but names no successor; IDD §5.3 keeps "
                    "the history, so a superseded observation must say which one replaced it."
                )
        elif self.superseded_by is not None:
            raise ValueError(
                f"observation {self.id} names a successor while its status is "
                f"{self.status.value}; IDD §5.3 only records a successor on a superseded "
                "observation."
            )
        if self.superseded_by == self.id:
            raise ValueError(
                f"observation {self.id} cannot supersede itself; IDD §5.3 replaces an observation "
                "with a later one, so the successor must be a different record."
            )
        if self.status is ObservationStatus.CONFIRMED and not self.evidence_ids:
            raise ValueError(
                f"observation {self.id} is confirmed but rests on attempts alone; IDD §5.3 keeps a "
                "single ambiguous answer suspected, so confirmation needs accepted evidence."
            )
        return self


class EvaluationReviewKind(StrEnum):
    """What kind of review a learner filed against an evaluation (I4.04; IDD §7.2).

    I4.04 implements "a learner dispute or correction", and IDD §5.2 keeps both visible: "User
    disputes do not erase previous evaluations or automatically prove competence".

    Attributes:
        DISPUTE: The learner challenges a judgement (I4.04; IDD §5.2).
        CORRECTION: The learner supplies a correction, for example a reviewed claim (I4.04).
    """

    DISPUTE = "dispute"  # I4.04; IDD §5.2 "User disputes".
    CORRECTION = "correction"  # I4.04; IDD §5.2 "reviewed correction".


class EvaluationReview(StrictModel):
    """One dispute or correction filed against an evaluation (I4.04; IDD §5.2).

    A review has no identifier of its own: D-04 defines no `review:` prefix, so it is keyed by the
    evaluation it reviews plus its kind and is recorded as an event. I4.04 keeps the original
    and evaluation, creates a superseding evaluation where the review changes the judgement, and
    marks the affected projection `needs_review` when the review is material.

    Attributes:
        evaluation_id: `evaluation:<uuid7>` evaluation under review.
        attempt_id: `attempt:<uuid7>` attempt it judged, so the review keeps the submission
        kind: Whether the learner disputes the judgement or supplies a correction.
        rationale: What the learner says, one paragraph.
        material: Whether the review is material enough to send the projection to review (I4.04).
        superseding_evaluation_id: Evaluation that replaced the reviewed one, or `None` while the
            review is unresolved (I4.04 "a later independent attempt may resolve").
        requested_at: When the review was requested, supplied by the caller's clock.
    """

    evaluation_id: EvaluationId
    attempt_id: AttemptId
    kind: EvaluationReviewKind
    rationale: PlainProse
    material: bool
    superseding_evaluation_id: EvaluationId | None = None
    requested_at: AwareDatetime

    @model_validator(mode="after")
    def _supersession_names_another_evaluation(self) -> Self:
        """Refuse a review that supersedes the evaluation it reviews.

        Returns:
            The validated review unchanged.

        Raises:
            ValueError: If `superseding_evaluation_id` equals `evaluation_id`. IDD §5.2 preserves
                both evaluations, so a review cannot replace its own subject in place.
        """
        if self.superseding_evaluation_id == self.evaluation_id:
            raise ValueError(
                "a review supersedes its evaluation with a different record; IDD §5.2 requires "
                "both the original and the revised evaluation to remain, so the review cannot "
                "point at itself."
            )
        return self


class Evaluation(StrictModel):
    """One immutable, per-criterion judgement of an attempt (IDD §3.2; plan §7.1).

    IDD §3.2 defines an Evaluation as the assessor's judgement of an attempt with "criterion
    results, rationale, model/prompt metadata, disputes", and IDD §7.3 requires the aggregate to be
    computed by published rules. The aggregate is therefore a stored result of
    `aggregate_criterion_results`, not a model opinion: `AssessorProposal` has no field for it.

    Attributes:
        id: `evaluation:<uuid7>` identifier (D-04).
        attempt_id: Attempt judged (IDD §3.3 `EVALUATES`).
        activity_id: Activity the attempt answers, so a projection can link the judgement without
            re-reading the attempt.
        rubric_id: Frozen rubric record the criteria came from (plan §7.1).
        rubric_version: Exact rubric version judged, which must be the attempt's own version.
        criterion_results: One result per rubric criterion, at least one.
        aggregate: Verdict computed from the criterion results by the published rule set
            (IDD §7.3), never asserted by the assessor. `aggregate_criterion_results` is the one
            producer of this value: a single record cannot re-derive it without the rubric, so the
            runtime computes it before constructing the evaluation and a reader re-derives it from
            the rubric named by `rubric_id` and `rubric_version`.
        observation_ids: Observations the judgement revealed, each once (IDD §3.3 `REVEALS`).
        feedback: What the learner reads, one paragraph, written from the criterion results.
        provenance: Prompt, model and run that produced the judgement (IDD §5.3).
        evaluated_at: Assessment instant, supplied by the caller's clock.
    """

    id: EvaluationId
    attempt_id: AttemptId
    activity_id: ActivityId
    rubric_id: RubricId
    rubric_version: RubricVersion
    criterion_results: tuple[CriterionResult, ...] = Field(min_length=1)
    aggregate: RubricOutcome
    observation_ids: tuple[ObservationId, ...] = ()
    feedback: PlainProse
    provenance: EvaluatorProvenance
    evaluated_at: AwareDatetime

    @model_validator(mode="after")
    def _results_and_observations_are_distinct(self) -> Self:
        """Refuse a repeated criterion result or a repeated observation reference.

        Returns:
            The validated evaluation unchanged.

        Raises:
            ValueError: If two results judge one criterion, or if an observation is referenced
                twice. I4.02 requires exactly one result per criterion, and a repeated observation
                would count one finding twice.
        """
        criterion_ids = [result.criterion_id for result in self.criterion_results]
        if len(set(criterion_ids)) != len(criterion_ids):
            raise ValueError(
                "an evaluation returns exactly one result per criterion; I4.02 rejects a second "
                "judgement of the same criterion, because the aggregate would depend on which one "
                "was read."
            )
        if len(set(self.observation_ids)) != len(self.observation_ids):
            raise ValueError(
                "an evaluation references each observation once; IDD §3.3 makes `REVEALS` a typed "
                "edge, and a repeated reference would count one finding twice."
            )
        return self


class AssessorProposal(StrictModel):
    """The one per-criterion judgement and observation set an assessor model returns (I4.02).

    I4.02 validates that the proposal covers "exactly one result per criterion, known criterion IDs,
    enum results, exact response excerpts, matching rubric version, no model overall grade, and
    observations that reference known concepts". The absence of an aggregate field is the structural
    part of "no model overall grade": a model cannot state a verdict, so IDD §7.3's published rule
    set is the only source of one.

    Attributes:
        criterion_results: One result per criterion, each carrying its exact response excerpt.
        observations: Observations the judgement suggests, each recorded as suspected by the runtime
            rather than confirmed by the model (IDD §5.3).
        feedback: What the learner reads, one paragraph.
    """

    criterion_results: tuple[CriterionResult, ...] = Field(min_length=1)
    observations: tuple[ObservationProposal, ...] = ()
    feedback: PlainProse

    @model_validator(mode="after")
    def _results_are_distinct(self) -> Self:
        """Refuse a proposal that judges one criterion twice.

        Returns:
            The validated proposal unchanged.

        Raises:
            ValueError: If two results name one criterion. I4.02 requires exactly one result per
                criterion, so a duplicate would leave the verdict for that criterion undefined.
        """
        criterion_ids = [result.criterion_id for result in self.criterion_results]
        if len(set(criterion_ids)) != len(criterion_ids):
            raise ValueError(
                "an assessor proposal returns exactly one result per criterion; I4.02 rejects two "
                "judgements of the same criterion before any aggregate is computed."
            )
        return self


def aggregate_criterion_results(
    rubric: Rubric, results: Sequence[CriterionResult]
) -> RubricOutcome:
    """Compute the published aggregate verdict for one set of criterion results.

    Pure and deterministic: no I/O, no clock, no randomness and no model involvement. IDD §7.3
    requires the runtime to "Aggregate using published rules rather than a new LLM-generated
    threshold", and I4.02 states the rule these lines implement, in order: all required met gives
    `met`; a critical failure gives `not_met`; missing critical evidence gives
    `insufficient_evidence`; otherwise the verdict is `partially_met` when any required criterion
    made progress, `not_met` when every required criterion failed, and `insufficient_evidence` when
    no required criterion could be judged. Optional criteria never change the verdict.

    Args:
        rubric: Frozen rubric whose required and critical flags decide the verdict.
        results: One result per rubric criterion, in any order.

    Returns:
        The aggregate `RubricOutcome`.

    Raises:
        ContractValidationError: With `UNKNOWN_REFERENCE` when a result names a criterion the rubric
            does not declare, and with `INVALID_DOCUMENT` when a criterion has no result or two.
            I4.02 requires the results to cover the rubric exactly once.
    """
    # Step 1: the results must cover the rubric exactly once, so a verdict is about every criterion
    # and no criterion twice. `by_id` collapsing a duplicate is why the length check comes below.
    by_id = {result.criterion_id: result.outcome for result in results}
    declared = {criterion.id for criterion in rubric.criteria}
    unknown = set(by_id) - declared
    if unknown:
        raise ContractValidationError(
            ErrorCode.UNKNOWN_REFERENCE,
            f"rubric {rubric.id} version {rubric.version} declares no criterion "
            f"{', '.join(sorted(unknown))}; I4.02 rejects a judgement of an unknown criterion.",
        )
    missing = declared - set(by_id)
    if missing or len(by_id) != len(results):
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"rubric {rubric.id} version {rubric.version} requires exactly one result per "
            f"criterion; {', '.join(sorted(missing)) or 'a repeated criterion'} has no single "
            "result, so the aggregate cannot be published (I4.02).",
        )
    # Step 2: the rules apply in the order I4.02 publishes them; optional criteria never decide.
    required = [criterion for criterion in rubric.criteria if criterion.required]
    if all(by_id[criterion.id] is RubricOutcome.MET for criterion in required):
        return RubricOutcome.MET
    # A critical failure outranks a partial pass, because the rubric says so explicitly.
    critical = [criterion for criterion in required if criterion.critical]
    if any(by_id[criterion.id] is RubricOutcome.NOT_MET for criterion in critical):
        return RubricOutcome.NOT_MET
    if any(by_id[criterion.id] is RubricOutcome.INSUFFICIENT_EVIDENCE for criterion in critical):
        return RubricOutcome.INSUFFICIENT_EVIDENCE
    # Step 3: with no critical rule triggered, any progress on a required criterion is partial work.
    progressed = {
        RubricOutcome.MET,
        RubricOutcome.PARTIALLY_MET,
    }
    if any(by_id[criterion.id] in progressed for criterion in required):
        return RubricOutcome.PARTIALLY_MET
    # Step 4: nothing progressed, so a required failure is a failure; otherwise evidence was thin.
    if any(by_id[criterion.id] is RubricOutcome.NOT_MET for criterion in required):
        return RubricOutcome.NOT_MET
    return RubricOutcome.INSUFFICIENT_EVIDENCE


class ProjectionState(StrEnum):
    """The closed vocabulary a skill projection reports (IDD §5.2; plan §7.1).

    IDD §5.2's five public states are `not_assessed`, `familiar`, `practising`, `demonstrated` and
    `needs_review`. A projection states what the engine *knows* about a skill at a scope, so a skill
    nothing supports is reported as `unknown` — IDD §5.1's "missing mention is unknown" and IDD
    §5.2's "remain practising or unknown" — rather than as an assessment the learner never had.
    There is deliberately no percentage, level or confidence member: IDD §5.1 rejects invented
    confidence percentages and IDD §7.3 forbids a hiring probability.

    Attributes:
        DEMONSTRATED: Required objective criteria were met by accepted, independent evidence at the
            stated scope (IDD §5.2 row 3).
        PRACTISING: The learner is working on the skill (IDD §5.2 row 2).
        FAMILIAR: A reviewed claim or self-report supports familiarity, not competence (IDD §5.2
            row 1).
        NEEDS_REVIEW: Conflicting or disputed evidence makes the state material to review (IDD §5.2
            row 5).
        UNKNOWN: Nothing supports a state at this scope; IDD §5.1's "missing mention is unknown".
    """

    DEMONSTRATED = "demonstrated"  # IDD §5.2 row 3.
    PRACTISING = "practising"  # IDD §5.2 row 2.
    FAMILIAR = "familiar"  # IDD §5.2 row 1.
    NEEDS_REVIEW = "needs_review"  # IDD §5.2 row 5.
    UNKNOWN = "unknown"  # IDD §5.1 "missing mention is unknown"; IDD §5.2.

    @classmethod
    def for_skill_state(cls, state: SkillState) -> ProjectionState:
        """Map one assessment-layer skill state to its projected report value.

        The two vocabularies are not identical by design: `SkillState` describes the evidence layer
        (IDD §5.2 table), while a projection reports what is known at a scope. `not_assessed` and
        `unknown` are the same absence of knowledge, so the projection spells it `unknown` and no
        projected state ever claims an assessment the learner did not receive.

        Args:
            state: Public skill state from the evidence layer.

        Returns:
            The matching projection state; every member has exactly one counterpart.
        """
        if state is SkillState.NOT_ASSESSED:
            return cls.UNKNOWN
        return cls(state.value)


class SkillProjection(StrictModel):
    """The derived skill state for one scope, with its evidence and watermark (plan §7.2).

    Engine Spec §3.1 makes a projection derived data: "event watermark, policy version, relevant
    record versions, coverage and supporting evidence IDs". I4.03 rebuilds it purely from accepted
    records, so a stored projection always names the watermark it was rebuilt to and the evidence it
    rests on, and the two rules a single record can prove are enforced here: `demonstrated` cannot
    exist without evidence, and `unknown` carries none.

    Attributes:
        skill_id: Canonical skill the projection reports.
        state: Closed projected state (IDD §5.2; see `ProjectionState`).
        scope: Stated scope of the claim; IDD §5.2 allows `demonstrated` only at a stated scope.
        policy_version: Evidence policy version the projection was computed under (plan §7.2).
        watermark: Event watermark the projection was rebuilt to (Engine Spec §3.1; C3).
        evidence_ids: Accepted evidence records supporting the state, each once.
        objective_ids: Objectives covered at this scope, each once.
    """

    skill_id: SkillId
    state: ProjectionState
    scope: EvidenceScope
    policy_version: PolicyVersion
    watermark: EventWatermark
    evidence_ids: tuple[EvidenceId, ...] = ()
    objective_ids: tuple[ObjectiveId, ...] = ()

    @model_validator(mode="after")
    def _state_matches_its_evidence(self) -> Self:
        """Require `demonstrated` to rest on evidence and `unknown` to claim none.

        Returns:
            The validated projection unchanged.

        Raises:
            ValueError: If a `demonstrated` projection names no evidence, if an `unknown` one names
                evidence, or if an evidence or objective is listed twice. IDD §5.2 permits
                `demonstrated` only on sufficient accepted evidence, and a projection that reports a
                promotion without evidence is exactly the false promotion T19 forbids.
        """
        if self.state is ProjectionState.DEMONSTRATED and not self.evidence_ids:
            raise ValueError(
                f"skill {self.skill_id} is projected as demonstrated with no supporting evidence; "
                "IDD §5.2 requires sufficient accepted evidence and T19 forbids a promotion from "
                "completion alone."
            )
        if self.state is ProjectionState.UNKNOWN and self.evidence_ids:
            raise ValueError(
                f"skill {self.skill_id} is projected as unknown while naming evidence; IDD §5.1 "
                "treats an unsupported skill as unknown, so a projection that claims both is "
                "contradicting itself."
            )
        for label, identifiers in (
            ("evidence", self.evidence_ids),
            ("objectives", self.objective_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"a projection lists each {label} record once; a repeated reference would "
                    "count one supporting record twice (Engine Spec §3.1)."
                )
        return self


class ReadinessCoverage(StrEnum):
    """Requirement coverage in the readiness projection (IDD §7.3; I4.05).

    IDD §7.3 describes coverage as demonstrated, partially evidenced or unassessed/weak, and I4.05
    fixes the three report values: "per-requirement coverage `adequate`/`partial`/`missing`". An
    unknown mapping is `missing`, never `adequate` (I4.05; T04).

    Attributes:
        ADEQUATE: Accepted evidence covers the requirement at its scope (IDD §7.3).
        PARTIAL: Some evidence covers part of the requirement (IDD §7.3 "partially evidenced").
        MISSING: Nothing supports the requirement, including an unknown mapping (I4.05; T04).
    """

    ADEQUATE = "adequate"  # I4.05; IDD §7.3.
    PARTIAL = "partial"  # I4.05; IDD §7.3 "partially evidenced".
    MISSING = "missing"  # I4.05; IDD §7.3 "unassessed/weak"; T04 unknown is missing.


class ReadinessItem(StrictModel):
    """Coverage of one employer requirement in the readiness report (I4.05; IDD §7.3).

    IDD §7.3 requires every status to point at evidence or explain its absence, and I4.05 fixes the
    denominator: the actual job requirements, split essential and desirable, with inferred topics
    reported separately. A report therefore counts requirements, not skills, and an adequate row can
    never be empty of evidence.

    Attributes:
        requirement_id: `requirement:<uuid7>` requirement this row covers.
        priority: Essential, desirable or uncertain, as the reviewed requirement records it
            (Engine Spec §5.2, §5.4; PRD US-02).
        coverage: Closed coverage value (I4.05).
        evidence_ids: Accepted evidence supporting `adequate` or `partial`, each once.
        objective_ids: Objectives that address the requirement, each once (IDD §3.3 `ADDRESSES`).
        reason: Why this coverage applies, one paragraph (IDD §7.3 "Each status points to evidence
            or explains its absence").
        needs_review: True when the evidence behind the row is disputed (IDD §5.2 row 5).
    """

    requirement_id: RequirementId
    priority: RequirementPriority
    coverage: ReadinessCoverage
    evidence_ids: tuple[EvidenceId, ...] = ()
    objective_ids: tuple[ObjectiveId, ...] = ()
    reason: PlainProse
    needs_review: bool = False

    @model_validator(mode="after")
    def _coverage_matches_its_evidence(self) -> Self:
        """Require adequate coverage to rest on evidence and missing coverage to claim none.

        Returns:
            The validated item unchanged.

        Raises:
            ValueError: If `adequate` names no evidence, if `missing` names evidence, or if an
                evidence or objective is listed twice. IDD §7.3 forbids a status that neither points
                at evidence nor explains its absence, and I4.05 forbids a coverage upgrade without a
                valid evidence record.
        """
        if self.coverage is ReadinessCoverage.ADEQUATE and not self.evidence_ids:
            raise ValueError(
                f"requirement {self.requirement_id} is reported adequate with no evidence; IDD "
                "§7.3 forbids upgrading coverage without a valid evidence record."
            )
        if self.coverage is ReadinessCoverage.MISSING and self.evidence_ids:
            raise ValueError(
                f"requirement {self.requirement_id} is reported missing while naming evidence; "
                "I4.05 counts a requirement as missing only when nothing supports it."
            )
        for label, identifiers in (
            ("evidence", self.evidence_ids),
            ("objectives", self.objective_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"a readiness row lists each {label} record once; a repeated reference would "
                    "count one supporting record twice."
                )
        return self


class NextAction(StrictModel):
    """The one activity the engine recommends next, with its reason (I4.05; IDD §7.3).

    IDD §7.3 permits only a focused recommendation: "Offer a focused follow-up within the remaining
    scheduled time, with a clear reason. Do not silently reschedule the whole programme." The
    recommendation therefore names an activity of the approved plan and why it comes next; it never
    carries a new schedule.

    Attributes:
        activity_id: `activity:<uuid7>` activity of the approved plan to work on next.
        title: Its title, so the dashboard needs no second lookup (PRD flow B step 1).
        minutes: Its exact integer effort, so the learner sees the commitment.
        reason: Why this activity is next, one paragraph, including the evidence it follows from
            (IDD §7.3 "with a clear reason").
        objective_ids: Objectives it advances, each once.
        evidence_ids: Evidence that motivated the recommendation, each once.
    """

    activity_id: ActivityId
    title: Annotated[str, StringConstraints(min_length=1)]
    minutes: Annotated[int, Field(ge=1, strict=True)]
    reason: PlainProse
    objective_ids: tuple[ObjectiveId, ...] = ()
    evidence_ids: tuple[EvidenceId, ...] = ()


class ReadinessReport(StrictModel):
    """One derived readiness report for an approved plan version (PRD `ReadinessReport`; I4.05).

    PRD lists "planVersionId, requirements coverage and recommendations", and IDD §7.3 adds the
    authority rule: the narrative is model prose, "but cannot upgrade coverage without a valid
    evidence record". The report has no identifier of its own — D-04 defines no `readiness:` prefix
    — so it is keyed by its plan version, policy version and watermark in the projections table
    §7.2), and it carries no percentage and no hiring probability at all (IDD §7.3).

    Attributes:
        plan_id: `plan:<uuid7>` approved plan the report covers.
        plan_version: Exact approved plan version, so a regenerated draft cannot be reported on.
        policy_version: Evidence policy version the coverage was computed under (plan §7.2).
        watermark: Event watermark the projections were rebuilt to (Engine Spec §3.1).
        items: One row per employer requirement, at least one, each requirement once.
        next_action: The recommended next activity, or `None` when nothing is schedulable.
        narration: Optional model-written commentary the learner reads beside the counts. It carries
            no coverage value, so it can never upgrade a row (IDD §7.3).
    """

    plan_id: PlanId
    plan_version: RecordVersion
    policy_version: PolicyVersion
    watermark: EventWatermark
    items: tuple[ReadinessItem, ...] = Field(min_length=1)
    next_action: NextAction | None = None
    narration: PlainProse | None = None

    @model_validator(mode="after")
    def _requirements_are_counted_once(self) -> Self:
        """Require each employer requirement to appear exactly once.

        Returns:
            The validated report unchanged.

        Raises:
            ValueError: If a requirement appears twice. I4.05 makes the denominator the job's
                requirements, so a repeated row would inflate the count the learner sees.
        """
        requirement_ids = [item.requirement_id for item in self.items]
        if len(set(requirement_ids)) != len(requirement_ids):
            raise ValueError(
                "a readiness report covers each requirement once; I4.05 counts the job's "
                "requirements, so a repeated row would report one requirement twice."
            )
        return self


def readiness_counts(report: ReadinessReport) -> tuple[int, int, int]:
    """Count adequate, partial and missing requirements in one report.

    Pure integer arithmetic, because I4.05 forbids a percentage: the report states counts of the
    job's actual requirements and the learner reads them directly. IDD §7.3 forbids a hiring
    probability, so this is the only aggregate a readiness report produces.

    Args:
        report: Readiness report whose rows are counted.

    Returns:
        The number of adequate, of partial and of missing rows, in that order.
    """
    counts = {coverage: 0 for coverage in ReadinessCoverage}
    for item in report.items:
        counts[item.coverage] += 1
    return (
        counts[ReadinessCoverage.ADEQUATE],
        counts[ReadinessCoverage.PARTIAL],
        counts[ReadinessCoverage.MISSING],
    )
