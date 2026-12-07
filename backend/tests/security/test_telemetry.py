"""H5 acceptance tests: the allowlisted local telemetry sink and typed error tracing (S1-05).

Plan Phase H and backlog S1-05 add the telemetry the data inventory records as missing. Nothing in
this module reaches a network, a provider, a background job or a database table: it proves a file
under `ROLEWARD_STORAGE_PATH`, written only when `ROLEWARD_TELEMETRY_MODE=local`, and it proves what
that file cannot contain.

The proofs, in the order the acceptance criteria ask for them:

* the default mode is `off`: no event, no file, no telemetry directory, and the sink the application
  holds discards every record;
* `local` writes one `request_completed` / `request_failed` event per request plus the five fixed
  domain events, each carrying exactly the key set its event allows in `ALLOWED_FIELDS`;
* a synthetic email, password, provider key, CSRF token, journey title and journey identifier sent
  through the real application appear nowhere in a sink file, even as a substring;
* the recorded route is the matched route template, `<unmatched>` is used for a path no route
  serves, and neither the requested path parameter nor the query string is recorded;
* a 401, 404, 422 and the catch-all 500 each record their typed `ErrorCode` and nothing from the
  message, the body or the traceback;
* an unknown event, a non-allowlisted field, an undefined field and a naive instant are refused at
  construction, before a directory or a file exists;
* `purge_expired` deletes only the files outside D-09's 30-day telemetry window, and leaves every
  other name alone;
* a sink that raises `OSError` leaves the response untouched and logs fixed text that names only the
  event, with no path and no exception text;
* the nine I5 domain events (onboarding, skill profile, goal, learning path and path change) are in
  the enum, `DOMAIN_EVENTS` and the allowlist, carry exactly the route template and the status, and
  refuse a skill identifier, a goal title, note text and a profile level.

The database is a real file copied from the migrated session template, and every client is entered
as a context manager so the application lifespan disposes its engine and Windows releases the file.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from roleward.api.app import create_app
from roleward.api.auth import SESSION_COOKIE_NAME
from roleward.api.errors import INTERNAL_MESSAGE, INVALID_REQUEST_MESSAGE
from roleward.api.settings import Settings, TelemetryMode
from roleward.api.telemetry import (
    ALLOWED_FIELDS,
    DOMAIN_EVENTS,
    TELEMETRY_DIRECTORY_NAME,
    TELEMETRY_LOGGER_NAME,
    TELEMETRY_RETENTION_DAYS,
    UNMATCHED_ROUTE,
    LocalJsonlSink,
    NullSink,
    TelemetryEvent,
    TelemetryRecord,
    TelemetrySink,
    canonical_json,
)
from roleward.engine.contracts.enums import ErrorCode

#: Environment name the suite's applications report. `test` is not `dev`, so the dev routes stay
#: off and an unknown path reaches the plain unknown-route handler.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure`, so the cookie jar of a
#: standards-respecting client declines to return it over plain HTTP.
BASE_URL: Final[str] = "https://testserver"

#: Synthetic address; `example.test` is reserved, never routable and never a real person's address.
LEARNER_EMAIL: Final[str] = "learner@example.test"

#: Synthetic password. It is never trimmed, so this is the shortest policy-clearing passphrase.
LEARNER_PASSWORD: Final[str] = "correct horse battery staple"

#: Synthetic provider credential, shaped like a real key so a leak would be caught by a scan. No
#: provider issued it and it grants nothing.
PLANTED_SECRET: Final[str] = "sk_live_SYNTHETICtelemetry00000001"

#: Synthetic journey title. It is distinctive enough that a substring scan can only match the value
#: the test submitted.
JOURNEY_TITLE: Final[str] = "Synthetic title 5f3a1c"

#: The US-04 form every create submits: a four-week interview sprint at ten hours a week.
FORM: Final[Mapping[str, object]] = {
    "mode": "interview_sprint",
    "starts_on": "2026-01-05",
    "duration_weeks": 4,
    "hours_per_week": 10,
}

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
CREATE_KEY: Final[str] = "telemetry-create-key-0001"
UPDATE_KEY: Final[str] = "telemetry-update-key-0001"

#: A journey identifier nobody holds, in the `journey:<uuid7>` grammar the path accepts.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000fe"

#: Marker used as a path segment and as a query value, so a raw-path or query leak is unmistakable.
PATH_MARKER: Final[str] = "raw-path-7c1e"
QUERY_MARKER: Final[str] = "raw-query-91bd"

#: The three members every record carries, whatever its event.
REQUIRED_KEYS: Final[frozenset[str]] = frozenset({"event", "occurred_at", "request_id"})

#: Exact key set of a successful request event.
REQUEST_EVENT_KEYS: Final[frozenset[str]] = (
    REQUIRED_KEYS | ALLOWED_FIELDS[TelemetryEvent.REQUEST_COMPLETED]
)

#: Exact key set of a failed request event whose handler mapped a typed code.
FAILED_EVENT_KEYS: Final[frozenset[str]] = (
    REQUIRED_KEYS | ALLOWED_FIELDS[TelemetryEvent.REQUEST_FAILED]
)

#: Exact key set of a domain event.
DOMAIN_EVENT_KEYS: Final[frozenset[str]] = (
    REQUIRED_KEYS | ALLOWED_FIELDS[TelemetryEvent.ACCOUNT_REGISTERED]
)

#: The I5 domain actions (card X5.07), in the order plan §7.4 lists them. Each is emitted after its
#: operation committed; a read that changes nothing emits none of them.
I5_DOMAIN_EVENTS: Final[tuple[TelemetryEvent, ...]] = (
    TelemetryEvent.ONBOARDING_STEP_REACHED,
    TelemetryEvent.ONBOARDING_STEP_COMPLETED,
    TelemetryEvent.SKILL_PROFILE_SAVED,
    TelemetryEvent.GOAL_SAVED,
    TelemetryEvent.GOAL_TARGETS_REVISED,
    TelemetryEvent.LEARNING_PATH_DERIVED,
    TelemetryEvent.PATH_CHANGE_PREVIEWED,
    TelemetryEvent.PATH_CHANGE_APPLIED,
    TelemetryEvent.PATH_STEP_SKIPPED,
)

#: Learner-content keys an I5 event must refuse. None is a field the allowlist grants, so the closed
#: shape is what refuses them, not each call site's own care.
LEARNER_CONTENT_KEYS: Final[tuple[str, ...]] = (
    "skill_id",
    "goal_title",
    "note",
    "profile_level",
)


class RaisingSink(TelemetrySink):
    """Sink that fails the way a full disk or a denied directory fails, carrying a telling text."""

    def __init__(self, revealing_text: str) -> None:
        """Store the text the exception must not leak into a log.

        Args:
            revealing_text: Value embedded in the `OSError` message; the test asserts it survives
                nowhere.
        """
        self.revealing_text = revealing_text

    def write(self, record: TelemetryRecord) -> None:
        """Fail every write.

        Args:
            record: Record that would have been stored; unused.

        Raises:
            OSError: Always, as the local sink's own file operations do.
        """
        raise OSError(f"cannot append {self.revealing_text} for {record.event.value}")


def _settings(
    tmp_path: Path, *, database_path: Path | None = None, **overrides: object
) -> Settings:
    """Build fixture-mode settings whose storage and database paths sit inside `tmp_path`.

    Args:
        tmp_path: Test directory. Both configured paths point inside it.
        database_path: Migrated database file to serve; `None` names a path no test reads.
        **overrides: Field values replacing any default above.

    Returns:
        Validated settings for one test. `telemetry_mode` stays at its default unless overridden,
        which is what lets a test prove the off mode independently of this helper.
    """
    values: dict[str, object] = {
        "env": TEST_ENVIRONMENT,
        "llm_mode": "fixture",
        "db_path": database_path
        if database_path is not None
        else tmp_path / "db" / "absent.sqlite3",
        "storage_path": tmp_path / "private",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


@contextmanager
def _client(
    application: FastAPI, *, raise_server_exceptions: bool = True
) -> Generator[httpx.Client]:
    """Serve one application and dispose it on exit.

    Args:
        application: Application created by `create_app`.
        raise_server_exceptions: Whether the test client re-raises an unhandled exception after the
            catch-all handler has answered. The 500 case sets it false, exactly as the error-mapping
            tests do.

    Yields:
        A client whose cookie jar follows the `Secure`/`SameSite` rules a browser would apply.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install; the
        cast restores the base its response members come from, exactly as the other API tests do.
    """
    with TestClient(
        application, base_url=BASE_URL, raise_server_exceptions=raise_server_exceptions
    ) as client:
        yield cast("httpx.Client", client)


def _telemetry_directory(tmp_path: Path) -> Path:
    """Return the sink directory one `_settings` configuration writes under.

    Args:
        tmp_path: Test directory the settings point into.

    Returns:
        `<storage_path>/telemetry`, which must not exist until an event is written.
    """
    return tmp_path / "private" / TELEMETRY_DIRECTORY_NAME


def _event_files(tmp_path: Path) -> list[Path]:
    """Return every sink file, in name order.

    Args:
        tmp_path: Test directory the settings point into.

    Returns:
        The event files, or an empty list when the directory was never created.
    """
    directory = _telemetry_directory(tmp_path)
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.iterdir() if path.is_file())


def _sink_text(tmp_path: Path) -> str:
    """Return every byte every sink file holds, decoded, for a raw substring scan.

    Args:
        tmp_path: Test directory the settings point into.

    Returns:
        The concatenated file contents, empty when nothing was written.
    """
    return "\n".join(path.read_text(encoding="utf-8") for path in _event_files(tmp_path))


def _records(tmp_path: Path) -> list[dict[str, object]]:
    """Read every written record and prove the file format while doing it.

    Args:
        tmp_path: Test directory the settings point into.

    Returns:
        The parsed records in write order.

    Notes:
        Each line must be the canonical rendering of the object it holds — sorted keys, compact
        separators — and each file must end with the one newline that closes its last record. The
        assertions live here so every test that reads the sink also proves the format.
    """
    records: list[dict[str, object]] = []
    for path in _event_files(tmp_path):
        text = path.read_text(encoding="utf-8")
        assert text.endswith("\n"), f"{path.name} must end with one newline"
        for line in text.splitlines():
            payload = json.loads(line)
            assert isinstance(payload, dict), path.name
            assert line == json.dumps(
                payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ), f"{path.name} holds a non-canonical line"
            records.append(cast("dict[str, object]", payload))
    return records


def _of_event(records: list[dict[str, object]], event: TelemetryEvent) -> list[dict[str, object]]:
    """Return the records that report one event.

    Args:
        records: Records read from the sink.
        event: Event to select.

    Returns:
        The matching records, in write order.
    """
    return [record for record in records if record["event"] == event.value]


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


def _login(client: httpx.Client) -> Mapping[str, object]:
    """Sign the synthetic account in and return the session view the response carried.

    Args:
        client: Client whose cookie jar receives the fresh session cookie.

    Returns:
        The `result` document of the success envelope.
    """
    response = client.post(
        "/api/v1/auth/login", json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD}
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("Mapping[str, object]", result)


def _csrf(view: Mapping[str, object]) -> str:
    """Return the CSRF token an unsafe request must echo.

    Args:
        view: Session view registration or sign-in returned.

    Returns:
        The session's `csrf_token`.
    """
    token = view["csrf_token"]
    assert isinstance(token, str)
    return token


def _create_journey(client: httpx.Client, csrf: str, **form: object) -> Mapping[str, object]:
    """Create the account's journey and return the created document.

    Args:
        client: Signed-in client.
        csrf: Session's CSRF token.
        **form: Fields replacing any of the module's default form values.

    Returns:
        The `result` document of the success envelope.
    """
    body: dict[str, object] = {**FORM, **form}
    response = client.post(
        "/api/v1/journeys",
        json=body,
        headers={"Idempotency-Key": CREATE_KEY, "X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("Mapping[str, object]", result)


def _update_journey(
    client: httpx.Client, csrf: str, journey: Mapping[str, object], **form: object
) -> Mapping[str, object]:
    """Replace the created journey at its current version and return the new document.

    Args:
        client: Signed-in client.
        csrf: Session's CSRF token.
        journey: Journey document the create returned.
        **form: Fields replacing any of the module's default form values.

    Returns:
        The `result` document of the success envelope.
    """
    version = journey["version"]
    assert isinstance(version, int)
    body: dict[str, object] = {**FORM, **form, "expected_version": version}
    response = client.patch(
        f"/api/v1/journeys/{journey['journey_id']}",
        json=body,
        headers={"Idempotency-Key": UPDATE_KEY, "X-CSRF-Token": csrf},
    )
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("Mapping[str, object]", result)


def _logout(client: httpx.Client, csrf: str) -> None:
    """Sign the client out, deleting the session it was using.

    Args:
        client: Signed-in client.
        csrf: Session's CSRF token.
    """
    response = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200, response.text


def _log_record_text(record: logging.LogRecord) -> str:
    """Render every field of one log record, so no part of it can hide a value.

    Args:
        record: Captured record.

    Returns:
        The formatted message and exception text followed by every field the record holds, its
        `extra` fields included.
    """
    formatted = logging.Formatter().format(record)
    fields = "\n".join(f"{name}={value!r}" for name, value in sorted(record.__dict__.items()))
    return f"{formatted}\n{fields}"


def test_the_i5_domain_events_are_closed_and_allowlisted() -> None:
    """Each I5 action is a closed event that carries the route template and the status only."""
    assert {event.value for event in I5_DOMAIN_EVENTS} == {
        "onboarding_step_reached",
        "onboarding_step_completed",
        "skill_profile_saved",
        "goal_saved",
        "goal_targets_revised",
        "learning_path_derived",
        "path_change_previewed",
        "path_change_applied",
        "path_step_skipped",
    }
    for event in I5_DOMAIN_EVENTS:
        # Exactly the two server-chosen facts: no operation name and no count either, so nothing a
        # later card would have to justify can be smuggled in under an existing key.
        assert ALLOWED_FIELDS[event] == {"route", "status_code"}, event
        record = TelemetryRecord(
            event=event,
            occurred_at=datetime(2026, 12, 7, 9, 30, tzinfo=UTC),
            request_id="probe-i5-0001",
            route="/api/v1/goals/{goal_id}",
            status_code=200,
        )
        assert set(record.model_dump(exclude_none=True)) == (
            REQUIRED_KEYS | {"route", "status_code"}
        )
        # The rendered line holds exactly the allowlisted keys: serialisation adds nothing.
        assert set(json.loads(canonical_json(record))) == REQUIRED_KEYS | {
            "route",
            "status_code",
        }


def test_an_i5_event_refuses_a_skill_goal_or_note_field() -> None:
    """No I5 event can carry learner content: the model refuses the key at construction."""
    identity: dict[str, object] = {
        "occurred_at": datetime(2026, 12, 7, 9, 30, tzinfo=UTC),
        "request_id": "probe-i5-0002",
        "route": "/api/v1/paths/{journey_id}",
        "status_code": 200,
    }

    for event in I5_DOMAIN_EVENTS:
        for key in LEARNER_CONTENT_KEYS:
            with pytest.raises(ValidationError) as raised:
                TelemetryRecord.model_validate({**identity, "event": event.value, key: "value"})
            # The refusal is the closed shape, not an unrelated validation failure.
            assert any(error["type"] == "extra_forbidden" for error in raised.value.errors()), (
                event,
                key,
            )
        # The identical payload without the extra key is accepted, so the loop is not vacuous.
        assert TelemetryRecord.model_validate({**identity, "event": event.value})


def test_every_i5_domain_event_is_in_domain_events_and_the_allowlist() -> None:
    """The enum, the domain set and the allowlist cannot drift apart for the I5 actions."""
    members = set(TelemetryEvent)

    for event in I5_DOMAIN_EVENTS:
        assert event in members
        assert event in DOMAIN_EVENTS
        assert event in ALLOWED_FIELDS
    # The nine I5 actions are domain events, and no request event ever is.
    assert set(I5_DOMAIN_EVENTS) <= DOMAIN_EVENTS
    assert DOMAIN_EVENTS.isdisjoint(
        {TelemetryEvent.REQUEST_COMPLETED, TelemetryEvent.REQUEST_FAILED}
    )
    assert set(ALLOWED_FIELDS) == members
    assert len(set(I5_DOMAIN_EVENTS)) == len(I5_DOMAIN_EVENTS) == 9


def test_the_allowlist_covers_every_event_with_the_documented_rows() -> None:
    """The closed vocabulary, its allowlist and the domain set cannot drift apart."""
    assert set(ALLOWED_FIELDS) == set(TelemetryEvent)
    assert DOMAIN_EVENTS == set(TelemetryEvent) - {
        TelemetryEvent.REQUEST_COMPLETED,
        TelemetryEvent.REQUEST_FAILED,
    }
    # A domain event carries the route template and the status; nothing that identifies the actor.
    assert ALLOWED_FIELDS[TelemetryEvent.ACCOUNT_REGISTERED] == {"route", "status_code"}
    # A failure event is the only one that adds the typed code.
    assert ALLOWED_FIELDS[TelemetryEvent.REQUEST_FAILED] == ALLOWED_FIELDS[
        TelemetryEvent.REQUEST_COMPLETED
    ] | {"error_code"}


def test_the_default_mode_writes_no_event_and_creates_no_telemetry_directory(
    tmp_path: Path,
) -> None:
    """`off` is the default: no sink, no file, no directory, and the request path is unchanged."""
    settings = _settings(tmp_path)
    assert settings.telemetry_mode is TelemetryMode.OFF
    application = create_app(settings)
    assert isinstance(application.state.telemetry_sink, NullSink)

    with _client(application) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/v1/auth/session").status_code == 401
        assert client.get("/missing").status_code == 404

    assert _event_files(tmp_path) == []
    assert not _telemetry_directory(tmp_path).exists()
    # The whole storage directory is untouched, not only the telemetry subdirectory, and the
    # database a session read would have needed was never created either.
    assert not (tmp_path / "private").exists()
    assert not (tmp_path / "db").exists()


def test_local_mode_writes_one_request_event_and_the_fixed_domain_events(
    tmp_path: Path, migrated_db_path: Path
) -> None:
    """Every request and every committed domain action writes exactly one allowlisted record."""
    application = create_app(
        _settings(tmp_path, database_path=migrated_db_path, telemetry_mode=TelemetryMode.LOCAL)
    )

    with _client(application) as client:
        view = _register(client)
        signed_in = _login(client)
        journey = _create_journey(client, _csrf(signed_in))
        _update_journey(client, _csrf(signed_in), journey)
        _logout(client, _csrf(signed_in))

    records = _records(tmp_path)
    assert [record["event"] for record in records] == [
        TelemetryEvent.ACCOUNT_REGISTERED.value,
        TelemetryEvent.REQUEST_COMPLETED.value,
        TelemetryEvent.SESSION_STARTED.value,
        TelemetryEvent.REQUEST_COMPLETED.value,
        TelemetryEvent.JOURNEY_CREATED.value,
        TelemetryEvent.REQUEST_COMPLETED.value,
        TelemetryEvent.JOURNEY_UPDATED.value,
        TelemetryEvent.REQUEST_COMPLETED.value,
        TelemetryEvent.SESSION_ENDED.value,
        TelemetryEvent.REQUEST_COMPLETED.value,
    ]

    for record in records:
        event = TelemetryEvent(str(record["event"]))
        allowed = REQUIRED_KEYS | ALLOWED_FIELDS[event]
        assert set(record) == allowed, event
        occurred_at = datetime.fromisoformat(str(record["occurred_at"]))
        assert occurred_at.utcoffset() == timedelta(0), event
        assert isinstance(record["request_id"], str) and record["request_id"]
    # Each file is named by the UTC day of every record it holds.
    for path in _event_files(tmp_path):
        day = date.fromisoformat(path.stem.removeprefix("events-"))
        for line in path.read_text(encoding="utf-8").splitlines():
            recorded = datetime.fromisoformat(str(json.loads(line)["occurred_at"]))
            assert recorded.date() == day, path.name

    # The domain events describe the action, its route template and the status it answered with.
    assert [
        (
            record["route"],
            record["status_code"],
            record.get("method"),
            record.get("duration_ms"),
            record.get("error_code"),
        )
        for record in records
        if record["event"] == TelemetryEvent.ACCOUNT_REGISTERED.value
    ] == [("/api/v1/auth/register", 201, None, None, None)]
    assert [
        (record["route"], record["status_code"])
        for record in records
        if record["event"] == TelemetryEvent.JOURNEY_UPDATED.value
    ] == [("/api/v1/journeys/{journey_id}", 200)]

    # One request event per request, each carrying its own method and matched template.
    request_events = _of_event(records, TelemetryEvent.REQUEST_COMPLETED)
    assert len(request_events) == 5
    assert [
        (record["method"], record["route"], record["status_code"]) for record in request_events
    ] == [
        ("POST", "/api/v1/auth/register", 201),
        ("POST", "/api/v1/auth/login", 200),
        ("POST", "/api/v1/journeys", 201),
        ("PATCH", "/api/v1/journeys/{journey_id}", 200),
        ("POST", "/api/v1/auth/logout", 200),
    ]
    assert set(request_events[0]) == REQUEST_EVENT_KEYS
    assert _of_event(records, TelemetryEvent.REQUEST_FAILED) == []
    # The account event reports the registration the client was answered with: same correlation.
    assert (
        request_events[0]["request_id"]
        == _of_event(records, TelemetryEvent.ACCOUNT_REGISTERED)[0]["request_id"]
    )
    assert view["owner_id"]


def test_no_synthetic_secret_or_personal_value_reaches_a_sink_file(
    tmp_path: Path, migrated_db_path: Path
) -> None:
    """A raw scan of every written byte finds none of the values the requests carried."""
    planted = _settings(
        tmp_path,
        database_path=migrated_db_path,
        telemetry_mode=TelemetryMode.LOCAL,
        llm_api_key=PLANTED_SECRET,
    )
    assert planted.llm_api_key.get_secret_value() == PLANTED_SECRET

    with _client(create_app(planted)) as client:
        view = _register(client)
        token = client.cookies.get(SESSION_COOKIE_NAME)
        csrf = _csrf(view)
        journey = _create_journey(client, csrf, title=JOURNEY_TITLE)
        _update_journey(client, csrf, journey, title=JOURNEY_TITLE)
        # The credential is also presented as a caller would present it, in headers and in a query.
        client.get(
            "/api/v1/journeys",
            headers={"Authorization": f"Bearer {PLANTED_SECRET}", "X-Api-Key": PLANTED_SECRET},
            params={"email": LEARNER_EMAIL, "key": PLANTED_SECRET},
        )

    text = _sink_text(tmp_path)
    # A positive control: the scan cannot pass because nothing was written.
    assert _of_event(_records(tmp_path), TelemetryEvent.JOURNEY_UPDATED)
    assert "request_completed" in text

    submitted = {
        "email": LEARNER_EMAIL,
        "password": LEARNER_PASSWORD,
        "provider key": PLANTED_SECRET,
        "csrf token": csrf,
        "session token": token,
        "journey title": JOURNEY_TITLE,
        "journey id": str(journey["journey_id"]),
        "owner id": str(view["owner_id"]),
    }
    for name, value in submitted.items():
        assert value, name
        assert value not in text, f"the sink carried the {name}"


def test_the_sink_records_the_route_template_and_never_the_raw_path_or_query(
    tmp_path: Path, migrated_db_path: Path
) -> None:
    """A path parameter and a query string are not recorded; the template and `<unmatched>` are."""
    application = create_app(
        _settings(tmp_path, database_path=migrated_db_path, telemetry_mode=TelemetryMode.LOCAL)
    )

    with _client(application) as client:
        _register(client)
        unknown = client.get(
            f"/api/v1/journeys/{UNKNOWN_JOURNEY}",
            params={"email": LEARNER_EMAIL, "marker": QUERY_MARKER},
        )
        missing = client.get(f"/{PATH_MARKER}")

    assert unknown.status_code == 404
    assert missing.status_code == 404
    failed = _of_event(_records(tmp_path), TelemetryEvent.REQUEST_FAILED)
    assert [record["route"] for record in failed] == [
        "/api/v1/journeys/{journey_id}",
        UNMATCHED_ROUTE,
    ]
    assert [record["error_code"] for record in failed] == [
        ErrorCode.NOT_FOUND.value,
        ErrorCode.NOT_FOUND.value,
    ]

    text = _sink_text(tmp_path)
    assert UNKNOWN_JOURNEY not in text
    assert PATH_MARKER not in text
    assert QUERY_MARKER not in text
    assert "email=" not in text
    assert "?marker" not in text
    assert "/api/v1/journeys/{journey_id}" in text


def test_a_failure_event_carries_the_typed_code_and_no_message_body_or_traceback(
    tmp_path: Path, migrated_db_path: Path
) -> None:
    """A 401, 404, 422 and the catch-all 500 each record their code and nothing else."""
    application = create_app(
        _settings(tmp_path, database_path=migrated_db_path, telemetry_mode=TelemetryMode.LOCAL)
    )

    @application.get("/probe/defect")
    def raise_unexpected_error() -> None:
        """Raise an exception no handler declares, as an engine defect would."""
        raise RuntimeError("boom-telemetry-detail")

    with _client(application, raise_server_exceptions=False) as client:
        unauthorized = client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL, "password": "wrong horse battery staple"},
        )
        not_found = client.get("/missing")
        rejected = client.post(
            "/api/v1/auth/register", json={"email": "not-an-email", "password": "short"}
        )
        defect = client.get("/probe/defect")

    assert [response.status_code for response in (unauthorized, not_found, rejected, defect)] == [
        401,
        404,
        422,
        500,
    ]
    failed = _of_event(_records(tmp_path), TelemetryEvent.REQUEST_FAILED)
    assert [(record["status_code"], record["error_code"]) for record in failed] == [
        (401, ErrorCode.UNAUTHENTICATED.value),
        (404, ErrorCode.NOT_FOUND.value),
        (422, ErrorCode.INVALID_DOCUMENT.value),
        (500, ErrorCode.INTERNAL.value),
    ]
    for record in failed:
        # Exactly the allowlisted key set: no message, detail, body, traceback or exception member.
        assert set(record) == FAILED_EVENT_KEYS
    # Exactly one failure event per failed request: the escaped exception is not recorded twice.
    assert len(failed) == 4

    text = _sink_text(tmp_path)
    for forbidden in (
        INTERNAL_MESSAGE,
        INVALID_REQUEST_MESSAGE,
        "Authentication is required.",
        "The requested record is not available.",
        "boom-telemetry-detail",
        "RuntimeError",
        "Traceback",
        "not-an-email",
        "short",
        "wrong horse battery staple",
    ):
        assert forbidden not in text, forbidden


def test_an_unknown_event_or_a_disallowed_field_is_refused_before_any_write(
    tmp_path: Path,
) -> None:
    """The record model refuses a value it cannot express, and no sink file appears.

    The refused payloads are submitted through `model_validate` with plain mappings, which is how a
    value that never passed the typed constructor would arrive, so the assertion covers the runtime
    guard rather than only the static signature.
    """
    occurred_at = datetime(2026, 12, 7, 9, 30, tzinfo=UTC)
    identity: dict[str, object] = {"occurred_at": occurred_at, "request_id": "probe-0001"}

    refused: list[dict[str, object]] = [
        # An event outside the closed vocabulary, under a name no enum member has.
        {**identity, "event": "unknown_event"},
        # A field the event's allowlist does not include: a success carries no error code, and a
        # domain event carries neither a method nor a duration.
        {**identity, "event": "request_completed", "error_code": ErrorCode.INTERNAL.value},
        {**identity, "event": "account_registered", "method": "POST"},
        {**identity, "event": "journey_created", "duration_ms": 12},
        # A free-text member the model does not define at all.
        {**identity, "event": "journey_created", "message": "free text"},
        # A naive instant has no UTC day, so it cannot name a file.
        {
            "event": "journey_created",
            "request_id": "probe-0001",
            "occurred_at": datetime(2026, 12, 7, 9, 30),
            "route": "/api/v1/journeys",
            "status_code": 201,
        },
    ]
    for payload in refused:
        with pytest.raises(ValidationError):
            TelemetryRecord.model_validate(payload)
    # The allowlisted failure code is accepted for `request_failed`, so the refusals above are not a
    # blanket rejection of every payload.
    accepted = TelemetryRecord.model_validate(
        {**identity, "event": "request_failed", "error_code": ErrorCode.INTERNAL.value}
    )
    assert accepted.error_code is ErrorCode.INTERNAL

    # The refusals happened at construction: nothing created the directory and no sink was asked.
    assert not _telemetry_directory(tmp_path).exists()
    assert _event_files(tmp_path) == []

    # The allowed shape is accepted and canonical, so the refusals above are not vacuous.
    record = TelemetryRecord(
        event=TelemetryEvent.ACCOUNT_REGISTERED,
        occurred_at=occurred_at,
        request_id="probe-0001",
        route="/api/v1/auth/register",
        status_code=201,
    )
    assert canonical_json(record) == (
        '{"event":"account_registered","occurred_at":"2026-12-07T09:30:00Z",'
        '"request_id":"probe-0001","route":"/api/v1/auth/register","status_code":201}'
    )
    with pytest.raises(ValidationError):
        # A frozen record cannot be mutated into a different event either.
        record.event = TelemetryEvent.REQUEST_FAILED


def test_purge_expired_removes_only_files_older_than_thirty_days(tmp_path: Path) -> None:
    """D-09's telemetry window is applied to the sink files and to nothing else."""
    directory = _telemetry_directory(tmp_path)
    directory.mkdir(parents=True)
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

    def _file(days_ago: int) -> Path:
        """Write one empty event file named for the UTC day `days_ago` before `now`."""
        day = (now - timedelta(days=days_ago)).date().isoformat()
        path = directory / f"events-{day}.jsonl"
        path.write_text("{}\n", encoding="utf-8")
        return path

    kept = [_file(0), _file(TELEMETRY_RETENTION_DAYS - 1), _file(TELEMETRY_RETENTION_DAYS)]
    expired = [_file(TELEMETRY_RETENTION_DAYS + 1), _file(90)]
    # A name this module did not write is left alone rather than guessed at or deleted.
    other = directory / "operator-notes.txt"
    other.write_text("kept by hand\n", encoding="utf-8")
    unparsable = directory / "events-not-a-date.jsonl"
    unparsable.write_text("{}\n", encoding="utf-8")

    removed = LocalJsonlSink(directory).purge_expired(now)

    assert set(removed) == set(expired)
    assert all(not path.exists() for path in expired)
    assert all(path.exists() for path in (*kept, other, unparsable))
    # The boundary is inside the window: exactly 30 days old is not "older than 30 days".
    assert (now - timedelta(days=TELEMETRY_RETENTION_DAYS)).date().isoformat() in kept[2].name
    with pytest.raises(ValueError):
        LocalJsonlSink(directory).purge_expired(datetime(2026, 12, 7))


def test_a_failing_sink_keeps_the_request_working_and_logs_only_a_fixed_warning(
    tmp_path: Path, migrated_db_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A sink `OSError` is reported once, with fixed text and no path or exception detail."""
    caplog.set_level(logging.INFO)
    application = create_app(
        _settings(tmp_path, database_path=migrated_db_path, telemetry_mode=TelemetryMode.LOCAL)
    )
    application.state.telemetry_sink = RaisingSink(str(tmp_path / "denied"))

    with _client(application) as client:
        healthy = client.get("/healthz")
        warnings_after_one_request = [
            record for record in caplog.records if record.name == TELEMETRY_LOGGER_NAME
        ]
        created = client.post(
            "/api/v1/auth/register", json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD}
        )

    assert healthy.status_code == 200
    assert created.status_code == 201
    assert created.json()["result"]["email"] == LEARNER_EMAIL

    warnings = [record for record in caplog.records if record.name == TELEMETRY_LOGGER_NAME]
    # One warning per event: the request event, then the account event and its request event.
    assert len(warnings_after_one_request) == 1
    assert len(warnings) == 3
    for record in warnings:
        assert record.levelno == logging.WARNING
        assert record.getMessage() == "telemetry_write_failed"
        assert record.exc_info is None
        text = _log_record_text(record)
        # The warning names the event and nothing else: no path, no exception text, no traceback.
        assert getattr(record, "event", None) in {event.value for event in TelemetryEvent}
        assert "denied" not in text
        assert str(tmp_path) not in text
        assert "cannot append" not in text
        assert "OSError" not in text
        assert "Traceback" not in text

    # The failing sink wrote nothing, and the local directory was never created.
    assert _event_files(tmp_path) == []
    assert not _telemetry_directory(tmp_path).exists()
