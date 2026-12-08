"""Scope and exactness tests for the one stored-passage read the citation view needs.

`GET /api/v1/journeys/{journey_id}/passages/{span_id}` publishes a citation's permitted excerpt,
and the whole claim rests on `SqliteLessonStore.stored_passage`. That read has two obligations, and
this module proves one of them per test:

* **The excerpt is the stored one.** The answered record carries the row's own text, locator,
  snapshot, version, hash and instant, and the record's constructor re-verifies the hash against the
  text, so a reader can quote it without opening the source.
* **Scope decides, and a refusal discloses nothing.** The read applies the same predicate
  `permitted_passages` applies — `owner_id` and, when the scope names one, `journey_id` — so a
  passage of another owner, a passage of another journey of the same owner and an identifier no
  row holds all raise the identical `NotFoundFailure`: same class, code, message, empty details and
  retryability. D-06/T22 forbids an existence oracle, and the failure's constructor takes no
  argument precisely so this cannot drift.
* **Only an indexed row can be read.** A row whose text and hash no longer agree is reported as an
  invalid document rather than returned, because quoting it would misquote the source. No read
  here reaches a source document, a fetch adapter or a rebuild, so the excerpt path adds no source.

The database is a copy of the session's migrated template (`tests/conftest.py`), so every statement
runs with WAL, the busy timeout and foreign keys exactly as the demo deployment does. Every
identifier, journey and excerpt is synthetic.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS, PASSAGES, RECORDS
from roleward.adapters.persistence.sqlite.store import write_transaction
from roleward.engine.contracts.ids import JourneyId, SpanId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.passages import PassageRecord, passage_content_hash
from roleward.engine.ports.store import InvalidDocumentFailure
from roleward.engine.runtime.errors import NotFoundFailure

#: Two synthetic principals; neither may read the other's passage.
OWNER_A: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000301"
OWNER_B: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000302"

#: Two journeys of one owner, plus one of the other owner. `uq_journeys_one_active` allows one
#: active journey per owner, so the owner's second journey is seeded as archived.
JOURNEY_A1: Final[JourneyId] = "journey:0190f3a0-9000-7000-8000-000000000311"
JOURNEY_A2: Final[JourneyId] = "journey:0190f3a0-9000-7000-8000-000000000312"
JOURNEY_B1: Final[JourneyId] = "journey:0190f3a0-9000-7000-8000-000000000313"

#: The stored snapshot each journey's passage was cut from. One source record belongs to one
#: owner/journey pair, so each seeded journey index has its own source version.
SOURCE_A1: Final[str] = "source:0190f3a0-9000-7000-8000-000000000321"
SOURCE_A2: Final[str] = "source:0190f3a0-9000-7000-8000-000000000322"
SOURCE_B1: Final[str] = "source:0190f3a0-9000-7000-8000-000000000323"
SOURCE_TAMPERED: Final[str] = "source:0190f3a0-9000-7000-8000-000000000324"

#: One passage each journey's index holds, and an identifier no row carries.
PASSAGE_A1: Final[SpanId] = "span:0190f3a0-9000-7000-8000-000000000331"
PASSAGE_A2: Final[SpanId] = "span:0190f3a0-9000-7000-8000-000000000332"
PASSAGE_B1: Final[SpanId] = "span:0190f3a0-9000-7000-8000-000000000333"
UNKNOWN_PASSAGE: Final[SpanId] = "span:0190f3a0-9000-7000-8000-0000000003ff"

#: The exact excerpt the owner's own citation quotes, and the locator the row records.
PASSAGE_TEXT: Final[str] = "A synthetic stored excerpt that a citation quotes verbatim."
LOCATOR: Final[str] = "Synthetic source, paragraph 3"

#: Fixed write instant: the read must return the stored value, so no test reads the wall clock.
COMMIT_TIME: Final[datetime] = datetime(2026, 12, 6, 10, 15, tzinfo=UTC)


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
def store(engine: Engine) -> SqliteLessonStore:
    """Build the lesson store under test on this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        A store with no state of its own, exactly as a request handler would build it.
    """
    return SqliteLessonStore(engine)


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=COMMIT_TIME.isoformat())
        )


def _seed_journey(
    engine: Engine, owner_id: str, journey_id: str, *, status: str = "active"
) -> None:
    """Insert one `journeys` projection row for an owner that already exists.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier to store.
        status: Stored status; an owner's second journey is seeded as `archived`.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="interview_sprint",
                status=status,
                title="Synthetic passage-read journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=COMMIT_TIME.isoformat(),
                version=1,
            )
        )


def _seed_source(engine: Engine, *, source_id: str, owner_id: str, journey_id: str) -> None:
    """Insert the stored source record version a seeded passage was cut from.

    Args:
        engine: This test's engine.
        source_id: `source:<uuid7>` identifier the passage's foreign key names.
        owner_id: Owner the source record is scoped to.
        journey_id: Journey the source record is scoped to.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(RECORDS).values(
                record_id=source_id,
                version=1,
                record_type="source",
                schema_version=1,
                owner_id=owner_id,
                journey_id=journey_id,
                # The passage read never decodes this payload: only the scope and the key are used.
                payload={"synthetic": True},
                content_hash=passage_content_hash(text="synthetic"),
                created_at=COMMIT_TIME.isoformat(),
                superseded_by=None,
            )
        )


def _seed_passage(
    engine: Engine,
    *,
    passage_id: str,
    owner_id: str,
    journey_id: str | None,
    source_id: str,
    text: str,
    content_hash: str | None = None,
) -> None:
    """Insert one derived passage row of the fixture source version.

    Args:
        engine: This test's engine.
        passage_id: `span:<uuid7>` identifier to store.
        owner_id: Owner the row is scoped to.
        journey_id: Journey the row is scoped to, or `None` for an owner-scoped source.
        source_id: `source:<uuid7>` identifier of the stored row the chunk was cut from.
        text: The stored excerpt.
        content_hash: Stored digest, or `None` for the digest the text produces. A test passes a
            mismatched digest to prove the read refuses a row that would misquote the source.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(PASSAGES).values(
                passage_id=passage_id,
                owner_id=owner_id,
                journey_id=journey_id,
                source_id=source_id,
                source_version=1,
                chunk_index=0,
                span_start=0,
                span_end=len(text),
                locator=LOCATOR,
                text=text,
                content_hash=passage_content_hash(text) if content_hash is None else content_hash,
                created_at=COMMIT_TIME.isoformat(),
            )
        )


def _seed_index(engine: Engine) -> None:
    """Seed both owners, their journeys and one passage per journey.

    Args:
        engine: This test's engine.
    """
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)
    _seed_journey(engine, OWNER_A, JOURNEY_A2, status="archived")
    _seed_journey(engine, OWNER_B, JOURNEY_B1)
    _seed_source(engine, source_id=SOURCE_A1, owner_id=OWNER_A, journey_id=JOURNEY_A1)
    _seed_source(engine, source_id=SOURCE_A2, owner_id=OWNER_A, journey_id=JOURNEY_A2)
    _seed_source(engine, source_id=SOURCE_B1, owner_id=OWNER_B, journey_id=JOURNEY_B1)
    _seed_passage(
        engine,
        passage_id=PASSAGE_A1,
        owner_id=OWNER_A,
        journey_id=JOURNEY_A1,
        source_id=SOURCE_A1,
        text=PASSAGE_TEXT,
    )
    _seed_passage(
        engine,
        passage_id=PASSAGE_A2,
        owner_id=OWNER_A,
        journey_id=JOURNEY_A2,
        source_id=SOURCE_A2,
        text=f"{PASSAGE_TEXT} (second journey)",
    )
    _seed_passage(
        engine,
        passage_id=PASSAGE_B1,
        owner_id=OWNER_B,
        journey_id=JOURNEY_B1,
        source_id=SOURCE_B1,
        text=f"{PASSAGE_TEXT} (another owner)",
    )


def _refusal(store: SqliteLessonStore, scope: Scope, passage_id: SpanId) -> NotFoundFailure:
    """Read one passage and return the not-found failure it raises.

    Args:
        store: The store under test.
        scope: Owner and journey the read runs inside.
        passage_id: Identifier the read names.

    Returns:
        The raised `NotFoundFailure`.

    Raises:
        AssertionError: If the read answers instead of refusing, which is the failure this helper
            exists to detect.
    """
    with pytest.raises(NotFoundFailure) as refused:
        store.stored_passage(scope, passage_id)
    return refused.value


def test_the_owner_reads_the_exact_excerpt_the_index_stored(
    engine: Engine, store: SqliteLessonStore
) -> None:
    """Prove the answered record is the stored row itself, hash-verified by its constructor."""
    _seed_index(engine)

    passage = store.stored_passage(Scope(owner_id=OWNER_A, journey_id=JOURNEY_A1), PASSAGE_A1)

    assert isinstance(passage, PassageRecord)
    assert passage.passage_id == PASSAGE_A1
    assert passage.source_id == SOURCE_A1
    assert passage.source_version == 1
    assert passage.locator == LOCATOR
    assert passage.text == PASSAGE_TEXT
    assert passage.content_hash == passage_content_hash(PASSAGE_TEXT)
    assert passage.created_at == COMMIT_TIME.isoformat()
    assert passage.owner_id == OWNER_A
    assert passage.journey_id == JOURNEY_A1


def test_a_foreign_journey_owner_and_an_unknown_span_are_one_refusal(
    engine: Engine, store: SqliteLessonStore
) -> None:
    """Prove the scope predicate hides every invisible row behind the identical not-found."""
    _seed_index(engine)
    scope = Scope(owner_id=OWNER_A, journey_id=JOURNEY_A1)

    other_journey = _refusal(store, scope, PASSAGE_A2)
    other_owner = _refusal(store, scope, PASSAGE_B1)
    unknown = _refusal(store, scope, UNKNOWN_PASSAGE)

    assert type(other_journey) is type(other_owner) is type(unknown) is NotFoundFailure
    for failure in (other_owner, unknown):
        assert failure.code is other_journey.code
        assert failure.message == other_journey.message
        assert dict(failure.details) == dict(other_journey.details) == {}
        assert failure.retryable is other_journey.retryable is False


def test_an_owner_scoped_read_sees_every_journey_of_that_owner_only(
    engine: Engine, store: SqliteLessonStore
) -> None:
    """Prove the journey predicate is the only difference `permitted_passages` also applies."""
    _seed_index(engine)
    owner_scope = Scope(owner_id=OWNER_A, journey_id=None)

    assert store.stored_passage(owner_scope, PASSAGE_A1).journey_id == JOURNEY_A1
    assert store.stored_passage(owner_scope, PASSAGE_A2).journey_id == JOURNEY_A2
    assert _refusal(store, owner_scope, PASSAGE_B1).code.value == "NOT_FOUND"


def test_a_row_whose_hash_no_longer_describes_its_text_is_never_quoted(
    engine: Engine, store: SqliteLessonStore
) -> None:
    """Prove a tampered row is reported as an invalid document rather than answered."""
    _seed_index(engine)
    _seed_source(engine, source_id=SOURCE_TAMPERED, owner_id=OWNER_A, journey_id=JOURNEY_A1)
    _seed_passage(
        engine,
        passage_id=UNKNOWN_PASSAGE,
        owner_id=OWNER_A,
        journey_id=JOURNEY_A1,
        source_id=SOURCE_TAMPERED,
        text=PASSAGE_TEXT,
        content_hash="0" * 64,
    )

    with pytest.raises(InvalidDocumentFailure) as refused:
        store.stored_passage(Scope(owner_id=OWNER_A, journey_id=JOURNEY_A1), UNKNOWN_PASSAGE)
    assert refused.value.code.value == "INVALID_DOCUMENT"
    assert refused.value.details == {"field": "passages"}
