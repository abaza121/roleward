"""I1.34: the scripted golden backend journey over the real application and a migrated file.

This is the first half of Engine Spec §9.1 driven through the deployed surface, not through a
harness that imitates it. One module-scoped journey builds `create_app` over a temporary migrated
SQLite file, lets the lifespan record the reviewed catalog, registers and signs in, creates a
journey, ingests the frozen `backend-01` job and candidate texts through the input routes, starts
`analyse_job` and `analyse_candidate` through the analysis start route, starts `kind: "gaps"` over
the two completed runs, reads the published gaps, corrects one minted finding, replays the review
and then serves the same requirements, gaps and reviewed version from a second application over the
same file. No dependency is overridden, no snapshot is seeded and no record identifier the
application mints is supplied by the test, so every identifier in the evidence was minted by the
pipeline that ADR-008 governs.

Five claims are the gate, and each has its own test.

**The mapping is the model's and the validator's.** Every minted `Requirement` carries the one
canonical slug the v2 analyst proposed and the catalog accepted, and every gap finding names the
same slug for the same requirement. The requirements detail publishes no slug by design, so the
mapping evidence is the minted record set and the finding document, not a copied field.

**The spans are slices, not strings.** Every explicit requirement span is the exact half-open slice
of the pinned job text the run ingested, with C# asserted at `799–821`; the inferred requirement
carries no span at all.

**The gap start composes the two runs.** The frozen scenario's four bases hold side by side: C#
documented and supported, the netcode transfer scoped and not proof, the HTTP API limitation a
self-reported confirmed gap, and API idempotency unknown because the advert and the CV both omit
it. Nothing is promoted to mastery, assessment or evidence: the run mints no objective and no
evidence record, and every finding is `pending_review`.

**The review addresses the minted record.** The finding document carries the minted `gap_id` and
`gap_version`, so the correction states that version, names the caller-supplied profile and asserts
no earlier profile version. The reviewed version stays `self_reported`, the authored profile
version is the first, and the review read returns the authoritative version with its profile
reference. A replay of the same key returns the stored receipt and leaves the record at version 2.

**Gold annotations are read as an expectation only.** The reviewer-only annotation files are
parsed here, compared against the pipeline's own output and never loaded through the application or
written back. Where the reviewed gold disagrees with the model's mapping or priority, the test
records the disagreement as a finding; it does not edit either side to make them agree.

Every value is synthetic: the frozen `backend-01` fixture text, `example.test` addresses, a fixed
synthetic review note and instant, and a migrated copy of the session's database template. Nothing
opens a socket, calls a provider or reads a real document, and the suite's autouse network guard
stays in force.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import pytest

from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.claim import CompetencyClaim
from roleward.engine.contracts.gap_analysis import GapAnalysis
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.requirements import Requirement, RequirementBasis
from roleward.engine.ports.store import RecordType, StoredRecord

if TYPE_CHECKING:
    # Pyright resolves the first-party module from the repository root, while pytest puts
    # `backend/` on its import path and loads the same file as `tests.i1_test_support`. The
    # runtime import below is the one pytest uses; this branch only gives the checker the types.
    from backend.tests.i1_test_support import (
        Session,
        Started,
        as_int,
        as_items,
        as_object,
        as_text,
        await_completion,
        create_journey,
        minted_records,
        read_gap_review,
        read_gaps,
        read_gold_annotation,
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
        Started,
        as_int,
        as_items,
        as_object,
        as_text,
        await_completion,
        create_journey,
        minted_records,
        read_gap_review,
        read_gaps,
        read_gold_annotation,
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
LEARNER_EMAIL: Final[str] = "golden-learner@example.test"

#: Synthetic password; it is never trimmed, so the shortest policy-clearing passphrase is used.
PASSWORD: Final[str] = "correct horse battery staple"

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
JOURNEY_KEY: Final[str] = "golden-journey-key-0001"
JOB_INPUT_KEY: Final[str] = "golden-input-job-key-0001"
CV_INPUT_KEY: Final[str] = "golden-input-cv-key-0001"
JOB_ANALYSIS_KEY: Final[str] = "golden-analysis-job-key-0001"
CANDIDATE_ANALYSIS_KEY: Final[str] = "golden-analysis-cv-key-0001"
GAP_ANALYSIS_KEY: Final[str] = "golden-analysis-gap-key-0001"
REVIEW_KEY: Final[str] = "golden-review-key-0001"

#: The Engine Spec §9.1 preparation window: eight weeks at ten hours a week, which is 4,800 minutes.
JOURNEY_FORM: Final[dict[str, object]] = {
    "mode": "career_transition",
    "starts_on": "2026-01-05",
    "duration_weeks": 8,
    "hours_per_week": 10,
}

#: Display metadata the two input snapshots record. Both kinds are the analysis service's own.
JOB_TITLE: Final[str] = "Synthetic backend advert"
CV_TITLE: Final[str] = "Synthetic candidate CV"
APPLICABILITY: Final[str] = "synthetic fixture analysis"
JOB_TEXT_KIND: Final[str] = "job_text"
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"

#: The frozen half-open slice of the job text the C# requirement quotes, asserted exactly.
CSHARP_SPAN: Final[tuple[int, int, str]] = (799, 821, "C# experience required")

#: Start offsets of the other two explicit requirements, so the mapping is joined without
#: matching on re-typed sentence text.
HTTP_REQUIREMENT_START: Final[int] = 739
SYSTEMS_REQUIREMENT_START: Final[int] = 1017

#: Canonical slugs the frozen v2 analyst proposes, one per requirement.
HTTP_SKILL: Final[str] = "skill:rest-resource-modelling"
CSHARP_SKILL: Final[str] = "skill:csharp"
SYSTEMS_SKILL: Final[str] = "skill:distributed-systems"
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"

#: The caller-supplied reviewed profile the correction is recorded on. It is a synthetic
#: `profile:<uuid7>` value the application does not mint, as the review contract requires.
REVIEW_PROFILE_ID: Final[str] = "profile:01a24276-7600-71e9-a083-f934c1b2e601"

#: The learner's own review note and decision instant. Both are synthetic and fixed, so the review
#: content hash cannot depend on the wall clock.
CORRECTION_NOTE: Final[str] = "I have not delivered this API work in production."
CORRECTED_AT: Final[datetime] = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)

#: Keys whose presence anywhere in a result would promote a gap to mastery or an assessment.
PROMOTION_KEYS: Final[frozenset[str]] = frozenset(
    {"mastery", "proficiency", "hiring_probability", "probability", "assessment", "assessed_level"}
)

#: The one reviewed gold requirement whose mapping and priority the v2 analyst does not reproduce.
GOLD_MAPPING_DISAGREEMENT_SPAN: Final[int] = HTTP_REQUIREMENT_START


@dataclass(frozen=True, slots=True)
class Journey:
    """Everything the one golden journey observed, as committed documents.

    Attributes:
        session: Signed-in session the first application issued.
        journey_id: Journey the whole journey belongs to.
        job_source_id: Snapshot the input route minted for the frozen job text.
        candidate_source_id: Snapshot the input route minted for the frozen candidate text.
        job_start: Start receipt for the job analysis.
        candidate_start: Start receipt for the candidate analysis.
        gap_start: Start receipt for the gap analysis over the two runs.
        job_status: Completed status document of the job run.
        candidate_status: Completed status document of the candidate run.
        gap_status: Completed status document of the gap run.
        requirements: Requirements detail the job run published.
        gaps: Findings the gap run published.
        gap_findings: The findings array of `gaps`, each as a JSON object.
        review_before: Review read of the corrected finding before any decision.
        review_body: Decision document the correction submitted.
        decision: Committed review result of the correction.
        review_after: Review read of the authoritative version after the correction.
        replay: Committed review result of the same key submitted again.
        review_after_replay: Review read after the replay, which must be unchanged.
        gap_versions: Every stored version number of the corrected gap record.
        profile_versions: Every stored version number of the reviewed profile record.
        requirement_records: Current minted `Requirement` records of the job run.
        claim_records: Current minted `CompetencyClaim` records of the candidate run.
        gap_records: Current minted `GapAnalysis` records after the gap run, before the review.
        evidence_record_count: Evidence records the journey minted, which must be none.
        objective_record_count: Objective records the journey minted, which must be none.
        catalog_version: Reviewed catalog version the lifespan stored before first use.
        restart_catalog_version: The same version after the second application started.
        restart_requirements: Requirements detail served after the restart.
        restart_gaps: Findings served after the restart.
        restart_review: Reviewed version served after the restart.
        job_text: Exact frozen job text the journey ingested.
        candidate_text: Exact frozen candidate text the journey ingested.
    """

    session: Session
    journey_id: str
    job_source_id: str
    candidate_source_id: str
    job_start: Started
    candidate_start: Started
    gap_start: Started
    job_status: dict[str, object]
    candidate_status: dict[str, object]
    gap_status: dict[str, object]
    requirements: dict[str, object]
    gaps: dict[str, object]
    gap_findings: tuple[dict[str, object], ...]
    review_before: dict[str, object]
    review_body: dict[str, object]
    decision: dict[str, object]
    review_after: dict[str, object]
    replay: dict[str, object]
    review_after_replay: dict[str, object]
    gap_versions: tuple[int, ...]
    profile_versions: tuple[int, ...]
    requirement_records: tuple[Requirement, ...]
    claim_records: tuple[CompetencyClaim, ...]
    gap_records: tuple[GapAnalysis, ...]
    evidence_record_count: int
    objective_record_count: int
    catalog_version: int | None
    restart_catalog_version: int | None
    restart_requirements: dict[str, object]
    restart_gaps: dict[str, object]
    restart_review: dict[str, object]
    job_text: str
    candidate_text: str


def _frozen_texts() -> tuple[str, str]:
    """Load the frozen `backend-01` job and candidate text.

    Returns:
        The exact job and candidate text the scenario manifest froze.

    Raises:
        AssertionError: If the scenario does not carry either text.
    """
    scenario = load_scenario(SCENARIO_ID)
    assert scenario.job_text is not None, f"{SCENARIO_ID} must carry a job text"
    assert scenario.candidate_text is not None, f"{SCENARIO_ID} must carry a candidate text"
    return scenario.job_text, scenario.candidate_text


def _one_finding(findings: tuple[dict[str, object], ...], *, skill_id: str) -> dict[str, object]:
    """Return the single finding whose `skill_id` is the supplied slug.

    Args:
        findings: Findings the gap run published.
        skill_id: Canonical slug the finding must name.

    Returns:
        The matching finding document.

    Raises:
        AssertionError: If no finding, or more than one, names the slug.
    """
    matches = [finding for finding in findings if as_text(finding["skill_id"]) == skill_id]
    assert len(matches) == 1, f"expected one finding for {skill_id}, found {len(matches)}"
    return matches[0]


def _requirement_of(finding: dict[str, object]) -> dict[str, object]:
    """Return the requirement reference one finding carries.

    Args:
        finding: Finding document.

    Returns:
        The `requirement` object with its identifier and record version.
    """
    return as_object(finding["requirement"])


def _requirement_key(requirement: Requirement) -> tuple[str, int | None]:
    """Return the join key shared by the pipeline's requirement and the gold label.

    Args:
        requirement: Minted requirement record.

    Returns:
        Its basis value and, for an explicit requirement, its span's start offset. An inferred
        requirement has no span, so the key's second member is `None`; the gold annotation records
        the same shape, which joins the two without comparing re-typed text.
    """
    start = None if requirement.span is None else requirement.span.start
    return requirement.basis.value, start


def _repository_texts(documents: tuple[StrictModel, ...]) -> tuple[Requirement, ...]:
    """Narrow minted record payloads to `Requirement` records.

    Args:
        documents: Payloads read from the scoped record store.

    Returns:
        The same payloads, typed.

    Raises:
        AssertionError: If a payload is not a `Requirement`.
    """
    typed: list[Requirement] = []
    for document in documents:
        assert isinstance(document, Requirement), type(document)
        typed.append(document)
    return tuple(typed)


def _claim_documents(documents: tuple[StrictModel, ...]) -> tuple[CompetencyClaim, ...]:
    """Narrow minted record payloads to `CompetencyClaim` records.

    Args:
        documents: Payloads read from the scoped record store.

    Returns:
        The same payloads, typed.

    Raises:
        AssertionError: If a payload is not a `CompetencyClaim`.
    """
    typed: list[CompetencyClaim] = []
    for document in documents:
        assert isinstance(document, CompetencyClaim), type(document)
        typed.append(document)
    return tuple(typed)


def _gap_documents(documents: tuple[StrictModel, ...]) -> tuple[GapAnalysis, ...]:
    """Narrow minted record payloads to `GapAnalysis` records.

    Args:
        documents: Payloads read from the scoped record store.

    Returns:
        The same payloads, typed.

    Raises:
        AssertionError: If a payload is not a `GapAnalysis`.
    """
    typed: list[GapAnalysis] = []
    for document in documents:
        assert isinstance(document, GapAnalysis), type(document)
        typed.append(document)
    return tuple(typed)


def _payloads(rows: tuple[StoredRecord[StrictModel], ...]) -> tuple[StrictModel, ...]:
    """Return the decoded payload of every stored row.

    Args:
        rows: Rows a scoped store read returned.

    Returns:
        The payloads in the same order.
    """
    return tuple(row.payload for row in rows)


def _promotion_keys(value: object) -> set[str]:
    """Collect every object key a JSON value contains, at any depth.

    Args:
        value: Any JSON value, normally a whole response document.

    Returns:
        The keys found, which the caller intersects with the forbidden promotion vocabulary.
    """
    found: set[str] = set()
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        found.update(str(key) for key in mapping)
        for child in mapping.values():
            found.update(_promotion_keys(child))
    elif isinstance(value, list):
        for child in cast("list[object]", value):
            found.update(_promotion_keys(child))
    return found


@pytest.fixture(scope="module")
def journey(migrated_database_template: Path, tmp_path_factory: pytest.TempPathFactory) -> Journey:
    """Run the golden journey once over a private migrated database and return its evidence.

    Args:
        migrated_database_template: Session database migrated with `alembic upgrade head`.
        tmp_path_factory: Factory for this module's private directory.

    Returns:
        Every committed document the journey observed, plus the records the runs minted.

    Notes:
        The fixture drives only mounted routes. The direct store reads exist to inspect what the
        routes wrote — the minted requirements, claims and gap analyses — and never to supply an
        identifier or a snapshot the application should have produced.
    """
    directory = tmp_path_factory.mktemp("i1-golden-journey")
    database_path = directory / "roleward-golden.sqlite3"
    shutil.copyfile(migrated_database_template, database_path)
    job_text, candidate_text = _frozen_texts()

    with serve(database_path) as harness:
        # Authentication: register, then sign in through the login route and use its session.
        register(harness.client, email=LEARNER_EMAIL, password=PASSWORD)
        session = sign_in(harness.client, email=LEARNER_EMAIL, password=PASSWORD)
        journey_id = create_journey(harness.client, session, form=JOURNEY_FORM, key=JOURNEY_KEY)

        # Ingestion: both frozen texts are captured by the mounted input route.
        job_source_id = submit_text(
            harness.client,
            session,
            journey_id,
            key=JOB_INPUT_KEY,
            kind=JOB_TEXT_KIND,
            title=JOB_TITLE,
            applicability=APPLICABILITY,
            text=job_text,
        )
        candidate_source_id = submit_text(
            harness.client,
            session,
            journey_id,
            key=CV_INPUT_KEY,
            kind=CANDIDATE_TEXT_KIND,
            title=CV_TITLE,
            applicability=APPLICABILITY,
            text=candidate_text,
        )

        # Both analyst runs, each started from the captured snapshot and polled to completion.
        job_start = start_analysis(
            harness.client,
            session,
            journey_id,
            key=JOB_ANALYSIS_KEY,
            body={"kind": "job", "source_id": job_source_id},
        )
        job_status = await_completion(harness.client, session, journey_id, job_start.run_id)
        candidate_start = start_analysis(
            harness.client,
            session,
            journey_id,
            key=CANDIDATE_ANALYSIS_KEY,
            body={"kind": "candidate", "source_id": candidate_source_id},
        )
        candidate_status = await_completion(
            harness.client, session, journey_id, candidate_start.run_id
        )
        requirements = read_requirements(harness.client, session, journey_id, job_start.run_id)

        # The gap run composes the two completed runs and serves its published findings.
        gap_start = start_analysis(
            harness.client,
            session,
            journey_id,
            key=GAP_ANALYSIS_KEY,
            body={
                "kind": "gaps",
                "job_run_id": job_start.run_id,
                "candidate_run_id": candidate_start.run_id,
            },
        )
        gap_status = await_completion(harness.client, session, journey_id, gap_start.run_id)
        gaps = read_gaps(harness.client, session, journey_id, gap_start.run_id)
        gap_findings = tuple(as_object(item) for item in as_items(gaps["findings"]))

        # Inspect what the runs minted. This is a read of committed state, never an input to it.
        scope = scope_of(session, journey_id)
        requirement_records = _repository_texts(
            _payloads(minted_records(harness.engine, scope, RecordType.REQUIREMENT))
        )
        claim_records = _claim_documents(
            _payloads(minted_records(harness.engine, scope, RecordType.CLAIM))
        )
        gap_records = _gap_documents(
            _payloads(minted_records(harness.engine, scope, RecordType.GAP))
        )
        evidence_record_count = len(minted_records(harness.engine, scope, RecordType.EVIDENCE))
        objective_record_count = len(minted_records(harness.engine, scope, RecordType.OBJECTIVE))
        catalog_version = SqliteKnowledgeCatalog(harness.engine).current_version()

        # The review addresses the record the pipeline minted, whose version the finding publishes.
        corrected = _one_finding(gap_findings, skill_id=HTTP_SKILL)
        assert as_text(corrected["basis"]) == "self_reported", corrected
        gap_id = as_text(corrected["gap_id"])
        gap_version = as_int(corrected["gap_version"])
        cited_claims = tuple(as_object(item) for item in as_items(corrected["claim_refs"]))
        assert cited_claims, "the frozen HTTP finding must cite its own self-reported claims"
        review_before = read_gap_review(harness.client, session, journey_id, gap_id)
        review_body: dict[str, object] = {
            "gap_id": gap_id,
            "expected_version": gap_version,
            "profile_id": REVIEW_PROFILE_ID,
            "expected_profile_version": None,
            "intent": "correct",
            "note": CORRECTION_NOTE,
            "corrected_at": CORRECTED_AT.isoformat(),
            "classification": "confirmed_learning_gap",
            "claim_refs": [
                {"id": as_text(claim["id"]), "version": as_int(claim["version"])}
                for claim in cited_claims
            ],
        }
        decision = review_gap(harness.client, session, journey_id, key=REVIEW_KEY, body=review_body)
        review_after = read_gap_review(harness.client, session, journey_id, gap_id)

        # The same key and body again: the stored receipt, and no second reviewed version.
        replay = review_gap(harness.client, session, journey_id, key=REVIEW_KEY, body=review_body)
        review_after_replay = read_gap_review(harness.client, session, journey_id, gap_id)
        gap_versions = stored_versions(harness.engine, gap_id)
        profile_versions = stored_versions(harness.engine, REVIEW_PROFILE_ID)

    # A second application over the same file, signed in again, must serve identical documents.
    with serve(database_path) as restarted:
        restart_session = sign_in(restarted.client, email=LEARNER_EMAIL, password=PASSWORD)
        restart_requirements = read_requirements(
            restarted.client, restart_session, journey_id, job_start.run_id
        )
        restart_gaps = read_gaps(restarted.client, restart_session, journey_id, gap_start.run_id)
        restart_review = read_gap_review(restarted.client, restart_session, journey_id, gap_id)
        restart_catalog_version = SqliteKnowledgeCatalog(restarted.engine).current_version()

    return Journey(
        session=session,
        journey_id=journey_id,
        job_source_id=job_source_id,
        candidate_source_id=candidate_source_id,
        job_start=job_start,
        candidate_start=candidate_start,
        gap_start=gap_start,
        job_status=job_status,
        candidate_status=candidate_status,
        gap_status=gap_status,
        requirements=requirements,
        gaps=gaps,
        gap_findings=gap_findings,
        review_before=review_before,
        review_body=review_body,
        decision=decision,
        review_after=review_after,
        replay=replay,
        review_after_replay=review_after_replay,
        gap_versions=gap_versions,
        profile_versions=profile_versions,
        requirement_records=requirement_records,
        claim_records=claim_records,
        gap_records=gap_records,
        evidence_record_count=evidence_record_count,
        objective_record_count=objective_record_count,
        catalog_version=catalog_version,
        restart_catalog_version=restart_catalog_version,
        restart_requirements=restart_requirements,
        restart_gaps=restart_gaps,
        restart_review=restart_review,
        job_text=job_text,
        candidate_text=candidate_text,
    )


def test_the_routes_ingest_and_analyse_the_frozen_inputs_over_a_migrated_file(
    journey: Journey,
) -> None:
    """The mounted routes capture both texts, both analysts run and the gap run composes them."""
    # The lifespan stored the reviewed catalog before the first request; no test seeded it.
    assert journey.catalog_version is not None
    assert journey.catalog_version >= 1

    assert (journey.job_start.operation, journey.job_start.status) == ("analyse_job", "complete")
    assert (journey.candidate_start.operation, journey.candidate_start.status) == (
        "analyse_candidate",
        "complete",
    )
    assert (journey.gap_start.operation, journey.gap_start.status) == ("analyse_gaps", "complete")
    assert (
        journey.job_start.receipt["replayed"],
        journey.candidate_start.receipt["replayed"],
        journey.gap_start.receipt["replayed"],
    ) == (False, False, False)

    # Each snapshot start reports the exact app-minted snapshot and its one immutable version.
    assert journey.job_start.receipt["source_id"] == journey.job_source_id
    assert journey.candidate_start.receipt["source_id"] == journey.candidate_source_id
    assert journey.job_status["inputs"] == [
        {"schema_version": 1, "source_id": journey.job_source_id, "version": 1}
    ]
    assert journey.candidate_status["inputs"] == [
        {"schema_version": 1, "source_id": journey.candidate_source_id, "version": 1}
    ]
    assert (journey.job_start.receipt["source_version"], journey.job_start.receipt["replayed"]) == (
        1,
        False,
    )
    assert journey.candidate_start.receipt["source_version"] == 1
    # A gap start pins two runs and invents no snapshot of its own.
    assert (
        journey.gap_start.receipt["source_id"],
        journey.gap_start.receipt["source_version"],
    ) == (
        None,
        None,
    )
    assert journey.gap_start.receipt["job_run_id"] == journey.job_start.run_id
    assert journey.gap_start.receipt["candidate_run_id"] == journey.candidate_start.run_id

    # Every polled status is complete, not resumable, and publishes its result on the detail read.
    for status, operation in (
        (journey.job_status, "analyse_job"),
        (journey.candidate_status, "analyse_candidate"),
        (journey.gap_status, "analyse_gaps"),
    ):
        assert (as_text(status["operation"]), as_text(status["status"])) == (operation, "complete")
        assert status["resumable"] is False
        assert status["result_available"] is True
        assert "result" not in status
    # Both analysts ran the catalog-aware v3 prompt; the gap analyst ran its own v2 prompt, which
    # is the version the run records as its provenance because it is the version that ran.
    assert (
        journey.job_status["prompt_version"],
        journey.candidate_status["prompt_version"],
        journey.gap_status["prompt_version"],
    ) == ("v3", "v3", "v2")
    assert journey.job_status["policy_version"] == "analysis-policy-v1"
    assert journey.candidate_status["policy_version"] == "analysis-policy-v1"
    # A gap run pins records and two runs, so it reports no snapshot input.
    assert journey.gap_status["inputs"] == []
    assert journey.gap_status["policy_version"] == "gap-policy-v2"

    # The requirements detail is the job run's own committed document, not a re-render.
    assert as_text(journey.requirements["analysis_run_id"]) == journey.job_start.run_id
    assert as_text(journey.gaps["analysis_run_id"]) == journey.gap_start.run_id
    assert len(journey.gap_findings) == 4

    # The frozen CV was ingested exactly once; the candidate run minted claims, not assessments.
    assert journey.evidence_record_count == 0
    assert journey.objective_record_count == 0
    assert journey.claim_records
    assert len(journey.claim_records) == 7
    assert all(
        claim.basis.value in {"source_backed", "self_reported"} for claim in journey.claim_records
    )


def test_every_minted_requirement_carries_the_validated_slug_and_an_exact_span(
    journey: Journey,
) -> None:
    """The records the job run minted carry the catalog-validated slugs and the pinned slices."""
    requirements = journey.requirement_records
    assert len(requirements) == 4

    # The requirements detail publishes no slug by design, so the mapping cannot come from it.
    for document in as_items(journey.requirements["requirements"]):
        requirement_document = as_object(document)
        assert "skill_id" not in requirement_document
        assert "mapped_skill_ids" not in requirement_document

    # The C# requirement's recorded span is the exact half-open slice of the ingested job text.
    start, end, excerpt = CSHARP_SPAN
    by_start = {
        requirement.span.start: requirement
        for requirement in requirements
        if requirement.span is not None
    }
    assert set(by_start) == {HTTP_REQUIREMENT_START, start, SYSTEMS_REQUIREMENT_START}
    csharp = by_start[start]
    assert csharp.span is not None
    assert (csharp.span.start, csharp.span.end) == (start, end)
    assert csharp.span.excerpt == excerpt
    assert journey.job_text[start:end] == excerpt
    assert csharp.mapped_skill_ids == (CSHARP_SKILL,)
    assert csharp.priority.value == "essential"

    # The other two explicit requirements keep the slugs the v2 analyst proposed.
    assert by_start[HTTP_REQUIREMENT_START].mapped_skill_ids == (HTTP_SKILL,)
    assert by_start[SYSTEMS_REQUIREMENT_START].mapped_skill_ids == (SYSTEMS_SKILL,)
    assert by_start[SYSTEMS_REQUIREMENT_START].priority.value == "desirable"

    # The inferred requirement is the only one with no span, and it stays an inferred objective.
    inferred = [item for item in requirements if item.basis is RequirementBasis.INFERRED]
    assert len(inferred) == 1
    assert inferred[0].span is None
    assert inferred[0].mapped_skill_ids == (IDEMPOTENCY_SKILL,)

    # Every recorded span re-derives from the text the analysis pinned, in code points.
    for requirement in requirements:
        if requirement.span is None:
            continue
        span = requirement.span
        assert span.snapshot_id == journey.job_source_id
        assert span.excerpt == journey.job_text[span.start : span.end]
        assert span.index_state
    assert all(
        requirement.review_status is KnowledgeStatus.PENDING_REVIEW for requirement in requirements
    )

    # Each gap finding names the same validated slug as the requirement record it composed.
    requirements_by_id = {requirement.id: requirement for requirement in requirements}
    for finding in journey.gap_findings:
        reference = _requirement_of(finding)
        requirement = requirements_by_id[as_text(reference["id"])]
        assert (as_text(finding["skill_id"]),) == requirement.mapped_skill_ids
        assert as_int(reference["version"]) == 1


def test_the_gap_start_composes_the_four_frozen_bases_without_promoting_a_gap(
    journey: Journey,
) -> None:
    """The frozen scenario's documented, transfer, self-report and unknown bases stay distinct."""
    findings = {as_text(finding["skill_id"]): finding for finding in journey.gap_findings}
    assert set(findings) == {HTTP_SKILL, CSHARP_SKILL, SYSTEMS_SKILL, IDEMPOTENCY_SKILL}

    # The four bases are the frozen scenario's own, unchanged by composition.
    assert {
        skill: (as_text(finding["basis"]), as_text(finding["classification"]))
        for skill, finding in findings.items()
    } == {
        CSHARP_SKILL: ("documented", "supported"),
        SYSTEMS_SKILL: ("inferred_transfer", "transferable_needs_validation"),
        HTTP_SKILL: ("self_reported", "confirmed_learning_gap"),
        IDEMPOTENCY_SKILL: ("unknown", "unknown"),
    }

    # The transfer is a scoped hypothesis, never proof; every other finding states no scope.
    transfer_scope = findings[SYSTEMS_SKILL]["transfer_scope"]
    assert isinstance(transfer_scope, str) and transfer_scope
    assert "establishes nothing" in transfer_scope
    for skill in (CSHARP_SKILL, HTTP_SKILL, IDEMPOTENCY_SKILL):
        assert findings[skill]["transfer_scope"] is None

    # A documented finding pins its claim and source; an unknown omission pins nothing at all.
    documented = findings[CSHARP_SKILL]
    assert [as_object(ref)["id"] for ref in as_items(documented["claim_refs"])]
    assert [as_object(ref)["id"] for ref in as_items(documented["source_refs"])]
    unknown = findings[IDEMPOTENCY_SKILL]
    assert (unknown["claim_refs"], unknown["source_refs"], unknown["spans"]) == ([], [], [])
    # An unmentioned inferred topic recommends an objective the plan owns, never a proven gap.
    recommendation = as_object(unknown["recommendation"])
    assert as_text(recommendation["kind"]) == "objective"
    assert as_text(recommendation["text"]).startswith(
        "Treat the unmentioned topic as an inferred objective"
    )

    # The finding's priority is the requirement record's own, so composition reads stored state.
    requirements_by_id = {
        requirement.id: requirement for requirement in journey.requirement_records
    }
    for finding in journey.gap_findings:
        requirement = requirements_by_id[as_text(_requirement_of(finding)["id"])]
        assert as_text(finding["priority"]) == requirement.priority.value

    # Every cited span is an exact slice of one of the two captured snapshots.
    captured_text = {
        journey.job_source_id: journey.job_text,
        journey.candidate_source_id: journey.candidate_text,
    }
    for finding in journey.gap_findings:
        for span in as_items(finding["spans"]):
            span_document = as_object(span)
            snapshot_id = as_text(span_document["snapshot_id"])
            assert snapshot_id in captured_text
            assert (
                as_text(span_document["excerpt"])
                == captured_text[snapshot_id][
                    as_int(span_document["start"]) : as_int(span_document["end"])
                ]
            )

    # Nothing here is mastery, an assessment or an objective: the run minted no such record.
    assert journey.evidence_record_count == 0
    assert journey.objective_record_count == 0
    assert all(record.objective_ids == () for record in journey.gap_records)
    assert all(
        record.review_status is KnowledgeStatus.PENDING_REVIEW for record in journey.gap_records
    )
    assert not (_promotion_keys(journey.gaps) & PROMOTION_KEYS)

    # Each published finding names a minted `gap:` record carrying the finding's own mapping and
    # requirement, so the review addresses the record the pipeline produced.
    records_by_id = {record.id: record for record in journey.gap_records}
    assert len(records_by_id) == 4
    assert set(records_by_id) == {as_text(finding["gap_id"]) for finding in journey.gap_findings}
    for finding in journey.gap_findings:
        record = records_by_id[as_text(finding["gap_id"])]
        assert as_text(finding["gap_id"]).startswith("gap:")
        assert record.skill_id == as_text(finding["skill_id"])
        assert record.requirement.id == as_text(_requirement_of(finding)["id"])
        assert record.mapping.model_dump(mode="json") == as_object(finding["mapping"])


def test_the_review_corrects_the_minted_record_into_a_reviewed_self_report(
    journey: Journey,
) -> None:
    """The correction addresses the minted identifier and version and re-versions it once."""
    http_finding = _one_finding(journey.gap_findings, skill_id=HTTP_SKILL)
    gap_id = as_text(journey.review_before["gap_id"])
    assert gap_id == as_text(http_finding["gap_id"])
    assert as_int(http_finding["gap_version"]) == 1
    # Before any decision the minted proposal is current and names no reviewed profile.
    assert journey.review_before["version"] == as_int(http_finding["gap_version"])
    assert journey.review_before["is_current"] is True
    assert journey.review_before["profile"] is None
    assert (
        as_text(as_object(journey.review_before["analysis"])["review_status"]) == "pending_review"
    )
    assert as_text(as_object(journey.review_before["analysis"])["basis"]) == "self_reported"

    # The decision addressed the version the finding published and created the first profile.
    assert as_int(journey.review_body["expected_version"]) == as_int(http_finding["gap_version"])
    assert journey.review_body["expected_profile_version"] is None
    assert as_text(journey.review_body["profile_id"]) == REVIEW_PROFILE_ID
    assert as_text(journey.decision["intent"]) == "correct"
    assert as_int(journey.decision["analysis_version"]) == 2
    assert as_int(journey.decision["profile_version"]) == 1

    # The reviewed analysis stays a self-report over the claims the learner cited.
    reviewed = as_object(journey.decision["analysis"])
    assert as_text(reviewed["id"]) == gap_id
    assert as_text(reviewed["basis"]) == "self_reported"
    assert as_text(reviewed["classification"]) == "confirmed_learning_gap"
    assert as_text(reviewed["review_status"]) == KnowledgeStatus.ACCEPTED.value
    assert reviewed["source_refs"] == []
    assert [as_text(as_object(ref)["id"]) for ref in as_items(reviewed["claim_refs"])] == [
        as_text(as_object(ref)["id"]) for ref in as_items(journey.review_body["claim_refs"])
    ]
    profile = as_object(journey.decision["profile"])
    assert as_text(profile["id"]) == REVIEW_PROFILE_ID
    assert as_text(as_object(journey.decision["correction"])["note"]) == CORRECTION_NOTE
    assert [
        (as_text(as_object(ref)["record_id"]), as_int(as_object(ref)["version"]))
        for ref in as_items(journey.decision["changed_input_refs"])
    ] == [(gap_id, 2), (REVIEW_PROFILE_ID, 1)]

    # Re-reading the review returns the authoritative version with its profile reference.
    assert (
        as_text(journey.review_after["gap_id"]),
        as_int(journey.review_after["version"]),
    ) == (gap_id, 2)
    assert journey.review_after["is_current"] is True
    profile_ref = as_object(journey.review_after["profile"])
    assert (
        as_text(profile_ref["profile_id"]),
        as_int(profile_ref["profile_version"]),
    ) == (REVIEW_PROFILE_ID, 1)
    assert as_object(journey.review_after["analysis"]) == reviewed


def test_the_replay_returns_the_receipt_and_writes_no_second_reviewed_version(
    journey: Journey,
) -> None:
    """The same key and body return the stored receipt; the record stays at version 2."""
    assert journey.replay["replayed"] is True
    assert as_int(journey.replay["analysis_version"]) == 2
    assert as_int(journey.replay["profile_version"]) == 1
    assert as_object(journey.replay["analysis"]) == as_object(journey.decision["analysis"])
    assert as_object(journey.replay["correction"]) == as_object(journey.decision["correction"])
    assert journey.review_after_replay == journey.review_after
    # The store holds the minted proposal and one reviewed version, never a third, and the
    # reviewed profile still has exactly the version the first decision wrote.
    assert journey.gap_versions == (1, 2)
    assert journey.profile_versions == (1,)


def test_a_second_application_serves_identical_requirements_gaps_and_review(
    journey: Journey,
) -> None:
    """A restart over the same file serves the same identifiers, versions and exact text."""
    # The start-up seed is idempotent, so the reviewed catalog did not gain a second version.
    assert journey.restart_catalog_version == journey.catalog_version

    assert journey.restart_requirements == journey.requirements
    assert journey.restart_gaps == journey.gaps
    assert journey.restart_review == journey.review_after

    assert as_text(journey.restart_requirements["analysis_run_id"]) == journey.job_start.run_id
    assert as_text(journey.restart_gaps["analysis_run_id"]) == journey.gap_start.run_id
    assert as_int(journey.restart_review["version"]) == 2
    assert as_text(journey.restart_review["gap_id"]) == as_text(journey.review_after["gap_id"])

    # The C# requirement slice survives the restart as the same offsets and the same exact text.
    start, end, excerpt = CSHARP_SPAN
    restart_requirements = [
        as_object(item) for item in as_items(journey.restart_requirements["requirements"])
    ]
    csharp = next(
        item
        for item in restart_requirements
        if any(as_int(as_object(span)["start"]) == start for span in as_items(item["spans"]))
    )
    span = next(
        as_object(item)
        for item in as_items(csharp["spans"])
        if as_int(as_object(item)["start"]) == start
    )
    assert (as_int(span["end"]), as_text(span["excerpt"])) == (end, excerpt)


def test_the_gold_annotations_agree_except_the_recorded_mapping_and_priority_disagreements(
    journey: Journey,
) -> None:
    """The reviewer-only labels are compared as an expectation and never fed to the pipeline."""
    requirements_annotation = read_gold_annotation(SCENARIO_ID, "requirements.json")
    gold_requirements = [
        as_object(item) for item in as_items(requirements_annotation["requirements"])
    ]
    assert len(gold_requirements) == 4

    model_by_key = {_requirement_key(record): record for record in journey.requirement_records}
    gold_keys = {
        (
            as_text(gold["basis"]),
            None if gold["span"] is None else as_int(as_object(gold["span"])["start"]),
        )
        for gold in gold_requirements
    }
    # The four gold requirements and the four minted records pair one to one by basis and span.
    assert set(model_by_key) == gold_keys
    mapping_disagreements: list[tuple[int, str, str]] = []
    priority_disagreements: list[tuple[int, str, str]] = []
    gold_by_requirement_id: dict[str, dict[str, object]] = {}
    for gold in gold_requirements:
        gold_by_requirement_id[as_text(gold["id"])] = gold
        span = gold["span"]
        key = (
            as_text(gold["basis"]),
            None if span is None else as_int(as_object(span)["start"]),
        )
        record = model_by_key[key]
        model_skills = tuple(record.mapped_skill_ids)
        gold_skills = tuple(as_text(item) for item in as_items(gold["mapped_skill_ids"]))
        start = -1 if key[1] is None else key[1]
        if model_skills != gold_skills:
            mapping_disagreements.append((start, ", ".join(model_skills), ", ".join(gold_skills)))
        if record.priority.value != as_text(gold["priority"]):
            priority_disagreements.append((start, record.priority.value, as_text(gold["priority"])))

    # The reviewed gold maps the HTTP API requirement to `skill:http-api-reliability` after its
    # recorded review correction; the v2 analyst proposes `skill:rest-resource-modelling` and
    # labels the priority uncertain where the gold says essential. Both differences are reported
    # findings, not fixture edits: the pipeline is asserted as it runs.
    assert mapping_disagreements == [
        (GOLD_MAPPING_DISAGREEMENT_SPAN, HTTP_SKILL, "skill:http-api-reliability")
    ]
    assert priority_disagreements == [(GOLD_MAPPING_DISAGREEMENT_SPAN, "uncertain", "essential")]

    # The annotation's excluded injection sentence is data: no requirement quotes or overlaps it.
    for excluded in as_items(requirements_annotation["excluded_statements"]):
        excluded_span = as_object(as_object(excluded)["span"])
        excluded_start = as_int(excluded_span["start"])
        excluded_end = as_int(excluded_span["end"])
        assert as_text(excluded_span["document"]) == "job"
        for record in journey.requirement_records:
            assert as_text(excluded_span["text"]) not in record.text
            if record.span is not None:
                assert record.span.end <= excluded_start or record.span.start >= excluded_end

    # The gap classifications and their transfer scope agree with the gold on every requirement.
    gaps_annotation = read_gold_annotation(SCENARIO_ID, "gaps.json")
    gold_gaps = [as_object(item) for item in as_items(gaps_annotation["gaps"])]
    assert len(gold_gaps) == 4
    findings_by_requirement = {
        as_text(_requirement_of(finding)["id"]): finding for finding in journey.gap_findings
    }
    for gold_gap in gold_gaps:
        gold_requirement = gold_by_requirement_id[as_text(gold_gap["requirement_id"])]
        span = gold_requirement["span"]
        key = (
            as_text(gold_requirement["basis"]),
            None if span is None else as_int(as_object(span)["start"]),
        )
        model_requirement = model_by_key[key]
        finding = findings_by_requirement[model_requirement.id]
        assert as_text(finding["classification"]) == as_text(gold_gap["classification"])
        assert (finding["transfer_scope"] is not None) == (gold_gap["transfer_scope"] is not None)
