"""I3.01: the immutable source-pack lifecycle over the seed objective corpus.

Every test proves one clause of the card:

* an adequate library pack is `ready` and is published without calling the research adapter at all;
* a second preparation of the same request reuses the stored pack version, whatever its status, so
  a limited or blocked pack is not researched again on every page load; only the learner's explicit
  `research_again` writes another version, and a changed exclusion or objective version is a new
  request rather than a silent reuse;
* a missing facet publishes `limited` with its label and a reason, and a scope with no usable
  evidence publishes `blocked`, without inventing a passage to look complete;
* a refresh writes a new pack version and leaves the old one readable and citable;
* an exclusion keeps the source out of the pack and out of retrieval while the historical citation
  stays addressable with an honest unavailable state;
* the research request holds exactly the public objective, rubric, facet, domain and budget fields;
* the committed fixture adapter answers from the frozen X.07 corpus: a pack over covered facets is
  `ready`, an uncovered facet stays `limited` with its label, only permitted exact-text sources are
  proposed and indexed, and a fixture run opens no socket;
* `METADATA_ONLY`, unreadable and hash-mismatched sources keep their metadata and contribute no
  excerpt, and every evaluated source records authority, relevance, applicable technology, access
  state and permitted reuse;
* a committed scenario snapshot, whose recorded content hash carries the registry's `sha256:`
  prefix, captures and indexes through the same path as a corpus source: the store normalises the
  recorded digest to the engine form, a tampered text is still refused by verification, and an
  identical re-capture and re-index reproduces the same passages, hashes and boundaries.

The data is the reviewed X.07 corpus under `evaluations/scenarios/i2-i4`, plus the frozen
`backend-01` scenario for the committed-snapshot capture proof: its objectives, its snapshots and
its synthetic source documents. Nothing here fetches, calls a model, reads a credential or opens a
socket; the network guard from `tests/conftest.py` stays in force. Databases are real migrated files
copied from the session template, so the record store, the passage index and the notebook read run
under the same WAL, foreign-key and FTS5 settings as the demo deployment. Timestamps and identifiers
are fixed, so a rerun cannot change a stored value.
"""

from __future__ import annotations

import hashlib
import inspect
import sys
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final

import pytest
from sqlalchemy import Engine, insert, select

from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    NOTEBOOKS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.dev.fixtures import CorpusPack, ScenarioInputs, load_scenario, research_corpus
from roleward.engine.contracts.enums import CoverageState, ErrorCode
from roleward.engine.contracts.ids import ActivityId
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    LessonSourcePack,
    LessonSourcePackStatus,
    ResearchBudget,
    ResearchErrorState,
    SourceAuthority,
    SourceEvaluationDecision,
    unknown_usage,
)
from roleward.engine.contracts.planning import LearningObjective, Rubric, RubricCriterion
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CONTENT_HASH_PREFIX,
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    normalise_content_hash,
    normalise_source_text,
)
from roleward.engine.library.citations import validate_citation
from roleward.engine.ports.passages import PassageQuery, plan_passages
from roleward.engine.ports.store import CapturedSourceRecord, RecordType
from roleward.engine.runtime import notebook as pack
from roleward.engine.runtime.errors import ProviderFailure, ValidationFailure
from roleward.engine.runtime.input_text import NormalisedText, verify_text_hash

#: The scenario directory X.07 seeds, and the two objectives these tests prepare.
SCENARIO_ID: Final[str] = "i2-i4"

#: The frozen I1 golden scenario: its signed-off snapshot and passages are committed fixture data.
GOLDEN_SCENARIO_ID: Final[str] = "backend-01"
API_OBJECTIVE: Final[str] = "objective:api-reliability-under-retry"
IDEMPOTENCY_OBJECTIVE: Final[str] = "objective:request-idempotency"

#: Synthetic principals and records. Every identifier is a literal, so no test reads a clock.
OWNER: Final[str] = "owner:i3-pack"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000a1"
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000000b1"
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-0000000000c1"
RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000d1"
SECOND_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000d2"

#: The one instant every stored row is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The three API reliability notes, one per derived facet of that objective.
RETRY_NOTE: Final[str] = "api-retry-jitter"
DEADLINE_NOTE: Final[str] = "api-request-deadline"
BREAKER_NOTE: Final[str] = "api-circuit-breaker"

#: The two idempotency notes used where the exact facet mapping is not the point.
KEY_NOTE: Final[str] = "idempotency-request-key"
OUTCOME_NOTE: Final[str] = "idempotency-outcome-replay"

#: One idempotency criterion no seeded note covers, so the pack that derives it stays `limited`.
UNCOVERED_IDEMPOTENCY_CRITERION: Final[str] = (
    "Explains how two instances agree that only one of them runs the handler for one key, for "
    "example a unique constraint or a serialised transaction."
)

#: The derived facet label of the circuit-breaker criterion in the API objective.
BREAKER_FACET: Final[str] = "a circuit breaker fails fast"

#: The derived facet labels of the remaining API criteria, used by the scripted research adapter.
DEADLINE_FACET: Final[str] = "one absolute deadline through every retry"
OUTCOME_FACET: Final[str] = "the stored outcome commits in the same transaction as the effect"


@pytest.fixture(scope="module")
def scenario() -> ScenarioInputs:
    """Load the reviewed seed corpus through the read-only fixture loader.

    Returns:
        The verified `i2-i4` scenario inputs, whose corpus, snapshots and source texts are the
        bytes the fixture manifests froze.
    """
    return load_scenario(SCENARIO_ID)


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
def scope(engine: Engine) -> Scope:
    """Seed one owner and one journey and return the journey-scoped authorisation.

    Args:
        engine: This test's engine.

    Returns:
        The scope every operation and adapter call takes first.
    """
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic I3 source-pack journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=FIXED_TIMESTAMP,
                version=1,
            )
        )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def library(engine: Engine) -> SqliteNotebookLibrary:
    """Build the source-pack library adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the pack operation reads sources, packs and notebook exclusions through.
    """
    return SqliteNotebookLibrary(engine)


@pytest.fixture()
def index(engine: Engine) -> SqlitePassageIndex:
    """Build the passage index adapter with a pinned clock and identifier factory.

    Args:
        engine: This test's engine.

    Returns:
        An index whose rows and identifiers are reproducible across runs.
    """
    return SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)


def _corpus_pack(scenario: ScenarioInputs, objective_id: str) -> CorpusPack:
    """Return one reviewed objective pack of the seed corpus.

    Args:
        scenario: Loaded scenario inputs.
        objective_id: Objective identifier the corpus must declare.

    Returns:
        The corpus entry holding the objective and its hand-reviewed pack.

    Raises:
        AssertionError: If the scenario carries no corpus or the objective is absent, which would
            make the fixture contract this module depends on untrue.
    """
    corpus = scenario.corpus
    assert corpus is not None, "the i2-i4 scenario carries its objective corpus"
    for entry in corpus.packs:
        if entry.objective.id == objective_id:
            return entry
    raise AssertionError(f"the seed corpus declares {objective_id}")


def _rubric(
    activity_id: ActivityId,
    statements: Sequence[str],
    *,
    rubric_id: str = "rubric:i3-pack-fixture",
) -> Rubric:
    """Build one frozen rubric whose criteria are the supplied public statements.

    Args:
        activity_id: Activity the rubric judges.
        statements: Criterion statements, one per criterion.
        rubric_id: Canonical `rubric:<slug>` identifier of the rubric.

    Returns:
        A rubric whose observable evidence restates each statement, so no criterion is unjudgeable.
    """
    criteria = tuple(
        RubricCriterion(
            id=f"rubric:criterion-{index}",
            statement=statement,
            observable_evidence=statement,
            required=True,
            critical=False,
        )
        for index, statement in enumerate(statements, start=1)
    )
    return Rubric(id=rubric_id, activity_id=activity_id, version="1", criteria=criteria)


def _request(
    entry: CorpusPack,
    *,
    rubric: Rubric | None = None,
    domain_hints: tuple[str, ...] = ("backend",),
    budget: ResearchBudget | None = None,
    objective: LearningObjective | None = None,
    research_again: bool = False,
) -> pack.PackPreparationRequest:
    """Build one preparation request for a corpus objective.

    Args:
        entry: Corpus pack whose objective and activity are prepared.
        rubric: Optional frozen rubric that adds its criteria as facets.
        domain_hints: Public domain hints for a research run.
        budget: Research budget; the contract default when omitted.
        objective: Objective to prepare, or the corpus entry's own one when omitted.
        research_again: Whether the request asks for research instead of a reuse.

    Returns:
        The request the runtime operation accepts.
    """
    return pack.PackPreparationRequest(
        plan_id=PLAN,
        plan_version=1,
        activity_id=entry.pack.activity_id,
        objective=entry.objective if objective is None else objective,
        rubric=rubric,
        domain_hints=domain_hints,
        budget=ResearchBudget() if budget is None else budget,
        research_again=research_again,
    )


def _snapshot_for(scenario: ScenarioInputs, stem: str) -> SourceSnapshot:
    """Return the corpus snapshot captured from one source document.

    Args:
        scenario: Loaded scenario inputs.
        stem: Source file name without its `.md` suffix.

    Returns:
        The snapshot whose locator names that source file.

    Raises:
        AssertionError: If the corpus has no snapshot for the document.
    """
    suffix = f"{stem}.md"
    for snapshot in scenario.snapshots:
        if snapshot.locator.replace("\\", "/").endswith(f"/{suffix}"):
            return snapshot
    raise AssertionError(f"the citation manifest captures {suffix}")


def _corpus_text(scenario: ScenarioInputs, stem: str) -> str:
    """Return one source document exactly as the fixture loader decoded it.

    Args:
        scenario: Loaded scenario inputs.
        stem: Source file name without its `.md` suffix.

    Returns:
        The normalised document text.
    """
    return normalise_source_text(scenario.sources[stem])


def _captured(
    scenario: ScenarioInputs, stem: str, *, text: str | None = None
) -> CapturedSourceRecord:
    """Build the captured source document a corpus snapshot stores.

    The snapshot is exactly the one the corpus recorded, including the registry's `sha256:<hex>`
    content hash: the capture path normalises that display form to the engine's bare digest, so no
    helper and no fixture byte is rewritten here.

    Args:
        scenario: Loaded scenario inputs.
        stem: Source file name without its `.md` suffix.
        text: Exact text to store, or `None` for the document the corpus ships.

    Returns:
        The recorded snapshot beside the exact text, so the store and the passage index can both
        verify it after capture.
    """
    stored_text = _corpus_text(scenario, stem) if text is None else normalise_source_text(text)
    return CapturedSourceRecord(snapshot=_snapshot_for(scenario, stem), text=stored_text)


def _source_text_for(scenario: ScenarioInputs, snapshot: SourceSnapshot) -> str:
    """Return the exact text of the source document one recorded snapshot captured.

    Args:
        scenario: Loaded scenario inputs.
        snapshot: Snapshot whose locator names the source document.

    Returns:
        The normalised document text the loader verified.

    Raises:
        AssertionError: If the loader typed no source document for the snapshot's locator.
    """
    stem = PurePosixPath(snapshot.locator.replace("\\", "/")).stem
    text = scenario.sources.get(stem)
    assert text is not None, f"the scenario carries sources/{stem}.md"
    return normalise_source_text(text)


def _frozen_passage_for(scenario: ScenarioInputs, snapshot: SourceSnapshot) -> SourceSpan:
    """Return one committed passage the scenario's citation manifest recorded.

    Args:
        scenario: Loaded scenario inputs.
        snapshot: Snapshot whose committed passage is wanted.

    Returns:
        The first passage recorded for that snapshot.

    Raises:
        AssertionError: If the citation manifest recorded no passage of the snapshot.
    """
    for passage in scenario.passages.values():
        if passage.snapshot_id == snapshot.id:
            return passage
    raise AssertionError(f"the citation manifest records a passage of {snapshot.id}")


def _library_sources(
    library: SqliteNotebookLibrary, scope: Scope
) -> dict[str, CapturedSourceRecord]:
    """Return the captured sources of one scope as the notebook library reads them.

    Args:
        library: Notebook storage to read.
        scope: Owner and journey the sources are scoped to.

    Returns:
        The stored documents keyed by snapshot identifier; the store has re-verified each hash.
    """
    return {record.snapshot.id: record for record in library.source_records(scope)}


def _seed_sources(
    library: SqliteNotebookLibrary,
    scope: Scope,
    scenario: ScenarioInputs,
    stems: Sequence[str],
) -> tuple[SourceSnapshot, ...]:
    """Capture one source per source document through the real notebook library.

    Args:
        library: Notebook storage the sources are captured through.
        scope: Owner and journey the sources belong to.
        scenario: Loaded scenario inputs.
        stems: Source documents to capture.

    Returns:
        The corpus snapshots that were captured, in the order the stems were given. Their recorded
        content hash is the registry form; the stored rows carry the engine form the index verifies.
    """
    snapshots: list[SourceSnapshot] = []
    for stem in stems:
        record = _captured(scenario, stem)
        library.store_source(scope, record, created_at=FIXED_TIME)
        snapshots.append(record.snapshot)
    return tuple(snapshots)


def _seed_notebook(engine: Engine, *, excluded: Sequence[str]) -> None:
    """Insert the one notebook row of the journey with the supplied exclusions.

    Args:
        engine: This test's engine.
        excluded: Snapshots the learner excluded. I3.03 owns the revision that writes this row; this
            test writes the projection directly because pack preparation only reads exclusions.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(NOTEBOOKS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                plan_id=PLAN,
                plan_version=1,
                selected_snapshot_ids=[],
                excluded_snapshot_ids=list(excluded),
                active_packs=[],
                note_ids=[],
                version=1,
                updated_at=FIXED_TIMESTAMP,
            )
        )


def _pack_rows(engine: Engine) -> tuple[str, ...]:
    """Return every stored pack row version in the database, newest first.

    Args:
        engine: This test's engine.

    Returns:
        `record_id@version` strings, so a test can prove how many versions exist without trusting
        the adapter's listing.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            select(RECORDS.c.record_id, RECORDS.c.version)
            .where(RECORDS.c.record_type == RecordType.PACK.value)
            .order_by(RECORDS.c.record_id, RECORDS.c.version.desc())
        ).all()
    return tuple(f"{row[0]}@{row[1]}" for row in rows)


def _stored_pack(engine: Engine, scope: Scope, pack_id: str, version: int) -> LessonSourcePack:
    """Read one exact pack version through the record store.

    Args:
        engine: This test's engine.
        scope: Owner and journey the pack is scoped to.
        pack_id: `pack:<uuid7>` identifier to read.
        version: Exact version to read.

    Returns:
        The stored pack payload, hash-verified by the store.
    """
    stored = SqliteRecordStore(engine).read(scope, pack_id, version)
    payload = stored.payload
    assert isinstance(payload, LessonSourcePack)
    return payload


def _prepare(
    scope: Scope,
    request: pack.PackPreparationRequest,
    *,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    research: pack.PackResearch,
    run_id: str = RUN_ID,
) -> pack.SourcePackPreparation:
    """Call the operation with fixed identifiers and a fixed clock.

    Args:
        scope: Journey-scoped authorisation.
        request: Preparation request.
        library: Source-pack storage adapter.
        index: Derived passage index.
        research: Research adapter the operation may call.
        run_id: Identifier the run authority returns when research runs.

    Returns:
        The preparation result.
    """
    return pack.prepare_source_pack(
        scope,
        request,
        library=library,
        index=index,
        research=research,
        clock=lambda: FIXED_TIME,
        new_pack_id=lambda: PACK_ID,
        new_run_id=lambda: run_id,
    )


@dataclass(frozen=True, slots=True)
class _Offering:
    """One candidate a scripted research adapter offers for one facet label.

    Attributes:
        snapshot: Corpus snapshot the candidate proposes.
        text: Exact text the adapter supplies, or `None`.
        authority: Authority tier the adapter assessed.
        facets: Facet labels the candidate answers.
        technologies: Applicable canonical technologies.
    """

    snapshot: SourceSnapshot
    text: str | None
    authority: SourceAuthority
    facets: tuple[str, ...]
    technologies: tuple[str, ...] = ()


class _ScriptedResearch:
    """Deterministic research adapter that answers from supplied offerings.

    It records every request, so a test can prove the operation did not call it at all or that it
    called it with the unresolved facet labels only.
    """

    def __init__(self, offerings: Mapping[str, Sequence[_Offering]] | None = None) -> None:
        """Store the offerings keyed by facet label.

        Args:
            offerings: Candidate offerings per facet label. An absent label yields no candidate.
        """
        self._offerings = {} if offerings is None else dict(offerings)
        self.requests: list[pack.PackResearchRequest] = []

    def research(self, request: pack.PackResearchRequest) -> pack.PackResearchResult:
        """Answer one request with the offerings of every requested facet label.

        Args:
            request: Public request the operation built.

        Returns:
            The candidate sources, each once, with fixture provider provenance and unknown usage.
        """
        self.requests.append(request)
        by_identity: dict[str, pack.ResearchCandidate] = {}
        for label in request.facet_labels:
            for offering in self._offerings.get(label, ()):
                existing = by_identity.get(offering.snapshot.id)
                facets = () if existing is None else existing.matched_facets
                merged = tuple(dict.fromkeys((*facets, *offering.facets)))
                by_identity[offering.snapshot.id] = pack.ResearchCandidate(
                    snapshot=offering.snapshot,
                    text=offering.text,
                    authority=offering.authority,
                    matched_facets=merged,
                    applicable_technology_ids=offering.technologies,
                )
        return pack.PackResearchResult(
            sources=tuple(by_identity.values()),
            provider="fixture:i2-i4-seed-corpus",
            usage=unknown_usage(),
        )


class _FailingResearch:
    """Research adapter that raises one typed provider failure and records the request."""

    def __init__(self) -> None:
        """Initialise an empty request log."""
        self.requests: list[pack.PackResearchRequest] = []

    def research(self, request: pack.PackResearchRequest) -> pack.PackResearchResult:
        """Refuse the request with a typed provider failure.

        Args:
            request: Public request the operation built.

        Raises:
            ProviderFailure: Always, with `PROVIDER_UNAVAILABLE`.
        """
        self.requests.append(request)
        raise ProviderFailure(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "the synthetic research provider is unavailable",
            retryable=True,
        )


class _NeverCalledResearch:
    """Research adapter that fails the test if the operation calls it."""

    def __init__(self) -> None:
        """Initialise a zero call count."""
        self.calls = 0

    def research(self, request: pack.PackResearchRequest) -> pack.PackResearchResult:
        """Report that the adequate pack must not research.

        Args:
            request: Public request the operation should not have built.

        Raises:
            AssertionError: Always; an adequate pack must not call the adapter.
        """
        self.calls += 1
        raise AssertionError(
            f"an adequate pack must not research {len(request.facet_labels)} facets"
        )


def _offering(
    scenario: ScenarioInputs,
    stem: str,
    facets: Sequence[str],
    *,
    text: str | None = None,
    authority: SourceAuthority = SourceAuthority.PRIMARY,
    access: SourceAccessState = SourceAccessState.AVAILABLE,
    reuse: SourceReusePolicy = SourceReusePolicy.PERMITTED,
    content_hash: str | None = None,
    technologies: Sequence[str] = (),
) -> _Offering:
    """Build one scripted research offering from a corpus document.

    Args:
        scenario: Loaded scenario inputs.
        stem: Source document the candidate comes from.
        facets: Facet labels the candidate answers.
        text: Text the adapter supplies, or `None` for the document the corpus ships.
        authority: Authority tier to propose.
        access: Access state to propose.
        reuse: Reuse policy to propose.
        content_hash: Content hash to propose instead of the snapshot's recorded one; the runtime
            normalises it to the engine's bare hexadecimal form before comparing it with the text.
        technologies: Applicable canonical technologies.

    Returns:
        The offering a scripted adapter returns.
    """
    stored_text = _corpus_text(scenario, stem) if text is None else text
    recorded = _snapshot_for(scenario, stem)
    snapshot = recorded.model_copy(
        update={
            "access_state": access,
            "reuse_policy": reuse,
            "content_hash": recorded.content_hash if content_hash is None else content_hash,
        }
    )
    return _Offering(
        snapshot=snapshot,
        text=stored_text,
        authority=authority,
        facets=tuple(facets),
        technologies=tuple(technologies),
    )


def _facet_labels(preparation: pack.SourcePackPreparation) -> tuple[str, ...]:
    """Return the derived facet labels of one preparation, in order.

    Args:
        preparation: Preparation result.

    Returns:
        The labels the pack's coverage reports.
    """
    return tuple(entry.facet for entry in preparation.pack.coverage.facets)


def _coverage_status(preparation: pack.SourcePackPreparation, label: str) -> CoverageState:
    """Return the coverage status of one derived facet.

    Args:
        preparation: Preparation result.
        label: Facet label to look up.

    Returns:
        The status the pack reported for that facet.
    """
    for entry in preparation.pack.coverage.facets:
        if entry.facet == label:
            return entry.status
    raise AssertionError(f"the pack reports facet {label!r}")


def _records(engine: Engine, scope: Scope) -> tuple[CapturedSourceRecord, ...]:
    """Return every captured source document in one scope.

    Args:
        engine: This test's engine.
        scope: Owner and journey the sources belong to.

    Returns:
        The stored captured sources.
    """
    stored = SqliteRecordStore(engine).list(scope, RecordType.SOURCE)
    records: list[CapturedSourceRecord] = []
    for record in stored:
        payload = record.payload
        assert isinstance(payload, CapturedSourceRecord)
        records.append(payload)
    return tuple(records)


def _citation_for_source(
    preparation: pack.SourcePackPreparation,
    engine: Engine,
    index: SqlitePassageIndex,
    scope: Scope,
    source_id: str,
) -> tuple[Citation, SourceSpan, str]:
    """Build a citation to the first indexed passage of one selected source.

    Args:
        preparation: Preparation whose pack version is cited.
        engine: This test's engine, read for the authoritative source text.
        index: Derived passage index the passage is read from.
        scope: Journey-scoped authorisation.
        source_id: Snapshot whose passage is cited.

    Returns:
        The citation, the validated span it names and its claim text.

    Raises:
        AssertionError: If the pack cites no passage of that source.
    """
    for entry in preparation.pack.coverage.facets:
        for passage_id in entry.passage_ids:
            passage = index.read(scope, passage_id)
            if passage.source_id != source_id:
                continue
            stored = SqliteRecordStore(engine).read(scope, source_id).payload
            assert isinstance(stored, CapturedSourceRecord)
            span = SourceSpan.build(
                snapshot_id=passage.source_id,
                normalised_text=stored.text,
                start=passage.span_start,
                end=passage.span_end,
                index_state="indexed",
                locator=passage.locator,
            )
            claim = "The source states this passage in its own words."
            return (
                Citation(
                    pack_id=preparation.pack.id,
                    pack_version=preparation.pack.version,
                    snapshot_id=passage.source_id,
                    span_id=passage.passage_id,
                    claim_start=0,
                    claim_end=len(claim),
                    display_locator=passage.locator,
                    validation=CitationValidationState.VALIDATED,
                ),
                span,
                claim,
            )
    raise AssertionError(f"the pack cites at least one passage of {source_id}")


def test_facets_derive_from_the_objective_and_rubric(scenario: ScenarioInputs) -> None:
    """Prove facets come from the objective criteria and the rubric, deterministically."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    objective_facets = pack.derive_coverage_facets(entry.objective, None)

    assert tuple(facet.label for facet in objective_facets) == (
        "a retry delay needs jitter",
        "one absolute deadline through every retry",
        "a circuit breaker fails fast",
    )
    assert all(facet.terms for facet in objective_facets)
    extra = (
        "Explains how two instances agree that only one of them runs the handler for one key, "
        "for example a unique constraint or a serialised transaction."
    )
    rubric = _rubric(entry.pack.activity_id, (*entry.objective.evidence_criteria, extra))
    with_rubric = pack.derive_coverage_facets(entry.objective, rubric)

    assert len(with_rubric) == 4
    assert with_rubric[:3] == objective_facets
    assert with_rubric[3].label.startswith("two instances agree")
    assert with_rubric[3].terms
    assert with_rubric == pack.derive_coverage_facets(entry.objective, rubric)


def test_adequate_library_pack_is_published_ready_without_research(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove that full library coverage publishes `ready` and never calls the research adapter."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, entry.objective.evidence_criteria)
    stored = _seed_sources(library, scope, scenario, (RETRY_NOTE, DEADLINE_NOTE, BREAKER_NOTE))
    research = _NeverCalledResearch()

    preparation = _prepare(
        scope,
        _request(entry, rubric=rubric),
        library=library,
        index=index,
        research=research,
    )

    assert research.calls == 0
    assert preparation.researched is False
    assert preparation.research_run is None
    assert preparation.pack.research_run_ids == ()
    assert preparation.pack.status is LessonSourcePackStatus.READY
    assert preparation.pack.unresolved_facets == ()
    assert preparation.pack.reasons == ()
    assert preparation.pack.explanation is None
    assert preparation.reused is False
    assert len(preparation.pack.coverage.facets) == 3
    assert all(facet.status is CoverageState.COVERED for facet in preparation.pack.coverage.facets)
    assert set(preparation.pack.selected_snapshot_ids) == {snapshot.id for snapshot in stored}
    # Every cited passage is a stored passage of a selected snapshot: nothing was invented.
    for facet in preparation.pack.coverage.facets:
        for passage_id in facet.passage_ids:
            passage = index.read(scope, passage_id)
            assert passage.source_id in preparation.pack.selected_snapshot_ids
            assert passage.text


def test_second_preparation_reuses_the_adequate_pack_version(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove that an unchanged adequate selection is reused rather than versioned again."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, entry.objective.evidence_criteria)
    _seed_sources(library, scope, scenario, (RETRY_NOTE, DEADLINE_NOTE, BREAKER_NOTE))
    request = _request(entry, rubric=rubric)

    first = _prepare(scope, request, library=library, index=index, research=_NeverCalledResearch())
    second = _prepare(scope, request, library=library, index=index, research=_NeverCalledResearch())

    assert first.pack.version == 1
    assert second.reused is True
    assert second.pack.version == 1
    assert second.pack.id == first.pack.id
    assert second.researched is False
    assert _pack_rows(engine) == (f"{PACK_ID}@1",)


def test_a_second_identical_preparation_reuses_a_limited_pack(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a limited pack is reused unchanged, because the same request deserves one answer."""
    entry = _corpus_pack(scenario, IDEMPOTENCY_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, (UNCOVERED_IDEMPOTENCY_CRITERION,))
    _seed_sources(library, scope, scenario, (KEY_NOTE, OUTCOME_NOTE))
    request = _request(entry, rubric=rubric)
    research = _ScriptedResearch()

    first = _prepare(scope, request, library=library, index=index, research=research)

    assert first.pack.status is LessonSourcePackStatus.LIMITED
    assert first.researched is True
    assert first.pack.research_run_ids == (RUN_ID,)
    assert first.pack.unresolved_facets
    assert len(research.requests) == 1

    # A reload prepares the same request again: no second version, no research request, no budget.
    second = _prepare(scope, request, library=library, index=index, research=_NeverCalledResearch())

    assert second.reused is True
    assert second.researched is False
    assert second.research_run is None
    assert second.pack == first.pack
    assert second.pack.version == 1
    assert second.pack.status is LessonSourcePackStatus.LIMITED
    assert second.pack.unresolved_facets == first.pack.unresolved_facets
    assert second.pack.research_run_ids == (RUN_ID,)
    assert second.facets == first.facets
    assert _pack_rows(engine) == (f"{PACK_ID}@1",)


def test_a_second_identical_preparation_reuses_a_blocked_pack(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a blocked pack is reused unchanged instead of searching an empty library again."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    request = _request(entry)
    research = _ScriptedResearch()

    first = _prepare(scope, request, library=library, index=index, research=research)

    assert first.pack.status is LessonSourcePackStatus.BLOCKED
    assert first.researched is True
    assert len(research.requests) == 1

    second = _prepare(scope, request, library=library, index=index, research=_NeverCalledResearch())

    assert second.reused is True
    assert second.researched is False
    assert second.research_run is None
    assert second.pack == first.pack
    assert second.pack.selected_snapshot_ids == ()
    assert _pack_rows(engine) == (f"{PACK_ID}@1",)


def test_research_again_writes_a_new_version_and_records_the_run(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove the learner's explicit research-again skips reuse and commits a documented run."""
    entry = _corpus_pack(scenario, IDEMPOTENCY_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, (UNCOVERED_IDEMPOTENCY_CRITERION,))
    _seed_sources(library, scope, scenario, (KEY_NOTE, OUTCOME_NOTE))

    first = _prepare(
        scope,
        _request(entry, rubric=rubric),
        library=library,
        index=index,
        research=_ScriptedResearch(),
    )

    assert first.pack.status is LessonSourcePackStatus.LIMITED
    research = _ScriptedResearch()
    second = _prepare(
        scope,
        _request(entry, rubric=rubric, research_again=True),
        library=library,
        index=index,
        research=research,
        run_id=SECOND_RUN_ID,
    )

    assert second.reused is False
    assert second.researched is True
    assert second.research_run is not None
    assert second.research_run.id == SECOND_RUN_ID
    assert second.pack.id == first.pack.id
    assert second.pack.version == first.pack.version + 1
    assert second.pack.research_run_ids == (SECOND_RUN_ID,)
    assert research.requests, "a forced preparation spends one bounded public research request"
    assert _pack_rows(engine) == (f"{PACK_ID}@2", f"{PACK_ID}@1")


def test_a_changed_objective_version_refreshes_a_reused_limited_pack(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a moved objective version is a new request, never a silent reuse of the old pack."""
    entry = _corpus_pack(scenario, IDEMPOTENCY_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, (UNCOVERED_IDEMPOTENCY_CRITERION,))
    _seed_sources(library, scope, scenario, (KEY_NOTE, OUTCOME_NOTE))

    first = _prepare(
        scope,
        _request(entry, rubric=rubric),
        library=library,
        index=index,
        research=_ScriptedResearch(),
    )
    reused = _prepare(
        scope,
        _request(entry, rubric=rubric),
        library=library,
        index=index,
        research=_NeverCalledResearch(),
    )

    assert reused.reused is True
    assert reused.pack.version == 1

    moved = _request(
        entry,
        rubric=rubric,
        objective=entry.objective.model_copy(update={"version": entry.objective.version + 1}),
    )
    refreshed = _prepare(
        scope,
        moved,
        library=library,
        index=index,
        research=_ScriptedResearch(),
        run_id=SECOND_RUN_ID,
    )

    assert refreshed.reused is False
    assert refreshed.pack.id == first.pack.id
    assert refreshed.pack.version == first.pack.version + 1
    assert refreshed.pack.objective_version == entry.objective.version + 1
    assert _pack_rows(engine) == (f"{PACK_ID}@2", f"{PACK_ID}@1")


def test_missing_facet_publishes_limited_with_its_reason(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a facet no passage covers stays named, reasoned about and unresolved."""
    entry = _corpus_pack(scenario, IDEMPOTENCY_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, (UNCOVERED_IDEMPOTENCY_CRITERION,))
    _seed_sources(library, scope, scenario, (KEY_NOTE, OUTCOME_NOTE))
    research = _ScriptedResearch()

    preparation = _prepare(
        scope, _request(entry, rubric=rubric), library=library, index=index, research=research
    )

    unresolved = tuple(
        entry.facet
        for entry in preparation.pack.coverage.facets
        if entry.status is not CoverageState.COVERED
    )
    assert preparation.pack.status is LessonSourcePackStatus.LIMITED
    assert preparation.pack.unresolved_facets == unresolved
    assert unresolved
    assert all(
        any(reason.endswith(label) for reason in preparation.pack.reasons) for label in unresolved
    )
    assert preparation.pack.explanation is not None
    assert "limited" in preparation.pack.explanation
    assert research.requests, "an unresolved facet makes one bounded research request"
    assert set(research.requests[0].facet_labels) <= set(unresolved)
    assert preparation.researched is True
    assert preparation.research_run is not None
    assert preparation.pack.research_run_ids == (preparation.research_run.id,)
    assert preparation.research_run.coverage_before is not None
    assert preparation.research_run.coverage_after == preparation.pack.coverage
    # The remaining cited passages are real stored passages of selected snapshots.
    for facet in preparation.pack.coverage.facets:
        for passage_id in facet.passage_ids:
            passage = index.read(scope, passage_id)
            assert passage.source_id in preparation.pack.selected_snapshot_ids


def test_no_usable_evidence_publishes_blocked(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove that an empty library and empty research publish `blocked`, never invented evidence."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    research = _ScriptedResearch()

    preparation = _prepare(scope, _request(entry), library=library, index=index, research=research)

    assert preparation.pack.status is LessonSourcePackStatus.BLOCKED
    assert preparation.pack.selected_snapshot_ids == ()
    assert preparation.pack.unresolved_facets == _facet_labels(preparation)
    assert preparation.pack.explanation is not None
    assert "blocked" in preparation.pack.explanation
    assert preparation.pack.reasons
    assert all(facet.passage_ids == () for facet in preparation.pack.coverage.facets)
    assert research.requests


def test_research_provider_failure_is_recorded_as_an_honest_gap(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a typed provider failure becomes a non-ready pack with a recorded error state."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    research = _FailingResearch()

    preparation = _prepare(scope, _request(entry), library=library, index=index, research=research)

    assert preparation.pack.status is LessonSourcePackStatus.BLOCKED
    assert preparation.research_run is not None
    assert preparation.research_run.error_states == (ResearchErrorState.PROVIDER_UNAVAILABLE,)
    assert any("provider_unavailable" in reason for reason in preparation.pack.reasons)
    assert preparation.pack.explanation is not None
    assert research.requests


def test_refresh_writes_a_new_version_and_keeps_the_previous_citable(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a changed input creates version 2 while version 1 stays readable and citable."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    first_rubric = _rubric(entry.pack.activity_id, entry.objective.evidence_criteria)
    _seed_sources(library, scope, scenario, (RETRY_NOTE, DEADLINE_NOTE))
    breaker = _offering(scenario, BREAKER_NOTE, (BREAKER_FACET,), technologies=())
    research = _ScriptedResearch({BREAKER_FACET: (breaker,)})

    first = _prepare(
        scope,
        _request(entry, rubric=first_rubric),
        library=library,
        index=index,
        research=research,
        run_id=RUN_ID,
    )

    assert first.pack.status is LessonSourcePackStatus.READY
    assert first.pack.version == 1
    assert len(first.pack.selected_snapshot_ids) == 3
    first_citation, first_span, claim = _citation_for_source(
        first, engine, index, scope, first.pack.selected_snapshot_ids[0]
    )

    second_rubric = _rubric(
        entry.pack.activity_id,
        (
            *entry.objective.evidence_criteria,
            "Explains how two instances agree that only one of them runs the handler for one key "
            "while a network partition is active.",
        ),
    )
    second = _prepare(
        scope,
        _request(entry, rubric=second_rubric),
        library=library,
        index=index,
        research=_ScriptedResearch(),
        run_id=SECOND_RUN_ID,
    )

    assert second.pack.id == first.pack.id
    assert second.pack.version == 2
    assert second.pack.status is LessonSourcePackStatus.LIMITED
    assert second.pack.unresolved_facets
    assert _pack_rows(engine) == (f"{PACK_ID}@2", f"{PACK_ID}@1")

    reread = _stored_pack(engine, scope, PACK_ID, 1)
    assert reread == first.pack
    for facet in reread.coverage.facets:
        for passage_id in facet.passage_ids:
            assert index.read(scope, passage_id)

    records = _records(engine, scope)
    validation = validate_citation(
        citation=first_citation,
        pack=reread,
        claim_text=claim,
        passages={first_citation.span_id: first_span},
        snapshots={record.snapshot.id: record.snapshot for record in records},
        source_texts={record.snapshot.id: record.text for record in records},
    )
    assert validation.outcome is CitationValidationState.VALIDATED


def test_excluded_source_leaves_the_pack_but_its_citation_stays_addressable(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove an exclusion removes a source from pack and retrieval without erasing its history."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, entry.objective.evidence_criteria)
    retry_snapshot, deadline_snapshot, breaker_snapshot = _seed_sources(
        library, scope, scenario, (RETRY_NOTE, DEADLINE_NOTE, BREAKER_NOTE)
    )
    first = _prepare(
        scope,
        _request(entry, rubric=rubric),
        library=library,
        index=index,
        research=_ScriptedResearch(),
        run_id=RUN_ID,
    )
    assert first.pack.status is LessonSourcePackStatus.READY
    first_citation, first_span, claim = _citation_for_source(
        first, engine, index, scope, breaker_snapshot.id
    )

    _seed_notebook(engine, excluded=(breaker_snapshot.id,))
    second = _prepare(
        scope,
        _request(entry, rubric=rubric),
        library=library,
        index=index,
        research=_ScriptedResearch(),
        run_id=SECOND_RUN_ID,
    )

    assert second.pack.version == 2
    assert second.pack.user_exclusions == (breaker_snapshot.id,)
    assert breaker_snapshot.id not in second.pack.selected_snapshot_ids
    assert set(second.pack.selected_snapshot_ids) == {
        retry_snapshot.id,
        deadline_snapshot.id,
    }
    assert second.pack.status is LessonSourcePackStatus.LIMITED
    assert _coverage_status(second, BREAKER_FACET) is not CoverageState.COVERED
    assert BREAKER_FACET in second.pack.unresolved_facets
    assert any(BREAKER_FACET in reason for reason in second.pack.reasons)

    retrieved = pack.pack_passages(
        scope,
        second.pack,
        PassageQuery(text="probe", limit=50),
        index=index,
    )
    assert all(passage.source_id != breaker_snapshot.id for passage in retrieved)
    direct = index.search(
        scope,
        PassageQuery(text="probe", limit=50, exclude_source_ids=second.pack.user_exclusions),
    )
    assert all(passage.source_id != breaker_snapshot.id for passage in direct)
    assert direct == ()
    deadline = next(
        source for source in second.sources if source.snapshot.id == deadline_snapshot.id
    )
    assert deadline.evaluation.decision is SourceEvaluationDecision.ACCEPTED
    assert breaker_snapshot.id not in {source.snapshot.id for source in second.sources}

    records = _records(engine, scope)
    history = pack.citation_availability(
        first_citation,
        pack=_stored_pack(engine, scope, PACK_ID, 1),
        claim_text=claim,
        passages={first_citation.span_id: first_span},
        snapshots={record.snapshot.id: record.snapshot for record in records},
        source_texts={record.snapshot.id: record.text for record in records},
        excluded_snapshot_ids=second.pack.user_exclusions,
    )
    assert history.outcome is CitationValidationState.UNAVAILABLE
    assert history.addressable is True
    assert "excluded" in history.reason
    assert first_citation.snapshot_id == breaker_snapshot.id


def test_research_request_carries_only_public_fields(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove the research input has no private candidate, employer, note or answer field."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    rubric = _rubric(entry.pack.activity_id, entry.objective.evidence_criteria)
    research = _ScriptedResearch()

    _prepare(
        scope,
        _request(entry, rubric=rubric, domain_hints=("backend",)),
        library=library,
        index=index,
        research=research,
    )

    assert research.requests
    request = research.requests[0]
    assert {field.name for field in fields(pack.PackResearchRequest)} == set(
        pack.RESEARCH_REQUEST_FIELDS
    )
    assert set(pack.RESEARCH_REQUEST_FIELDS) == {
        "objective_id",
        "objective_version",
        "objective_action",
        "rubric_criteria",
        "facet_labels",
        "domain_hints",
        "budget",
        "policy_version",
    }
    private_markers = ("candidate", "cv", "job", "employer", "note", "answer", "profile")
    for name in pack.RESEARCH_REQUEST_FIELDS:
        assert not any(marker in name for marker in private_markers)
    for name in (field.name for field in fields(pack.PackPreparationRequest)):
        assert not any(marker in name for marker in private_markers)
    derived = {facet.label for facet in pack.derive_coverage_facets(entry.objective, rubric)}
    assert set(request.facet_labels) <= derived
    assert request.rubric_criteria == tuple(criterion.statement for criterion in rubric.criteria)
    assert request.domain_hints == ("backend",)
    assert request.objective_id == entry.objective.id
    assert request.objective_version == entry.objective.version
    assert request.objective_action == entry.objective.observable_action
    # The constructor is the boundary: an unknown private field is a TypeError, not dropped.
    with pytest.raises(TypeError):
        pack.PackResearchRequest(
            objective_id=entry.objective.id,
            objective_version=entry.objective.version,
            objective_action="action",
            rubric_criteria=(),
            facet_labels=("facet",),
            domain_hints=(),
            budget=ResearchBudget(),
            policy_version=pack.PACK_RESEARCH_POLICY_VERSION,
            candidate_text="private",  # pyright: ignore[reportCallIssue]
        )


def test_metadata_only_unreadable_and_hash_mismatched_sources_keep_metadata_only(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove rights and integrity refusals keep metadata, drop text and contribute no passage."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    _seed_sources(library, scope, scenario, (RETRY_NOTE,))
    hash_mismatch = _offering(
        scenario,
        DEADLINE_NOTE,
        (DEADLINE_FACET,),
        content_hash="0" * 64,
    )
    metadata_only = _offering(
        scenario,
        BREAKER_NOTE,
        (BREAKER_FACET,),
        reuse=SourceReusePolicy.METADATA_ONLY,
        technologies=("technology:synthetic-http-client",),
    )
    unreadable = _offering(
        scenario,
        KEY_NOTE,
        (DEADLINE_FACET,),
        access=SourceAccessState.UNAVAILABLE,
    )
    research = _ScriptedResearch(
        {
            DEADLINE_FACET: (hash_mismatch, unreadable),
            BREAKER_FACET: (metadata_only,),
        }
    )

    preparation = _prepare(
        scope,
        _request(
            entry,
            rubric=_rubric(
                entry.pack.activity_id,
                (
                    *entry.objective.evidence_criteria,
                    OUTCOME_FACET,
                ),
            ),
        ),
        library=library,
        index=index,
        research=research,
    )

    assert preparation.pack.status is LessonSourcePackStatus.LIMITED
    evaluated = {source.snapshot.id: source for source in preparation.sources}
    for offering in (metadata_only, unreadable, hash_mismatch):
        source = evaluated[offering.snapshot.id]
        assert source.stored is False
        assert source.excerpt_available is False
        assert source.evaluation.decision is SourceEvaluationDecision.REJECTED
        assert source.evaluation.reasons
        assert source.evaluation.authority is SourceAuthority.PRIMARY
        assert source.evaluation.relevance
        assert source.snapshot.access_state is offering.snapshot.access_state
        assert source.snapshot.reuse_policy is offering.snapshot.reuse_policy
        assert source.snapshot.version == offering.snapshot.version
        assert source.snapshot.applicability == offering.snapshot.applicability
        assert source.evaluation.applicable_technology_ids == tuple(offering.technologies)
        assert offering.snapshot.id not in preparation.pack.selected_snapshot_ids
        cited = [
            passage_id
            for facet in preparation.pack.coverage.facets
            for passage_id in facet.passage_ids
        ]
        assert all(
            index.read(scope, passage_id).source_id != offering.snapshot.id for passage_id in cited
        )
    accepted = [
        source
        for source in preparation.sources
        if source.snapshot.id in preparation.pack.selected_snapshot_ids
    ]
    assert accepted
    assert accepted[0].stored is True
    assert accepted[0].excerpt_available is True
    assert accepted[0].evaluation.decision is SourceEvaluationDecision.ACCEPTED
    assert accepted[0].evaluation.authority is SourceAuthority.SECONDARY
    assert accepted[0].evaluation.relevance
    stored_ids = {record.snapshot.id for record in _records(engine, scope)}
    assert metadata_only.snapshot.id not in stored_ids
    assert unreadable.snapshot.id not in stored_ids
    assert hash_mismatch.snapshot.id not in stored_ids


def _fixture_research(scenario: ScenarioInputs) -> pack.FixturePackResearch:
    """Build the committed fixture adapter over the frozen seed corpus.

    Args:
        scenario: Loaded scenario inputs, read only to make the corpus dependency explicit.

    Returns:
        The adapter the composition root supplies in fixture search mode; its sources come from the
        same verified scenario, so the corpus is the one this test loaded.
    """
    del scenario
    return pack.FixturePackResearch(sources=research_corpus(SCENARIO_ID))


def _public_request(
    entry: CorpusPack, *, facet_labels: Sequence[str] | None = None
) -> pack.PackResearchRequest:
    """Build one public research request for a corpus objective.

    Args:
        entry: Corpus pack whose objective supplies the public fields.
        facet_labels: Facet labels to research, or `None` for every derived facet.

    Returns:
        The request a fixture adapter answers, with no private field of any kind.
    """
    derived = pack.derive_coverage_facets(entry.objective, None)
    labels = (
        tuple(facet.label for facet in derived) if facet_labels is None else tuple(facet_labels)
    )
    return pack.PackResearchRequest(
        objective_id=entry.objective.id,
        objective_version=entry.objective.version,
        objective_action=str(entry.objective.observable_action),
        rubric_criteria=(),
        facet_labels=labels,
        domain_hints=("backend",),
    )


def test_fixture_research_publishes_a_ready_pack_from_the_committed_corpus(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove fixture mode returns a ready pack that pins the reviewed corpus exactly."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    preparation = _prepare(
        scope,
        _request(entry),
        library=library,
        index=index,
        research=_fixture_research(scenario),
    )

    assert preparation.pack.status is LessonSourcePackStatus.READY
    assert preparation.pack.unresolved_facets == ()
    assert preparation.pack.reasons == ()
    assert preparation.search_mode is pack.PackSearchMode.FIXTURE
    assert preparation.researched is True
    assert preparation.reused is False
    # The reviewed corpus selected these three notes for this objective, and the fixture preparation
    # must select the same ones rather than a paraphrase or a looser lexical set.
    assert set(preparation.pack.selected_snapshot_ids) == set(entry.pack.selected_snapshot_ids)
    assert {record.snapshot.id for record in _records(engine, scope)} == set(
        preparation.pack.selected_snapshot_ids
    )

    run = preparation.research_run
    assert run is not None
    assert run.provider == pack.FIXTURE_RESEARCH_PROVIDER
    assert run.queries == tuple(facet.label for facet in preparation.facets)
    assert run.error_states == ()
    assert run.coverage_before is not None
    assert run.coverage_after is not None
    assert all(facet.status is CoverageState.COVERED for facet in run.coverage_after.facets)

    # Every cited passage pin is the exact captured version of a selected, permitted source.
    cited = [
        passage_id for facet in preparation.pack.coverage.facets for passage_id in facet.passage_ids
    ]
    assert cited
    stored = {record.snapshot.id: record.snapshot for record in _records(engine, scope)}
    for passage_id in cited:
        passage = index.read(scope, passage_id)
        snapshot = stored[passage.source_id]
        assert passage.source_version == snapshot.version
        assert passage.source_id in preparation.pack.selected_snapshot_ids
        assert snapshot.reuse_policy is SourceReusePolicy.PERMITTED
        assert snapshot.access_state is SourceAccessState.AVAILABLE


def test_fixture_research_publishes_limited_when_the_corpus_lacks_a_facet(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove an uncovered facet stays limited with its label instead of being invented."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    uncovered = "Sizes a Kubernetes node pool for the evening traffic peak."
    objective: LearningObjective = entry.objective.model_copy(
        update={
            "id": "objective:retry-and-kubernetes-capacity",
            "evidence_criteria": (entry.objective.evidence_criteria[0], uncovered),
        }
    )
    request = pack.PackPreparationRequest(
        plan_id=PLAN,
        plan_version=1,
        activity_id=entry.pack.activity_id,
        objective=objective,
        domain_hints=("backend",),
    )
    preparation = _prepare(
        scope,
        request,
        library=library,
        index=index,
        research=_fixture_research(scenario),
    )

    assert preparation.pack.status is LessonSourcePackStatus.LIMITED
    assert len(preparation.pack.unresolved_facets) == 1
    unresolved_label = preparation.pack.unresolved_facets[0]
    assert "kubernetes" in unresolved_label.casefold()
    assert any(
        unresolved_label in reason and "no permitted source covers" in reason
        for reason in preparation.pack.reasons
    )
    assert preparation.pack.explanation is not None
    assert unresolved_label in preparation.pack.explanation
    # The reviewed jitter note covers the first facet and is selected; the uncovered facet is named
    # by the run's own after-coverage rather than hidden behind a ready status.
    assert _snapshot_for(scenario, RETRY_NOTE).id in preparation.pack.selected_snapshot_ids
    run = preparation.research_run
    assert run is not None
    assert run.coverage_after is not None
    assert any(
        facet.facet == unresolved_label and facet.status is not CoverageState.COVERED
        for facet in run.coverage_after.facets
    )
    assert set(run.queries) == {facet.label for facet in preparation.facets}
    cited = [
        passage_id for facet in preparation.pack.coverage.facets for passage_id in facet.passage_ids
    ]
    assert cited
    assert all(
        index.read(scope, passage_id).source_id in preparation.pack.selected_snapshot_ids
        for passage_id in cited
    )


def test_fixture_research_accepts_only_the_public_request_shape(
    scenario: ScenarioInputs,
) -> None:
    """Prove the fixture adapter reads the live adapter's fields and refuses an unknown one."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    adapter = _fixture_research(scenario)
    request = _public_request(entry, facet_labels=("a retry delay needs jitter",))

    assert set(pack.RESEARCH_REQUEST_FIELDS) == {
        "objective_id",
        "objective_version",
        "objective_action",
        "rubric_criteria",
        "facet_labels",
        "domain_hints",
        "budget",
        "policy_version",
    }
    assert frozenset(field.name for field in fields(pack.PackResearchRequest)) == (
        pack.RESEARCH_REQUEST_FIELDS
    )
    # The fixture adapter implements the same one-call seam as the live one, so a composition root
    # can choose between them without changing what the runtime passes across the port.
    assert isinstance(adapter, pack.PackResearch)
    assert inspect.signature(pack.FixturePackResearch.research) == inspect.signature(
        pack.LivePackResearch.research
    )
    # A subclass could add a field without changing the parent's declared shape, and the adapter
    # must refuse it rather than let that field cross the port.
    with pytest.raises(TypeError):
        pack.PackResearchRequest(
            objective_id=entry.objective.id,
            objective_version=entry.objective.version,
            objective_action="action",
            rubric_criteria=(),
            facet_labels=("facet",),
            candidate_text="private",  # pyright: ignore[reportCallIssue]
        )
    with pytest.raises(ValueError):
        adapter.research(object())  # pyright: ignore[reportArgumentType]

    class _PrivateRequest(pack.PackResearchRequest):
        """Request carrying one private field the shape does not allow."""

        candidate_text: str = "synthetic private note"

    private = _PrivateRequest(
        objective_id=entry.objective.id,
        objective_version=entry.objective.version,
        objective_action="action",
        rubric_criteria=(),
        facet_labels=("facet",),
    )
    with pytest.raises(ValueError):
        adapter.research(private)

    # The candidate the adapter offers still carries only the public matched labels and the exact
    # corpus text; nothing private exists in the request, so nothing private can be echoed back.
    result = adapter.research(request)
    assert result.sources
    for candidate in result.sources:
        assert set(candidate.matched_facets) <= set(request.facet_labels)
        assert candidate.provenance is None
        assert candidate.text is not None
        assert "private" not in candidate.text.casefold()


def test_fixture_research_run_opens_no_socket_and_audits_no_network_event(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove fixture-mode research makes no network call by auditing the whole preparation."""
    network_events: list[str] = []

    def _audit(event: str, _arguments: tuple[object, ...]) -> None:
        """Record one audited network event so the test can prove none happened."""
        if event.startswith(("socket.", "urllib.", "http.", "ftplib.")):
            network_events.append(event)

    sys.addaudithook(_audit)
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    preparation = _prepare(
        scope,
        _request(entry),
        library=library,
        index=index,
        research=_fixture_research(scenario),
    )
    assert preparation.pack.status is LessonSourcePackStatus.READY
    assert network_events == []


def test_fixture_research_never_offers_a_source_that_may_not_be_indexed(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a metadata-only or unreadable corpus source is never proposed or indexed."""
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    jitter = pack.derive_coverage_facets(entry.objective, None)[0]
    snapshot = _snapshot_for(scenario, RETRY_NOTE)
    text = _corpus_text(scenario, RETRY_NOTE)
    deadline = _snapshot_for(scenario, DEADLINE_NOTE)
    deadline_text = _corpus_text(scenario, DEADLINE_NOTE)
    denied = (
        pack.CorpusSource(
            snapshot=snapshot.model_copy(update={"reuse_policy": SourceReusePolicy.METADATA_ONLY}),
            text=text,
        ),
        pack.CorpusSource(
            snapshot=deadline.model_copy(update={"access_state": SourceAccessState.UNAVAILABLE}),
            text=deadline_text,
        ),
    )
    request = _public_request(entry, facet_labels=(jitter.label,))
    candidate_count = 0
    for source in denied:
        result = pack.FixturePackResearch(sources=(source,)).research(request)
        assert result.sources == ()
        candidate_count += len(result.sources)
    assert candidate_count == 0

    preparation = _prepare(
        scope,
        _request(entry),
        library=library,
        index=index,
        research=pack.FixturePackResearch(sources=denied),
    )
    assert preparation.pack.status is LessonSourcePackStatus.BLOCKED
    assert preparation.pack.selected_snapshot_ids == ()
    assert _records(engine, scope) == ()
    assert index.search(scope, PassageQuery(text=jitter.terms[0], limit=8)) == ()


def test_a_committed_golden_snapshot_captures_and_indexes(
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove the frozen `backend-01` snapshot captures and indexes with its recorded hash."""
    scenario = load_scenario(GOLDEN_SCENARIO_ID)
    snapshot = scenario.snapshots[0]
    text = _source_text_for(scenario, snapshot)
    recorded = snapshot.content_hash
    # The fixture records the registry's display form, and the document really is that digest.
    assert recorded == f"{CONTENT_HASH_PREFIX}{hashlib.sha256(text.encode('utf-8')).hexdigest()}"
    assert normalise_content_hash(recorded) != recorded

    written = library.store_source(
        scope,
        CapturedSourceRecord(snapshot=snapshot, text=text),
        created_at=FIXED_TIME,
    )
    assert written is True
    stored = _library_sources(library, scope)[snapshot.id]
    assert stored.text == text
    assert stored.snapshot.content_hash == NormalisedText(text).content_hash
    assert stored.snapshot.content_hash == normalise_content_hash(recorded)
    assert (
        verify_text_hash(text=stored.text, content_hash=stored.snapshot.content_hash).text == text
    )

    receipt = index.rebuild(scope)
    assert receipt.source_count == 1
    assert receipt.current
    expected_chunks = plan_passages(snapshot.id, snapshot.version, snapshot.locator, text)
    assert receipt.written == len(expected_chunks)

    # The derivation index holds the stored text as exact slices, and the committed passage is one
    # exact slice at the offsets the citation manifest froze.
    produced = sorted(
        index.search(scope, PassageQuery(text="replays", limit=8)),
        key=lambda record: record.chunk_index,
    )
    assert len(produced) == 1
    passage = produced[0]
    assert passage.source_id == snapshot.id
    assert passage.source_version == snapshot.version
    assert passage.text == text[passage.span_start : passage.span_end]
    assert passage.content_hash == hashlib.sha256(passage.text.encode("utf-8")).hexdigest()
    frozen = _frozen_passage_for(scenario, snapshot)
    assert passage.span_start <= frozen.start and frozen.end <= passage.span_end
    start = frozen.start - passage.span_start
    end = frozen.end - passage.span_start
    assert passage.text[start:end] == frozen.excerpt


def test_the_seed_corpus_sources_capture_and_index_through_the_same_path(
    scenario: ScenarioInputs,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove every pinned seed-corpus source captures and indexes through the one capture path."""
    sources = research_corpus(SCENARIO_ID)
    assert sources
    for source in sources:
        digest = hashlib.sha256(source.text.encode("utf-8")).hexdigest()
        assert source.snapshot.content_hash == f"{CONTENT_HASH_PREFIX}{digest}"
        written = library.store_source(
            scope,
            CapturedSourceRecord(snapshot=source.snapshot, text=source.text),
            created_at=FIXED_TIME,
        )
        assert written is True

    stored = _library_sources(library, scope)
    assert set(stored) == {source.snapshot.id for source in sources}
    for source in sources:
        document = stored[source.snapshot.id]
        assert document.text == source.text
        assert document.snapshot.content_hash == NormalisedText(source.text).content_hash
        assert (
            verify_text_hash(text=document.text, content_hash=document.snapshot.content_hash).text
            == source.text
        )
        # Every committed passage is still the exact slice of that stored text at its own offsets.
        for span in scenario.passages.values():
            if span.snapshot_id == source.snapshot.id:
                assert document.text[span.start : span.end] == span.excerpt

    receipt = index.rebuild(scope)
    assert receipt.source_count == len(sources)
    assert receipt.current
    expected_chunks = sum(
        len(
            plan_passages(
                source.snapshot.id,
                source.snapshot.version,
                source.snapshot.locator,
                source.text,
            )
        )
        for source in sources
    )
    assert receipt.written == expected_chunks
    assert index.verify(scope).current is True


def test_a_tampered_committed_text_still_fails_verification(
    scenario: ScenarioInputs,
    engine: Engine,
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove the recorded-hash normalisation does not weaken the check it lets through."""
    source = research_corpus(SCENARIO_ID)[0]
    recorded = source.snapshot.content_hash
    digest = normalise_content_hash(recorded)
    # The normaliser drops exactly the registry's prefix: bare hex is a no-op, another algorithm's
    # prefix is opaque, and the prefix alone is not a recording to empty out.
    assert digest == hashlib.sha256(source.text.encode("utf-8")).hexdigest()
    assert normalise_content_hash(digest) == digest
    assert normalise_content_hash("sha256:") == "sha256:"
    assert normalise_content_hash(f"md5:{digest}") == f"md5:{digest}"
    tampered = source.text[:-1] + ("X" if source.text[-1] != "X" else "Y")
    assert tampered != source.text
    with pytest.raises(ValidationFailure):
        verify_text_hash(text=tampered, content_hash=digest)

    # The runtime's capture decision refuses a candidate whose text its recorded hash cannot prove.
    entry = _corpus_pack(scenario, API_OBJECTIVE)
    facet = pack.derive_coverage_facets(entry.objective, None)[0]
    stem = PurePosixPath(source.snapshot.locator.replace("\\", "/")).stem
    offering = _offering(scenario, stem, (facet.label,), text=tampered)
    preparation = _prepare(
        scope,
        _request(entry),
        library=library,
        index=index,
        research=_ScriptedResearch({facet.label: (offering,)}),
    )
    evaluated = {card.snapshot.id: card for card in preparation.sources}
    assert evaluated[source.snapshot.id].stored is False
    assert evaluated[source.snapshot.id].excerpt_available is False
    assert _records(engine, scope) == ()
    assert index.search(scope, PassageQuery(text=facet.terms[0], limit=8)) == ()

    # A stored row whose text the recorded hash no longer describes cannot be indexed at all.
    library.store_source(
        scope,
        CapturedSourceRecord(snapshot=source.snapshot, text=tampered),
        created_at=FIXED_TIME,
    )
    with pytest.raises(ValidationFailure):
        index.rebuild(scope)


def test_reindexing_a_captured_committed_source_reproduces_its_passages(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove an identical re-capture and re-index yields the same passages and hashes."""
    source = research_corpus(SCENARIO_ID)[0]
    document = CapturedSourceRecord(snapshot=source.snapshot, text=source.text)
    assert library.store_source(scope, document, created_at=FIXED_TIME) is True

    first = index.rebuild(scope)
    assert first.current
    assert first.written == len(
        plan_passages(
            source.snapshot.id,
            source.snapshot.version,
            source.snapshot.locator,
            source.text,
        )
    )
    before = sorted(
        index.search(scope, PassageQuery(text="retry", limit=8)),
        key=lambda record: (record.source_id, record.chunk_index),
    )
    assert before

    # The same source proposed a second time is a replay: no second row and no rewritten content.
    assert library.store_source(scope, document, created_at=FIXED_TIME) is False
    second = index.rebuild(scope)
    assert second.current
    assert (second.written, second.updated, second.removed) == (0, 0, 0)
    assert second.unchanged == first.written
    assert second.stored_digest == first.stored_digest

    after = sorted(
        index.search(scope, PassageQuery(text="retry", limit=8)),
        key=lambda record: (record.source_id, record.chunk_index),
    )
    assert [(entry.passage_id, entry.text, entry.content_hash) for entry in after] == [
        (entry.passage_id, entry.text, entry.content_hash) for entry in before
    ]
    assert index.verify(scope).current is True
    stored = _library_sources(library, scope)[source.snapshot.id]
    assert stored.snapshot.content_hash == NormalisedText(source.text).content_hash
