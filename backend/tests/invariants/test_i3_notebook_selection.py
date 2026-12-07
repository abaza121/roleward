"""I3.03: the versioned notebook selection revision over one journey's notebook row.

Every test proves one clause of the card:

* one notebook per journey: a second notebook for the same journey is refused, and an accepted
  change updates the existing row by version rather than inserting a second one;
* an expected version is honoured: a write carrying a stale `expected_notebook_version` returns the
  typed `STALE_VERSION` refusal naming both versions, writes nothing, and the adapter's own guarded
  statement refuses the same write when it bypasses the operation;
* add and exclude land in one commit: one call can select one source and drop another, the stored
  row holds both halves in one version, the operation commits once and the selected and excluded
  sets are disjoint at every version;
* every accepted change produces a new notebook version and the previous pack version stays
  readable, so a citation made against it still resolves;
* a selection never prepares, refreshes or re-indexes a pack: the pinned pack versions travel into
  the new version unchanged and the stored pack rows keep their content hashes;
* an excluded source leaves future retrieval while its historical citation reports the honest
  unavailable state rather than disappearing or resolving to different text;
* every read and write filters by owner and journey, and a foreign journey is refused exactly as a
  journey that does not exist;
* every snapshot a revision names is resolved inside the caller's owner and journey scope before the
  row is written, so a snapshot another journey captured and a snapshot nothing holds are refused
  identically and neither can write a version.

The data is synthetic and fixed: identifiers, texts and the clock are literals, so no test reads a
real clock, calls a model or a search adapter, or depends on the seed corpus. Databases are real
migrated files copied from the session template, so the record store, the passage index and the
notebook row run under the same WAL, foreign-key and FTS5 settings as the demo deployment.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, insert, select

from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, NOTEBOOKS, OWNERS, RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, read_transaction
from roleward.engine.contracts.enums import CoverageState, ErrorCode
from roleward.engine.contracts.ids import NoteId, SourceId
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    LessonSourcePack,
    LessonSourcePackStatus,
    NotebookNote,
    NotebookSelectionRevision,
    SourcePackRef,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
    normalise_source_text,
)
from roleward.engine.ports.passages import PassageQuery
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
)
from roleward.engine.runtime import notebook
from roleward.engine.runtime.input_text import NormalisedText

#: Synthetic principals and records. Every identifier is a literal, so no test mints one.
OWNER: Final[str] = "owner:i3-notebook"
FOREIGN_OWNER: Final[str] = "owner:i3-notebook-foreign"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000002a1"
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000002a2"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000002a3"
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000002b1"
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-0000000002c1"
ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-0000000002c2"
OBJECTIVE: Final[str] = "objective:i3-notebook-fixture"
RETRY_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000002d1"
DEADLINE_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000002d2"
BREAKER_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000002d3"
RETRY_SPAN: Final[str] = "span:0190f3a0-0000-7000-8000-0000000002e1"
BREAKER_SPAN: Final[str] = "span:0190f3a0-0000-7000-8000-0000000002e2"

#: The one instant every stored row and revision is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The exact stored texts. `circuit` occurs only in the breaker note, so one term isolates it.
RETRY_TEXT: Final[str] = "Retry with backoff and jitter so synchronised retries do not repeat."
DEADLINE_TEXT: Final[str] = "One absolute deadline governs every retry attempt in the budget."
BREAKER_TEXT: Final[str] = "A circuit breaker fails fast while its dependency recovers."

#: The claim a historical citation is attached to, and the facet its pack covers.
CLAIM_TEXT: Final[str] = "A circuit breaker fails fast."
FACET: Final[str] = "a circuit breaker fails fast"

#: Well-formed snapshot identifier no scope in this module stores.
UNKNOWN_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000002d9"

#: The captured source documents the selection tests store: one triple per snapshot identifier.
CAPTURED_SOURCES: Final[tuple[tuple[str, str, str], ...]] = (
    (RETRY_SOURCE, "Retry jitter", RETRY_TEXT),
    (DEADLINE_SOURCE, "Request deadline", DEADLINE_TEXT),
    (BREAKER_SOURCE, "Circuit breaker", BREAKER_TEXT),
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
    """Seed one owner with one journey and a second owner, and return the journey scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner-and-journey authorisation every operation and adapter call takes first.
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
                    title="Synthetic I3 notebook journey",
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
    """Build the notebook adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the selection operation reads and writes the notebook row through.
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


class _RecordingLibrary:
    """A `NotebookLibrary` that records what one selection call asks storage to do.

    Every method delegates to the real adapter, so the SQL, the statements and the transaction the
    test observes are the adapter's own. The recording proves *how many* mutations and reads one
    revision performs, which is the part a stored row cannot show after the fact.
    """

    def __init__(self, delegate: SqliteNotebookLibrary) -> None:
        """Wrap one adapter and reset the recording.

        Args:
            delegate: The adapter every call is forwarded to.
        """
        self._delegate = delegate
        self.calls: list[str] = []
        self.commits: list[tuple[LearningNotebook, int | None]] = []

    def source_records(self, scope: Scope) -> tuple[CapturedSourceRecord, ...]:
        """Record the call and delegate the captured-source read.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The captured sources the delegate returns.
        """
        self.calls.append("source_records")
        return self._delegate.source_records(scope)

    def store_source(
        self, scope: Scope, record: CapturedSourceRecord, *, created_at: datetime
    ) -> bool:
        """Record the call and delegate the capture.

        Args:
            scope: Owner and journey the source is scoped to.
            record: Snapshot metadata and exact text to store.
            created_at: Commit timestamp from the caller's clock.

        Returns:
            Whether a new record was written.
        """
        self.calls.append("store_source")
        return self._delegate.store_source(scope, record, created_at=created_at)

    def packs(self, scope: Scope) -> tuple[LessonSourcePack, ...]:
        """Record the call and delegate the current-pack read.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The current pack versions the delegate returns.
        """
        self.calls.append("packs")
        return self._delegate.packs(scope)

    def commit_pack(
        self,
        scope: Scope,
        pack: LessonSourcePack,
        *,
        expected_version: int | None,
        created_at: datetime,
    ) -> int:
        """Record the call and delegate the pack commit.

        Args:
            scope: Owner and journey the pack is scoped to.
            pack: Validated pack payload to store.
            expected_version: Version the caller read, or `None` to create the identifier.
            created_at: Commit timestamp from the caller's clock.

        Returns:
            The committed pack version.
        """
        self.calls.append("commit_pack")
        return self._delegate.commit_pack(
            scope, pack, expected_version=expected_version, created_at=created_at
        )

    def notebook_exclusions(self, scope: Scope) -> tuple[SourceId, ...]:
        """Record the call and delegate the exclusion read.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The excluded snapshot identifiers the delegate returns.
        """
        self.calls.append("notebook_exclusions")
        return self._delegate.notebook_exclusions(scope)

    def current_notebook(self, scope: Scope) -> notebook.StoredNotebook | None:
        """Record the call and delegate the current-notebook read.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The stored notebook beside its version, or `None`.
        """
        self.calls.append("current_notebook")
        return self._delegate.current_notebook(scope)

    def commit_notebook(
        self,
        scope: Scope,
        notebook: LearningNotebook,
        *,
        expected_version: int | None,
        created_at: datetime,
    ) -> int:
        """Record the call and the payload, then delegate the notebook commit.

        Args:
            scope: Owner and journey the notebook is scoped to.
            notebook: The whole revised selection the operation built.
            expected_version: Version the caller read, or `None` for a first revision.
            created_at: Commit timestamp from the caller's clock.

        Returns:
            The committed notebook version.
        """
        self.calls.append("commit_notebook")
        self.commits.append((notebook, expected_version))
        return self._delegate.commit_notebook(
            scope, notebook, expected_version=expected_version, created_at=created_at
        )

    def stored_note(self, scope: Scope, note_id: NoteId) -> notebook.StoredNote:
        """Record the call and delegate the scoped note read.

        Args:
            scope: Owner and journey-scoped authorisation.
            note_id: `note:<uuid7>` identifier to read.

        Returns:
            The stored note beside its version.

        Raises:
            NotFoundFailure: If this scope holds no such note.
        """
        self.calls.append("stored_note")
        return self._delegate.stored_note(scope, note_id)

    def notes(self, scope: Scope) -> tuple[notebook.StoredNote, ...]:
        """Record the call and delegate the note listing.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The stored notes, newest first.
        """
        self.calls.append("notes")
        return self._delegate.notes(scope)

    def reference_exists(self, scope: Scope, reference: str) -> bool:
        """Record the call and delegate the scoped reference check.

        Args:
            scope: Owner and journey-scoped authorisation.
            reference: Identifier a note names.

        Returns:
            True when this scope holds a current record under that identifier.
        """
        self.calls.append("reference_exists")
        return self._delegate.reference_exists(scope, reference)

    def commit_note(
        self,
        scope: Scope,
        note: NotebookNote,
        *,
        expected_version: int | None,
        notebook: LearningNotebook | None,
        expected_notebook_version: int | None,
        created_at: datetime,
    ) -> int:
        """Record the call and delegate the atomic note-and-notebook commit.

        The parameter name `notebook` matches the protocol it satisfies, so the module of that name
        is not reachable inside this body; every annotation here is therefore the imported model.

        Args:
            scope: Owner and journey the note belongs to.
            note: The note payload to store.
            expected_version: Version the caller read, or `None` for a create.
            notebook: The notebook payload to write, or `None`.
            expected_notebook_version: Version of the notebook row replaced.
            created_at: Commit timestamp from the caller's clock.

        Returns:
            The committed note version.
        """
        self.calls.append("commit_note")
        return self._delegate.commit_note(
            scope,
            note,
            expected_version=expected_version,
            notebook=notebook,
            expected_notebook_version=expected_notebook_version,
            created_at=created_at,
        )


def _request(
    *,
    selected: tuple[str, ...] = (),
    excluded: tuple[str, ...] = (),
    expected: int | None = None,
    plan_version: int = 1,
    reason: str = "The learner approved this source selection.",
) -> notebook.NotebookSelectionRequest:
    """Build one selection request with the fixed plan pin and reason.

    Args:
        selected: Snapshots selected after the revision.
        excluded: Snapshots excluded after the revision.
        expected: Notebook version the caller read, or `None` for a first revision.
        plan_version: Exact approved plan version the selection was made under.
        reason: One paragraph the learner reads.

    Returns:
        The request the operation accepts.
    """
    return notebook.NotebookSelectionRequest(
        plan_id=PLAN,
        plan_version=plan_version,
        reason=reason,
        expected_notebook_version=expected,
        selected_snapshot_ids=selected,
        excluded_snapshot_ids=excluded,
    )


def _select(
    scope: Scope,
    request: notebook.NotebookSelectionRequest,
    *,
    library: SqliteNotebookLibrary | _RecordingLibrary,
) -> NotebookSelectionRevision:
    """Call the operation with the fixed clock this module stores every row at.

    Args:
        scope: Journey-scoped authorisation.
        request: Revision to apply.
        library: Notebook storage, with or without the call recording.

    Returns:
        The revision the operation returns.
    """
    return notebook.select_notebook_sources(
        scope, request, library=library, clock=lambda: FIXED_TIME
    )


def _snapshot(source_id: str, title: str, text: str) -> SourceSnapshot:
    """Build one synthetic available snapshot whose hash describes its exact text.

    Args:
        source_id: `source:<uuid7>` identifier of the snapshot.
        title: Human-readable title shown on a citation.
        text: Exact stored text the snapshot's content hash covers.

    Returns:
        The snapshot record the store and the passage index both verify.
    """
    stored_text = normalise_source_text(text)
    return SourceSnapshot(
        id=source_id,
        version=1,
        kind="documentation",
        title=title,
        locator=f"https://example.invalid/{title}",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="extracted",
        content_hash=NormalisedText(stored_text).content_hash,
        fetched_at=FIXED_TIME,
        applicability="synthetic service version 1",
        visibility=SourceVisibility.SHARED,
    )


def _capture(
    library: SqliteNotebookLibrary, scope: Scope, records: Sequence[tuple[str, str, str]]
) -> dict[str, CapturedSourceRecord]:
    """Capture one synthetic source document per (identifier, title, text) triple.

    Args:
        library: Notebook storage the sources are captured through.
        scope: Owner and journey the sources are scoped to.
        records: Triples of source identifier, title and exact text.

    Returns:
        The captured documents keyed by snapshot identifier.
    """
    captured: dict[str, CapturedSourceRecord] = {}
    for source_id, title, text in records:
        stored_text = normalise_source_text(text)
        document = CapturedSourceRecord(
            snapshot=_snapshot(source_id, title, stored_text), text=stored_text
        )
        library.store_source(scope, document, created_at=FIXED_TIME)
        captured[source_id] = document
    return captured


def _pack(
    *,
    version: int = 1,
    selected: tuple[str, ...] = (RETRY_SOURCE, BREAKER_SOURCE),
    passage_ids: tuple[str, ...] = (BREAKER_SPAN,),
    exclusions: tuple[str, ...] = (),
) -> LessonSourcePack:
    """Build one frozen `ready` pack version that cites the supplied passages.

    Args:
        version: Pack version the payload names.
        selected: Snapshots the pack version selected.
        passage_ids: Passages the covered facet cites.
        exclusions: Learner exclusions recorded on the pack.

    Returns:
        A `ready` pack, which by contract carries neither an unresolved facet nor a reason.
    """
    return LessonSourcePack(
        id=PACK_ID,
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


def _notebook_row(engine: Engine) -> dict[str, object]:
    """Read the one stored notebook row of the test journey, outside the adapter.

    Args:
        engine: This test's engine.

    Returns:
        The stored columns, so a test can compare the whole row before and after a refusal.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(
                    NOTEBOOKS.c.journey_id,
                    NOTEBOOKS.c.owner_id,
                    NOTEBOOKS.c.plan_id,
                    NOTEBOOKS.c.plan_version,
                    NOTEBOOKS.c.selected_snapshot_ids,
                    NOTEBOOKS.c.excluded_snapshot_ids,
                    NOTEBOOKS.c.active_packs,
                    NOTEBOOKS.c.note_ids,
                    NOTEBOOKS.c.version,
                    NOTEBOOKS.c.updated_at,
                ).where(NOTEBOOKS.c.journey_id == JOURNEY)
            )
            .mappings()
            .all()
        )
    assert len(rows) <= 1, "one journey holds at most one notebook row"
    return {} if not rows else dict(rows[0])


def _notebook_row_count(engine: Engine, journey_id: str) -> int:
    """Count the stored notebook rows of one journey.

    Args:
        engine: This test's engine.
        journey_id: Journey the rows belong to.

    Returns:
        The number of rows, which the one-notebook-per-journey rule keeps at `0` or `1`.
    """
    with read_transaction(engine) as connection:
        return len(
            connection.execute(
                select(NOTEBOOKS.c.journey_id).where(NOTEBOOKS.c.journey_id == journey_id)
            ).all()
        )


def _seed_row(engine: Engine, *, selected: Sequence[str], excluded: Sequence[str]) -> None:
    """Write the journey's notebook row directly, bypassing the adapter's own write path.

    Args:
        engine: This test's engine.
        selected: Values to store in the selected column, valid or not.
        excluded: Values to store in the excluded column, valid or not.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(NOTEBOOKS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                plan_id=PLAN,
                plan_version=1,
                selected_snapshot_ids=list(selected),
                excluded_snapshot_ids=list(excluded),
                active_packs=[],
                note_ids=[],
                version=1,
                updated_at=FIXED_TIMESTAMP,
            )
        )


def _replace_row(engine: Engine, *, selected: Sequence[str], excluded: Sequence[str]) -> None:
    """Overwrite the journey's stored selection columns, corrupting them on purpose.

    Args:
        engine: This test's engine.
        selected: Values to store in the selected column, valid or not.
        excluded: Values to store in the excluded column, valid or not.
    """
    with engine.begin() as connection:
        connection.execute(
            NOTEBOOKS.update()
            .where(NOTEBOOKS.c.journey_id == JOURNEY)
            .values(
                selected_snapshot_ids=list(selected),
                excluded_snapshot_ids=list(excluded),
            )
        )


def _pack_state(engine: Engine) -> tuple[tuple[str, int, str], ...]:
    """Read every stored pack row's identifier, version and content hash.

    Args:
        engine: This test's engine.

    Returns:
        One triple per pack row, ordered by identifier and version, so a test can prove a selection
        neither added, removed nor rewrote a pack version.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(RECORDS.c.record_id, RECORDS.c.version, RECORDS.c.content_hash)
            .where(RECORDS.c.record_type == RecordType.PACK.value)
            .order_by(RECORDS.c.record_id, RECORDS.c.version)
        ).all()
    return tuple((str(row[0]), int(row[1]), str(row[2])) for row in rows)


def _stored_pack(engine: Engine, scope: Scope, version: int) -> LessonSourcePack:
    """Read one exact pack version through the record store.

    Args:
        engine: This test's engine.
        scope: Owner and journey the pack is scoped to.
        version: Exact pack version to read.

    Returns:
        The stored pack payload, hash-verified by the store.
    """
    stored = SqliteRecordStore(engine).read(scope, PACK_ID, version).payload
    assert isinstance(stored, LessonSourcePack)
    return stored


def _span(source_id: str, text: str) -> SourceSpan:
    """Build the span one citation cites, covering the whole synthetic text.

    Args:
        source_id: Snapshot the passage belongs to.
        text: Exact normalised text of the snapshot.

    Returns:
        A span whose excerpt is the text slice its offsets address.
    """
    stored_text = normalise_source_text(text)
    return SourceSpan.build(
        snapshot_id=source_id,
        normalised_text=stored_text,
        start=0,
        end=len(stored_text),
        index_state="indexed",
    )


def _citation(span: SourceSpan, *, claim_text: str = CLAIM_TEXT) -> Citation:
    """Build the historical citation a pack version validated.

    Args:
        span: Passage the citation names, whose snapshot and identifier it copies.
        claim_text: Claim the citation annotates.

    Returns:
        A citation pinned to pack version 1, which is the version this module's packs start at.
    """
    return Citation(
        pack_id=PACK_ID,
        pack_version=1,
        snapshot_id=span.snapshot_id,
        span_id=RETRY_SPAN if span.snapshot_id == RETRY_SOURCE else BREAKER_SPAN,
        claim_start=0,
        claim_end=len(claim_text),
        validation=CitationValidationState.VALIDATED,
    )


def _disjoint(selected: Sequence[str], excluded: Sequence[str]) -> bool:
    """Report whether two selection sets name no common snapshot.

    Args:
        selected: Selected snapshot identifiers.
        excluded: Excluded snapshot identifiers.

    Returns:
        True when the two sets do not overlap, which LKRES §6 requires at every version.
    """
    return not set(selected) & set(excluded)


def test_a_first_revision_writes_version_one_with_both_halves(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove one call writes the selected and excluded sets together as notebook version 1."""
    _capture(library, scope, CAPTURED_SOURCES)
    revision = _select(
        scope,
        _request(selected=(RETRY_SOURCE, DEADLINE_SOURCE), excluded=(BREAKER_SOURCE,)),
        library=library,
    )

    assert revision.notebook_version == 1
    assert revision.previous_version is None
    assert revision.plan_id == PLAN
    assert revision.plan_version == 1
    assert revision.selected_snapshot_ids == (RETRY_SOURCE, DEADLINE_SOURCE)
    assert revision.excluded_snapshot_ids == (BREAKER_SOURCE,)
    assert revision.active_packs == ()
    assert revision.reason == "The learner approved this source selection."

    stored = _notebook_row(engine)
    assert stored["version"] == 1
    assert stored["owner_id"] == OWNER
    assert stored["journey_id"] == JOURNEY
    assert stored["plan_id"] == PLAN
    assert stored["plan_version"] == 1
    assert stored["selected_snapshot_ids"] == [RETRY_SOURCE, DEADLINE_SOURCE]
    assert stored["excluded_snapshot_ids"] == [BREAKER_SOURCE]
    assert stored["updated_at"] == FIXED_TIMESTAMP

    current = library.current_notebook(scope)
    assert current is not None
    assert current.version == 1
    assert current.notebook.selected_snapshot_ids == (RETRY_SOURCE, DEADLINE_SOURCE)
    assert library.notebook_exclusions(scope) == (BREAKER_SOURCE,)


def test_one_journey_holds_one_notebook_updated_by_version(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a second notebook for the journey is refused and a revision updates the same row."""
    _capture(library, scope, CAPTURED_SOURCES)
    first = _select(scope, _request(selected=(RETRY_SOURCE,)), library=library)
    assert first.notebook_version == 1

    with pytest.raises(ConflictFailure) as refused:
        _select(scope, _request(selected=(DEADLINE_SOURCE,)), library=library)

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert dict(refused.value.details) == {"expected_version": 0, "actual_version": 1}
    assert _notebook_row_count(engine, JOURNEY) == 1
    assert _notebook_row(engine)["selected_snapshot_ids"] == [RETRY_SOURCE]

    second = _select(scope, _request(expected=1, selected=(DEADLINE_SOURCE,)), library=library)

    assert second.notebook_version == 2
    assert second.previous_version == 1
    assert _notebook_row_count(engine, JOURNEY) == 1
    assert _notebook_row(engine)["version"] == 2


def test_one_call_adds_and_excludes_in_one_new_version(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove one revision selects a new source and drops another, leaving the sets disjoint."""
    _capture(library, scope, CAPTURED_SOURCES)
    first = _select(
        scope,
        _request(selected=(RETRY_SOURCE, DEADLINE_SOURCE)),
        library=library,
    )
    second = _select(
        scope,
        _request(expected=1, selected=(DEADLINE_SOURCE, BREAKER_SOURCE), excluded=(RETRY_SOURCE,)),
        library=library,
    )

    assert first.selected_snapshot_ids == (RETRY_SOURCE, DEADLINE_SOURCE)
    assert _disjoint(first.selected_snapshot_ids, first.excluded_snapshot_ids)
    assert second.notebook_version == 2
    assert second.previous_version == 1
    assert second.selected_snapshot_ids == (DEADLINE_SOURCE, BREAKER_SOURCE)
    assert second.excluded_snapshot_ids == (RETRY_SOURCE,)
    assert _disjoint(second.selected_snapshot_ids, second.excluded_snapshot_ids)

    stored = _notebook_row(engine)
    assert stored["version"] == 2
    assert stored["selected_snapshot_ids"] == [DEADLINE_SOURCE, BREAKER_SOURCE]
    assert stored["excluded_snapshot_ids"] == [RETRY_SOURCE]


def test_a_selection_commits_once_and_reads_no_pack(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove one revision is one write, built from one read, with no pack or source read."""
    _capture(library, scope, CAPTURED_SOURCES)
    recorder = _RecordingLibrary(SqliteNotebookLibrary(engine))

    _select(
        scope,
        _request(selected=(RETRY_SOURCE,), excluded=(BREAKER_SOURCE,)),
        library=recorder,
    )

    assert recorder.calls == ["current_notebook", "commit_notebook"]
    assert len(recorder.commits) == 1
    committed, expected_version = recorder.commits[0]
    assert expected_version is None
    # One payload carries both halves, so no reader can observe only the addition or only the
    # exclusion: a partial revision is not expressible through this adapter at all.
    assert committed.selected_snapshot_ids == (RETRY_SOURCE,)
    assert committed.excluded_snapshot_ids == (BREAKER_SOURCE,)


def test_a_stale_expected_version_is_refused_and_writes_nothing(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a stale expectation names both versions and leaves the whole row unchanged."""
    _capture(library, scope, CAPTURED_SOURCES)
    _select(scope, _request(selected=(RETRY_SOURCE,)), library=library)
    _select(scope, _request(expected=1, selected=(DEADLINE_SOURCE,)), library=library)
    before = _notebook_row(engine)

    with pytest.raises(ConflictFailure) as refused:
        _select(
            scope,
            _request(expected=1, selected=(BREAKER_SOURCE,), excluded=(RETRY_SOURCE,)),
            library=library,
        )

    error = refused.value
    assert error.code is ErrorCode.STALE_VERSION
    assert dict(error.details) == {"expected_version": 1, "actual_version": 2}
    assert error.retryable is True
    assert "changed since it was read" in str(error)
    assert _notebook_row(engine) == before


def test_the_adapter_refuses_a_stale_commit_inside_its_guarded_statement(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove the stored version guard refuses a stale write even when the operation is bypassed."""
    _capture(library, scope, CAPTURED_SOURCES)
    _select(scope, _request(selected=(RETRY_SOURCE,)), library=library)
    _select(scope, _request(expected=1, selected=(DEADLINE_SOURCE,)), library=library)
    before = _notebook_row(engine)
    stale = LearningNotebook(
        journey_id=JOURNEY,
        plan_id=PLAN,
        plan_version=1,
        selected_snapshot_ids=(BREAKER_SOURCE,),
        excluded_snapshot_ids=(RETRY_SOURCE,),
    )

    with pytest.raises(ConflictFailure) as refused:
        library.commit_notebook(scope, stale, expected_version=1, created_at=FIXED_TIME)

    assert dict(refused.value.details) == {"expected_version": 1, "actual_version": 2}
    assert _notebook_row(engine) == before


def test_selecting_sources_never_refreshes_a_pinned_pack(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a selection pins the pack version it read and adds, rewrites or reindexes no pack."""
    _capture(library, scope, CAPTURED_SOURCES)
    pack = _pack(selected=(RETRY_SOURCE, BREAKER_SOURCE), passage_ids=(BREAKER_SPAN,))
    library.commit_pack(scope, pack, expected_version=None, created_at=FIXED_TIME)
    library.commit_notebook(
        scope,
        LearningNotebook(
            journey_id=JOURNEY,
            plan_id=PLAN,
            plan_version=1,
            selected_snapshot_ids=(RETRY_SOURCE, BREAKER_SOURCE),
            active_packs=(SourcePackRef(pack_id=PACK_ID, version=1),),
        ),
        expected_version=None,
        created_at=FIXED_TIME,
    )
    packs_before = _pack_state(engine)

    revision = _select(
        scope,
        _request(expected=1, selected=(BREAKER_SOURCE,), excluded=(RETRY_SOURCE,)),
        library=library,
    )

    assert revision.active_packs == (SourcePackRef(pack_id=PACK_ID, version=1),)
    assert _pack_state(engine) == packs_before
    assert library.packs(scope) == (pack,)
    stored = _notebook_row(engine)
    assert stored["active_packs"] == [{"pack_id": PACK_ID, "version": 1}]


def test_a_historical_citation_survives_the_selection_and_reports_an_exclusion(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove an exclusion is unavailable but addressable while a kept source stays validated."""
    _capture(
        library,
        scope,
        (
            (RETRY_SOURCE, "Retry jitter", RETRY_TEXT),
            (BREAKER_SOURCE, "Circuit breaker", BREAKER_TEXT),
        ),
    )
    breaker_span = _span(BREAKER_SOURCE, BREAKER_TEXT)
    retry_span = _span(RETRY_SOURCE, RETRY_TEXT)
    breaker_citation = _citation(breaker_span)
    retry_citation = _citation(retry_span)
    passages: Mapping[str, SourceSpan] = {
        BREAKER_SPAN: breaker_span,
        RETRY_SPAN: retry_span,
    }
    records = library.source_records(scope)
    snapshots = {record.snapshot.id: record.snapshot for record in records}
    texts = {record.snapshot.id: record.text for record in records}
    pack = _pack(selected=(RETRY_SOURCE, BREAKER_SOURCE), passage_ids=(BREAKER_SPAN,))
    library.commit_pack(scope, pack, expected_version=None, created_at=FIXED_TIME)

    before = notebook.citation_availability(
        breaker_citation,
        pack=pack,
        claim_text=CLAIM_TEXT,
        passages=passages,
        snapshots=snapshots,
        source_texts=texts,
        excluded_snapshot_ids=(),
    )
    _select(scope, _request(selected=(RETRY_SOURCE, BREAKER_SOURCE)), library=library)
    _select(
        scope,
        _request(expected=1, selected=(RETRY_SOURCE,), excluded=(BREAKER_SOURCE,)),
        library=library,
    )
    history_pack = _stored_pack(engine, scope, 1)
    exclusions = library.notebook_exclusions(scope)
    after = notebook.citation_availability(
        breaker_citation,
        pack=history_pack,
        claim_text=CLAIM_TEXT,
        passages=passages,
        snapshots=snapshots,
        source_texts=texts,
        excluded_snapshot_ids=exclusions,
    )
    kept = notebook.citation_availability(
        retry_citation,
        pack=history_pack,
        claim_text=CLAIM_TEXT,
        passages=passages,
        snapshots=snapshots,
        source_texts=texts,
        excluded_snapshot_ids=exclusions,
    )

    assert before.outcome is CitationValidationState.VALIDATED
    assert history_pack.version == 1
    assert exclusions == (BREAKER_SOURCE,)
    assert after.outcome is CitationValidationState.UNAVAILABLE
    assert after.addressable is True
    assert "excluded" in after.reason
    assert after.citation.snapshot_id == BREAKER_SOURCE
    # A citation to a source the revision kept still resolves against the same pack version, so the
    # previous version stayed readable rather than being rewritten by the selection.
    assert kept.outcome is CitationValidationState.VALIDATED
    assert kept.addressable is True


def test_an_excluded_source_leaves_retrieval_and_stays_stored(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary, index: SqlitePassageIndex
) -> None:
    """Prove an exclusion removes the source from a search without deleting its record."""
    _capture(
        library,
        scope,
        (
            (RETRY_SOURCE, "Retry jitter", RETRY_TEXT),
            (DEADLINE_SOURCE, "Request deadline", DEADLINE_TEXT),
            (BREAKER_SOURCE, "Circuit breaker", BREAKER_TEXT),
        ),
    )
    index.rebuild(scope)
    found = index.search(scope, PassageQuery(text="circuit", limit=10))
    assert {record.source_id for record in found} == {BREAKER_SOURCE}

    revision = _select(
        scope,
        _request(selected=(RETRY_SOURCE, DEADLINE_SOURCE), excluded=(BREAKER_SOURCE,)),
        library=library,
    )
    excluded = library.notebook_exclusions(scope)
    after = index.search(scope, PassageQuery(text="circuit", limit=10, exclude_source_ids=excluded))
    kept = index.search(scope, PassageQuery(text="retry", limit=10, exclude_source_ids=excluded))

    assert revision.excluded_snapshot_ids == (BREAKER_SOURCE,)
    assert excluded == (BREAKER_SOURCE,)
    assert after == ()
    assert {record.source_id for record in kept} == {RETRY_SOURCE, DEADLINE_SOURCE}
    # The selection is not a deletion: the settled source text stays readable for the historical
    # citation the previous test resolves, which is why exclusion and removal are two operations.
    stored_ids = {record.snapshot.id for record in library.source_records(scope)}
    assert BREAKER_SOURCE in stored_ids


def test_a_foreign_journey_is_refused_exactly_as_a_missing_one(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove every read and write filters by owner and journey before anything is fetched."""
    _capture(library, scope, CAPTURED_SOURCES)
    _select(scope, _request(selected=(RETRY_SOURCE,)), library=library)
    foreign = Scope(owner_id=FOREIGN_OWNER, journey_id=JOURNEY)
    missing = Scope(owner_id=FOREIGN_OWNER, journey_id=UNKNOWN_JOURNEY)

    assert library.current_notebook(foreign) is None
    assert library.current_notebook(missing) is None
    assert library.notebook_exclusions(foreign) == ()
    assert library.notebook_exclusions(missing) == ()

    stale: list[ConflictFailure] = []
    for attempted in (foreign, missing):
        with pytest.raises(ConflictFailure) as refused:
            _select(attempted, _request(expected=1, selected=(DEADLINE_SOURCE,)), library=library)
        stale.append(refused.value)
    assert [dict(error.details) for error in stale] == [
        {"expected_version": 1, "actual_version": 0},
        {"expected_version": 1, "actual_version": 0},
    ]

    not_found: list[NotFoundFailure] = []
    for attempted in (foreign, missing):
        with pytest.raises(NotFoundFailure) as refused:
            _select(attempted, _request(selected=(DEADLINE_SOURCE,)), library=library)
        not_found.append(refused.value)
    assert not_found[0].code is not_found[1].code
    assert not_found[0].message == not_found[1].message
    assert dict(not_found[0].details) == dict(not_found[1].details) == {}

    assert _notebook_row_count(engine, JOURNEY) == 1
    assert _notebook_row(engine)["selected_snapshot_ids"] == [RETRY_SOURCE]
    assert _notebook_row_count(engine, FOREIGN_JOURNEY) == 0


def test_a_foreign_owner_cannot_create_a_notebook_on_another_owners_journey(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a first revision binds only a journey the authorised owner holds."""
    _capture(library, scope, CAPTURED_SOURCES)
    foreign = Scope(owner_id=FOREIGN_OWNER, journey_id=JOURNEY)
    missing = Scope(owner_id=FOREIGN_OWNER, journey_id=UNKNOWN_JOURNEY)

    failures: list[NotFoundFailure] = []
    for attempted in (foreign, missing):
        with pytest.raises(NotFoundFailure) as refused:
            _select(attempted, _request(selected=(RETRY_SOURCE,)), library=library)
        failures.append(refused.value)

    assert [failure.code for failure in failures] == [ErrorCode.NOT_FOUND, ErrorCode.NOT_FOUND]
    assert failures[0].message == failures[1].message
    assert dict(failures[0].details) == dict(failures[1].details) == {}
    assert _notebook_row_count(engine, JOURNEY) == 0
    assert _notebook_row_count(engine, UNKNOWN_JOURNEY) == 0
    # The owner's own first revision still succeeds, so the guard is about ownership and not about
    # the journey being new.
    assert _select(scope, _request(selected=(RETRY_SOURCE,)), library=library).notebook_version == 1


def test_a_contradictory_or_empty_revision_is_refused_before_it_is_stored(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a duplicate, overlapping or empty change is a caller defect, not a stored version."""
    _capture(library, scope, CAPTURED_SOURCES)
    with pytest.raises(ValueError, match="once"):
        _request(selected=(RETRY_SOURCE, RETRY_SOURCE))
    with pytest.raises(ValueError, match="cannot select and exclude"):
        _request(selected=(RETRY_SOURCE,), excluded=(RETRY_SOURCE,))
    with pytest.raises(ValueError, match="at least one source"):
        _request()
    with pytest.raises(ValueError, match="reason"):
        _request(selected=(RETRY_SOURCE,), reason="   ")
    with pytest.raises(ValueError, match="expected notebook version"):
        _request(selected=(RETRY_SOURCE,), expected=0)
    with pytest.raises(ValueError, match="plan version"):
        _request(selected=(RETRY_SOURCE,), plan_version=0)
    # The stored record is the second net: a payload that would overlap could not be constructed.
    with pytest.raises(ValueError, match="cannot select and exclude"):
        LearningNotebook(
            journey_id=JOURNEY,
            plan_id=PLAN,
            plan_version=1,
            selected_snapshot_ids=(RETRY_SOURCE,),
            excluded_snapshot_ids=(RETRY_SOURCE,),
        )
    assert _notebook_row_count(engine, JOURNEY) == 0
    assert _select(scope, _request(selected=(RETRY_SOURCE,)), library=library).notebook_version == 1


def test_a_malformed_stored_row_is_a_typed_failure_not_an_empty_selection(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a corrupt stored column refuses the read instead of returning an empty notebook."""
    _seed_row(engine, selected=[RETRY_SOURCE], excluded=["not-a-source-identifier"])
    with pytest.raises(InvalidDocumentFailure) as malformed_exclusions:
        library.notebook_exclusions(scope)
    assert malformed_exclusions.value.details["field"] == "excluded_snapshot_ids"

    _replace_row(engine, selected=[RETRY_SOURCE, RETRY_SOURCE], excluded=[])
    with pytest.raises(InvalidDocumentFailure) as duplicate_selection:
        library.current_notebook(scope)
    assert duplicate_selection.value.details["field"] == "selected_snapshot_ids"

    _replace_row(engine, selected=[RETRY_SOURCE], excluded=[RETRY_SOURCE])
    with pytest.raises(InvalidDocumentFailure) as contradictory:
        library.current_notebook(scope)
    assert contradictory.value.details["field"] == "notebooks"


def test_a_journey_scoped_write_is_required(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove the operation and the adapter refuse an owner-only scope, which has no notebook key."""
    owner_only = Scope(owner_id=OWNER, journey_id=None)
    with pytest.raises(ValueError, match="journey-scoped"):
        notebook.select_notebook_sources(
            owner_only,
            _request(selected=(RETRY_SOURCE,)),
            library=library,
            clock=lambda: FIXED_TIME,
        )
    with pytest.raises(ValueError, match="journey-scoped"):
        library.current_notebook(owner_only)
    with pytest.raises(ValueError, match="journey-scoped"):
        library.commit_notebook(
            owner_only,
            LearningNotebook(journey_id=JOURNEY, plan_id=PLAN, plan_version=1),
            expected_version=None,
            created_at=FIXED_TIME,
        )
    with pytest.raises(ValueError, match="journey's own selection"):
        library.commit_notebook(
            scope,
            LearningNotebook(journey_id=FOREIGN_JOURNEY, plan_id=PLAN, plan_version=1),
            expected_version=None,
            created_at=FIXED_TIME,
        )
    assert _notebook_row_count(engine, JOURNEY) == 0
    assert _notebook_row_count(engine, FOREIGN_JOURNEY) == 0


def test_a_foreign_snapshot_is_refused_exactly_as_an_unknown_one(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a selection resolves each named snapshot in the caller's scope before capture state.

    A snapshot actor A captured is invisible inside actor B's store, so naming it in B's revision
    must answer exactly what a well-formed identifier nothing holds answers: a selection can
    therefore not be used to learn whether a snapshot exists in another journey (D-06/T22). The
    caller's own captured snapshot still selects, both refusals write no version, and the stored row
    keeps its bytes afterwards.
    """
    foreign = Scope(owner_id=FOREIGN_OWNER, journey_id=FOREIGN_JOURNEY)
    _capture(library, scope, ((RETRY_SOURCE, "Retry jitter", RETRY_TEXT),))
    _capture(library, foreign, ((DEADLINE_SOURCE, "Request deadline", DEADLINE_TEXT),))

    first = _select(scope, _request(selected=(RETRY_SOURCE,)), library=library)
    assert first.notebook_version == 1
    assert first.selected_snapshot_ids == (RETRY_SOURCE,)
    before = _notebook_row(engine)
    assert _notebook_row_count(engine, JOURNEY) == 1
    assert _notebook_row_count(engine, FOREIGN_JOURNEY) == 0

    refused: list[NotFoundFailure] = []
    for snapshot in (DEADLINE_SOURCE, UNKNOWN_SOURCE):
        with pytest.raises(NotFoundFailure) as failure:
            _select(scope, _request(expected=1, selected=(snapshot,)), library=library)
        refused.append(failure.value)

    assert refused[0].code is refused[1].code is ErrorCode.NOT_FOUND
    assert refused[0].message == refused[1].message
    assert dict(refused[0].details) == dict(refused[1].details) == {}
    assert refused[0].retryable is refused[1].retryable is False
    assert _notebook_row(engine) == before
    assert _notebook_row_count(engine, JOURNEY) == 1
    assert _notebook_row_count(engine, FOREIGN_JOURNEY) == 0
    # The captured snapshot still selects after the refusals, so the guard is about scope and
    # capture state rather than about any revision that follows a refusal.
    assert (
        _select(
            scope, _request(expected=1, selected=(RETRY_SOURCE,)), library=library
        ).notebook_version
        == 2
    )


def test_a_foreign_exclusion_is_refused_exactly_as_an_unknown_one(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove the exclusion half of one revision is resolved in the caller's scope as well.

    Both lists commit together, so an exclusion naming a snapshot another journey captured must be
    refused by the identical not-found an unknown identifier raises, and neither half of the stored
    version may move.
    """
    foreign = Scope(owner_id=FOREIGN_OWNER, journey_id=FOREIGN_JOURNEY)
    _capture(library, scope, ((BREAKER_SOURCE, "Circuit breaker", BREAKER_TEXT),))
    _capture(library, foreign, ((DEADLINE_SOURCE, "Request deadline", DEADLINE_TEXT),))

    first = _select(scope, _request(selected=(BREAKER_SOURCE,)), library=library)
    assert first.notebook_version == 1
    before = _notebook_row(engine)

    refused: list[NotFoundFailure] = []
    for snapshot in (DEADLINE_SOURCE, UNKNOWN_SOURCE):
        with pytest.raises(NotFoundFailure) as failure:
            _select(
                scope,
                _request(expected=1, selected=(BREAKER_SOURCE,), excluded=(snapshot,)),
                library=library,
            )
        refused.append(failure.value)

    assert refused[0].code is refused[1].code is ErrorCode.NOT_FOUND
    assert refused[0].message == refused[1].message
    assert dict(refused[0].details) == dict(refused[1].details) == {}
    assert _notebook_row(engine) == before
    assert _notebook_row_count(engine, JOURNEY) == 1


def test_an_uncaptured_snapshot_is_refused_by_the_scope_without_a_version(
    engine: Engine, scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a snapshot this journey never captured is refused and no version is written.

    The capture state is only observable after the scope resolution has run, so a well-formed
    identifier the caller's own journey holds no captured source for answers the same not-found an
    unknown identifier raises: distinguishing the two would be the existence oracle the store
    forbids, and the selection writes neither half of the revision. The stored row is unchanged and
    a later revision over a captured snapshot still advances the version.
    """
    _capture(library, scope, ((RETRY_SOURCE, "Retry jitter", RETRY_TEXT),))
    first = _select(scope, _request(selected=(RETRY_SOURCE,)), library=library)
    assert first.notebook_version == 1
    before = _notebook_row(engine)

    refused: list[NotFoundFailure] = []
    for snapshot in (DEADLINE_SOURCE, UNKNOWN_SOURCE):
        with pytest.raises(NotFoundFailure) as failure:
            _select(scope, _request(expected=1, selected=(snapshot,)), library=library)
        refused.append(failure.value)

    assert refused[0].code is refused[1].code is ErrorCode.NOT_FOUND
    assert refused[0].message == refused[1].message
    assert dict(refused[0].details) == dict(refused[1].details) == {}
    assert _notebook_row(engine) == before
    assert _notebook_row_count(engine, JOURNEY) == 1
    assert _notebook_row_count(engine, UNKNOWN_JOURNEY) == 0
    assert (
        _select(
            scope, _request(expected=1, selected=(RETRY_SOURCE,)), library=library
        ).notebook_version
        == 2
    )
