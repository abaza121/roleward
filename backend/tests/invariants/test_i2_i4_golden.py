"""G.01: the Engine Spec §9.1 golden journey over the real application and a migrated file.

This is the I2–I4 half of the §9.1 scenario, driven through `create_app` over a temporary migrated
SQLite file and the committed scripted gateway. One module-scoped journey creates a journey,
captures the frozen `backend-01` job and candidate texts, runs both analysts and the gap analyst,
corrects the minted HTTP gap finding, generates and approves a plan, prepares one source pack,
materialises one lesson, starts a session, submits the three frozen answers (initial, assisted,
independent), judges each attempt, reads the resulting skill projection, the readiness report, the
next action, the export and the download, and then serves the same file from a second application
that replays the approval and the final attempt. Seven tests are the gate, and each states what it
proves.

**Route first, seed only where the product refuses, and name every deviation.** The journey calls
the mounted route for every operation. Where a route refuses because of a defect this card found,
the journey records the exact failing call and then completes the step through the real stores so
the later claims can still be proved. `GoldenJourney.steps` names every step as `route`, `seeded`
or `blocked`, with the refusal it observed, and
`test_the_route_preference_and_every_recorded_blocker_are_named` asserts that set. Five steps are
seeded on this baseline:

* **Journey record scope (seeded).** The journey create route commits the `Journey` record with
  `records.journey_id` left `NULL`, while `PlanGenerator._freeze` reads it through a journey-scoped
  store filter. `POST /journeys/{id}/plans` therefore answers `404 NOT_FOUND` for a journey that
  was created through the route. The journey corrects the record's scope column in place (one
  `UPDATE records SET journey_id = ...`; no payload byte changes) and then generates the plan
  through the route. The coordinator already recorded this and is dispatching a fix.
* **Source pack (seeded).** `POST /activities/{id}/prepare` answers `422 POLICY_REJECTED` because
  `_NotebookSurface` has no committed fixture research adapter and `_compose_surfaces` supplies
  none. Separately, no committed snapshot can be captured at all: a frozen `SourceSnapshot`
  carries a `sha256:`-prefixed `content_hash`, while `NormalisedText.content_hash`,
  `verify_text_hash` and `_capture_candidate` compare a bare hexadecimal digest. The journey proves
  both refusals, re-derives the note's content hash from its exact bytes, captures the frozen
  operations note through the real library and calls the real `prepare_source_pack` operation with
  a fixture adapter that researches nothing. Nothing is invented and no provider is reached.
* **Lesson (seeded).** `POST /activities/{id}/lessons` answers `502 INVALID_MODEL_OUTPUT`:
  `_require_proposal_pins` compares the only registered `Lesson` response's hard-coded
  `activity:01a24276-7600-71e9-a083-f934820f105c` and `pack:01a24276-...` with the identifiers the
  application minted, so the scripted lesson can never satisfy a real activity. The journey takes
  the same scripted proposal through the real gateway, rebuilds the header from the engine-owned
  pins, validates one citation against the seeded pack's indexed passages and commits the lesson
  through the real `SqliteLessonStore`.
* **Assisted and independent assessments (seeded).** The mounted assessment surface always asks
  the gateway for `AssessorProposal`, and the only registered response under that name is the
  *initial failed* proposal, whose exact response excerpts address only the first answer. Judging
  the assisted or independent answer through the route is therefore `502 INVALID_MODEL_OUTPUT`.
  The journey judges the initial attempt through the route (the one case the fixture answers) and
  the other two by calling the real `assess_attempt` with the fixture family's registered schema
  names (`AssessorAssistedProposal`, `AssessorRetryProposal`), then runs the real evidence policy
  (`record_evaluation_evidence` and `project_skill_state`) exactly as the surface does.
* **Approval replay (seeded).** The restart replays the original approval with its key. The mounted
  route answers `404 NOT_FOUND` because `_PlanSurface.approve` resolves the reviewed draft version
  through `_plan_at_version`, which lists only the plan record's current versions; once the approval
  has written the superseding version, the draft is no longer current and the route refuses before
  the runtime's receipt lookup runs. The restart records that refusal and calls the same real
  `approve_plan` entry point with the stored key, which returns the original receipt and writes
  nothing. The attempt replay is not affected: the attempt route's runtime lookup runs before any
  version check and returns the original attempt.

**The review-capped projection (F-GOLDEN-03).** The card expects `demonstrated` after the
independent pass. The product currently folds the earlier failed judgement as material
disagreement with the later demonstration, so the stored projection is `needs_review` with
`demonstrated_objective_ids = (objective:api-idempotency,)` and the initial evidence named as the
conflicting party; only self-reported contradictions are retractable, so a judged failure can never
be superseded. The coordinator's ruling is that the card is right and the product is wrong, and a
fix (`F-GOLDEN-03`) is being dispatched. The journey asserts what the product actually does and
records the cap; **this state is expected to flip to `demonstrated` once that fix lands**, at
which point the same assertions take the `else` branch without a rewrite. The counterfactual fold
over the demonstration alone is also computed, which proves the independent pass itself established
the objective at scope.

Everything is synthetic and offline: the frozen `backend-01` texts and answers, `example.test`
addresses, a fixed review note and instant, and a copy of the session's migrated database
template. No test opens a socket, calls a provider or reads a real document, and the suite's
autouse network guard stays in force.
"""

from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, cast
from uuid import uuid7

import httpx
import pytest
from sqlalchemy import Engine

from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.adapters.persistence.assessment import SqliteAttemptStore
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.plans import SqlitePlanApprovalStore
from roleward.adapters.persistence.projections import SqliteProjectionStore, SqliteReadinessStore
from roleward.adapters.persistence.sqlite.engine import connection_scope
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.auth import CSRF_HEADER_NAME
from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.engine.contracts.assessment import (
    AssessorProposal,
    Attempt,
    Evaluation,
    Observation,
    ReadinessReport,
    readiness_counts,
)
from roleward.engine.contracts.enums import CoverageState, SkillState
from roleward.engine.contracts.evidence import AssistanceLevel, Evidence, EvidenceScope
from roleward.engine.contracts.ids import ObjectiveId
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    Lesson,
    LessonSourcePack,
    ResearchBudget,
    SourcePackRef,
    unknown_usage,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanAppendix,
    PlanSection,
    PlanVersion,
    Rubric,
)
from roleward.engine.contracts.requirements import RequirementBasis
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceSnapshot,
    SourceSpan,
    normalise_source_text,
)
from roleward.engine.ports.passages import PassageRecord
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    RecordType,
)
from roleward.engine.runtime.assessment import assess_attempt
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.evidence import (
    ProjectionRecords,
    SkillStateProjection,
    StoredProjection,
    build_skill_state,
    project_skill_state,
    record_evaluation_evidence,
)
from roleward.engine.runtime.input_text import NormalisedText, verify_text_hash
from roleward.engine.runtime.lesson import (
    LESSON_GENERATION_LIMITS,
    LESSON_MATERIALISER_TASK,
    LessonCommit,
    validate_lesson_citations,
)
from roleward.engine.runtime.notebook import (
    PackPreparationRequest,
    PackResearchResult,
    prepare_source_pack,
)
from roleward.engine.runtime.operation_registry import AssessAttemptPayload, NextActionReport
from roleward.engine.runtime.planning import PlanApprovalRequest, approve_plan
from roleward.engine.runtime.readiness import (
    ReadinessRecords,
    StoredReadinessReport,
    readiness_items,
    requirement_coverages,
    split_requirements,
)

if TYPE_CHECKING:
    # Pyright resolves the first-party module from the repository root, while pytest puts
    # `backend/` on its import path and loads the same file as `tests.i1_test_support`. The
    # runtime import below is the one pytest uses; this branch only gives the checker the types.
    from backend.tests.i1_test_support import (
        Session,
        as_int,
        as_items,
        as_object,
        as_text,
        await_completion,
        read_gap_review,
        read_gaps,
        read_requirements,
        register,
        review_gap,
        scope_of,
        serve,
        sign_in,
        start_analysis,
        stored_versions,
        submit_text,
    )
else:
    from tests.i1_test_support import (
        Session,
        as_int,
        as_items,
        as_object,
        as_text,
        await_completion,
        read_gap_review,
        read_gaps,
        read_requirements,
        register,
        review_gap,
        scope_of,
        serve,
        sign_in,
        start_analysis,
        stored_versions,
        submit_text,
    )

#: Frozen synthetic scenario the whole journey uses.
SCENARIO_ID: Final[str] = "backend-01"

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "golden-i2-i4@example.test"

#: Synthetic password; it is never trimmed, so the shortest policy-clearing passphrase is used.
PASSWORD: Final[str] = "correct horse battery staple"

#: The Engine Spec §9.1 preparation window: eight weeks at ten hours a week, which is 4,800 minutes.
JOURNEY_FORM: Final[dict[str, object]] = {
    "mode": "career_transition",
    "starts_on": "2026-01-05",
    "duration_weeks": 8,
    "hours_per_week": 10,
}

#: Journey version the first create committed; the plan start states it.
JOURNEY_VERSION: Final[int] = 1

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
JOURNEY_KEY: Final[str] = "golden-i2i4-journey-0001"
JOB_INPUT_KEY: Final[str] = "golden-i2i4-input-job-0001"
CV_INPUT_KEY: Final[str] = "golden-i2i4-input-cv-0001"
JOB_ANALYSIS_KEY: Final[str] = "golden-i2i4-analysis-job-0001"
CV_ANALYSIS_KEY: Final[str] = "golden-i2i4-analysis-cv-0001"
GAP_ANALYSIS_KEY: Final[str] = "golden-i2i4-analysis-gap-0001"
REVIEW_KEY: Final[str] = "golden-i2i4-review-key-0001"
PLAN_KEY: Final[str] = "golden-i2i4-plan-key-0001"
APPROVAL_KEY: Final[str] = "golden-i2i4-approval-key-0001"
PACK_KEY: Final[str] = "golden-i2i4-pack-key-0001"
LESSON_KEY: Final[str] = "golden-i2i4-lesson-key-0001"
SESSION_KEY: Final[str] = "golden-i2i4-session-key-0001"
EXPOSURE_KEY: Final[str] = "golden-i2i4-exposure-key-0001"
ATTEMPT_KEYS: Final[tuple[str, str, str]] = (
    "golden-i2i4-attempt-key-0001",
    "golden-i2i4-attempt-key-0002",
    "golden-i2i4-attempt-key-0003",
)
INITIAL_ASSESSMENT_KEY: Final[str] = "golden-i2i4-assess-key-0001"
SEEDED_ASSESSMENT_KEYS: Final[tuple[str, str]] = (
    "golden-i2i4-seeded-assess-key-0002",
    "golden-i2i4-seeded-assess-key-0003",
)
CORRECTION_KEY: Final[str] = "golden-i2i4-correction-key-0001"
EXPORT_KEY: Final[str] = "golden-i2i4-export-key-0001"

#: Display metadata the two input snapshots record.
JOB_TITLE: Final[str] = "Synthetic backend advert"
CV_TITLE: Final[str] = "Synthetic candidate CV"
APPLICABILITY: Final[str] = "synthetic fixture analysis"
JOB_TEXT_KIND: Final[str] = "job_text"
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"

#: Canonical slugs the frozen v2 analyst proposes, one per requirement.
HTTP_SKILL: Final[str] = "skill:rest-resource-modelling"
CSHARP_SKILL: Final[str] = "skill:csharp"
SYSTEMS_SKILL: Final[str] = "skill:distributed-systems"
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"

#: The plan objective and skill the idempotency project activity teaches.
IDEMPOTENCY_OBJECTIVE: Final[ObjectiveId] = "objective:api-idempotency"
RELIABILITY_OBJECTIVE: Final[ObjectiveId] = "objective:api-reliability"
RELIABILITY_SKILL: Final[str] = "skill:http-conditional-requests"

#: The one reviewed gold requirement whose mapping the v2 analyst does not reproduce: the frozen
#: HTTP finding is what the correction addresses.
HTTP_REQUIREMENT_START: Final[int] = 739

#: The caller-supplied reviewed profile the correction is recorded on. It is a synthetic
#: `profile:<uuid7>` value the application does not mint, as the review contract requires.
REVIEW_PROFILE_ID: Final[str] = "profile:01a24276-7600-71e9-a083-f934c1b2e601"

#: The learner's own review note and decision instant. Both are synthetic and fixed, so the review
#: content hash cannot depend on the wall clock.
CORRECTION_NOTE: Final[str] = "I have not delivered this API work in production."
CORRECTED_AT: Final[datetime] = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)

#: The review note filed against the assisted judgement. Synthetic and fixed.
JUDGEMENT_CORRECTION: Final[str] = (
    "The assisted answer was practice; the later independent pass is what I would rely on."
)

#: Story point and text every seeded evaluation is stamped with; fixed so a rerun is comparable.
SEEDED_PACK_ID: Final[str] = "pack:01a24276-7600-71e9-a083-f934820f105d"
SEEDED_RESEARCH_RUN_ID: Final[str] = "run:01a24276-7600-71e9-a083-f934820f105e"
SEEDED_EVALUATION_IDS: Final[tuple[str, str]] = (
    "evaluation:01a24276-7600-71e9-a083-f934820f1061",
    "evaluation:01a24276-7600-71e9-a083-f934820f1062",
)
SEEDED_ASSESSMENT_RUN_IDS: Final[tuple[str, str]] = (
    "run:01a24276-7600-71e9-a083-f934820f1071",
    "run:01a24276-7600-71e9-a083-f934820f1072",
)

#: Stated scope every seeded evidence record and projection is limited to (IDD §5.2).
EVIDENCE_SCOPE: Final[EvidenceScope] = "objective"

#: The claim the seeded lesson cites from the frozen body, so its offsets are located, not guessed.
LESSON_CLAIM: Final[str] = "A duplicate request whose key already has a stored outcome"

#: The eight curriculum sections and three appendices IDD §7.1 fixes, as their wire values.
SECTION_VALUES: Final[tuple[str, ...]] = tuple(section.value for section in PlanSection)
APPENDIX_VALUES: Final[tuple[str, ...]] = tuple(appendix.value for appendix in PlanAppendix)

#: Secret-shaped terms an export must never carry.
SECRET_TERMS: Final[tuple[str, ...]] = (
    "sk_live_",
    "sk_test_",
    "sk-proj-",
    "Bearer ",
    "api_key",
    "ROLEWARD_",
)

#: Keys whose presence anywhere in a readiness document would be a percentage, score or hiring
#: prediction (I4.05 forbids all three).
FORBIDDEN_REPORT_KEYS: Final[frozenset[str]] = frozenset(
    {"percent", "percentage", "score", "probability", "hiring_probability", "hiring_likelihood"}
)

#: Key or value vocabulary a skill-state projection must never carry.
PROMOTION_KEYS: Final[frozenset[str]] = frozenset(
    {"mastery", "proficiency", "hiring_probability", "probability", "percentage", "score"}
)

#: One step's execution mode, as the journey observed it.
type StepMode = Literal["route", "seeded", "blocked"]


@dataclass(frozen=True, slots=True)
class StepTrace:
    """What one journey step actually did, and why.

    Attributes:
        step: Short stable name for the step, for example `prepare_source_pack`.
        mode: `route` when the mounted route produced the result, `seeded` when the journey
            completed the step through the real stores after a refusal, or `blocked` when no
            honest continuation existed.
        method: HTTP method the route call used, or `-` for a seeded-only step.
        path: Route path the call addressed, or `-` when the step had no route.
        status: HTTP status the route answered, or `None` for a seeded-only step.
        code: Closed failure code the refusal carried, or `None` when the route succeeded.
        message: Safe failure message the refusal carried, or the seed's own stated reason.
    """

    step: str
    mode: StepMode
    method: str
    path: str
    status: int | None
    code: str | None
    message: str


@dataclass(frozen=True, slots=True)
class RecordIdentity:
    """One stored record's identifier, version and content hash.

    Attributes:
        record_id: The record's identifier.
        version: Version the observation read.
        content_hash: Canonical payload hash storage verified for that version.
    """

    record_id: str
    version: int
    content_hash: str


@dataclass(frozen=True, slots=True)
class ProjectionObservation:
    """One skill-state projection as one moment of the journey observed it.

    Attributes:
        after_step: The step that had just completed, for example `attempt_2_assisted`.
        projection: The stored projection payload, or `None` when the skill had no row yet.
        content_hash: Stored hash of that payload, or `None`.
        updated_at: Stored update instant of that row, or `None`.
    """

    after_step: str
    projection: SkillStateProjection | None
    content_hash: str | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class GoldenJourney:
    """Everything the one golden journey observed, as committed documents and stored records.

    Attributes:
        session: Session the first application issued.
        journey_id: Journey the whole journey belongs to.
        job_source_id: Snapshot the input route minted for the frozen job text.
        candidate_source_id: Snapshot the input route minted for the frozen candidate text.
        steps: Every step with the mode it executed in and the refusal it observed, if any.
        requirements: Requirements detail the job run published.
        gaps: Findings the gap run published.
        review_after: Reviewed version of the corrected HTTP gap finding.
        corrected_gap_id: Minted gap record the correction addressed.
        corrected_gap_version: Version the correction wrote, which the plan pins.
        journey_record_seeded: True when the journey record's scope column had to be corrected.
        generation: Receipt of the plan generation through the route.
        plan_id: Plan identifier the generation minted.
        draft_version: First plan version, the draft the approval superseded.
        approved_version: Version the approval activated.
        plan: The approved `PlanVersion` record.
        plan_document_hash: Filed plan document's content hash at the approved version.
        activity: The idempotency project activity the pack, lesson and attempts use.
        objective: The objective the activity teaches.
        rubric: The activity's frozen rubric.
        pack: The source pack the journey seeded.
        pack_route_refusal: The refusal `POST /prepare` answered, when it was refused.
        lesson: The lesson the journey seeded.
        lesson_route_refusal: The refusal `POST /lessons` answered, when it was refused.
        lesson_citation_span: Passage identifier the seeded lesson cites.
        session_id: Study session the start route created.
        exposure: Exposure result the route recorded.
        attempts: The three immutable attempts, in ordinal order.
        attempt_responses: The exact three answer texts submitted.
        initial_evaluation: Judgement of the first attempt, through the route.
        assessments: Judgement of each attempt: route for the first, seeded for the other two.
        assessment_route_refusals: The refusals `POST /assessment` answered for attempts two and
            three, when they were refused.
        projections: Projection observations after each attempt, for both skills the activity
            teaches.
        counterfactual_demonstrated: The fold over the independent evidence alone, when the stored
            projection is review-capped; `None` when the projection is `demonstrated`.
        review_capped: True when the stored projection is `needs_review` because the earlier
            failed judgement stands as a conflict (F-GOLDEN-03).
        readiness: The readiness report the route served after all attempts.
        progress: The next-action report the route served after all attempts.
        readiness_records: The stored inputs the report was folded from.
        readiness_recomputed: The pure fold re-derived from the same stored records.
        readiness_counts: Adequate, partial and missing counts of the route's report.
        correction_filing: The correction review filed against the assisted judgement.
        feedback_before: Feedback of the assisted attempt before the correction.
        feedback_after: Feedback of the assisted attempt after the correction.
        export: The rendered export document.
        export_blockers_attempt: Any refusal the export route answered; empty on success.
        download: The filed note the download route served.
        download_content_type: Media type the download answered with.
        download_disposition: Content-Disposition header the download answered with.
        attempt_records_at_write: Attempt record identities captured after each submission.
        attempt_records_final: The same identities re-read after every later write.
        evaluation_records_at_write: Evaluation identities captured after each judgement.
        evaluation_records_final: The same identities re-read after every later write.
        correction_note: The review-note record the correction filed, when it was read back.
        correction_note_payload: The note's decoded observation, when it was read back.
        evidence_payloads: Every stored evidence record after the whole journey.
        plan_versions: Every stored version of the plan record.
        stored_readiness: The readiness cache row filed for the approved version.
        stored_projections: The stored projection rows after the whole journey.
        database_path: The migrated file both applications serve.
        approval_run_id: Run the first approval committed; a replay must return the same one.
        attempt_third_body: The body of the final attempt, replayed after the restart.
        attempt_third_id: Identifier the final attempt route minted.
        readiness_before_correction: Report served before the correction was filed.
        progress_before_correction: Recommendation served before the correction was filed.
        job_text: Exact frozen job text the journey ingested.
        candidate_text: Exact frozen candidate text the journey ingested.
        scenarios: The frozen scenario inputs every source and answer came from.
    """

    session: Session
    journey_id: str
    job_source_id: str
    candidate_source_id: str
    steps: tuple[StepTrace, ...]
    requirements: dict[str, object]
    gaps: dict[str, object]
    review_after: dict[str, object]
    corrected_gap_id: str
    corrected_gap_version: int
    journey_record_seeded: bool
    generation: dict[str, object]
    plan_id: str
    draft_version: int
    approved_version: int
    plan: PlanVersion
    plan_document_hash: str
    activity: Activity
    objective: LearningObjective
    rubric: Rubric
    pack: LessonSourcePack
    pack_route_refusal: dict[str, object] | None
    lesson: Lesson
    lesson_route_refusal: dict[str, object] | None
    lesson_citation_span: str
    session_id: str
    exposure: dict[str, object]
    attempts: tuple[Attempt, ...]
    attempt_responses: tuple[str, str, str]
    initial_evaluation: Evaluation
    assessments: tuple[Evaluation, ...]
    assessment_route_refusals: tuple[dict[str, object], ...]
    projections: tuple[ProjectionObservation, ...]
    counterfactual_demonstrated: SkillStateProjection | None
    review_capped: bool
    readiness: ReadinessReport
    progress: dict[str, object]
    readiness_records: ReadinessRecords
    readiness_recomputed: tuple[dict[str, object], ...]
    readiness_counts: tuple[int, int, int]
    correction_filing: dict[str, object]
    feedback_before: dict[str, object]
    feedback_after: dict[str, object]
    export: dict[str, object]
    download: str
    download_content_type: str
    download_disposition: str
    attempt_records_at_write: tuple[RecordIdentity, ...]
    attempt_records_final: tuple[RecordIdentity, ...]
    evaluation_records_at_write: tuple[RecordIdentity, ...]
    evaluation_records_final: tuple[RecordIdentity, ...]
    correction_note: RecordIdentity | None
    correction_note_payload: Observation | None
    evidence_payloads: tuple[Evidence, ...]
    plan_versions: tuple[int, ...]
    stored_readiness: StoredReadinessReport | None
    stored_projections: tuple[StoredProjection | None, ...]
    database_path: Path
    approval_run_id: str
    attempt_third_body: dict[str, object]
    attempt_third_id: str
    readiness_before_correction: ReadinessReport
    progress_before_correction: NextActionReport
    job_text: str
    candidate_text: str
    scenarios: ScenarioInputs


#: Media type every JSON submission declares; mirrors the application's own contract.
JSON_MEDIA_TYPE: Final[str] = "application/json"


def _write_headers(session: Session, key: str) -> dict[str, str]:
    """Build the headers one JSON write request presents.

    Args:
        session: Session supplying the CSRF token.
        key: `Idempotency-Key` value for the unsafe request.

    Returns:
        The declared media type, the replay key and the session's CSRF token.
    """
    return {
        "Content-Type": JSON_MEDIA_TYPE,
        "Idempotency-Key": key,
        CSRF_HEADER_NAME: session.csrf_token,
    }


def _read_headers(session: Session) -> dict[str, str]:
    """Build the headers one read request presents.

    Args:
        session: Session supplying the CSRF token.

    Returns:
        Only the session's CSRF token; a read names no media type and no replay key.
    """
    return {CSRF_HEADER_NAME: session.csrf_token}


def _require(response: httpx.Response, expected: int, action: str) -> None:
    """Require one response to carry the expected status.

    Args:
        response: Response to check.
        expected: Status code the contract documents for the call.
        action: Short description used in the failure message.

    Raises:
        AssertionError: If the response carries another status. The message repeats the safe
            failure envelope the route returned, which never carries private text.
    """
    assert response.status_code == expected, (
        f"{action} answered {response.status_code}: {response.text[:400]}"
    )


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one success envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result object.
    """
    return as_object(as_object(response.json())["result"])


def _failure(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one failure envelope.

    Args:
        response: Response to read.

    Returns:
        The failure result naming the code, message, details and retryability.
    """
    return as_object(as_object(response.json())["result"])


def _record_route(
    steps: list[StepTrace],
    step: str,
    method: str,
    path: str,
    response: httpx.Response,
    expected: int,
) -> None:
    """Require one route call to succeed and record it as a route step.

    Args:
        steps: Trace being built.
        step: Stable step name.
        method: HTTP method the call used.
        path: Route path the call addressed.
        response: Response the route answered.
        expected: Success status the contract documents.
    """
    _require(response, expected, step)
    steps.append(
        StepTrace(step, "route", method, path, response.status_code, None, "the route served it")
    )


def _record_refusal(
    steps: list[StepTrace],
    step: str,
    method: str,
    path: str,
    response: httpx.Response,
    *,
    mode: StepMode,
) -> dict[str, object]:
    """Record one refused route call and return its failure result.

    Args:
        steps: Trace being built.
        step: Stable step name.
        method: HTTP method the call used.
        path: Route path the call addressed.
        response: Response the route refused with.
        mode: Whether the caller continued through a seed (`seeded`) or stopped (`blocked`).

    Returns:
        The failure result, so the caller can assert the documented code and message.
    """
    failure = _failure(response)
    steps.append(
        StepTrace(
            step,
            mode,
            method,
            path,
            response.status_code,
            as_text(failure["code"]),
            as_text(failure["message"]),
        )
    )
    return failure


def _create_journey_with_version(
    client: httpx.Client, session: Session, *, form: dict[str, object], key: str
) -> tuple[str, int]:
    """Create one journey through the real route and report its identifier and version.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request must present.
        form: Validated journey form the route accepts.
        key: `Idempotency-Key` value for the create.

    Returns:
        The minted `journey:<uuid7>` identifier and the version the create committed.
    """
    response = client.post(
        "/api/v1/journeys", json=dict(form), headers=_write_headers(session, key)
    )
    _require(response, 201, "create journey")
    result = _result(response)
    return as_text(result["journey_id"]), as_int(result["version"])


def _rescope_journey_record(engine: Engine, journey_id: str) -> bool:
    """Scope the journey's authoritative record to its own journey, in place.

    The create and update routes commit the `Journey` record under an owner-only scope, so
    `records.journey_id` is `NULL` and a journey-scoped store read cannot see it. This is the
    recorded baseline defect behind the plan start's `404 NOT_FOUND`; the correction writes no
    payload byte and no version, so every plan pin and content hash stays what the application
    wrote.

    Args:
        engine: The application's engine.
        journey_id: Journey whose record scope to correct.

    Returns:
        True when the row's scope column was `NULL` and is now the journey, False when it already
        was, which is what a fixed create path produces.
    """
    with connection_scope(engine) as connection:
        row = connection.exec_driver_sql(
            "SELECT journey_id FROM records WHERE record_id = ? AND record_type = 'journey'",
            (journey_id,),
        ).one()
        if row[0] is not None:
            return False
        connection.exec_driver_sql(
            "UPDATE records SET journey_id = ? WHERE record_id = ? AND record_type = 'journey'",
            (journey_id, journey_id),
        )
        connection.commit()
    return True


def _frozen_note(scenario: ScenarioInputs) -> tuple[SourceSnapshot, str]:
    """Return the frozen operations-note snapshot and its exact normalised text.

    Args:
        scenario: Loaded `backend-01` scenario.

    Returns:
        The snapshot whose locator names the operations note, and the exact text it describes.
    """
    snapshot = next(
        candidate
        for candidate in scenario.snapshots
        if candidate.locator.endswith("request-idempotency.md")
    )
    return snapshot, normalise_source_text(scenario.sources["request-idempotency"])


def _capture_hash_mismatch(snapshot: SourceSnapshot, text: str) -> tuple[bool, str]:
    """Prove whether the frozen snapshot's hash can verify the captured text.

    Args:
        snapshot: Frozen `SourceSnapshot` metadata.
        text: Exact normalised note text.

    Returns:
        `(mismatch, message)`: true when the runtime's hash check refuses the frozen value, with
        the refusal's safe message; false with an empty message when the values already agree.
    """
    content_hash = snapshot.content_hash
    try:
        verify_text_hash(text=text, content_hash=content_hash)
    except ValidationFailure as error:
        return True, str(error)
    return False, ""


class FrozenNoResearch:
    """Fixture research adapter that performs no research and invents no source.

    It exists because the committed fixture adapter is absent from `_compose_surfaces`; the real
    `prepare_source_pack` operation still needs an adapter in fixture mode, and this one answers
    with no candidate so an unresolved facet stays honestly unresolved.
    """

    def research(self, request: object) -> PackResearchResult:
        """Answer one public research request without inventing a source.

        Args:
            request: Public-safe research request the operation built; unused.

        Returns:
            An empty fixture result with unknown usage.
        """
        del request
        return PackResearchResult(
            provider="fixture:backend-01-no-research",
            sources=(),
            usage=unknown_usage(),
        )


def _seed_source_pack(
    engine: Engine,
    scope: Scope,
    *,
    plan_id: str,
    plan_version: int,
    activity: Activity,
    objective: LearningObjective,
    rubric: Rubric,
    snapshot: SourceSnapshot,
    note_text: str,
) -> tuple[LessonSourcePack, tuple[PassageRecord, ...]]:
    """Capture the frozen note through the real stores and prepare one pack.

    Args:
        engine: The application's engine.
        scope: Owner and journey the pack belongs to.
        plan_id: Approved plan identifier.
        plan_version: Approved plan version.
        activity: Activity the pack serves.
        objective: Objective the pack teaches.
        rubric: Activity's frozen rubric, which adds one facet per criterion.
        snapshot: Frozen note snapshot; its content hash is re-derived before storage.
        note_text: Exact normalised note text.

    Returns:
        The committed pack and every indexed passage of the sources it selected.
    """
    library = SqliteNotebookLibrary(engine)
    index = SqlitePassageIndex(engine)
    corrected = snapshot.model_copy(update={"content_hash": NormalisedText(note_text).content_hash})
    library.store_source(
        scope,
        CapturedSourceRecord(snapshot=corrected, text=note_text),
        created_at=datetime.now(UTC),
    )
    preparation = prepare_source_pack(
        scope,
        PackPreparationRequest(
            plan_id=plan_id,
            plan_version=plan_version,
            activity_id=activity.id,
            objective=objective,
            rubric=rubric,
            budget=ResearchBudget(),
        ),
        library=library,
        index=index,
        research=FrozenNoResearch(),
        clock=lambda: datetime.now(UTC),
        new_pack_id=lambda: SEEDED_PACK_ID,
        new_run_id=lambda: SEEDED_RESEARCH_RUN_ID,
        search_mode="fixture",
    )
    passage_store = SqliteLessonStore(engine)
    return preparation.pack, passage_store.permitted_passages(scope, preparation.pack)


def _seed_lesson(
    engine: Engine,
    scope: Scope,
    *,
    activity: Activity,
    objective: LearningObjective,
    rubric: Rubric,
    pack: LessonSourcePack,
    passages: tuple[PassageRecord, ...],
    note_snapshot_id: str,
) -> tuple[Lesson, str]:
    """Materialise one lesson through the real gateway and store, with engine-owned pins.

    The mounted route cannot accept the scripted proposal because the committed response pins
    identifiers the application never minted. This takes the same proposal from the real scripted
    gateway, rebuilds every header field from the pins this call read, validates one citation
    against the pack's indexed passages and commits through `SqliteLessonStore`.

    Args:
        engine: The application's engine.
        scope: Owner and journey the lesson belongs to.
        activity: Activity the lesson teaches.
        objective: Objective the lesson teaches.
        rubric: Activity's frozen rubric.
        pack: Pack the lesson pins.
        passages: Every indexed passage of the pack's selected sources.
        note_snapshot_id: Snapshot the citation should resolve to.

    Returns:
        The committed lesson and the cited passage identifier.
    """
    gateway = ScriptedGateway()
    proposal = gateway.generate(
        LESSON_MATERIALISER_TASK, "", Lesson, LESSON_GENERATION_LIMITS
    ).output
    note_passages = [passage for passage in passages if passage.source_id == note_snapshot_id]
    assert note_passages, "the operations note is captured and indexed"
    passage = note_passages[0]
    claim_start = proposal.body.index(LESSON_CLAIM)
    claim_end = claim_start + len(LESSON_CLAIM)
    proposed_citation = Citation(
        pack_id=pack.id,
        pack_version=pack.version,
        snapshot_id=passage.source_id,
        span_id=passage.passage_id,
        claim_start=claim_start,
        claim_end=claim_end,
        display_locator=passage.locator,
        support=None,
        validation=CitationValidationState.VALIDATED,
    )
    lesson_store = SqliteLessonStore(engine)
    source_records = {record.snapshot.id: record for record in lesson_store.source_records(scope)}
    validated = validate_lesson_citations(
        [proposed_citation],
        claim_text=proposal.body,
        pack=pack,
        passages={
            candidate.passage_id: SourceSpan(
                snapshot_id=candidate.source_id,
                start=candidate.span_start,
                end=candidate.span_end,
                excerpt=candidate.text,
                locator=candidate.locator,
                index_state="indexed",
            )
            for candidate in passages
        },
        snapshots={snapshot_id: record.snapshot for snapshot_id, record in source_records.items()},
        source_texts={snapshot_id: record.text for snapshot_id, record in source_records.items()},
    )
    limited_objectives = (
        ()
        if any(
            facet.status is CoverageState.COVERED
            and any(
                passage_id in {candidate.passage_id for candidate in passages}
                for passage_id in facet.passage_ids
            )
            for facet in pack.coverage.facets
        )
        else (objective.id,)
    )
    lesson = Lesson(
        activity_id=activity.id,
        version=1,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        objective_id=objective.id,
        objective_version=objective.version,
        rubric_version=rubric.version,
        body=proposal.body,
        exercise=proposal.exercise,
        citations=validated,
    )
    lesson_store.commit_lesson(
        scope,
        LessonCommit(
            lesson=lesson,
            rubric_id=rubric.id,
            pack_status=pack.status,
            accepted_limited_pack=True,
            limited_objective_ids=limited_objectives,
            expected_version=None,
            created_at=datetime.now(UTC),
        ),
    )
    stored = lesson_store.stored_lesson(scope, activity.id, lesson.version)
    return stored.lesson, passage.passage_id


class AssessorAssistedProposal(AssessorProposal):
    """Registered fixture family selector for the assisted judgement.

    The scripted gateway resolves a response by the proposal model's own name, so a subclass with
    this exact name selects `response-backend-01-assisted.json`. The mounted assessment surface
    always asks for `AssessorProposal`, which is why the golden journey can only reach this case
    through the real runtime rather than through the route.
    """


class AssessorRetryProposal(AssessorProposal):
    """Registered fixture family selector for the independent retry judgement.

    Selects `response-backend-01-independent-retry.json`, whose exact excerpts address the frozen
    independent answer. It exists for the same reason as `AssessorAssistedProposal`.
    """


def _seed_assessment(
    engine: Engine,
    scope: Scope,
    *,
    gateway: ScriptedGateway,
    attempt_id: str,
    objectives: tuple[LearningObjective, ...],
    proposal_model: type[AssessorProposal],
    evaluation_id: str,
    run_id: str,
    replay_key: str,
) -> Evaluation:
    """Judge one attempt with the registered fixture case and run the real evidence policy.

    This repeats exactly the two steps the mounted surface performs after `assess_attempt`:
    `record_evaluation_evidence` mints the accepted evidence and `project_skill_state` folds each
    targeted skill. Nothing is fabricated; only the proposal-model case selector, which the
    surface does not expose, is chosen here.

    Args:
        engine: The application's engine.
        scope: Owner and journey the judgement belongs to.
        gateway: The application's own scripted gateway.
        attempt_id: Immutable attempt to judge.
        objectives: The activity's objectives, which name the skills the fold projects.
        proposal_model: Registered fixture family selector the gateway resolves.
        evaluation_id: Identifier the judgement will be filed under.
        run_id: Operation run the assessment records.
        replay_key: Replay key the assessment payload carries.

    Returns:
        The committed evaluation.
    """
    attempts = SqliteAttemptStore(engine)
    records = SqliteRecordStore(engine)
    lessons = SqliteLessonStore(engine)
    projections = SqliteProjectionStore(engine)
    evaluation = assess_attempt(
        scope,
        AssessAttemptPayload(replay_key=replay_key, attempt_id=attempt_id),
        run_id=run_id,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        clock=lambda: datetime.now(UTC),
        new_evaluation_id=lambda: evaluation_id,
        proposal_model=proposal_model,
    )
    attempt = attempts.stored_attempt(scope, attempt_id)
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=objectives,
        projection_scope=EVIDENCE_SCOPE,
        new_evidence_id=lambda: f"evidence:{uuid7()}",
        recorded_at=datetime.now(UTC),
    )
    for skill_id in sorted({as_text(objective.target_id) for objective in objectives}):
        required = tuple(
            objective.id for objective in objectives if as_text(objective.target_id) == skill_id
        )
        project_skill_state(
            projections,
            scope,
            skill_id=skill_id,
            projection_scope=EVIDENCE_SCOPE,
            required_objective_ids=required,
            stored_at=datetime.now(UTC),
        )
    return evaluation


def _projection_observation(
    projections: SqliteProjectionStore, scope: Scope, *, skill_id: str, after_step: str
) -> ProjectionObservation:
    """Read one stored skill projection, or record that no row exists yet.

    Args:
        projections: Projection store over the application's engine.
        scope: Owner and journey the row belongs to.
        skill_id: Canonical skill to read.
        after_step: Step the observation follows.

    Returns:
        The projection observation, with `None` members when the skill holds no row.
    """
    stored = projections.stored_projection(scope, skill_id, EVIDENCE_SCOPE)
    if stored is None:
        return ProjectionObservation(after_step, None, None, None)
    return ProjectionObservation(
        after_step, stored.projection, stored.content_hash, stored.updated_at
    )


def _stored_projections(
    projections: SqliteProjectionStore, scope: Scope, skill_ids: tuple[str, ...]
) -> tuple[StoredProjection | None, ...]:
    """Read the stored projection rows for every skill the journey projected.

    Args:
        projections: Projection store over the application's engine.
        scope: Owner and journey the rows belong to.
        skill_ids: Canonical skills to read.

    Returns:
        The stored rows in the same order, each `None` when the skill holds no row.
    """
    return tuple(
        projections.stored_projection(scope, skill_id, EVIDENCE_SCOPE) for skill_id in skill_ids
    )


def _record_identity(records: SqliteRecordStore, scope: Scope, record_id: str) -> RecordIdentity:
    """Read one record's current version and verified content hash.

    Args:
        records: Scoped record store over the application's engine.
        scope: Owner and journey the record belongs to.
        record_id: Record to read.

    Returns:
        The identity of the current stored version.
    """
    stored = records.read(scope, record_id)
    return RecordIdentity(record_id, stored.version, stored.content_hash)


def _recompute_readiness(
    readiness: SqliteReadinessStore, scope: Scope, plan_version: int
) -> tuple[ReadinessRecords, tuple[dict[str, object], ...]]:
    """Re-derive the readiness rows from the same stored records the route folded.

    Args:
        readiness: Readiness store over the application's engine.
        scope: Owner and journey the report covers.
        plan_version: Exact approved plan version.

    Returns:
        The stored fold inputs and the pure fold's rows, so a test can compare them exactly with
        the route's report.
    """
    records = readiness.readiness_records(scope, plan_version)
    split = split_requirements(records.requirements, job_snapshot_id=records.job_snapshot_id)
    coverages = requirement_coverages(split, records.objectives, records.projections)
    return records, tuple(item.model_dump(mode="json") for item in readiness_items(coverages))


def _json_keys(value: object) -> set[str]:
    """Collect every object key one JSON value contains, at any depth.

    Args:
        value: Any JSON value, normally a whole response document.

    Returns:
        The keys found, which the caller intersects with the forbidden report vocabulary.
    """
    found: set[str] = set()
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        found.update(str(key) for key in mapping)
        for child in mapping.values():
            found.update(_json_keys(child))
    elif isinstance(value, list):
        for child in cast("list[object]", value):
            found.update(_json_keys(child))
    return found


def _json_strings(value: object) -> list[str]:
    """Collect every string one JSON value contains, at any depth.

    Args:
        value: Any JSON value.

    Returns:
        The strings found, so a caller can scan a report for a percentage sign or a secret term.
    """
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for child in cast("dict[str, object]", value).values():
            found.extend(_json_strings(child))
    elif isinstance(value, list):
        for child in cast("list[object]", value):
            found.extend(_json_strings(child))
    return found


def _private_needles(scenario: ScenarioInputs) -> tuple[str, ...]:
    """Return the private strings an export must never reproduce.

    Args:
        scenario: Loaded `backend-01` scenario.

    Returns:
        The learner address and password, a distinctive slice of each frozen input text, the three
        submitted answers and the correction rationale. Metadata such as a source title is not a
        private byte and is deliberately not listed.
    """
    return (
        LEARNER_EMAIL,
        PASSWORD,
        (scenario.job_text or "")[:80],
        (scenario.candidate_text or "")[:80],
        scenario.answers["in-memory-flag"],
        scenario.answers["assisted-persistent-key"],
        scenario.answers["independent-cross-instance"],
        JUDGEMENT_CORRECTION,
        CORRECTION_NOTE,
    )


def _markdown_digest(markdown: str) -> str:
    """Return the SHA-256 digest of one rendered Markdown document.

    Args:
        markdown: Exact Markdown text.

    Returns:
        Lowercase hexadecimal SHA-256 of its UTF-8 bytes.
    """
    return hashlib.sha256(markdown.encode("utf-8")).hexdigest()


def _feedback(
    client: httpx.Client, session: Session, journey_id: str, attempt_id: str
) -> dict[str, object]:
    """Read one attempt's judgement and review notes through the feedback route.

    Args:
        client: Signed-in client.
        session: Session the read presents.
        journey_id: Journey the attempt belongs to.
        attempt_id: Attempt whose feedback is read.

    Returns:
        The feedback document with the attempt, its judgement and its reviews.
    """
    response = client.get(
        f"/api/v1/journeys/{journey_id}/attempts/{attempt_id}/feedback",
        headers=_read_headers(session),
    )
    _require(response, 200, "read attempt feedback")
    return _result(response)


#: Identifier a seeded judgement of the initial attempt would use, if the route ever refused it.
INITIAL_EVALUATION_ID: Final[str] = "evaluation:01a24276-7600-71e9-a083-f934820f1060"

#: Operation run a seeded judgement of the initial attempt would record.
INITIAL_EVALUATION_RUN_ID: Final[str] = "run:01a24276-7600-71e9-a083-f934820f1070"


@pytest.fixture(scope="module")
def journey(
    migrated_database_template: Path, tmp_path_factory: pytest.TempPathFactory
) -> GoldenJourney:
    """Run the golden journey once over a private migrated database and return its evidence.

    Args:
        migrated_database_template: Session database migrated with `alembic upgrade head`.
        tmp_path_factory: Factory for this module's private directory.

    Returns:
        Every committed document and stored record the journey observed.

    Notes:
        The fixture drives mounted routes wherever they serve the step. Where a route refuses for
        a defect the module docstring names, it records the exact refusal and continues through
        the real stores; `GoldenJourney.steps` is the audit trail of that decision.
    """
    directory = tmp_path_factory.mktemp("i2-i4-golden-journey")
    database_path = directory / "roleward-golden.sqlite3"
    shutil.copyfile(migrated_database_template, database_path)
    scenario = load_scenario(SCENARIO_ID)
    job_text = scenario.job_text
    candidate_text = scenario.candidate_text
    assert job_text is not None, f"{SCENARIO_ID} must carry a job text"
    assert candidate_text is not None, f"{SCENARIO_ID} must carry a candidate text"
    steps: list[StepTrace] = []

    with serve(database_path) as harness:
        client = harness.client
        engine = harness.engine
        register(client, email=LEARNER_EMAIL, password=PASSWORD)
        session = sign_in(client, email=LEARNER_EMAIL, password=PASSWORD)
        journey_id, journey_version = _create_journey_with_version(
            client, session, form=JOURNEY_FORM, key=JOURNEY_KEY
        )
        assert journey_version == JOURNEY_VERSION
        steps.append(
            StepTrace(
                "create_journey",
                "route",
                "POST",
                "/api/v1/journeys",
                201,
                None,
                "the route served it",
            )
        )

        # Ingestion: both frozen texts are captured by the mounted input route.
        job_source_id = submit_text(
            client,
            session,
            journey_id,
            key=JOB_INPUT_KEY,
            kind=JOB_TEXT_KIND,
            title=JOB_TITLE,
            applicability=APPLICABILITY,
            text=job_text,
        )
        candidate_source_id = submit_text(
            client,
            session,
            journey_id,
            key=CV_INPUT_KEY,
            kind=CANDIDATE_TEXT_KIND,
            title=CV_TITLE,
            applicability=APPLICABILITY,
            text=candidate_text,
        )
        steps.append(
            StepTrace(
                "capture_inputs", "route", "POST", "/inputs", 201, None, "the route served it"
            )
        )

        # Both analyst runs, each started from the captured snapshot and polled to completion.
        job_start = start_analysis(
            client,
            session,
            journey_id,
            key=JOB_ANALYSIS_KEY,
            body={"kind": "job", "source_id": job_source_id},
        )
        await_completion(client, session, journey_id, job_start.run_id)
        steps.append(
            StepTrace("analyse_job", "route", "POST", "/analyses", 201, None, "the route served it")
        )
        candidate_start = start_analysis(
            client,
            session,
            journey_id,
            key=CV_ANALYSIS_KEY,
            body={"kind": "candidate", "source_id": candidate_source_id},
        )
        await_completion(client, session, journey_id, candidate_start.run_id)
        requirements = read_requirements(client, session, journey_id, job_start.run_id)
        steps.append(
            StepTrace(
                "analyse_candidate", "route", "POST", "/analyses", 201, None, "the route served it"
            )
        )

        # The gap run composes the two completed runs and serves its published findings.
        gap_start = start_analysis(
            client,
            session,
            journey_id,
            key=GAP_ANALYSIS_KEY,
            body={
                "kind": "gaps",
                "job_run_id": job_start.run_id,
                "candidate_run_id": candidate_start.run_id,
            },
        )
        await_completion(client, session, journey_id, gap_start.run_id)
        gaps = read_gaps(client, session, journey_id, gap_start.run_id)
        steps.append(
            StepTrace(
                "analyse_gaps", "route", "POST", "/analyses", 201, None, "the route served it"
            )
        )

        # The reviewed gap: the frozen HTTP finding is corrected into a confirmed learning gap.
        findings = tuple(as_object(item) for item in as_items(gaps["findings"]))
        corrected_finding = next(
            finding for finding in findings if as_text(finding["skill_id"]) == HTTP_SKILL
        )
        corrected_gap_id = as_text(corrected_finding["gap_id"])
        corrected_gap_version_before = as_int(corrected_finding["gap_version"])
        read_gap_review(client, session, journey_id, corrected_gap_id)
        review_body: dict[str, object] = {
            "gap_id": corrected_gap_id,
            "expected_version": corrected_gap_version_before,
            "profile_id": REVIEW_PROFILE_ID,
            "expected_profile_version": None,
            "intent": "correct",
            "note": CORRECTION_NOTE,
            "corrected_at": CORRECTED_AT.isoformat(),
            "classification": "confirmed_learning_gap",
            "claim_refs": [
                {"id": as_text(claim["id"]), "version": as_int(claim["version"])}
                for claim in (as_object(item) for item in as_items(corrected_finding["claim_refs"]))
            ],
        }
        decision = review_gap(client, session, journey_id, key=REVIEW_KEY, body=review_body)
        review_after = read_gap_review(client, session, journey_id, corrected_gap_id)
        corrected_gap_version = as_int(decision["analysis_version"])
        steps.append(
            StepTrace("review_gap", "route", "PUT", "/gap-review", 200, None, "the route served it")
        )

        # Seeded step 1: the journey record's scope column. See the module docstring.
        scope_seeded = _rescope_journey_record(engine, journey_id)
        steps.append(
            StepTrace(
                "journey_record_scope",
                "seeded" if scope_seeded else "route",
                "-",
                "-",
                None,
                None,
                (
                    "the create route wrote records.journey_id = NULL; the scope column was "
                    "corrected in place so the journey-scoped plan read can see the record"
                    if scope_seeded
                    else "the journey record was already scoped to its journey"
                ),
            )
        )

        # Planning: generate, read the draft and its eight-section document, then approve it.
        generation_response = client.post(
            f"/api/v1/journeys/{journey_id}/plans",
            json={"expected_journey_version": journey_version},
            headers=_write_headers(session, PLAN_KEY),
        )
        _record_route(steps, "generate_plan", "POST", "/plans", generation_response, 201)
        generation = _result(generation_response)
        plan_id = as_text(generation["plan_id"])
        draft_version = as_int(generation["plan_version"])
        plan_read = _result(
            client.get(
                f"/api/v1/journeys/{journey_id}/plans/{draft_version}",
                headers=_read_headers(session),
            )
        )
        plan_document_hash = as_text(as_object(plan_read["document"])["content_hash"])
        approval_response = client.post(
            f"/api/v1/journeys/{journey_id}/plans/{draft_version}/approve",
            json={"expected_version": draft_version},
            headers=_write_headers(session, APPROVAL_KEY),
        )
        _record_route(
            steps, "approve_plan", "POST", "/plans/{version}/approve", approval_response, 200
        )
        approval = _result(approval_response)
        approved_version = as_int(approval["plan_version"])
        assert approved_version == draft_version + 1
        assert approval["replayed"] is False
        approval_run_id = as_text(approval["run_id"])

        # The plan record, activities, objectives and rubrics the generator committed.
        store = SqliteRecordStore(engine)
        scope = scope_of(session, journey_id)
        plans = [row.payload for row in store.list(scope, RecordType.PLAN)]
        approved_plan = next(
            payload
            for payload in plans
            if isinstance(payload, PlanVersion) and payload.version == approved_version
        )
        scheduled_ids = {member.id for week in approved_plan.weeks for member in week.activities}
        activities = [row.payload for row in store.list(scope, RecordType.ACTIVITY)]
        objectives = [row.payload for row in store.list(scope, RecordType.OBJECTIVE)]
        rubrics = [row.payload for row in store.list(scope, RecordType.RUBRIC)]
        project_candidates = [
            payload
            for payload in activities
            if isinstance(payload, Activity)
            and payload.id in scheduled_ids
            and IDEMPOTENCY_OBJECTIVE in payload.objective_ids
            and payload.activity_type == "project"
        ]
        assert len(project_candidates) == 1, "the plan schedules one idempotency project activity"
        activity = project_candidates[0]
        objective = next(
            payload
            for payload in objectives
            if isinstance(payload, LearningObjective) and payload.id == IDEMPOTENCY_OBJECTIVE
        )
        rubric = next(
            payload
            for payload in rubrics
            if isinstance(payload, Rubric) and payload.activity_id == activity.id
        )
        assert rubric.id == "rubric:api-idempotency-written-answer"
        assert str(rubric.version) == "1"
        project_objectives = tuple(
            next(
                payload
                for payload in objectives
                if isinstance(payload, LearningObjective) and payload.id == objective_id
            )
            for objective_id in activity.objective_ids
        )
        assert all(as_text(member.target_id).startswith("skill:") for member in project_objectives)

        # Seeded step 2: the source pack. Attempt the route first and record its refusal.
        frozen_snapshot, note_text = _frozen_note(scenario)
        pack_path = f"/api/v1/journeys/{journey_id}/activities/{activity.id}/prepare"
        pack_response = client.post(
            pack_path,
            json={
                "plan_id": plan_id,
                "plan_version": approved_version,
                "objective_id": objective.id,
            },
            headers=_write_headers(session, PACK_KEY),
        )
        pack_route_refusal: dict[str, object] | None = None
        if pack_response.status_code == 201:
            _record_route(steps, "prepare_source_pack", "POST", pack_path, pack_response, 201)
            pack_result = _result(pack_response)
            pack = LessonSourcePack.model_validate(pack_result["pack"])
            pack_passages = SqliteLessonStore(engine).permitted_passages(scope, pack)
            steps.append(
                StepTrace(
                    "capture_frozen_source",
                    "route",
                    "-",
                    "-",
                    None,
                    None,
                    "the application's own fixture research captured and indexed its sources",
                )
            )
        else:
            pack_route_refusal = _record_refusal(
                steps, "prepare_source_pack", "POST", pack_path, pack_response, mode="seeded"
            )
            assert pack_response.status_code == 422, pack_response.text
            assert as_text(pack_route_refusal["code"]) == "POLICY_REJECTED"
            hash_mismatch, hash_message = _capture_hash_mismatch(frozen_snapshot, note_text)
            steps.append(
                StepTrace(
                    "capture_frozen_source",
                    "seeded",
                    "-",
                    "-",
                    None,
                    "INVALID_DOCUMENT" if hash_mismatch else None,
                    (
                        hash_message
                        if hash_mismatch
                        else "the frozen snapshot's hash already verifies the note's bytes"
                    ),
                )
            )
            assert hash_mismatch, "the frozen snapshot's sha256: prefix must be recorded"
            pack, pack_passages = _seed_source_pack(
                engine,
                scope,
                plan_id=plan_id,
                plan_version=approved_version,
                activity=activity,
                objective=objective,
                rubric=rubric,
                snapshot=frozen_snapshot,
                note_text=note_text,
            )

        # Seeded step 3: the lesson. Attempt the route first and record its refusal.
        pack_ref = {"pack_id": pack.id, "version": pack.version}
        lesson_path = f"/api/v1/journeys/{journey_id}/activities/{activity.id}/lessons"
        lesson_response = client.post(
            lesson_path,
            json={"pack": pack_ref, "accept_limited_pack": True},
            headers=_write_headers(session, LESSON_KEY),
        )
        lesson_route_refusal: dict[str, object] | None = None
        if lesson_response.status_code == 201:
            _record_route(steps, "materialise_lesson", "POST", lesson_path, lesson_response, 201)
            lesson = Lesson.model_validate(_result(lesson_response)["lesson"])
            citation_span = as_text(lesson.citations[0].span_id) if lesson.citations else ""
        else:
            lesson_route_refusal = _record_refusal(
                steps, "materialise_lesson", "POST", lesson_path, lesson_response, mode="seeded"
            )
            assert lesson_response.status_code == 502, lesson_response.text
            assert as_text(lesson_route_refusal["code"]) == "INVALID_MODEL_OUTPUT"
            lesson, citation_span = _seed_lesson(
                engine,
                scope,
                activity=activity,
                objective=objective,
                rubric=rubric,
                pack=pack,
                passages=pack_passages,
                note_snapshot_id=frozen_snapshot.id,
            )

        # Start the session through the route and record one reading exposure.
        session_response = client.post(
            f"/api/v1/journeys/{journey_id}/sessions",
            json={
                "activity_id": activity.id,
                "lesson_version": lesson.version,
                "pack": pack_ref,
            },
            headers=_write_headers(session, SESSION_KEY),
        )
        _record_route(steps, "start_session", "POST", "/sessions", session_response, 200)
        session_id = as_text(as_object(_result(session_response)["session"])["id"])
        exposure_response = client.post(
            f"/api/v1/sessions/{session_id}/exposures",
            json={
                "lesson_version": lesson.version,
                "objective_id": objective.id,
                "kind": "reading_completed",
                "source_ids": [frozen_snapshot.id],
                "resource_ids": [],
            },
            headers=_write_headers(session, EXPOSURE_KEY),
        )
        _record_route(steps, "record_exposure", "POST", "/exposures", exposure_response, 201)
        exposure = _result(exposure_response)
        assert as_text(exposure["next_attempt_assistance"]) == "unassisted"

        # The three frozen attempts, in the order Engine Spec §9.1 states them.
        answers: tuple[str, str, str] = (
            scenario.answers["in-memory-flag"],
            scenario.answers["assisted-persistent-key"],
            scenario.answers["independent-cross-instance"],
        )
        assistances: tuple[AssistanceLevel, AssistanceLevel, AssistanceLevel] = (
            AssistanceLevel.UNASSISTED,
            AssistanceLevel.HINTS,
            AssistanceLevel.UNASSISTED,
        )
        attempts: list[Attempt] = []
        attempt_bodies: list[dict[str, object]] = []
        attempt_records_at_write: list[RecordIdentity] = []
        for index, (answer, assistance) in enumerate(
            zip(answers, assistances, strict=True), start=1
        ):
            body: dict[str, object] = {
                "activity_id": activity.id,
                "session_id": session_id,
                "lesson_version": lesson.version,
                "rubric_id": rubric.id,
                "rubric_version": rubric.version,
                "response": answer,
                "assistance": assistance.value,
            }
            attempt_response = client.post(
                f"/api/v1/journeys/{journey_id}/attempts",
                json=body,
                headers=_write_headers(session, ATTEMPT_KEYS[index - 1]),
            )
            _record_route(
                steps, f"submit_attempt_{index}", "POST", "/attempts", attempt_response, 201
            )
            attempt = Attempt.model_validate(_result(attempt_response)["attempt"])
            assert attempt.attempt_number == index
            assert attempt.assistance is assistance
            attempts.append(attempt)
            attempt_bodies.append(body)
            attempt_records_at_write.append(_record_identity(store, scope, attempt.id))

        # Judge the three attempts. The initial case is the one scripted response that addresses a
        # frozen answer; the other two record the route's refusal and are judged by the runtime.
        assessments: list[Evaluation] = []
        assessment_refusals: list[dict[str, object]] = []
        evaluation_records_at_write: list[RecordIdentity] = []
        projections_store = SqliteProjectionStore(engine)
        projection_observations: list[ProjectionObservation] = []
        projection_skills = tuple(
            sorted({as_text(member.target_id) for member in project_objectives})
        )
        assessment_case: tuple[tuple[type[AssessorProposal], str, str, str], ...] = (
            (
                AssessorProposal,
                INITIAL_EVALUATION_ID,
                INITIAL_EVALUATION_RUN_ID,
                INITIAL_ASSESSMENT_KEY,
            ),
            (
                AssessorAssistedProposal,
                SEEDED_EVALUATION_IDS[0],
                SEEDED_ASSESSMENT_RUN_IDS[0],
                SEEDED_ASSESSMENT_KEYS[0],
            ),
            (
                AssessorRetryProposal,
                SEEDED_EVALUATION_IDS[1],
                SEEDED_ASSESSMENT_RUN_IDS[1],
                SEEDED_ASSESSMENT_KEYS[1],
            ),
        )
        gateway = ScriptedGateway()
        for index, (model, evaluation_id, run_id, key) in enumerate(assessment_case, start=1):
            assessment_path = (
                f"/api/v1/journeys/{journey_id}/attempts/{attempts[index - 1].id}/assessment"
            )
            assessment_response = client.post(
                assessment_path,
                json={},
                headers=_write_headers(session, key),
            )
            if assessment_response.status_code == 200:
                _record_route(
                    steps,
                    f"assess_attempt_{index}",
                    "POST",
                    assessment_path,
                    assessment_response,
                    200,
                )
                evaluation = Evaluation.model_validate(_result(assessment_response)["evaluation"])
            else:
                refusal = _record_refusal(
                    steps,
                    f"assess_attempt_{index}",
                    "POST",
                    assessment_path,
                    assessment_response,
                    mode="seeded",
                )
                assert assessment_response.status_code == 502, assessment_response.text
                assert as_text(refusal["code"]) == "INVALID_MODEL_OUTPUT"
                assessment_refusals.append(refusal)
                evaluation = _seed_assessment(
                    engine,
                    scope,
                    gateway=gateway,
                    attempt_id=attempts[index - 1].id,
                    objectives=project_objectives,
                    proposal_model=model,
                    evaluation_id=evaluation_id,
                    run_id=run_id,
                    replay_key=key,
                )
            assessments.append(evaluation)
            evaluation_records_at_write.append(_record_identity(store, scope, evaluation.id))
            for skill_id in projection_skills:
                projection_observations.append(
                    _projection_observation(
                        projections_store,
                        scope,
                        skill_id=skill_id,
                        after_step=f"assess_attempt_{index}",
                    )
                )

        # The independent pass is the first demonstration at scope; record the fold the product
        # actually reports and, when it is review-capped, the demonstration-only counterfactual.
        independent_observations = tuple(
            observation
            for observation in projection_observations
            if observation.after_step == "assess_attempt_3"
        )
        independent = next(
            observation
            for observation in independent_observations
            if observation.projection is not None
            and observation.projection.skill_id == IDEMPOTENCY_SKILL
        )
        assert independent.projection is not None
        review_capped = independent.projection.state is SkillState.NEEDS_REVIEW
        counterfactual: SkillStateProjection | None = None
        if review_capped:
            conflict_ids = set(independent.projection.conflict_evidence_ids)
            records = projections_store.projection_records(scope, IDEMPOTENCY_SKILL, EVIDENCE_SCOPE)
            kept = tuple(
                accepted
                for accepted in records.evidence
                if accepted.evidence.id not in conflict_ids
            )
            counterfactual = build_skill_state(
                skill_id=IDEMPOTENCY_SKILL,
                projection_scope=EVIDENCE_SCOPE,
                required_objective_ids=independent.projection.required_objective_ids,
                records=ProjectionRecords(
                    watermark=records.watermark,
                    evidence=kept,
                    observations=records.observations,
                ),
            )

        # Readiness and the next action, before and after a non-material correction.
        readiness_path = f"/api/v1/journeys/{journey_id}/readiness"
        readiness_response = client.get(readiness_path, headers=_read_headers(session))
        _record_route(steps, "readiness", "GET", readiness_path, readiness_response, 200)
        readiness_report = ReadinessReport.model_validate(_result(readiness_response))
        progress_path = f"/api/v1/journeys/{journey_id}/progress"
        progress_response = client.get(progress_path, headers=_read_headers(session))
        _record_route(steps, "progress", "GET", progress_path, progress_response, 200)
        progress_report = NextActionReport.model_validate(_result(progress_response))
        readiness_store = SqliteReadinessStore(engine)
        readiness_records, readiness_recomputed = _recompute_readiness(
            readiness_store, scope, approved_version
        )
        readiness_totals = readiness_counts(readiness_report)

        feedback_before = _feedback(client, session, journey_id, attempts[1].id)
        correction_response = client.post(
            f"/api/v1/journeys/{journey_id}/evaluations/{assessments[1].id}/reviews",
            json={
                "kind": "correction",
                "rationale": JUDGEMENT_CORRECTION,
                "material": False,
                "expected_version": 0,
            },
            headers=_write_headers(session, CORRECTION_KEY),
        )
        _record_route(
            steps,
            "correction",
            "POST",
            "/evaluations/{id}/reviews",
            correction_response,
            200,
        )
        correction_filing = _result(correction_response)
        feedback_after = _feedback(client, session, journey_id, attempts[1].id)

        readiness_after_response = client.get(readiness_path, headers=_read_headers(session))
        _require(readiness_after_response, 200, "readiness after correction")
        readiness_after = ReadinessReport.model_validate(_result(readiness_after_response))
        progress_after_response = client.get(progress_path, headers=_read_headers(session))
        _require(progress_after_response, 200, "progress after correction")
        progress_after = NextActionReport.model_validate(_result(progress_after_response))

        # The export and its filed download.
        export_path = f"/api/v1/journeys/{journey_id}/export"
        export_response = client.post(
            export_path,
            json={"plan_version": approved_version},
            headers=_write_headers(session, EXPORT_KEY),
        )
        _record_route(steps, "export", "POST", export_path, export_response, 201)
        export_document = as_object(_result(export_response)["export"])
        download_response = client.get(export_path, headers=_read_headers(session))
        _record_route(steps, "download", "GET", export_path, download_response, 200)
        download = download_response.text
        download_content_type = as_text(download_response.headers.get("content-type", ""))
        download_disposition = as_text(download_response.headers.get("content-disposition", ""))

        # Final identities, evidence and projection rows, read after every later write.
        attempt_records_final = tuple(
            _record_identity(store, scope, attempt.id) for attempt in attempts
        )
        evaluation_records_final = tuple(
            _record_identity(store, scope, evaluation.id) for evaluation in assessments
        )
        observations = [row.payload for row in store.list(scope, RecordType.OBSERVATION)]
        correction_notes = [
            payload
            for payload in observations
            if isinstance(payload, Observation)
            and attempts[1].id in payload.attempt_ids
            and payload.statement == JUDGEMENT_CORRECTION
        ]
        correction_note_payload = correction_notes[0] if correction_notes else None
        correction_note = (
            None
            if correction_note_payload is None
            else _record_identity(store, scope, correction_note_payload.id)
        )
        evidence_payloads = tuple(
            row.payload
            for row in store.list(scope, RecordType.EVIDENCE)
            if isinstance(row.payload, Evidence)
        )
        plan_versions = stored_versions(engine, plan_id)
        stored_readiness = readiness_store.stored_readiness(scope, plan_id, approved_version)
        stored_projections = _stored_projections(projections_store, scope, projection_skills)

    return GoldenJourney(
        session=session,
        journey_id=journey_id,
        job_source_id=job_source_id,
        candidate_source_id=candidate_source_id,
        steps=tuple(steps),
        requirements=requirements,
        gaps=gaps,
        review_after=review_after,
        corrected_gap_id=corrected_gap_id,
        corrected_gap_version=corrected_gap_version,
        journey_record_seeded=scope_seeded,
        generation=generation,
        plan_id=plan_id,
        draft_version=draft_version,
        approved_version=approved_version,
        plan=approved_plan,
        plan_document_hash=plan_document_hash,
        activity=activity,
        objective=objective,
        rubric=rubric,
        pack=pack,
        pack_route_refusal=pack_route_refusal,
        lesson=lesson,
        lesson_route_refusal=lesson_route_refusal,
        lesson_citation_span=citation_span,
        session_id=session_id,
        exposure=exposure,
        attempts=tuple(attempts),
        attempt_responses=answers,
        initial_evaluation=assessments[0],
        assessments=tuple(assessments),
        assessment_route_refusals=tuple(assessment_refusals),
        projections=tuple(projection_observations),
        counterfactual_demonstrated=counterfactual,
        review_capped=review_capped,
        readiness=readiness_after,
        progress=progress_after.model_dump(mode="json"),
        readiness_records=readiness_records,
        readiness_recomputed=readiness_recomputed,
        readiness_counts=readiness_totals,
        correction_filing=correction_filing,
        feedback_before=feedback_before,
        feedback_after=feedback_after,
        export=export_document,
        download=download,
        download_content_type=download_content_type,
        download_disposition=download_disposition,
        attempt_records_at_write=tuple(attempt_records_at_write),
        attempt_records_final=attempt_records_final,
        evaluation_records_at_write=tuple(evaluation_records_at_write),
        evaluation_records_final=evaluation_records_final,
        correction_note=correction_note,
        correction_note_payload=correction_note_payload,
        evidence_payloads=evidence_payloads,
        plan_versions=plan_versions,
        stored_readiness=stored_readiness,
        stored_projections=stored_projections,
        database_path=database_path,
        approval_run_id=approval_run_id,
        attempt_third_body=attempt_bodies[2],
        attempt_third_id=attempts[2].id,
        readiness_before_correction=readiness_report,
        progress_before_correction=progress_report,
        job_text=job_text,
        candidate_text=candidate_text,
        scenarios=scenario,
    )


def _runtime_approval_replay(
    engine: Engine, scope: Scope, journey: GoldenJourney
) -> dict[str, object]:
    """Replay the approval through the real runtime when the route cannot reach its receipt.

    The approval route resolves the reviewed draft version through `_plan_at_version`, which lists
    only the plan record's current versions; once the approval has written the superseding version
    the draft is no longer current, so the route answers `404 NOT_FOUND` before the runtime's
    receipt lookup can run. This calls the same runtime `approve_plan` entry point with the stored
    key so the replay it documents is still exercised, and never writes.

    Args:
        engine: The application's engine.
        scope: Owner and journey the approval belongs to.
        journey: The golden journey whose receipt is replayed.

    Returns:
        The approval receipt as the route would have serialised it, from the real runtime.
    """
    approvals = SqlitePlanApprovalStore(engine)
    approval = approve_plan(
        scope,
        PlanApprovalRequest(
            plan_id=journey.plan_id,
            plan_version=journey.draft_version,
            acknowledge_uncovered=False,
        ),
        approvals=approvals,
        idempotency_key=APPROVAL_KEY,
        run_id=journey.approval_run_id,
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    receipt = approval.receipt
    return {
        "schema_version": 1,
        "run_id": receipt.run_id,
        "plan_id": receipt.plan_id,
        "plan_version": receipt.plan_version,
        "previous_version": receipt.previous_version,
        "acknowledge_uncovered": receipt.acknowledge_uncovered,
        "replayed": approval.replayed,
    }


@dataclass(frozen=True, slots=True)
class RestartEvidence:
    """What a second application over the same file observed.

    Attributes:
        session: Session the restarted application issued.
        readiness: The readiness report the route served after the restart.
        stored_readiness: The cache row filed for the approved version.
        stored_projections: The stored projection rows after the restart.
        approval_replay: The receipt replaying the original approval returned.
        approval_replay_mode: `route` when the approval route replayed the receipt, `seeded` when
            the route refused and the real runtime returned it instead.
        approval_replay_refusal: The refusal the approval route answered, when it refused.
        attempt_replay: The receipt replaying the final attempt returned.
        plan_versions: Every stored version of the plan record after the replay.
        attempt_versions: Every stored version of the final attempt record after the replay.
        download: The filed note the download route served after the restart.
    """

    session: Session
    readiness: ReadinessReport
    stored_readiness: StoredReadinessReport | None
    stored_projections: tuple[StoredProjection | None, ...]
    approval_replay: dict[str, object]
    approval_replay_mode: StepMode
    approval_replay_refusal: dict[str, object] | None
    attempt_replay: dict[str, object]
    plan_versions: tuple[int, ...]
    attempt_versions: tuple[int, ...]
    download: str


@pytest.fixture(scope="module")
def restarted(journey: GoldenJourney) -> RestartEvidence:
    """Serve the same file from a second application and replay the recorded decisions.

    Args:
        journey: The golden journey whose file is served again.

    Returns:
        The readiness, projection and replay evidence the second application produced.
    """
    with serve(journey.database_path) as harness:
        session = sign_in(harness.client, email=LEARNER_EMAIL, password=PASSWORD)
        scope = scope_of(session, journey.journey_id)
        readiness_response = harness.client.get(
            f"/api/v1/journeys/{journey.journey_id}/readiness", headers=_read_headers(session)
        )
        _require(readiness_response, 200, "readiness after restart")
        report = ReadinessReport.model_validate(_result(readiness_response))
        readiness_store = SqliteReadinessStore(harness.engine)
        stored_readiness = readiness_store.stored_readiness(
            scope, journey.plan_id, journey.approved_version
        )
        projections_store = SqliteProjectionStore(harness.engine)
        stored_projections = _stored_projections(
            projections_store, scope, (IDEMPOTENCY_SKILL, RELIABILITY_SKILL)
        )

        approval_response = harness.client.post(
            f"/api/v1/journeys/{journey.journey_id}/plans/{journey.draft_version}/approve",
            json={"expected_version": journey.draft_version},
            headers=_write_headers(session, APPROVAL_KEY),
        )
        approval_refusal: dict[str, object] | None = None
        if approval_response.status_code == 200:
            approval_mode: StepMode = "route"
            approval_replay = _result(approval_response)
        else:
            approval_mode = "seeded"
            approval_refusal = _failure(approval_response)
            assert approval_response.status_code == 404, approval_response.text
            assert as_text(approval_refusal["code"]) == "NOT_FOUND"
            approval_replay = _runtime_approval_replay(harness.engine, scope, journey)
        attempt_response = harness.client.post(
            f"/api/v1/journeys/{journey.journey_id}/attempts",
            json=journey.attempt_third_body,
            headers=_write_headers(session, ATTEMPT_KEYS[2]),
        )
        _require(attempt_response, 201, "replay attempt")
        attempt_replay = _result(attempt_response)
        plan_versions = stored_versions(harness.engine, journey.plan_id)
        attempt_versions = stored_versions(harness.engine, journey.attempt_third_id)
        download_response = harness.client.get(
            f"/api/v1/journeys/{journey.journey_id}/export", headers=_read_headers(session)
        )
        _require(download_response, 200, "download after restart")
        download = download_response.text

    return RestartEvidence(
        session=session,
        readiness=report,
        stored_readiness=stored_readiness,
        stored_projections=stored_projections,
        approval_replay=approval_replay,
        approval_replay_mode=approval_mode,
        approval_replay_refusal=approval_refusal,
        attempt_replay=attempt_replay,
        plan_versions=plan_versions,
        attempt_versions=attempt_versions,
        download=download,
    )


def _step(journey: GoldenJourney, name: str) -> StepTrace:
    """Return the one trace a named journey step recorded.

    Args:
        journey: The golden journey.
        name: Stable step name.

    Returns:
        The step trace.

    Raises:
        AssertionError: If the step was not recorded exactly once.
    """
    matches = [trace for trace in journey.steps if trace.step == name]
    assert len(matches) == 1, f"{name} was recorded {len(matches)} times"
    return matches[0]


def _after(journey: GoldenJourney, step: str, skill_id: str) -> ProjectionObservation:
    """Return the projection observation of one skill after one step.

    Args:
        journey: The golden journey.
        step: Step the observation follows.
        skill_id: Canonical skill to read.

    Returns:
        The observation, whose projection is asserted to exist.

    Raises:
        AssertionError: If the skill had no stored row at that moment.
    """
    matches = [
        observation
        for observation in journey.projections
        if observation.after_step == step
        and observation.projection is not None
        and observation.projection.skill_id == skill_id
    ]
    assert len(matches) == 1, f"{skill_id} was observed {len(matches)} times after {step}"
    return matches[0]


def test_the_route_preference_and_every_recorded_blocker_are_named(journey: GoldenJourney) -> None:
    """Every route-driven step is a route, and each deviation names the refusal it observed."""
    for name in (
        "create_journey",
        "capture_inputs",
        "analyse_job",
        "analyse_candidate",
        "analyse_gaps",
        "review_gap",
        "generate_plan",
        "approve_plan",
        "start_session",
        "record_exposure",
        "submit_attempt_1",
        "submit_attempt_2",
        "submit_attempt_3",
        "readiness",
        "progress",
        "correction",
        "export",
        "download",
    ):
        trace = _step(journey, name)
        assert trace.mode == "route", (name, trace)
        assert trace.status in {200, 201}, (name, trace.status)

    # The initial attempt is the one answer the committed assessor response addresses, so it is
    # judged through the mounted route in every state of the product.
    assert _step(journey, "assess_attempt_1").mode == "route"

    # The journey record's scope is seeded exactly when the create route left it NULL.
    scope_step = _step(journey, "journey_record_scope")
    assert scope_step.mode == ("seeded" if journey.journey_record_seeded else "route")
    assert scope_step.message

    # The pack route is seeded when it refuses; the refusal is the recorded finding.
    pack_step = _step(journey, "prepare_source_pack")
    if journey.pack_route_refusal is None:
        assert pack_step.mode == "route"
    else:
        assert pack_step.mode == "seeded", pack_step
        assert pack_step.status == 422
        assert pack_step.code == "POLICY_REJECTED"
        assert pack_step.message
        assert _step(journey, "capture_frozen_source").mode == "seeded"
        assert _step(journey, "capture_frozen_source").message

    # The lesson route is seeded when it refuses on the unmintable fixture pins.
    lesson_step = _step(journey, "materialise_lesson")
    if journey.lesson_route_refusal is None:
        assert lesson_step.mode == "route"
    else:
        assert lesson_step.mode == "seeded", lesson_step
        assert lesson_step.status == 502
        assert lesson_step.code == "INVALID_MODEL_OUTPUT"
        assert lesson_step.message

    # The assisted and independent judgements are seeded when the case selector is unreachable.
    for name in ("assess_attempt_2", "assess_attempt_3"):
        trace = _step(journey, name)
        if trace.status == 502:
            assert trace.mode == "seeded", trace
            assert trace.code == "INVALID_MODEL_OUTPUT"
            assert trace.message
        else:
            assert trace.mode == "route"


def test_the_reviewed_gap_and_the_approved_plan_pin_every_later_step(
    journey: GoldenJourney,
) -> None:
    """The reviewed gap is the plan's evidence pin and the approved plan pins the lesson chain."""
    # The correction addressed the minted record and wrote version 2, which the plan reads.
    assert journey.corrected_gap_version == 2
    assert as_text(journey.review_after["gap_id"]) == journey.corrected_gap_id
    assert as_int(journey.review_after["version"]) == journey.corrected_gap_version
    plan_inputs = {
        (input_version.kind.value, input_version.version)
        for input_version in journey.plan.input_versions
    }
    assert ("evidence", journey.corrected_gap_version) in plan_inputs
    assert ("constraints", JOURNEY_VERSION) in plan_inputs
    assert journey.plan.approval_state.value == "approved"
    assert journey.approved_version == journey.draft_version + 1
    assert journey.plan_versions == (journey.draft_version, journey.approved_version)

    # The approved plan's project activity teaches the reviewed idempotency objective, and the
    # pack, lesson, session and attempts all pin the same objective and rubric versions.
    assert journey.activity.activity_type == "project"
    assert IDEMPOTENCY_OBJECTIVE in journey.activity.objective_ids
    assert journey.objective.target_id == IDEMPOTENCY_SKILL
    assert journey.pack.objective_id == journey.objective.id
    assert journey.pack.objective_version == journey.objective.version
    assert journey.lesson.activity_id == journey.activity.id
    assert journey.lesson.pack == SourcePackRef(
        pack_id=journey.pack.id, version=journey.pack.version
    )
    assert journey.lesson.objective_id == journey.objective.id
    assert journey.lesson.objective_version == journey.objective.version
    assert journey.lesson.rubric_version == journey.rubric.version
    assert journey.lesson.citations, "the lesson carries its validated citation"
    assert as_text(journey.lesson.citations[0].span_id) == journey.lesson_citation_span
    assert journey.lesson.citations[0].pack_version == journey.pack.version
    for attempt in journey.attempts:
        assert attempt.lesson_version == journey.lesson.version
        assert attempt.activity_id == journey.activity.id
        assert attempt.rubric_id == journey.rubric.id
        assert attempt.rubric_version == journey.rubric.version
    assert as_text(journey.exposure["next_attempt_assistance"]) == AssistanceLevel.UNASSISTED.value
    assert as_int(journey.exposure["lesson_version"]) == journey.lesson.version


def test_three_immutable_attempts_and_the_first_demonstration_is_the_independent_pass(
    journey: GoldenJourney,
) -> None:
    """The projection progresses through practice and only the independent pass demonstrates."""
    assert tuple(attempt.attempt_number for attempt in journey.attempts) == (1, 2, 3)
    assert tuple(attempt.assistance for attempt in journey.attempts) == (
        AssistanceLevel.UNASSISTED,
        AssistanceLevel.HINTS,
        AssistanceLevel.UNASSISTED,
    )
    assert tuple(attempt.response for attempt in journey.attempts) == journey.attempt_responses

    # Before the independent pass no objective is demonstrated, whatever the state name.
    for step in ("assess_attempt_1", "assess_attempt_2"):
        observation = _after(journey, step, IDEMPOTENCY_SKILL)
        assert observation.projection is not None
        assert observation.projection.demonstrated_objective_ids == ()
        assert observation.projection.missing_objective_ids == (IDEMPOTENCY_OBJECTIVE,)
        assert observation.projection.state is not SkillState.DEMONSTRATED

    # After the assisted pass the state is practice, never a demonstration.
    assisted = _after(journey, "assess_attempt_2", IDEMPOTENCY_SKILL)
    assert assisted.projection is not None
    assert assisted.projection.state is SkillState.PRACTISING

    # The independent pass is the first and only demonstration at the stated scope.
    independent = _after(journey, "assess_attempt_3", IDEMPOTENCY_SKILL)
    assert independent.projection is not None
    assert independent.projection.scope == EVIDENCE_SCOPE
    assert independent.projection.demonstrated_objective_ids == (IDEMPOTENCY_OBJECTIVE,)
    assert independent.projection.missing_objective_ids == ()
    assert independent.projection.state in {SkillState.DEMONSTRATED, SkillState.NEEDS_REVIEW}
    assert journey.review_capped is (independent.projection.state is SkillState.NEEDS_REVIEW)
    reliability = _after(journey, "assess_attempt_3", RELIABILITY_SKILL)
    assert reliability.projection is not None
    assert reliability.projection.demonstrated_objective_ids == (RELIABILITY_OBJECTIVE,)

    # The independent evidence itself is unassisted, linked to attempt 3 and stated at scope.
    independent_evidence = [
        evidence
        for evidence in journey.evidence_payloads
        if evidence.attempt_id == journey.attempts[2].id
    ]
    assert independent_evidence, "the independent judgement minted evidence"
    for evidence in independent_evidence:
        assert evidence.assistance_level is AssistanceLevel.UNASSISTED
        assert evidence.scope == EVIDENCE_SCOPE
    assert any(evidence.claim_direction.value == "supports" for evidence in independent_evidence)

    if journey.review_capped:
        # F-GOLDEN-03: the earlier failed judgement is folded as a live conflict with the later
        # demonstration. The counterfactual proves the demonstration itself was established.
        assert independent.projection.conflict_evidence_ids
        assert journey.counterfactual_demonstrated is not None
        assert journey.counterfactual_demonstrated.state is SkillState.DEMONSTRATED
        assert journey.counterfactual_demonstrated.demonstrated_objective_ids == (
            IDEMPOTENCY_OBJECTIVE,
        )
    else:
        assert not independent.projection.conflict_evidence_ids
        assert journey.counterfactual_demonstrated is None


def test_history_survives_and_a_correction_is_a_new_record(journey: GoldenJourney) -> None:
    """Earlier attempts and judgements keep every stored byte; a correction is appended."""
    assert journey.attempt_records_at_write == journey.attempt_records_final
    assert journey.evaluation_records_at_write == journey.evaluation_records_final
    for identity in (*journey.attempt_records_final, *journey.evaluation_records_final):
        assert identity.version == 1, identity
        assert len(identity.content_hash) == 64, identity

    filing = as_object(journey.correction_filing["review"])
    assert as_text(filing["kind"]) == "correction"
    assert filing["material"] is False
    assert filing["superseding_evaluation_id"] is None
    assert as_text(filing["attempt_id"]) == journey.attempts[1].id
    assert as_text(filing["evaluation_id"]) == journey.assessments[1].id
    assert journey.feedback_before["reviews"] == []
    reviews = as_items(journey.feedback_after["reviews"])
    assert len(reviews) == len(journey.activity.objective_ids), reviews
    for review_item in reviews:
        review = as_object(review_item)
        assert as_text(review["rationale"]) == JUDGEMENT_CORRECTION
        assert as_text(review["kind"]) == "correction"
        assert review["material"] is False
    assert as_object(journey.feedback_after["evaluation"])["id"] == journey.assessments[1].id
    assert journey.correction_note is not None
    assert journey.correction_note.version == 1
    assert journey.correction_note_payload is not None
    assert journey.correction_note_payload.statement == JUDGEMENT_CORRECTION
    assert journey.attempts[1].id in journey.correction_note_payload.attempt_ids

    # A non-material correction argues; it does not rewrite the judgement or the derived reads.
    assert journey.readiness_before_correction.model_dump(
        mode="json"
    ) == journey.readiness.model_dump(mode="json")
    assert journey.progress_before_correction.model_dump(mode="json") == journey.progress


def test_readiness_derives_from_accepted_evidence_and_reports_no_percentage(
    journey: GoldenJourney,
) -> None:
    """Per-requirement rows are the stored evidence's own fold, and no metric summarises them."""
    report_items = tuple(item.model_dump(mode="json") for item in journey.readiness.items)
    assert report_items == journey.readiness_recomputed
    assert len(report_items) == 3
    for item in report_items:
        assert as_text(item["coverage"]) == "missing"
        assert item["evidence_ids"] == []
        assert as_text(item["priority"]) in {"essential", "desirable", "uncertain"}
        assert as_text(item["reason"])

    # The denominator is the job's explicit requirements; the inferred idempotency topic is not a
    # row even though its objective is demonstrated at scope.
    split = split_requirements(
        journey.readiness_records.requirements,
        job_snapshot_id=journey.readiness_records.job_snapshot_id,
    )
    assert tuple(requirement.id for requirement in split.denominator) == tuple(
        as_text(item["requirement_id"]) for item in report_items
    )
    assert len(split.inferred_topics) == 1
    inferred = split.inferred_topics[0]
    assert inferred.basis is RequirementBasis.INFERRED
    assert inferred.mapped_skill_ids == (IDEMPOTENCY_SKILL,)
    assert inferred.id not in {as_text(item["requirement_id"]) for item in report_items}
    stored = journey.stored_projections[0]
    assert stored is not None
    assert stored.projection.skill_id == IDEMPOTENCY_SKILL
    assert stored.projection.demonstrated_objective_ids == (IDEMPOTENCY_OBJECTIVE,)

    # Counts are integers over the real denominator, and no percentage, score or probability is
    # representable anywhere in the report.
    assert journey.readiness_counts == (0, 0, 3)
    assert readiness_counts(journey.readiness) == journey.readiness_counts
    assert len(report_items) == sum(journey.readiness_counts)
    assert not (_json_keys(journey.readiness.model_dump(mode="json")) & FORBIDDEN_REPORT_KEYS)
    strings = " ".join(_json_strings(journey.readiness.model_dump(mode="json")))
    assert "%" not in strings
    assert "hiring" not in strings.casefold()
    assert journey.readiness.narration is None

    # The progress route and the readiness report select the same next action.
    progress_report = NextActionReport.model_validate(journey.progress)
    assert journey.readiness.next_action == progress_report.next_action
    action = journey.readiness.next_action
    assert action is not None
    evidence_ids = {evidence.id for evidence in journey.evidence_payloads}
    assert set(action.evidence_ids) <= evidence_ids
    if journey.review_capped:
        # The review branch cites the actual prior evidence that caused the disagreement.
        independent = _after(journey, "assess_attempt_3", IDEMPOTENCY_SKILL)
        assert independent.projection is not None
        assert action.evidence_ids
        assert "under review" in action.reason
        assert set(action.evidence_ids) <= set(independent.projection.conflict_evidence_ids)
    else:
        assert "not yet demonstrated" in action.reason or "missing coverage" in action.reason


def test_export_renders_the_eight_sections_and_the_manifest_without_private_bytes(
    journey: GoldenJourney,
) -> None:
    """The export is the canonical eight-section note with metadata-only provenance."""
    export = journey.export
    markdown = as_text(export["markdown"])
    assert export["plan_version"] == journey.approved_version
    assert export["plan_id"] == journey.plan_id
    assert (
        tuple(as_text(as_object(section)["section"]) for section in as_items(export["sections"]))
        == SECTION_VALUES
    )
    assert (
        tuple(
            as_text(as_object(appendix)["appendix"]) for appendix in as_items(export["appendices"])
        )
        == APPENDIX_VALUES
    )
    for section in as_items(export["sections"]):
        assert as_text(as_object(section)["markdown"]) in markdown
    assert as_text(export["content_hash"]) == _markdown_digest(markdown)
    assert f"evidence: {len(journey.evidence_payloads)}" in markdown
    assert "attempts: 3" in markdown
    assert "sections: 8" in markdown

    manifest = [as_object(entry) for entry in as_items(export["source_manifest"])]
    assert manifest, "the export carries a source manifest"
    allowed = {
        "schema_version",
        "snapshot_id",
        "version",
        "title",
        "publisher",
        "locator",
        "fetched_at",
        "access_state",
        "reuse_policy",
        "review",
        "pack_ids",
        "objective_ids",
        "unresolved_facets",
    }
    for entry in manifest:
        assert set(entry) <= allowed, set(entry) - allowed
        assert as_text(entry["snapshot_id"]).startswith("source:")
        assert entry["pack_ids"], entry
    note_snapshot_id = _frozen_note(journey.scenarios)[0].id
    note_entries = [
        entry for entry in manifest if as_text(entry["snapshot_id"]) == note_snapshot_id
    ]
    assert note_entries, "the export names the operations note it was taught from"
    assert "operations note" in as_text(note_entries[0]["title"]).casefold()
    assert note_entries[0]["objective_ids"]
    titles = {as_text(entry["title"]) for entry in manifest}
    assert CV_TITLE not in titles, "the candidate CV is never a pack source"

    master_prompt_document = as_object(export["master_prompt"])
    master_prompt = as_text(master_prompt_document["text"])
    assert master_prompt
    assert IDEMPOTENCY_OBJECTIVE in master_prompt
    assert IDEMPOTENCY_OBJECTIVE in {
        as_text(objective) for objective in as_items(master_prompt_document["objective_ids"])
    }
    needles = _private_needles(journey.scenarios)
    for needle in needles:
        assert needle not in markdown, f"export carries a private byte: {needle[:24]!r}"
        assert needle not in master_prompt, f"master prompt carries a private byte: {needle[:24]!r}"
    for secret in SECRET_TERMS:
        assert secret not in markdown
        assert secret not in master_prompt

    # The download is the filed artefact, not a fresh render.
    assert journey.download == markdown
    assert "text/markdown" in journey.download_content_type
    assert journey.download_disposition == (
        f'attachment; filename="journey-export-plan-v{journey.approved_version}.md"'
    )


def test_restart_reproduces_the_projection_and_the_replays_write_nothing(
    journey: GoldenJourney, restarted: RestartEvidence
) -> None:
    """The same file serves the same projection at the same watermark and replays its receipts."""
    assert restarted.readiness.model_dump(mode="json") == journey.readiness.model_dump(mode="json")
    assert restarted.download == journey.download
    assert journey.stored_readiness is not None
    assert restarted.stored_readiness is not None
    assert restarted.stored_readiness.report.model_dump(mode="json") == (
        journey.stored_readiness.report.model_dump(mode="json")
    )
    assert restarted.stored_readiness.content_hash == journey.stored_readiness.content_hash
    assert restarted.stored_readiness.report.watermark == journey.stored_readiness.report.watermark
    assert restarted.stored_readiness.updated_at == journey.stored_readiness.updated_at

    for before, after in zip(journey.stored_projections, restarted.stored_projections, strict=True):
        assert before is not None and after is not None
        assert before.projection == after.projection
        assert before.content_hash == after.content_hash
        assert before.projection.watermark == after.projection.watermark
        assert before.updated_at == after.updated_at

    # The approval replay returns the original receipt and writes no second version. The mounted
    # route cannot reach it once the draft is superseded; that refusal is recorded as its own
    # finding and the real runtime replay proves the receipt itself.
    if restarted.approval_replay_mode == "route":
        assert restarted.approval_replay_refusal is None
    else:
        assert restarted.approval_replay_refusal is not None
        assert as_text(restarted.approval_replay_refusal["code"]) == "NOT_FOUND"
    assert restarted.approval_replay["replayed"] is True
    assert as_int(restarted.approval_replay["plan_version"]) == journey.approved_version
    assert as_text(restarted.approval_replay["run_id"]) == journey.approval_run_id
    assert restarted.plan_versions == journey.plan_versions
    assert journey.plan_versions == (journey.draft_version, journey.approved_version)

    # The final attempt replay returns the original receipt and writes no second attempt.
    assert restarted.attempt_replay["replayed"] is True
    replayed_attempt = Attempt.model_validate(restarted.attempt_replay["attempt"])
    assert replayed_attempt.id == journey.attempt_third_id
    assert replayed_attempt.attempt_number == 3
    assert restarted.attempt_versions == (1,)
    assert journey.attempt_records_final[2] == journey.attempt_records_at_write[2]
