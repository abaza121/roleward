"""I3.04: lexical retrieval, version applicability, token budgets and the context manifest.

Every test proves one clause of the card:

* scope is applied before the search and again before the context is built: a foreign or excluded
  passage that a downstream change hands retrieval never reaches the ranking, and the omission that
  reports it names no foreign identifier (D-06);
* the frozen pack's own selection ranks before the eligible library, and each entry's reason says
  which band it came from;
* selected-only mode retrieves nothing outside the notebook selection, and the manifest states the
  mode it honoured;
* a passage of a version the objective does not target is omitted with that reason rather than
  silently preferred, and a version-independent passage is kept with its caveat;
* a duplicate span and an equivalent text appear once, with the surviving identifier and the cause
  the other copy was dropped for;
* the passage and manifest allotments are enforced, every unaffordable passage becomes an omission
  with its reason, and a mandatory rubric or contradicting passage is named rather than truncated;
* the manifest names every kept passage's identifier, snapshot version, pack version, rank, offsets,
  token share and reason, carries the mode, the budget and its omissions, and validates as the
  frozen `RetrievalManifest` a tutor turn records;
* ranking and manifest construction are pure: the same candidate set in any order yields the same
  manifest, because the order is total and nothing reads a clock or a random value.

The data is synthetic and fixed: identifiers, texts, applicability strings, target version and
budgets are literals, and no test reads the wall clock, calls a model, a search provider or the
network. Databases are real migrated files copied from the session template, so the passage index,
its FTS5 statements and its scope filters run under the same settings as the demo deployment. The
one injected failure is `_LeakingIndex`, which returns rows the real statements already refuse, so
the second filter is proved against a realistic downstream defect.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, insert

from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS
from roleward.engine.contracts.enums import CoverageState
from roleward.engine.contracts.notebook import (
    ContextBudget,
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    LessonSourcePack,
    LessonSourcePackStatus,
    ManifestPassage,
    OmissionKind,
    PassageOrigin,
    RetrievalManifest,
    RetrievalOmission,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
    normalise_source_text,
)
from roleward.engine.ports.passages import (
    MAX_QUERY_TERMS,
    PassageQuery,
    PassageRecord,
    fts_match_expression,
    query_terms,
)
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime import notebook
from roleward.engine.runtime.input_text import NormalisedText

#: Synthetic principals, journeys and records. Every identifier is a literal, so no test mints one.
OWNER: Final[str] = "owner:i3-retrieval"
FOREIGN_OWNER: Final[str] = "owner:i3-retrieval-foreign"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000003a1"
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000003a2"
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000003b1"
PACK: Final[str] = "pack:0190f3a0-0000-7000-8000-0000000003c1"
ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-0000000003c2"
OBJECTIVE: Final[str] = "objective:i3-retrieval-fixture"
FACET: Final[str] = "a retry is bounded by a backoff budget"
TARGET_VERSION: Final[str] = "Python 3.11"

#: One captured source per retrieval question this module asks.
PACK_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003d1"
LIBRARY_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003d2"
OTHER_VERSION_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003d3"
INDEPENDENT_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003d4"
MIRROR_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003d5"
EXCLUDED_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003d6"
FOREIGN_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003d7"

#: The exact stored texts. Each is one chunk and holds a word only it holds, so one search isolates
#: one source; the mirror repeats the pack text on purpose, to prove equivalent text is
#: deduplicated.
PACK_TEXT: Final[str] = "Retry with backoff so a transient failure is repeated once."
LIBRARY_TEXT: Final[str] = "Backoff with jitter and a retry limit keeps a caller alive."
OTHER_VERSION_TEXT: Final[str] = "Backoff guidance for the newest release only."
INDEPENDENT_TEXT: Final[str] = "Jitter is a general technique for spreading load."
EXCLUDED_TEXT: Final[str] = "Retry backoff jitter on the excluded page."
FOREIGN_TEXT: Final[str] = "Retry backoff jitter on a foreign page."

#: The applicability each source states. Only `OTHER_VERSION_SOURCE` names another version.
TARGET_APPLICABILITY: Final[str] = "Python 3.11"
OTHER_APPLICABILITY: Final[str] = "Python 3.12"
INDEPENDENT_APPLICABILITY: Final[str] = "General technique, no version stated"

#: The one instant every stored row is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The query every retrieval asks, and the three terms it contributes.
QUERY: Final[str] = "retry backoff jitter"
QUERY_TERMS: Final[tuple[str, ...]] = ("retry", "backoff", "jitter")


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
    """Seed two owners with one journey each, and return the retrieval scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner-and-journey authorisation every read takes first.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, FOREIGN_OWNER):
            connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))
        for journey_id, owner_id in ((JOURNEY, OWNER), (FOREIGN_JOURNEY, FOREIGN_OWNER)):
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status="active",
                    title="Synthetic I3 retrieval journey",
                    target_date=None,
                    hours_per_week=6,
                    capacity_minutes=[360, 360],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def foreign_scope() -> Scope:
    """Return the other owner's journey scope, which may never leak into a retrieval.

    Returns:
        The authorisation the foreign source is captured and indexed under.
    """
    return Scope(owner_id=FOREIGN_OWNER, journey_id=FOREIGN_JOURNEY)


@pytest.fixture()
def library(engine: Engine) -> SqliteNotebookLibrary:
    """Build the notebook adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the synthetic sources are captured through.
    """
    return SqliteNotebookLibrary(engine)


@pytest.fixture()
def index(engine: Engine) -> SqlitePassageIndex:
    """Build the derived passage index with a pinned clock.

    Args:
        engine: This test's engine.

    Returns:
        The index whose passage timestamps are reproducible across runs.
    """
    return SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)


@pytest.fixture()
def corpus(
    scope: Scope, foreign_scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Capture and index every synthetic source of this module, in both scopes.

    Args:
        scope: This test's own owner and journey.
        foreign_scope: The other owner's journey, which one source is captured under.
        library: Source storage.
        index: Derived passage index, rebuilt once per scope after the captures.
    """
    _capture(library, scope, PACK_SOURCE, "Retry budget", PACK_TEXT, TARGET_APPLICABILITY)
    _capture(library, scope, LIBRARY_SOURCE, "Backoff guidance", LIBRARY_TEXT, TARGET_APPLICABILITY)
    _capture(
        library,
        scope,
        OTHER_VERSION_SOURCE,
        "Newest release",
        OTHER_VERSION_TEXT,
        OTHER_APPLICABILITY,
    )
    _capture(
        library,
        scope,
        INDEPENDENT_SOURCE,
        "Jitter note",
        INDEPENDENT_TEXT,
        INDEPENDENT_APPLICABILITY,
    )
    _capture(library, scope, MIRROR_SOURCE, "Retry budget mirror", PACK_TEXT, TARGET_APPLICABILITY)
    _capture(library, scope, EXCLUDED_SOURCE, "Excluded page", EXCLUDED_TEXT, TARGET_APPLICABILITY)
    _capture(
        library,
        foreign_scope,
        FOREIGN_SOURCE,
        "Foreign page",
        FOREIGN_TEXT,
        TARGET_APPLICABILITY,
    )
    index.rebuild(scope)
    index.rebuild(foreign_scope)


class _LeakingIndex(SqlitePassageIndex):
    """Passage index that also returns rows its own statements would refuse.

    It models the failure the second filter exists for: a downstream change — an adapter defect, a
    widened query or a caller that appends to the candidate set — hands retrieval a row the scope,
    the exclusion rule or the current-version rule already refused. Ranking must not trust the first
    filter, so this wrapper returns the real results followed by the injected rows.
    """

    def __init__(self, engine: Engine, *, leaks: Sequence[PassageRecord]) -> None:
        """Wrap one index and store the rows it must smuggle into every result.

        Args:
            engine: This test's engine, already migrated.
            leaks: Passages the real statements would never return for this scope.
        """
        super().__init__(engine, clock=lambda: FIXED_TIME)
        self._leaks = tuple(leaks)

    def search(self, scope: Scope, query: PassageQuery) -> tuple[PassageRecord, ...]:
        """Return the real matches followed by the injected rows.

        Args:
            scope: Owner and journey the real statements are authorised for.
            query: Query text, limit and exclusions.

        Returns:
            The real matches, then every leaked passage, so a caller cannot tell them apart.
        """
        return (*super().search(scope, query), *self._leaks)


def _capture(
    library: SqliteNotebookLibrary,
    scope: Scope,
    source_id: str,
    title: str,
    text: str,
    applicability: str,
    *,
    access_state: SourceAccessState = SourceAccessState.AVAILABLE,
    reuse_policy: SourceReusePolicy = SourceReusePolicy.PERMITTED,
) -> CapturedSourceRecord:
    """Capture one synthetic source whose hash describes its exact text.

    Args:
        library: Source storage the record is written through.
        scope: Owner and journey the source is scoped to.
        source_id: `source:<uuid7>` identifier of the snapshot.
        title: Human-readable title.
        text: Exact text the snapshot's content hash covers.
        applicability: What the source states it applies to.
        access_state: Whether the content could be read.
        reuse_policy: What may be stored and shown from it.

    Returns:
        The captured document, which the index rebuild then chunks.
    """
    stored_text = normalise_source_text(text)
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind="documentation",
            title=title,
            locator=f"https://example.invalid/{title}",
            access_state=access_state,
            reuse_policy=reuse_policy,
            extraction_status="extracted",
            content_hash=NormalisedText(stored_text).content_hash,
            fetched_at=FIXED_TIME,
            applicability=applicability,
            visibility=SourceVisibility.SHARED,
        ),
        text=stored_text,
    )
    library.store_source(scope, record, created_at=FIXED_TIME)
    return record


def _passage(
    index: SqlitePassageIndex, scope: Scope, *, term: str, source_id: str
) -> PassageRecord:
    """Read the one stored passage of one source that holds a given term.

    Args:
        index: The derived passage index.
        scope: Owner and journey the search is authorised for.
        term: Single word that source's text holds.
        source_id: Source the passage must belong to, which separates a source from its mirror.

    Returns:
        The stored passage, so a test can name it in a pack, a request or an assertion.
    """
    matches = tuple(
        passage
        for passage in index.search(scope, PassageQuery(text=term, limit=10))
        if passage.source_id == source_id
    )
    assert len(matches) == 1, f"expected one passage of {source_id} holding {term!r}"
    return matches[0]


def _pack(
    *,
    passage_ids: tuple[str, ...],
    version: int = 1,
    selected: tuple[str, ...] = (PACK_SOURCE,),
    exclusions: tuple[str, ...] = (),
) -> LessonSourcePack:
    """Build one frozen `ready` pack version that cites the supplied passages.

    Args:
        passage_ids: Passages the covered facet cites; the pack's mandatory rubric evidence.
        version: Pack version the payload names.
        selected: Snapshots the pack version selected.
        exclusions: Learner exclusions recorded on the pack.

    Returns:
        A `ready` pack, which by contract carries neither an unresolved facet nor a reason.
    """
    assert passage_ids, "a covered facet names the passages that cover it"
    return LessonSourcePack(
        id=PACK,
        version=version,
        activity_id=ACTIVITY,
        objective_id=OBJECTIVE,
        objective_version=1,
        selected_snapshot_ids=selected,
        coverage=CoverageReport(
            facets=(
                CoverageFacet(facet=FACET, status=CoverageState.COVERED, passage_ids=passage_ids),
            )
        ),
        policy_version=notebook.PACK_SELECTION_POLICY_VERSION,
        user_exclusions=exclusions,
        status=LessonSourcePackStatus.READY,
    )


def _notebook(
    *,
    selected: tuple[str, ...] = (),
    excluded: tuple[str, ...] = (),
) -> LearningNotebook:
    """Build the journey's current notebook selection.

    Args:
        selected: Snapshots the learner selected.
        excluded: Snapshots the learner excluded, disjoint from the selected ones.

    Returns:
        The selection record retrieval reads beside the frozen pack.
    """
    return LearningNotebook(
        journey_id=JOURNEY,
        plan_id=PLAN,
        plan_version=1,
        selected_snapshot_ids=selected,
        excluded_snapshot_ids=excluded,
    )


def _request(
    pack: LessonSourcePack,
    *,
    selection: LearningNotebook | None = None,
    mode: notebook.RetrievalMode = notebook.RetrievalMode.PACK_THEN_LIBRARY,
    target_version: str | None = TARGET_VERSION,
    contradicting: tuple[str, ...] = (),
    budget: notebook.RetrievalBudget | None = None,
) -> notebook.RetrievalRequest:
    """Build one retrieval request with the fixed query every test asks.

    Args:
        pack: Frozen pack version to read.
        selection: Learner's notebook selection, or none.
        mode: Whether the eligible library is offered.
        target_version: Objective target version, or `None` when it states none.
        contradicting: Passages the caller protects as contradicting evidence.
        budget: Allotments to enforce, or this policy's defaults.

    Returns:
        The request `retrieve_passages` and `build_context_manifest` accept.
    """
    return notebook.RetrievalRequest(
        query=QUERY,
        pack=pack,
        notebook=selection,
        mode=mode,
        target_version=target_version,
        contradicting_passage_ids=contradicting,
        budget=notebook.RetrievalBudget() if budget is None else budget,
    )


def _candidate(
    passage: PassageRecord, applicability: str | None = TARGET_APPLICABILITY
) -> notebook.RetrievalCandidate:
    """Wrap one stored passage as a retrieval candidate.

    Args:
        passage: The stored passage.
        applicability: What its source states it applies to, or `None` when unknown.

    Returns:
        The candidate the pure builder accepts.
    """
    return notebook.RetrievalCandidate(passage=passage, applicability=applicability)


def _snapshots(library: SqliteNotebookLibrary, scope: Scope) -> dict[str, SourceSnapshot]:
    """Read the source snapshots of one scope, keyed by identifier.

    Args:
        library: Source storage.
        scope: Owner and journey the read is authorised for.

    Returns:
        The snapshots retrieval reads eligibility and applicability from.
    """
    return {record.snapshot.id: record.snapshot for record in library.source_records(scope)}


def _retrieve(
    scope: Scope,
    request: notebook.RetrievalRequest,
    *,
    index: SqlitePassageIndex,
    library: SqliteNotebookLibrary,
) -> notebook.ContextManifest:
    """Call the retrieval operation with the scope's snapshots.

    Args:
        scope: Owner and journey the retrieval is authorised for.
        request: The request to answer.
        index: The derived passage index, possibly the leaking wrapper.
        library: Source storage the snapshots are read from.

    Returns:
        The context manifest the operation built.
    """
    return notebook.retrieve_passages(
        scope, request, index=index, snapshots=_snapshots(library, scope)
    )


def _kept_ids(manifest: notebook.ContextManifest) -> tuple[str, ...]:
    """Return the passage identifiers a manifest kept, in rank order.

    Args:
        manifest: The manifest to read.

    Returns:
        The kept `span:<uuid7>` identifiers.
    """
    return tuple(entry.span_id for entry in manifest.passages)


def _omission_for(manifest: notebook.ContextManifest, passage_id: str) -> notebook.ContextOmission:
    """Return the one omission that accounts for a passage.

    Args:
        manifest: The manifest to search.
        passage_id: Passage the omission must name.

    Returns:
        The matching omission.

    Raises:
        AssertionError: If the manifest does not name the passage exactly once, which is itself the
            silent omission T24 forbids.
    """
    matches = tuple(omission for omission in manifest.omissions if omission.span_id == passage_id)
    assert len(matches) == 1, f"expected exactly one omission of {passage_id}"
    return matches[0]


def _span_ids(index: SqlitePassageIndex, scope: Scope, term: str) -> set[str]:
    """Return the passage identifiers the real index returns for one term in one scope.

    Args:
        index: The derived passage index.
        scope: Owner and journey the search is authorised for.
        term: Single word to search.

    Returns:
        The matching passage identifiers.
    """
    return {
        passage.passage_id for passage in index.search(scope, PassageQuery(text=term, limit=10))
    }


def test_a_foreign_or_excluded_passage_never_reaches_the_ranking(
    engine: Engine,
    scope: Scope,
    foreign_scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove scope and exclusions are applied before ranking and again before the context."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    excluded = _passage(index, scope, term="excluded", source_id=EXCLUDED_SOURCE)
    foreign = _passage(index, foreign_scope, term="foreign", source_id=FOREIGN_SOURCE)
    leaky = _LeakingIndex(engine, leaks=(foreign, excluded))
    # Selected-only keeps this test's kept list to the one source the question is about, and the
    # learner exclusion is checked before the mode's own screening.
    request = _request(
        _pack(passage_ids=(pack_passage.passage_id,)),
        selection=_notebook(selected=(PACK_SOURCE,), excluded=(EXCLUDED_SOURCE,)),
        mode=notebook.RetrievalMode.SELECTED_ONLY,
    )

    manifest = _retrieve(scope, request, index=leaky, library=library)

    assert _kept_ids(manifest) == (pack_passage.passage_id,)
    excluded_omission = _omission_for(manifest, excluded.passage_id)
    assert excluded_omission.kind is OmissionKind.SCOPE_EXCLUDED
    assert "excluded this source" in excluded_omission.reason
    # The foreign row is counted but never identified: naming it would be the D-06 existence oracle.
    assert all(omission.span_id != foreign.passage_id for omission in manifest.omissions)
    assert all(omission.snapshot_id != FOREIGN_SOURCE for omission in manifest.omissions)
    outside = [
        omission
        for omission in manifest.omissions
        if omission.span_id is None and "outside the authorised" in omission.reason
    ]
    assert len(outside) == 1
    assert outside[0].reason.startswith("1 candidate passage(s)")

    # The first filter is real, and it is the index's own: a foreign scope sees nothing and an
    # exclusion is applied inside the statement that would otherwise return the passage.
    assert _span_ids(index, scope, "foreign") == set()
    assert excluded.passage_id in _span_ids(index, scope, "excluded")
    assert (
        index.search(
            scope,
            PassageQuery(text="excluded", limit=10, exclude_source_ids=(EXCLUDED_SOURCE,)),
        )
        == ()
    )

    # The second filter is independent of the search: the pure builder screens the same rows again,
    # so a candidate set that changed after the search still cannot introduce a row.
    rebuilt = notebook.build_context_manifest(
        scope,
        request,
        (
            _candidate(pack_passage),
            _candidate(foreign),
            _candidate(excluded),
        ),
    )
    assert _kept_ids(rebuilt) == (pack_passage.passage_id,)
    assert all(omission.span_id != foreign.passage_id for omission in rebuilt.omissions)
    assert _omission_for(rebuilt, excluded.passage_id).kind is OmissionKind.SCOPE_EXCLUDED

    # A selection of another journey is refused before a statement runs: it would widen the scope
    # rather than narrow it.
    with pytest.raises(ValueError, match="own journey"):
        _retrieve(
            scope,
            _request(
                _pack(passage_ids=(pack_passage.passage_id,)),
                selection=LearningNotebook(
                    journey_id=FOREIGN_JOURNEY,
                    plan_id=PLAN,
                    plan_version=1,
                    selected_snapshot_ids=(PACK_SOURCE,),
                ),
                mode=notebook.RetrievalMode.SELECTED_ONLY,
            ),
            index=index,
            library=library,
        )


def test_the_selected_pack_is_ranked_before_the_eligible_library(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove a pack passage outranks a library passage that matches more query terms."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    library_passage = _passage(index, scope, term="alive", source_id=LIBRARY_SOURCE)
    request = _request(
        _pack(passage_ids=(pack_passage.passage_id,)),
        selection=_notebook(selected=(PACK_SOURCE,)),
    )

    manifest = _retrieve(scope, request, index=index, library=library)

    assert _kept_ids(manifest)[:2] == (pack_passage.passage_id, library_passage.passage_id)
    assert [entry.rank for entry in manifest.passages][:2] == [1, 2]
    assert [entry.origin for entry in manifest.passages][:2] == [
        PassageOrigin.PACK,
        PassageOrigin.LIBRARY,
    ]
    assert "selected pack passage" in manifest.passages[0].reason
    assert "eligible library passage" in manifest.passages[1].reason
    # The pack passage matched two of three terms and the library one all three, and LKRES §4's
    # retrieval order still puts the lesson's own selection first.
    assert "matched 2 of 3 query terms" in manifest.passages[0].reason
    assert "matched 3 of 3 query terms" in manifest.passages[1].reason
    assert manifest.pack_candidate_count == 1
    assert manifest.library_candidate_count >= 1


def test_selected_only_retrieves_nothing_outside_the_notebook_selection(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove selected-only mode drops the library band and says it honoured the mode."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    library_passage = _passage(index, scope, term="alive", source_id=LIBRARY_SOURCE)
    selection = _notebook(selected=(PACK_SOURCE,))
    pack = _pack(passage_ids=(pack_passage.passage_id,))

    open_manifest = _retrieve(
        scope, _request(pack, selection=selection), index=index, library=library
    )
    closed_manifest = _retrieve(
        scope,
        _request(pack, selection=selection, mode=notebook.RetrievalMode.SELECTED_ONLY),
        index=index,
        library=library,
    )

    assert library_passage.passage_id in _kept_ids(open_manifest)
    assert library_passage.passage_id not in _kept_ids(closed_manifest)
    omitted = _omission_for(closed_manifest, library_passage.passage_id)
    assert omitted.kind is OmissionKind.SCOPE_EXCLUDED
    assert "selected-only mode is on" in omitted.reason
    assert closed_manifest.mode is notebook.RetrievalMode.SELECTED_ONLY
    assert "selected-only mode" in closed_manifest.mode_statement
    assert "no source outside it was retrieved" in closed_manifest.mode_statement
    assert closed_manifest.library_candidate_count == 0


def test_a_passage_of_another_version_is_omitted_with_its_reason(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove version applicability is enforced and stated, and never silently preferred."""
    other_version = _passage(index, scope, term="newest", source_id=OTHER_VERSION_SOURCE)
    independent = _passage(index, scope, term="general", source_id=INDEPENDENT_SOURCE)
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    pack = _pack(passage_ids=(pack_passage.passage_id,))

    manifest = _retrieve(scope, _request(pack), index=index, library=library)

    assert other_version.passage_id not in _kept_ids(manifest)
    omitted = _omission_for(manifest, other_version.passage_id)
    assert omitted.kind is OmissionKind.VERSION_INAPPLICABLE
    assert OTHER_APPLICABILITY in omitted.reason
    assert TARGET_VERSION in omitted.reason
    assert independent.passage_id in _kept_ids(manifest)
    independent_entry = next(
        entry for entry in manifest.passages if entry.span_id == independent.passage_id
    )
    assert "version-independent" in independent_entry.reason

    # The stated rule, directly: a family covers its minors, another version does not, and an
    # unstated target or an unstated applicability is taught version-independently (LKRES §4.1).
    assert (
        notebook.version_applicability("Python 3", "Python 3.11")
        is notebook.ApplicabilityState.TARGET
    )
    assert (
        notebook.version_applicability(OTHER_APPLICABILITY, TARGET_VERSION)
        is notebook.ApplicabilityState.INAPPLICABLE
    )
    assert (
        notebook.version_applicability(None, TARGET_VERSION)
        is notebook.ApplicabilityState.INDEPENDENT
    )
    assert (
        notebook.version_applicability(TARGET_APPLICABILITY, None)
        is notebook.ApplicabilityState.INDEPENDENT
    )

    # With no target version the other-version source is offered as version-independent instead.
    unknown_target = _retrieve(
        scope, _request(pack, target_version=None), index=index, library=library
    )
    assert other_version.passage_id in _kept_ids(unknown_target)


def test_a_duplicate_span_and_an_equivalent_text_appear_once(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove the same span and the same text appear once, each with its surviving identifier."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    mirror = _passage(index, scope, term="transient", source_id=MIRROR_SOURCE)
    candidate = _candidate(pack_passage)

    manifest = notebook.build_context_manifest(
        scope,
        _request(_pack(passage_ids=(pack_passage.passage_id,))),
        (candidate, _candidate(mirror), candidate),
    )

    assert _kept_ids(manifest) == (pack_passage.passage_id,)
    # The repeated copy is the passage that was kept, so the omission describes it instead of naming
    # a span that is also in the kept list; the equivalent text has its own identifier and names it.
    repeated = tuple(
        omission for omission in manifest.omissions if "identical span" in omission.reason
    )
    assert len(repeated) == 1
    assert repeated[0].kind is OmissionKind.DUPLICATE
    assert repeated[0].span_id is None
    assert repeated[0].snapshot_id == PACK_SOURCE
    assert pack_passage.passage_id in repeated[0].reason
    equivalent = _omission_for(manifest, mirror.passage_id)
    assert equivalent.kind is OmissionKind.DUPLICATE
    assert "equivalent passage" in equivalent.reason
    assert pack_passage.passage_id in equivalent.reason
    kept = _kept_ids(manifest)
    assert len(kept) == len(set(kept))
    assert {omission.kind for omission in manifest.omissions} == {OmissionKind.DUPLICATE}


def test_both_allotments_are_enforced_with_explicit_omissions(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove the passage and manifest budgets are bounds and every drop is an omission."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    library_passage = _passage(index, scope, term="alive", source_id=LIBRARY_SOURCE)
    pack = _pack(passage_ids=(pack_passage.passage_id,))
    candidates = (_candidate(pack_passage), _candidate(library_passage))

    # Each passage costs about fifteen estimated tokens, so this allotment keeps only the first one.
    passage_limited = notebook.build_context_manifest(
        scope, _request(pack, budget=notebook.RetrievalBudget(passage_tokens=16)), candidates
    )

    assert _kept_ids(passage_limited) == (pack_passage.passage_id,)
    assert passage_limited.passage_tokens <= 16
    dropped = _omission_for(passage_limited, library_passage.passage_id)
    assert dropped.kind is OmissionKind.TOKEN_BUDGET
    assert "passage allotment" in dropped.reason
    assert len(passage_limited.passages) + len(passage_limited.omissions) == len(candidates)

    # A manifest allotment at its smallest legal value leaves this few tokens for entry lines, so
    # the manifest itself becomes the bound and refuses the lower-ranked entry rather than
    # overshoot.
    manifest_limited = notebook.build_context_manifest(
        scope,
        _request(
            pack,
            budget=notebook.RetrievalBudget(manifest_tokens=notebook.MIN_MANIFEST_TOKENS),
        ),
        candidates,
    )

    assert len(manifest_limited.passages) < len(candidates)
    assert manifest_limited.token_cost() <= notebook.MIN_MANIFEST_TOKENS
    for entry in manifest_limited.passages:
        assert entry.span_id not in {omission.span_id for omission in manifest_limited.omissions}
    assert all(
        omission.kind is OmissionKind.TOKEN_BUDGET for omission in manifest_limited.omissions
    )

    full = _retrieve(scope, _request(pack), index=index, library=library)
    assert full.passage_tokens <= full.budget.passage_tokens
    assert full.token_cost() <= full.budget.manifest_tokens


def test_a_mandatory_rubric_passage_is_reserved_and_never_silently_truncated(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove mandatory coverage evidence is admitted first, or named when it cannot fit."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    library_passage = _passage(index, scope, term="alive", source_id=LIBRARY_SOURCE)
    pack = _pack(passage_ids=(pack_passage.passage_id,))

    reserved = _retrieve(
        scope,
        _request(pack, budget=notebook.RetrievalBudget(passage_tokens=16)),
        index=index,
        library=library,
    )

    assert _kept_ids(reserved) == (pack_passage.passage_id,)
    assert "mandatory rubric evidence" in reserved.passages[0].reason
    assert FACET in reserved.passages[0].reason
    assert _omission_for(reserved, library_passage.passage_id).kind is OmissionKind.TOKEN_BUDGET

    truncated = _retrieve(
        scope,
        _request(pack, budget=notebook.RetrievalBudget(passage_tokens=4)),
        index=index,
        library=library,
    )

    assert truncated.passages == ()
    named = _omission_for(truncated, pack_passage.passage_id)
    assert named.kind is OmissionKind.TOKEN_BUDGET
    assert "mandatory rubric evidence" in named.reason
    assert "reported here rather than truncated" in named.reason
    assert truncated.passage_tokens == 0


def test_a_contradicting_passage_is_surfaced_or_named(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove contradicting evidence outranks a better-matching library passage and is never lost."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    library_passage = _passage(index, scope, term="alive", source_id=LIBRARY_SOURCE)
    ordinary = _passage(index, scope, term="general", source_id=INDEPENDENT_SOURCE)
    pack = _pack(passage_ids=(pack_passage.passage_id,))

    surfaced = _retrieve(
        scope,
        _request(pack, contradicting=(ordinary.passage_id,)),
        index=index,
        library=library,
    )

    # The mandatory pack passage keeps rank 1, and the contradicting passage matches one query term
    # but still outranks the library passage that matches all three.
    assert _kept_ids(surfaced)[:3] == (
        pack_passage.passage_id,
        ordinary.passage_id,
        library_passage.passage_id,
    )
    assert surfaced.passages[1].rank == 2
    assert surfaced.passages[1].origin is PassageOrigin.LIBRARY
    assert "contradicting evidence" in surfaced.passages[1].reason
    assert "matched 1 of 3 query terms" in surfaced.passages[1].reason

    unaffordable = _retrieve(
        scope,
        _request(
            pack,
            contradicting=(ordinary.passage_id,),
            budget=notebook.RetrievalBudget(passage_tokens=1),
        ),
        index=index,
        library=library,
    )

    named = _omission_for(unaffordable, ordinary.passage_id)
    assert named.kind is OmissionKind.TOKEN_BUDGET
    assert "contradicting evidence" in named.reason
    assert "reported here rather than truncated" in named.reason


def test_the_manifest_is_complete_and_validates_as_a_turn_manifest(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove every entry names its identifiers, versions, rank, span and reason."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    library_passage = _passage(index, scope, term="alive", source_id=LIBRARY_SOURCE)
    mirror = _passage(index, scope, term="transient", source_id=MIRROR_SOURCE)
    pack = _pack(passage_ids=(pack_passage.passage_id,), version=3)

    manifest = _retrieve(scope, _request(pack), index=index, library=library)

    entries = manifest.passages
    assert entries
    assert [entry.rank for entry in entries] == list(range(1, len(entries) + 1))
    for entry in entries:
        assert entry.span_id.startswith("span:")
        assert entry.snapshot_id.startswith("source:")
        assert entry.snapshot_version == 1
        assert entry.pack_id == PACK
        assert entry.pack_version == 3
        assert entry.span_start < entry.span_end
        assert entry.tokens >= 1
        assert entry.reason.strip().endswith(".")
    assert library_passage.passage_id in _kept_ids(manifest)
    assert manifest.query == QUERY
    assert manifest.terms == QUERY_TERMS
    assert manifest.mode is notebook.RetrievalMode.PACK_THEN_LIBRARY
    assert manifest.target_version == TARGET_VERSION
    assert manifest.budget == notebook.RetrievalBudget()
    assert manifest.retrieval_policy_version == notebook.RETRIEVAL_POLICY_VERSION
    assert manifest.candidate_count >= len(entries)
    assert _omission_for(manifest, mirror.passage_id).kind is OmissionKind.DUPLICATE

    # The frozen contract a turn records re-validates the ranking, the deduplication, the "kept and
    # omitted are disjoint" rule and the passage allotment, so the runtime record is storable as is.
    stored = RetrievalManifest(
        query=manifest.query,
        budget=ContextBudget(passage_tokens=manifest.budget.passage_tokens),
        passages=tuple(
            ManifestPassage(
                span_id=entry.span_id,
                snapshot_id=entry.snapshot_id,
                snapshot_version=entry.snapshot_version,
                pack_id=entry.pack_id,
                pack_version=entry.pack_version,
                origin=entry.origin,
                rank=entry.rank,
                tokens=entry.tokens,
                reason=entry.reason,
            )
            for entry in manifest.passages
        ),
        omissions=tuple(
            RetrievalOmission(
                kind=omission.kind,
                span_id=omission.span_id,
                snapshot_id=omission.snapshot_id,
                reason=omission.reason,
            )
            for omission in manifest.omissions
        ),
        retrieval_policy_version=manifest.retrieval_policy_version,
    )
    assert stored.retrieval_policy_version == notebook.RETRIEVAL_POLICY_VERSION
    assert tuple(entry.span_id for entry in stored.passages) == _kept_ids(manifest)
    assert mirror.passage_id in {omission.span_id for omission in stored.omissions}


def test_the_manifest_is_a_deterministic_function_of_the_candidate_set(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove ranking is total and pure: reordering the candidates changes nothing."""
    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    library_passage = _passage(index, scope, term="alive", source_id=LIBRARY_SOURCE)
    independent = _passage(index, scope, term="general", source_id=INDEPENDENT_SOURCE)
    candidates = (
        _candidate(pack_passage),
        _candidate(library_passage),
        _candidate(independent, INDEPENDENT_APPLICABILITY),
    )
    request = _request(
        _pack(passage_ids=(pack_passage.passage_id,)),
        budget=notebook.RetrievalBudget(passage_tokens=32),
    )

    first = notebook.build_context_manifest(scope, request, candidates)
    second = notebook.build_context_manifest(scope, request, tuple(reversed(candidates)))

    assert first == second
    assert [entry.span_id for entry in first.passages] == [
        pack_passage.passage_id,
        library_passage.passage_id,
    ]
    assert _omission_for(first, independent.passage_id).kind is OmissionKind.TOKEN_BUDGET


def test_the_retrieval_terms_are_the_terms_the_index_quotes(
    scope: Scope,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    corpus: None,
) -> None:
    """Prove retrieval tokenises a query exactly as the passage index does."""
    assert query_terms("Retry, retry; BACKOFF! jitter") == QUERY_TERMS
    assert fts_match_expression(QUERY) == '"retry" AND "backoff" AND "jitter"'
    assert len(query_terms(" ".join(f"term{number}" for number in range(40)))) == MAX_QUERY_TERMS
    assert query_terms("-- ,, !!") == ()

    pack_passage = _passage(index, scope, term="transient", source_id=PACK_SOURCE)
    manifest = _retrieve(
        scope, _request(_pack(passage_ids=(pack_passage.passage_id,))), index=index, library=library
    )

    assert manifest.terms == query_terms(QUERY)
    assert manifest.terms == QUERY_TERMS
