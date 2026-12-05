"""Reusable harness for I1 journey tests that drive the real application factory.

The module exists so a golden-journey test proves the deployed wiring instead of a harness. It
builds `create_app` over a caller-supplied SQLite file, enters the application lifespan (which
records the reviewed catalog the analysts read) and exposes the mounted authentication, journey,
input, analysis and review routes as small typed calls. It never overrides a dependency, never
writes a snapshot a route should have captured and never supplies an identifier the application
mints; its only database access is read-only inspection — the scoped record store for minted
records and one query for a record's stored versions — so a test can see what a run produced.

Three contracts hold here.

**Routes only.** Every mutation goes through the HTTP surface: registration, sign-in, journey
create, input save, analysis start and gap review. The helpers add only the headers the contract
requires — the session's CSRF token on unsafe requests and a caller-chosen `Idempotency-Key` —
and they never retry a refusal.

**Typed documents.** JSON is narrowed once, here, so a test reads fields instead of decoding
`Any`. A document that is not the shape this module promises is a harness defect and raises
`RuntimeError` with the response's status and safe text, never a bare `KeyError`.

**Offline and synthetic.** Nothing in this module opens a socket, reads a clock into a hash or
touches a real person's data. Settings pin fixture mode, telemetry off and the `test`
environment, so the dev-only fixture routes stay unmounted.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select

from roleward.adapters.persistence.sqlite.engine import connection_scope
from roleward.adapters.persistence.sqlite.metadata import RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordType, StoredRecord

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: Environment the journey application reports. `test` is not `dev`, so no fixture route is
#: mounted and the journey proves the analysis, input and review routes are unconditional.
TEST_ENVIRONMENT: Final[str] = "test"

#: Media type every JSON submission declares; the routes refuse anything else before the body.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Filesystem root of the frozen evaluation content, resolved from this module
#: (`backend/tests/i1_test_support.py` -> repository root -> `evaluations/`).
EVALUATIONS_ROOT: Final[Path] = Path(__file__).resolve().parents[2] / "evaluations"

#: Directory, relative to the evaluations root, that holds the reviewer-only gold labels.
ANNOTATIONS_DIRECTORY: Final[str] = "annotations"

#: A scenario directory name and an annotation file name, so no caller can read outside the tree.
SCENARIO_NAME_PATTERN: Final[str] = r"^[a-z0-9][a-z0-9-]*$"
ANNOTATION_NAME_PATTERN: Final[str] = r"^[a-z0-9][a-z0-9-]*\.json$"

#: Attempts one status poll makes before it reports that the run never reached `complete`.
DEFAULT_POLL_ATTEMPTS: Final[int] = 100

#: Delay between two status polls, in seconds. A scripted analysis finishes inside one request, so
#: the first poll answers; the pause only bounds a run that is genuinely still working.
POLL_INTERVAL_SECONDS: Final[float] = 0.05


@dataclass(frozen=True, slots=True)
class Session:
    """One authenticated principal as the session view reports it.

    Attributes:
        owner_id: `owner:<uuid7>` identifier the session resolved.
        csrf_token: Token the session's unsafe requests must present.
    """

    owner_id: str
    csrf_token: str


@dataclass(frozen=True, slots=True)
class Harness:
    """One real application, the client driving it and the engine it serves.

    Attributes:
        client: Signed-capable client whose cookie jar follows the documented session rules.
        engine: The application's own engine, used only to read what the routes wrote.
        app: The application under test.
    """

    client: httpx.Client
    engine: Engine
    app: FastAPI


@dataclass(frozen=True, slots=True)
class Started:
    """One committed analysis start, as its receipt envelope reports it.

    Attributes:
        operation: Registered operation that produced the run, for example `analyse_job`.
        run_id: Durable analysis run identifier the status and detail routes address.
        status: Envelope status; a successful start always reports `complete`.
        receipt: The typed receipt naming the pinned input and whether this was a replay.
    """

    operation: str
    run_id: str
    status: str
    receipt: dict[str, object]


def settings_for(database_path: Path) -> Settings:
    """Build fixture-mode settings that point one application at one test database.

    Args:
        database_path: SQLite file the application should use; normally a migrated fixture copy.

    Returns:
        Validated settings with the scripted gateway, telemetry off and the `test` environment.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its pinned stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


@contextmanager
def serve(database_path: Path) -> Generator[Harness]:
    """Serve one real application over one database file and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. Entering the context runs the lifespan, so the reviewed catalog is recorded
        before the first request; leaving it disposes the engine and releases the file handle.
    """
    application = create_app(settings_for(database_path))
    with TestClient(application, base_url=BASE_URL) as raw_client:
        yield Harness(
            client=cast("httpx.Client", raw_client),
            engine=cast("Engine", application.state.engine),
            app=application,
        )


def scope_of(session: Session, journey_id: str) -> Scope:
    """Build the owner-and-journey scope the session and the path prove.

    Args:
        session: Authenticated principal.
        journey_id: Journey the route path named.

    Returns:
        The scope a scoped store read filters on. It is used for inspection only; the application
        derives its own scope from the same two values.
    """
    return Scope(owner_id=session.owner_id, journey_id=journey_id)


def register(client: httpx.Client, *, email: str, password: str) -> Session:
    """Register one synthetic account and return the session it received.

    Args:
        client: Client whose cookie jar receives the session cookie.
        email: Synthetic address to register.
        password: Synthetic password; it is never trimmed by the route.

    Returns:
        The owner and CSRF token of the issued session.

    Raises:
        RuntimeError: If the route refused the registration.
    """
    response = client.post("/api/v1/auth/register", json={"email": email, "password": password})
    _require(response, 201, "register")
    return _session_of(result_of(response))


def sign_in(client: httpx.Client, *, email: str, password: str) -> Session:
    """Sign in one registered account and return the fresh session it opened.

    Args:
        client: Client whose cookie jar receives the new session cookie.
        email: Registered synthetic address.
        password: Password the account was registered with.

    Returns:
        The owner and CSRF token of the new session.

    Raises:
        RuntimeError: If the route refused the sign-in.
    """
    response = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    _require(response, 200, "sign in")
    return _session_of(result_of(response))


def create_journey(
    client: httpx.Client, session: Session, *, form: Mapping[str, object], key: str
) -> str:
    """Create one journey through the real route.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request must present.
        form: Validated journey form the route accepts.
        key: `Idempotency-Key` value for the create.

    Returns:
        The created `journey:<uuid7>` identifier.

    Raises:
        RuntimeError: If the route refused the create.
    """
    response = client.post(
        "/api/v1/journeys",
        json=dict(form),
        headers=_headers(session, key),
    )
    _require(response, 201, "create journey")
    return as_text(result_of(response)["journey_id"])


def submit_text(
    client: httpx.Client,
    session: Session,
    journey_id: str,
    *,
    key: str,
    kind: str,
    title: str,
    applicability: str,
    text: str,
) -> str:
    """Save one pasted text through the mounted input route.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request must present.
        journey_id: Journey the input belongs to.
        key: `Idempotency-Key` value for the save.
        kind: Documented source kind the snapshot records, for example `job_text`.
        title: Display title the snapshot records.
        applicability: What the content applies to.
        text: Exact text to store.

    Returns:
        The application-issued `source:<uuid7>` identifier of the committed snapshot.

    Raises:
        RuntimeError: If the route refused the save, or its document carries no identifier.
    """
    response = client.post(
        inputs_path(journey_id),
        json={"kind": kind, "title": title, "applicability": applicability, "text": text},
        headers=_headers(session, key),
    )
    _require(response, 201, "save input")
    return as_text(result_of(response)["source_id"])


def start_analysis(
    client: httpx.Client,
    session: Session,
    journey_id: str,
    *,
    key: str,
    body: Mapping[str, object],
) -> Started:
    """Start one analysis through the mounted start route.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request must present.
        journey_id: Journey the analysis belongs to.
        key: `Idempotency-Key` value for the start.
        body: Typed start document: a snapshot start or a two-run gap start.

    Returns:
        The operation, durable run and receipt the start committed.

    Raises:
        RuntimeError: If the route refused the start.
    """
    response = client.post(
        analyses_path(journey_id),
        json=dict(body),
        headers=_headers(session, key),
    )
    _require(response, 201, "start analysis")
    envelope = as_object(response.json())
    return Started(
        operation=as_text(envelope["operation"]),
        run_id=as_text(envelope["run_id"]),
        status=as_text(envelope["status"]),
        receipt=as_object(envelope["result"]),
    )


def await_completion(
    client: httpx.Client,
    session: Session,
    journey_id: str,
    run_id: str,
    *,
    attempts: int = DEFAULT_POLL_ATTEMPTS,
) -> dict[str, object]:
    """Poll one run's status until it reports `complete`.

    Args:
        client: Signed-in client.
        session: Session the status read presents.
        journey_id: Journey the run belongs to.
        run_id: Run to poll.
        attempts: Polls to make before giving up.

    Returns:
        The completed run's status document.

    Raises:
        RuntimeError: If the status route refused a read, or the run never completed.
    """
    document: dict[str, object] = {}
    for attempt in range(attempts):
        response = client.get(status_path(journey_id, run_id), headers=_read_headers(session))
        _require(response, 200, "read analysis status")
        document = result_of(response)
        if as_text(document["status"]) == "complete":
            return document
        # A run can still be pinned while the worker thread finishes; wait a bounded interval.
        if attempt + 1 < attempts:
            time.sleep(POLL_INTERVAL_SECONDS)
    raise RuntimeError(f"run {run_id} never completed; last status was {document.get('status')!r}")


def read_requirements(
    client: httpx.Client, session: Session, journey_id: str, run_id: str
) -> dict[str, object]:
    """Read one job run's committed requirements detail.

    Args:
        client: Signed-in client.
        session: Session the read presents.
        journey_id: Journey the run belongs to.
        run_id: Completed job run to read.

    Returns:
        The stored analysis document.

    Raises:
        RuntimeError: If the route refused the read.
    """
    response = client.get(requirements_path(journey_id, run_id), headers=_read_headers(session))
    _require(response, 200, "read requirements")
    return result_of(response)


def read_gaps(
    client: httpx.Client, session: Session, journey_id: str, run_id: str
) -> dict[str, object]:
    """Read one gap run's committed findings document.

    Args:
        client: Signed-in client.
        session: Session the read presents.
        journey_id: Journey the run belongs to.
        run_id: Completed gap run to read.

    Returns:
        The stored gap analysis.

    Raises:
        RuntimeError: If the route refused the read.
    """
    response = client.get(gaps_path(journey_id, run_id), headers=_read_headers(session))
    _require(response, 200, "read gaps")
    return result_of(response)


def read_gap_review(
    client: httpx.Client, session: Session, journey_id: str, gap_id: str
) -> dict[str, object]:
    """Read the current reviewed version of one gap analysis.

    Args:
        client: Signed-in client.
        session: Session the read presents.
        journey_id: Journey the analysis belongs to.
        gap_id: Minted `gap:<uuid7>` identifier.

    Returns:
        The review read document with its record version and profile reference.

    Raises:
        RuntimeError: If the route refused the read.
    """
    response = client.get(review_read_path(journey_id, gap_id), headers=_read_headers(session))
    _require(response, 200, "read gap review")
    return result_of(response)


def review_gap(
    client: httpx.Client,
    session: Session,
    journey_id: str,
    *,
    key: str,
    body: Mapping[str, object],
) -> dict[str, object]:
    """Apply one learner decision through the mounted review route.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the unsafe request must present.
        journey_id: Journey the analysis belongs to.
        key: `Idempotency-Key` value for the decision.
        body: Validated review document.

    Returns:
        The committed review result: the reviewed analysis and profile versions.

    Raises:
        RuntimeError: If the route refused the decision.
    """
    response = client.put(
        review_path(journey_id),
        json=dict(body),
        headers=_headers(session, key),
    )
    _require(response, 200, "review gap")
    return result_of(response)


def minted_records(
    engine: Engine, scope: Scope, record_type: RecordType
) -> tuple[StoredRecord[StrictModel], ...]:
    """List the current versions of one record type through the scoped store.

    Args:
        engine: The application's engine.
        scope: Owner and journey the test may inspect.
        record_type: Record type to list, for example `RecordType.REQUIREMENT`.

    Returns:
        The stored rows, decoded to their contract models, in the store's deterministic order.
    """
    return SqliteRecordStore(engine).list(scope, record_type)


def stored_versions(engine: Engine, record_id: str) -> tuple[int, ...]:
    """Return every stored version number of one record, oldest first.

    Args:
        engine: The application's engine.
        record_id: Record to inspect.

    Returns:
        The version numbers the `records` table holds for that identifier. An empty tuple means
        the identifier was never written.
    """
    with connection_scope(engine) as connection:
        rows = connection.execute(
            select(RECORDS.c.version).where(RECORDS.c.record_id == record_id)
        ).scalars()
        return tuple(sorted(rows))


def read_gold_annotation(scenario_id: str, name: str) -> dict[str, object]:
    """Read one reviewer-only gold annotation document as an expectation.

    Args:
        scenario_id: Scenario directory name under `evaluations/annotations/`.
        name: Annotation file name, for example `requirements.json`.

    Returns:
        The parsed annotation object. The file is read for comparison only: nothing here loads it
        through the application, writes it back or lets runtime code see it.

    Raises:
        RuntimeError: If either name could escape the annotation tree, the file is absent, or its
            top-level value is not an object.
    """
    if not re.fullmatch(SCENARIO_NAME_PATTERN, scenario_id):
        raise RuntimeError(f"{scenario_id!r} is not a scenario directory name")
    if not re.fullmatch(ANNOTATION_NAME_PATTERN, name):
        raise RuntimeError(f"{name!r} is not an annotation file name")
    path = EVALUATIONS_ROOT / ANNOTATIONS_DIRECTORY / scenario_id / name
    parsed: object = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise RuntimeError(f"annotation {path.name} is not a JSON object")
    return cast("dict[str, object]", parsed)


def as_object(value: object) -> dict[str, object]:
    """Narrow one JSON value to an object.

    Args:
        value: Value read from a response or a document.

    Returns:
        The value as a JSON object.

    Raises:
        RuntimeError: If the value is not an object.
    """
    if not isinstance(value, dict):
        raise RuntimeError(f"expected a JSON object, received {type(value).__name__}")
    return cast("dict[str, object]", value)


def as_items(value: object) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Value read from a response or a document.

    Returns:
        The value as a list.

    Raises:
        RuntimeError: If the value is not an array.
    """
    if not isinstance(value, list):
        raise RuntimeError(f"expected a JSON array, received {type(value).__name__}")
    return cast("list[object]", value)


def as_text(value: object) -> str:
    """Narrow one JSON value to a string.

    Args:
        value: Value read from a response or a document.

    Returns:
        The value as text.

    Raises:
        RuntimeError: If the value is not a string.
    """
    if not isinstance(value, str):
        raise RuntimeError(f"expected a JSON string, received {type(value).__name__}")
    return value


def as_int(value: object) -> int:
    """Narrow one JSON value to an integer, refusing booleans.

    Args:
        value: Value read from a response or a document.

    Returns:
        The value as an integer.

    Raises:
        RuntimeError: If the value is a boolean or not an integer.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise RuntimeError(f"expected a JSON integer, received {type(value).__name__}")
    return value


def result_of(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one success envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result object.

    Raises:
        RuntimeError: If the body is not an object with an object `result`.
    """
    return as_object(as_object(response.json())["result"])


def analyses_path(journey_id: str) -> str:
    """Return the collection path of one journey's analyses.

    Args:
        journey_id: Journey identifier.

    Returns:
        The request path without a trailing slash, so no redirect is answered.
    """
    return f"/api/v1/journeys/{journey_id}/analyses"


def status_path(journey_id: str, run_id: str) -> str:
    """Return one analysis run's persisted status path.

    Args:
        journey_id: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{analyses_path(journey_id)}/{run_id}/status"


def requirements_path(journey_id: str, run_id: str) -> str:
    """Return one job run's requirements detail path.

    Args:
        journey_id: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{analyses_path(journey_id)}/{run_id}/requirements"


def gaps_path(journey_id: str, run_id: str) -> str:
    """Return one gap run's findings path.

    Args:
        journey_id: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{analyses_path(journey_id)}/{run_id}/gaps"


def inputs_path(journey_id: str) -> str:
    """Return one journey's input collection path.

    Args:
        journey_id: Journey identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey_id}/inputs"


def review_path(journey_id: str) -> str:
    """Return one journey's gap-review decision path.

    Args:
        journey_id: Journey identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey_id}/gap-review"


def review_read_path(journey_id: str, gap_id: str) -> str:
    """Return one reviewed analysis's read path.

    Args:
        journey_id: Journey identifier.
        gap_id: Gap analysis identifier.

    Returns:
        The request path.
    """
    return f"{review_path(journey_id)}/{gap_id}"


def _headers(session: Session, key: str) -> dict[str, str]:
    """Build the headers one JSON write request presents.

    Args:
        session: Session supplying the CSRF token.
        key: `Idempotency-Key` value for the unsafe request.

    Returns:
        The declared media type, the replay key and the session's CSRF token.
    """
    return {
        "Content-Type": JSON_MEDIA_TYPE,
        "Idempotency-Key": key,
        CSRF_HEADER_NAME: session.csrf_token,
    }


def _read_headers(session: Session) -> dict[str, str]:
    """Build the headers one read request presents.

    Args:
        session: Session supplying the CSRF token.

    Returns:
        Only the session's CSRF token; a read names no media type and no replay key.
    """
    return {CSRF_HEADER_NAME: session.csrf_token}


def _session_of(document: Mapping[str, object]) -> Session:
    """Read the owner and CSRF token out of one session view.

    Args:
        document: The session view a success envelope carried.

    Returns:
        The typed session.

    Raises:
        RuntimeError: If either member is missing or not text.
    """
    return Session(
        owner_id=as_text(document["owner_id"]), csrf_token=as_text(document["csrf_token"])
    )


def _require(response: httpx.Response, expected: int, action: str) -> None:
    """Require one response to carry the expected status.

    Args:
        response: Response to check.
        expected: Status code the contract documents for the call.
        action: Short description used in the failure message.

    Raises:
        RuntimeError: If the response carries another status. The message repeats the safe failure
            envelope the route returned, which never carries private text.
    """
    if response.status_code != expected:
        raise RuntimeError(f"{action} answered {response.status_code}: {response.text}")
