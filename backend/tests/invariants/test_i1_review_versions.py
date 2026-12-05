"""Invariants of versioned learner review over one gap analysis (I1-05, card I1.24).

`review_analysis` applies one learner intent — `confirm`, `correct` or `remove` — to a stored
version-2 gap analysis, and these tests are the gate for the properties the card states.

**Three intents, two records, one transaction.** Every intent writes a new immutable version of the
`gap:` record and a new immutable `CandidateProfileVersion` that carries the correction, under one
idempotency key and one operation run. The reviewed analysis, the reviewed profile, their
supersession pointers, the receipt and the run row share one `BEGIN IMMEDIATE`, so a failure rolls
the whole review back: a stale profile version cannot leave a new analysis version behind.

**Originals stay readable.** The reviewed version is a *new* version; the one the learner reviewed
keeps its content, its basis, its references and its own version number, and is still readable after
the process restarts. A correction states the learner's classification and the `self_reported` basis
over the claims they cited, and never becomes documented experience: a correction citing a
source-backed claim is refused rather than relabelled.

**Expected versions and replay.** A stale expected version is the store's existing `STALE_VERSION`
with both versions, and nothing is written. A racing review commits exactly one version. Replaying
the same idempotency key returns the stored receipt instead of a second version, and a different
request under the same key stays `IDEMPOTENCY_CONFLICT`.

**Carry-forward, refs and untouched history.** Re-running the policy after a review keeps the
learner's decisions — a confirmed mapping stays confirmed, a removed one is excluded from the
applicable set, a corrected one keeps its self-report — while the committed history stays intact.
The result names the analysis and profile versions it changed, which is what a plan approval check
compares (T10); an existing plan and evidence record are neither read nor rewritten.

Every fixture is synthetic: invented identifiers, invented text, no scenario annotation, no
provider call and no credential. The suite's autouse network guard stays in force, so a test that
tried to reach the network would fail rather than silently pass.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.commit import (
    IdempotencyConflictFailure,
    SqliteCommitter,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.evidence import (
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
)
from roleward.engine.contracts.gap_analysis import (
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
)
from roleward.engine.contracts.ids import PersistedId
from roleward.engine.contracts.journey import JourneyMode
from roleward.engine.contracts.knowledge import ContractValidationError, KnowledgeStatus
from roleward.engine.contracts.planning import (
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
)
from roleward.engine.contracts.profile import CandidateProfileVersion, CorrectionKind
from roleward.engine.contracts.requirements import (
    GapClassification,
    GapRecord,
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
)
from roleward.engine.ports.knowledge_catalog import AliasClaimKind, normalise_alias_key
from roleward.engine.ports.store import (
    ChangedInputRef,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
)
from roleward.engine.runtime.analysis_review import (
    POLICY_VERSION,
    AnalysisReviewResult,
    CarriedDecisionKind,
    ReviewRequest,
    carry_forward_reviews,
    review_analysis,
)
from roleward.engine.runtime.candidate_analysis import ClaimFinding, Uncertainty
from roleward.engine.runtime.entity_resolver import (
    EntityResolution,
    ResolutionCandidate,
    ResolutionOutcome,
)
from roleward.engine.runtime.gap_analysis import (
    CandidateInputs,
    GapAttempt,
    PinnedClaim,
    RequirementFinding,
    analyse_gaps,
)
from roleward.engine.runtime.gap_proposal import GapAnalystProposal, ProposedGapFinding
from roleward.engine.runtime.input_text import VerifiedSpan
from roleward.engine.runtime.knowledge_seed import load_committed_seed

#: Two demo principals; neither may read or replay the other's review.
OWNER_A: Final[str] = "owner-a"
OWNER_B: Final[str] = "owner-b"

#: Application-issued identifiers the fixtures pin; every one is a lowercase UUIDv7.
JOURNEY_ID: Final[str] = "journey:0190f3a0-6000-7000-8000-000000000001"
GAP_ID: Final[str] = "gap:0190f3a0-6000-7000-8000-000000000002"
OTHER_GAP_ID: Final[str] = "gap:0190f3a0-6000-7000-8000-000000000003"
REMOVED_GAP_ID: Final[str] = "gap:0190f3a0-6000-7000-8000-000000000004"
PROFILE_ID: Final[str] = "profile:0190f3a0-6000-7000-8000-000000000005"
PLAN_ID: Final[str] = "plan:0190f3a0-6000-7000-8000-000000000006"
EVIDENCE_ID: Final[str] = "evidence:0190f3a0-6000-7000-8000-000000000007"
JOB_SOURCE_ID: Final[str] = "source:0190f3a0-6000-7000-8000-000000000008"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-6000-7000-8000-000000000009"
DOCUMENTED_CLAIM_ID: Final[str] = "claim:0190f3a0-6000-7000-8000-00000000000a"
SELF_REPORTED_CLAIM_ID: Final[str] = "claim:0190f3a0-6000-7000-8000-00000000000b"
UNSEEN_CLAIM_ID: Final[str] = "claim:0190f3a0-6000-7000-8000-00000000000c"
IDEMPOTENCY_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-6000-7000-8000-00000000000d"
CSHARP_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-6000-7000-8000-00000000000e"
UNREVIEWED_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-6000-7000-8000-00000000000f"
RUN_CONFIRM: Final[str] = "run:0190f3a0-6000-7000-8000-000000000010"
RUN_REPLAY: Final[str] = "run:0190f3a0-6000-7000-8000-000000000011"
RUN_CORRECT: Final[str] = "run:0190f3a0-6000-7000-8000-000000000012"
RUN_REMOVE: Final[str] = "run:0190f3a0-6000-7000-8000-000000000013"
RUN_STALE: Final[str] = "run:0190f3a0-6000-7000-8000-000000000014"
RUN_FOREIGN: Final[str] = "run:0190f3a0-6000-7000-8000-000000000015"
RUN_RACE_FIRST: Final[str] = "run:0190f3a0-6000-7000-8000-000000000016"
RUN_RACE_SECOND: Final[str] = "run:0190f3a0-6000-7000-8000-000000000017"
RUN_ROLLBACK: Final[str] = "run:0190f3a0-6000-7000-8000-000000000018"

#: A second confirm attempt on the same mapping, so a re-decision has its own operation run.
RUN_RECONFIRM: Final[str] = "run:0190f3a0-6000-7000-8000-000000000019"

#: Canonical skills the fixtures map and claim.
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"
CSHARP_SKILL: Final[str] = "skill:csharp"
RUNBOOK_SKILL: Final[str] = "skill:operational-runbooks"

#: Versions the fixtures pin.
REQUIREMENT_VERSION: Final[int] = 3
DOCUMENTED_CLAIM_VERSION: Final[int] = 1
SOURCE_VERSION: Final[int] = 2

#: Fixed times: no test reads the wall clock, so a rerun cannot change a hash.
OBSERVED_AT: Final[datetime] = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)
STARTED_AT: Final[datetime] = datetime(2026, 3, 2, 10, 0, tzinfo=UTC)
FINISHED_AT: Final[datetime] = datetime(2026, 3, 2, 10, 0, 1, tzinfo=UTC)
CORRECTED_AT: Final[datetime] = datetime(2026, 3, 2, 9, 59, tzinfo=UTC)

#: Replay key the confirm tests use; a review is idempotent per key.
CONFIRM_KEY: Final[str] = "review-fixture:confirm:1"

#: The learner's own words for the correction and the removal, invented for this fixture.
CORRECTION_NOTE: Final[str] = (
    "I have delivered two internal HTTP services with idempotent retry handling, so this mapping "
    "is right but the CV does not mention it."
)
REMOVAL_NOTE: Final[str] = (
    "This posting does not ask for C# at all, so the mapping should not be counted against me."
)

#: Synthetic texts the fixtures quote; no real CV, advert or candidate data is used.
JOB_TEXT: Final[str] = (
    "Design reliable HTTP APIs. Keep operational runbooks current. C# experience is desirable."
)
CANDIDATE_TEXT: Final[str] = "Wrote the retry handling for an internal service in C#."

#: Passages quoted from the synthetic texts, each an exact slice of its document.
IDEMPOTENCY_QUOTE: Final[str] = "Design reliable HTTP APIs"
RUNBOOK_QUOTE: Final[str] = "Keep operational runbooks current"
RETRY_QUOTE: Final[str] = "Wrote the retry handling for an internal service"

#: A second correction time, so two corrections in one profile version stay distinguishable.
SECOND_CORRECTED_AT: Final[datetime] = datetime(2026, 3, 3, 9, 59, tzinfo=UTC)

#: How long one racing thread may take before the test fails instead of hanging for ever.
THREAD_TIMEOUT_SECONDS: Final[float] = 60.0


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def store(engine: Engine) -> SqliteRecordStore:
    """Build the record store on this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        A store with no state of its own.
    """
    return SqliteRecordStore(engine)


@pytest.fixture()
def committer(engine: Engine) -> SqliteCommitter:
    """Build the commit path on this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        A committer with no state of its own.
    """
    return SqliteCommitter(engine)


@pytest.fixture()
def owner_scope(engine: Engine) -> Scope:
    """Seed one owner and journey and return the journey-bound scope they authorise.

    Args:
        engine: This test's engine.

    Returns:
        The journey-bound scope every fixture write uses.
    """
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_ID)
    return Scope(owner_id=OWNER_A, journey_id=JOURNEY_ID)


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=OBSERVED_AT.isoformat())
        )


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one journey row for an owner that already exists.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode=JourneyMode.INTERVIEW_SPRINT.value,
                status="active",
                title="Review fixture journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360],
                updated_at=OBSERVED_AT.isoformat(),
                version=1,
            )
        )


def _source(identifier: str, *, kind: str, title: str) -> SourceSnapshot:
    """Build one synthetic captured-source snapshot.

    Args:
        identifier: `source:<uuid7>` snapshot identifier.
        kind: Snapshot kind, for example `job_text`.
        title: Human-readable title.

    Returns:
        A validated snapshot with synthetic metadata and no real content.
    """
    return SourceSnapshot(
        id=identifier,
        version=SOURCE_VERSION,
        kind=kind,
        title=title,
        locator="private://synthetic-review-fixture",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="indexed",
        content_hash="0" * 64,
        fetched_at=OBSERVED_AT,
        applicability="synthetic review fixture",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _span(text: str, needle: str, snapshot_id: str) -> SourceSpan:
    """Build one exact excerpt of a synthetic document.

    Args:
        text: Document the passage must occur in.
        needle: Passage to quote; it must occur verbatim.
        snapshot_id: Snapshot identifier the passage addresses.

    Returns:
        The validated half-open span the requirement cites.
    """
    start = text.index(needle)
    return SourceSpan(
        snapshot_id=snapshot_id,
        start=start,
        end=start + len(needle),
        excerpt=needle,
        index_state="indexed",
    )


def _documented_claim() -> CompetencyClaim:
    """Build the source-backed claim the stored analysis rests on.

    Returns:
        A documented claim about the idempotency skill, backed by the CV snapshot.
    """
    return CompetencyClaim(
        id=DOCUMENTED_CLAIM_ID,
        skill_id=IDEMPOTENCY_SKILL,
        scope="Internal services handling retried writes",
        asserted_level="Working depth",
        basis=ClaimBasis.SOURCE_BACKED,
        source_ids=(CV_SOURCE_ID,),
        asserted_at=OBSERVED_AT,
    )


def _self_reported_claim() -> CompetencyClaim:
    """Build the self-reported claim a correction cites.

    Returns:
        A claim the learner stated themselves, with no source record.
    """
    return CompetencyClaim(
        id=SELF_REPORTED_CLAIM_ID,
        skill_id=IDEMPOTENCY_SKILL,
        scope="Two internal HTTP services",
        asserted_level="Working depth",
        basis=ClaimBasis.SELF_REPORTED,
        asserted_at=CORRECTED_AT,
    )


def _documented_analysis(
    *,
    identifier: str = GAP_ID,
    skill_id: str = IDEMPOTENCY_SKILL,
    status: KnowledgeStatus = KnowledgeStatus.PROPOSED,
) -> GapAnalysis:
    """Build one stored version-2 gap analysis resting on documented experience.

    Args:
        identifier: `gap:<uuid7>` identifier of the analysis.
        skill_id: Canonical skill the requirement maps to.
        status: Review lifecycle the stored proposal carries.

    Returns:
        A validated documented analysis over the CV snapshot and the documented claim.
    """
    return GapAnalysis(
        id=identifier,
        requirement=RequirementVersionRef(
            id=IDEMPOTENCY_REQUIREMENT_ID, version=REQUIREMENT_VERSION
        ),
        skill_id=skill_id,
        classification=GapClassification.SUPPORTED,
        basis=GapBasis.DOCUMENTED,
        rationale=(
            f"Claims {DOCUMENTED_CLAIM_ID} state {skill_id} and the stored source snapshot "
            f"{CV_SOURCE_ID} documents them."
        ),
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=IDEMPOTENCY_REQUIREMENT_ID,
            to_id=skill_id,
        ),
        claim_refs=(ClaimVersionRef(id=DOCUMENTED_CLAIM_ID, version=DOCUMENTED_CLAIM_VERSION),),
        source_refs=(SourceVersionRef(id=CV_SOURCE_ID, version=SOURCE_VERSION),),
        review_status=status,
    )


def _unknown_analysis() -> GapAnalysis:
    """Build one stored version-2 gap analysis that rests on nothing.

    Returns:
        A validated `unknown` analysis of the C# requirement, which is what the policy proposes
        when no claim mentions the skill (T04).
    """
    return GapAnalysis(
        id=REMOVED_GAP_ID,
        requirement=RequirementVersionRef(id=CSHARP_REQUIREMENT_ID, version=REQUIREMENT_VERSION),
        skill_id=CSHARP_SKILL,
        classification=GapClassification.UNKNOWN,
        basis=GapBasis.UNKNOWN,
        rationale=(
            f"No validated claim, transfer hypothesis or accepted evidence mentions {CSHARP_SKILL}."
        ),
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=CSHARP_REQUIREMENT_ID,
            to_id=CSHARP_SKILL,
        ),
        review_status=KnowledgeStatus.PROPOSED,
    )


def _profile(*, version: int = 1) -> CandidateProfileVersion:
    """Build one reviewed candidate profile version with no claims and no corrections.

    Args:
        version: Record version the payload records, kept equal to the committed version.

    Returns:
        A reviewed baseline the contract permits to be empty.
    """
    return CandidateProfileVersion(
        id=PROFILE_ID,
        version=version,
        source_ids=(CV_SOURCE_ID,),
        claimed_skill_ids=(IDEMPOTENCY_SKILL,),
        reviewed_at=OBSERVED_AT,
    )


def _seed_review_subjects(
    store: SqliteRecordStore, scope: Scope, *, analysis: GapAnalysis | None = None
) -> None:
    """Store the analysis, the profile and the claims one review reads.

    Args:
        store: Store the fixtures are written through.
        scope: Owner and journey the fixtures are scoped to.
        analysis: Analysis to store, defaulting to the documented proposal.
    """
    stored_analysis = _documented_analysis() if analysis is None else analysis
    store.put(
        scope, stored_analysis.id, stored_analysis, created_at=OBSERVED_AT, expected_version=None
    )
    store.put(scope, PROFILE_ID, _profile(), created_at=OBSERVED_AT, expected_version=None)
    store.put(
        scope,
        DOCUMENTED_CLAIM_ID,
        _documented_claim(),
        created_at=OBSERVED_AT,
        expected_version=None,
    )
    store.put(
        scope,
        SELF_REPORTED_CLAIM_ID,
        _self_reported_claim(),
        created_at=OBSERVED_AT,
        expected_version=None,
    )


def _request(
    intent: CorrectionKind,
    *,
    gap_id: str = GAP_ID,
    expected_version: int = 1,
    expected_profile_version: int | None = 1,
    classification: GapClassification | None = None,
    claim_refs: Sequence[ClaimVersionRef] = (),
    note: str = CORRECTION_NOTE,
    corrected_at: datetime = CORRECTED_AT,
) -> ReviewRequest:
    """Build one review request over this fixture's analysis and profile.

    Args:
        intent: What the learner did.
        gap_id: Analysis being reviewed.
        expected_version: Analysis version the learner reviewed.
        expected_profile_version: Profile version the caller last read, or `None`.
        classification: Classification a correction states.
        claim_refs: Claims a correction cites.
        note: The learner's own reason.
        corrected_at: When the learner decided.

    Returns:
        The validated request.
    """
    return ReviewRequest(
        gap_id=gap_id,
        expected_version=expected_version,
        profile_id=PROFILE_ID,
        expected_profile_version=expected_profile_version,
        intent=intent,
        note=note,
        corrected_at=corrected_at,
        classification=classification,
        claim_refs=tuple(claim_refs),
    )


def _review(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    scope: Scope,
    request: ReviewRequest,
    *,
    key: str = CONFIRM_KEY,
    run_id: str = RUN_CONFIRM,
) -> AnalysisReviewResult:
    """Run one review through the runtime with this fixture's fixed clock.

    Args:
        store: Store the review reads through.
        committer: Commit boundary the review writes through.
        scope: Owner and journey the review is authorised for.
        request: The learner's intent.
        key: Idempotency key of the attempt.
        run_id: Run identifier the attempt mints.

    Returns:
        The review result.
    """
    return review_analysis(
        scope,
        request,
        store=store,
        committer=committer,
        idempotency_key=key,
        run_id=run_id,
        started_at=STARTED_AT,
        finished_at=FINISHED_AT,
    )


def _record_versions(engine: Engine, record_id: PersistedId) -> tuple[int, ...]:
    """Read the stored version numbers of one record, ascending.

    Args:
        engine: This test's engine.
        record_id: Record whose versions are listed.

    Returns:
        The version numbers, or an empty tuple when nothing is stored.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(RECORDS.c.version)
            .where(RECORDS.c.record_id == record_id)
            .order_by(RECORDS.c.version)
        ).all()
    return tuple(row[0] for row in rows)


def _row_count(engine: Engine, table: sa.Table) -> int:
    """Count the rows one table holds, so a refused write can be proved to add none.

    Args:
        engine: This test's engine.
        table: Table to count.

    Returns:
        The row count.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(sa.select(sa.func.count()).select_from(table)).scalar_one())


# --- the three intents -------------------------------------------------------


def test_confirm_commits_a_reviewed_analysis_and_profile_version(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A confirm accepts the analysis and records the decision on a new profile version."""
    _seed_review_subjects(store, owner_scope)

    result = _review(store, committer, owner_scope, _request(CorrectionKind.CONFIRM))

    assert result.analysis.review_status is KnowledgeStatus.ACCEPTED
    assert result.analysis_version == 2
    assert result.profile_version == 2
    assert result.analysis.basis is GapBasis.DOCUMENTED
    assert result.analysis.classification is GapClassification.SUPPORTED
    assert result.correction.kind is CorrectionKind.CONFIRM
    assert result.correction.target_id == GAP_ID
    assert result.correction.note == CORRECTION_NOTE
    assert result.profile.corrections == (result.correction,)
    assert result.profile.reviewed_at == CORRECTED_AT
    assert result.replayed is False
    assert result.policy_version == POLICY_VERSION
    assert _record_versions(engine, GAP_ID) == (1, 2)
    assert _record_versions(engine, PROFILE_ID) == (1, 2)


def test_the_original_versions_stay_readable_and_unchanged(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """Reviewing an analysis leaves the version the learner read byte-for-byte intact."""
    _seed_review_subjects(store, owner_scope)

    _review(store, committer, owner_scope, _request(CorrectionKind.CONFIRM))

    assert store.read(owner_scope, GAP_ID, 1).version == 1
    assert _stored_analysis(store, owner_scope, GAP_ID, 1) == _documented_analysis()
    original = _stored_analysis(store, owner_scope, GAP_ID, 1)
    assert original.review_status is KnowledgeStatus.PROPOSED
    assert original.source_refs == (SourceVersionRef(id=CV_SOURCE_ID, version=SOURCE_VERSION),)
    assert _stored_profile(store, owner_scope, 1).corrections == ()


def test_correct_records_the_learners_statement_as_a_self_report(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A correction becomes a self-report over the claim the learner cited, not documentation."""
    _seed_review_subjects(store, owner_scope)
    request = _request(
        CorrectionKind.CORRECT,
        classification=GapClassification.PARTIALLY_SUPPORTED,
        claim_refs=(ClaimVersionRef(id=SELF_REPORTED_CLAIM_ID, version=1),),
    )

    result = _review(store, committer, owner_scope, request, run_id=RUN_CORRECT)

    assert result.analysis.basis is GapBasis.SELF_REPORTED
    assert result.analysis.classification is GapClassification.PARTIALLY_SUPPORTED
    assert result.analysis.claim_refs == (ClaimVersionRef(id=SELF_REPORTED_CLAIM_ID, version=1),)
    assert result.analysis.source_refs == ()
    assert result.analysis.transfer_scope is None
    assert result.analysis.mapping == GapMappingRef(
        relation_type=RelationType.MAPS_TO_SKILL,
        from_id=IDEMPOTENCY_REQUIREMENT_ID,
        to_id=IDEMPOTENCY_SKILL,
    )
    assert result.analysis.review_status is KnowledgeStatus.ACCEPTED
    assert result.correction.kind is CorrectionKind.CORRECT
    assert result.correction.note == CORRECTION_NOTE
    assert _stored_analysis(store, owner_scope, GAP_ID, 1).basis is GapBasis.DOCUMENTED


def test_a_correction_citing_a_source_backed_claim_is_refused(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A documented claim is never re-labelled as a correction, and nothing is written."""
    _seed_review_subjects(store, owner_scope)
    request = _request(
        CorrectionKind.CORRECT,
        classification=GapClassification.SUPPORTED,
        claim_refs=(ClaimVersionRef(id=DOCUMENTED_CLAIM_ID, version=DOCUMENTED_CLAIM_VERSION),),
    )

    with pytest.raises(ContractValidationError) as refusal:
        _review(store, committer, owner_scope, request, run_id=RUN_CORRECT)

    assert refusal.value.code is ErrorCode.INVALID_DOCUMENT
    assert _record_versions(engine, GAP_ID) == (1,)
    assert _record_versions(engine, PROFILE_ID) == (1,)
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 0
    assert _row_count(engine, OPERATION_RUNS) == 0


def test_a_correction_citing_an_unreadable_claim_is_not_found(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A claim version the scope does not hold is the store's NOT_FOUND, not a document defect."""
    _seed_review_subjects(store, owner_scope)
    request = _request(
        CorrectionKind.CORRECT,
        classification=GapClassification.SUPPORTED,
        claim_refs=(ClaimVersionRef(id=UNSEEN_CLAIM_ID, version=1),),
    )

    with pytest.raises(NotFoundFailure):
        _review(store, committer, owner_scope, request, run_id=RUN_CORRECT)


def test_remove_keeps_the_record_and_marks_it_rejected(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A removal rejects the mapping without deleting or rewriting what it proposed."""
    _seed_review_subjects(store, owner_scope)
    request = _request(CorrectionKind.REMOVE, note=REMOVAL_NOTE)

    result = _review(store, committer, owner_scope, request, run_id=RUN_REMOVE)

    assert result.analysis.review_status is KnowledgeStatus.REJECTED
    assert result.analysis.basis is GapBasis.DOCUMENTED
    assert result.analysis.classification is GapClassification.SUPPORTED
    assert result.analysis.claim_refs == _documented_analysis().claim_refs
    assert result.correction.kind is CorrectionKind.REMOVE
    assert result.correction.note == REMOVAL_NOTE


def test_the_first_review_creates_the_profile_version(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A review with no profile version yet creates one that carries the correction."""
    store.put(
        owner_scope,
        GAP_ID,
        _documented_analysis(),
        created_at=OBSERVED_AT,
        expected_version=None,
    )

    result = _review(
        store,
        committer,
        owner_scope,
        _request(CorrectionKind.CONFIRM, expected_profile_version=None),
    )

    assert result.profile_version == 1
    assert result.profile.version == 1
    assert result.profile.corrections == (result.correction,)
    assert _record_versions(engine, PROFILE_ID) == (1,)


# --- expected versions, replay and atomicity --------------------------------


def test_a_stale_expected_version_commits_nothing(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A review stated against a version that is not current writes no new version."""
    _seed_review_subjects(store, owner_scope)
    request = _request(CorrectionKind.CONFIRM, expected_version=2)

    with pytest.raises(ConflictFailure) as refusal:
        _review(store, committer, owner_scope, request, run_id=RUN_STALE)

    assert refusal.value.code is ErrorCode.STALE_VERSION
    assert refusal.value.details == {"expected_version": 2, "actual_version": 1}
    assert _record_versions(engine, GAP_ID) == (1,)
    assert _record_versions(engine, PROFILE_ID) == (1,)
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 0
    assert _row_count(engine, OPERATION_RUNS) == 0


def test_a_stale_profile_version_rolls_the_whole_review_back(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A current analysis with a stale profile version leaves no new analysis version behind."""
    _seed_review_subjects(store, owner_scope)
    request = _request(CorrectionKind.CONFIRM, expected_profile_version=5)

    with pytest.raises(ConflictFailure) as refusal:
        _review(store, committer, owner_scope, request, run_id=RUN_ROLLBACK)

    assert refusal.value.details == {"expected_version": 5, "actual_version": 1}
    assert _record_versions(engine, GAP_ID) == (1,)
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 0


def test_replaying_the_same_key_returns_the_stored_receipt(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """The same key and request replay the stored result instead of writing a second version."""
    _seed_review_subjects(store, owner_scope)
    request = _request(CorrectionKind.CONFIRM)

    first = _review(store, committer, owner_scope, request)
    second = _review(store, committer, owner_scope, request, run_id=RUN_REPLAY)

    assert second.replayed is True
    assert second.run_id == first.run_id
    assert second.analysis_version == first.analysis_version
    assert second.profile_version == first.profile_version
    assert second.analysis == first.analysis
    assert second.profile == first.profile
    assert second.changed_input_refs == first.changed_input_refs
    assert _record_versions(engine, GAP_ID) == (1, 2)
    assert _record_versions(engine, PROFILE_ID) == (1, 2)
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1


def test_a_different_request_under_the_same_key_is_an_idempotency_conflict(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """One key commits one review; a different intent under it is refused, not replayed."""
    _seed_review_subjects(store, owner_scope)
    _review(store, committer, owner_scope, _request(CorrectionKind.CONFIRM))

    with pytest.raises(IdempotencyConflictFailure):
        _review(
            store,
            committer,
            owner_scope,
            _request(CorrectionKind.REMOVE, note=REMOVAL_NOTE),
            run_id=RUN_REMOVE,
        )

    assert _record_versions(engine, GAP_ID) == (1, 2)


def test_a_foreign_or_unknown_mapping_is_the_same_stale_conflict(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """Another owner's analysis and an unknown identifier produce identical failures."""
    _seed_review_subjects(store, owner_scope)
    _seed_owner(engine, OWNER_B)
    foreign_journey = "journey:0190f3a0-6000-7000-8000-000000000020"
    _seed_journey(engine, OWNER_B, foreign_journey)
    foreign_scope = Scope(owner_id=OWNER_B, journey_id=foreign_journey)
    store.put(
        foreign_scope,
        OTHER_GAP_ID,
        _documented_analysis(identifier=OTHER_GAP_ID),
        created_at=OBSERVED_AT,
        expected_version=None,
    )

    with pytest.raises(ConflictFailure) as foreign:
        _review(
            store,
            committer,
            owner_scope,
            _request(CorrectionKind.CONFIRM, gap_id=OTHER_GAP_ID),
        )
    with pytest.raises(ConflictFailure) as unknown:
        _review(
            store,
            committer,
            owner_scope,
            _request(
                CorrectionKind.CONFIRM,
                gap_id="gap:0190f3a0-6000-7000-8000-000000000021",
            ),
            run_id=RUN_FOREIGN,
        )

    assert foreign.value.code is unknown.value.code is ErrorCode.STALE_VERSION
    assert foreign.value.message == unknown.value.message
    assert (
        foreign.value.details
        == unknown.value.details
        == {
            "expected_version": 1,
            "actual_version": 0,
        }
    )
    assert _record_versions(engine, OTHER_GAP_ID) == (1,)


def test_two_racing_reviews_commit_exactly_one_new_version(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """Two reviews stated against the same version: one commits, the other is stale."""
    _seed_review_subjects(store, owner_scope)
    request = _request(CorrectionKind.CONFIRM)
    outcomes: dict[str, object] = {}
    barrier = threading.Barrier(2)

    def attempt(name: str, run_id: str) -> None:
        """Run one racing review after both threads are ready."""
        barrier.wait(timeout=THREAD_TIMEOUT_SECONDS)
        try:
            outcomes[name] = _review(
                store, committer, owner_scope, request, key=f"review-race:{name}", run_id=run_id
            )
        except ConflictFailure as failure:
            outcomes[name] = failure

    threads = [
        threading.Thread(target=attempt, args=("first", RUN_RACE_FIRST), daemon=True),
        threading.Thread(target=attempt, args=("second", RUN_RACE_SECOND), daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=THREAD_TIMEOUT_SECONDS)
        assert not thread.is_alive(), "a racing review thread did not finish"

    committed = [value for value in outcomes.values() if not isinstance(value, Exception)]
    refused = [value for value in outcomes.values() if isinstance(value, ConflictFailure)]
    assert len(committed) == 1
    assert len(refused) == 1
    assert refused[0].details == {"expected_version": 1, "actual_version": 2}
    assert _record_versions(engine, GAP_ID) == (1, 2)
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1


def test_older_versions_remain_readable_after_a_restart(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
    migrated_db_path: Path,
) -> None:
    """A committed review leaves both versions readable through a fresh engine."""
    _seed_review_subjects(store, owner_scope)
    _review(store, committer, owner_scope, _request(CorrectionKind.CONFIRM))
    engine.dispose()

    reopened = create_sqlite_engine(migrated_db_path)
    try:
        restarted = SqliteRecordStore(reopened)
        assert _stored_analysis(restarted, owner_scope, GAP_ID, 1) == _documented_analysis()
        assert _stored_analysis(restarted, owner_scope, GAP_ID, 2).review_status is (
            KnowledgeStatus.ACCEPTED
        )
        assert _stored_profile(restarted, owner_scope, 2).corrections[0].kind is (
            CorrectionKind.CONFIRM
        )
    finally:
        reopened.dispose()


# --- carry-forward, refs and untouched history ------------------------------


def _requirement(identifier: str, *, text: str, skill_id: str) -> Requirement:
    """Build one validated explicit requirement over the synthetic advert.

    Args:
        identifier: `requirement:<uuid7>` identifier.
        text: Requirement wording.
        skill_id: The single canonical skill the requirement maps to.

    Returns:
        The validated requirement, sole owner of its mapped skill.
    """
    return Requirement(
        id=identifier,
        snapshot_id=JOB_SOURCE_ID,
        text=text,
        priority=RequirementPriority.ESSENTIAL,
        basis=RequirementBasis.EXPLICIT,
        span=_span(JOB_TEXT, text, JOB_SOURCE_ID),
        mapped_skill_ids=(skill_id,),
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _resolution(surface: str, canonical_id: str) -> EntityResolution:
    """Build one reviewed resolver decision that reuses a canonical skill.

    Args:
        surface: Mention the decision resolved.
        canonical_id: Entry the decision pins.

    Returns:
        The reviewed reuse decision, keyed by the normalised surface.
    """
    return EntityResolution(
        surface_key=normalise_alias_key(surface),
        outcome=ResolutionOutcome.REUSE,
        canonical_id=canonical_id,
        kind="skill",
        status=KnowledgeStatus.ACCEPTED,
        shortlist=(
            ResolutionCandidate(
                canonical_id=canonical_id,
                kind="skill",
                label=surface,
                domain="backend-engineering",
                status=KnowledgeStatus.ACCEPTED,
                claim=AliasClaimKind.LABEL,
                text=surface,
                context=None,
                sense=None,
                context_supported=False,
            ),
        ),
        rationale=f"Synthetic reviewed reuse of {canonical_id}.",
        catalog_version=1,
        context=None,
    )


def _stored_analysis(
    store: SqliteRecordStore, scope: Scope, record_id: str, version: int | None = None
) -> GapAnalysis:
    """Read one stored analysis and narrow it to the contract model it must be.

    Args:
        store: Store the record is read through.
        scope: Owner and journey the read is authorised for.
        record_id: `gap:<uuid7>` identifier to read.
        version: Exact version to read, or `None` for the current one.

    Returns:
        The decoded gap analysis.
    """
    payload = store.read(scope, record_id, version).payload
    assert isinstance(payload, GapAnalysis), "the stored gap record is a version-2 analysis"
    return payload


def _stored_profile(
    store: SqliteRecordStore, scope: Scope, version: int | None = None
) -> CandidateProfileVersion:
    """Read one stored profile version and narrow it to its contract model.

    Args:
        store: Store the record is read through.
        scope: Owner and journey the read is authorised for.
        version: Exact version to read, or `None` for the current one.

    Returns:
        The decoded profile version.
    """
    payload = store.read(scope, PROFILE_ID, version).payload
    assert isinstance(payload, CandidateProfileVersion), "the stored profile record is a profile"
    return payload


def _current_analyses(store: SqliteRecordStore, scope: Scope) -> tuple[GapAnalysis, ...]:
    """Read every current gap record in the scope as the version-2 analysis it must be.

    Args:
        store: Store the records are listed through.
        scope: Owner and journey the list is authorised for.

    Returns:
        The current analyses, in the store's identifier order.
    """
    payloads = tuple(record.payload for record in store.list(scope, RecordType.GAP))
    analyses = tuple(payload for payload in payloads if isinstance(payload, GapAnalysis))
    assert len(analyses) == len(payloads), "every listed gap record is a version-2 analysis"
    return analyses


def _current_profiles(
    store: SqliteRecordStore, scope: Scope
) -> tuple[CandidateProfileVersion, ...]:
    """Read every current profile version in the scope, which carries the committed corrections.

    Args:
        store: Store the records are listed through.
        scope: Owner and journey the list is authorised for.

    Returns:
        The current profile versions, in the store's identifier order.
    """
    payloads = tuple(record.payload for record in store.list(scope, RecordType.PROFILE))
    profiles = tuple(
        payload for payload in payloads if isinstance(payload, CandidateProfileVersion)
    )
    assert len(profiles) == len(payloads), "every listed profile record is a profile version"
    return profiles


def _regenerated_analysis():
    """Compose the classifier's proposal over three requirements and one documented claim.

    The proposal is the one these pinned records support: the documented claim about
    `skill:api-idempotency` is source-backed, so the requirement that maps that skill is
    `documented`, and the runbook and C# requirements no claim mentions stay `unknown`. The
    requirements are numbered `r1`, `r2`, `r3` in the order the composer numbers them — by
    requirement identifier and skill, which is the idempotency requirement, then the C# one, then
    the runbook one — and the single claim is `c1`.

    Returns:
        The composed result: a documented mapping, and two requirements no claim mentions.
    """
    idempotency_text = "Design reliable HTTP APIs"
    runbook_text = "Keep operational runbooks current"
    csharp_text = "C# experience is desirable"
    findings = (
        RequirementFinding(
            requirement=_requirement(
                IDEMPOTENCY_REQUIREMENT_ID, text=idempotency_text, skill_id=IDEMPOTENCY_SKILL
            ),
            version=REQUIREMENT_VERSION,
            resolution=_resolution(idempotency_text, IDEMPOTENCY_SKILL),
        ),
        RequirementFinding(
            requirement=_requirement(
                UNREVIEWED_REQUIREMENT_ID, text=runbook_text, skill_id=RUNBOOK_SKILL
            ),
            version=REQUIREMENT_VERSION,
            resolution=_resolution(runbook_text, RUNBOOK_SKILL),
        ),
        RequirementFinding(
            requirement=_requirement(
                CSHARP_REQUIREMENT_ID, text=csharp_text, skill_id=CSHARP_SKILL
            ),
            version=REQUIREMENT_VERSION,
            resolution=_resolution(csharp_text, CSHARP_SKILL),
        ),
    )
    candidate = CandidateInputs(
        sources=(
            _source(JOB_SOURCE_ID, kind="job_text", title="Synthetic advert"),
            _source(CV_SOURCE_ID, kind="cv", title="Synthetic CV"),
        ),
        claims=(
            PinnedClaim(
                claim=_documented_claim(),
                version=DOCUMENTED_CLAIM_VERSION,
                finding=ClaimFinding(
                    logical_key="retry-handling",
                    reference="c1",
                    skill=idempotency_text,
                    basis=ClaimBasis.SOURCE_BACKED,
                    uncertainty=Uncertainty.STATED,
                    asserted_level=None,
                    experience_reference=None,
                    span=VerifiedSpan(
                        snapshot_id=CV_SOURCE_ID,
                        start=CANDIDATE_TEXT.index(RETRY_QUOTE),
                        end=CANDIDATE_TEXT.index(RETRY_QUOTE) + len(RETRY_QUOTE),
                        excerpt=RETRY_QUOTE,
                    ),
                ),
            ),
        ),
        resolutions=tuple(finding.resolution for finding in findings),
    )
    attempt = GapAttempt(
        findings=findings,
        candidate=candidate,
        catalog_version=load_committed_seed().version,
    )
    proposal = GapAnalystProposal(
        findings=(
            ProposedGapFinding(
                requirement="r1",
                basis=GapBasis.DOCUMENTED,
                classification=GapClassification.SUPPORTED,
                uncertainty=(
                    "The quoted passage documents retry handling for an internal service, so how "
                    "far it covers production idempotency is unestablished."
                ),
                rationale=(
                    "Claim c1 is source-backed about skill:api-idempotency: it quotes the saved "
                    "CV line about writing the retry handling for an internal service, which "
                    "documents the requirement's own skill."
                ),
                claim_refs=("c1",),
            ),
            ProposedGapFinding(
                requirement="r2",
                basis=GapBasis.UNKNOWN,
                classification=GapClassification.UNKNOWN,
                uncertainty="Nothing in the pinned claims mentions C# either way.",
                rationale=(
                    "No pinned claim is about skill:csharp; the only claim is about "
                    "skill:api-idempotency, so the mention is omitted and the requirement is "
                    "unknown."
                ),
            ),
            ProposedGapFinding(
                requirement="r3",
                basis=GapBasis.UNKNOWN,
                classification=GapClassification.UNKNOWN,
                uncertainty=(
                    "Nothing in the pinned claims mentions operational runbooks either way."
                ),
                rationale=(
                    "No pinned claim is about skill:operational-runbooks; the only claim is about "
                    "skill:api-idempotency, so the mention is omitted and the requirement is "
                    "unknown."
                ),
            ),
        )
    )
    return analyse_gaps(attempt, proposal)


def test_carry_forward_keeps_a_confirmed_mapping_and_drops_a_removed_one(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """Regeneration keeps the learner's decisions: confirmed stays, removed is excluded."""
    _seed_review_subjects(store, owner_scope)
    _review(
        store,
        committer,
        owner_scope,
        _request(CorrectionKind.CONFIRM),
        run_id=RUN_CONFIRM,
    )
    removed_analysis = _unknown_analysis()
    store.put(
        owner_scope,
        REMOVED_GAP_ID,
        removed_analysis,
        created_at=CORRECTED_AT,
        expected_version=None,
    )
    _review(
        store,
        committer,
        owner_scope,
        _request(
            CorrectionKind.REMOVE,
            gap_id=REMOVED_GAP_ID,
            expected_profile_version=2,
            note=REMOVAL_NOTE,
        ),
        key="review-fixture:remove:1",
        run_id=RUN_REMOVE,
    )

    carried = carry_forward_reviews(
        _regenerated_analysis(),
        reviewed=_current_analyses(store, owner_scope),
        profiles=_current_profiles(store, owner_scope),
    )

    assert carried.policy_version == POLICY_VERSION
    kinds = {decision.finding.skill_id: decision.kind for decision in carried.decisions}
    assert kinds == {
        IDEMPOTENCY_SKILL: CarriedDecisionKind.CONFIRMED,
        CSHARP_SKILL: CarriedDecisionKind.REMOVED,
        RUNBOOK_SKILL: CarriedDecisionKind.PENDING,
    }
    assert [finding.skill_id for finding in carried.applicable_findings] == [
        IDEMPOTENCY_SKILL,
        RUNBOOK_SKILL,
    ]
    assert [finding.skill_id for finding in carried.removed_findings] == [CSHARP_SKILL]
    confirmed = carried.decisions_with_kind(CarriedDecisionKind.CONFIRMED)
    pending = carried.decisions_with_kind(CarriedDecisionKind.PENDING)
    assert len(confirmed) == 1 and len(pending) == 1
    assert confirmed[0].review_status is KnowledgeStatus.ACCEPTED
    assert confirmed[0].reviewed is not None
    assert confirmed[0].reviewed.basis is GapBasis.DOCUMENTED
    assert pending[0].review_status is KnowledgeStatus.PROPOSED
    assert pending[0].reviewed is None


def test_carry_forward_keeps_a_correction_a_self_report(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A corrected mapping stays self-reported through regeneration, never documented."""
    _seed_review_subjects(store, owner_scope)
    _review(
        store,
        committer,
        owner_scope,
        _request(
            CorrectionKind.CORRECT,
            classification=GapClassification.SUPPORTED,
            claim_refs=(ClaimVersionRef(id=SELF_REPORTED_CLAIM_ID, version=1),),
        ),
        run_id=RUN_CORRECT,
    )

    carried = carry_forward_reviews(
        _regenerated_analysis(),
        reviewed=_current_analyses(store, owner_scope),
        profiles=_current_profiles(store, owner_scope),
    )
    corrected = carried.decisions_with_kind(CarriedDecisionKind.CORRECTED)

    assert len(corrected) == 1
    assert corrected[0].applicable is True
    assert corrected[0].reviewed is not None
    assert corrected[0].reviewed.basis is GapBasis.SELF_REPORTED
    assert corrected[0].reviewed.source_refs == ()
    assert corrected[0].reviewed.classification is GapClassification.SUPPORTED
    # The regenerated proposal itself is untouched, so a caller can show it beside the decision.
    assert corrected[0].finding.basis is GapBasis.DOCUMENTED


def test_a_confirmed_self_report_is_carried_as_confirmed(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A learner confirming a self-reported mapping keeps a confirmation, not a correction.

    The decided mapping rests on the `self_reported` basis, so a carried kind read from the basis
    would report a correction the learner never made. The committed correction says `confirm`, and
    that is what regeneration carries.
    """
    _seed_review_subjects(store, owner_scope)
    corrected = _review(
        store,
        committer,
        owner_scope,
        _request(
            CorrectionKind.CORRECT,
            classification=GapClassification.SUPPORTED,
            claim_refs=(ClaimVersionRef(id=SELF_REPORTED_CLAIM_ID, version=1),),
        ),
        run_id=RUN_CORRECT,
    )
    confirmed = _review(
        store,
        committer,
        owner_scope,
        _request(
            CorrectionKind.CONFIRM,
            expected_version=corrected.analysis_version,
            expected_profile_version=corrected.profile_version,
        ),
        key="review-fixture:confirm:2",
        run_id=RUN_RECONFIRM,
    )

    assert confirmed.analysis.basis is GapBasis.SELF_REPORTED
    assert confirmed.correction.kind is CorrectionKind.CONFIRM
    carried = carry_forward_reviews(
        _regenerated_analysis(),
        reviewed=_current_analyses(store, owner_scope),
        profiles=_current_profiles(store, owner_scope),
    )
    kinds = {decision.finding.skill_id: decision.kind for decision in carried.decisions}
    assert kinds[IDEMPOTENCY_SKILL] is CarriedDecisionKind.CONFIRMED
    assert carried.decisions_with_kind(CarriedDecisionKind.CORRECTED) == ()
    reconfirmed = carried.decisions_with_kind(CarriedDecisionKind.CONFIRMED)
    assert len(reconfirmed) == 1
    assert reconfirmed[0].applicable is True
    assert reconfirmed[0].reviewed is not None
    assert reconfirmed[0].reviewed.basis is GapBasis.SELF_REPORTED
    assert reconfirmed[0].review_status is KnowledgeStatus.ACCEPTED


def test_a_removed_mapping_is_carried_as_removed(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A removal is read from the learner's correction and keeps the mapping out of the plan."""
    _seed_review_subjects(store, owner_scope)
    store.put(
        owner_scope,
        REMOVED_GAP_ID,
        _unknown_analysis(),
        created_at=CORRECTED_AT,
        expected_version=None,
    )
    _review(
        store,
        committer,
        owner_scope,
        _request(CorrectionKind.REMOVE, gap_id=REMOVED_GAP_ID, note=REMOVAL_NOTE),
        key="review-fixture:remove:1",
        run_id=RUN_REMOVE,
    )

    carried = carry_forward_reviews(
        _regenerated_analysis(),
        reviewed=_current_analyses(store, owner_scope),
        profiles=_current_profiles(store, owner_scope),
    )
    removed = carried.decisions_with_kind(CarriedDecisionKind.REMOVED)

    assert len(removed) == 1
    assert removed[0].applicable is False
    assert removed[0].reviewed is not None
    assert removed[0].reviewed.review_status is KnowledgeStatus.REJECTED
    assert [finding.skill_id for finding in carried.removed_findings] == [CSHARP_SKILL]
    assert [finding.skill_id for finding in carried.applicable_findings] == [
        IDEMPOTENCY_SKILL,
        RUNBOOK_SKILL,
    ]


def test_carry_forward_refuses_a_decision_the_profile_does_not_record(
    store: SqliteRecordStore,
    owner_scope: Scope,
) -> None:
    """A decided mapping with no committed correction is refused, never guessed from its basis."""
    _seed_review_subjects(
        store, owner_scope, analysis=_documented_analysis(status=KnowledgeStatus.ACCEPTED)
    )

    with pytest.raises(ContractValidationError) as refusal:
        carry_forward_reviews(
            _regenerated_analysis(),
            reviewed=_current_analyses(store, owner_scope),
            profiles=_current_profiles(store, owner_scope),
        )

    assert refusal.value.code is ErrorCode.INVALID_DOCUMENT


def test_a_carried_decision_survives_a_second_review(
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A second correction carries the first one forward instead of replacing the history."""
    _seed_review_subjects(store, owner_scope)
    first = _review(store, committer, owner_scope, _request(CorrectionKind.CONFIRM))
    second = _review(
        store,
        committer,
        owner_scope,
        _request(
            CorrectionKind.CORRECT,
            expected_version=first.analysis_version,
            expected_profile_version=first.profile_version,
            classification=GapClassification.CONFIRMED_LEARNING_GAP,
            claim_refs=(ClaimVersionRef(id=SELF_REPORTED_CLAIM_ID, version=1),),
            note="On reflection I have not delivered this, so it is a learning gap.",
            corrected_at=SECOND_CORRECTED_AT,
        ),
        key="review-fixture:correct:1",
        run_id=RUN_CORRECT,
    )

    assert second.analysis_version == 3
    assert second.profile_version == 3
    assert second.profile.corrections == (first.correction, second.correction)
    assert second.analysis.classification is GapClassification.CONFIRMED_LEARNING_GAP
    assert second.analysis.basis is GapBasis.SELF_REPORTED


def test_changed_input_refs_name_the_versions_a_plan_check_compares(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """The review emits the analysis and profile versions I2 compares, and touches nothing else."""
    _seed_review_subjects(store, owner_scope)
    plan = PlanVersion(
        id=PLAN_ID,
        version=1,
        approval_state=PlanApprovalState.APPROVED,
        input_versions=(PlanInputVersion(kind=PlanInputKind.PROFILE, version=1),),
        objective_ids=("objective:api-idempotency",),
        weeks=(PlanWeek(week=1),),
        week_capacity_minutes=(600,),
    )
    store.put(owner_scope, PLAN_ID, plan, created_at=OBSERVED_AT, expected_version=None)
    evidence = Evidence(
        id=EVIDENCE_ID,
        skill_id=IDEMPOTENCY_SKILL,
        scope="Internal service retry handling",
        method=EvidenceMethod.CV_LINKEDIN_EXPORT,
        claim_direction=EvidenceClaimDirection.SUPPORTS,
        assistance_level=AssistanceLevel.UNKNOWN,
        source_ids=(CV_SOURCE_ID,),
        observed_at=OBSERVED_AT,
    )
    store.put(owner_scope, EVIDENCE_ID, evidence, created_at=OBSERVED_AT, expected_version=None)

    result = _review(store, committer, owner_scope, _request(CorrectionKind.CONFIRM))

    assert result.changed_input_refs == (
        ChangedInputRef(record_id=GAP_ID, record_type=RecordType.GAP, version=2),
        ChangedInputRef(record_id=PROFILE_ID, record_type=RecordType.PROFILE, version=2),
    )
    assert _record_versions(engine, PLAN_ID) == (1,)
    assert _record_versions(engine, EVIDENCE_ID) == (1,)
    assert store.read(owner_scope, PLAN_ID).payload == plan
    assert store.read(owner_scope, EVIDENCE_ID).payload == evidence
    # The approved plan pinned profile version 1, which this review has now superseded.
    assert store.read(owner_scope, PROFILE_ID).version > plan.input_versions[0].version


def test_a_review_request_states_exactly_one_intent() -> None:
    """A request refuses a correction with no stated change and a confirm that claims one."""
    with pytest.raises(ValueError, match="a correction states the classification"):
        _request(CorrectionKind.CORRECT, classification=None)
    with pytest.raises(ValueError, match="states no changed classification"):
        _request(
            CorrectionKind.CONFIRM,
            classification=GapClassification.SUPPORTED,
        )
    with pytest.raises(ValueError, match="positive analysis version"):
        _request(CorrectionKind.CONFIRM, expected_version=0)
    with pytest.raises(ValueError, match="timezone-aware"):
        ReviewRequest(
            gap_id=GAP_ID,
            expected_version=1,
            profile_id=PROFILE_ID,
            expected_profile_version=1,
            intent=CorrectionKind.CONFIRM,
            note=CORRECTION_NOTE,
            corrected_at=datetime(2026, 3, 2, 9, 59),
        )


def test_a_review_of_a_version_one_gap_record_is_refused(
    engine: Engine,
    store: SqliteRecordStore,
    committer: SqliteCommitter,
    owner_scope: Scope,
) -> None:
    """A version-1 gap record carries no basis or mapping, so it is re-analysed, not reviewed."""
    _seed_review_subjects(store, owner_scope)
    legacy = GapRecord(
        id=OTHER_GAP_ID,
        requirement_id=IDEMPOTENCY_REQUIREMENT_ID,
        evidence_ids=(EVIDENCE_ID,),
        classification=GapClassification.SUPPORTED,
        rationale="Legacy projection of one requirement against accepted evidence.",
        review_status=KnowledgeStatus.PROPOSED,
    )
    store.put(owner_scope, OTHER_GAP_ID, legacy, created_at=OBSERVED_AT, expected_version=None)

    with pytest.raises(InvalidDocumentFailure):
        _review(
            store,
            committer,
            owner_scope,
            _request(CorrectionKind.CONFIRM, gap_id=OTHER_GAP_ID),
        )

    assert _record_versions(engine, OTHER_GAP_ID) == (1,)
