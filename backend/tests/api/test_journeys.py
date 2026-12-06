"""H2 acceptance tests for journey create, list, read and replace over the HTTP API.

Each test proves one acceptance item of task H2:

* a create commits one authoritative `journey` record, one `journeys` projection row and one
  operation-run and idempotency row, and the detail read returns the same constraints, status,
  title and version;
* a second create is `POLICY_REJECTED` with the fixed message and leaves exactly one journey, and so
  do two concurrent creates through two clients over one database;
* the list holds only the caller's journeys, and two accounts' lists are disjoint;
* a foreign journey identifier and an unknown one produce the identical 404 body, headers and
  status for both `GET` and `PATCH`, and a body carrying an identity field is a 422 instead;
* a replace at the current version writes the next record and projection version, and a stale one
  is 409 `STALE_VERSION` with both versions and nothing written;
* every journey route answers 401 without a session and 403 on an unsafe request without the CSRF
  header, and a request with no cookie creates no database file;
* a missing or malformed `Idempotency-Key` is a 422 with no write, an identical replay returns the
  same body without writing, the same key with a different body is a 409, and keys are owner-scoped;
* a replayed create or replace writes one domain telemetry event, not two, and two concurrent
  creates with one key produce one journey and one `journey_created` (findings F-15 and F-16);
* the form validation covers both horizons and neither, a non-positive or oversized weekly hours
  value, a deadline at or before the start, a non-positive total cap and a title that is too long,
  each naming the field and never echoing the payload;
* the four operations are published in the OpenAPI document with the documented statuses.

The database is a real file copied from the migrated session template, and every client is entered
as a context manager so the application lifespan disposes its engine and Windows releases the file.
Nothing here reaches the network: the suite's autouse guard would fail the test if it did.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Connection, Engine, func, select

from roleward.adapters.persistence.sqlite import store as sqlite_store
from roleward.adapters.persistence.sqlite.commit import CommitReceipt
from roleward.adapters.persistence.sqlite.engine import connection_scope, create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    RECORDS,
)
from roleward.api import journeys as journey_service
from roleward.api.app import create_app
from roleward.api.auth import SESSION_COOKIE_NAME
from roleward.api.settings import Settings, TelemetryMode
from roleward.api.telemetry import EVENT_FILE_PREFIX, EVENT_FILE_SUFFIX, TelemetryEvent

#: Environment name the suite's applications report. `test` is not `dev`, so dev routes stay off.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure`, and a standards-
#: respecting cookie jar declines to return a secure cookie over plain HTTP.
BASE_URL: Final[str] = "https://testserver"

#: Synthetic addresses; `example.test` is reserved, not routable and never a real person's address.
LEARNER_EMAIL: Final[str] = "learner@example.test"
OTHER_EMAIL: Final[str] = "other@example.test"

#: Synthetic password; it is never trimmed, so the shortest policy-clearing passphrase is used.
LEARNER_PASSWORD: Final[str] = "correct horse battery staple"

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
CREATE_KEY: Final[str] = "journey-create-key-0001"
SECOND_CREATE_KEY: Final[str] = "journey-create-key-0002"
UPDATE_KEY: Final[str] = "journey-update-key-0001"
STALE_UPDATE_KEY: Final[str] = "journey-update-key-0002"

#: The US-04 form every create submits: a four-week interview sprint at ten hours a week.
FORM: Final[Mapping[str, object]] = {
    "mode": "interview_sprint",
    "starts_on": "2026-01-05",
    "duration_weeks": 4,
    "hours_per_week": 10,
}

#: A journey identifier nobody holds, in the `journey:<uuid7>` grammar the path accepts.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"

#: The one-active rejection message, verbatim from the H2 specification.
ONE_ACTIVE_JOURNEY_MESSAGE: Final[str] = "An active journey already exists for this account."

#: How long one racing client may take before the test fails instead of hanging forever.
THREAD_TIMEOUT_SECONDS: Final[float] = 60.0

#: One racing client's outcome: its status code and body, or the failure it raised.
type RacingOutcome = tuple[int, bytes] | BaseException


def _settings(
    database_path: Path, *, telemetry_mode: TelemetryMode = TelemetryMode.OFF
) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; normally the migrated fixture copy.
        telemetry_mode: Sink mode the application installs. `off` writes nothing, which is the
            default so every other test leaves no telemetry file behind.

    Returns:
        Validated settings for one test.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=telemetry_mode,
    )


@contextmanager
def _client(
    database_path: Path, *, telemetry_mode: TelemetryMode = TelemetryMode.OFF
) -> Generator[httpx.Client]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: SQLite file the application should use.
        telemetry_mode: Sink mode the application installs.

    Yields:
        A client whose cookie jar follows the `Secure`/`SameSite` rules a browser would apply. The
        context manager is what runs the application lifespan, so the engine's file handle is
        released when the block exits.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install; the
        cast restores the base its response members come from, exactly as the H1 tests do.
    """
    with TestClient(
        create_app(_settings(database_path, telemetry_mode=telemetry_mode)), base_url=BASE_URL
    ) as client:
        yield cast("httpx.Client", client)


@contextmanager
def _engine(database_path: Path) -> Generator[Engine]:
    """Yield a production-shaped engine for one database and dispose it afterwards.

    Args:
        database_path: Database file to open; the pragma listener is attached by the factory.

    Yields:
        The engine. Disposal releases the file handle and checkpoints the WAL sidecar.
    """
    engine = create_sqlite_engine(database_path)
    try:
        yield engine
    finally:
        engine.dispose()


def _register(client: httpx.Client, *, email: str = LEARNER_EMAIL) -> Mapping[str, object]:
    """Register the synthetic account and return the session view the response carried.

    Args:
        client: Client whose cookie jar receives the session cookie.
        email: Address to register; the default is the module's synthetic learner.

    Returns:
        The `result` document of the success envelope.
    """
    response = client.post(
        "/api/v1/auth/register", json={"email": email, "password": LEARNER_PASSWORD}
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("Mapping[str, object]", result)


def _csrf(view: Mapping[str, object]) -> str:
    """Return the CSRF token an unsafe request must echo.

    Args:
        view: Session view registration returned.

    Returns:
        The session's `csrf_token`.
    """
    token = view["csrf_token"]
    assert isinstance(token, str)
    return token


def _counts(database_path: Path) -> dict[str, int]:
    """Count every table a journey write touches.

    Args:
        database_path: Database file to read.

    Returns:
        Table name to row count, read from the tables rather than the API so a refused or replayed
        request provably wrote nothing.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        return {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in (RECORDS, JOURNEYS, EVENTS, OPERATION_RUNS, IDEMPOTENCY_KEYS)
        }


def _stored_journey(database_path: Path) -> Mapping[str, object]:
    """Read the only stored `journeys` row as a plain mapping.

    Args:
        database_path: Database file to read.

    Returns:
        The projection columns, so a test can prove the row is derived from the record rather than
        from the request body.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        row = (
            connection.execute(
                select(
                    JOURNEYS.c.owner_id,
                    JOURNEYS.c.mode,
                    JOURNEYS.c.status,
                    JOURNEYS.c.title,
                    JOURNEYS.c.target_date,
                    JOURNEYS.c.hours_per_week,
                    JOURNEYS.c.capacity_minutes,
                    JOURNEYS.c.version,
                )
            )
            .mappings()
            .one()
        )
    return dict(row)


def _record_versions(database_path: Path) -> dict[int, object]:
    """Read the stored record versions and their supersession pointers.

    Args:
        database_path: Database file to read.

    Returns:
        Version to `superseded_by`, which is `None` while a version is current.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        rows = connection.execute(
            select(RECORDS.c.version, RECORDS.c.superseded_by, RECORDS.c.journey_id).order_by(
                RECORDS.c.version
            )
        ).all()
    return {int(row[0]): row[1] for row in rows}


def _create(
    client: httpx.Client,
    csrf: str,
    *,
    key: str = CREATE_KEY,
    body: Mapping[str, object] | None = None,
) -> httpx.Response:
    """Create a journey through the API.

    Args:
        client: Signed-in client.
        csrf: Session CSRF token.
        key: Idempotency key to present.
        body: Form to submit; the module's interview sprint when omitted.

    Returns:
        The raw response, so a test can assert its status, body and headers.
    """
    return client.post(
        "/api/v1/journeys",
        json=FORM if body is None else body,
        headers={"Idempotency-Key": key, "X-CSRF-Token": csrf},
    )


def _replace(
    client: httpx.Client,
    csrf: str,
    journey_id: str,
    body: Mapping[str, object],
    *,
    key: str = UPDATE_KEY,
    request_id: str | None = None,
) -> httpx.Response:
    """Replace a journey through the API.

    Args:
        client: Signed-in client.
        csrf: Session CSRF token.
        journey_id: Journey to replace.
        body: Full replacement form, including `expected_version`.
        key: Idempotency key to present.
        request_id: Correlation identifier to present, when two responses are compared header for
            header.

    Returns:
        The raw response.
    """
    headers = {"Idempotency-Key": key, "X-CSRF-Token": csrf}
    if request_id is not None:
        headers["X-Request-ID"] = request_id
    return client.patch(f"/api/v1/journeys/{journey_id}", json=body, headers=headers)


def _failure(response: httpx.Response) -> Mapping[str, object]:
    """Return the failure document of one response.

    Args:
        response: Response expected to carry the failure envelope.

    Returns:
        The `result` document, cast for indexing in assertions.
    """
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("Mapping[str, object]", result)


def _action_events(database_path: Path, event: TelemetryEvent) -> list[Mapping[str, object]]:
    """Read the telemetry records one application wrote for one domain event.

    Args:
        database_path: Database the settings derived the storage directory from; the sink writes
            `<database_path.parent>/private/telemetry/events-<UTC day>.jsonl`.
        event: Domain event to select.

    Returns:
        The matching records in the order they were appended, one per line of every event file.
        `request_completed` and `request_failed` records are never returned.
    """
    directory = database_path.parent / "private" / "telemetry"
    records: list[Mapping[str, object]] = []
    for path in sorted(directory.glob(f"{EVENT_FILE_PREFIX}*{EVENT_FILE_SUFFIX}")):
        for line in path.read_text(encoding="utf-8").splitlines():
            record = cast("Mapping[str, object]", json.loads(line))
            if record.get("event") == event.value:
                records.append(record)
    return records


def test_a_create_commits_the_record_projection_and_receipt(migrated_db_path: Path) -> None:
    """One POST writes version 1, its projection row and its receipt; GET reports the same view."""
    with _client(migrated_db_path) as client:
        view = _register(client)
        response = _create(client, _csrf(view))
        detail = client.get(f"/api/v1/journeys/{response.json()['result']['journey_id']}")

    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()["result"]
    assert result["journey_id"].startswith("journey:")
    assert result["title"] == "Interview sprint journey"
    assert result["status"] == "active"
    assert result["version"] == 1
    assert result["updated_at"].endswith("Z")
    assert result["constraints"]["mode"] == "interview_sprint"
    assert result["constraints"]["starts_on"] == "2026-01-05"
    assert result["constraints"]["duration_weeks"] == 4
    assert result["constraints"]["target_date"] is None
    assert result["constraints"]["week_capacity_minutes"] == [600, 600, 600, 600]
    assert response.json()["status"] == "complete"

    assert _counts(migrated_db_path) == {
        "records": 1,
        "journeys": 1,
        "events": 0,
        "operation_runs": 1,
        "idempotency_keys": 1,
    }
    stored = _stored_journey(migrated_db_path)
    assert stored["status"] == "active"
    assert stored["title"] == "Interview sprint journey"
    assert stored["hours_per_week"] == 10
    assert stored["capacity_minutes"] == [600, 600, 600, 600]
    assert stored["version"] == 1
    assert _record_versions(migrated_db_path) == {1: None}

    assert detail.status_code == 200
    assert detail.json() == response.json()


def test_the_detail_read_reports_the_record_constraints_and_projection_status(
    migrated_db_path: Path,
) -> None:
    """The detail is the record's constraints plus the projection's title, status and version."""
    with _client(migrated_db_path) as client:
        view = _register(client)
        created = _create(
            client,
            _csrf(view),
            body={
                "title": "  Winter backend sprint  ",
                "mode": "career_transition",
                "starts_on": "2026-02-02",
                "target_date": "2026-02-24",
                "hours_per_week": 5,
                "final_week_capacity_minutes": 95,
                "total_cap_minutes": 9000,
            },
        )
        journey_id = created.json()["result"]["journey_id"]
        detail = client.get(f"/api/v1/journeys/{journey_id}")

    assert created.status_code == 201, created.text
    result = detail.json()["result"]
    assert result["title"] == "Winter backend sprint"
    assert result["constraints"]["mode"] == "career_transition"
    assert result["constraints"]["target_date"] == "2026-02-24"
    assert result["constraints"]["duration_weeks"] is None
    assert result["hours_per_week"] == 5
    assert result["final_week_capacity_minutes"] == 95
    assert result["constraints"]["week_capacity_minutes"] == [300, 300, 300, 95]
    assert result["constraints"]["total_cap_minutes"] == 9000
    assert _stored_journey(migrated_db_path)["target_date"] == "2026-02-24"


def test_a_detail_read_cannot_hide_a_concurrent_journey_edit(
    migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the returned constraints and version coherent across a concurrent commit.

    A save based on the older response must conflict, preserving the other request's edit.
    """
    with _client(migrated_db_path) as reader, _client(migrated_db_path) as writer:
        csrf = _csrf(_register(reader))
        writer.cookies.update(reader.cookies)
        created = _create(reader, csrf).json()["result"]
        journey_id = created["journey_id"]
        replacement = {
            **FORM,
            "title": "Extended sprint",
            "duration_weeks": 6,
            "expected_version": 1,
        }
        read_transaction = sqlite_store.read_transaction
        concurrent_edit: httpx.Response | None = None

        @contextmanager
        def commit_after_first_read(engine: Engine) -> Generator[Connection]:
            """Yield a real reader connection and commit an edit after it closes.

            Args:
                engine: Engine used by the journey detail request.

            Yields:
                The reader's SQLite connection for its normal query.
            """
            nonlocal concurrent_edit
            with read_transaction(engine) as connection:
                yield connection
            # Scope the interleaving to the first read, so the writer can use the normal store.
            monkeypatch.setattr(sqlite_store, "read_transaction", read_transaction)
            concurrent_edit = _replace(writer, csrf, journey_id, replacement)

        monkeypatch.setattr(sqlite_store, "read_transaction", commit_after_first_read)
        response = reader.get(f"/api/v1/journeys/{journey_id}")
        resumed = response.json()["result"]

        assert concurrent_edit is not None and concurrent_edit.status_code == 200
        assert response.status_code == 200
        assert resumed == created

        stale_body = {**FORM, "hours_per_week": 8, "expected_version": resumed["version"]}
        stale = _replace(reader, csrf, journey_id, stale_body, key=STALE_UPDATE_KEY)
        assert stale.status_code == 409
        assert _failure(stale)["code"] == "STALE_VERSION"
        assert (
            reader.get(f"/api/v1/journeys/{journey_id}").json()["result"]
            == (concurrent_edit.json()["result"])
        )


def test_a_short_deadline_preserves_declared_hours_and_explicit_zero_capacity(
    migrated_db_path: Path,
) -> None:
    """A learner can choose zero minutes for their only, partial study week."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        body = {
            **FORM,
            "duration_weeks": None,
            "target_date": "2026-01-06",
            "final_week_capacity_minutes": 0,
        }

        created = _create(client, csrf, body=body)
        assert created.status_code == 201, created.text
        result = created.json()["result"]
        summary = client.get("/api/v1/journeys").json()["result"]["journeys"][0]

    assert result["constraints"]["week_capacity_minutes"] == [0]
    assert result["hours_per_week"] == summary["hours_per_week"] == 10
    assert result["final_week_capacity_minutes"] == 0
    assert summary["capacity_minutes"] == [0]


def test_legacy_partial_capacity_reads_and_replays_until_the_learner_edits_it(
    migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep an older full-week default and its receipt readable until an explicit edit."""
    body = {**FORM, "duration_weeks": None, "target_date": "2026-01-06"}

    def legacy_capacity(
        _form: journey_service.JourneyForm,
        weekly_minutes: int,
        _prior_receipt: CommitReceipt | None,
    ) -> int:
        """Seed the original capacity calculation while using real records and receipts.

        Args:
            _form: Form accepted by the old duration calculation.
            weekly_minutes: Original full-week allocation.
            _prior_receipt: Receipt ignored by the original calculation.

        Returns:
            The full-week allocation that older journey writes used.
        """
        return weekly_minutes

    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        with monkeypatch.context() as fixture:
            fixture.setattr(journey_service, "_final_week_capacity", legacy_capacity)
            original = _create(client, csrf, body=body)
        assert original.status_code == 201, original.text
        journey_id = original.json()["result"]["journey_id"]

        read = client.get(f"/api/v1/journeys/{journey_id}")
        replay = _create(client, csrf, body=body)
        refused = _replace(client, csrf, journey_id, {**body, "expected_version": 1})
        updated = _replace(
            client,
            csrf,
            journey_id,
            {**body, "expected_version": 1, "final_week_capacity_minutes": 45},
        )

    assert read.json() == replay.json() == original.json()
    assert read.json()["result"]["final_week_capacity_minutes"] is None
    assert refused.status_code == 422
    assert updated.status_code == 200
    assert updated.json()["result"]["constraints"]["week_capacity_minutes"] == [45]


@pytest.mark.parametrize(
    "horizon", [{"duration_weeks": 104}, {"duration_weeks": None, "target_date": "2028-01-03"}]
)
def test_a_journey_can_use_the_full_supported_horizon(
    migrated_db_path: Path, horizon: Mapping[str, object]
) -> None:
    """Allow exactly 104 full weeks for either form of the horizon."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        created = _create(client, csrf, body={**FORM, **horizon})

    assert created.status_code == 201, created.text
    assert len(created.json()["result"]["constraints"]["week_capacity_minutes"]) == 104


def test_a_second_create_is_refused_with_the_fixed_policy_message(migrated_db_path: Path) -> None:
    """A second create is a 422 `POLICY_REJECTED` and leaves exactly one journey."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        assert _create(client, csrf).status_code == 201
        before = _counts(migrated_db_path)
        second = _create(client, csrf, key=SECOND_CREATE_KEY)
        listed = client.get("/api/v1/journeys")

    assert second.status_code == 422
    failure = _failure(second)
    assert failure["code"] == "POLICY_REJECTED"
    assert failure["message"] == ONE_ACTIVE_JOURNEY_MESSAGE
    assert failure["details"] == {}
    assert failure["retryable"] is False
    assert _counts(migrated_db_path) == before
    assert len(listed.json()["result"]["journeys"]) == 1


def test_two_concurrent_creates_leave_one_journey(migrated_db_path: Path) -> None:
    """Two racing creates: one 201, one typed rejection, and one journey in the database."""
    with _client(migrated_db_path) as client:
        view = _register(client)
        csrf = _csrf(view)
        token = client.cookies.get(SESSION_COOKIE_NAME)
    assert token, "registration must set the session cookie"

    barrier = threading.Barrier(2)
    outcomes: list[RacingOutcome] = []
    lock = threading.Lock()

    def create(key: str) -> None:
        """Wait for the other client, create one journey, and record the response."""
        barrier.wait()
        try:
            with _client(migrated_db_path) as racing:
                response = racing.post(
                    "/api/v1/journeys",
                    json=FORM,
                    headers={
                        "Idempotency-Key": key,
                        "X-CSRF-Token": csrf,
                        "Cookie": f"{SESSION_COOKIE_NAME}={token}",
                    },
                )
            outcome: RacingOutcome = (response.status_code, response.content)
        except BaseException as error:  # noqa: BLE001 - the failure *is* the outcome under test
            outcome = error
        with lock:
            outcomes.append(outcome)

    threads = [
        threading.Thread(target=create, args=(key,)) for key in (CREATE_KEY, SECOND_CREATE_KEY)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(THREAD_TIMEOUT_SECONDS)
    assert not any(thread.is_alive() for thread in threads), "a racing client did not finish"

    pairs = [outcome for outcome in outcomes if isinstance(outcome, tuple)]
    assert len(pairs) == 2, outcomes
    assert sorted(status for status, _ in pairs) == [201, 422]
    rejected = next(body for status, body in pairs if status == 422)
    assert ONE_ACTIVE_JOURNEY_MESSAGE in rejected.decode("utf-8")
    counts = _counts(migrated_db_path)
    assert counts["journeys"] == 1
    assert counts["records"] == 1
    assert counts["events"] == 0


def test_the_list_is_scoped_to_the_owner(migrated_db_path: Path) -> None:
    """Each account's list holds only its own journey, and the two lists are disjoint."""
    with _client(migrated_db_path) as first:
        first_view = _register(first)
        created = _create(first, _csrf(first_view))
        first_list = first.get("/api/v1/journeys")

    with _client(migrated_db_path) as second:
        second_view = _register(second, email=OTHER_EMAIL)
        other = _create(second, _csrf(second_view))
        second_list = second.get("/api/v1/journeys")

    assert first_list.status_code == 200
    assert first_list.headers["Cache-Control"] == "no-store"
    mine = first_list.json()["result"]["journeys"]
    theirs = second_list.json()["result"]["journeys"]
    assert [item["journey_id"] for item in mine] == [created.json()["result"]["journey_id"]]
    assert [item["journey_id"] for item in theirs] == [other.json()["result"]["journey_id"]]
    assert mine[0]["journey_id"] != theirs[0]["journey_id"]
    assert mine[0]["mode"] == "interview_sprint"
    assert mine[0]["target_date"] is None
    assert mine[0]["hours_per_week"] == 10
    assert mine[0]["capacity_minutes"] == [600, 600, 600, 600]
    assert mine[0]["version"] == 1
    assert mine[0]["updated_at"].endswith("Z")


def test_a_foreign_journey_is_byte_identical_to_an_unknown_one(migrated_db_path: Path) -> None:
    """B's `GET` and `PATCH` on A's journey answer exactly like a random identifier, never 403."""
    with _client(migrated_db_path) as first:
        first_view = _register(first)
        created = _create(first, _csrf(first_view))
        journey_id = created.json()["result"]["journey_id"]

    with _client(migrated_db_path) as second:
        second_view = _register(second, email=OTHER_EMAIL)
        csrf = _csrf(second_view)
        foreign_get = second.get(
            f"/api/v1/journeys/{journey_id}", headers={"X-Request-ID": "identical-read-probe"}
        )
        unknown_get = second.get(
            f"/api/v1/journeys/{UNKNOWN_JOURNEY}",
            headers={"X-Request-ID": "identical-read-probe"},
        )
        replacement = dict(FORM)
        replacement["title"] = "Someone else's journey"
        replacement["expected_version"] = 1
        foreign_patch = _replace(
            second,
            csrf,
            journey_id,
            replacement,
            key=STALE_UPDATE_KEY,
            request_id="identical-replace-probe",
        )
        unknown_patch = _replace(
            second,
            csrf,
            UNKNOWN_JOURNEY,
            replacement,
            key=STALE_UPDATE_KEY,
            request_id="identical-replace-probe",
        )

    for foreign, unknown in ((foreign_get, unknown_get), (foreign_patch, unknown_patch)):
        assert foreign.status_code == unknown.status_code == 404
        assert foreign.content == unknown.content
        assert foreign.content == (
            b'{"schema_version":1,"status":"failed","result":{"schema_version":1,'
            b'"code":"NOT_FOUND","message":"The requested record is not available.",'
            b'"details":{},"retryable":false}}'
        )
        assert {name: value for name, value in foreign.headers.items() if name != "date"} == {
            name: value for name, value in unknown.headers.items() if name != "date"
        }
    assert foreign_patch.status_code != 403


def test_a_replace_writes_the_next_version_and_a_stale_one_writes_nothing(
    migrated_db_path: Path,
) -> None:
    """A replace at the current version writes version 2; a stale version is 409 and writes none."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        created = _create(client, csrf)
        journey_id = created.json()["result"]["journey_id"]
        replacement = dict(FORM)
        replacement["title"] = "Six-week backend sprint"
        replacement["duration_weeks"] = 6
        replacement["hours_per_week"] = 4
        replacement["expected_version"] = 1

        replaced = _replace(client, csrf, journey_id, replacement)
        after_replace = _counts(migrated_db_path)
        stale_body = dict(replacement)
        stale_body["title"] = "Stale attempt"
        stale = _replace(client, csrf, journey_id, stale_body, key=STALE_UPDATE_KEY)
        detail = client.get(f"/api/v1/journeys/{journey_id}")

    assert replaced.status_code == 200, replaced.text
    result = replaced.json()["result"]
    assert result["version"] == 2
    assert result["title"] == "Six-week backend sprint"
    assert result["constraints"]["week_capacity_minutes"] == [240, 240, 240, 240, 240, 240]
    assert _record_versions(migrated_db_path) == {1: 2, 2: None}
    assert _stored_journey(migrated_db_path)["version"] == 2

    assert stale.status_code == 409
    failure = _failure(stale)
    assert failure["code"] == "STALE_VERSION"
    assert failure["details"] == {"expected_version": 1, "actual_version": 2}
    assert _counts(migrated_db_path) == after_replace
    assert detail.json()["result"]["version"] == 2
    assert detail.json()["result"]["title"] == "Six-week backend sprint"


def test_every_route_requires_a_session_and_a_csrf_token(migrated_db_path: Path) -> None:
    """No cookie is 401 on all four routes; no CSRF header is 403 on both unsafe ones."""
    with _client(migrated_db_path) as anonymous:
        unauthenticated = {
            "create": anonymous.post(
                "/api/v1/journeys", json=FORM, headers={"Idempotency-Key": CREATE_KEY}
            ),
            "list": anonymous.get("/api/v1/journeys"),
            "read": anonymous.get(f"/api/v1/journeys/{UNKNOWN_JOURNEY}"),
            "replace": anonymous.patch(
                f"/api/v1/journeys/{UNKNOWN_JOURNEY}",
                json={**FORM, "expected_version": 1},
                headers={"Idempotency-Key": UPDATE_KEY},
            ),
        }

    for name, response in unauthenticated.items():
        assert response.status_code == 401, name
        assert _failure(response)["code"] == "UNAUTHENTICATED"
        assert response.headers["WWW-Authenticate"] == "Session"

    with _client(migrated_db_path) as client:
        _register(client)
        without_csrf = {
            "create": client.post(
                "/api/v1/journeys", json=FORM, headers={"Idempotency-Key": CREATE_KEY}
            ),
            "replace": client.patch(
                f"/api/v1/journeys/{UNKNOWN_JOURNEY}",
                json={**FORM, "expected_version": 1},
                headers={"Idempotency-Key": UPDATE_KEY},
            ),
        }

    for name, response in without_csrf.items():
        assert response.status_code == 403, name
        failure = _failure(response)
        assert failure["code"] == "ACCESS_DENIED"
        assert failure["message"] == "The request could not be verified."
    assert _counts(migrated_db_path)["journeys"] == 0


def test_a_request_with_no_cookie_opens_no_database_file(temp_db_path: Path) -> None:
    """A journey request without a session answers 401 and creates neither file nor directory."""
    absent = temp_db_path.parent / "journeys" / "roleward.sqlite3"
    assert not absent.exists()

    with TestClient(create_app(_settings(absent)), base_url=BASE_URL) as raw_client:
        client = cast("httpx.Client", raw_client)
        responses = (
            client.get("/api/v1/journeys"),
            client.get(f"/api/v1/journeys/{UNKNOWN_JOURNEY}"),
            client.post("/api/v1/journeys", json=FORM, headers={"Idempotency-Key": CREATE_KEY}),
        )

    assert [response.status_code for response in responses] == [401, 401, 401]
    assert not absent.exists(), "a request with no cookie must not create the database file"
    assert not absent.parent.exists(), "a request with no cookie must not create the directory"


@pytest.mark.parametrize("key", ["short", "has spaces here", "x" * 129])
def test_a_malformed_idempotency_key_is_refused_without_writing(
    migrated_db_path: Path, key: str
) -> None:
    """A too short, malformed or oversized key is a 422 naming the header; nothing is written."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        response = _create(client, csrf, key=key)

    assert response.status_code == 422
    failure = _failure(response)
    assert failure["code"] == "INVALID_DOCUMENT"
    assert failure["details"] == {"field": "header.Idempotency-Key"}
    assert key not in response.text
    assert _counts(migrated_db_path) == {
        "records": 0,
        "journeys": 0,
        "events": 0,
        "operation_runs": 0,
        "idempotency_keys": 0,
    }


def test_a_missing_idempotency_key_is_refused_without_writing(migrated_db_path: Path) -> None:
    """A create or replace without the header is a 422 naming it, and no journey row appears."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        missing = client.post("/api/v1/journeys", json=FORM, headers={"X-CSRF-Token": csrf})
        created = _create(client, csrf)
        journey_id = created.json()["result"]["journey_id"]
        before = _counts(migrated_db_path)
        missing_replace = client.patch(
            f"/api/v1/journeys/{journey_id}",
            json={**FORM, "expected_version": 1},
            headers={"X-CSRF-Token": csrf},
        )

    for response in (missing, missing_replace):
        assert response.status_code == 422
        assert _failure(response)["details"] == {"field": "header.Idempotency-Key"}
    assert _counts(migrated_db_path) == before


def test_an_identical_replay_returns_the_same_body_without_writing(migrated_db_path: Path) -> None:
    """The same key and form replay the first response and create no second row or run."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        first = _create(client, csrf)
        after_first = _counts(migrated_db_path)
        replay = _create(client, csrf)

    assert first.status_code == replay.status_code == 201
    assert replay.content == first.content
    assert _counts(migrated_db_path) == after_first


def test_replays_return_the_original_revision_after_later_edits(migrated_db_path: Path) -> None:
    """A delayed retry acknowledges only the revision written under its own key."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        created = _create(client, csrf)
        journey_id = created.json()["result"]["journey_id"]
        first_edit = {**FORM, "expected_version": 1, "hours_per_week": 8, "title": "First edit"}
        first = _replace(client, csrf, journey_id, first_edit)
        second_edit = {**FORM, "expected_version": 2, "hours_per_week": 6, "title": "Second edit"}
        second = _replace(client, csrf, journey_id, second_edit, key=STALE_UPDATE_KEY)
        assert second.status_code == 200, second.text
        counts = _counts(migrated_db_path)

        create_replay = _create(client, csrf)
        update_replay = _replace(client, csrf, journey_id, first_edit)
        latest = client.get(f"/api/v1/journeys/{journey_id}")

    assert create_replay.json() == created.json()
    assert update_replay.json() == first.json()
    assert latest.json() == second.json()
    assert _counts(migrated_db_path) == counts


def test_the_same_key_with_a_different_form_conflicts(migrated_db_path: Path) -> None:
    """A reused key whose form differs is `IDEMPOTENCY_CONFLICT` and writes nothing."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        assert _create(client, csrf).status_code == 201
        before = _counts(migrated_db_path)
        different = {**FORM, "title": "Another title"}
        response = _create(client, csrf, body=different)

    assert response.status_code == 409
    failure = _failure(response)
    assert failure["code"] == "IDEMPOTENCY_CONFLICT"
    assert failure["details"] == {"operation": "create_journey"}
    assert _counts(migrated_db_path) == before


def test_idempotency_keys_are_owner_scoped(migrated_db_path: Path) -> None:
    """The same key under two accounts is two independent creates."""
    with _client(migrated_db_path) as first:
        first_view = _register(first)
        created = _create(first, _csrf(first_view))

    with _client(migrated_db_path) as second:
        second_view = _register(second, email=OTHER_EMAIL)
        other = _create(second, _csrf(second_view))

    assert created.status_code == other.status_code == 201
    assert created.json()["result"]["journey_id"] != other.json()["result"]["journey_id"]
    assert _counts(migrated_db_path)["journeys"] == 2


def test_a_replayed_create_and_replace_emit_one_domain_event_each(
    migrated_db_path: Path,
) -> None:
    """A retried create and a retried replace count one action each, not one per request (F-16)."""
    with _client(migrated_db_path, telemetry_mode=TelemetryMode.LOCAL) as client:
        csrf = _csrf(_register(client))
        first = _create(client, csrf)
        assert _create(client, csrf).content == first.content
        journey_id = cast("str", first.json()["result"]["journey_id"])
        replacement = {**FORM, "title": "Edited sprint", "expected_version": 1}
        edited = _replace(client, csrf, journey_id, replacement)
        assert edited.status_code == 200, edited.text
        assert _replace(client, csrf, journey_id, replacement).content == edited.content

    created = _action_events(migrated_db_path, TelemetryEvent.JOURNEY_CREATED)
    updated = _action_events(migrated_db_path, TelemetryEvent.JOURNEY_UPDATED)
    # One action per committed change: the retried request is a replay, so it writes no event.
    assert [record["status_code"] for record in created] == [201]
    assert [record["status_code"] for record in updated] == [200]
    # The event still names the matched template and nothing that identifies the journey.
    assert set(created[0]) == {"event", "occurred_at", "request_id", "route", "status_code"}
    assert created[0]["route"] == "/api/v1/journeys"


def test_two_concurrent_creates_with_one_key_emit_one_domain_event(
    migrated_db_path: Path,
) -> None:
    """Both racing creates answer with one journey and telemetry counts one action (F-15, F-16)."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        token = client.cookies.get(SESSION_COOKIE_NAME)
    assert token, "registration must set the session cookie"

    barrier = threading.Barrier(2)
    outcomes: list[RacingOutcome] = []
    lock = threading.Lock()

    def create() -> None:
        """Wait for the other client, create one journey with the shared key, and record it."""
        barrier.wait(timeout=THREAD_TIMEOUT_SECONDS)
        try:
            with _client(migrated_db_path, telemetry_mode=TelemetryMode.LOCAL) as racing:
                response = racing.post(
                    "/api/v1/journeys",
                    json=FORM,
                    headers={
                        "Idempotency-Key": CREATE_KEY,
                        "X-CSRF-Token": csrf,
                        "Cookie": f"{SESSION_COOKIE_NAME}={token}",
                    },
                )
            outcome: RacingOutcome = (response.status_code, response.content)
        except BaseException as error:  # noqa: BLE001 - the failure *is* the outcome under test
            outcome = error
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=create) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(THREAD_TIMEOUT_SECONDS)
    assert not any(thread.is_alive() for thread in threads), "a racing client did not finish"

    pairs = [outcome for outcome in outcomes if isinstance(outcome, tuple)]
    assert len(pairs) == 2, outcomes
    # Both clients are answered with the winner's journey: same status and same body, which a
    # conflicting loser could not receive because its failure envelope differs.
    assert sorted(status for status, _ in pairs) == [201, 201]
    bodies = [json.loads(body) for _, body in pairs]
    assert bodies[0] == bodies[1]
    assert _counts(migrated_db_path)["journeys"] == 1
    # Exactly one create committed, so telemetry counts one action rather than one per request.
    assert len(_action_events(migrated_db_path, TelemetryEvent.JOURNEY_CREATED)) == 1


@pytest.mark.parametrize(
    ("field", "body"),
    [
        ("body.duration_weeks", {**FORM, "target_date": "2026-02-02"}),
        (
            "body.duration_weeks",
            {key: value for key, value in FORM.items() if key != "duration_weeks"},
        ),
        ("body.mode", {key: value for key, value in FORM.items() if key != "mode"}),
        ("body.starts_on", {key: value for key, value in FORM.items() if key != "starts_on"}),
        ("body.duration_weeks", {**FORM, "duration_weeks": 105}),
        ("body.target_date", {**FORM, "duration_weeks": None, "target_date": "2028-01-10"}),
        (
            "body.final_week_capacity_minutes",
            {**FORM, "duration_weeks": None, "target_date": "2026-01-06"},
        ),
        ("body.final_week_capacity_minutes", {**FORM, "final_week_capacity_minutes": 10}),
        (
            "body.final_week_capacity_minutes",
            {
                **FORM,
                "duration_weeks": None,
                "target_date": "2026-01-06",
                "final_week_capacity_minutes": 601,
            },
        ),
        ("body.hours_per_week", {**FORM, "hours_per_week": 0}),
        ("body.hours_per_week", {**FORM, "hours_per_week": 81}),
        ("body.hours_per_week", {**FORM, "hours_per_week": -4}),
        ("body.target_date", {**FORM, "duration_weeks": None, "target_date": "2026-01-05"}),
        ("body.target_date", {**FORM, "duration_weeks": None, "target_date": "2026-01-04"}),
        ("body.total_cap_minutes", {**FORM, "total_cap_minutes": 0}),
        ("body.total_cap_minutes", {**FORM, "total_cap_minutes": -600}),
        ("body.title", {**FORM, "title": "   "}),
        ("body.title", {**FORM, "title": "x" * 121}),
        ("body.mode", {**FORM, "mode": "night_shift"}),
        ("body.starts_on", {**FORM, "starts_on": "not-a-date"}),
        ("body.mode", {key: value for key, value in FORM.items() if key != "mode"}),
    ],
)
def test_the_form_is_validated_into_the_failure_envelope(
    migrated_db_path: Path, field: str, body: Mapping[str, object]
) -> None:
    """A rejected form is a 422 naming the field, never echoing the submitted payload."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        response = _create(client, csrf, body=body)

    assert response.status_code == 422, response.text
    failure = _failure(response)
    assert failure["code"] == "INVALID_DOCUMENT"
    assert failure["details"] == {"field": field}
    assert _counts(migrated_db_path)["journeys"] == 0


@pytest.mark.parametrize(
    ("field", "invented"),
    [
        ("body.owner_id", "owner:0190f3a0-1111-7000-8000-abcdefabcdef"),
        ("body.journey_id", UNKNOWN_JOURNEY),
        ("body.status", "archived"),
    ],
)
def test_a_body_carrying_identity_is_a_validation_failure(
    migrated_db_path: Path, field: str, invented: str
) -> None:
    """A create body cannot name an owner, a journey or a status; the field is refused."""
    with _client(migrated_db_path) as client:
        csrf = _csrf(_register(client))
        response = _create(client, csrf, body={**FORM, field.removeprefix("body."): invented})

    assert response.status_code == 422
    failure = _failure(response)
    assert failure["code"] == "INVALID_DOCUMENT"
    assert failure["details"] == {"field": field}
    assert invented not in response.text
    assert _counts(migrated_db_path)["journeys"] == 0


def test_the_documented_operations_are_published(migrated_db_path: Path) -> None:
    """Both paths document their operations and the failure responses they can answer.

    The journey path now also carries the I4.07 deletion, which is mounted on the same pattern by
    its own router; its presence is what proves the routers composed rather than shadowed one
    another.
    """
    document = create_app(_settings(migrated_db_path)).openapi()
    collection = document["paths"]["/api/v1/journeys"]
    single = document["paths"]["/api/v1/journeys/{journey_id}"]

    assert set(collection) == {"get", "post"}
    assert set(single) == {"get", "patch", "delete"}
    assert collection["post"]["operationId"] == "createJourney"
    assert collection["get"]["operationId"] == "listJourneys"
    assert single["get"]["operationId"] == "readJourney"
    assert single["patch"]["operationId"] == "updateJourney"
    assert single["delete"]["operationId"] == "deleteJourney"
    assert {"401", "403", "409", "422"} <= set(collection["post"]["responses"])
    assert {"401", "403", "404", "409", "422"} <= set(single["patch"]["responses"])
