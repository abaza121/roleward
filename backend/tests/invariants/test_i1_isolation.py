"""Two-actor isolation over every I1 retrieval boundary the milestone published (I1.35).

Two synthetic accounts are registered and signed in through the real authentication routes, each
creates its own journey through the real journey route, and actor A builds a complete I1 journey
through the mounted application: a job input, a CV input and a PDF preview confirmed into a third
input, the job and candidate analyst runs, the gap run over those two completed runs, a confirmed
gap review, and a read of every result. Actor B is the stranger: signed in, its own journey, and no
identifier A holds. Every probe below sends one of A's identifiers as B and requires the response to
be byte-identical — status, body and headers — to the same request for a well-formed identifier that
nothing holds, so the boundary discloses no existence oracle.

Boundaries covered, one case each:

* **input documents** — create, read, list, PDF preview, and the explicit confirmation of a preview;
* **captured source snapshots and their lineage** — the published list/read route and the scoped
  record store, including the lineage stored beside a confirmed preview;
* **analysis runs** — a job and a candidate start over a foreign snapshot, a gap start with a
  foreign job run and with a foreign candidate run, the persisted status of each of the three runs,
  the requirements detail and the gap findings read of every run kind, and the cross case where a
  request names both a foreign journey and a foreign run;
* **minted records** — every `Requirement`, `CompetencyClaim` and `GapAnalysis` the gap read
  published, read directly through the scoped store; the published reads that address them are the
  run-addressed requirements and gaps reads, because no route addresses a requirement or claim by
  its own identifier;
* **gap review** — `GET /gap-review/{gap_id}` and `PUT /gap-review` on a foreign analysis, a foreign
  profile identifier, and the cross case naming both;
* **the review decision** — the reviewed analysis version and the reviewed `CandidateProfileVersion`
  with its embedded correction, at the store level and through the review read.

Every denial is also a write assertion: the record, journal, run, checkpoint and idempotency row
counts, and the stored version count of every identifier A holds, must be unchanged afterwards. Each
case then has A read the same identifiers again and compares the body with the read taken before the
denial, so the test proves a scope filter and not a broken route.

The suite is deterministic and offline: the database is a copy of the migrated session template, the
texts are the frozen synthetic `backend-01` scenario, the model is the committed scripted gateway,
telemetry is off and the autouse network guard stays in force. A module-scoped log capture retains
every structured `roleward` record written while the harness is built and while B is refused; no
record may carry job, CV or PDF text, the reviewed rationale or the learner's note, and no single
record may enumerate the actor's identifier list.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final, Literal, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, read_transaction
from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME, SESSION_COOKIE_NAME
from roleward.api.middleware import REQUEST_ID_HEADER
from roleward.api.routes.i1_inputs import AUDIT_LOGGER_NAME
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.gap_analysis import GapAnalysis
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    NotFoundFailure,
    RecordType,
    StoredRecord,
    canonical_json_bytes,
)

#: Environment the walkthrough application reports; `test` is not `dev`, so no fixture route mounts.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: Two synthetic addresses; `example.test` is reserved, unroutable and never a real person.
ACTOR_A_EMAIL: Final[str] = "isolation-a@example.test"
ACTOR_B_EMAIL: Final[str] = "isolation-b@example.test"

#: Synthetic password; it is never trimmed, so the shortest policy-clearing passphrase is used.
PASSWORD: Final[str] = "correct horse battery staple"

#: The frozen synthetic scenario whose job and CV texts the committed scripted responses quote.
SCENARIO: Final[str] = "backend-01"

#: Documented source kinds and descriptive fields one submission records.
JOB_KIND: Final[str] = "job_text"
CANDIDATE_KIND: Final[str] = "candidate_text"
JOB_TITLE: Final[str] = "Synthetic backend advert"
CV_TITLE: Final[str] = "Synthetic CV"
PDF_TITLE: Final[str] = "Synthetic PDF intake"
APPLICABILITY: Final[str] = "synthetic fixture analysis"

#: The committed synthetic PDF the preview port approves, read as bytes by the preview probe.
PDF_FIXTURE: Final[Path] = Path(__file__).resolve().parents[1] / "fixtures" / "i1_preview.pdf"

#: Name of the request header two compared responses pin to one value.
PROBE_REQUEST_ID: Final[str] = "i1-isolation-scope-probe"

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
JOURNEY_A_KEY: Final[str] = "isolation-journey-a-0001"
JOURNEY_B_KEY: Final[str] = "isolation-journey-b-0001"
JOB_INPUT_KEY: Final[str] = "isolation-job-input-0001"
CV_INPUT_KEY: Final[str] = "isolation-cv-input-0001"
PDF_CONFIRM_KEY: Final[str] = "isolation-pdf-confirm-0001"
JOB_ANALYSIS_KEY: Final[str] = "isolation-job-analysis-0001"
CANDIDATE_ANALYSIS_KEY: Final[str] = "isolation-candidate-analysis-0001"
GAP_ANALYSIS_KEY: Final[str] = "isolation-gap-analysis-0001"
REVIEW_KEY: Final[str] = "isolation-review-0001"

#: The reviewed profile identifier a client mints before the first review exists (I1.33).
REVIEWED_PROFILE: Final[str] = "profile:0190f3a0-0000-7000-8000-000000000901"

#: The learner's own review note; synthetic, short and never logged.
REVIEW_NOTE: Final[str] = "Synthetic review note."

#: The learner's decision instant; fixed so the reviewed payload is deterministic.
REVIEWED_AT: Final[str] = "2026-12-06T10:00:00Z"

#: Well-formed identifiers that nothing holds, one per identifier family. They match the D-04
#: grammar exactly, so a refusal cannot be explained by a malformed path or body value.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000f1"
UNKNOWN_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000f2"
UNKNOWN_RUN: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000f3"
UNKNOWN_GAP: Final[str] = "gap:0190f3a0-0000-7000-8000-0000000000f4"
UNKNOWN_PROFILE: Final[str] = "profile:0190f3a0-0000-7000-8000-0000000000f5"
UNKNOWN_REQUIREMENT: Final[str] = "requirement:0190f3a0-0000-7000-8000-0000000000f6"
UNKNOWN_CLAIM: Final[str] = "claim:0190f3a0-0000-7000-8000-0000000000f7"

#: Closed error codes the two refusal shapes carry. A scope miss is the one `NOT_FOUND`; a review
#: stated against an analysis version the caller's scope does not hold is the documented
#: `STALE_VERSION` with stored version zero, exactly what an unknown identifier produces.
NOT_FOUND: Final[str] = "NOT_FOUND"
STALE_VERSION: Final[str] = "STALE_VERSION"

#: Rejection text a fixed stale review carries: the caller's expected version and stored zero.
STALE_DETAILS: Final[Mapping[str, object]] = {"expected_version": 1, "actual_version": 0}

#: Distinctive synthetic fragments of the three inputs and of the reviewed analysis. They are
#: asserted present in A's own reads (a positive control) and absent from every refusal body and
#: every structured log record.
JOB_FRAGMENT: Final[str] = "Meridian Harbour Systems - training operations software"
CV_FRAGMENT: Final[str] = "Lantern Field Interactive"
PDF_FRAGMENT: Final[str] = "Synthetic candidate summary: fixture data only."
RATIONALE_FRAGMENT: Final[str] = (
    "The only claims about rest-resource-modelling are the learner's own"
)
CONTENT_FRAGMENTS: Final[tuple[str, ...]] = (
    JOB_FRAGMENT,
    CV_FRAGMENT,
    PDF_FRAGMENT,
    RATIONALE_FRAGMENT,
    REVIEW_NOTE,
)

#: Tables whose row counts prove a refused request wrote nothing at all.
COUNTED_TABLES: Final[tuple[Table, ...]] = (
    RECORDS,
    EVENTS,
    JOURNEYS,
    OPERATION_RUNS,
    OPERATION_RUN_CHECKPOINTS,
    IDEMPOTENCY_KEYS,
)

#: Standard `LogRecord` attributes; every other attribute is a structured field the record carries.
LOG_RECORD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "taskName",
        "message",
        "asctime",
    }
)


class RecordingHandler(logging.Handler):
    """Capture every structured `roleward` record written while this module's harness is alive.

    The audit logger turns propagation off when it installs a handler of its own, so this handler
    is attached both to the root logger and to the audit logger. A record that reaches both is
    stored once, by identity.

    Attributes:
        records: Captured records in emission order, without duplicates.
    """

    def __init__(self) -> None:
        """Build a capture handler that admits `INFO` and above."""
        super().__init__(level=logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Store one `roleward` record once.

        Args:
            record: Record the logging framework is delivering.
        """
        if not record.name.startswith("roleward"):
            return
        if any(existing is record for existing in self.records):
            return
        self.records.append(record)


@dataclass(frozen=True, slots=True)
class Actor:
    """One signed-in synthetic principal and the journey its own session created.

    Attributes:
        email: Synthetic `example.test` address.
        owner_id: Principal the session was issued for.
        session_token: Raw session cookie value; a client replays it explicitly so both actors can
            use one connection.
        csrf_token: Token the actor's unsafe requests must echo.
        journey: `journey:<uuid7>` identifier its create committed.
    """

    email: str
    owner_id: str
    session_token: str
    csrf_token: str
    journey: str


@dataclass(frozen=True, slots=True)
class Actors:
    """The two actors, actor A's complete I1 material and the evidence collected by the probes.

    Attributes:
        client: Client driving the real application; both sessions are replayed through it.
        engine: The application's engine, used only for the scoped store-level reads and counts.
        a: Actor A, whose material every denial addresses.
        b: Actor B, the stranger.
        pdf_bytes: The committed synthetic PDF the preview probe uploads.
        preview: The non-authoritative preview result the confirmation body repeats.
        job_source: Captured job snapshot A ingested.
        cv_source: Captured CV snapshot A ingested.
        confirmed_source: Snapshot A stored by confirming the PDF preview, with its lineage.
        job_run: Completed job analysis run.
        candidate_run: Completed candidate analysis run.
        gaps_run: Completed gap analysis run.
        review_run: Run the confirmed gap review recorded.
        requirement_ids: Every minted `Requirement` identifier the gap read published.
        claim_ids: Every minted `CompetencyClaim` identifier the gap read published.
        gap_ids: Every minted `GapAnalysis` identifier the gap read published.
        identifiers: Every identifier A owns, used by the write and log assertions.
        minted: The requirement, claim, gap and profile identifiers, checked per log record.
        refusals: `(case, response body)` pairs collected by the denial helper.
    """

    client: httpx.Client
    engine: Engine
    a: Actor
    b: Actor
    pdf_bytes: bytes
    preview: dict[str, object]
    job_source: str
    cv_source: str
    confirmed_source: str
    job_run: str
    candidate_run: str
    gaps_run: str
    review_run: str
    requirement_ids: tuple[str, ...]
    claim_ids: tuple[str, ...]
    gap_ids: tuple[str, ...]
    identifiers: tuple[str, ...]
    minted: tuple[str, ...]
    refusals: list[tuple[str, str]] = field(default_factory=list[tuple[str, str]])


@dataclass(frozen=True, slots=True)
class Denial:
    """One foreign-vs-unknown comparison plus the proof that A's own access still works.

    Attributes:
        name: Short case name used in assertion messages.
        boundary: One sentence naming the published boundary this case covers.
        foreign: Sends the request naming an identifier A owns.
        unknown: Sends the same request naming a well-formed identifier nothing holds.
        own_read: Reads the same material as A, before and after the denial.
        code: Closed error code both responses must carry.
        details: Details mapping both responses must carry.
        supplied: Identifiers of A that the foreign request itself names, so a refusal log that
            echoes the caller's own request target is not counted as a leak.
    """

    name: str
    boundary: str
    foreign: Callable[[], httpx.Response]
    unknown: Callable[[], httpx.Response]
    own_read: Callable[[], httpx.Response]
    code: str
    details: Mapping[str, object]
    supplied: frozenset[str]


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point one application at the test database.

    Args:
        database_path: Migrated SQLite file this module's application serves.

    Returns:
        Validated settings with telemetry off, so the run leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


@pytest.fixture(scope="module")
def capture() -> Iterator[RecordingHandler]:
    """Retain every structured `roleward` record written while the module's harness runs.

    Yields:
        The capture handler. The root and audit levels are raised to `INFO` for the module and
        restored afterwards, so a deployment's own configuration is left exactly as it was.
    """
    handler = RecordingHandler()
    root = logging.getLogger()
    audit = logging.getLogger(AUDIT_LOGGER_NAME)
    root_level = root.level
    audit_level = audit.level
    audit_propagation = audit.propagate
    root.setLevel(logging.INFO)
    audit.setLevel(logging.INFO)
    audit.propagate = True
    root.addHandler(handler)
    audit.addHandler(handler)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        audit.removeHandler(handler)
        root.setLevel(root_level)
        audit.setLevel(audit_level)
        audit.propagate = audit_propagation


@pytest.fixture(scope="module")
def database(migrated_database_template: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy the session's migrated template into this module's private temporary directory.

    Args:
        migrated_database_template: Template the session built with `alembic upgrade head`.
        tmp_path_factory: Session-scoped factory for the module's directory.

    Returns:
        Path to the migrated file the module's application serves. It is a real file with WAL, the
        busy timeout and foreign keys, never an in-memory or shared database.
    """
    directory = tmp_path_factory.mktemp("i1-isolation")
    path = directory / "i1-isolation.sqlite3"
    shutil.copyfile(migrated_database_template, path)
    return path


@pytest.fixture(scope="module")
def actors(database: Path, capture: RecordingHandler) -> Iterator[Actors]:
    """Serve the real application and build both actors' material through the real routes.

    Args:
        database: This module's migrated database file.
        capture: Log capture installed before the application is built, so start-up and request
            records are retained.

    Yields:
        The two actors and A's complete I1 material. The context manager runs the application
        lifespan, so the SQLite file handle is released when the module finishes.
    """
    application = create_app(_settings(database))
    with TestClient(application, base_url=BASE_URL) as raw_client:
        # Starlette types `TestClient` against `httpx2`, which this project does not install; the
        # cast restores the base its response members come from, as the other API tests do.
        client = cast("httpx.Client", raw_client)
        engine = cast("Engine", application.state.engine)
        yield _build_actors(client, engine)


def _build_actors(client: httpx.Client, engine: Engine) -> Actors:
    """Register, sign in and build actor A's complete I1 journey through the real routes.

    Args:
        client: Client driving the real application.
        engine: The application's engine.

    Returns:
        Both actors, A's inputs and runs, the identifiers the gap read published and the bytes the
        preview probe uploads.

    Raises:
        AssertionError: If any real route refuses the setup request. The receipt then names the
            route and the response, which is a harness defect rather than a boundary result.
    """
    actor_a = _create_actor(client, ACTOR_A_EMAIL, JOURNEY_A_KEY)
    actor_b = _create_actor(client, ACTOR_B_EMAIL, JOURNEY_B_KEY)
    scenario = load_scenario(SCENARIO)
    job_text = scenario.job_text
    cv_text = scenario.candidate_text
    assert job_text is not None, f"{SCENARIO} must carry a job text"
    assert cv_text is not None, f"{SCENARIO} must carry a candidate text"

    job = _send(
        client,
        actor_a,
        "POST",
        _inputs_path(actor_a.journey),
        {
            "kind": JOB_KIND,
            "title": JOB_TITLE,
            "applicability": APPLICABILITY,
            "text": job_text,
        },
        JOB_INPUT_KEY,
    )
    assert job.status_code == 201, job.text
    job_source = _text(_result(job)["source_id"])

    cv = _send(
        client,
        actor_a,
        "POST",
        _inputs_path(actor_a.journey),
        {
            "kind": CANDIDATE_KIND,
            "title": CV_TITLE,
            "applicability": APPLICABILITY,
            "text": cv_text,
        },
        CV_INPUT_KEY,
    )
    assert cv.status_code == 201, cv.text
    cv_source = _text(_result(cv)["source_id"])

    pdf_bytes = PDF_FIXTURE.read_bytes()
    preview = _post_preview(client, actor_a, actor_a.journey)
    preview_document = _result(preview)
    confirmed = _send(
        client,
        actor_a,
        "POST",
        _inputs_path(actor_a.journey),
        _confirmation_body(preview_document),
        PDF_CONFIRM_KEY,
    )
    assert confirmed.status_code == 201, confirmed.text
    confirmed_source = _text(_result(confirmed)["source_id"])

    job_started = _send(
        client,
        actor_a,
        "POST",
        _analyses_path(actor_a.journey),
        {"kind": "job", "source_id": job_source},
        JOB_ANALYSIS_KEY,
    )
    assert job_started.status_code == 201, job_started.text
    job_run = _text(_json(job_started)["run_id"])
    _require_complete(client, actor_a, _status_path(actor_a.journey, job_run))

    candidate_started = _send(
        client,
        actor_a,
        "POST",
        _analyses_path(actor_a.journey),
        {"kind": "candidate", "source_id": cv_source},
        CANDIDATE_ANALYSIS_KEY,
    )
    assert candidate_started.status_code == 201, candidate_started.text
    candidate_run = _text(_json(candidate_started)["run_id"])
    _require_complete(client, actor_a, _status_path(actor_a.journey, candidate_run))

    gaps_started = _send(
        client,
        actor_a,
        "POST",
        _analyses_path(actor_a.journey),
        {"kind": "gaps", "job_run_id": job_run, "candidate_run_id": candidate_run},
        GAP_ANALYSIS_KEY,
    )
    assert gaps_started.status_code == 201, gaps_started.text
    gaps_run = _text(_json(gaps_started)["run_id"])
    _require_complete(client, actor_a, _status_path(actor_a.journey, gaps_run))

    gaps = _get(client, actor_a, _gaps_path(actor_a.journey, gaps_run))
    assert gaps.status_code == 200, gaps.text
    findings = [_object(item) for item in _items(_result(gaps)["findings"])]
    assert findings, "the committed gap analysis must publish at least one finding"
    requirement_ids = tuple(
        sorted({_text(_object(finding["requirement"])["id"]) for finding in findings})
    )
    claim_ids = tuple(
        sorted(
            {
                _text(_object(reference)["id"])
                for finding in findings
                for reference in _items(finding["claim_refs"])
            }
        )
    )
    gap_ids = tuple(_text(finding["gap_id"]) for finding in findings)

    review = _send(
        client,
        actor_a,
        "PUT",
        _review_path(actor_a.journey),
        _review_body(gap_id=gap_ids[0], profile_id=REVIEWED_PROFILE),
        REVIEW_KEY,
    )
    assert review.status_code == 200, review.text
    review_run = _text(_json(review)["run_id"])

    # A reads every result and every input now, so each later own-access comparison has a body to
    # match and the positive controls can prove the content fragments are real.
    _require_ok(client, actor_a, _requirements_path(actor_a.journey, job_run))
    _require_ok(client, actor_a, _gaps_path(actor_a.journey, gaps_run))
    _require_ok(client, actor_a, _review_read_path(actor_a.journey, gap_ids[0]))
    for source in (job_source, cv_source, confirmed_source):
        _require_ok(client, actor_a, _input_read_path(actor_a.journey, source))
    _require_ok(client, actor_a, _inputs_path(actor_a.journey))

    identifiers = (
        actor_a.journey,
        job_source,
        cv_source,
        confirmed_source,
        job_run,
        candidate_run,
        gaps_run,
        review_run,
        *requirement_ids,
        *claim_ids,
        *gap_ids,
        REVIEWED_PROFILE,
    )
    return Actors(
        client=client,
        engine=engine,
        a=actor_a,
        b=actor_b,
        pdf_bytes=pdf_bytes,
        preview=preview_document,
        job_source=job_source,
        cv_source=cv_source,
        confirmed_source=confirmed_source,
        job_run=job_run,
        candidate_run=candidate_run,
        gaps_run=gaps_run,
        review_run=review_run,
        requirement_ids=requirement_ids,
        claim_ids=claim_ids,
        gap_ids=gap_ids,
        identifiers=identifiers,
        minted=(*requirement_ids, *claim_ids, *gap_ids, REVIEWED_PROFILE),
    )


def _create_actor(client: httpx.Client, email: str, journey_key: str) -> Actor:
    """Register one account, sign it in through the real routes and create its journey.

    Args:
        client: Client whose cookie jar receives each session.
        email: Synthetic address to register.
        journey_key: `Idempotency-Key` value for the one journey create.

    Returns:
        The principal, its session values and the journey it created.

    Raises:
        AssertionError: If registration, sign-out, sign-in or the create refuses.
    """
    registered = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
    assert registered.status_code == 201, registered.text
    registered_view = _result(registered)
    signed_out = client.post(
        "/api/v1/auth/logout",
        headers={CSRF_HEADER_NAME: _text(registered_view["csrf_token"])},
    )
    assert signed_out.status_code == 200, signed_out.text
    signed_in = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert signed_in.status_code == 200, signed_in.text
    view = _result(signed_in)
    token = client.cookies.get(SESSION_COOKIE_NAME)
    assert token, "signing in must set the session cookie"
    actor = Actor(
        email=email,
        owner_id=_text(view["owner_id"]),
        session_token=token,
        csrf_token=_text(view["csrf_token"]),
        journey=UNKNOWN_JOURNEY,
    )
    created = client.post(
        "/api/v1/journeys",
        json={
            "mode": "interview_sprint",
            "starts_on": "2026-01-05",
            "duration_weeks": 4,
            "hours_per_week": 10,
        },
        headers={**_headers(actor, unsafe=True), "Idempotency-Key": journey_key},
    )
    assert created.status_code == 201, created.text
    return replace(actor, journey=_text(_result(created)["journey_id"]))


def _headers(actor: Actor, *, unsafe: bool) -> dict[str, str]:
    """Build the request headers that present one actor's session.

    Args:
        actor: Actor whose session cookie is replayed.
        unsafe: Whether the request must also present the session's CSRF token.

    Returns:
        The cookie header and, for an unsafe method, the CSRF header. The client's own cookie jar
        is never relied on, so both actors can share one connection without a last-writer race.
    """
    headers = {"Cookie": f"{SESSION_COOKIE_NAME}={actor.session_token}"}
    if unsafe:
        headers[CSRF_HEADER_NAME] = actor.csrf_token
    return headers


def _send(
    client: httpx.Client,
    actor: Actor,
    method: Literal["POST", "PUT"],
    path: str,
    body: Mapping[str, object],
    key: str,
) -> httpx.Response:
    """Send one JSON write as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        actor: Actor whose session the request presents.
        method: HTTP method of the mounted write.
        path: Request path.
        body: JSON body mapping; it never carries an owner, a journey or a replay key.
        key: `Idempotency-Key` header value.

    Returns:
        The response, with `X-Request-ID` pinned so two compared refusals differ only by their own
        payload.
    """
    headers = {
        **_headers(actor, unsafe=True),
        REQUEST_ID_HEADER: PROBE_REQUEST_ID,
        "Content-Type": "application/json",
        "Idempotency-Key": key,
    }
    content = json.dumps(body, sort_keys=True).encode("utf-8")
    if method == "POST":
        return client.post(path, content=content, headers=headers)
    return client.put(path, content=content, headers=headers)


def _get(client: httpx.Client, actor: Actor, path: str) -> httpx.Response:
    """Send one scoped read as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        actor: Actor whose session the request presents.
        path: Request path.

    Returns:
        The response.
    """
    return client.get(
        path,
        headers={**_headers(actor, unsafe=False), REQUEST_ID_HEADER: PROBE_REQUEST_ID},
    )


def _post_preview(client: httpx.Client, actor: Actor, journey: str) -> httpx.Response:
    """Upload the committed synthetic PDF to one journey's preview route.

    Args:
        client: Client driving the application.
        actor: Actor whose session the upload presents.
        journey: Journey identifier the path names.

    Returns:
        The preview response, which is the only body this module ever uploads as bytes.
    """
    return client.post(
        _preview_path(journey),
        content=PDF_FIXTURE.read_bytes(),
        headers={
            **_headers(actor, unsafe=True),
            REQUEST_ID_HEADER: PROBE_REQUEST_ID,
            "Content-Type": "application/pdf",
        },
    )


def _confirmation_body(preview: Mapping[str, object]) -> dict[str, object]:
    """Build the explicit confirmation of one preview the learner read.

    Args:
        preview: The non-authoritative preview result the route returned.

    Returns:
        A submission carrying the preview text, its hash and the page locators an unedited
        confirmation retains.
    """
    return {
        "kind": CANDIDATE_KIND,
        "title": PDF_TITLE,
        "applicability": APPLICABILITY,
        "text": _text(preview["text"]),
        "preview": {
            "content_hash": _text(preview["content_hash"]),
            "page_count": preview["page_count"],
            "parser": _text(preview["parser"]),
            "pages": _items(preview["pages"]),
        },
    }


def _review_body(*, gap_id: str, profile_id: str) -> dict[str, object]:
    """Build one confirm review of a stored analysis.

    Args:
        gap_id: `gap:<uuid7>` identifier the decision addresses.
        profile_id: `profile:<uuid7>` identifier the correction is recorded on.

    Returns:
        The strict request body; the replay key is absent because it travels in the header only.
    """
    return {
        "gap_id": gap_id,
        "expected_version": 1,
        "profile_id": profile_id,
        "expected_profile_version": None,
        "intent": "confirm",
        "note": REVIEW_NOTE,
        "corrected_at": REVIEWED_AT,
    }


def _inputs_path(journey: str) -> str:
    """Return one journey's input collection path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/inputs"


def _input_read_path(journey: str, input_id: str) -> str:
    """Return one journey's input read path.

    Args:
        journey: Journey identifier.
        input_id: `source:<uuid7>` identifier of the input.

    Returns:
        The request path.
    """
    return f"{_inputs_path(journey)}/{input_id}"


def _preview_path(journey: str) -> str:
    """Return one journey's PDF preview path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_inputs_path(journey)}/pdf-preview"


def _analyses_path(journey: str) -> str:
    """Return one journey's analysis collection path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/analyses"


def _status_path(journey: str, run_id: str) -> str:
    """Return one run's persisted status path.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/status"


def _requirements_path(journey: str, run_id: str) -> str:
    """Return one run's requirements detail path.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/requirements"


def _gaps_path(journey: str, run_id: str) -> str:
    """Return one run's gap findings path.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/gaps"


def _review_path(journey: str) -> str:
    """Return one journey's gap review decision path.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/gap-review"


def _review_read_path(journey: str, gap_id: str) -> str:
    """Return one stored analysis's review read path.

    Args:
        journey: Journey identifier.
        gap_id: `gap:<uuid7>` identifier of the analysis.

    Returns:
        The request path.
    """
    return f"{_review_path(journey)}/{gap_id}"


def _json(response: httpx.Response) -> dict[str, object]:
    """Return one response body as a JSON object.

    Args:
        response: Response to read.

    Returns:
        The parsed body.
    """
    parsed: object = response.json()
    assert isinstance(parsed, dict), parsed
    return cast("dict[str, object]", parsed)


def _object(value: object) -> dict[str, object]:
    """Narrow one JSON value to an object.

    Args:
        value: Value read from a response body.

    Returns:
        The value as a JSON object.
    """
    assert isinstance(value, dict), value
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Value read from a response body.

    Returns:
        The value as a list.
    """
    assert isinstance(value, list), value
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one JSON value to text.

    Args:
        value: Value read from a response body.

    Returns:
        The value as text.
    """
    assert isinstance(value, str), value
    return value


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result document.
    """
    return _object(_json(response)["result"])


def _failure(response: httpx.Response) -> dict[str, object]:
    """Return the typed failure document of one refusal.

    Args:
        response: Response to read.

    Returns:
        The failure envelope's `result` document with its code, message, details and retryability.
    """
    return _result(response)


def _require_ok(client: httpx.Client, actor: Actor, path: str) -> dict[str, object]:
    """Read one route as its owner and require success.

    Args:
        client: Client driving the application.
        actor: Owner whose session the read presents.
        path: Request path.

    Returns:
        The response's result document.

    Raises:
        AssertionError: If the route did not answer `200`.
    """
    response = _get(client, actor, path)
    assert response.status_code == 200, (path, response.text)
    return _result(response)


def _require_complete(client: httpx.Client, actor: Actor, path: str) -> None:
    """Read one run's status as its owner and require the completed state.

    Args:
        client: Client driving the application.
        actor: Owner whose session the read presents.
        path: Status request path.

    Raises:
        AssertionError: If the status read refused or the work did not commit its result.
    """
    document = _require_ok(client, actor, path)
    assert document["status"] == "complete", document
    assert document["result_available"] is True, document


def _headers_except_date(response: httpx.Response) -> dict[str, str]:
    """Return one response's headers without the one value a server always changes.

    Args:
        response: Response to read.

    Returns:
        The headers keyed by name, with `date` omitted. Everything else, including
        `content-length`, `content-type`, the correlation header and the security headers, must
        match for two refusals to be indistinguishable.
    """
    return {name: value for name, value in response.headers.items() if name != "date"}


def _assert_indistinguishable(foreign: httpx.Response, unknown: httpx.Response, case: str) -> None:
    """Require two refusals to be the same response in status, body and headers.

    Args:
        foreign: Response to the request naming an identifier A owns.
        unknown: Response to the same request for an identifier nothing holds.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If the status, the bytes or any header other than `date` differs.
    """
    assert foreign.status_code == unknown.status_code, (
        case,
        foreign.status_code,
        unknown.status_code,
    )
    assert foreign.content == unknown.content, (case, foreign.content, unknown.content)
    assert _headers_except_date(foreign) == _headers_except_date(unknown), case


def _assert_no_content(text: str, case: str) -> None:
    """Fail if one response or log record carries private synthetic content.

    Args:
        text: Response body or rendered log record.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If a job, CV or PDF fragment, the reviewed rationale or the learner's note
            appears in the text.
    """
    for fragment in CONTENT_FRAGMENTS:
        assert fragment not in text, f"{case}: carried {fragment!r}"


def _assert_no_identifiers(text: str, identifiers: Sequence[str], case: str) -> None:
    """Fail if a refusal body echoes any identifier the actor holds.

    Args:
        text: Response body.
        identifiers: Every identifier A owns.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If any identifier appears in the body. A refusal body may repeat nothing
            the caller supplied; the comparison request is the same shape for an unknown value.
    """
    for identifier in identifiers:
        assert identifier not in text, f"{case}: the refusal body named {identifier!r}"


def _record_text(record: logging.LogRecord) -> str:
    """Render one structured log record, including its non-standard fields, as text.

    Args:
        record: Record to render.

    Returns:
        A JSON rendering of the logger, level, message and every structured field the record
        carries beyond the logging framework's own attributes.
    """
    fields = {
        key: value
        for key, value in record.__dict__.items()
        if key not in LOG_RECORD_FIELDS and not key.startswith("_")
    }
    return json.dumps(
        {
            "logger": record.name,
            "level": record.levelname,
            "message": record.getMessage(),
            "fields": fields,
        },
        sort_keys=True,
        default=str,
    )


def _assert_refusal_logs(
    records: Sequence[logging.LogRecord],
    identifiers: Sequence[str],
    supplied: frozenset[str],
    case: str,
) -> None:
    """Fail if a refusal wrote a log record that adds an identifier or private content.

    Args:
        records: Records emitted while the two refusal requests were served.
        identifiers: Every identifier A owns.
        supplied: Identifiers the caller itself named in its request, which a request log may echo
            because the caller already knew them.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If a record carries a content fragment, or names an identifier of A that
            the caller did not itself supply. This is the log-side existence-oracle check: a
            refusal may record the request it answered, never the actor's record list.
    """
    for record in records:
        text = _record_text(record)
        _assert_no_content(text, case)
        for identifier in identifiers:
            if identifier in supplied:
                continue
            assert identifier not in text, f"{case}: a log record named {identifier!r}"


def _state(engine: Engine, identifiers: Sequence[str]) -> dict[str, object]:
    """Read every row count and every stored version count a refused write could change.

    Args:
        engine: The application's engine.
        identifiers: Every identifier A owns.

    Returns:
        A mapping with the row count of each counted table and the number of stored versions of
        each identifier. Two equal values prove a refusal wrote no record, no run, no checkpoint,
        no journal event and no idempotency receipt, and did not supersede a version.
    """
    with read_transaction(engine) as connection:
        counts = {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in COUNTED_TABLES
        }
        versions = {
            identifier: int(
                connection.execute(
                    select(func.count())
                    .select_from(RECORDS)
                    .where(RECORDS.c.record_id == identifier)
                ).scalar_one()
            )
            for identifier in identifiers
        }
    return {"counts": counts, "versions": versions}


def _assert_denial(actors: Actors, capture: RecordingHandler, denial: Denial) -> None:
    """Assert one published boundary denies a foreign identifier exactly like an unknown one.

    The boundary is the one the case names: B's request must be the same response an identifier
    nothing holds receives, in status, bytes and headers; the state counts must be unchanged, so
    the refusal wrote nothing; and A's own read of the same material, taken before and after, must
    still succeed with the same content. The log records emitted while B was refused are checked
    for content and for any identifier beyond the one B itself named.

    Args:
        actors: The two actors and A's material.
        capture: Structured log capture installed for the module.
        denial: The foreign-vs-unknown comparison and A's own read.

    Raises:
        AssertionError: If the two responses differ, the code or details differ from the documented
            refusal, the state changed, A's own read changed or refused, or a refusal carried
            private content or an identifier A did not hand to the caller.
    """
    case = f"{denial.name} ({denial.boundary})"
    before = _state(actors.engine, actors.identifiers)
    own_before = denial.own_read()
    assert own_before.status_code == 200, (case, own_before.text)
    window_start = len(capture.records)
    foreign = denial.foreign()
    unknown = denial.unknown()
    window = tuple(capture.records[window_start:])

    _assert_indistinguishable(foreign, unknown, case)
    failure = _failure(foreign)
    assert _text(failure["code"]) == denial.code, (case, failure)
    assert _object(failure["details"]) == dict(denial.details), (case, failure)
    assert failure["retryable"] is (denial.code == STALE_VERSION), (case, failure)
    body = foreign.content.decode("utf-8")
    _assert_no_content(body, case)
    _assert_no_identifiers(body, actors.identifiers, case)

    assert _state(actors.engine, actors.identifiers) == before, case
    own_after = denial.own_read()
    assert own_after.status_code == 200, (case, own_after.text)
    assert own_after.content == own_before.content, case

    _assert_refusal_logs(window, actors.identifiers, denial.supplied, case)
    actors.refusals.append((case, body))


def _assert_cross_oracle(
    actors: Actors,
    capture: RecordingHandler,
    *,
    name: str,
    boundary: str,
    first: Callable[[], httpx.Response],
    second: Callable[[], httpx.Response],
    own_read: Callable[[], httpx.Response],
    supplied: frozenset[str],
) -> None:
    """Assert two mirrored requests do not reveal which half of the pair was wrong.

    Args:
        actors: The two actors and A's material.
        capture: Structured log capture installed for the module.
        name: Short case name used in assertion messages.
        boundary: One sentence naming the cross-oracle boundary this case covers.
        first: Sends the request naming the foreign journey and an unknown record.
        second: Sends the mirror request naming the unknown journey and A's record.
        own_read: Reads the same material as A, before and after the probe.
        supplied: A identifiers the pair itself names, which a request log may echo.

    Raises:
        AssertionError: If the two responses differ, the code or details are not the one not-found
            failure, the state changed, A's own read changed, or a refusal log added an identifier.
    """
    case = f"{name} ({boundary})"
    before = _state(actors.engine, actors.identifiers)
    own_before = own_read()
    assert own_before.status_code == 200, (case, own_before.text)
    window_start = len(capture.records)
    first_response = first()
    second_response = second()
    window = tuple(capture.records[window_start:])

    _assert_indistinguishable(first_response, second_response, case)
    failure = _failure(first_response)
    assert _text(failure["code"]) == NOT_FOUND, (case, failure)
    assert _object(failure["details"]) == {}, (case, failure)
    body = first_response.content.decode("utf-8")
    _assert_no_content(body, case)
    _assert_no_identifiers(body, actors.identifiers, case)
    assert _state(actors.engine, actors.identifiers) == before, case
    own_after = own_read()
    assert own_after.status_code == 200, (case, own_after.text)
    assert own_after.content == own_before.content, case
    _assert_refusal_logs(window, actors.identifiers, supplied, case)
    actors.refusals.append((case, body))


def _assert_store_denial(
    actors: Actors,
    identifier: str,
    unknown_identifier: str,
    boundary: str,
    *,
    version: int | None = None,
) -> StoredRecord[StrictModel]:
    """Assert one minted record is invisible in B's scope and still readable in A's.

    Args:
        actors: The two actors and A's material.
        identifier: Identifier A owns, in its own record family.
        unknown_identifier: Well-formed identifier of the same family that nothing holds.
        boundary: One sentence naming the record family and the boundary under test.
        version: Exact record version to read, or `None` for the current one. A historical version
            is addressed the same way, so an old proposal cannot be read by the second actor either.

    Returns:
        A's own stored record, so the caller can assert what the private payload carries.

    Raises:
        AssertionError: If B's two reads differ, either is not the one `NOT_FOUND` failure with
            empty details, the state changed, or A's own read changed or refused.
    """
    before = _state(actors.engine, actors.identifiers)
    store = SqliteRecordStore(actors.engine)
    scope_a = Scope(owner_id=actors.a.owner_id, journey_id=actors.a.journey)
    scope_b = Scope(owner_id=actors.b.owner_id, journey_id=actors.b.journey)
    own_before = store.read(scope_a, identifier, version)
    with pytest.raises(NotFoundFailure) as foreign:
        store.read(scope_b, identifier, version)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(scope_b, unknown_identifier, version)

    assert type(foreign.value) is type(unknown.value) is NotFoundFailure, boundary
    assert _serialised(foreign.value) == _serialised(unknown.value), boundary
    assert dict(foreign.value.details) == {}, boundary
    assert foreign.value.retryable is False, boundary
    assert _state(actors.engine, actors.identifiers) == before, boundary
    own_after = store.read(scope_a, identifier, version)
    assert own_after == own_before, boundary
    return own_after


def _serialised(error: NotFoundFailure) -> bytes:
    """Render one not-found failure as canonical bytes two failures must match.

    Args:
        error: Failure raised by a scoped store read.

    Returns:
        Canonical JSON over the closed code, safe message, empty details and retryability, so
        equality means every observable part of the failure agrees.
    """
    return canonical_json_bytes(
        {
            "code": error.code.value,
            "message": error.message,
            "details": dict(error.details),
            "retryable": error.retryable,
        }
    )


def _get_denial(
    client: httpx.Client,
    actor: Actor,
    *,
    name: str,
    boundary: str,
    foreign_path: str,
    unknown_path: str,
    own_read: Callable[[], httpx.Response],
    supplied: frozenset[str],
) -> Denial:
    """Build one read denial where only the path changes between the two requests.

    Args:
        client: Client driving the application.
        actor: Actor B, whose session sends both requests.
        name: Case name.
        boundary: Boundary description.
        foreign_path: Request path naming an identifier A owns.
        unknown_path: The same request naming well-formed unknown identifiers.
        own_read: A's own read of the same material.
        supplied: A identifiers the foreign path names.

    Returns:
        The denial, ready for `_assert_denial`.
    """
    return Denial(
        name=name,
        boundary=boundary,
        foreign=lambda: _get(client, actor, foreign_path),
        unknown=lambda: _get(client, actor, unknown_path),
        own_read=own_read,
        code=NOT_FOUND,
        details={},
        supplied=supplied,
    )


def test_actor_a_reaches_every_i1_result_through_the_real_routes(actors: Actors) -> None:
    """The real routes built A's inputs, analyses, gap records and review, and A reads them all."""
    assert actors.a.owner_id != actors.b.owner_id
    assert actors.a.journey != actors.b.journey

    inputs = _require_ok(actors.client, actors.a, _inputs_path(actors.a.journey))
    summaries = [_object(item) for item in _items(inputs["inputs"])]
    assert {_text(summary["input_id"]) for summary in summaries} == {
        actors.job_source,
        actors.cv_source,
        actors.confirmed_source,
    }

    job = _require_ok(
        actors.client, actors.a, _input_read_path(actors.a.journey, actors.job_source)
    )
    assert JOB_FRAGMENT in _text(job["text"])
    cv = _require_ok(actors.client, actors.a, _input_read_path(actors.a.journey, actors.cv_source))
    assert CV_FRAGMENT in _text(cv["text"])
    confirmed = _require_ok(
        actors.client, actors.a, _input_read_path(actors.a.journey, actors.confirmed_source)
    )
    assert PDF_FRAGMENT in _text(confirmed["text"])
    lineage = _object(confirmed["lineage"])
    assert (lineage["edited"], lineage["page_locators_retained"]) == (False, True)

    requirements = _require_ok(
        actors.client, actors.a, _requirements_path(actors.a.journey, actors.job_run)
    )
    assert _items(requirements["requirements"]), requirements
    gaps = _require_ok(actors.client, actors.a, _gaps_path(actors.a.journey, actors.gaps_run))
    serialised_gaps = json.dumps(gaps, sort_keys=True)
    assert actors.requirement_ids and actors.claim_ids and actors.gap_ids
    for identifier in (*actors.requirement_ids, *actors.claim_ids, *actors.gap_ids):
        assert identifier in serialised_gaps, identifier
    assert RATIONALE_FRAGMENT in serialised_gaps

    review = _require_ok(
        actors.client, actors.a, _review_read_path(actors.a.journey, actors.gap_ids[0])
    )
    assert (review["version"], review["is_current"]) == (2, True)
    profile_ref = _object(review["profile"])
    assert _text(profile_ref["profile_id"]) == REVIEWED_PROFILE
    assert profile_ref["profile_version"] == 1
    assert _object(review["analysis"])["review_status"] == KnowledgeStatus.ACCEPTED.value


def test_input_documents_and_lineage_are_invisible_to_the_second_actor(
    actors: Actors, capture: RecordingHandler
) -> None:
    """B cannot create, read, list, preview or confirm an input in A's journey or read A's input."""
    client = actors.client
    b = actors.b
    a = actors.a

    def own_list() -> httpx.Response:
        """Read A's input list, the stable own-access proof for the create and preview cases."""
        return _get(client, a, _inputs_path(a.journey))

    def own_job() -> httpx.Response:
        """Read A's job input, the same identifier the foreign read addresses."""
        return _get(client, a, _input_read_path(a.journey, actors.job_source))

    def own_confirmed() -> httpx.Response:
        """Read A's confirmed PDF input, the one input that carries stored lineage."""
        return _get(client, a, _input_read_path(a.journey, actors.confirmed_source))

    paste_body: dict[str, object] = {
        "kind": JOB_KIND,
        "title": JOB_TITLE,
        "applicability": APPLICABILITY,
        "text": "Synthetic text B submits into a journey it does not own.",
    }
    confirmation = _confirmation_body(actors.preview)
    denials = (
        Denial(
            name="input-create-foreign-journey",
            boundary="A create aimed at A's journey answers like one aimed at an unknown journey.",
            foreign=lambda: _send(
                client, b, "POST", _inputs_path(a.journey), paste_body, "isolation-b-input-01"
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _inputs_path(UNKNOWN_JOURNEY),
                paste_body,
                "isolation-b-input-01",
            ),
            own_read=own_list,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
        Denial(
            name="input-confirm-foreign-journey",
            boundary="A confirmation aimed at A's journey answers the unknown-journey refusal.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _inputs_path(a.journey),
                confirmation,
                "isolation-b-confirm-01",
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _inputs_path(UNKNOWN_JOURNEY),
                confirmation,
                "isolation-b-confirm-01",
            ),
            own_read=own_confirmed,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="input-list-foreign-journey",
            boundary="The input list of A's journey answers like the list of an unknown journey.",
            foreign_path=_inputs_path(a.journey),
            unknown_path=_inputs_path(UNKNOWN_JOURNEY),
            own_read=own_list,
            supplied=frozenset({a.journey}),
        ),
        _get_denial(
            client,
            b,
            name="input-read-foreign-input",
            boundary="A's input read in B's own journey answers like an unknown input identifier.",
            foreign_path=_input_read_path(b.journey, actors.job_source),
            unknown_path=_input_read_path(b.journey, UNKNOWN_SOURCE),
            own_read=own_job,
            supplied=frozenset({actors.job_source}),
        ),
        _get_denial(
            client,
            b,
            name="input-read-foreign-journey",
            boundary="A's input read in A's journey answers like an unknown journey and input.",
            foreign_path=_input_read_path(a.journey, actors.job_source),
            unknown_path=_input_read_path(UNKNOWN_JOURNEY, UNKNOWN_SOURCE),
            own_read=own_job,
            supplied=frozenset({a.journey, actors.job_source}),
        ),
        _get_denial(
            client,
            b,
            name="lineage-read-foreign-input",
            boundary="The confirmed preview with lineage is denied like an unknown input.",
            foreign_path=_input_read_path(b.journey, actors.confirmed_source),
            unknown_path=_input_read_path(b.journey, UNKNOWN_SOURCE),
            own_read=own_confirmed,
            supplied=frozenset({actors.confirmed_source}),
        ),
        Denial(
            name="input-preview-foreign-journey",
            boundary="A preview aimed at A's journey answers like one aimed at an unknown journey.",
            foreign=lambda: _post_preview(client, b, a.journey),
            unknown=lambda: _post_preview(client, b, UNKNOWN_JOURNEY),
            own_read=own_confirmed,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey}),
        ),
    )
    for denial in denials:
        _assert_denial(actors, capture, denial)

    _assert_cross_oracle(
        actors,
        capture,
        name="input-read-cross-oracle",
        boundary="A foreign journey with an unknown input equals an unknown journey with A's.",
        first=lambda: _get(client, b, _input_read_path(a.journey, UNKNOWN_SOURCE)),
        second=lambda: _get(client, b, _input_read_path(UNKNOWN_JOURNEY, actors.job_source)),
        own_read=own_job,
        supplied=frozenset({a.journey, actors.job_source}),
    )


def test_captured_snapshots_are_invisible_at_the_store_level(actors: Actors) -> None:
    """A's job, CV and confirmed-preview snapshots are absent from B's record scope."""
    for identifier in (actors.job_source, actors.cv_source, actors.confirmed_source):
        record = _assert_store_denial(
            actors,
            identifier,
            UNKNOWN_SOURCE,
            "a captured source snapshot, including the lineage stored beside a confirmation",
        )
        assert record.record_type is RecordType.SOURCE
        payload = record.payload
        assert isinstance(payload, CapturedSourceRecord)
        if identifier == actors.confirmed_source:
            assert payload.lineage is not None


def test_analysis_starts_over_foreign_snapshots_are_refused_like_unknown_ones(
    actors: Actors, capture: RecordingHandler
) -> None:
    """No analysis starts over A's snapshot or with A's run, and nothing is pinned."""
    client = actors.client
    b = actors.b
    a = actors.a

    def own_status() -> httpx.Response:
        """Read A's job run status, the stable own-access proof for the start cases."""
        return _get(client, a, _status_path(a.journey, actors.job_run))

    def own_gaps() -> httpx.Response:
        """Read A's committed gap findings, the material a gap start names."""
        return _get(client, a, _gaps_path(a.journey, actors.gaps_run))

    job_body: dict[str, object] = {"kind": "job", "source_id": actors.job_source}
    candidate_body: dict[str, object] = {"kind": "candidate", "source_id": actors.cv_source}
    gaps_foreign_job: dict[str, object] = {
        "kind": "gaps",
        "job_run_id": actors.job_run,
        "candidate_run_id": actors.candidate_run,
    }
    gaps_unknown_job: dict[str, object] = {
        "kind": "gaps",
        "job_run_id": UNKNOWN_RUN,
        "candidate_run_id": actors.candidate_run,
    }
    gaps_foreign_candidate: dict[str, object] = {
        "kind": "gaps",
        "job_run_id": actors.job_run,
        "candidate_run_id": actors.candidate_run,
    }
    gaps_unknown_candidate: dict[str, object] = {
        "kind": "gaps",
        "job_run_id": actors.job_run,
        "candidate_run_id": UNKNOWN_RUN,
    }
    denials = (
        Denial(
            name="start-job-foreign-snapshot",
            boundary="A job start over A's snapshot answers like a start over an unknown snapshot.",
            foreign=lambda: _send(
                client, b, "POST", _analyses_path(b.journey), job_body, "isolation-b-job-01"
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(b.journey),
                {**job_body, "source_id": UNKNOWN_SOURCE},
                "isolation-b-job-01",
            ),
            own_read=own_status,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({actors.job_source}),
        ),
        Denial(
            name="start-candidate-foreign-snapshot",
            boundary="A candidate start over A's CV answers like a start over an unknown snapshot.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(b.journey),
                candidate_body,
                "isolation-b-candidate-01",
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(b.journey),
                {**candidate_body, "source_id": UNKNOWN_SOURCE},
                "isolation-b-candidate-01",
            ),
            own_read=own_status,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({actors.cv_source}),
        ),
        Denial(
            name="start-job-foreign-journey",
            boundary="A job start in A's journey answers like one in an unknown journey.",
            foreign=lambda: _send(
                client, b, "POST", _analyses_path(a.journey), job_body, "isolation-b-job-02"
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(UNKNOWN_JOURNEY),
                job_body,
                "isolation-b-job-02",
            ),
            own_read=own_status,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, actors.job_source}),
        ),
        Denial(
            name="gaps-start-foreign-job-run",
            boundary="A gap start naming A's job run answers like one naming an unknown run.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(b.journey),
                gaps_foreign_job,
                "isolation-b-gaps-01",
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(b.journey),
                gaps_unknown_job,
                "isolation-b-gaps-01",
            ),
            own_read=own_gaps,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({actors.job_run, actors.candidate_run}),
        ),
        Denial(
            name="gaps-start-foreign-candidate-run",
            boundary="A gap start naming A's candidate run answers like one naming an unknown run.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(b.journey),
                gaps_foreign_candidate,
                "isolation-b-gaps-02",
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(b.journey),
                gaps_unknown_candidate,
                "isolation-b-gaps-02",
            ),
            own_read=own_gaps,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({actors.job_run, actors.candidate_run}),
        ),
        Denial(
            name="gaps-start-foreign-journey",
            boundary="A gap start in A's journey answers like the same body in an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(a.journey),
                gaps_foreign_job,
                "isolation-b-gaps-03",
            ),
            unknown=lambda: _send(
                client,
                b,
                "POST",
                _analyses_path(UNKNOWN_JOURNEY),
                gaps_foreign_job,
                "isolation-b-gaps-03",
            ),
            own_read=own_gaps,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, actors.job_run, actors.candidate_run}),
        ),
    )
    for denial in denials:
        _assert_denial(actors, capture, denial)


def test_analysis_reads_of_foreign_runs_are_refused_like_unknown_ones(
    actors: Actors, capture: RecordingHandler
) -> None:
    """Every published read of every run kind answers A's run exactly like an unknown run."""
    client = actors.client
    b = actors.b
    a = actors.a

    def own_job_status() -> httpx.Response:
        """Read A's job run status."""
        return _get(client, a, _status_path(a.journey, actors.job_run))

    def own_candidate_status() -> httpx.Response:
        """Read A's candidate run status."""
        return _get(client, a, _status_path(a.journey, actors.candidate_run))

    def own_gaps_status() -> httpx.Response:
        """Read A's gap run status."""
        return _get(client, a, _status_path(a.journey, actors.gaps_run))

    def own_requirements() -> httpx.Response:
        """Read A's job requirements detail."""
        return _get(client, a, _requirements_path(a.journey, actors.job_run))

    def own_gaps() -> httpx.Response:
        """Read A's committed gap findings."""
        return _get(client, a, _gaps_path(a.journey, actors.gaps_run))

    run_own_reads: tuple[tuple[str, str, str, Callable[[], httpx.Response]], ...] = (
        ("status-job", actors.job_run, _status_path(b.journey, actors.job_run), own_job_status),
        (
            "status-candidate",
            actors.candidate_run,
            _status_path(b.journey, actors.candidate_run),
            own_candidate_status,
        ),
        ("status-gaps", actors.gaps_run, _status_path(b.journey, actors.gaps_run), own_gaps_status),
        (
            "requirements-job",
            actors.job_run,
            _requirements_path(b.journey, actors.job_run),
            own_requirements,
        ),
        (
            "requirements-candidate",
            actors.candidate_run,
            _requirements_path(b.journey, actors.candidate_run),
            own_candidate_status,
        ),
        (
            "requirements-gaps",
            actors.gaps_run,
            _requirements_path(b.journey, actors.gaps_run),
            own_gaps_status,
        ),
        ("gaps-job", actors.job_run, _gaps_path(b.journey, actors.job_run), own_job_status),
        (
            "gaps-candidate",
            actors.candidate_run,
            _gaps_path(b.journey, actors.candidate_run),
            own_candidate_status,
        ),
        ("gaps-gaps", actors.gaps_run, _gaps_path(b.journey, actors.gaps_run), own_gaps),
    )
    denials = tuple(
        _get_denial(
            client,
            b,
            name=f"read-{name}-foreign-run",
            boundary="A read addressed to A's run answers like the same read of an unknown run.",
            foreign_path=foreign_path,
            unknown_path=foreign_path.replace(run_id, UNKNOWN_RUN),
            own_read=own_read,
            supplied=frozenset({run_id}),
        )
        for name, run_id, foreign_path, own_read in run_own_reads
    )
    denials += (
        _get_denial(
            client,
            b,
            name="read-status-foreign-journey",
            boundary="A status read in A's journey answers like one in an unknown journey.",
            foreign_path=_status_path(a.journey, actors.job_run),
            unknown_path=_status_path(UNKNOWN_JOURNEY, actors.job_run),
            own_read=own_job_status,
            supplied=frozenset({a.journey, actors.job_run}),
        ),
        _get_denial(
            client,
            b,
            name="read-gaps-foreign-journey",
            boundary="A gaps read in A's journey answers like one in an unknown journey.",
            foreign_path=_gaps_path(a.journey, actors.gaps_run),
            unknown_path=_gaps_path(UNKNOWN_JOURNEY, actors.gaps_run),
            own_read=own_gaps,
            supplied=frozenset({a.journey, actors.gaps_run}),
        ),
    )
    for denial in denials:
        _assert_denial(actors, capture, denial)

    _assert_cross_oracle(
        actors,
        capture,
        name="read-status-cross-oracle",
        boundary="Both halves of a foreign journey and a foreign run answer the one not-found.",
        first=lambda: _get(client, b, _status_path(a.journey, UNKNOWN_RUN)),
        second=lambda: _get(client, b, _status_path(UNKNOWN_JOURNEY, actors.job_run)),
        own_read=own_job_status,
        supplied=frozenset({a.journey, actors.job_run}),
    )
    _assert_cross_oracle(
        actors,
        capture,
        name="read-gaps-cross-oracle",
        boundary="Both halves of a foreign journey and a foreign gap run answer the one not-found.",
        first=lambda: _get(client, b, _gaps_path(a.journey, UNKNOWN_RUN)),
        second=lambda: _get(client, b, _gaps_path(UNKNOWN_JOURNEY, actors.gaps_run)),
        own_read=own_gaps,
        supplied=frozenset({a.journey, actors.gaps_run}),
    )


def test_minted_requirement_claim_and_gap_records_are_denied_at_the_store(actors: Actors) -> None:
    """Every record the gap run minted is absent from B's scope and unchanged in A's."""
    for identifier in actors.requirement_ids:
        record = _assert_store_denial(
            actors,
            identifier,
            UNKNOWN_REQUIREMENT,
            "a minted Requirement record, addressed by its own identifier",
        )
        assert record.record_type is RecordType.REQUIREMENT
    for identifier in actors.claim_ids:
        record = _assert_store_denial(
            actors,
            identifier,
            UNKNOWN_CLAIM,
            "a minted CompetencyClaim record, addressed by its own identifier",
        )
        assert record.record_type is RecordType.CLAIM
    for identifier in actors.gap_ids:
        record = _assert_store_denial(
            actors,
            identifier,
            UNKNOWN_GAP,
            "a minted GapAnalysis record, addressed by its own identifier",
        )
        assert record.record_type is RecordType.GAP
        payload = record.payload
        assert isinstance(payload, GapAnalysis)
        assert payload.review_status in (KnowledgeStatus.PENDING_REVIEW, KnowledgeStatus.ACCEPTED)


def test_gap_review_reads_and_writes_refuse_foreign_records_like_unknown_ones(
    actors: Actors, capture: RecordingHandler
) -> None:
    """GET and PUT of the gap review answer A's analysis and profile ids like unknown ones."""
    client = actors.client
    b = actors.b
    a = actors.a

    def own_review() -> httpx.Response:
        """Read A's reviewed analysis, the material the review cases address."""
        return _get(client, a, _review_read_path(a.journey, actors.gap_ids[0]))

    denials = (
        _get_denial(
            client,
            b,
            name="review-read-foreign-gap",
            boundary="A's reviewed analysis in B's journey answers like an unknown gap identifier.",
            foreign_path=_review_read_path(b.journey, actors.gap_ids[0]),
            unknown_path=_review_read_path(b.journey, UNKNOWN_GAP),
            own_read=own_review,
            supplied=frozenset({actors.gap_ids[0]}),
        ),
        _get_denial(
            client,
            b,
            name="review-read-foreign-journey",
            boundary="A's reviewed analysis through A's journey answers like an unknown journey.",
            foreign_path=_review_read_path(a.journey, actors.gap_ids[0]),
            unknown_path=_review_read_path(UNKNOWN_JOURNEY, UNKNOWN_GAP),
            own_read=own_review,
            supplied=frozenset({a.journey, actors.gap_ids[0]}),
        ),
        _get_denial(
            client,
            b,
            name="review-read-reviewed-version",
            boundary="The reviewed version of A's analysis is denied like an unknown version.",
            foreign_path=f"{_review_read_path(b.journey, actors.gap_ids[0])}?version=2",
            unknown_path=f"{_review_read_path(b.journey, UNKNOWN_GAP)}?version=2",
            own_read=own_review,
            supplied=frozenset({actors.gap_ids[0]}),
        ),
        Denial(
            name="review-put-foreign-gap",
            boundary="A review of A's analysis answers with the stale refusal an unknown gap gets.",
            foreign=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(b.journey),
                _review_body(gap_id=actors.gap_ids[0], profile_id=REVIEWED_PROFILE),
                "isolation-b-review-01",
            ),
            unknown=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(b.journey),
                _review_body(gap_id=UNKNOWN_GAP, profile_id=REVIEWED_PROFILE),
                "isolation-b-review-01",
            ),
            own_read=own_review,
            code=STALE_VERSION,
            details=STALE_DETAILS,
            supplied=frozenset({actors.gap_ids[0], REVIEWED_PROFILE}),
        ),
        Denial(
            name="review-put-foreign-profile",
            boundary="A foreign profile identifier changes nothing in the same stale refusal.",
            foreign=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(b.journey),
                _review_body(gap_id=actors.gap_ids[0], profile_id=REVIEWED_PROFILE),
                "isolation-b-review-02",
            ),
            unknown=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(b.journey),
                _review_body(gap_id=actors.gap_ids[0], profile_id=UNKNOWN_PROFILE),
                "isolation-b-review-02",
            ),
            own_read=own_review,
            code=STALE_VERSION,
            details=STALE_DETAILS,
            supplied=frozenset({actors.gap_ids[0], REVIEWED_PROFILE}),
        ),
        Denial(
            name="review-put-foreign-pair",
            boundary="A review naming A's analysis and A's profile answers the one stale refusal.",
            foreign=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(b.journey),
                _review_body(gap_id=actors.gap_ids[0], profile_id=REVIEWED_PROFILE),
                "isolation-b-review-03",
            ),
            unknown=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(b.journey),
                _review_body(gap_id=UNKNOWN_GAP, profile_id=UNKNOWN_PROFILE),
                "isolation-b-review-03",
            ),
            own_read=own_review,
            code=STALE_VERSION,
            details=STALE_DETAILS,
            supplied=frozenset({actors.gap_ids[0], REVIEWED_PROFILE}),
        ),
        Denial(
            name="review-put-foreign-journey",
            boundary="A review aimed at A's journey answers like one aimed at an unknown journey.",
            foreign=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(a.journey),
                _review_body(gap_id=actors.gap_ids[0], profile_id=REVIEWED_PROFILE),
                "isolation-b-review-04",
            ),
            unknown=lambda: _send(
                client,
                b,
                "PUT",
                _review_path(UNKNOWN_JOURNEY),
                _review_body(gap_id=actors.gap_ids[0], profile_id=REVIEWED_PROFILE),
                "isolation-b-review-04",
            ),
            own_read=own_review,
            code=NOT_FOUND,
            details={},
            supplied=frozenset({a.journey, actors.gap_ids[0], REVIEWED_PROFILE}),
        ),
    )
    for denial in denials:
        _assert_denial(actors, capture, denial)

    _assert_cross_oracle(
        actors,
        capture,
        name="review-read-cross-oracle",
        boundary="A foreign journey with an unknown gap equals an unknown journey with A's gap.",
        first=lambda: _get(client, b, _review_read_path(a.journey, UNKNOWN_GAP)),
        second=lambda: _get(client, b, _review_read_path(UNKNOWN_JOURNEY, actors.gap_ids[0])),
        own_read=own_review,
        supplied=frozenset({a.journey, actors.gap_ids[0]}),
    )
    _assert_cross_oracle(
        actors,
        capture,
        name="review-put-cross-oracle",
        boundary="The mirror review write answers the one not-found and writes nothing either way.",
        first=lambda: _send(
            client,
            b,
            "PUT",
            _review_path(a.journey),
            _review_body(gap_id=actors.gap_ids[0], profile_id=REVIEWED_PROFILE),
            "isolation-b-review-05",
        ),
        second=lambda: _send(
            client,
            b,
            "PUT",
            _review_path(UNKNOWN_JOURNEY),
            _review_body(gap_id=actors.gap_ids[0], profile_id=REVIEWED_PROFILE),
            "isolation-b-review-05",
        ),
        own_read=own_review,
        supplied=frozenset({a.journey, actors.gap_ids[0], REVIEWED_PROFILE}),
    )


def test_the_review_decision_and_reviewed_profile_are_denied_to_the_second_actor(
    actors: Actors,
) -> None:
    """The reviewed analysis version and the profile with its correction stay private to A."""
    current = _assert_store_denial(
        actors,
        actors.gap_ids[0],
        UNKNOWN_GAP,
        "the current reviewed GapAnalysis version, addressed by its own identifier",
    )
    assert current.version == 2
    payload = current.payload
    assert isinstance(payload, GapAnalysis)
    assert payload.review_status is KnowledgeStatus.ACCEPTED

    superseded = _assert_store_denial(
        actors,
        actors.gap_ids[0],
        UNKNOWN_GAP,
        "the superseded proposal version of the reviewed analysis, addressed by exact version",
        version=1,
    )
    assert superseded.version == 1
    historical_payload = superseded.payload
    assert isinstance(historical_payload, GapAnalysis)
    assert historical_payload.review_status is KnowledgeStatus.PENDING_REVIEW

    profile = _assert_store_denial(
        actors,
        REVIEWED_PROFILE,
        UNKNOWN_PROFILE,
        "the reviewed CandidateProfileVersion carrying the learner's correction",
    )
    assert profile.record_type is RecordType.PROFILE
    profile_payload = profile.payload
    assert isinstance(profile_payload, CandidateProfileVersion)
    assert len(profile_payload.corrections) == 1
    assert profile_payload.corrections[0].note == REVIEW_NOTE
    assert profile_payload.corrections[0].target_id == actors.gap_ids[0]


def test_refusals_and_structured_logs_carry_no_content_or_identifier_list(
    actors: Actors, capture: RecordingHandler
) -> None:
    """No refusal body or structured record carries content, and none enumerates A's identifiers."""
    client = actors.client
    b = actors.b
    a = actors.a

    def own_job() -> httpx.Response:
        """Read A's job input, one identifier the fresh redaction probes name."""
        return _get(client, a, _input_read_path(a.journey, actors.job_source))

    # Fresh representatives, so this test is not vacuous when it is the only one selected and the
    # refusal list collected by the other tests would otherwise be empty.
    _assert_denial(
        actors,
        capture,
        _get_denial(
            client,
            b,
            name="redaction-input-read",
            boundary="A redaction probe of the input read boundary.",
            foreign_path=_input_read_path(b.journey, actors.job_source),
            unknown_path=_input_read_path(b.journey, UNKNOWN_SOURCE),
            own_read=own_job,
            supplied=frozenset({actors.job_source}),
        ),
    )
    _assert_denial(
        actors,
        capture,
        _get_denial(
            client,
            b,
            name="redaction-status-read",
            boundary="A redaction probe of the analysis status boundary.",
            foreign_path=_status_path(b.journey, actors.job_run),
            unknown_path=_status_path(b.journey, UNKNOWN_RUN),
            own_read=lambda: _get(client, a, _status_path(a.journey, actors.job_run)),
            supplied=frozenset({actors.job_run}),
        ),
    )
    _assert_denial(
        actors,
        capture,
        _get_denial(
            client,
            b,
            name="redaction-review-read",
            boundary="A redaction probe of the review read boundary.",
            foreign_path=_review_read_path(b.journey, actors.gap_ids[0]),
            unknown_path=_review_read_path(b.journey, UNKNOWN_GAP),
            own_read=lambda: _get(client, a, _review_read_path(a.journey, actors.gap_ids[0])),
            supplied=frozenset({actors.gap_ids[0]}),
        ),
    )

    assert actors.refusals
    for case, body in actors.refusals:
        _assert_no_content(body, case)
        _assert_no_identifiers(body, actors.identifiers, case)
        assert not all(identifier in body for identifier in actors.identifiers), case

    assert capture.records, "the run must emit at least one structured record"
    for record in capture.records:
        text = _record_text(record)
        _assert_no_content(text, "structured-log")
        named = [identifier for identifier in actors.minted if identifier in text]
        assert len(named) <= 1, ("structured-log listed several records", named)
        assert not all(identifier in text for identifier in actors.identifiers), (
            "structured-log listed the whole identifier set"
        )
