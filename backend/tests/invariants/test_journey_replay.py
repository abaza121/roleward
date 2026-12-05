"""Replay-safety invariants of the journey service: one journey, one receipt, one action.

Two documents meet here. Plan section 6.4 makes one idempotency key a replay guard: an existing key
with the same request returns the stored `CommitReceipt` and writes nothing, and the same key with a
different request is `IDEMPOTENCY_CONFLICT`. H2 (plan section 12) puts a required `Idempotency-Key`
on every journey create and replace. Each test below proves one property of that pair for the
service rather than for the commit path alone (findings F-15 and F-16):

* a sequential create retry returns the same journey, writes nothing and reports `replayed`;
* two concurrent creates with one key and one form both answer with the winner's journey and
  receipt, even though each minted its own identifier before either committed;
* two concurrent creates with one key and *different* forms stay one create and one
  `IDEMPOTENCY_CONFLICT`, so catching the concurrent failure cannot swallow a real conflict;
* a key string another owner uses is that owner's own key, not a replay of the first owner's;
* a sequential update retry returns the same version and reports `replayed`;
* two concurrent updates with one key and one form write one new version and both report it.

**How the race is made deterministic.** A plain "start both threads together" barrier proves
nothing about the concurrent path: one attempt can read the stored receipt and finish before the
other starts its commit, which is the sequential replay the service already handled. Each race here
therefore rendezvouses *inside* the service, at the point the two attempts are provably both past
the receipt read: the create race waits in the injected identifier source (called only when the key
holds no receipt) and the update race waits in the injected clock (called after the version read).
The loser then always meets the commit that finds the winner's key, which is the branch under
test.

Every round uses a real file database copied from the session template (`tests/conftest.py`) and two
engines on it, so WAL, the busy timeout and file locking behave as in the demo deployment. Each race
runs several rounds over private database copies, and the module is repeated from the shell, because
a race that passes once proves nothing about flakiness.
"""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.persistence.sqlite.commit import IdempotencyConflictFailure
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import write_transaction
from roleward.api.journeys import (
    CreateJourneyRequest,
    JourneyDetail,
    JourneyService,
    UpdateJourneyRequest,
    mint_journey_id,
)
from roleward.engine.contracts.ids import JourneyId
from roleward.engine.contracts.journey import JourneyMode
from roleward.engine.contracts.scope import Scope

#: Two demo principals. The second exists only to prove that a key string is per owner.
OWNER: Final[str] = "owner-replay-a"
OTHER_OWNER: Final[str] = "owner-replay-b"

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
CREATE_KEY: Final[str] = "replay-create-key-0001"
UPDATE_KEY: Final[str] = "replay-update-key-0001"

#: Fixed instants and dates, so a rerun cannot change a request hash or a comparison.
COMMIT_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
STARTS_ON: Final[date] = date(2026, 1, 5)

#: The US-04 form every create submits: a four-week interview sprint at ten hours a week.
FORM: Final[Mapping[str, object]] = {
    "mode": JourneyMode.INTERVIEW_SPRINT.value,
    "starts_on": STARTS_ON.isoformat(),
    "duration_weeks": 4,
    "hours_per_week": 10,
    "title": "Replay-safe sprint",
}

#: Rounds one race test runs over private database copies.
RACE_ROUNDS: Final[int] = 5

#: How long one racing attempt may take before the test fails instead of hanging forever.
THREAD_TIMEOUT_SECONDS: Final[float] = 60.0

#: One racing attempt's outcome: the view the service returned, or the failure it raised.
type Attempt = JourneyDetail | BaseException


def _seeded_database(template: Path, destination: Path) -> Path:
    """Copy the migrated template and add the two demo owners every race writes as.

    Args:
        template: Session database already upgraded to head.
        destination: Path the private copy takes; its parent directory must exist.

    Returns:
        The copied database path, with the `owners` rows the journey foreign keys point at.
    """
    shutil.copyfile(template, destination)
    engine = create_sqlite_engine(destination)
    try:
        with write_transaction(engine) as connection:
            connection.execute(
                insert(OWNERS).values(
                    [
                        {"owner_id": OWNER, "created_at": COMMIT_TIME.isoformat()},
                        {"owner_id": OTHER_OWNER, "created_at": COMMIT_TIME.isoformat()},
                    ]
                )
            )
    finally:
        engine.dispose()
    return destination


@pytest.fixture()
def database(migrated_database_template: Path, tmp_path: Path) -> Iterator[Callable[[int], Path]]:
    """Provide one seeded database copy per race round.

    Args:
        migrated_database_template: Session template built by `alembic upgrade head`.
        tmp_path: pytest's per-test temporary directory.

    Yields:
        A callable that copies the template to `round-<n>.sqlite3` and seeds the owners. Each round
        gets a private file so one round's journey cannot be refused by the previous round's.
    """

    def copy(round_number: int) -> Path:
        """Return a freshly seeded database for one round.

        Args:
            round_number: Zero-based round index, used only in the file name.

        Returns:
            Path to the new database file.
        """
        return _seeded_database(
            migrated_database_template, tmp_path / f"round-{round_number}.sqlite3"
        )

    yield copy


def _owner_scope(owner_id: str = OWNER) -> Scope:
    """Build one owner-scoped authorisation scope.

    Args:
        owner_id: Principal the scope names.

    Returns:
        `Scope(owner_id=<owner>, journey_id=None)`, the scope a journey create is authorised for.
    """
    return Scope(owner_id=owner_id, journey_id=None)


def _create_form(**overrides: object) -> CreateJourneyRequest:
    """Build the US-04 create form, optionally with one field replaced.

    Args:
        **overrides: Field values that replace the module's interview sprint.

    Returns:
        The validated request the service takes.
    """
    return CreateJourneyRequest.model_validate({**FORM, **overrides})


def _update_form(version: int, **overrides: object) -> UpdateJourneyRequest:
    """Build a full replacement form including the version the caller last read.

    Args:
        version: `expected_version` to assert.
        **overrides: Field values that replace the module's interview sprint.

    Returns:
        The validated request the service takes.
    """
    return UpdateJourneyRequest.model_validate(
        {**FORM, "title": "Replay-safe sprint, edited", "expected_version": version, **overrides}
    )


def _service(
    engine: Engine,
    *,
    clock: Callable[[], datetime] | None = None,
    new_journey_id: Callable[[], JourneyId] | None = None,
) -> JourneyService:
    """Build one journey service over an engine, with the sources a race needs injected.

    Args:
        engine: Engine on this round's database file.
        clock: Instant source to use, or `None` for the real clock.
        new_journey_id: Identifier source to use, or `None` for `mint_journey_id`.

    Returns:
        A service bound to that engine.
    """
    if clock is None and new_journey_id is None:
        return JourneyService(engine)
    if clock is None:
        assert new_journey_id is not None
        return JourneyService(engine, new_journey_id=new_journey_id)
    if new_journey_id is None:
        return JourneyService(engine, clock=clock)
    return JourneyService(engine, clock=clock, new_journey_id=new_journey_id)


def _race(attempts: tuple[Callable[[], JourneyDetail], ...]) -> list[Attempt]:
    """Run each attempt on its own thread and collect the outcomes.

    Args:
        attempts: One callable per racing client, each bound to its own service and engine.

    Returns:
        The view each attempt returned, or the failure it raised, in completion order.

    Notes:
        The rendezvous is inside the service (the injected identifier source or clock), so this
        helper only starts the threads and waits. A thread that outlives
        :data:`THREAD_TIMEOUT_SECONDS` fails the test rather than hanging it.
    """
    outcomes: list[Attempt] = []
    lock = threading.Lock()

    def run(attempt: Callable[[], JourneyDetail]) -> None:
        """Run one attempt and record its outcome.

        Args:
            attempt: Callable performing one client's service call.
        """
        try:
            outcome: Attempt = attempt()
        except BaseException as error:  # noqa: BLE001 - the failure *is* the outcome under test
            outcome = error
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=run, args=(attempt,)) for attempt in attempts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(THREAD_TIMEOUT_SECONDS)
    assert not any(thread.is_alive() for thread in threads), "a racing attempt did not finish"
    return outcomes


def _views(outcomes: list[Attempt]) -> tuple[JourneyDetail, JourneyDetail]:
    """Split two race outcomes into views and require that neither raised.

    Args:
        outcomes: Two attempts from `_race`.

    Returns:
        The two views, in the order the attempts finished.

    Raises:
        AssertionError: If either attempt raised instead of returning a journey.
    """
    assert len(outcomes) == 2, outcomes
    failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    assert not failures, failures
    first, second = outcomes
    assert isinstance(first, JourneyDetail) and isinstance(second, JourneyDetail)
    return first, second


def _counts(engine: Engine) -> dict[str, int]:
    """Count every table a journey write touches.

    Args:
        engine: Engine on this round's database file.

    Returns:
        Table name to row count, read from the tables rather than the API so a replay provably
        wrote nothing.
    """
    with engine.connect() as connection:
        return {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in (RECORDS, JOURNEYS, EVENTS, OPERATION_RUNS, IDEMPOTENCY_KEYS)
        }


def _mint_after_rendezvous(barrier: threading.Barrier) -> Callable[[], JourneyId]:
    """Return a journey-identifier source that waits for the other attempt before minting.

    Args:
        barrier: Rendezvous the two racing attempts share.

    Returns:
        A source that waits on the barrier, then mints a real identifier.

    Notes:
        The service calls this only when the key holds no stored receipt, so reaching the barrier
        means the attempt has already read "no receipt" and is about to commit. Both attempts are
        therefore inside the concurrent branch, and the loser always meets the winner's key.
    """

    def mint() -> JourneyId:
        """Wait for the other attempt, then mint one journey identifier.

        Returns:
            A fresh `journey:<uuid7>` identifier.
        """
        barrier.wait(timeout=THREAD_TIMEOUT_SECONDS)
        return mint_journey_id()

    return mint


def _clock_after_rendezvous(barrier: threading.Barrier) -> Callable[[], datetime]:
    """Return a clock that waits for the other attempt before returning the instant.

    Args:
        barrier: Rendezvous the two racing attempts share.

    Returns:
        A clock that waits on the barrier, then returns a fresh aware instant.

    Notes:
        The update path reads the journey, then asks its clock for the change time, then commits.
        Reaching the barrier therefore means both attempts read the same stored version before
        either wrote, which is what makes the round a version race rather than two sequential
        replaces.
    """

    def clock() -> datetime:
        """Wait for the other attempt, then return the current instant.

        Returns:
            A timezone-aware UTC instant.
        """
        barrier.wait(timeout=THREAD_TIMEOUT_SECONDS)
        return datetime.now(UTC)

    return clock


def test_a_sequential_create_retry_returns_the_same_journey_and_reports_a_replay(
    database: Callable[[int], Path],
) -> None:
    """The same key and form replay the first view, write nothing and are marked a replay."""
    engine = create_sqlite_engine(database(0))
    try:
        service = JourneyService(engine)
        first = service.create(_owner_scope(), _create_form(), CREATE_KEY)
        after_first = _counts(engine)

        replay = service.create(_owner_scope(), _create_form(), CREATE_KEY)
        after_replay = _counts(engine)

        assert first.replayed is False
        assert replay.replayed is True
        assert replace(replay, replayed=False) == first
        assert after_replay == after_first
        assert after_replay == {
            "records": 1,
            "journeys": 1,
            "events": 0,
            "operation_runs": 1,
            "idempotency_keys": 1,
        }
    finally:
        engine.dispose()


def test_two_concurrent_creates_with_one_key_return_the_winner_journey(
    database: Callable[[int], Path],
) -> None:
    """Both racing creates answer with one journey, and only one of them wrote it (F-15)."""
    for round_number in range(RACE_ROUNDS):
        database_path = database(round_number)
        barrier = threading.Barrier(2)
        engines = (create_sqlite_engine(database_path), create_sqlite_engine(database_path))
        try:
            services = tuple(
                _service(engine, new_journey_id=_mint_after_rendezvous(barrier))
                for engine in engines
            )
            outcomes = _race(
                tuple(
                    _attempt(service, _owner_scope(), _create_form(), CREATE_KEY)
                    for service in services
                )
            )
            first, second = _views(outcomes)

            # One attempt wrote the journey and the other replayed its receipt, so the two views
            # differ only by the flag and name the same identifier and version.
            assert sorted((first.replayed, second.replayed)) == [False, True]
            assert replace(first, replayed=False) == replace(second, replayed=False)
            counts = _counts(engines[0])
            assert counts == {
                "records": 1,
                "journeys": 1,
                "events": 0,
                "operation_runs": 1,
                "idempotency_keys": 1,
            }, round_number
        finally:
            for engine in engines:
                engine.dispose()


def test_two_concurrent_creates_with_one_key_and_different_forms_stay_a_conflict(
    database: Callable[[int], Path],
) -> None:
    """One key over one identifier is not a licence to accept a different form (F-15 boundary)."""
    for round_number in range(RACE_ROUNDS):
        database_path = database(round_number)
        barrier = threading.Barrier(2)
        engines = (create_sqlite_engine(database_path), create_sqlite_engine(database_path))
        try:
            services = tuple(
                _service(engine, new_journey_id=_mint_after_rendezvous(barrier))
                for engine in engines
            )
            outcomes = _race(
                (
                    _attempt(services[0], _owner_scope(), _create_form(), CREATE_KEY),
                    _attempt(
                        services[1],
                        _owner_scope(),
                        _create_form(title="A different sprint"),
                        CREATE_KEY,
                    ),
                )
            )

            failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
            assert len(failures) == 1, outcomes
            assert isinstance(failures[0], IdempotencyConflictFailure)
            assert failures[0].details == {"operation": "create_journey"}
            assert _counts(engines[0])["journeys"] == 1, round_number
        finally:
            for engine in engines:
                engine.dispose()


def test_another_owner_reusing_the_key_gets_its_own_journey(
    database: Callable[[int], Path],
) -> None:
    """A key string is scoped to one owner, so a second account creates a second journey."""
    engine = create_sqlite_engine(database(0))
    try:
        service = JourneyService(engine)
        first = service.create(_owner_scope(), _create_form(), CREATE_KEY)
        other = service.create(_owner_scope(OTHER_OWNER), _create_form(), CREATE_KEY)

        assert first.replayed is False
        assert other.replayed is False
        assert first.journey_id != other.journey_id
        assert _counts(engine) == {
            "records": 2,
            "journeys": 2,
            "events": 0,
            "operation_runs": 2,
            "idempotency_keys": 2,
        }
    finally:
        engine.dispose()


def test_a_sequential_update_retry_returns_the_same_version_and_reports_a_replay(
    database: Callable[[int], Path],
) -> None:
    """The same key and form replay the replacement, write no version and are marked a replay."""
    engine = create_sqlite_engine(database(0))
    try:
        service = JourneyService(engine)
        created = service.create(_owner_scope(), _create_form(), CREATE_KEY)
        first = service.update(_owner_scope(), created.journey_id, _update_form(1), UPDATE_KEY)
        after_first = _counts(engine)

        replay = service.update(_owner_scope(), created.journey_id, _update_form(1), UPDATE_KEY)
        after_replay = _counts(engine)

        assert first.replayed is False
        assert first.version == 2
        assert replay.replayed is True
        assert replace(replay, replayed=False) == first
        assert after_replay == after_first
        assert after_replay["records"] == 2
        assert after_replay["operation_runs"] == 2
    finally:
        engine.dispose()


def test_two_concurrent_updates_with_one_key_write_one_version(
    database: Callable[[int], Path],
) -> None:
    """Both racing replaces report version 2, and only one of them committed it."""
    for round_number in range(RACE_ROUNDS):
        database_path = database(round_number)
        barrier = threading.Barrier(2)
        engines = (create_sqlite_engine(database_path), create_sqlite_engine(database_path))
        try:
            created = JourneyService(engines[0]).create(_owner_scope(), _create_form(), CREATE_KEY)
            services = tuple(
                _service(engine, clock=_clock_after_rendezvous(barrier)) for engine in engines
            )
            outcomes = _race(
                tuple(
                    _attempt(
                        service,
                        _owner_scope(),
                        _update_form(created.version),
                        UPDATE_KEY,
                        journey_id=created.journey_id,
                    )
                    for service in services
                )
            )
            first, second = _views(outcomes)

            assert sorted((first.replayed, second.replayed)) == [False, True]
            assert replace(first, replayed=False) == replace(second, replayed=False)
            assert first.version == 2
            assert _counts(engines[0])["records"] == 2, round_number
            assert _counts(engines[0])["operation_runs"] == 2, round_number
        finally:
            for engine in engines:
                engine.dispose()


def _attempt(
    service: JourneyService,
    scope: Scope,
    form: CreateJourneyRequest | UpdateJourneyRequest,
    idempotency_key: str,
    *,
    journey_id: JourneyId | None = None,
) -> Callable[[], JourneyDetail]:
    """Bind one service call into the callable a racing thread runs.

    Args:
        service: Service bound to one engine.
        scope: Authorisation scope the call is made in.
        form: Validated create or replacement form.
        idempotency_key: Key this attempt presents.
        journey_id: Journey a replacement targets; `None` for a create.

    Returns:
        A callable returning the view the service reports.
    """

    def attempt() -> JourneyDetail:
        """Perform the bound call.

        Returns:
            The journey view the service returned.
        """
        if journey_id is None:
            assert isinstance(form, CreateJourneyRequest)
            return service.create(scope, form, idempotency_key)
        assert isinstance(form, UpdateJourneyRequest)
        return service.update(scope, journey_id, form, idempotency_key)

    return attempt
