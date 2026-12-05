"""I3.02: the derived passage index, its stable identity and its scope-filtered retrieval.

Every test proves one part of the card:

* a passage identifier is allocated once and reused when the same source version and offsets are
  re-indexed, and a second rebuild writes nothing at all;
* a rebuild of an emptied index mints new identifiers and is still compared by content hash and by
  the same ``(source_id, source_version, chunk_index)`` boundaries, never by the identifiers;
* the chunker is a pure function of the stored text and the offsets: one fixed text yields one fixed
  plan, no timestamp or random value can move a boundary, and the windows cover every non-whitespace
  character exactly once;
* scope is applied inside the statement, so a foreign passage, an excluded source and a passage that
  is no longer the exact slice of a current source version are never returned, and a probe against
  another owner's passage is byte-for-byte the probe against one that never existed;
* the passage rows and their ``passage_fts`` rows are written in one transaction: a refused insert
  leaves neither, and a deletion leaves no retrieval behind;
* verification reports missing, extra and stale-text chunks without writing anything, and the two
  developer commands rebuild and report drift with one JSON summary line each.

All fixtures are synthetic and offline: identifiers are literals, timestamps are fixed, source
text is generated from one reviewed sentence, and no test reads the wall clock, a model, a search
provider or the network. Databases are real migrated files copied from the session template
(``tests/conftest.py``), so every statement runs with WAL, the busy timeout, foreign keys and the
FTS5 extension exactly as the demo deployment does.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import ColumnElement, Engine, delete, insert, select, update

from roleward.adapters.persistence.passages import (
    PassageWriteFailure,
    SqlitePassageIndex,
)
from roleward.adapters.persistence.sqlite.engine import connection_scope, create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS, PASSAGES, RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.dev import cli
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.passages import (
    MAX_CHUNK_CHARS,
    MAX_QUERY_TERMS,
    PassageDriftKind,
    PassageIndex,
    PassageQuery,
    PlannedPassage,
    chunk_source,
    fts_match_expression,
    passage_content_hash,
    plan_passages,
)
from roleward.engine.ports.store import CapturedSourceRecord, NotFoundFailure, canonical_json_bytes
from roleward.engine.runtime.errors import D06_ERROR_DETAIL_KEYS
from roleward.engine.runtime.input_text import NormalisedText

#: The two synthetic principals; neither may see the other's passage.
OWNER_A: Final[str] = "owner:a"
OWNER_B: Final[str] = "owner:b"

#: One journey per principal, so a scope filter is exercised on both columns.
JOURNEY_A: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000a1"
JOURNEY_B: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000b1"

#: One captured source per principal, plus a second source for the excluded-source test.
SOURCE_A: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000c1"
SOURCE_A_SECOND: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000c2"
SOURCE_B: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000c3"

#: A `profile` record with two versions, to prove a passage of a superseded version is excluded.
PROFILE_RECORD: Final[str] = "profile:0190f3a0-0000-7000-8000-0000000000d1"

#: A passage identifier that no rebuild ever minted, the unknown half of every comparison.
UNKNOWN_PASSAGE: Final[str] = "span:0190f3a0-0000-7000-8000-0000000000ff"

#: Fixed instants: no test reads the wall clock, so a rerun cannot change a stored value.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The term only the first owner's first source contains, and the one the pagination sources repeat.
TERM_A: Final[str] = "idempotency"
TERM_B: Final[str] = "pagination"

#: Text a superseded profile version holds; no source record carries it.
SUPERSEDED_TEXT: Final[str] = (
    "obsolete profile text that a superseded record version once held and no source repeats"
)


def _note(term: str, paragraphs: int) -> str:
    """Build one synthetic source document with deterministic paragraph boundaries.

    Args:
        term: Distinctive word every paragraph of the document repeats.
        paragraphs: Number of paragraphs to join with a blank line.

    Returns:
        The document text. It repeats no term of the other fixture document, which is what lets a
        search prove that one owner's passage cannot be returned in another owner's scope.
    """
    return "\n\n".join(
        f"{term.capitalize()} note {index}: a retry after a timeout must not repeat an effect the "
        f"first attempt already caused, because the {term} record is written once and read back."
        for index in range(1, paragraphs + 1)
    )


#: A document long enough to need several chunks, and the shorter documents of the other sources.
SOURCE_A_TEXT: Final[str] = _note(TERM_A, 30)
SOURCE_A_SECOND_TEXT: Final[str] = _note(TERM_B, 12)
SOURCE_B_TEXT: Final[str] = _note(TERM_B, 12)


def _locator(source_id: str) -> str:
    """Return the synthetic capture locator one stored source is written with.

    Args:
        source_id: Snapshot identifier the source is stored under.

    Returns:
        A private locator, which is also the base of every chunk locator the adapter writes.
    """
    return f"private://{source_id}"


def _scope(owner_id: str, journey_id: str | None) -> Scope:
    """Build one authorisation scope for a synthetic principal.

    Args:
        owner_id: Owner the caller is authorised for.
        journey_id: Journey the caller is authorised for, or `None` for an owner-scoped call.

    Returns:
        The scope every adapter method takes first.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _expected_plan(
    source_id: str, text: str, *, source_version: int = 1
) -> tuple[PlannedPassage, ...]:
    """Compute the plan the adapter is expected to produce for one stored source.

    Args:
        source_id: Snapshot identifier the source is stored under.
        text: Stored source text.
        source_version: Record version the source is stored at.

    Returns:
        The planned passages, computed with the port's own rule and the locator the fixture stores.
    """
    return plan_passages(source_id, source_version, _locator(source_id), text)


@dataclass(frozen=True, slots=True)
class StoredRow:
    """One `passages` row exactly as the database holds it, for an explicit comparison.

    Attributes:
        passage_id: Stored `span:<uuid7>` identifier.
        owner_id: Owner the row is scoped to.
        journey_id: Journey the row is scoped to, or `None`.
        source_id: Source version the row was cut from.
        source_version: Version of that source record.
        chunk_index: Chunk position inside the source version.
        span_start: First character offset, inclusive.
        span_end: One past the last character offset, exclusive.
        locator: Display locator of the chunk.
        text: Stored chunk text.
        content_hash: Stored SHA-256 of that text.
        created_at: Instant the row was first written.
    """

    passage_id: str
    owner_id: str
    journey_id: str | None
    source_id: str
    source_version: int
    chunk_index: int
    span_start: int
    span_end: int
    locator: str
    text: str
    content_hash: str
    created_at: str

    @property
    def boundary(self) -> tuple[str, int, int, int, int, str]:
        """Return the identifier-free boundary of this row.

        Returns:
            Source identifier, version, chunk index, offsets and content hash — everything a rebuild
            must reproduce and nothing it may not.
        """
        return (
            self.source_id,
            self.source_version,
            self.chunk_index,
            self.span_start,
            self.span_end,
            self.content_hash,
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
def index(engine: Engine) -> SqlitePassageIndex:
    """Build the passage index adapter over this test's engine, with a pinned clock.

    Args:
        engine: This test's engine.

    Returns:
        An adapter whose `created_at` column is the fixture's fixed instant, so no assertion depends
        on when the suite ran.
    """
    return SqlitePassageIndex(engine, clock=lambda: FIXED_TIME)


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one journey row for an owner that already exists.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="career_transition",
                status="active",
                title="Synthetic I3 passage journey",
                target_date=None,
                hours_per_week=8,
                capacity_minutes=[480, 480],
                updated_at=FIXED_TIMESTAMP,
                version=1,
            )
        )


def _store_source(engine: Engine, scope: Scope, source_id: str, text: str) -> None:
    """Store one captured synthetic source through the real record store.

    Using the store rather than a hand-written row is what makes the fixture authoritative: the
    payload is a validated `CapturedSourceRecord`, its snapshot carries the text's own hash, and the
    adapter re-verifies it before it cuts a passage.

    Args:
        engine: This test's engine.
        scope: Owner and journey the source belongs to.
        source_id: Snapshot identifier to store.
        text: Exact source text to capture.
    """
    normalised = NormalisedText(text)
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind="documentation",
            title=f"Synthetic source {source_id}",
            locator=_locator(source_id),
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=FIXED_TIME,
            applicability="synthetic I3 passage fixture",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )
    SqliteRecordStore(engine).put(
        scope, source_id, record, created_at=FIXED_TIME, expected_version=None
    )


def _rows(engine: Engine) -> tuple[StoredRow, ...]:
    """Read every stored passage row, in boundary order.

    Args:
        engine: This test's engine.

    Returns:
        The rows as they are stored, with no adapter decoding and no scope filter: the test sees
        exactly what the database holds.
    """
    with connection_scope(engine) as connection:
        rows = connection.execute(
            select(
                PASSAGES.c.passage_id,
                PASSAGES.c.owner_id,
                PASSAGES.c.journey_id,
                PASSAGES.c.source_id,
                PASSAGES.c.source_version,
                PASSAGES.c.chunk_index,
                PASSAGES.c.span_start,
                PASSAGES.c.span_end,
                PASSAGES.c.locator,
                PASSAGES.c.text,
                PASSAGES.c.content_hash,
                PASSAGES.c.created_at,
            ).order_by(
                PASSAGES.c.source_id,
                PASSAGES.c.source_version,
                PASSAGES.c.chunk_index,
            )
        ).all()
    return tuple(
        StoredRow(
            passage_id=str(row.passage_id),
            owner_id=str(row.owner_id),
            journey_id=None if row.journey_id is None else str(row.journey_id),
            source_id=str(row.source_id),
            source_version=int(row.source_version),
            chunk_index=int(row.chunk_index),
            span_start=int(row.span_start),
            span_end=int(row.span_end),
            locator=str(row.locator),
            text=str(row.text),
            content_hash=str(row.content_hash),
            created_at=str(row.created_at),
        )
        for row in rows
    )


def _fts_index_size(engine: Engine) -> int:
    """Count the rows the FTS5 index holds, bypassing the scope-filtered query path.

    Args:
        engine: This test's engine.

    Returns:
        The number of `passage_fts` rows the X.04 triggers maintain beside the passage rows.
    """
    with connection_scope(engine) as connection:
        return int(connection.exec_driver_sql("SELECT count(*) FROM passage_fts").scalar_one())


def _fts_matches(engine: Engine, term: str) -> tuple[str, ...]:
    """Return the passage identifiers FTS5 itself matches for one term.

    Args:
        engine: This test's engine.
        term: A single FTS5 term, never a query expression.

    Returns:
        Matched identifiers in index order. This is the trigger-maintained half of the index, read
        without the scope and slice predicates the adapter applies on top of it.
    """
    with connection_scope(engine) as connection:
        rows = connection.exec_driver_sql(
            "SELECT passage_id FROM passage_fts WHERE passage_fts MATCH ? ORDER BY passage_id",
            (term,),
        ).all()
    return tuple(str(row[0]) for row in rows)


def _snapshot(engine: Engine) -> tuple[tuple[StoredRow, ...], int]:
    """Capture every stored passage row and the index size, to prove a read wrote nothing.

    Args:
        engine: This test's engine.

    Returns:
        The rows and the FTS row count.
    """
    return (_rows(engine), _fts_index_size(engine))


def _delete_passages(engine: Engine, clause: ColumnElement[bool]) -> None:
    """Delete passages matching a predicate, outside the adapter.

    Args:
        engine: This test's engine.
        clause: The predicate to delete by. Test-only SQL: it simulates a dropped derived index or
            an operator deleting a row, which is exactly the drift verification must report.
    """
    with engine.begin() as connection:
        connection.execute(delete(PASSAGES).where(clause))


def _insert_passage(
    engine: Engine,
    *,
    passage_id: str,
    owner_id: str,
    journey_id: str | None,
    source_id: str,
    chunk_index: int,
    span_start: int,
    text: str,
    source_version: int = 1,
    locator: str = "synthetic passage row",
) -> None:
    """Insert one passage row directly, as a hand-written or corrupted row would appear.

    Args:
        engine: This test's engine.
        passage_id: Identifier the row claims; it must match the D-04 grammar.
        owner_id: Owner column the row claims.
        journey_id: Journey column the row claims, or `None`.
        source_id: Source version the row claims.
        chunk_index: Chunk position the row claims.
        span_start: First character offset of the claimed window.
        text: Text the row stores; its width is the claimed span width.
        source_version: Version of the source record the row points at.
        locator: Display locator the row carries.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(PASSAGES).values(
                passage_id=passage_id,
                owner_id=owner_id,
                journey_id=journey_id,
                source_id=source_id,
                source_version=source_version,
                chunk_index=chunk_index,
                span_start=span_start,
                span_end=span_start + len(text),
                locator=locator,
                text=text,
                content_hash=passage_content_hash(text),
                created_at=FIXED_TIMESTAMP,
            )
        )


def _serialised(error: NotFoundFailure) -> bytes:
    """Render one failure as the canonical bytes two failures must match to be indistinguishable.

    Args:
        error: Failure a scoped probe raised.

    Returns:
        The canonical JSON of its code, message, details and retryability, exactly the payload a
        caller or the transport could observe.
    """
    return canonical_json_bytes(
        {
            "code": error.code.value,
            "message": error.message,
            "details": dict(error.details),
            "retryable": error.retryable,
        }
    )


def test_the_chunker_pins_one_plan_for_one_fixed_text() -> None:
    """The boundary rule is a pure function: one fixed text has one fixed, hand-checked plan."""
    text = "alpha beta\n\ngamma delta\n\nepsilon zeta"

    first = plan_passages(SOURCE_A, 1, _locator(SOURCE_A), text, max_chars=16)
    second = plan_passages(SOURCE_A, 1, _locator(SOURCE_A), text, max_chars=16)

    assert first == second
    assert [(plan.span.span_start, plan.span.span_end, plan.text) for plan in first] == [
        (0, 10, "alpha beta"),
        (12, 23, "gamma delta"),
        (25, 37, "epsilon zeta"),
    ]
    assert [plan.chunk_index for plan in first] == [0, 1, 2]
    assert [plan.content_hash for plan in first] == [
        passage_content_hash("alpha beta"),
        passage_content_hash("gamma delta"),
        passage_content_hash("epsilon zeta"),
    ]
    assert [plan.locator for plan in first] == [
        f"{_locator(SOURCE_A)}#chars=0-10",
        f"{_locator(SOURCE_A)}#chars=12-23",
        f"{_locator(SOURCE_A)}#chars=25-37",
    ]


def test_a_boundary_never_depends_on_the_source_version() -> None:
    """Re-indexing the same text under a new version moves no boundary, only the identity."""
    text = _note(TERM_A, 4)

    version_one = plan_passages(SOURCE_A, 1, _locator(SOURCE_A), text)
    version_two = plan_passages(SOURCE_A, 2, _locator(SOURCE_A), text)

    assert [plan.span for plan in version_two] == [plan.span for plan in version_one]
    assert [plan.source_version for plan in version_one] == [1] * len(version_one)
    assert [plan.source_version for plan in version_two] == [2] * len(version_two)


def test_the_windows_cover_every_non_whitespace_character_exactly_once() -> None:
    """The plan is ordered, bounded and lossless, so no source character is skipped or repeated."""
    spans = chunk_source(SOURCE_A_TEXT)

    assert len(spans) > 1
    assert spans[0].span_start == 0
    assert spans[-1].span_end == len(SOURCE_A_TEXT)
    for span, following in zip(spans, spans[1:], strict=False):
        assert span.span_end <= following.span_start
        assert SOURCE_A_TEXT[span.span_end : following.span_start].strip() == ""
    for span in spans:
        assert span.text == SOURCE_A_TEXT[span.span_start : span.span_end]
        assert span.text == span.text.rstrip()
        assert span.text.strip()
        assert len(span.text) <= MAX_CHUNK_CHARS
    for index, character in enumerate(SOURCE_A_TEXT):
        if character.isspace():
            continue
        owners = [span for span in spans if span.span_start <= index < span.span_end]
        assert len(owners) == 1
    assert chunk_source(SOURCE_A_TEXT) == spans


def test_a_rebuild_writes_the_plan_and_a_second_rebuild_writes_nothing(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """Identity is stable: every chunk keeps its identifier, and a rerun writes nothing."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _store_source(engine, _scope(OWNER_A, JOURNEY_A), SOURCE_A, SOURCE_A_TEXT)
    scope = _scope(OWNER_A, JOURNEY_A)
    expected = _expected_plan(SOURCE_A, SOURCE_A_TEXT)

    first = index.rebuild(scope)
    after_first = _rows(engine)
    second = index.rebuild(scope)
    after_second = _rows(engine)

    assert isinstance(index, PassageIndex)
    assert first.source_count == 1
    assert first.written == len(expected) == len(after_first)
    assert first.updated == 0
    assert first.unchanged == 0
    assert first.removed == 0
    assert first.expected_digest == first.stored_digest
    assert first.current
    assert second.written == 0
    assert second.updated == 0
    assert second.unchanged == len(expected)
    assert second.removed == 0
    assert second.expected_digest == second.stored_digest == first.expected_digest
    assert after_second == after_first
    assert [row.passage_id for row in after_second] == [row.passage_id for row in after_first]
    for row, plan in zip(after_second, expected, strict=True):
        assert row.passage_id.startswith("span:")
        assert row.text == plan.text
        assert row.chunk_index == plan.chunk_index
        assert row.source_version == 1
        assert row.owner_id == OWNER_A
        assert row.journey_id == JOURNEY_A
        assert row.content_hash == plan.content_hash
        assert row.created_at == FIXED_TIMESTAMP
    assert _fts_index_size(engine) == len(after_second)


def test_a_fresh_rebuild_matches_by_content_hash_not_by_its_identifiers(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """A dropped index is rebuilt to the same content under new identifiers and one digest."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _store_source(engine, _scope(OWNER_A, JOURNEY_A), SOURCE_A, SOURCE_A_TEXT)
    scope = _scope(OWNER_A, JOURNEY_A)

    first = index.rebuild(scope)
    before = _rows(engine)
    _delete_passages(engine, PASSAGES.c.source_id == SOURCE_A)
    assert _rows(engine) == ()
    assert _fts_index_size(engine) == 0

    second = index.rebuild(scope)
    after = _rows(engine)

    assert second.written == len(before)
    assert second.unchanged == 0
    assert second.expected_digest == second.stored_digest == first.expected_digest
    assert [row.boundary for row in after] == [row.boundary for row in before]
    assert [row.text for row in after] == [row.text for row in before]
    assert {row.passage_id for row in after}.isdisjoint({row.passage_id for row in before})


def test_a_foreign_scope_probe_is_byte_for_byte_the_unknown_probe(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """Scope is applied in the statement: a foreign passage is never returned or identified."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    _store_source(engine, _scope(OWNER_A, JOURNEY_A), SOURCE_A, SOURCE_A_TEXT)
    _store_source(engine, _scope(OWNER_B, JOURNEY_B), SOURCE_B, SOURCE_B_TEXT)
    scope_a = _scope(OWNER_A, JOURNEY_A)
    scope_b = _scope(OWNER_B, JOURNEY_B)
    index.rebuild(scope_a)
    index.rebuild(scope_b)
    own = index.read(scope_a, _rows(engine)[0].passage_id)

    with pytest.raises(NotFoundFailure) as foreign:
        index.read(scope_b, own.passage_id)
    with pytest.raises(NotFoundFailure) as unknown:
        index.read(scope_b, UNKNOWN_PASSAGE)

    assert index.search(scope_a, PassageQuery(TERM_A))
    assert index.search(scope_b, PassageQuery(TERM_A)) == ()
    assert index.search(_scope(OWNER_B, None), PassageQuery(TERM_A)) == ()
    assert {record.source_id for record in index.search(scope_b, PassageQuery(TERM_B))} == {
        SOURCE_B
    }
    assert type(foreign.value) is type(unknown.value) is NotFoundFailure
    assert _serialised(foreign.value) == _serialised(unknown.value)
    assert dict(foreign.value.details) == dict(unknown.value.details) == {}
    assert set(foreign.value.details) <= D06_ERROR_DETAIL_KEYS
    assert foreign.value.retryable is False


def test_search_excludes_an_excluded_source_and_a_passage_no_longer_the_source_slice(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """A source the caller excluded, and a chunk whose text left its window, are never retrieved."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    scope = _scope(OWNER_A, JOURNEY_A)
    _store_source(engine, scope, SOURCE_A, SOURCE_A_TEXT)
    _store_source(engine, scope, SOURCE_A_SECOND, SOURCE_A_SECOND_TEXT)
    index.rebuild(scope)
    searchable = index.search(scope, PassageQuery(TERM_A))
    excluded = index.search(scope, PassageQuery(TERM_A, exclude_source_ids=(SOURCE_A,)))
    target = searchable[0]

    with engine.begin() as connection:
        connection.execute(
            update(PASSAGES)
            .where(PASSAGES.c.passage_id == target.passage_id)
            .values(text="stale text that no longer sits in its recorded window")
        )
    after_edit = index.search(scope, PassageQuery(TERM_A))
    verification = index.verify(scope)
    with pytest.raises(NotFoundFailure):
        index.read(scope, target.passage_id)
    repaired = index.rebuild(scope)
    after_repair = index.search(scope, PassageQuery(TERM_A))

    assert {record.source_id for record in searchable} == {SOURCE_A}
    assert excluded == ()
    assert after_edit
    assert target.passage_id not in {record.passage_id for record in after_edit}
    assert [entry.kind for entry in verification.drift] == [PassageDriftKind.STALE_TEXT]
    assert verification.drift[0].passage_id == target.passage_id
    assert verification.stored_digest != verification.expected_digest
    assert repaired.updated == 1
    assert repaired.written == 0
    assert repaired.removed == 0
    assert repaired.unchanged == (
        len(_expected_plan(SOURCE_A, SOURCE_A_TEXT))
        + len(_expected_plan(SOURCE_A_SECOND, SOURCE_A_SECOND_TEXT))
        - 1
    )
    assert repaired.expected_digest == repaired.stored_digest
    assert target.passage_id in {record.passage_id for record in after_repair}
    assert index.read(scope, target.passage_id).text == target.text


def test_a_query_is_data_and_never_becomes_fts5_syntax() -> None:
    """Caller query text is tokenised and quoted, so it can never act as an FTS5 expression."""
    # FTS5's own operator words are ordinary terms here: the rule is every token of letters and
    # digits, quoted and ANDed, with no exceptions a caller could use to change the expression.
    assert fts_match_expression("Retry OR idempotency") == '"retry" AND "or" AND "idempotency"'
    assert fts_match_expression("retry retry RETRY") == '"retry"'
    assert fts_match_expression('"idempotency note"') == '"idempotency" AND "note"'
    assert (
        fts_match_expression("source_id:foo NOT bar")
        == '"source" AND "id" AND "foo" AND "not" AND "bar"'
    )
    assert fts_match_expression("") is None
    assert fts_match_expression("!!! *** ( ) :") is None

    many = fts_match_expression(" ".join(f"term{index}" for index in range(20)))

    assert many is not None
    assert len(many.split(" AND ")) == MAX_QUERY_TERMS
    assert many.startswith('"term0"')


def test_a_passage_of_a_non_current_record_version_is_never_returned(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """Retrieval joins the current source, so a superseded or non-source row is never returned."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    scope = _scope(OWNER_A, JOURNEY_A)
    _store_source(engine, scope, SOURCE_A, SOURCE_A_TEXT)
    index.rebuild(scope)
    obsolete_passage = "span:0190f3a0-0000-7000-8000-0000000000e1"
    with engine.begin() as connection:
        for version, superseded_by in ((1, 2), (2, None)):
            connection.execute(
                insert(RECORDS).values(
                    record_id=PROFILE_RECORD,
                    version=version,
                    record_type="profile",
                    schema_version=1,
                    owner_id=OWNER_A,
                    journey_id=JOURNEY_A,
                    payload={"text": SUPERSEDED_TEXT},
                    content_hash="0" * 64,
                    created_at=FIXED_TIMESTAMP,
                    superseded_by=superseded_by,
                )
            )
    _insert_passage(
        engine,
        passage_id=obsolete_passage,
        owner_id=OWNER_A,
        journey_id=JOURNEY_A,
        source_id=PROFILE_RECORD,
        chunk_index=0,
        span_start=0,
        text=SUPERSEDED_TEXT,
        source_version=1,
    )

    with pytest.raises(NotFoundFailure):
        index.read(scope, obsolete_passage)

    assert index.search(scope, PassageQuery("obsolete")) == ()
    assert [entry.kind for entry in index.verify(scope).drift] == [PassageDriftKind.EXTRA]


def test_a_failed_rebuild_leaves_neither_a_passage_nor_its_fts_row(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """Rows and index rows commit together: a refused insert rolls back everything it wrote."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    scope = _scope(OWNER_A, JOURNEY_A)
    _store_source(engine, scope, SOURCE_A, SOURCE_A_TEXT)
    expected = _expected_plan(SOURCE_A, SOURCE_A_TEXT)
    last = expected[-1]
    # One foreign row already occupies the last boundary, so the rebuild writes every earlier chunk
    # and is then refused. A rollback that covered only the failing statement would leave those
    # earlier passages and their trigger-written index rows behind.
    _insert_passage(
        engine,
        passage_id="span:0190f3a0-0000-7000-8000-0000000000e2",
        owner_id=OWNER_B,
        journey_id=JOURNEY_B,
        source_id=SOURCE_A,
        chunk_index=last.chunk_index,
        span_start=last.span.span_start,
        text=last.text,
    )

    with pytest.raises(PassageWriteFailure):
        index.rebuild(scope)

    rows = _rows(engine)
    assert [row.passage_id for row in rows] == ["span:0190f3a0-0000-7000-8000-0000000000e2"]
    assert _fts_index_size(engine) == 1
    assert index.search(scope, PassageQuery(TERM_A)) == ()
    assert [entry.kind for entry in index.verify(scope).drift] == [PassageDriftKind.MISSING] * len(
        expected
    )


def test_deleting_a_source_removes_its_retrieval_and_no_foreign_row(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """The deletion hook removes the scope's rows only and leaves no index row behind."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    scope_a = _scope(OWNER_A, JOURNEY_A)
    scope_b = _scope(OWNER_B, JOURNEY_B)
    _store_source(engine, scope_a, SOURCE_A, SOURCE_A_TEXT)
    _store_source(engine, scope_b, SOURCE_B, SOURCE_B_TEXT)
    index.rebuild(scope_a)
    index.rebuild(scope_b)
    plan_a = _expected_plan(SOURCE_A, SOURCE_A_TEXT)
    plan_b = _expected_plan(SOURCE_B, SOURCE_B_TEXT)
    first_passage = index.search(scope_a, PassageQuery(TERM_A))[0]

    foreign = index.delete_source(scope_b, SOURCE_A)
    removed = index.delete_source(scope_a, SOURCE_A, 1)

    assert foreign == 0
    assert removed == len(plan_a)
    assert [row.source_id for row in _rows(engine)] == [SOURCE_B] * len(plan_b)
    assert _fts_index_size(engine) == len(plan_b)
    assert _fts_matches(engine, TERM_A) == ()
    assert index.search(scope_a, PassageQuery(TERM_A)) == ()
    assert index.search(scope_b, PassageQuery(TERM_B))
    with pytest.raises(NotFoundFailure):
        index.read(scope_a, first_passage.passage_id)


def test_verify_reports_missing_extra_and_stale_text_without_writing(
    engine: Engine, index: SqlitePassageIndex
) -> None:
    """Verification is read-only and reports each kind of drift with the two index digests."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    scope = _scope(OWNER_A, JOURNEY_A)
    _store_source(engine, scope, SOURCE_A, SOURCE_A_TEXT)
    index.rebuild(scope)
    plan = _expected_plan(SOURCE_A, SOURCE_A_TEXT)
    rows = _rows(engine)

    clean = index.verify(scope)
    assert clean.current
    assert clean.drift == ()
    assert clean.source_count == 1
    assert clean.expected_count == clean.stored_count == len(rows)
    assert clean.expected_digest == clean.stored_digest

    _delete_passages(engine, PASSAGES.c.passage_id == rows[0].passage_id)
    before_missing = _snapshot(engine)
    missing = index.verify(scope)
    assert _snapshot(engine) == before_missing
    assert [entry.kind for entry in missing.drift] == [PassageDriftKind.MISSING]
    assert missing.drift[0].chunk_index == rows[0].chunk_index
    assert missing.drift[0].passage_id is None
    assert missing.stored_count == len(rows) - 1
    assert missing.stored_digest != missing.expected_digest
    assert not missing.current
    index.rebuild(scope)
    assert index.verify(scope).current

    with engine.begin() as connection:
        connection.execute(
            update(PASSAGES)
            .where(PASSAGES.c.passage_id == rows[1].passage_id)
            .values(text="a text that is not the slice of its recorded window")
        )
    before_stale = _snapshot(engine)
    stale = index.verify(scope)
    assert _snapshot(engine) == before_stale
    assert [entry.kind for entry in stale.drift] == [PassageDriftKind.STALE_TEXT]
    assert stale.drift[0].passage_id == rows[1].passage_id
    assert stale.stored_digest != stale.expected_digest
    index.rebuild(scope)
    assert index.verify(scope).current

    extra_id = "span:0190f3a0-0000-7000-8000-0000000000e3"
    _insert_passage(
        engine,
        passage_id=extra_id,
        owner_id=OWNER_A,
        journey_id=JOURNEY_A,
        source_id=SOURCE_A,
        chunk_index=len(plan),
        span_start=0,
        text=SOURCE_A_TEXT[:12],
    )
    before_extra = _snapshot(engine)
    extra = index.verify(scope)
    assert _snapshot(engine) == before_extra
    assert [entry.kind for entry in extra.drift] == [PassageDriftKind.EXTRA]
    assert extra.drift[0].passage_id == extra_id
    assert extra.stored_digest != extra.expected_digest
    _delete_passages(engine, PASSAGES.c.passage_id == extra_id)
    assert index.verify(scope).current


def test_the_developer_commands_rebuild_and_report_drift(
    migrated_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The two commands rebuild, report drift and write nothing when they only verify."""
    seeded = create_sqlite_engine(migrated_db_path)
    try:
        _seed_owner(seeded, OWNER_A)
        _seed_journey(seeded, OWNER_A, JOURNEY_A)
        _store_source(seeded, _scope(OWNER_A, JOURNEY_A), SOURCE_A, SOURCE_A_TEXT)
    finally:
        seeded.dispose()
    plan = _expected_plan(SOURCE_A, SOURCE_A_TEXT)

    unindexed = cli.main(["verify-passages", "--db", str(migrated_db_path)])
    before = json.loads(capsys.readouterr().out.strip())
    rebuilt = cli.main(["reindex-passages", "--db", str(migrated_db_path)])
    first_rebuild = json.loads(capsys.readouterr().out.strip())
    rerun = cli.main(["reindex-passages", "--db", str(migrated_db_path)])
    second_rebuild = json.loads(capsys.readouterr().out.strip())
    verified = cli.main(["verify-passages", "--db", str(migrated_db_path)])
    after_rebuild = json.loads(capsys.readouterr().out.strip())

    assert unindexed == cli.EXIT_STALE
    assert before["status"] == "drift"
    assert before["command"] == "verify-passages"
    assert before["scopes"] == 1
    assert before["sources"] == 1
    assert before["expected"] == len(plan)
    assert before["stored"] == 0
    assert before["drift_count"] == len(plan)
    assert {entry["kind"] for entry in before["drift"]} == {"missing"}
    assert before["problems"] == []
    assert rebuilt == 0
    assert first_rebuild["status"] == "clean"
    assert first_rebuild["command"] == "reindex-passages"
    assert first_rebuild["written"] == len(plan)
    assert first_rebuild["unchanged"] == 0
    assert first_rebuild["removed"] == 0
    assert first_rebuild["problems"] == []
    assert rerun == 0
    assert second_rebuild["written"] == 0
    assert second_rebuild["updated"] == 0
    assert second_rebuild["unchanged"] == len(plan)
    assert verified == 0
    assert after_rebuild["status"] == "clean"
    assert after_rebuild["drift_count"] == 0
    assert after_rebuild["stored"] == len(plan)

    inspector = create_sqlite_engine(migrated_db_path)
    try:
        rows = _rows(inspector)
        _delete_passages(inspector, PASSAGES.c.passage_id == rows[0].passage_id)
    finally:
        inspector.dispose()
    drifted = cli.main(["verify-passages", "--db", str(migrated_db_path)])
    drift_summary = json.loads(capsys.readouterr().out.strip())
    repaired = cli.main(["reindex-passages", "--db", str(migrated_db_path)])
    repair_summary = json.loads(capsys.readouterr().out.strip())
    recovered = cli.main(["verify-passages", "--db", str(migrated_db_path)])
    recovered_summary = json.loads(capsys.readouterr().out.strip())

    assert drifted == cli.EXIT_STALE
    assert drift_summary["drift_count"] == 1
    assert [entry["kind"] for entry in drift_summary["drift"]] == ["missing"]
    assert repaired == 0
    assert repair_summary["written"] == 1
    assert recovered == 0
    assert recovered_summary["status"] == "clean"

    misuse = cli.main(["verify-passages", "--journey", JOURNEY_A])
    misuse_summary = json.loads(capsys.readouterr().out.strip())

    assert misuse == cli.EXIT_STALE
    assert misuse_summary["status"] == "drift"
    assert misuse_summary["problems"]
