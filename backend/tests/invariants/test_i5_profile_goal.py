"""I5.01: the owner-scoped, immutable skill profile is saved as a version and read back exactly.

Each test pins one clause of the delivery card:

* **A first save is version 1.** The first `save_skill_profile` for an owner appends exactly version
  1, and the read returns the same skills, corrections and instant, so nothing is reordered, trimmed
  or defaulted on the way through storage.
* **A correction appends.** A second save at the version the learner read appends version 2 and
  leaves version 1 identical and readable, which is what lets a gap, a path or a plan pin the
  version it was derived from.
* **A replay is not a conflict.** A save that builds a version the store already holds returns the
  stored row and writes no second one, even when its clock instant differs, so a retried save does
  not become an error the learner has to resolve.
* **A stale expectation is refused.** A supplied version that is not the stored one, and a supplied
  version when the owner holds nothing, both raise `STALE_VERSION` with both versions in the
  details, read no clock and write nothing.
* **Absence is not an oracle.** A foreign owner and an owner with no profile raise the identical
  argument-less `NOT_FOUND`, and one exact version cannot be read across owners.
* **The owner comes from the scope.** The payload cannot name an owner, and a journey-scoped scope
  reads the same one profile, because a profile outlives any single journey.
* **A self-report is never evidence.** Every stored level is a `SelfReportedLevel` member, and the
  save writes one table: no evidence record, no projection row, no journal event, no `records` row.
* **The operation is reachable.** Both handlers register through `EngineComposition`'s public
  `i5_handlers` seam and are dispatched through the facade, so registration and scope are proven end
  to end rather than by calling the service directly.
* **A damaged row is a document failure.** A stored payload changed outside the adapter is an
  `INVALID_DOCUMENT` naming the column, never a parse error and never a served profile.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys, the busy timeout and the version check behave exactly as the
demo deployment does. No model is constructed and the suite's network guard blocks any attempt to
reach one; every skill identifier is read from the committed reviewed seed rather than hard-coded,
so a seed revision can only make a positive case fail, never pass for the wrong reason.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import Engine, Table, func, insert, select, update

from roleward.adapters.persistence.skill_profile import SqliteSkillProfileStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    OWNERS,
    PROJECTIONS,
    RECORDS,
    SKILL_PROFILES,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.api.composition import EngineComposition
from roleward.api.settings import Settings
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import (
    ProfileSkill,
    SelfReportedLevel,
    SkillProfileVersion,
)
from roleward.engine.ports.store import (
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    SkillProfileStore,
)
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.facade import OperationOptions
from roleward.engine.runtime.operation_registry import (
    DESCRIBE_CONTRACTS,
    GET_SKILL_PROFILE,
    SAVE_SKILL_PROFILE,
    GetSkillProfilePayload,
    SaveSkillProfilePayload,
    reviewed_skill_ids,
)
from roleward.engine.runtime.skill_profile import SkillProfileService

#: The owner every seeded row belongs to; the account anchor a profile hangs off.
OWNER: Final[str] = "owner-i5-profile-lane-a"

#: A second owner, used only to prove a profile cannot be read across accounts.
OTHER_OWNER: Final[str] = "owner-i5-profile-lane-a-other"

#: An owner identifier that was never inserted, so a read for it holds no profile by construction.
UNSEEDED_OWNER: Final[str] = "owner-i5-profile-lane-a-unseeded"

#: A synthetic journey of `OWNER`, so a journey-scoped read can be exercised.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000701"

#: First commit instant every save in this module uses; later ones step forward from it.
FIRST_INSTANT: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)

#: Text an owner anchor row records; the value is irrelevant to the profile.
OWNER_CREATED_AT: Final[str] = FIRST_INSTANT.isoformat()

#: Bounded learner-written correction text, used as the profile's one correction.
CORRECTION: Final[str] = "Corrected the level for retry semantics after the project review."

#: Field names no I5 payload may carry: each would name a scope or mint an identity.
FORBIDDEN_PAYLOAD_FIELDS: Final[tuple[str, ...]] = (
    "owner_id",
    "journey_id",
    "scope",
    "id",
    "record_id",
)

#: Substrings a stored profile must never carry, because each would make a self-report evidence.
EVIDENCE_TERMS: Final[tuple[str, ...]] = (
    "evidence",
    "mastery",
    "proficiency",
    "score",
    "percentage",
    "probability",
)


def _catalogued_skills(limit: int = 2) -> tuple[str, ...]:
    """Return canonically ordered skill identifiers the reviewed catalogue holds.

    Args:
        limit: How many identifiers to return; the committed seed holds far more than these tests
            need.

    Returns:
        The first `limit` `skill:` identifiers in ascending order, so a payload built from them
        satisfies the contract's canonical-order rule without a test sorting anything itself.
    """
    skills = sorted(
        identifier for identifier in reviewed_skill_ids() if identifier.startswith("skill:")
    )
    assert len(skills) >= limit, "the committed seed carries too few skill entries for these tests"
    return tuple(skills[:limit])


def _skills(*, levels: tuple[SelfReportedLevel, ...] | None = None) -> tuple[ProfileSkill, ...]:
    """Build one canonically ordered tuple of profile skills over catalogued identifiers.

    Args:
        levels: One level per skill, in canonical order. When omitted, the first skill is
            `project_use` with a note and the second is `basics`.

    Returns:
        The skills in the ascending `skill_id` order `SkillProfileVersion` requires.
    """
    if levels is not None:
        identifiers = _catalogued_skills(len(levels))
        return tuple(
            ProfileSkill(skill_id=skill_id, level=level)
            for skill_id, level in zip(identifiers, levels, strict=True)
        )
    first, second = _catalogued_skills()
    return (
        ProfileSkill(
            skill_id=first,
            level=SelfReportedLevel.PROJECT_USE,
            note="Built one endpoint with it and reviewed the result.",
        ),
        ProfileSkill(skill_id=second, level=SelfReportedLevel.BASICS),
    )


def _payload(**overrides: object) -> SaveSkillProfilePayload:
    """Build one valid `save_skill_profile` payload for the owner's first save.

    Args:
        **overrides: Field values a test replaces on the two-skill example.

    Returns:
        The validated payload model the handler narrows to.
    """
    fields: dict[str, object] = {
        "skills": _skills(),
        "corrections": (CORRECTION,),
        "expected_version": None,
    }
    fields.update(overrides)
    return SaveSkillProfilePayload.model_validate(fields)


class _Clock:
    """Injected instant source that hands out one scripted instant per call.

    A save reads the clock exactly once, so a scripted sequence proves both which instant was
    stamped and how often the clock was consulted: an exhausted sequence raises instead of silently
    returning a default, which is how a refused save is proven to read no instant at all.
    """

    def __init__(self, *instants: datetime) -> None:
        """Bind the instants this clock will hand out, in order.

        Args:
            *instants: Timezone-aware instants a save may stamp.
        """
        self._remaining: list[datetime] = list(instants)
        self.calls: int = 0

    def __call__(self) -> datetime:
        """Return the next scripted instant.

        Returns:
            The next instant, in the order the constructor received it.

        Raises:
            AssertionError: If the clock is read more often than the test scripted. A save that
                consults the clock twice, or a refused save that consults it once, fails here rather
                than passing on a reused instant.
        """
        self.calls += 1
        assert self._remaining, "the operation read the clock more often than the test scripted"
        return self._remaining.pop(0)


class _PinnedCurrentStore:
    """Store decorator that answers `current` from a snapshot taken before a concurrent write.

    A replay is only reachable when two saves read the same current version, which single-threaded
    code cannot produce on its own. This double pins `current` to one document and delegates every
    other call to the real adapter, so the replay runs the production `append` path rather than a
    hand-written fake of it.

    Attributes:
        store: The real owner-scoped store every delegated call reaches.
        pinned: The document `current` returns whatever is stored now.
    """

    def __init__(self, store: SkillProfileStore, pinned: SkillProfileVersion) -> None:
        """Pin one current document over a real store.

        Args:
            store: The SQLite adapter the write and the exact-version read reach.
            pinned: The document `current` answers with, as an earlier save would have seen it.
        """
        self.store = store
        self.pinned = pinned

    def current(self, scope: Scope) -> SkillProfileVersion:
        """Answer with the pinned snapshot instead of the stored current version.

        Args:
            scope: Unused; the snapshot was taken inside the same owner's scope.

        Returns:
            The pinned document.
        """
        del scope
        return self.pinned

    def version(self, scope: Scope, version: int) -> SkillProfileVersion:
        """Delegate one exact-version read to the real store.

        Args:
            scope: Owner authorisation.
            version: Exact version to read.

        Returns:
            The stored version.
        """
        return self.store.version(scope, version)

    def append(self, scope: Scope, profile: SkillProfileVersion) -> SkillProfileVersion:
        """Delegate one append to the real store, so the replay path exercised is the real one.

        Args:
            scope: Owner authorisation.
            profile: Version to append.

        Returns:
            The version the store reports.
        """
        return self.store.append(scope, profile)


class _RunIds:
    """Deterministic run-identifier source standing in for the application's UUIDv7 factory."""

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self.issued: int = 0

    def __call__(self) -> RunId:
        """Return the next syntactically valid `run:<uuid7>` identifier.

        Returns:
            A run identifier with a monotonically increasing trailing counter.
        """
        self.issued += 1
        return f"run:0190f3a0-0000-7000-8000-{self.issued:012x}"


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database with both owners seeded.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine, with the two owner anchors this module's scopes name. It is disposed afterwards
        so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        with write_transaction(created) as connection:
            connection.execute(
                insert(OWNERS),
                [
                    {"owner_id": OWNER, "created_at": OWNER_CREATED_AT},
                    {"owner_id": OTHER_OWNER, "created_at": OWNER_CREATED_AT},
                ],
            )
        yield created
    finally:
        created.dispose()


def _store(engine: Engine) -> SqliteSkillProfileStore:
    """Build the adapter this module's operations run over.

    Args:
        engine: This test's engine.

    Returns:
        A store that caches no row, so two instances over one engine see the same database.
    """
    return SqliteSkillProfileStore(engine)


def _scope(owner_id: str = OWNER, journey_id: str | None = None) -> Scope:
    """Build one authorisation scope for a synthetic principal.

    Args:
        owner_id: Owner the caller is authorised for.
        journey_id: Journey the caller is authorised for, or `None` for an owner scope.

    Returns:
        The scope every operation takes as its own argument.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _service(store: SkillProfileStore, *instants: datetime) -> SkillProfileService:
    """Build one frozen service over a store and a scripted clock.

    Args:
        store: Owner-scoped profile store the operations read and append through.
        *instants: Instants the clock hands out, one per save that reaches the write.

    Returns:
        The service whose handlers the composition binds.
    """
    return SkillProfileService(store=store, clock=_Clock(*instants))


def _profile_keys(engine: Engine) -> tuple[tuple[str, int], ...]:
    """Return every stored `(owner_id, version)` profile key of this database.

    Args:
        engine: This test's engine.

    Returns:
        The keys in primary-key order, so a test compares stored rows rather than call order.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(SKILL_PROFILES.c.owner_id, SKILL_PROFILES.c.version).order_by(
                SKILL_PROFILES.c.owner_id, SKILL_PROFILES.c.version
            )
        ).all()
    return tuple((row.owner_id, row.version) for row in rows)


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table of this database.

    Args:
        engine: This test's engine.
        table: The table to count; naming it keeps the count from widening to another family.

    Returns:
        The number of stored rows in that table.
    """
    statement = select(func.count()).select_from(table)
    with read_transaction(engine) as connection:
        return connection.execute(statement).scalar_one()


def _record_types(engine: Engine) -> tuple[str, ...]:
    """Return the record type of every stored `records` row.

    Args:
        engine: This test's engine.

    Returns:
        The stored record-type strings, so a test can prove a save minted no evidence record.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(select(RECORDS.c.record_type)).scalars().all()
    return tuple(cast(tuple[str, ...], tuple(rows)))


def _settings() -> Settings:
    """Build fixture-mode settings from explicit values, never from a developer's `.env`.

    Returns:
        Validated settings with no provider credential and an unreachable storage directory.
    """
    # pydantic-settings accepts `_env_file` at runtime; its pinned stub does not declare it.
    return Settings(_env_file=None, llm_api_key=SecretStr(""))  # pyright: ignore[reportCallIssue]


def _failure_shape(error: RolewardError) -> tuple[object, ...]:
    """Reduce one typed failure to everything a client could observe about it.

    Args:
        error: Failure raised by a read or a save.

    Returns:
        Its class, code, message, details, retryability and rendered text, so two failures compare
        equal only when nothing about them could tell two cases apart (D-06/T22).
    """
    return (
        type(error),
        error.code,
        error.message,
        dict(error.details),
        error.retryable,
        str(error),
    )


# --- Saving a version ---------------------------------------------------------------------------


def test_a_first_profile_is_saved_as_version_one_and_read_back_exactly(engine: Engine) -> None:
    """The first save appends version 1, and the read returns exactly what was stored."""
    clock = _Clock(FIRST_INSTANT)
    service = SkillProfileService(store=_store(engine), clock=clock)
    payload = _payload()

    saved = service.save(_scope(), payload)
    read_back = service.read(_scope())

    assert clock.calls == 1
    assert saved.version == 1
    assert saved.updated_at == FIRST_INSTANT
    assert saved.skills == payload.skills
    assert saved.corrections == payload.corrections
    assert read_back == saved
    assert _profile_keys(engine) == ((OWNER, 1),)


def test_a_second_save_appends_version_two_and_keeps_version_one_readable(engine: Engine) -> None:
    """A correction appends version 2; version 1 is untouched and still readable."""
    second_instant = FIRST_INSTANT + timedelta(hours=1)
    service = _service(_store(engine), FIRST_INSTANT, second_instant)
    first = service.save(_scope(), _payload())
    corrected = _skills(levels=(SelfReportedLevel.REGULAR_USE, SelfReportedLevel.NEVER))

    second = service.save(
        _scope(), _payload(skills=corrected, corrections=(), expected_version=first.version)
    )

    assert second.version == 2
    assert second.updated_at == second_instant
    assert second.skills == corrected
    assert second.corrections == ()
    assert service.read_version(_scope(), 1) == first
    assert service.read(_scope()) == second
    assert _profile_keys(engine) == ((OWNER, 1), (OWNER, 2))


def test_a_replayed_save_returns_the_stored_version_without_a_second_row(engine: Engine) -> None:
    """A save that builds an already-stored version returns that row and writes nothing."""
    store = _store(engine)
    first = _service(store, FIRST_INSTANT).save(_scope(), _payload())
    corrected = _skills(levels=(SelfReportedLevel.BASICS, SelfReportedLevel.BASICS))
    # Both saves see version 1 as current, as two requests that read before either committed do.
    racing: SkillProfileStore = _PinnedCurrentStore(store, first)

    written = _service(racing, FIRST_INSTANT + timedelta(minutes=1)).save(
        _scope(), _payload(skills=corrected, corrections=(), expected_version=1)
    )
    replayed = _service(racing, FIRST_INSTANT + timedelta(minutes=5)).save(
        _scope(), _payload(skills=corrected, corrections=(), expected_version=1)
    )

    assert written.version == 2
    assert written.skills == corrected
    assert replayed == written
    assert replayed.updated_at == written.updated_at
    assert _profile_keys(engine) == ((OWNER, 1), (OWNER, 2))


def test_a_stale_expected_version_is_refused_and_writes_nothing(engine: Engine) -> None:
    """An expectation older than the stored version is `STALE_VERSION` and writes nothing."""
    service = _service(_store(engine), FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
    service.save(_scope(), _payload())
    current = service.save(_scope(), _payload(expected_version=1))
    # The clock is empty on purpose: a refused save must not read an instant it never stamps.
    refused_clock = _Clock()
    with pytest.raises(ConflictFailure) as raised:
        SkillProfileService(store=_store(engine), clock=refused_clock).save(
            _scope(), _payload(expected_version=1)
        )

    assert refused_clock.calls == 0
    assert raised.value.code is ErrorCode.STALE_VERSION
    assert dict(raised.value.details) == {"expected_version": 1, "actual_version": 2}
    assert _profile_keys(engine) == ((OWNER, 1), (OWNER, 2))
    assert service.read(_scope()) == current


def test_a_supplied_expected_version_against_no_stored_profile_is_refused(engine: Engine) -> None:
    """A supplied version when the owner holds nothing is `STALE_VERSION`, not a first save."""
    refused = _service(_store(engine))

    with pytest.raises(ConflictFailure) as raised:
        refused.save(_scope(), _payload(expected_version=3))

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert dict(raised.value.details) == {"expected_version": 3, "actual_version": 0}
    assert _profile_keys(engine) == ()


# --- Reading inside the scope -------------------------------------------------------------------


def test_a_foreign_owner_and_an_absent_profile_raise_the_identical_not_found(
    engine: Engine,
) -> None:
    """An owner with no profile and a foreign owner's read are indistinguishable failures."""
    service = _service(_store(engine), FIRST_INSTANT)
    service.save(_scope(), _payload())

    with pytest.raises(NotFoundFailure) as absent:
        service.read(_scope(UNSEEDED_OWNER))
    with pytest.raises(NotFoundFailure) as invisible:
        service.read(_scope(OTHER_OWNER))

    assert _failure_shape(absent.value) == _failure_shape(invisible.value)
    assert absent.value.code is ErrorCode.NOT_FOUND
    assert dict(absent.value.details) == {}


def test_a_read_of_one_exact_version_cannot_cross_owners(engine: Engine) -> None:
    """Version 1 of one owner is `NOT_FOUND` for another, identical to a version never written."""
    store = _store(engine)
    service = _service(store, FIRST_INSTANT)
    service.save(_scope(), _payload())
    other = _service(store, FIRST_INSTANT)

    with pytest.raises(NotFoundFailure) as foreign:
        other.read_version(_scope(OTHER_OWNER), 1)
    with pytest.raises(NotFoundFailure) as never_written:
        service.read_version(_scope(), 2)

    assert _failure_shape(foreign.value) == _failure_shape(never_written.value)
    # Versions are per owner: the other owner's first save is version 1 of its own profile.
    theirs = other.save(_scope(OTHER_OWNER), _payload())
    assert theirs.version == 1
    assert other.read_version(_scope(OTHER_OWNER), 1) == theirs
    assert _profile_keys(engine) == ((OWNER, 1), (OTHER_OWNER, 1))


def test_the_owner_comes_from_the_scope_and_the_payload_cannot_name_one(engine: Engine) -> None:
    """The payload has no owner field, and a journey-scoped scope reads the same one profile."""
    service = _service(_store(engine), FIRST_INSTANT)
    saved = service.save(_scope(journey_id=JOURNEY), _payload())

    assert service.read(_scope()) == saved
    assert service.read(_scope(journey_id=JOURNEY)) == saved
    submitted = _payload().model_dump(mode="json")
    for field in FORBIDDEN_PAYLOAD_FIELDS:
        with pytest.raises(ValidationError):
            SaveSkillProfilePayload.model_validate({**submitted, field: OWNER})
    with pytest.raises(ValidationError):
        GetSkillProfilePayload.model_validate({"owner_id": OWNER, "journey_id": JOURNEY})
    assert _profile_keys(engine) == ((OWNER, 1),)


# --- A self-report is never evidence ------------------------------------------------------------


def test_every_level_is_self_reported_and_no_evidence_is_written(engine: Engine) -> None:
    """All four levels store as the closed vocabulary, and no evidence-shaped fact appears."""
    service = _service(_store(engine), FIRST_INSTANT)
    levels = (
        SelfReportedLevel.NEVER,
        SelfReportedLevel.BASICS,
        SelfReportedLevel.PROJECT_USE,
        SelfReportedLevel.REGULAR_USE,
    )

    saved = service.save(_scope(), _payload(skills=_skills(levels=levels)))

    assert tuple(skill.level for skill in saved.skills) == levels
    serialised = repr(saved.model_dump(mode="json")).lower()
    for term in EVIDENCE_TERMS:
        assert term not in serialised
    assert "evidence" not in _record_types(engine)


def test_the_saved_profile_writes_no_projection_event_or_evidence_row(engine: Engine) -> None:
    """The save writes exactly one table: no projection, no journal event, no record row."""
    service = _service(_store(engine), FIRST_INSTANT, FIRST_INSTANT + timedelta(hours=1))
    before = tuple(
        _row_count(engine, table) for table in (RECORDS, PROJECTIONS, EVENTS, SKILL_PROFILES)
    )

    service.save(_scope(), _payload())
    service.save(_scope(), _payload(expected_version=1))

    after = tuple(
        _row_count(engine, table) for table in (RECORDS, PROJECTIONS, EVENTS, SKILL_PROFILES)
    )
    assert before == (0, 0, 0, 0)
    assert after == (0, 0, 0, 2)


# --- The composition seam -----------------------------------------------------------------------


def test_the_operation_is_reachable_through_the_composition_seam(engine: Engine) -> None:
    """Both handlers register through `i5_handlers` and answer through one facade dispatch."""
    service = _service(_store(engine), FIRST_INSTANT)
    composition = EngineComposition(
        settings=_settings(), new_run_id=_RunIds(), i5_handlers=service.handlers()
    )

    saved = composition.facade.execute(
        SAVE_SKILL_PROFILE, _scope(), _payload().model_dump(mode="json"), OperationOptions()
    )
    read_back = composition.facade.execute(
        GET_SKILL_PROFILE, _scope(journey_id=JOURNEY), {}, OperationOptions()
    )

    assert saved.operation == SAVE_SKILL_PROFILE
    assert read_back.operation == GET_SKILL_PROFILE
    assert saved.result is not None
    assert read_back.result == saved.result
    assert saved.result["version"] == 1
    assert SkillProfileVersion.model_validate(saved.result) == service.read(_scope())
    # The registered surface is exactly the probe plus the two names this service implements.
    assert set(composition.operation_names()) == {
        DESCRIBE_CONTRACTS,
        SAVE_SKILL_PROFILE,
        GET_SKILL_PROFILE,
    }
    with pytest.raises(ConflictFailure) as raised:
        composition.facade.execute(
            SAVE_SKILL_PROFILE, _scope(), {"skills": [], "expected_version": 4}, OperationOptions()
        )
    assert raised.value.code is ErrorCode.STALE_VERSION
    assert _profile_keys(engine) == ((OWNER, 1),)


# --- A damaged row ------------------------------------------------------------------------------


def test_a_tampered_stored_payload_is_an_invalid_document_not_a_parse_error(engine: Engine) -> None:
    """A payload changed outside the adapter is `INVALID_DOCUMENT` naming the column."""
    service = _service(_store(engine), FIRST_INSTANT)
    service.save(_scope(), _payload())
    with write_transaction(engine) as connection:
        connection.execute(update(SKILL_PROFILES).values(payload=["not", "a", "profile"]))

    with pytest.raises(InvalidDocumentFailure) as raised:
        service.read(_scope())

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(raised.value.details) == {"field": "payload"}
    # The row still exists, so the failure is about its content rather than about absence.
    assert _profile_keys(engine) == ((OWNER, 1),)
