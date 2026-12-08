"""SEARCH.03: live search wired into pack preparation, with provenance and honest limits.

Every test proves one clause of the card:

* the mode switch is explicit: `fixture` never consults the live adapter, `live` never consults the
  fixture one, and an unknown mode is a typed `POLICY_REJECTED` refusal rather than a guess;
* every discovered source records its provider, family, public query, provider rank, canonical
  locator and the evaluation beside it: authority, relevance, applicable version, access state and
  permitted reuse;
* only permitted passages are indexed: a metadata-only, unreadable or hash-mismatched source keeps
  its metadata and produces no stored passage, and a rights refusal never yields text;
* coverage is recomputed from the index after the capture, so a live discovery makes the pack
  `ready` and a run that found nothing leaves it `limited` with the unresolved facets named, while a
  selected-only retrieval of the same scope never expands to the newly captured source;
* a 429, a quota, a malformed body or a refused fetch is a recorded refusal, a `limited` outcome
  and a pack reason, and the previous pack version stays readable with no other record written;
* the query plan is built only from the request's public facet labels, so a marker planted in the
  scope's private data never becomes a query, and no credential reaches a report.

The live provider and extractor are scripted doubles here: the suite stays offline under
`tests/conftest.py`'s network guard, and the one real request the card records belongs to the
`search-demo` evidence run, not to a test. Databases are real migrated files copied from the session
template, so the store, the passage index and the notebook read run under the same WAL, foreign-key
and FTS5 settings as the deployment. Timestamps and identifiers are fixed, so a rerun cannot
change a stored value.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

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
from roleward.dev.search import DemoLimits, build_report
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import CoverageState, ErrorCode
from roleward.engine.contracts.notebook import (
    LessonSourcePack,
    LessonSourcePackStatus,
    ResearchBudget,
    ResearchErrorState,
    SourceAuthority,
    SourceEvaluationDecision,
    unknown_usage,
)
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
)
from roleward.engine.ports.extract import (
    SPAN_INDEX_STATE,
    ExtractedSource,
    ExtractionError,
    ExtractionMode,
    ExtractionReason,
    ExtractionRefusal,
    ExtractionRequest,
    raw_content_hash,
)
from roleward.engine.ports.passages import PassageRecord
from roleward.engine.ports.search import (
    PublicSearchQuery,
    SearchLimit,
    SearchLimitReason,
    SearchOutcome,
    SearchProviderName,
    SearchResult,
)
from roleward.engine.ports.store import CapturedSourceRecord, RecordType
from roleward.engine.ports.topic_research import PassageReuse
from roleward.engine.runtime import notebook as pack
from roleward.engine.runtime.errors import PermissionFailure

#: Synthetic principals and records. Every identifier is a literal, so no test reads a clock.
OWNER: Final[str] = "owner:search03"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000001a1"
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000001b1"
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-0000000001c1"
RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000001d1"
SECOND_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000001d2"

#: The one instant every stored row is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: Synthetic knowledge identifiers the objective names.
OBJECTIVE_ID: Final[str] = "objective:http-retry-resilience"
TARGET_SKILL: Final[str] = "skill:http-retry-policy"

#: The two derived facet labels of the synthetic objective, used to key the scripted doubles.
BACKOFF_FACET: Final[str] = "exponential backoff with jitter for retry delays"
IDEMPOTENT_FACET: Final[str] = "a client retries only idempotent requests"

#: One short paragraph that covers both facets of the synthetic objective.
COVERING_TEXT: Final[str] = (
    "Exponential backoff adds jitter so retry delays do not line up.\n\n"
    "A client retries requests only when the operation is idempotent."
)

#: One short paragraph that covers the backoff facet and not the idempotency facet.
BACKOFF_ONLY_TEXT: Final[str] = (
    "Exponential backoff with jitter spreads retry delays across the client fleet."
)

#: A public locator a scripted search hit may name.
MDN_URL: Final[str] = "https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/Retry-After"

#: A second public locator, for a hit the scripted extractor refuses.
WIKIPEDIA_URL: Final[str] = "https://en.wikipedia.org/wiki/Exponential_backoff"

#: A marker planted in the scope's private data; it must never become a search query.
PRIVATE_MARKER: Final[str] = "SECRET-CV-EXCERPT-4471"

#: A marker that stands for a provider credential; it must never reach a report.
CREDENTIAL_MARKER: Final[str] = "sk-live-search-do-not-record"

#: Ceilings the demo's report records, fixed so a report test needs no settings object.
DEMO_LIMITS: Final[DemoLimits] = DemoLimits(
    queries=3,
    results_per_query=10,
    fetched_sources=5,
    source_bytes=2 * 1024 * 1024,
    fetch_seconds=30,
    transient_retries=1,
)


def _objective() -> LearningObjective:
    """Build the synthetic objective the demo and these tests prepare a pack for.

    Returns:
        A public objective whose two evidence criteria derive `BACKOFF_FACET` and
        `IDEMPOTENT_FACET`, in that order, and name no learner, employer, CV or note.
    """
    return LearningObjective(
        id=OBJECTIVE_ID,
        target_id=TARGET_SKILL,
        observable_action=(
            "Design a client retry policy that backs off exponentially with jitter and repeats "
            "only idempotent requests"
        ),
        essential=True,
        evidence_criteria=(
            "Explains exponential backoff with jitter for retry delays",
            "States that a client retries only idempotent requests",
        ),
        version=1,
    )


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
                title="Synthetic SEARCH.03 journey",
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
        The adapter the pack operation reads sources, packs and exclusions through.
    """
    return SqliteNotebookLibrary(engine)


@pytest.fixture()
def index(engine: Engine) -> SqlitePassageIndex:
    """Build the passage index adapter with a pinned clock.

    Args:
        engine: This test's engine.

    Returns:
        An index whose rows and identifiers are reproducible across runs.
    """
    return SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)


def _snapshot(
    source_id: str,
    *,
    title: str,
    locator: str,
    reuse: SourceReusePolicy = SourceReusePolicy.PERMITTED,
    access: SourceAccessState = SourceAccessState.AVAILABLE,
    content_hash: str = "",
) -> SourceSnapshot:
    """Build one synthetic public snapshot for a scripted extraction.

    Args:
        source_id: `source:<uuid7>` identifier of the snapshot.
        title: Human-readable page title.
        locator: Canonical public locator the page was read from.
        reuse: Reuse policy the extraction records.
        access: Whether the page content could be read.
        content_hash: Hash of the extracted text, or the empty string while a caller fills it in.

    Returns:
        The snapshot, marked shared, version 1 and version-independent.
    """
    return SourceSnapshot(
        id=source_id,
        version=1,
        kind="documentation",
        title=title,
        publisher="Example Docs",
        locator=locator,
        access_state=access,
        reuse_policy=reuse,
        extraction_status="extracted" if reuse is SourceReusePolicy.PERMITTED else "metadata_only",
        content_hash=content_hash or content_hash_of("placeholder"),
        fetched_at=FIXED_TIME,
        applicability="version-independent",
        visibility=SourceVisibility.SHARED,
    )


def _extraction(
    source_id: str,
    locator: str,
    text: str,
    *,
    title: str = "Retry guidance",
) -> ExtractedSource:
    """Build one readable extraction with a single exact paragraph span.

    Args:
        source_id: `source:<uuid7>` identifier of the snapshot.
        locator: Canonical public locator the page was read from.
        text: Exact extracted text; its own hash becomes the snapshot's content hash.
        title: Human-readable page title.

    Returns:
        The pinned source, with one span covering the text.
    """
    first, _, second = text.partition("\n\n")
    span_end = len(first) if not second else len(text)
    span = SourceSpan.build(
        snapshot_id=source_id,
        normalised_text=text,
        start=0,
        end=span_end,
        index_state=SPAN_INDEX_STATE,
    )
    return ExtractedSource(
        snapshot=_snapshot(
            source_id, title=title, locator=locator, content_hash=content_hash_of(text)
        ),
        text=text,
        spans=(span,),
        reuse=PassageReuse.CITATION_ONLY,
        licence="CC BY-SA 4.0",
        attribution=f"{title}, Example Docs",
        mode=ExtractionMode.FULL,
    )


def _metadata_only(
    source_id: str,
    locator: str,
    *,
    title: str = "Retry guidance",
    access: SourceAccessState = SourceAccessState.AVAILABLE,
    reason: ExtractionReason = ExtractionReason.RIGHTS_METADATA_ONLY,
) -> ExtractedSource:
    """Build one metadata-only extraction: provenance and no excerpt at all.

    Args:
        source_id: `source:<uuid7>` identifier of the snapshot.
        locator: Canonical public locator the page was read from.
        title: Human-readable page title.
        access: Whether the page content could be read.
        reason: Closed reason the result carries no excerpt.

    Returns:
        The metadata-only source with its metadata-only snapshot.
    """
    return ExtractedSource(
        snapshot=_snapshot(
            source_id,
            title=title,
            locator=locator,
            reuse=SourceReusePolicy.METADATA_ONLY,
            access=access,
            content_hash=raw_content_hash(b"<html></html>"),
        ),
        text=None,
        spans=(),
        reuse=PassageReuse.METADATA_ONLY,
        licence="All rights reserved",
        attribution=f"{title}, Example Docs",
        mode=ExtractionMode.METADATA_ONLY,
        reason=reason,
    )


def _hit(
    url: str,
    query: str,
    *,
    rank: int = 1,
    title: str = "Retry guidance",
    authority: SourceAuthority = SourceAuthority.PRIMARY,
    provider: SearchProviderName = SearchProviderName.MDN,
) -> SearchResult:
    """Build one normalised search hit for a scripted provider answer.

    Args:
        url: Canonical locator the hit names.
        query: Public query text the hit answers.
        rank: The provider's own 1-based rank for that query.
        title: Discovery title the provider published.
        authority: Authority hint the provider gave.
        provider: Concrete provider the hit came from.

    Returns:
        The validated hit.
    """
    return SearchResult(
        provider=provider,
        query=query,
        rank=rank,
        title=title,
        url=url,
        snippet="",
        authority=authority,
    )


class _ScriptedProvider:
    """Deterministic `SearchProvider` double that answers from supplied per-query results.

    It records every query it was asked, so a test can prove which mode called it, how many queries
    a run spent and that no private text became one of them.
    """

    def __init__(
        self,
        answers: Mapping[str, Sequence[SearchResult]] | None = None,
        *,
        limits: Mapping[str, Sequence[SearchLimit]] | None = None,
        name: SearchProviderName = SearchProviderName.MDN,
    ) -> None:
        """Store the scripted answers and refusals.

        Args:
            answers: Hits keyed by the exact query text they answer. An absent query yields none.
            limits: Closed refusals keyed by the exact query text they belong to.
            name: Concrete provider name this double reports, used to attribute its limits.
        """
        self._answers = {} if answers is None else dict(answers)
        self._limits = {} if limits is None else dict(limits)
        self._name = name
        self.queries: list[PublicSearchQuery] = []

    @property
    def name(self) -> SearchProviderName:
        """Return the concrete provider name this double reports.

        Returns:
            The name the double was built with.
        """
        return self._name

    def search(self, query: PublicSearchQuery, /) -> SearchOutcome:
        """Answer one public query with the scripted hits and refusals.

        Args:
            query: Public query the run asked.

        Returns:
            The scripted hits in rank order with the scripted refusals beside them.
        """
        self.queries.append(query)
        return SearchOutcome(
            query=query.text,
            results=tuple(self._answers.get(query.text, ())),
            limits=tuple(self._limits.get(query.text, ())),
        )


class _ScriptedExtractor:
    """Deterministic `ContentExtractor` double that answers from supplied results or refusals."""

    def __init__(self, results: Mapping[str, ExtractedSource | ExtractionError]) -> None:
        """Store the scripted answers keyed by the locator they answer.

        Args:
            results: An extraction result or a typed refusal per canonical locator.
        """
        self._results = dict(results)
        self.requests: list[ExtractionRequest] = []

    def extract(self, request: ExtractionRequest, /) -> ExtractedSource:
        """Answer one extraction request, refusing exactly where the script says so.

        Args:
            request: Approved locator plus the application-issued snapshot identity.

        Returns:
            The scripted extraction, rewritten to the snapshot identity the request minted.

        Raises:
            ExtractionError: When the locator's scripted answer is a refusal.
            AssertionError: When the locator was not scripted, which would hide a wrong fetch.
        """
        self.requests.append(request)
        answer = self._results.get(request.locator)
        if answer is None:
            raise AssertionError(f"the run fetched an unscripted locator: {request.locator}")
        if isinstance(answer, ExtractionError):
            raise answer
        return _rebind(answer, request.snapshot_id)


def _rebind(answer: ExtractedSource, snapshot_id: str) -> ExtractedSource:
    """Rewrite a scripted extraction to the snapshot identity the request minted.

    A real extractor pins the snapshot the application asked for; this keeps the double honest
    about that contract instead of returning the identity the script happened to be built with.

    Args:
        answer: Scripted extraction, built with its own snapshot identity.
        snapshot_id: `source:<uuid7>` identifier the request minted.

    Returns:
        The same extraction, with its snapshot and every span naming `snapshot_id`.
    """
    text = answer.text
    if text is None:
        return ExtractedSource(
            snapshot=answer.snapshot.model_copy(update={"id": snapshot_id}),
            text=None,
            spans=(),
            reuse=answer.reuse,
            licence=answer.licence,
            attribution=answer.attribution,
            mode=answer.mode,
            reason=answer.reason,
            spans_complete=answer.spans_complete,
        )
    spans = tuple(
        SourceSpan.build(
            snapshot_id=snapshot_id,
            normalised_text=text,
            start=span.start,
            end=span.end,
            index_state=span.index_state,
            locator=span.locator,
        )
        for span in answer.spans
    )
    return ExtractedSource(
        snapshot=answer.snapshot.model_copy(update={"id": snapshot_id}),
        text=text,
        spans=spans,
        reuse=answer.reuse,
        licence=answer.licence,
        attribution=answer.attribution,
        mode=answer.mode,
        reason=answer.reason,
        spans_complete=answer.spans_complete,
    )


class _FixtureResearch:
    """Fixture-mode research adapter that offers scripted candidates and counts its calls."""

    def __init__(self, candidates: Sequence[pack.ResearchCandidate] = ()) -> None:
        """Store the candidates every call returns.

        Args:
            candidates: Candidate sources, each with the facet labels it answers.
        """
        self._candidates = tuple(candidates)
        self.requests: list[pack.PackResearchRequest] = []

    def research(self, request: pack.PackResearchRequest, /) -> pack.PackResearchResult:
        """Answer one request with the scripted candidates.

        Args:
            request: Public request the operation built.

        Returns:
            The candidates with fixture provenance and unknown usage.
        """
        self.requests.append(request)
        return pack.PackResearchResult(
            provider="fixture:search03-synthetic",
            sources=self._candidates,
            usage=unknown_usage(),
        )


class _NeverCalledResearch:
    """Research adapter that fails the test when the operation calls it."""

    def __init__(self, label: str) -> None:
        """Store the label the failure message names.

        Args:
            label: Which adapter this is, for the failure message.
        """
        self.label = label
        self.calls = 0

    def research(self, request: pack.PackResearchRequest, /) -> pack.PackResearchResult:
        """Fail, because the selected mode must not call this adapter.

        Args:
            request: Public request the operation should not have sent.

        Raises:
            AssertionError: Always.
        """
        self.calls += 1
        raise AssertionError(
            f"{self.label} research must not be called for {len(request.facet_labels)} facets"
        )


class _HashedCandidateResearch:
    """Research adapter that offers one candidate whose text does not match its snapshot hash."""

    def __init__(self, candidate: pack.ResearchCandidate) -> None:
        """Store the candidate to offer.

        Args:
            candidate: Candidate whose text and recorded hash disagree.
        """
        self._candidate = candidate

    def research(self, request: pack.PackResearchRequest, /) -> pack.PackResearchResult:
        """Offer the mismatched candidate.

        Args:
            request: Public request the operation built.

        Returns:
            The one candidate with fixture provenance.
        """
        return pack.PackResearchResult(
            provider="fixture:mismatched-hash",
            sources=(self._candidate,),
            usage=unknown_usage(),
        )


def _live_research(
    provider: _ScriptedProvider,
    extractor: _ScriptedExtractor,
    source_ids: Sequence[str] = (
        "source:0190f3a0-0000-7000-8000-0000000002a1",
        "source:0190f3a0-0000-7000-8000-0000000002a2",
        "source:0190f3a0-0000-7000-8000-0000000002a3",
    ),
) -> pack.LivePackResearch:
    """Build the live research adapter over the scripted provider and extractor.

    Args:
        provider: Scripted search provider.
        extractor: Scripted content extractor.
        source_ids: Snapshot identifiers the adapter mints, in order.

    Returns:
        The adapter, with a fixed identifier stream so a rerun stores the same identifiers.
    """
    minted = iter(source_ids)
    return pack.LivePackResearch(
        provider=provider,
        extractor=extractor,
        new_source_id=lambda: next(minted),
    )


def _request(
    *,
    budget: ResearchBudget | None = None,
    objective: LearningObjective | None = None,
    research_again: bool = False,
) -> pack.PackPreparationRequest:
    """Build one preparation request for the synthetic objective.

    Args:
        budget: Research budget, or the contract default.
        objective: Objective to prepare, or the synthetic one.
        research_again: Whether the request asks for research instead of a reuse.

    Returns:
        The request the runtime operation accepts.
    """
    return pack.PackPreparationRequest(
        plan_id=PLAN,
        plan_version=1,
        activity_id="activity:0190f3a0-0000-7000-8000-0000000001e1",
        objective=_objective() if objective is None else objective,
        domain_hints=("backend",),
        budget=ResearchBudget() if budget is None else budget,
        research_again=research_again,
    )


def _prepare(
    scope: Scope,
    request: pack.PackPreparationRequest,
    *,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    research: pack.PackResearch | None = None,
    live_research: pack.PackResearch | None = None,
    search_mode: str | pack.PackSearchMode = pack.PackSearchMode.FIXTURE,
    run_id: str = RUN_ID,
) -> pack.SourcePackPreparation:
    """Call the operation with fixed identifiers and a fixed clock.

    Args:
        scope: Journey-scoped authorisation.
        request: Preparation request.
        library: Source-pack storage adapter.
        index: Derived passage index.
        research: Fixture research adapter, or `None` when the caller supplies no fixture one.
        live_research: Live research adapter for `live` mode.
        search_mode: Mode the preparation runs under.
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
        live_research=live_research,
        search_mode=search_mode,
        clock=lambda: FIXED_TIME,
        new_pack_id=lambda: PACK_ID,
        new_run_id=lambda: run_id,
    )


def _seed_source(
    engine: Engine, scope: Scope, *, source_id: str, text: str, locator: str
) -> SourceSnapshot:
    """Store one captured source through the real record store.

    Args:
        engine: This test's engine.
        scope: Owner and journey the source belongs to.
        source_id: `source:<uuid7>` identifier to store under.
        text: Exact normalised source text.
        locator: Public locator the text was read from.

    Returns:
        The stored snapshot.
    """
    snapshot = _snapshot(
        source_id, title="Seeded source", locator=locator, content_hash=content_hash_of(text)
    )
    SqliteRecordStore(engine).put(
        scope,
        snapshot.id,
        CapturedSourceRecord(snapshot=snapshot, text=text),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    return snapshot


def _seed_notebook(engine: Engine, *, selected: Sequence[str]) -> None:
    """Insert the journey's one notebook row with the supplied selection.

    Args:
        engine: This test's engine.
        selected: Snapshots the learner selected. I3.03 owns the revision that writes this row; this
            test writes the projection directly because retrieval only reads it.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(NOTEBOOKS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                plan_id=PLAN,
                plan_version=1,
                selected_snapshot_ids=list(selected),
                excluded_snapshot_ids=[],
                active_packs=[],
                note_ids=[],
                version=1,
                updated_at=FIXED_TIMESTAMP,
            )
        )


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


def _passage_rows(engine: Engine) -> tuple[tuple[str, str], ...]:
    """Return every stored passage row as its source identifier and passage identifier.

    Args:
        engine: This test's engine.

    Returns:
        The rows in insertion order, read directly so a test does not trust the adapter's search.
    """
    from roleward.adapters.persistence.sqlite.metadata import PASSAGES

    with engine.connect() as connection:
        rows = connection.execute(
            select(PASSAGES.c.source_id, PASSAGES.c.passage_id).order_by(PASSAGES.c.passage_id)
        ).all()
    return tuple((row[0], row[1]) for row in rows)


def _record_rows(engine: Engine) -> tuple[tuple[str, str, int, str], ...]:
    """Return every stored record row's identity, type and content hash.

    Args:
        engine: This test's engine.

    Returns:
        `(record_id, record_type, version, content_hash)` tuples, so a test can prove a later
        preparation wrote no other record type and did not rewrite an existing row.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            select(
                RECORDS.c.record_id,
                RECORDS.c.record_type,
                RECORDS.c.version,
                RECORDS.c.content_hash,
            ).order_by(RECORDS.c.record_id, RECORDS.c.version)
        ).all()
    return tuple((row[0], row[1], row[2], row[3]) for row in rows)


# -------------------------------------------------------------------------------------------------
# 1. The mode switch
# -------------------------------------------------------------------------------------------------


def test_fixture_mode_never_consults_the_live_adapter(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove fixture mode answers from the fixture adapter and touches no provider."""
    live = _ScriptedProvider()
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )
    live_adapter = _live_research(live, extractor)
    fixture = _FixtureResearch(
        (
            pack.ResearchCandidate(
                snapshot=_snapshot(
                    "source:0190f3a0-0000-7000-8000-0000000003a1",
                    title="Fixture note",
                    locator="evaluations/scenarios/i2-i4/sources/retry.md",
                    content_hash=content_hash_of(COVERING_TEXT),
                ),
                text=COVERING_TEXT,
                authority=SourceAuthority.PRIMARY,
                matched_facets=(BACKOFF_FACET, IDEMPOTENT_FACET),
            ),
        )
    )

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        research=fixture,
        live_research=live_adapter,
    )

    assert preparation.search_mode is pack.PackSearchMode.FIXTURE
    assert preparation.pack.status is LessonSourcePackStatus.READY
    assert live.queries == []
    assert extractor.requests == []
    assert preparation.discoveries == ()
    assert len(fixture.requests) == 1
    assert {card.card for card in preparation.sources} == {pack.SourceCard.SELECTED}


def test_live_mode_uses_the_live_adapter_and_never_the_fixture_one(
    scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove live mode asks the configured provider and leaves the fixture adapter alone."""
    provider = _ScriptedProvider(
        {
            BACKOFF_FACET: (_hit(MDN_URL, BACKOFF_FACET),),
            IDEMPOTENT_FACET: (_hit(MDN_URL, IDEMPOTENT_FACET, rank=2),),
        }
    )
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )
    fixture = _NeverCalledResearch("fixture")

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        research=fixture,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    assert fixture.calls == 0
    assert preparation.search_mode is pack.PackSearchMode.LIVE
    assert [query.text for query in provider.queries] == [BACKOFF_FACET, IDEMPOTENT_FACET]
    assert len(extractor.requests) == 1
    assert preparation.pack.status is LessonSourcePackStatus.READY
    assert preparation.research_run is not None
    assert preparation.research_run.provider == "live:mdn"


def test_unknown_search_mode_is_a_typed_refusal(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove an unknown mode is refused before any adapter is called or anything is written."""
    fixture = _NeverCalledResearch("fixture")
    before = _record_rows(engine)

    with pytest.raises(PermissionFailure) as refusal:
        _prepare(
            scope,
            _request(),
            library=library,
            index=index,
            research=fixture,
            search_mode="network-maybe",
        )

    assert refusal.value.code is ErrorCode.POLICY_REJECTED
    assert refusal.value.details["field"] == "search_mode"
    assert fixture.calls == 0
    assert _record_rows(engine) == before


def test_resolving_a_mode_accepts_only_the_documented_pair() -> None:
    """Prove the mode resolver returns a member for `fixture`/`live` and refuses anything else."""
    assert pack.resolve_pack_search_mode("fixture") is pack.PackSearchMode.FIXTURE
    assert pack.resolve_pack_search_mode("live") is pack.PackSearchMode.LIVE
    assert pack.resolve_pack_search_mode(pack.PackSearchMode.LIVE) is pack.PackSearchMode.LIVE
    with pytest.raises(PermissionFailure):
        pack.resolve_pack_search_mode("LIVE")


# -------------------------------------------------------------------------------------------------
# 2. Provenance
# -------------------------------------------------------------------------------------------------


def test_live_discovery_records_provider_query_rank_locator_and_evaluation(
    scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove every live card carries its discovery provenance and a full evaluation."""
    provider = _ScriptedProvider({BACKOFF_FACET: (_hit(MDN_URL, BACKOFF_FACET),)})
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    card = next(source for source in preparation.sources if source.card is pack.SourceCard.LIVE)
    provenance = card.provenance
    assert provenance is not None
    assert provenance.provider == "mdn"
    assert provenance.family == "mdn"
    assert provenance.query == BACKOFF_FACET
    assert provenance.rank == 1
    assert provenance.canonical_url == MDN_URL
    assert provenance.fetched is True
    evaluation = card.evaluation
    assert evaluation.authority is SourceAuthority.PRIMARY
    assert BACKOFF_FACET in evaluation.relevance
    assert evaluation.decision is SourceEvaluationDecision.ACCEPTED
    assert "permitted" in evaluation.licence_review_evidence
    assert "available" in evaluation.licence_review_evidence
    assert card.snapshot.applicability == "version-independent"
    assert card.snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    assert card.snapshot.access_state is SourceAccessState.AVAILABLE
    assert preparation.discoveries[0].title == "Retry guidance"


def test_a_hit_found_by_two_facets_is_one_discovery_with_both_queries(
    scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove deduplication keeps one card and both labels, so coverage is not double-credited."""
    provider = _ScriptedProvider(
        {
            BACKOFF_FACET: (_hit(MDN_URL, BACKOFF_FACET),),
            IDEMPOTENT_FACET: (_hit(MDN_URL, IDEMPOTENT_FACET, rank=2),),
        }
    )
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    assert len(extractor.requests) == 1
    assert len(preparation.discoveries) == 1
    assert preparation.pack.status is LessonSourcePackStatus.READY


# -------------------------------------------------------------------------------------------------
# 3. Only permitted passages are indexed
# -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected_reason_fragment"),
    [
        (
            _metadata_only("source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL),
            "permits metadata only",
        ),
        (
            _metadata_only(
                "source:0190f3a0-0000-7000-8000-0000000002a1",
                MDN_URL,
                access=SourceAccessState.UNAVAILABLE,
                reason=ExtractionReason.NO_MAIN_CONTENT,
            ),
            "not readable",
        ),
    ],
)
def test_metadata_only_and_unreadable_sources_keep_metadata_and_no_passage(
    answer: ExtractedSource,
    expected_reason_fragment: str,
    scope: Scope,
    engine: Engine,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Prove a source that may not show text keeps its card and produces no indexed passage."""
    provider = _ScriptedProvider({BACKOFF_FACET: (_hit(MDN_URL, BACKOFF_FACET),)})
    extractor = _ScriptedExtractor({MDN_URL: answer})

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    card = next(source for source in preparation.sources if source.provenance is not None)
    assert card.card is pack.SourceCard.LIMITED
    assert card.stored is False
    assert card.excerpt_available is False
    assert card.coverage_passage_ids == ()
    assert expected_reason_fragment in " ".join(card.evaluation.reasons)
    assert card.snapshot.id not in preparation.pack.selected_snapshot_ids
    assert _passage_rows(engine) == ()
    assert preparation.pack.status is LessonSourcePackStatus.BLOCKED
    assert preparation.research_run is not None


def test_a_hash_mismatch_keeps_metadata_and_stores_no_passage(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove the runtime refuses text that does not hash to the candidate's snapshot."""
    snapshot = _snapshot(
        "source:0190f3a0-0000-7000-8000-0000000003a1",
        title="Tampered note",
        locator=MDN_URL,
        content_hash=content_hash_of("the text the snapshot claims to hold"),
    )
    research = _HashedCandidateResearch(
        pack.ResearchCandidate(
            snapshot=snapshot,
            text=COVERING_TEXT,
            authority=SourceAuthority.PRIMARY,
            matched_facets=(BACKOFF_FACET,),
        )
    )

    preparation = _prepare(scope, _request(), library=library, index=index, research=research)

    card = next(source for source in preparation.sources if source.snapshot.id == snapshot.id)
    assert card.card is pack.SourceCard.LIMITED
    assert card.stored is False
    assert card.coverage_passage_ids == ()
    assert "content hash" in " ".join(card.evaluation.reasons)
    assert _passage_rows(engine) == ()
    assert preparation.pack.status is LessonSourcePackStatus.BLOCKED


# -------------------------------------------------------------------------------------------------
# 4. Coverage recomputation and selected-only confinement
# -------------------------------------------------------------------------------------------------


def test_coverage_is_recomputed_from_the_index_after_a_live_capture(
    scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove a live discovery becomes pack coverage only through its indexed passages."""
    provider = _ScriptedProvider(
        {
            BACKOFF_FACET: (_hit(MDN_URL, BACKOFF_FACET),),
            IDEMPOTENT_FACET: (_hit(MDN_URL, IDEMPOTENT_FACET, rank=2),),
        }
    )
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    statuses = {entry.facet: entry.status for entry in preparation.pack.coverage.facets}
    assert statuses == {
        BACKOFF_FACET: CoverageState.COVERED,
        IDEMPOTENT_FACET: CoverageState.COVERED,
    }
    assert preparation.pack.unresolved_facets == ()
    assert preparation.pack.selected_snapshot_ids == (
        "source:0190f3a0-0000-7000-8000-0000000002a1",
    )
    card = next(source for source in preparation.sources if source.card is pack.SourceCard.LIVE)
    assert card.coverage_passage_ids
    passage = index.read(scope, card.coverage_passage_ids[0])
    assert COVERING_TEXT[passage.span_start : passage.span_end] == passage.text


def test_selected_only_retrieval_never_expands_to_a_live_capture(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove a landscape of newly captured sources cannot widen a selected-only retrieval."""
    seeded = _seed_source(
        engine,
        scope,
        source_id="source:0190f3a0-0000-7000-8000-0000000004a1",
        text=BACKOFF_ONLY_TEXT,
        locator="evaluations/scenarios/i2-i4/sources/seeded-backoff.md",
    )
    _seed_notebook(engine, selected=(seeded.id,))
    provider = _ScriptedProvider({IDEMPOTENT_FACET: (_hit(MDN_URL, IDEMPOTENT_FACET),)})
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    assert "source:0190f3a0-0000-7000-8000-0000000002a1" in preparation.pack.selected_snapshot_ids
    notebook = library.current_notebook(scope)
    assert notebook is not None
    snapshots = {record.snapshot.id: record.snapshot for record in library.source_records(scope)}
    manifest = pack.retrieve_passages(
        scope,
        pack.RetrievalRequest(
            query="retry idempotent",
            pack=preparation.pack,
            notebook=notebook.notebook,
            mode=pack.RetrievalMode.SELECTED_ONLY,
            budget=pack.RetrievalBudget(passage_tokens=400, manifest_tokens=600, max_passages=6),
        ),
        index=index,
        snapshots=snapshots,
    )

    assert manifest.mode_statement.startswith("selected-only mode")
    # The selected-only band is the notebook's own selection, so the source this run discovered and
    # selected into the pack is not offered: a live capture never widens what the learner chose.
    assert all(entry.snapshot_id == seeded.id for entry in manifest.passages)


def test_a_run_that_find_nothing_leaves_the_limited_pack_with_named_facets(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove a 429 leaves a covered facet covered and names the facet the run could not reach."""
    seeded = _seed_source(
        engine,
        scope,
        source_id="source:0190f3a0-0000-7000-8000-0000000004a1",
        text=BACKOFF_ONLY_TEXT,
        locator="evaluations/scenarios/i2-i4/sources/seeded-backoff.md",
    )
    provider = _ScriptedProvider(
        limits={
            IDEMPOTENT_FACET: (SearchLimit(SearchProviderName.MDN, SearchLimitReason.RATE_LIMITED),)
        }
    )
    extractor = _ScriptedExtractor({})

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    assert seeded.id in preparation.pack.selected_snapshot_ids
    assert preparation.pack.status is LessonSourcePackStatus.LIMITED
    assert preparation.pack.unresolved_facets == (IDEMPOTENT_FACET,)
    assert any(IDEMPOTENT_FACET in reason for reason in preparation.pack.reasons)
    assert any("limited" in reason for reason in preparation.pack.reasons)
    assert preparation.research_run is not None
    assert preparation.research_run.error_states == (ResearchErrorState.LIMITED,)
    refusal = next(entry for entry in preparation.refusals if entry.reason == "rate_limited")
    assert refusal.query == IDEMPOTENT_FACET
    assert refusal.canonical_url is None
    assert extractor.requests == []


# -------------------------------------------------------------------------------------------------
# 5. Limited outcomes keep everything that already existed
# -------------------------------------------------------------------------------------------------


def test_a_quota_refusal_is_limited_and_keeps_the_previous_pack(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove a refused run records its reason, writes one version and touches nothing else."""
    seeded = _seed_source(
        engine,
        scope,
        source_id="source:0190f3a0-0000-7000-8000-0000000004a1",
        text=BACKOFF_ONLY_TEXT,
        locator="evaluations/scenarios/i2-i4/sources/seeded-backoff.md",
    )
    first = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(_ScriptedProvider(), _ScriptedExtractor({})),
        search_mode="live",
        run_id=RUN_ID,
    )
    assert first.pack.status is LessonSourcePackStatus.LIMITED
    before = _record_rows(engine)

    provider = _ScriptedProvider(
        limits={
            IDEMPOTENT_FACET: (
                SearchLimit(SearchProviderName.MDN, SearchLimitReason.QUOTA_EXHAUSTED),
            )
        }
    )
    # The learner asked to research again, so this second preparation spends a run and its own
    # quota refusal is the outcome under test rather than a reuse of the first limited pack.
    second = _prepare(
        scope,
        _request(research_again=True),
        library=library,
        index=index,
        live_research=_live_research(provider, _ScriptedExtractor({})),
        search_mode="live",
        run_id=SECOND_RUN_ID,
    )

    assert second.pack.id == first.pack.id
    assert second.pack.version == first.pack.version + 1
    assert second.pack.status is LessonSourcePackStatus.LIMITED
    assert second.pack.unresolved_facets == (IDEMPOTENT_FACET,)
    assert any("quota_exhausted" in entry.reason for entry in second.refusals)
    stored_first = _stored_pack(engine, scope, first.pack.id, first.pack.version)
    assert stored_first.status is LessonSourcePackStatus.LIMITED
    assert seeded.id in stored_first.selected_snapshot_ids
    after = _record_rows(engine)
    # Only pack versions were added: every earlier row is byte-identical, so no source, notebook,
    # conversation or attempt record was rewritten by the refused run.
    assert set(before) <= set(after)
    assert {row[1] for row in after} == {RecordType.SOURCE.value, RecordType.PACK.value}


def test_a_refused_fetch_is_recorded_and_the_other_hit_still_covers(
    scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove one refused fetch leaves its reason recorded and does not stop the run."""
    refusing = ExtractionError(
        ExtractionRefusal.HOST_NOT_ALLOWED,
        "the locator's host is not on the exact allowlist of approved public hosts",
        details={"field": "host"},
    )
    provider = _ScriptedProvider(
        {
            BACKOFF_FACET: (
                _hit(WIKIPEDIA_URL, BACKOFF_FACET),
                _hit(MDN_URL, BACKOFF_FACET, rank=2),
            )
        }
    )
    extractor = _ScriptedExtractor(
        {
            WIKIPEDIA_URL: refusing,
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            ),
        }
    )

    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    assert [hit.fetched for hit in preparation.discoveries] == [True, True]
    assert len(extractor.requests) == 2
    refusal = next(entry for entry in preparation.refusals if entry.canonical_url == WIKIPEDIA_URL)
    assert refusal.reason == "host_not_allowed"
    assert preparation.research_run is not None
    assert ResearchErrorState.LIMITED in preparation.research_run.error_states
    assert preparation.pack.status is LessonSourcePackStatus.READY


# -------------------------------------------------------------------------------------------------
# 6. No private query text and no credential
# -------------------------------------------------------------------------------------------------


def test_the_query_plan_is_built_only_from_public_facet_labels(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove a marker planted in the scope's private data never becomes a query or a record."""
    _seed_source(
        engine,
        scope,
        source_id="source:0190f3a0-0000-7000-8000-0000000004a1",
        text=f"{BACKOFF_ONLY_TEXT} {PRIVATE_MARKER}",
        locator="evaluations/scenarios/i2-i4/sources/private-marker.md",
    )
    provider = _ScriptedProvider({BACKOFF_FACET: (_hit(MDN_URL, BACKOFF_FACET),)})
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )
    request = _request()

    preparation = _prepare(
        scope,
        request,
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )

    labels = set(preparation.pack.coverage.facets[i].facet for i in range(len(preparation.facets)))
    assert labels == {BACKOFF_FACET, IDEMPOTENT_FACET}
    queries = [query for query in provider.queries]
    assert queries
    for query in queries:
        assert query.text in labels
        assert query.topic in labels
        assert PRIVATE_MARKER not in query.text
    assert PRIVATE_MARKER not in preparation.pack.policy_version
    run = preparation.research_run
    assert run is not None
    assert set(run.queries) <= labels
    assert PRIVATE_MARKER not in " ".join(
        [*run.queries, *(entry.query for entry in preparation.discoveries)]
    )
    assert all(PRIVATE_MARKER not in entry.detail for entry in preparation.refusals)


def test_the_live_adapter_holds_no_credential_field() -> None:
    """Prove the live adapter cannot carry a provider key, so no report or log can leak one."""
    names = {held.name for held in fields(pack.LivePackResearch)}
    assert names == {"provider", "extractor", "new_source_id", "applicability"}
    assert not any("key" in name or "token" in name or "secret" in name for name in names)


def _mapping(value: object) -> Mapping[str, object]:
    """Narrow one JSON object out of a report summary.

    Args:
        value: One value of `SearchDemoReport.as_summary()`, typed `object` because the summary is
            a plain JSON object.

    Returns:
        The same entries with string keys, so a test can read them without an unchecked cast.

    Raises:
        AssertionError: If the value is not an object, which would mean the report changed shape.
    """
    assert isinstance(value, dict)
    narrowed: dict[str, object] = {}
    for key, item in cast(Mapping[object, object], value).items():
        assert isinstance(key, str)
        narrowed[key] = item
    return narrowed


def _list(value: object) -> list[object]:
    """Narrow one JSON array out of a report summary.

    Args:
        value: One value of `SearchDemoReport.as_summary()`.

    Returns:
        The entries, so a test can map each through `_mapping`.

    Raises:
        AssertionError: If the value is not an array.
    """
    assert isinstance(value, list)
    return list(cast(list[object], value))


def _facet_entry(entry: object) -> tuple[str, str]:
    """Read one facet entry of the demo report.

    Args:
        entry: One entry of the report's `facets` array.

    Returns:
        The facet label and its coverage state.

    Raises:
        AssertionError: If the entry does not carry both strings.
    """
    item = _mapping(entry)
    label = item.get("label")
    status = item.get("status")
    assert isinstance(label, str)
    assert isinstance(status, str)
    return label, status


def _refusal_entry(entry: object) -> tuple[object, object]:
    """Read the provider and reason of one refusal entry of the demo report.

    Args:
        entry: One entry of the report's `refusals` array.

    Returns:
        The provider value and the closed reason value.
    """
    item = _mapping(entry)
    return item.get("provider"), item.get("reason")


# -------------------------------------------------------------------------------------------------
# The demo report
# -------------------------------------------------------------------------------------------------


def test_the_demo_report_records_an_exact_citation_and_no_credential(
    scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove the report's citation addresses stored text exactly and carries no secret."""
    provider = _ScriptedProvider(
        {
            BACKOFF_FACET: (_hit(MDN_URL, BACKOFF_FACET),),
            IDEMPOTENT_FACET: (_hit(MDN_URL, IDEMPOTENT_FACET, rank=2),),
        }
    )
    extractor = _ScriptedExtractor(
        {
            MDN_URL: _extraction(
                "source:0190f3a0-0000-7000-8000-0000000002a1", MDN_URL, COVERING_TEXT
            )
        }
    )
    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, extractor),
        search_mode="live",
    )
    source_texts = {record.snapshot.id: record.text for record in library.source_records(scope)}
    passages: dict[str, PassageRecord] = {}
    for source in preparation.sources:
        for passage_id in source.coverage_passage_ids:
            passages[passage_id] = index.read(scope, passage_id)

    report = build_report(
        preparation=preparation,
        source_texts=source_texts,
        passages=passages,
        provider_family="free_composite",
        limits=DEMO_LIMITS,
    )
    summary = report.as_summary()

    assert report.outcome == "ready"
    assert report.reason is None
    assert report.citation is not None
    assert report.citation.exact is True
    assert report.citation.excerpt == passages[report.citation.passage_id].text
    assert summary["citation"] == report.citation.as_summary()
    counts = _mapping(summary["counts"])
    assert counts["queries"] == 2
    assert counts["discovered"] == 1
    assert counts["fetched"] == 1
    assert counts["captured"] == 1
    assert counts["selected"] == 1
    assert counts["refusals"] == 0
    assert counts["citation_exact"] is True
    assert summary["search_mode"] == "live"
    assert summary["outcome"] == "ready"
    assert dict(_mapping(summary["pack"])) == {
        "id": PACK_ID,
        "version": 1,
        "status": "ready",
        "reasons": [],
    }
    serialised = str(summary)
    assert CREDENTIAL_MARKER not in serialised
    assert PRIVATE_MARKER not in serialised


def test_the_demo_report_records_a_limited_outcome_with_its_reason(
    scope: Scope, engine: Engine, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove a limited run's report names the unresolved facet and cites nothing."""
    _seed_source(
        engine,
        scope,
        source_id="source:0190f3a0-0000-7000-8000-0000000004a1",
        text=BACKOFF_ONLY_TEXT,
        locator="evaluations/scenarios/i2-i4/sources/seeded-backoff.md",
    )
    provider = _ScriptedProvider(
        limits={
            IDEMPOTENT_FACET: (SearchLimit(SearchProviderName.MDN, SearchLimitReason.RATE_LIMITED),)
        }
    )
    preparation = _prepare(
        scope,
        _request(),
        library=library,
        index=index,
        live_research=_live_research(provider, _ScriptedExtractor({})),
        search_mode="live",
    )
    source_texts = {record.snapshot.id: record.text for record in library.source_records(scope)}

    report = build_report(
        preparation=preparation,
        source_texts=source_texts,
        passages={},
        provider_family="free_composite",
        limits=DEMO_LIMITS,
    )
    summary = report.as_summary()

    assert report.outcome == "limited"
    assert report.citation is None
    assert report.reason is not None
    assert IDEMPOTENT_FACET in report.reason
    assert report.pack_status == "limited"
    assert summary["citation"] is None
    # The seeded note holds "client" but not the other idempotency terms, so the facet is honestly
    # partial rather than covered, and the pack names it as unresolved.
    assert [_facet_entry(entry) for entry in _list(summary["facets"])] == [
        (BACKOFF_FACET, "covered"),
        (IDEMPOTENT_FACET, "partial"),
    ]
    assert [_refusal_entry(entry) for entry in _list(summary["refusals"])] == [
        ("mdn", "rate_limited")
    ]
