"""Submit one immutable attempt against the lesson and rubric versions the learner saw.

I4.01 is the write side of IDD §5: a saved submission is the frozen input every later judgement
rests on, and no judgement happens here. The operation reads the authoritative records a submission
pins, refuses a stale or foreign one, normalises and bounds the response once, classifies the
assistance it records and commits exactly one new `attempt:<uuid7>` record. It calls no model, opens
no URL and executes no submitted text.

What an attempt freezes
-----------------------
PRD §5 rule 1 and IDD §7.2 freeze the rubric before the learner submits work, so an attempt
names the exact `lesson_version` and `rubric_version` the learner saw. Both are compared with
authoritative state before anything is written:

* the lesson version must be the activity's current stored lesson version. Submitting an answer
  against a superseded lesson is `STALE_VERSION` naming both versions rather than a silent
  reinterpretation;
* the rubric record named must be the one the lesson froze, and its version must still be both the
  lesson's pinned version and the version the submission names. A revised rubric is a new lesson
  version first (I3.05), so the answer is refused until the lesson is re-materialised. The frozen
  contract helper `require_rubric_matches_attempt` proves the same agreement again on the built
  attempt.

Nothing is written on any refusal: the reads, the version checks, the response bound and the
assistance classification all run before the single commit.

Numbering, replay and immutability
----------------------------------
Engine Spec §4.5 makes an attempt immutable and versioned: "A new attempt is a new ID even when the
answer is identical. A retry of the same submission is the same ID." The ordinal is therefore
engine-owned — one-based, the first attempt is 1, a retry is the next free ordinal — and the
caller-chosen replay key decides whether two calls are one submission. The replay lookup happens
*before* the version checks so a retry returns the original attempt even after the lesson moved on,
and a different submission under one key is `IDEMPOTENCY_CONFLICT` instead of a second row. The
final ordinal guard runs inside the adapter's write transaction, under the write lock, so two
concurrent submissions cannot both claim one number.

An attempt is written once, at record version 1 of its own identifier, and `AttemptStore` has no
update or supersede method at all: a correction is a new attempt with a new identifier and the next
ordinal. An evaluation recorded later (I4.02) therefore keeps pointing at the text it was made from,
and an older attempt row is never rewritten.

What one submission is
----------------------
Engine Spec §4.2 names the input "saved exercise/rubric, response, session" and the output
"immutable attempt with actual assistance classification". The response is one bounded text:

* length-bounded by `MAX_ATTEMPT_RESPONSE_CHARS` and refused rather than truncated when it is over
  the ceiling, because truncation would silently move every response excerpt I4.02 quotes;
* normalised once through the contract package's `normalise_source_text`, so CRLF and a lone CR
  become LF and nothing else changes — no trimming, no Unicode composition, no whitespace
  collapsing;
* non-empty, because an answer of spaces asserts nothing and would still be judged.

A pasted code block is text for static review only. This module contains no interpreter, sandbox,
shell, subprocess or network client, and imports nothing of the sort, so an execution claim is not
expressible here (Engine Spec §5.1 "Pasted code | Static reasoning ... | No claim of execution,
tests or runtime performance"). A submitted link is an unassessed artefact: it is stored as
text and never fetched, so its method stays outside `DEMONSTRATION_METHODS` until something
genuinely inspects it.
`submission_method` derives that label from the stored text alone, so I4.02 reads the same answer
from the immutable record without a second store and without a new column.

Assistance is provenance, not a verdict
---------------------------------------
`AssistanceClassification` is the three-value classification this operation records: `none`,
`assisted` or `reference`. The stored contract field is the frozen `AssistanceLevel`, and the
mapping is published data (`ASSISTANCE_CLASSIFICATIONS`): only `none`/`UNASSISTED` is an
independent attempt, which is exactly the set `INDEPENDENT_ASSISTANCE_LEVELS` holds, so I4.03
decides `practising` versus `demonstrated` from the record rather than from a fresh prompt answer
or a self-report. An unrecorded level (`unknown`) is refused rather than guessed, because the
card fixes the vocabulary and a guess would either overstate or understate independence.

What this module does not do
----------------------------
It does not open a connection, run SQL, read a clock of its own, mint an identifier of its own or
import an adapter. Records come through `RecordStore`, the lesson and its frozen rubric through the
I3.05 `LessonStore` port (read only), and attempts plus the replay guard through `AttemptStore`,
which X.10 implements.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Protocol, runtime_checkable

from pydantic import TypeAdapter, ValidationError

from roleward.engine.contracts.assessment import (
    Attempt,
    AttemptResponse,
    require_rubric_matches_attempt,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import (
    DEMONSTRATION_METHODS,
    INDEPENDENT_ASSISTANCE_LEVELS,
    AssistanceLevel,
    EvidenceMethod,
)
from roleward.engine.contracts.ids import ActivityId, AttemptId, RunId, SessionId
from roleward.engine.contracts.notebook import StudySession
from roleward.engine.contracts.planning import Activity, Rubric
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordStore,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure
from roleward.engine.runtime.lesson import LessonStore, StoredLesson
from roleward.engine.runtime.operation_registry import SUBMIT_ATTEMPT, SubmitAttemptPayload

#: Largest response this operation accepts, in Unicode code points of the stored text.
#:
#: No specification states a number for one answer, and the card requires a bound, so it is stated
#: once here as a documented engineering limit rather than inferred from a provider. Engine Spec
#: §4.4 budgets an assessment call at up to 8,000 input tokens; 20,000 code points of prose or code
#: plus the rubric and references stays inside that budget, so an accepted attempt is one the
#: assessor can actually read instead of one it must truncate later. The bound applies to the
#: normalised text, which is what is stored and what every later excerpt addresses.
MAX_ATTEMPT_RESPONSE_CHARS: Final[int] = 20_000

#: A submission that is exactly one absolute HTTP(S) URL: scheme, host, then an optional path, query
#: or fragment. Only the shape is matched; nothing is resolved or requested.
_SOLE_ARTEFACT_LINK: Final[re.Pattern[str]] = re.compile(r"https?://[^\s/?#]+(?:[/?#]\S*)?")

#: Opening fence of a fenced code block, at the start of a line and optionally indented.
_CODE_FENCE: Final[re.Pattern[str]] = re.compile(r"^[ \t]*(?:```|~~~)", re.MULTILINE)

#: Adapter that proves a minted identifier is a D-04 `attempt:<uuid7>` value.
_ATTEMPT_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(AttemptId)

#: Adapter that proves an operation run identifier is a D-04 `run:<uuid7>` value.
_RUN_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(RunId)


class AssistanceClassification(StrEnum):
    """How independently one attempt was produced, as the submission records it (I4.01; IDD §5.2).

    IDD §5.2 draws the line this vocabulary keeps: an independent answer may support learning, an
    assisted one "can show learning progress but must not be treated as independent mastery". The
    classification is provenance about the answer, never a judgement about the learner, and it is
    what I4.03 reads through `INDEPENDENT_ASSISTANCE_LEVELS` to choose `practising` or
    `demonstrated`.

    Attributes:
        NONE: The learner answered without help; the only independent classification (Engine Spec
            §5.3 "unassisted answers").
        ASSISTED: The learner used hints or partial guidance; supported practice (Engine Spec §5.3
            "Hints").
        REFERENCE: The learner worked from a reference or a direct solution; supported practice and
            material assistance (Engine Spec §5.3 "direct solutions").
    """

    NONE = "none"  # Engine Spec §5.3 "unassisted answers".
    ASSISTED = "assisted"  # Engine Spec §5.3 "Hints".
    REFERENCE = "reference"  # Engine Spec §5.3 "direct solutions".


#: The one mapping from the stored contract level to the submission's classification.
#:
#: `UNKNOWN` is deliberately absent: it records that assistance was not stated, and I4.01 requires
#: a classification, so `classify_assistance` refuses it instead of guessing. Only `NONE` maps to a
#: member of `INDEPENDENT_ASSISTANCE_LEVELS`, which a test pins together so the two cannot drift.
ASSISTANCE_CLASSIFICATIONS: Final[Mapping[AssistanceLevel, AssistanceClassification]] = (
    MappingProxyType(
        {
            AssistanceLevel.UNASSISTED: AssistanceClassification.NONE,
            AssistanceLevel.HINTS: AssistanceClassification.ASSISTED,
            AssistanceLevel.DIRECT_SOLUTION: AssistanceClassification.REFERENCE,
        }
    )
)


def classify_assistance(assistance: AssistanceLevel) -> AssistanceClassification:
    """Map one stored assistance level to the classification an attempt records.

    Args:
        assistance: Assistance level carried by the submission and stored on the attempt.

    Returns:
        `none` for an unassisted answer, `assisted` for hints or partial guidance and `reference`
        for an answer worked from a reference or a direct solution.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with `field="assistance"` when the level is `unknown`:
            the card fixes a three-value classification, and IDD §5.2 forbids treating unrecorded
            assistance as independent, so a guess would misstate the answer either way.
    """
    classification = ASSISTANCE_CLASSIFICATIONS.get(assistance)
    if classification is None:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "a submission must state whether the answer was independent, assisted or answered "
            "from a reference; `unknown` records nothing, and IDD §5.2 forbids treating unrecorded "
            "assistance as independent.",
            details={"field": "assistance"},
        )
    return classification


def submission_method(attempt: Attempt) -> EvidenceMethod:
    """Derive the evidence method one immutable attempt's stored response text supports.

    IDD §5.1 fixes the methods and their limitations, and Engine Spec §5.1 forbids claiming that a
    code sample ran or that a link was inspected. The derivation reads the stored text only and is
    total and deterministic, so a replay, a rebuild or I4.02 recomputes the same label from the one
    immutable record:

    * a response that is exactly one absolute HTTP(S) URL is an `EXTERNAL_ARTEFACT_LINK`: an
      unassessed artefact reference this operation never fetched;
    * a response with a fenced code block is `PASTED_CODE`: static review of visible code only;
    * anything else is a `WRITTEN_EXPLANATION`.

    The whole trimmed text is tested, not a substring, so a URL quoted inside a written answer stays
    a written explanation. No link can reach `DEMONSTRATION_METHODS`, so an unassessed artefact
    cannot be read as a demonstration by a later projection.

    Args:
        attempt: Stored or just-validated attempt whose response is classified.

    Returns:
        The `EvidenceMethod` the response text supports (IDD §5.1).
    """
    if _SOLE_ARTEFACT_LINK.fullmatch(attempt.response.strip()) is not None:
        return EvidenceMethod.EXTERNAL_ARTEFACT_LINK
    if _CODE_FENCE.search(attempt.response) is not None:
        return EvidenceMethod.PASTED_CODE
    return EvidenceMethod.WRITTEN_EXPLANATION


def attempt_can_demonstrate(attempt: Attempt) -> bool:
    """Report whether one attempt's own provenance can even be considered for `demonstrated`.

    This is the structural gate I4.03 reads, not a promotion decision: it answers only whether the
    answer was produced without assistance and whether its method is one a criterion can be judged
    against at all. IDD §5.2 keeps an assisted answer to "learning progress" and Engine Spec §5.1
    keeps a pasted-code or written answer to static or conceptual review, so an assisted answer and
    an unassessed link are refused here before any rubric threshold is consulted. Deciding that the
    criteria were met, at the required scope, with no conflict outstanding stays I4 policy.

    Args:
        attempt: Stored attempt whose provenance is tested.

    Returns:
        True only for an unassisted attempt whose derived method is in `DEMONSTRATION_METHODS`;
        False for `assisted` or `reference` classifications and for an unassessed artefact link.
    """
    return (
        attempt.assistance in INDEPENDENT_ASSISTANCE_LEVELS
        and submission_method(attempt) in DEMONSTRATION_METHODS
    )


def attempt_request_hash(scope: Scope, payload: SubmitAttemptPayload) -> str:
    """Digest the submission one replay key is bound to, without storing its text.

    The replay guard compares this digest, so the same key with the same submission is a retry and
    the same key with a different one is `IDEMPOTENCY_CONFLICT`. The digest covers the authorised
    scope as well as the submitted fields: the frozen `idempotency_keys` key is `(owner, operation,
    key)` with no journey column, so including the journey is what stops one key from replaying
    another journey's attempt. Only the digest is stored, never the response text (D-06).

    Args:
        scope: Owner and journey the submission is authorised for.
        payload: Registered `submit_attempt` payload; the response is hashed after normalisation, so
            two spellings of the same line endings are one submission.

    Returns:
        Lowercase hexadecimal SHA-256 of the canonical encoding of the submission's facts.
    """
    return payload_content_hash(
        {
            "activity_id": payload.activity_id,
            "assistance": payload.assistance.value,
            "journey_id": scope.journey_id,
            "lesson_version": payload.lesson_version,
            "owner_id": scope.owner_id,
            "response": normalise_source_text(payload.response),
            "rubric_id": payload.rubric_id,
            "rubric_version": payload.rubric_version,
            "session_id": payload.session_id,
        }
    )


@dataclass(frozen=True, slots=True)
class StoredSubmission:
    """The replay guard's receipt: what one key committed, as `AttemptStore` reads it back.

    The frozen `idempotency_keys` row holds the digest of the request and a pointer to the committed
    receipt. This value is the decoded pointer, so the runtime can compare the digest before any
    version check and then read the original attempt by its identifier.

    Attributes:
        request_hash: Digest the key committed, as `attempt_request_hash` computed it.
        attempt_id: `attempt:<uuid7>` identifier the key committed.
    """

    request_hash: str
    attempt_id: AttemptId

    def __post_init__(self) -> None:
        """Refuse a receipt that could not have been written by this operation.

        Raises:
            ValueError: If the digest is not a lowercase SHA-256 value or the identifier is not an
                `attempt:<uuid7>` value. Both are stored-content defects, reported where the adapter
                decoded them rather than as a learner outcome.
        """
        if len(self.request_hash) != 64 or any(
            character not in "0123456789abcdef" for character in self.request_hash
        ):
            raise ValueError("a stored submission digest is a lowercase SHA-256 value")
        _ATTEMPT_ID_ADAPTER.validate_python(self.attempt_id)


@dataclass(frozen=True, slots=True)
class AttemptCommit:
    """One attempt a caller asks storage to write, prepared before the transaction opens.

    It holds validated values only: no connection, no callback and no clock. The adapter verifies
    the replay key, the next ordinal and the identifier inside the one write transaction that
    inserts the record and the replay guard.

    Attributes:
        attempt: The immutable attempt to store, at record version 1 of its own identifier.
        replay_key: Caller-chosen key the submission is bound to; unique per owner and operation.
        request_hash: Digest of the submission, as `attempt_request_hash` computed it.
        run_id: `run:<uuid7>` operation run that made the submission, recorded for provenance.
        expected_attempt_number: Ordinal the runtime computed from the attempts it read. The adapter
            refuses a different next free ordinal, so two submissions cannot claim one number.
        created_at: Commit instant from the caller's clock, timezone-aware; it is also the attempt's
            `submitted_at`.
    """

    attempt: Attempt
    replay_key: str
    request_hash: str
    run_id: RunId
    expected_attempt_number: int
    created_at: datetime

    def __post_init__(self) -> None:
        """Refuse a commit whose fields cannot describe one stored attempt.

        Raises:
            ValueError: If the replay key is blank, the digest is not a lowercase SHA-256 value, the
                expected ordinal is not positive, the attempt's own ordinal disagrees with it, the
                timestamp is naive, or the commit instant is not the attempt's `submitted_at`.
                Every case is a caller defect: storing it would misdescribe the attempt.
        """
        if not self.replay_key.strip():
            raise ValueError("an attempt commit needs a non-empty replay key")
        if len(self.request_hash) != 64 or any(
            character not in "0123456789abcdef" for character in self.request_hash
        ):
            raise ValueError("an attempt commit carries a lowercase SHA-256 submission digest")
        if self.expected_attempt_number < 1:
            raise ValueError("an attempt ordinal is one-based")
        if self.attempt.attempt_number != self.expected_attempt_number:
            raise ValueError(
                "the attempt's ordinal must equal the ordinal this commit expects to write"
            )
        if self.created_at.utcoffset() is None:
            raise ValueError("an attempt commit carries a timezone-aware commit instant")
        if self.attempt.submitted_at != self.created_at:
            raise ValueError(
                "the attempt's submitted_at must be the commit instant this row is written at"
            )


@dataclass(frozen=True, slots=True)
class AttemptCommitResult:
    """What one `AttemptStore.commit_attempt` call committed, or replayed.

    Attributes:
        attempt_id: `attempt:<uuid7>` identifier the commit owns; on a replay it is the identifier
            the key committed earlier.
        replayed: True when the key already committed this submission and nothing was written.
    """

    attempt_id: AttemptId
    replayed: bool


@dataclass(frozen=True, slots=True)
class SubmittedAttempt:
    """The outcome of one `submit_attempt` call: the stored attempt and its classifications.

    Attributes:
        attempt: The attempt read back from the immutable record, with its verified content hash.
        method: Evidence method the stored response text supports (IDD §5.1).
        assistance: Classification the stored assistance level records (I4.01).
        replayed: True when this call returned the attempt its replay key already committed.
    """

    attempt: Attempt
    method: EvidenceMethod
    assistance: AssistanceClassification
    replayed: bool

    def __post_init__(self) -> None:
        """Prove both classifications come from the stored attempt rather than a fresh answer.

        Raises:
            ValueError: If the reported method or classification disagrees with the immutable
                record. That would let a caller's label stand in for the stored provenance, which is
                what I4.03 reads.
        """
        if self.method is not submission_method(self.attempt):
            raise ValueError(
                "the reported evidence method must be the one the stored text supports"
            )
        stored = ASSISTANCE_CLASSIFICATIONS.get(self.attempt.assistance)
        if stored is None or stored is not self.assistance:
            raise ValueError(
                "the reported assistance classification must be the one the stored level records"
            )


@runtime_checkable
class AttemptStore(Protocol):
    """The scope-filtered attempt reads, ordinal read and immutable commit `submit_attempt` needs.

    The adapter owns the SQL. Every method takes the caller's `Scope` first and applies it inside
    the statement, so a session, activity or attempt outside the authorised owner and journey is the
    same `NotFoundFailure` a foreign read raises (D-06). The engine never opens a transaction, and
    the protocol has no update, supersede or delete method: an attempt is written once.
    """

    def stored_submission(self, scope: Scope, replay_key: str) -> StoredSubmission | None:
        """Read the submission one replay key already committed, if any.

        Args:
            scope: Owner the key is bound to. The frozen key is `(owner, operation, key)`.
            replay_key: Caller-chosen replay key the submission was made under.

        Returns:
            The receipt the key committed, or `None` when this key committed nothing.

        Raises:
            InvalidDocumentFailure: If the stored row does not name a valid attempt identifier.
        """
        ...

    def latest_attempt_number(self, scope: Scope, activity_id: ActivityId) -> int:
        """Read the highest attempt ordinal stored for one activity in one scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: `activity:<uuid7>` activity whose attempts are counted.

        Returns:
            The highest stored ordinal, or `0` when the scope holds no attempt for the activity, so
            the first attempt of an activity is 1.

        Raises:
            InvalidDocumentFailure: If a stored attempt row cannot be decoded.
        """
        ...

    def commit_attempt(self, scope: Scope, request: AttemptCommit) -> AttemptCommitResult:
        """Commit one immutable attempt and its replay guard in the repository's write transaction.

        Args:
            scope: Owner and journey-scoped authorisation; the row's scope columns come from here.
            request: The prepared attempt, its replay key, digest, run and expected ordinal.

        Returns:
            The committed identifier, or the identifier the key already committed when this exact
            submission is a replay. A replay writes nothing.

        Raises:
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already committed another
                submission, or `STALE_VERSION` when the next free ordinal is not the expected one
                (a concurrent submission took it). Nothing is written either way.
            NotFoundFailure: If the scope names a journey this owner does not have, or the attempt
                identifier already belongs to a scope this caller cannot see. Identical to a read.
            InvalidDocumentFailure: If the attempt cannot be stored as one immutable record.
            ValueError: If the request is malformed; a caller defect, not a learner outcome.
        """
        ...

    def stored_attempt(self, scope: Scope, attempt_id: AttemptId) -> Attempt:
        """Read one stored attempt, hash-verified by the record store.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            attempt_id: `attempt:<uuid7>` attempt to read.

        Returns:
            The immutable `Attempt` contract record.

        Raises:
            NotFoundFailure: If the attempt is not visible in the scope. A foreign attempt and an
                unknown identifier raise the identical failure.
            InvalidDocumentFailure: If the stored payload is not the attempt it claims to be, or its
                content hash no longer describes it.
        """
        ...


def submit_attempt(
    scope: Scope,
    payload: SubmitAttemptPayload,
    *,
    run_id: RunId,
    records: RecordStore,
    lessons: LessonStore,
    attempts: AttemptStore,
    clock: Callable[[], datetime],
    new_attempt_id: Callable[[], AttemptId],
) -> SubmittedAttempt:
    """Submit one immutable attempt against the frozen lesson and rubric the learner saw.

    The order is observable and is the card's contract: replay first, then the authoritative reads
    and version checks, then the response bound and assistance classification, then one commit and
    one hash-verified read back. A replay returns the original attempt before any version check,
    so a retry still answers after the lesson moved on; a different submission under the same key is
    refused before anything is read.

    Args:
        scope: Journey-scoped authorisation; an attempt belongs to the journey's activity.
        payload: Registered `submit_attempt` payload: the activity, optional session, the exact
            lesson and rubric versions the learner saw, the response text and the assistance level.
        run_id: `run:<uuid7>` operation run that made the submission, recorded on the replay guard.
        records: Scope-filtered record store the activity, session and rubric are read from.
        lessons: The I3.05 lesson port, read only: the activity's current lesson row.
        attempts: Scope-filtered attempt rows, ordinals and the immutable commit.
        clock: Callable returning the commit instant; it must be timezone-aware.
        new_attempt_id: Authority that mints the `attempt:<uuid7>` identifier of a new attempt. It
            is not called for a replay, because a replay mints nothing.

    Returns:
        The stored attempt with the evidence method and assistance classification its record
        supports, and whether this call returned a replayed attempt.

    Raises:
        ValueError: If the scope is not journey-scoped, the payload is not a `SubmitAttemptPayload`,
            the clock is not callable, the run identifier is not a `run:<uuid7>` value, or the
            identifier factory returns something that is not an `attempt:<uuid7>` value. Caller
            defects, refused before anything is read or written.
        ConflictFailure: `STALE_VERSION` when the named lesson or rubric version is not the current
            frozen one (naming both versions), when a concurrent submission took the next
            ordinal, or `IDEMPOTENCY_CONFLICT` when the key already committed a different
            submission.
        ValidationFailure: `INVALID_DOCUMENT` when the response is empty, whitespace-only or over
            `MAX_ATTEMPT_RESPONSE_CHARS`, or when the assistance level is `unknown`.
        NotFoundFailure: If the activity, named session or current lesson is not visible in the
            scope, or the session belongs to another activity. Every case is the identical failure a
            missing record raises, so no read is an existence oracle.
        InvalidDocumentFailure: If a stored record does not decode as the contract it claims, or the
            committed attempt cannot be read back as the submission that was made.
    """
    if scope.journey_id is None:
        raise ValueError("submit_attempt needs a journey-scoped Scope")
    if type(payload) is not SubmitAttemptPayload:
        raise ValueError("submit_attempt needs one SubmitAttemptPayload")

    digest = attempt_request_hash(scope, payload)
    # The replay lookup comes before every other read: a retry returns the attempt the key already
    # committed even if the lesson or rubric has moved on since, and a different submission under
    # that key is a conflict rather than a second attempt.
    previous = attempts.stored_submission(scope, payload.replay_key)
    if previous is not None:
        if previous.request_hash != digest:
            raise ConflictFailure(
                ErrorCode.IDEMPOTENCY_CONFLICT,
                f"replay key {payload.replay_key} already committed a different submission for "
                f"{payload.activity_id}; IDD §6.2 and Engine Spec §4.4 make one key one result, so "
                "a changed answer needs a new key and a new attempt.",
                details={"operation": SUBMIT_ATTEMPT, "field": "replay_key"},
            )
        original = attempts.stored_attempt(scope, previous.attempt_id)
        _require_same_submission(original, payload)
        return SubmittedAttempt(
            attempt=original,
            method=submission_method(original),
            assistance=classify_assistance(original.assistance),
            replayed=True,
        )

    instant = _clock_value(clock)
    operation_run = _run_id_value(run_id)
    activity = _activity(records, scope, payload.activity_id)
    if payload.session_id is not None:
        _require_session_for_submission(
            records, scope, payload.session_id, activity.id, payload.lesson_version
        )
    lesson = _current_lesson(lessons, scope, activity.id)
    _require_lesson_version(lesson, payload.lesson_version)
    rubric = _frozen_rubric(records, scope, lesson, payload)
    response = bounded_response(payload.response)
    assistance = _recorded_assistance(payload.assistance)

    attempt = Attempt(
        id=_minted_attempt_id(new_attempt_id),
        activity_id=activity.id,
        session_id=payload.session_id,
        lesson_version=lesson.lesson.version,
        rubric_id=rubric.id,
        rubric_version=rubric.version,
        attempt_number=attempts.latest_attempt_number(scope, activity.id) + 1,
        response=response,
        assistance=assistance,
        submitted_at=instant,
    )
    # The frozen contract proves the rubric still judges this activity at the version the attempt
    # names; the reads above already refused a stale one, and this is the same rule on the built
    # record, so no attempt can carry provenance its own fields contradict.
    require_rubric_matches_attempt(rubric, attempt)

    committed = attempts.commit_attempt(
        scope,
        AttemptCommit(
            attempt=attempt,
            replay_key=payload.replay_key,
            request_hash=digest,
            run_id=operation_run,
            expected_attempt_number=attempt.attempt_number,
            created_at=instant,
        ),
    )
    stored = attempts.stored_attempt(scope, committed.attempt_id)
    if stored.id != committed.attempt_id:
        raise InvalidDocumentFailure(
            "the stored attempt names another identifier than the commit returned",
            record_id=committed.attempt_id,
            field="id",
        )
    if committed.replayed:
        # A concurrent call committed this key between the lookup above and the commit: the receipt
        # names the original attempt, so return that and confirm it is the same submission.
        _require_same_submission(stored, payload)
        return SubmittedAttempt(
            attempt=stored,
            method=submission_method(stored),
            assistance=classify_assistance(stored.assistance),
            replayed=True,
        )
    if stored != attempt:
        raise InvalidDocumentFailure(
            "the stored attempt differs from the payload the commit accepted",
            record_id=attempt.id,
            field="response",
        )
    return SubmittedAttempt(
        attempt=stored,
        method=submission_method(stored),
        assistance=classify_assistance(stored.assistance),
        replayed=False,
    )


def _activity(records: RecordStore, scope: Scope, activity_id: ActivityId) -> Activity:
    """Read one activity from the scoped record store.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the activity must be visible in.
        activity_id: `activity:<uuid7>` activity to read.

    Returns:
        The stored activity contract record.

    Raises:
        NotFoundFailure: If the activity is not visible in the scope.
        InvalidDocumentFailure: If the stored payload is not an `Activity` naming this identifier.
    """
    record = records.read(scope, activity_id)
    payload = record.payload
    if not isinstance(payload, Activity):
        raise InvalidDocumentFailure(
            "the activity record is not an Activity contract",
            record_id=activity_id,
            field="payload",
        )
    if payload.id != activity_id:
        raise InvalidDocumentFailure(
            "the activity record names another identifier",
            record_id=activity_id,
            field="id",
        )
    return payload


def _require_session_for_submission(
    records: RecordStore,
    scope: Scope,
    session_id: SessionId,
    activity_id: ActivityId,
    lesson_version: int,
) -> None:
    """Prove the named session works through the lesson and activity the attempt answers.

    A session of another owner or journey is already invisible to the scoped read, and a session
    that belongs to another activity cannot take this attempt either. Both are reported as the
    identical `NotFoundFailure`, so the call says nothing about whether the identifier exists
    (D-06).
    A session of this activity that pins another lesson version is a different case: it is visible,
    it is a real association, and the submission disagrees with it, so that is the retryable
    `STALE_VERSION` naming both versions.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the session must be visible in.
        session_id: `session:<uuid7>` session the submission names.
        activity_id: Activity the submission answers.
        lesson_version: Lesson version the submission names.

    Raises:
        NotFoundFailure: If the session is not visible in the scope, or belongs to another activity.
        ConflictFailure: `STALE_VERSION` when the session works through another lesson version than
            the one the submission names; both versions are reported.
        InvalidDocumentFailure: If the stored payload is not a `StudySession` naming this
            identifier.
    """
    record = records.read(scope, session_id)
    payload = record.payload
    if not isinstance(payload, StudySession):
        raise InvalidDocumentFailure(
            "the session record is not a StudySession contract",
            record_id=session_id,
            field="payload",
        )
    if payload.id != session_id or payload.activity_id != activity_id:
        raise NotFoundFailure()
    if payload.lesson_version != lesson_version:
        raise ConflictFailure(
            ErrorCode.STALE_VERSION,
            f"session {session_id} works through lesson version {payload.lesson_version} but the "
            f"submission answers lesson version {lesson_version}; an attempt belongs to the "
            "session that opened the lesson the learner read (LKRES §3).",
            details={
                "field": "lesson_version",
                "expected_version": lesson_version,
                "actual_version": payload.lesson_version,
            },
            retryable=True,
        )


def _current_lesson(lessons: LessonStore, scope: Scope, activity_id: ActivityId) -> StoredLesson:
    """Read the activity's current frozen lesson, which an attempt must be written against.

    Args:
        lessons: The I3.05 lesson port, read only.
        scope: Owner and journey the lesson must be visible in.
        activity_id: Activity the submission answers.

    Returns:
        The newest stored lesson row for the activity.

    Raises:
        NotFoundFailure: If the scope holds no lesson for the activity. A lesson is materialised
            before a learner can answer it, so there is nothing to submit against.
        InvalidDocumentFailure: If the stored lesson row does not decode.
    """
    lesson = lessons.current_lesson(scope, activity_id)
    if lesson is None:
        raise NotFoundFailure()
    return lesson


def _require_lesson_version(lesson: StoredLesson, requested: int) -> None:
    """Refuse a submission written against a lesson version the activity no longer holds.

    Args:
        lesson: The activity's current stored lesson row.
        requested: Lesson version the submitter says it saw.

    Raises:
        ConflictFailure: `STALE_VERSION` naming both versions in the message and in the allowlisted
            details, retryable because the caller can reload and answer the current lesson.
    """
    current = lesson.lesson.version
    if requested == current:
        return
    raise ConflictFailure(
        ErrorCode.STALE_VERSION,
        f"the submission names lesson version {requested} but activity "
        f"{lesson.lesson.activity_id} currently holds lesson version {current}; LKRES §3 makes a "
        "lesson revision a new version, so an answer is written against the lesson the learner "
        "actually saw.",
        details={
            "field": "lesson_version",
            "expected_version": requested,
            "actual_version": current,
        },
        retryable=True,
    )


def _frozen_rubric(
    records: RecordStore, scope: Scope, lesson: StoredLesson, payload: SubmitAttemptPayload
) -> Rubric:
    """Read the rubric the lesson froze and prove every version in play is the same one.

    Args:
        records: Scope-filtered record store.
        scope: Owner and journey the rubric must be visible in.
        lesson: The activity's current stored lesson row, holding the frozen rubric identifier.
        payload: Submission naming the rubric record and version the learner saw.

    Returns:
        The rubric record the attempt is judged against (I4.02 reads the same one from the attempt).

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` when the submission names another rubric record than
            the one the lesson froze; the named rubric does not judge this answer.
        ConflictFailure: `STALE_VERSION` when the rubric record is no longer the version the lesson
            pinned, or no longer the version the submission names; both versions are named.
        InvalidDocumentFailure: If the stored rubric record does not decode as the rubric the
            lesson's own row points at.
    """
    if payload.rubric_id != lesson.rubric_id:
        raise ValidationFailure(
            ErrorCode.UNKNOWN_REFERENCE,
            f"the submission names rubric {payload.rubric_id} but lesson version "
            f"{lesson.lesson.version} of {lesson.lesson.activity_id} froze rubric "
            f"{lesson.rubric_id}; plan §7.1 keys one rubric per activity, so another rubric cannot "
            "judge this answer.",
            details={"record_id": payload.rubric_id, "field": "rubric_id"},
        )
    record = records.read(scope, lesson.rubric_id)
    rubric = record.payload
    if not isinstance(rubric, Rubric):
        raise InvalidDocumentFailure(
            "the rubric record the lesson froze is not a Rubric contract",
            record_id=lesson.rubric_id,
            field="payload",
        )
    if rubric.activity_id != payload.activity_id:
        raise InvalidDocumentFailure(
            "the rubric record the lesson froze judges another activity",
            record_id=lesson.rubric_id,
            field="activity_id",
        )
    if lesson.lesson.rubric_version != rubric.version:
        raise ConflictFailure(
            ErrorCode.STALE_VERSION,
            f"lesson version {lesson.lesson.version} pinned rubric version "
            f"{lesson.lesson.rubric_version} but {rubric.id} is version {rubric.version}; PRD §5 "
            "rule 1 freezes the rubric before submission, so the lesson must be re-materialised "
            "against the revised rubric before an answer is accepted.",
            details={"field": "rubric_version", "record_id": rubric.id},
            retryable=True,
        )
    if payload.rubric_version != rubric.version:
        raise ConflictFailure(
            ErrorCode.STALE_VERSION,
            f"the submission names rubric version {payload.rubric_version} but {rubric.id} is "
            f"version {rubric.version}; IDD §7.2 freezes the rubric before the learner submits "
            "work, so an answer is judged by the version it was written against.",
            details={"field": "rubric_version", "record_id": rubric.id},
            retryable=True,
        )
    return rubric


def bounded_response(text: str) -> AttemptResponse:
    """Normalise one response once and refuse an empty one or one over the documented ceiling.

    The registered `submit_attempt` payload already refuses an empty answer through
    `AttemptResponse`, and this is the engine's own boundary: an operation never trusts a payload
    it was handed, so an unvalidated caller cannot store an empty answer either. The normalisation
    is the contract package's single line-ending pass, applied before the bound, so the ceiling
    describes the text that is stored and quoted later rather than the bytes that arrived.

    Args:
        text: Response text exactly as submitted.

    Returns:
        The normalised text that is stored: LF line endings, untrimmed and Unicode-composed exactly
        as submitted.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with `field="response"` when the normalised text is
            empty or contains no non-whitespace character, and with `limit` when it exceeds
            `MAX_ATTEMPT_RESPONSE_CHARS`. Both are refusals, never a truncation: truncation would
            silently move every response excerpt a later judgement quotes.
    """
    normalised = normalise_source_text(text)
    if not normalised or normalised.isspace():
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "a submission needs a non-empty response; an answer of spaces asserts nothing and "
            "would still be judged against the rubric.",
            details={"field": "response"},
        )
    if len(normalised) > MAX_ATTEMPT_RESPONSE_CHARS:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            f"the response is {len(normalised)} code points, over the "
            f"{MAX_ATTEMPT_RESPONSE_CHARS}-code-point ceiling; a submission is refused rather than "
            "truncated because truncation would silently move every response excerpt.",
            details={"field": "response", "limit": MAX_ATTEMPT_RESPONSE_CHARS},
        )
    return normalised


def _recorded_assistance(assistance: AssistanceLevel) -> AssistanceLevel:
    """Refuse an attempt whose assistance was not stated and keep the level that was.

    Args:
        assistance: Assistance level the submission names.

    Returns:
        The same level, once `classify_assistance` has proven it maps to one of the three
        classifications this operation records.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the level is `unknown`.
    """
    classify_assistance(assistance)
    return assistance


def _require_same_submission(stored: Attempt, payload: SubmitAttemptPayload) -> None:
    """Prove the attempt a replay key committed is the submission this call repeats.

    Args:
        stored: The attempt the replay key already committed.
        payload: The submission this call sent.

    Raises:
        InvalidDocumentFailure: If any submitted field differs from the stored attempt. The message
            names the disagreeing field only; the response text never appears in an error (D-06).
    """
    expected: tuple[tuple[str, object, object], ...] = (
        ("activity_id", stored.activity_id, payload.activity_id),
        ("session_id", stored.session_id, payload.session_id),
        ("lesson_version", stored.lesson_version, payload.lesson_version),
        ("rubric_id", stored.rubric_id, payload.rubric_id),
        ("rubric_version", stored.rubric_version, payload.rubric_version),
        ("response", stored.response, normalise_source_text(payload.response)),
        ("assistance", stored.assistance, payload.assistance),
    )
    for field, actual, requested in expected:
        if actual != requested:
            raise InvalidDocumentFailure(
                f"the attempt this replay key committed disagrees with the submission on {field}, "
                "so the receipt does not describe the answer it points at.",
                record_id=stored.id,
                field=field,
            )


def _clock_value(clock: Callable[[], datetime]) -> datetime:
    """Read the injected clock once and prove it returned a usable instant.

    Args:
        clock: Callable returning the commit instant.

    Returns:
        The timezone-aware instant the attempt records.

    Raises:
        ValueError: If the clock is not callable, or the instant it returned is not a
            timezone-aware datetime. Both are caller defects: a naive instant would compare as local
            time on one machine and UTC on another.
    """
    if not callable(clock):
        raise ValueError("submit_attempt needs a callable clock")
    instant = clock()
    if instant.utcoffset() is None:
        raise ValueError("the attempt clock must return a timezone-aware datetime")
    return instant


def _run_id_value(run_id: RunId) -> RunId:
    """Prove the operation run identifier is a D-04 `run:<uuid7>` value.

    Args:
        run_id: Run identifier the caller's runner supplied.

    Returns:
        The validated identifier.

    Raises:
        ValueError: If the value is not a `run:<uuid7>` identifier. It is recorded as provenance on
            the replay guard, so a made-up value would misdescribe the operation that wrote it.
    """
    try:
        return _RUN_ID_ADAPTER.validate_python(run_id)
    except ValidationError as error:
        raise ValueError("submit_attempt needs a run:<uuid7> operation run identifier") from error


def _minted_attempt_id(new_attempt_id: Callable[[], AttemptId]) -> AttemptId:
    """Mint one attempt identifier through the injected factory and prove its shape.

    Args:
        new_attempt_id: Authority that mints the identifier. It is called only when a commit will be
            made, so a replay mints nothing.

    Returns:
        The validated `attempt:<uuid7>` identifier.

    Raises:
        ValueError: If the factory is not callable, or returns something D-04 does not allow. A
            call-scoped `t1` or an uppercase UUID is refused rather than persisted.
    """
    if not callable(new_attempt_id):
        raise ValueError("submit_attempt needs a callable attempt identifier factory")
    try:
        return _ATTEMPT_ID_ADAPTER.validate_python(new_attempt_id())
    except ValidationError as error:
        raise ValueError(
            "the attempt identifier factory returned a value D-04 does not allow"
        ) from error
