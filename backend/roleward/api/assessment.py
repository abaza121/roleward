"""The assessment wire documents and the one seam the assessment routes are served through.

I4.01 saves one immutable attempt, I4.02 judges it against the frozen rubric and I4.04 records a
dispute or correction about the judgement. None of those cards owns a route and none of them is
bound to the application: this module states what the transport says on the wire and the protocol
the mount card implements over the storage-backed runtime. It defines no route and mounts nothing,
so importing it has no side effect and `create_app` still exposes no assessment path. The one
framework type it names is the request its accessor reads `app.state` from, which is the same
accessor shape the plan surface states.

**Why the seam is a protocol.** The routes must not reach a SQLite adapter, a model gateway or a
fixture directory, and X.10 must not re-derive a wire shape from an engine dataclass in two places.
`AssessmentSurface` is therefore the boundary the routes call: every method takes the authenticated
`Scope` first, every result is one of the strict models below and every refusal is a typed
`RolewardError`, so the one central error mapper renders each status and no route builds an envelope
of its own. X.10 composes the implementation onto `app.state` under `ASSESSMENT_SURFACE_ATTRIBUTE`;
`application_assessment_surface` is the accessor this card's sibling router uses.

**Four wire documents, one per operation boundary.** A submission answers what was stored — the
immutable attempt, the evidence method its text supports and the assistance classification it
records — and whether this call returned an attempt a replay key already committed. An assessment
answers the committed judgement. A feedback read answers the attempt with the judgement that
currently stands for it and every review filed against that judgement, which is what a reload of
the feedback panel shows. A review answers the filing itself and the superseding evaluation when
one exists; IDD §5.2 keeps both judgements, so the original is never replaced in place.

**The request bodies carry no scope.** Every body model below refuses an owner, journey, attempt,
evaluation, run or replay-key member through `extra="forbid"`, and none of them declares one: the
owner comes from the session cookie, the journey and the attempt or evaluation from the path, and
the replay key from the `Idempotency-Key` header. A submission additionally states the exact
`lesson_version`, `rubric_id` and `rubric_version` the learner worked through, because PRD §5 rule 1
freezes the rubric before submission and a later revision must not judge an earlier answer. The
engine's `submit_attempt` compares both versions with authoritative state, so a superseded version
is `STALE_VERSION` naming both versions and nothing is written.

**What the transport bounds, and what the engine bounds.** An attempt's response text is capped
here at the engine's own `MAX_ATTEMPT_RESPONSE_CHARS`, and `MAX_ATTEMPT_BODY_BYTES` bounds the
whole JSON document while it is read, so an oversized submission never reaches the surface. A
review rationale is capped at the input boundary's `MAX_INPUT_TEXT_BYTES` of characters, and
`MAX_REVIEW_BODY_BYTES` is large enough that JSON escaping can never push an accepted rationale past
it. An assessment carries no member at all — the attempt is in the path and the key in the header —
so `MAX_ASSESSMENT_BODY_BYTES` bounds it to an empty JSON document, which is the explicit bound that
write still needs.

**Nothing private is on the wire.** An attempt document carries the learner's own submitted text,
which is the value they wrote and are reading back; no other document does. An evaluation carries
its criterion results with the exact excerpt each one points at, its aggregate, its feedback prose
and its provenance — prompt version, model identifier and run identifier — never a prompt, a
provider message, a gateway key, a lease holder or another actor's record. A review document carries
the learner's own rationale and the closed kind. No document carries a source excerpt or a stored
payload belonging to something else, and no refusal below carries a submitted value.
"""

from __future__ import annotations

from typing import Annotated, Final, Protocol, cast, runtime_checkable

from fastapi import Request
from pydantic import Field, StringConstraints, field_validator

from roleward.engine.contracts.assessment import (
    Attempt,
    AttemptResponse,
    Evaluation,
    EvaluationReview,
    EvaluationReviewKind,
)
from roleward.engine.contracts.base import PlainProse, StrictModel
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import (
    AssistanceLevel,
    EvidenceMethod,
    RubricVersion,
)
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    EvaluationId,
    RubricId,
    RunId,
    SessionId,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.assessment import (
    MAX_ATTEMPT_RESPONSE_CHARS,
    AssistanceClassification,
)
from roleward.engine.runtime.input_text import MAX_INPUT_TEXT_BYTES

#: Name the composed assessment surface is stored under on `app.state`.
ASSESSMENT_SURFACE_ATTRIBUTE: Final[str] = "assessment_surface"

#: Safe text an application without a composed surface reports at start-up rather than per request.
MISSING_ASSESSMENT_SURFACE_MESSAGE: Final[str] = (
    "this application holds no assessment surface; the mount card composes the storage-backed "
    "implementation onto app.state before the assessment router is included"
)

#: Largest JSON body one attempt submission accepts, in bytes.
#:
#: The engine refuses a response over `MAX_ATTEMPT_RESPONSE_CHARS` (20,000 characters), and JSON
#: escaping can multiply a character with quotes, backslashes or non-ASCII code points. 256 KiB
#: therefore covers the engine's whole ceiling — plus the four pinned fields beside it — without
#: letting an oversize body be read at all. The same bound the tutor-turn start uses covers the
#: same 20,000-character text.
MAX_ATTEMPT_BODY_BYTES: Final[int] = 256 * 1024

#: Largest JSON body one assessment request accepts, in bytes.
#:
#: An assessment request declares no member: the attempt is the path and the replay key is the
#: header. 4 KiB is the explicit bound that write still carries, so a caller cannot send an
#: arbitrary document to an operation that reads none of it.
MAX_ASSESSMENT_BODY_BYTES: Final[int] = 4 * 1024

#: Largest JSON body one dispute or correction accepts, in bytes.
#:
#: A review carries one rationale capped at the input boundary's 128 KiB of characters, a closed
#: kind, a boolean and one review-note version. JSON escaping can spend up to six bytes on one code
#: point, so the ceiling needs six times itself before the three small members beside it are added;
#: 1 MiB therefore covers every rationale the model accepts and still bounds the whole document
#: while it is read.
MAX_REVIEW_BODY_BYTES: Final[int] = 1024 * 1024

#: One submitted answer, bounded by the engine's own response ceiling.
#:
#: `AttemptResponse` already refuses a blank or whitespace-only value; the transport adds the length
#: ceiling so an over-long answer is refused by the body model instead of after a store read. The
#: engine bounds the same value again, because a payload can also arrive through the facade.
BoundedAttemptResponse = Annotated[
    AttemptResponse, StringConstraints(max_length=MAX_ATTEMPT_RESPONSE_CHARS)
]

#: One learner rationale, bounded by the input boundary's private-text ceiling.
#:
#: `PlainProse` already refuses a blank value and a second line, which is what keeps a rationale one
#: paragraph; the transport adds the byte ceiling so one request cannot carry an unbounded document.
BoundedRationale = Annotated[PlainProse, StringConstraints(max_length=MAX_INPUT_TEXT_BYTES)]

#: One review-note version the caller asserts, `0` meaning no review of that judgement exists yet.
#:
#: A non-strict pydantic integer reads `true` as `1`, and a review version of one is a real version,
#: so the validator refuses a boolean explicitly rather than accepting a body that said `true`.
ReviewNoteVersion = Annotated[int, Field(ge=0, strict=True)]


class AttemptSubmissionBody(StrictModel):
    """One attempt submission, as the caller states it (I4.01; IDD §5).

    The model carries no owner, journey, attempt, run or replay-key member, so the scope comes only
    from the session and the path, and the key only from the `Idempotency-Key` header. The attempt's
    identifier and its one-based ordinal are engine-owned, so the body cannot mint either.

    Attributes:
        activity_id: `activity:<uuid7>` activity the submission answers.
        session_id: Session it was submitted in, or `None` for an attempt outside a session.
        lesson_version: Exact lesson version the learner worked through. A superseded version is
            `STALE_VERSION` with both versions and nothing is written.
        rubric_id: `rubric:<slug>` rubric record frozen for the activity.
        rubric_version: Exact rubric version frozen before submission (PRD §5 rule 1).
        response: Submitted text: an explanation, pasted code reviewed statically or an artefact
            reference. It is never executed, never fetched and never sent to a shell.
        assistance: Assistance the learner received, recorded so an assisted answer stays
            distinguishable from an independent one (Engine Spec §5.3).
    """

    activity_id: ActivityId
    session_id: SessionId | None = None
    lesson_version: RecordVersion
    rubric_id: RubricId
    rubric_version: RubricVersion
    response: BoundedAttemptResponse
    assistance: AssistanceLevel

    @field_validator("lesson_version", mode="before")
    @classmethod
    def _version_is_an_integer(cls, value: object) -> object:
        """Refuse a boolean where a lesson version belongs.

        Args:
            value: Candidate version exactly as the request body carried it.

        Returns:
            The value unchanged, for the version field to validate.

        Raises:
            ValueError: If the value is a boolean. Pydantic's non-strict mode reads `true` as `1`,
                and a lesson version of one is a real version, so without this rule a body could
                submit against version 1 while saying `true`.
        """
        if isinstance(value, bool):
            raise ValueError("a record version is a positive integer")
        return value


class AttemptAssessmentBody(StrictModel):
    """One assessment request, which declares no member at all (I4.02).

    The attempt to judge is named by the path and the replay key by the `Idempotency-Key` header, so
    a body that adds any member is refused by this closed model. The document exists rather than
    being absent so the write still has one explicit, bounded body and a client cannot send an
    arbitrary payload to an operation that reads none of it.

    Attributes:
        schema_version: Wire contract version inherited from `StrictModel`; always `1`.
    """


class EvaluationReviewBody(StrictModel):
    """One dispute or correction of one judgement, as the caller states it (I4.04).

    The judgement under review is named by the path and the replay key by the header, and the model
    carries neither. The expected review-note version travels in the body because it is the
    optimistic guard the engine compares: a review already filed for this judgement and kind is
    `STALE_VERSION` when the caller asserts a different version, and nothing on the wire lets a
    caller name a version it does not hold.

    Attributes:
        kind: Whether the learner disputes the judgement or supplies a correction.
        rationale: What the learner says, one bounded paragraph. The original judgement keeps its
            own rationale; IDD §5.2 preserves both.
        material: Whether the learner claims the review is material to the state they saw. The
            evidence fold decides separately whether it is material to a projection, so this is a
            recorded claim rather than a trusted verdict.
        expected_version: Review-note version the caller asserts, `0` meaning no review of this
            judgement and kind exists yet.
    """

    kind: EvaluationReviewKind
    rationale: BoundedRationale
    material: bool
    expected_version: ReviewNoteVersion

    @field_validator("expected_version", mode="before")
    @classmethod
    def _version_is_an_integer(cls, value: object) -> object:
        """Refuse a boolean where a review-note version belongs.

        Args:
            value: Candidate version exactly as the request body carried it.

        Returns:
            The value unchanged, for the version field to validate.

        Raises:
            ValueError: If the value is a boolean, because `true` would otherwise be read as the
                review-note version one and assert a review a caller never read.
        """
        if isinstance(value, bool):
            raise ValueError("a review-note version is a non-negative integer")
        return value


class AttemptSubmissionResult(StrictModel):
    """The committed attempt `submit_attempt` returns.

    Attributes:
        run_id: Operation run that made the submission, or the original attempt's run on a replay.
        attempt: The immutable attempt as it was stored, at record version 1 of its own identifier.
        method: Evidence method the stored response text supports (IDD §5.1).
        assistance: Assistance classification the stored level records (I4.01).
        replayed: True when this call returned the attempt its replay key already committed, in
            which case no second attempt row exists.
    """

    run_id: RunId
    attempt: Attempt
    method: EvidenceMethod
    assistance: AssistanceClassification
    replayed: bool


class AttemptAssessmentResult(StrictModel):
    """The committed judgement `assess_attempt` returns.

    Attributes:
        run_id: Operation run that made the assessment, taken from the judgement's own provenance.
        evaluation: The immutable evaluation, with its criterion results, aggregate, feedback and
            provenance. Its aggregate was computed by the runtime from the frozen rubric, never
            asserted by the model.
    """

    run_id: RunId
    evaluation: Evaluation


class AttemptFeedback(StrictModel):
    """One stored attempt with the judgement and reviews a reload of the feedback panel shows.

    The attempt is included because the feedback points at exact excerpts of the learner's own text:
    a client rendering an excerpt beside a criterion needs the answer it came from. The judgement
    is `None` while the attempt has not been judged, which states that absence rather than inventing
    a provisional verdict.

    Attributes:
        attempt: The immutable stored attempt.
        method: Evidence method the stored response text supports.
        assistance: Assistance classification the stored level records.
        evaluation: The judgement that currently stands for this attempt, or `None` when unjudged.
        reviews: Every dispute or correction filed against that judgement, oldest first, each with
            its own rationale and materiality. Empty when none was filed or no judgement exists.
    """

    attempt: Attempt
    method: EvidenceMethod
    assistance: AssistanceClassification
    evaluation: Evaluation | None = None
    reviews: tuple[EvaluationReview, ...] = ()


class EvaluationReviewFiling(StrictModel):
    """The filing `review_evaluation` returns.

    Attributes:
        run_id: Operation run that recorded the review.
        review: The committed dispute or correction, keyed by the judgement and kind it reviews.
        superseding_evaluation: The judgement that replaced the reviewed one when an explicit
            resolution kept it, or `None` while the review is unresolved. A filing never replaces
            the judgement it argues about.
        replayed: True when an identical review of this judgement and kind was already filed, so
            nothing was written for this call.
    """

    run_id: RunId
    review: EvaluationReview
    superseding_evaluation: Evaluation | None = None
    replayed: bool


@runtime_checkable
class AssessmentSurface(Protocol):
    """The assessment operations and reads the transport calls (X.10 implements this over SQLite).

    Every method takes the caller's `Scope` first and applies it inside the statement or commit it
    runs, so an attempt, a judgement or a review belonging to another owner or journey is the
    identical `NotFoundFailure` an absent one raises. No method takes an owner, a journey, an
    attempt or a replay key from a body: the scope is the session and the path, and the key is the
    header.

    Every refusal is a typed `RolewardError` — `ConflictFailure` for `STALE_VERSION` and
    `IDEMPOTENCY_CONFLICT`, `NotFoundFailure` for absence, `ValidationFailure` for a document or
    request that fails its contract, `ProviderFailure` for `INVALID_MODEL_OUTPUT` after the
    assessor's bounded repair — so the one central error mapper renders each status and no route
    invents an envelope.
    """

    def submit_attempt(
        self, scope: Scope, *, replay_key: str, submission: AttemptSubmissionBody
    ) -> AttemptSubmissionResult:
        """Save one immutable attempt under the caller's replay key.

        The implementation builds the engine's registered `SubmitAttemptPayload` from the submission
        and the header key and calls `roleward.engine.runtime.assessment.submit_attempt` through its
        facade, so the version checks, the response bound, the assistance classification and the
        one immutable commit are the engine's own. The replay lookup happens before any version
        check, so a retry returns the original attempt even after the lesson moved on.

        Args:
            scope: Owner and journey the attempt belongs to; the journey must be set.
            replay_key: `Idempotency-Key` value that makes the submission replayable.
            submission: The learner's answer and the exact lesson and rubric versions they saw.

        Returns:
            The stored attempt with its derived method and assistance classification, and whether
            this call replayed an earlier commit.

        Raises:
            ConflictFailure: `STALE_VERSION` when the lesson or rubric moved on from the stated
                version, with both versions and nothing written, or `IDEMPOTENCY_CONFLICT` when the
                key already committed a different submission.
            ValidationFailure: `INVALID_DOCUMENT` when the response is empty, over the engine's
                ceiling or the assistance level records nothing.
            NotFoundFailure: If the journey, the activity, the named session or the current lesson
                is not visible in the scope. A foreign record and an absent one answer identically.
            InvalidDocumentFailure: If a stored record no longer decodes as its contract.
        """
        ...

    def assess_attempt(
        self, scope: Scope, *, attempt_id: AttemptId, replay_key: str
    ) -> AttemptAssessmentResult:
        """Judge one stored attempt against the frozen rubric it named.

        The implementation calls the engine's `assess_attempt` through its facade, so the minimal
        assessor view, the per-criterion validation, the runtime-computed aggregate and the single
        immutable evaluation commit are the engine's. The model call runs outside any transaction.

        Args:
            scope: Owner and journey the attempt belongs to.
            attempt_id: `attempt:<uuid7>` attempt to judge, taken from the path.
            replay_key: `Idempotency-Key` value that makes the assessment request replayable.

        Returns:
            The committed judgement with the run that produced it.

        Raises:
            NotFoundFailure: If the attempt or any record it pins is not visible in the scope.
            ConflictFailure: `STALE_VERSION` when the rubric moved under the answered attempt.
            ProviderFailure: `INVALID_MODEL_OUTPUT` when the proposal and its single permitted
                repair both failed validation, or `PROVIDER_UNAVAILABLE` when the gateway could not
                answer. Nothing is written either way.
            InvalidDocumentFailure: If a stored record no longer decodes, or the committed
                evaluation cannot be read back as the one written.
        """
        ...

    def feedback(self, scope: Scope, attempt_id: AttemptId) -> AttemptFeedback:
        """Read one stored attempt with the judgement and reviews that stand for it.

        Args:
            scope: Owner and journey the attempt belongs to; every statement filters on it.
            attempt_id: `attempt:<uuid7>` attempt whose feedback is read.

        Returns:
            The attempt, its derived provenance and the judgement and reviews a reload shows. An
            attempt that was never judged answers with `evaluation=None`.

        Raises:
            NotFoundFailure: If the attempt is not visible in the scope, identical to an unknown
                identifier.
            InvalidDocumentFailure: If a stored attempt, judgement or review note no longer decodes
                as its contract.
        """
        ...

    def review_evaluation(
        self,
        scope: Scope,
        *,
        evaluation_id: EvaluationId,
        replay_key: str,
        review: EvaluationReviewBody,
    ) -> EvaluationReviewFiling:
        """Record one dispute or correction against one stored judgement.

        The implementation calls the engine's `review_evaluation` through its facade, so the review
        note, the material contradiction evidence, the optimistic version guard and the projection
        fold are the engine's own. The reviewed judgement and the attempt it judged are read, never
        rewritten (IDD §5.2).

        Args:
            scope: Owner and journey the judgement belongs to.
            evaluation_id: `evaluation:<uuid7>` judgement under review, taken from the path.
            replay_key: `Idempotency-Key` value that makes the review replayable.
            review: The learner's kind, rationale, materiality claim and expected review version.

        Returns:
            The filing with the review it committed, or the already-filed review when this request
            repeats it.

        Raises:
            NotFoundFailure: If the judgement or the attempt it judged is not visible in the scope.
            ConflictFailure: `STALE_VERSION` when the review already filed for this judgement and
                kind is not this request, or the asserted review version is not the stored one.
            ValidationFailure: `INVALID_DOCUMENT` when the review cannot be recorded as one note.
            InvalidDocumentFailure: If a stored record no longer decodes as its contract.
        """
        ...


def application_assessment_surface(request: Request) -> AssessmentSurface:
    """Return the assessment surface the application was composed with.

    Args:
        request: Request being handled. X.10 stores the composed surface on `app.state` beside the
            engine, so no module-level surface exists and one process cannot serve two databases.

    Returns:
        The application's assessment surface. Reading the attribute opens no connection and calls no
        model.

    Raises:
        RuntimeError: If the application holds no surface, which means the router was included by
            an application that did not compose one. That is a start-up defect reported as
            `INTERNAL`, not a learner outcome.

    Notes:
        The returned value is a `cast` rather than an `isinstance` check because `AssessmentSurface`
        is a structural protocol: a runtime check would assert method names, not their contracts,
        and would still let a wrong implementation through. A test application installs its own
        implementation on the same attribute and this accessor serves it unchanged.
    """
    surface: object = getattr(request.app.state, ASSESSMENT_SURFACE_ATTRIBUTE, None)
    if surface is None:
        raise RuntimeError(MISSING_ASSESSMENT_SURFACE_MESSAGE)
    return cast("AssessmentSurface", surface)


__all__ = [
    "ASSESSMENT_SURFACE_ATTRIBUTE",
    "MAX_ATTEMPT_BODY_BYTES",
    "MAX_ASSESSMENT_BODY_BYTES",
    "MAX_REVIEW_BODY_BYTES",
    "AttemptAssessmentBody",
    "AttemptAssessmentResult",
    "AttemptFeedback",
    "AttemptSubmissionBody",
    "AttemptSubmissionResult",
    "AssessmentSurface",
    "EvaluationReviewBody",
    "EvaluationReviewFiling",
    "application_assessment_surface",
]
