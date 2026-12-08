"""I5.14 invariants: private notebook notes are versioned, bounded and never evidence.

`NotebookNote` is a frozen v1 contract and `note:<uuid7>` is a valid D-04 identifier, but nothing
saved or listed a note. This suite proves the two operations over a real migrated database, so the
commit path, the scope predicates, the row versions and the notebook reference are the production
ones. Each test proves one rule of the card rather than one function it calls:

* **A create is version 1 and reads back with its text.** The stored text is exactly the text
  submitted, down to internal whitespace and line breaks, because a note is stored as written.
* **An update writes a new version and keeps the previous one.** The superseded row is still
  readable by version, so nothing is overwritten.
* **A stale version is refused and leaves the stored note.** The typed `STALE_VERSION` carries both
  versions and the stored text does not move.
* **A body over the bound is refused and nothing is stored.** The note is refused rather than
  truncated, so no shortened text is stored, and the row count and notebook reference are unchanged.
* **A foreign journey and an unknown note are refused identically.** The two refusals are the same
  exception type, code and details, so the write is not an existence oracle (D-06/T22).
* **A note is added to the notebook once and removed with the journey.** A repeat save does not
  append the identifier twice, and deleting the journey removes the note with the notebook row.
* **An unknown source reference is refused and writes nothing.**
* **A note can never be read as evidence.** The stored record has no method, assistance or
  claim-direction field, `Evidence` refuses its fields and its identifier, no journal event names
  it, and the listing publishes no projection, score or count a fold could read as work.

Everything is synthetic and offline: identifiers, texts and the clock are literals, the database
is a real migrated file copied from the session template, and no test reaches a provider, a model
or a network host.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import Engine, func, select

from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    JOURNEYS,
    NOTEBOOKS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import Evidence
from roleward.engine.contracts.ids import NoteId
from roleward.engine.contracts.notebook import LearningNotebook, NotebookNote
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, NotFoundFailure, RecordType
from roleward.engine.runtime import notebook
from roleward.engine.runtime.errors import ValidationFailure

#: Synthetic principals and records. Every identifier is a literal, so no test mints one.
OWNER: Final[str] = "owner:i5-notes"
FOREIGN_OWNER: Final[str] = "owner:i5-notes-foreign"
JOURNEY: Final[str] = "journey:0190f3a0-3000-7000-8000-0000000005a1"
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-3000-7000-8000-0000000005a2"
PLAN: Final[str] = "plan:0190f3a0-3000-7000-8000-0000000005b1"
SOURCE: Final[str] = "source:0190f3a0-3000-7000-8000-0000000005c1"
FOREIGN_SOURCE: Final[str] = "source:0190f3a0-3000-7000-8000-0000000005c2"
OBJECTIVE: Final[str] = "objective:i5-notes-fixture"
NOTE: Final[NoteId] = "note:0190f3a0-3000-7000-8000-0000000005d1"
FOREIGN_NOTE: Final[NoteId] = "note:0190f3a0-3000-7000-8000-0000000005d2"
UNKNOWN_NOTE: Final[NoteId] = "note:0190f3a0-3000-7000-8000-0000000005ff"

#: The one instant every stored row and commit is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: Note texts. The first keeps a line break and trailing spaces on purpose: a note is stored as
#: written, so a normalising implementation would fail the read-back test.
NOTE_TEXT: Final[str] = "Re-read the container lifetime section.\nThen retry the exercise twice.  "
UPDATED_TEXT: Final[str] = "Re-read the container lifetime section before the next exercise."
SECOND_TEXT: Final[str] = "The breaker example needs a second pass."
OVER_BOUND_TEXT: Final[str] = "x" * (notebook.MAX_NOTE_TEXT_BYTES + 1)

#: A source identifier no scope stores, used to prove an unknown reference writes nothing.
UNKNOWN_SOURCE: Final[str] = "source:0190f3a0-3000-7000-8000-0000000005f9"

#: The stranger's note text, so the foreign note is a real stored note and not a placeholder.
FOREIGN_TEXT: Final[str] = "A note only the other journey holds."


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
    """Seed two owners with one journey each and return the learner's journey scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner-and-journey authorisation every operation and adapter call takes first.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, FOREIGN_OWNER):
            connection.execute(
                sa.insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP)
            )
        for journey_id, owner_id in ((JOURNEY, OWNER), (FOREIGN_JOURNEY, FOREIGN_OWNER)):
            connection.execute(
                sa.insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status="active",
                    title="Synthetic I5 notes journey",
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
        The adapter the note operations read and write through.
    """
    return SqliteNotebookLibrary(engine)


def _save(
    scope: Scope,
    library: SqliteNotebookLibrary,
    *,
    text: str = NOTE_TEXT,
    note_id: NoteId | None = None,
    expected: int | None = None,
    source_id: str | None = None,
    objective_id: str | None = None,
    new_note_id: NoteId = NOTE,
) -> notebook.StoredNote:
    """Save one note through the runtime operation with the fixed clock.

    Args:
        scope: Journey-scoped authorisation.
        library: Notebook storage the note is read back from.
        text: The note text.
        note_id: The note to rewrite, or `None` to create one.
        expected: Version the caller read, or `None` for a create.
        source_id: Optional source reference.
        objective_id: Optional objective reference.
        new_note_id: Identifier a create is given by the injected authority.

    Returns:
        The stored note with the version the commit produced.
    """
    return notebook.save_note(
        scope,
        notebook.NotebookNoteRequest(
            text=text,
            note_id=note_id,
            expected_version=expected,
            source_id=source_id,
            objective_id=objective_id,
        ),
        library=library,
        clock=lambda: FIXED_TIME,
        new_note_id=lambda: new_note_id,
    )


def _stored_note_rows(engine: Engine) -> tuple[str, ...]:
    """Return the identifiers of every stored `note` row, in identifier order.

    Args:
        engine: This test's engine.

    Returns:
        The stored `note` record identifiers, one entry per row and version.
    """
    statement = (
        select(RECORDS.c.record_id)
        .where(RECORDS.c.record_type == RecordType.NOTE.value)
        .order_by(RECORDS.c.record_id, RECORDS.c.version)
    )
    with read_transaction(engine) as connection:
        return tuple(str(row[0]) for row in connection.execute(statement).all())


def _count(engine: Engine, table: sa.Table, *predicates: sa.ColumnElement[bool]) -> int:
    """Count the rows of one family that satisfy the given predicates.

    Args:
        engine: This test's engine.
        table: Table whose rows are counted.
        predicates: Extra predicates every counted row must satisfy.

    Returns:
        The row count as an integer.
    """
    statement = select(func.count()).select_from(table).where(*predicates)
    with read_transaction(engine) as connection:
        return int(connection.execute(statement).scalar_one())


def _note_ids(engine: Engine) -> tuple[str, ...]:
    """Return the notebook's `note_ids` column exactly as it is stored.

    Args:
        engine: This test's engine.

    Returns:
        The stored note references, in stored order, or an empty tuple when no notebook row exists.
    """
    statement = select(NOTEBOOKS.c.note_ids)
    with read_transaction(engine) as connection:
        row = connection.execute(statement).one_or_none()
    if row is None:
        return ()
    stored = cast("list[object]", row[0])
    return tuple(str(value) for value in stored)


def _seed_notebook(engine: Engine, scope: Scope) -> None:
    """Seed one notebook row so a note save has a selection to reference it from.

    Args:
        engine: This test's engine.
        scope: Owner and journey the notebook belongs to.
    """
    SqliteRecordStore(engine)
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(NOTEBOOKS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                plan_id=PLAN,
                plan_version=1,
                selected_snapshot_ids=[],
                excluded_snapshot_ids=[],
                active_packs=[],
                note_ids=[],
                updated_at=FIXED_TIMESTAMP,
                version=1,
            )
        )


def test_a_saved_note_is_version_one_and_reads_back_with_its_text(
    scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a create stores version 1 and returns the text exactly as submitted."""
    saved = _save(scope, library)

    assert saved.version == 1
    assert saved.note.id == NOTE
    # The text keeps its line break and its trailing spaces: a note is stored as written.
    assert saved.note.text == NOTE_TEXT
    reread = library.stored_note(scope, NOTE)
    assert reread.version == 1
    assert reread.note.text == NOTE_TEXT
    # The versioned document the surface publishes carries the same facts.
    listing = notebook.list_notes(scope, library=library)
    assert [entry.id for entry in listing.notes] == [NOTE]
    assert listing.notes[0].text == NOTE_TEXT
    assert listing.notes[0].version == 1


def test_an_update_writes_a_new_version_and_keeps_the_previous_one(
    scope: Scope, library: SqliteNotebookLibrary, engine: Engine
) -> None:
    """Prove an update supersedes the stored version without overwriting it."""
    _save(scope, library)
    updated = _save(scope, library, text=UPDATED_TEXT, note_id=NOTE, expected=1)

    assert updated.version == 2
    assert updated.note.text == UPDATED_TEXT
    assert library.stored_note(scope, NOTE).note.text == UPDATED_TEXT
    # The superseded version is still readable by exact version, so history is preserved.
    record_store = SqliteRecordStore(engine)
    previous = record_store.read(scope, NOTE, 1)
    assert isinstance(previous.payload, NotebookNote)
    assert previous.payload.text == NOTE_TEXT
    assert len(_stored_note_rows(engine)) == 2


def test_a_stale_version_is_refused_and_leaves_the_stored_note(
    scope: Scope, library: SqliteNotebookLibrary
) -> None:
    """Prove a stale expectation refuses the write with both versions and changes nothing."""
    _save(scope, library)
    _save(scope, library, text=UPDATED_TEXT, note_id=NOTE, expected=1)

    with pytest.raises(ConflictFailure) as raised:
        _save(scope, library, text=SECOND_TEXT, note_id=NOTE, expected=1)

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert dict(raised.value.details) == {"expected_version": 1, "actual_version": 2}
    assert library.stored_note(scope, NOTE).note.text == UPDATED_TEXT
    assert library.stored_note(scope, NOTE).version == 2


def test_a_body_over_the_bound_is_refused_and_nothing_is_stored(
    scope: Scope, library: SqliteNotebookLibrary, engine: Engine
) -> None:
    """Prove an oversize note is refused rather than truncated, and no row is written."""
    _seed_notebook(engine, scope)
    before = _stored_note_rows(engine)

    with pytest.raises(ValidationFailure) as raised:
        _save(scope, library, text=OVER_BOUND_TEXT)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(raised.value.details)["limit"] == notebook.MAX_NOTE_TEXT_BYTES
    # Nothing was stored, truncated or referenced: the row family and the notebook are unchanged.
    assert _stored_note_rows(engine) == before
    assert _note_ids(engine) == ()
    # The refusal names a length and the bound, and never the submitted text.
    assert OVER_BOUND_TEXT[:40] not in str(raised.value)


def test_a_foreign_journey_and_an_unknown_note_are_refused_identically(
    scope: Scope,
    library: SqliteNotebookLibrary,
    engine: Engine,
) -> None:
    """Prove another journey's note and an unknown one raise the same failure with no detail."""
    foreign = Scope(owner_id=FOREIGN_OWNER, journey_id=FOREIGN_JOURNEY)
    # The stranger stores a real note under their own journey, so one identifier genuinely exists
    # and the other genuinely does not; a scoped read of either must answer the same way.
    _save(foreign, library, text=FOREIGN_TEXT, new_note_id=FOREIGN_NOTE)
    assert library.stored_note(foreign, FOREIGN_NOTE).note.text == FOREIGN_TEXT
    assert _stored_note_rows(engine) == (FOREIGN_NOTE,)

    def _refusal(note_id: NoteId) -> tuple[type[Exception], str, Mapping[str, object]]:
        """Capture the failure one identifier raises from a scoped read and a scoped write.

        Args:
            note_id: Identifier to read and then rewrite.

        Returns:
            The exception class, its code and its details.
        """
        with pytest.raises(NotFoundFailure) as read:
            library.stored_note(scope, note_id)
        with pytest.raises(NotFoundFailure) as write:
            _save(scope, library, text=SECOND_TEXT, note_id=note_id, expected=1)
        read_failure = read.value
        write_failure = write.value
        assert type(read_failure) is type(write_failure)
        assert read_failure.code is write_failure.code
        assert dict(read_failure.details) == dict(write_failure.details)
        return type(read_failure), str(read_failure.code), dict(read_failure.details)

    assert _refusal(UNKNOWN_NOTE) == _refusal(FOREIGN_NOTE)


def test_a_note_is_added_to_the_notebook_once_and_removed_with_the_journey(
    scope: Scope, library: SqliteNotebookLibrary, engine: Engine
) -> None:
    """Prove the identifier is referenced exactly once and the note leaves with its journey."""
    _seed_notebook(engine, scope)
    _save(scope, library)
    assert _note_ids(engine) == (NOTE,)

    # A second save of the same note updates it and must not append the reference again.
    _save(scope, library, text=UPDATED_TEXT, note_id=NOTE, expected=1)
    assert _note_ids(engine) == (NOTE,)

    # The notebook row moved on when it gained the reference, and did not move for the update.
    versions = select(NOTEBOOKS.c.version)
    with read_transaction(engine) as connection:
        assert int(connection.execute(versions).scalar_one()) == 2

    # Journey deletion removes the note with the notebook: both are journey-scoped rows.
    with write_transaction(engine) as connection:
        connection.execute(sa.delete(JOURNEYS).where(JOURNEYS.c.journey_id == JOURNEY))

    assert _count(engine, RECORDS, RECORDS.c.record_type == RecordType.NOTE.value) == 0
    assert _count(engine, NOTEBOOKS) == 0
    assert notebook.list_notes(scope, library=library).notes == ()


def test_an_unknown_source_reference_is_refused_and_writes_nothing(
    scope: Scope, library: SqliteNotebookLibrary, engine: Engine
) -> None:
    """Prove a note naming a source this journey does not hold is refused before any write."""
    _seed_notebook(engine, scope)
    before = _stored_note_rows(engine)

    with pytest.raises(ValidationFailure) as raised:
        _save(scope, library, source_id=UNKNOWN_SOURCE)

    assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert dict(raised.value.details) == {"field": "source_id"}
    assert _stored_note_rows(engine) == before
    assert _note_ids(engine) == ()
    # The refusal never echoes the identifier the caller supplied.
    assert UNKNOWN_SOURCE not in str(raised.value)


def test_a_note_can_never_be_read_as_evidence(
    scope: Scope, library: SqliteNotebookLibrary, engine: Engine
) -> None:
    """Prove the stored note is structurally incapable of being read as evidence of work."""
    _seed_notebook(engine, scope)
    saved = _save(scope, library)

    # The record carries no method, assistance or claim-direction field, and no projection.
    fields = set(NotebookNote.model_fields) - {"schema_version"}
    assert fields == {"id", "text", "source_id", "objective_id"}
    assert fields.isdisjoint({"method", "assistance_level", "claim_direction", "skill_id"})

    # `Evidence` refuses the note's fields as unknown, so a note cannot be coerced into one.
    with pytest.raises(ValidationError):
        Evidence.model_validate({**saved.note.model_dump(), "unexpected": "value"})
    # A note identifier cannot satisfy an evidence identifier, because the grammars differ.
    with pytest.raises(ValidationError):
        Evidence.model_validate(
            {
                "id": NOTE,
                "skill_id": "skill:api-idempotency",
                "scope": "synthetic scope",
                "method": "written_explanation",
                "claim_direction": "supports",
                "assistance_level": "unassisted",
                "attempt_id": "attempt:0190f3a0-3000-7000-8000-0000000005e1",
                "rubric_version": "rubric:i5-notes-fixture/v1",
                "observed_at": FIXED_TIMESTAMP,
            }
        )

    # No journal event names the note, so no fold reading the journal can see the save as work.
    with read_transaction(engine) as connection:
        events = connection.execute(select(EVENTS.c.payload)).all()
    recorded = " ".join(str(row[0]) for row in events)
    assert NOTE not in recorded

    # The listing publishes text and versions only: no score, count or judgement about learning.
    listing = notebook.list_notes(scope, library=library)
    published = set(listing.model_dump(mode="json"))
    assert published == {"schema_version", "document_version", "notes"}
    entry_fields = set(listing.notes[0].model_dump(mode="json"))
    assert entry_fields == {"schema_version", "id", "text", "source_id", "objective_id", "version"}
    assert entry_fields.isdisjoint({"score", "mastery", "evidence", "assistance"})

    # The notebook stores only the reference, never a copy of the text as a foldable claim.
    notebook_record = library.current_notebook(scope)
    assert notebook_record is not None
    assert notebook_record.notebook.note_ids == (NOTE,)
    assert isinstance(notebook_record.notebook, LearningNotebook)
