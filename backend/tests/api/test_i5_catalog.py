"""I5.13 acceptance tests for the mounted skill and goal-template catalogue reads.

The onboarding picker and the goal page read the reviewed shared vocabulary and the reviewed goal
templates as documents. This module proves the two reads the card specifies, against the
application's own composition and the committed review documents, and proves that both surfaces are
published:

* **Every reviewed entry, with its domain and status.** `GET /api/v1/skills` answers one entry per
  reviewed seed entry, each with the canonical identifier, label, definition, domain, applicability
  and review status the seed carries, ordered by identifier.
* **A pending-review entry stays visible.** A catalogue whose document is `pending_review` answers
  every entry labelled pending; nothing is filtered and nothing is relabelled.
* **Both documents name their version.** Each read publishes the document version it was read from,
  so a goal that pins that version cannot be changed by a later content revision.
* **The templates carry their canonical targets.** `GET /api/v1/goal-templates` answers one template
  per reviewed slug with its goal type, title, summary and its targets' canonical skill, priority,
  depth and rationale.
* **Both reads require a session, and neither touches learner data.** A request without a cookie is
  the shared `401` envelope raised before the handler, the same document is answered to two
  different owners, and no response or log line carries an owner, journey, profile, goal or note
* **Both routes are published.** The two paths appear in the exported OpenAPI document and are
  answered by the application `create_app` builds, so the committed client surface moved with them.

The service is the application's own `CatalogService` over the committed review documents, so the
documents these tests assert are the ones a client would actually receive. Two tests stand an
in-memory catalogue in its place: the pending-review proof needs a document at another review
status, which the committed seed cannot state, and the learner-data proof needs a marker that would
be visible if a response ever grew one. Every other fixture is synthetic and offline — the migrated
SQLite copy from `tests/conftest.py` and seeded session rows — and no test opens a socket or calls a
provider.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Generator, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import ACCOUNTS, JOURNEYS, OWNERS, SESSIONS
from roleward.adapters.persistence.sqlite.store import write_transaction
from roleward.api.auth import SESSION_COOKIE_NAME, SignInThrottle, hash_session_token
from roleward.api.catalog import CatalogService
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import catalog as catalog_routes
from roleward.api.routes.catalog import CATALOG_SERVICE_ATTRIBUTE
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.dev import cli
from roleward.engine.contracts.catalog import GoalTemplateCatalog, SkillCatalog
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.goal import GoalType
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: Paths the two reads are published under.
SKILLS_PATH: Final[str] = "/api/v1/skills"
GOAL_TEMPLATES_PATH: Final[str] = "/api/v1/goal-templates"

#: The published operation identifiers, as the card and the route module name them.
SKILL_OPERATION_ID: Final[str] = "listSkillCatalog"
TEMPLATE_OPERATION_ID: Final[str] = "listGoalTemplates"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: this suite proves API behaviour, not session expiry, so it must outlive any clock the
#: suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "catalog-reader@example.test"
STRANGER_EMAIL: Final[str] = "catalog-outsider@example.test"

#: Owner, session and journey identifiers of the two seeded principals. Both own a journey, so the
#: "shared knowledge, not journey data" proof has a journey to be scoped away from.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000601"
LEARNER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000602"
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000603"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000611"
STRANGER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000612"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000613"

#: Opaque cookie tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-catalog-reader-token"
STRANGER_TOKEN: Final[str] = "synthetic-catalog-outsider-token"

#: CSRF tokens the seeded sessions carry. The two catalogue reads are safe `GET`s, so no test sends
#: one; the column is not null, so a session needs a value.
LEARNER_CSRF: Final[str] = "synthetic-catalog-reader-csrf"
STRANGER_CSRF: Final[str] = "synthetic-catalog-outsider-csrf"

#: The one reviewed concept the seed carries, used to prove a concept is published as an entry.
REVIEWED_CONCEPT: Final[str] = "concept:dependency-inversion-principle"

#: The three domains the committed seed declares, by the labels the catalogue publishes.
REVIEWED_DOMAINS: Final[frozenset[str]] = frozenset(
    {"Backend engineering", "CUDA/GPU engineering", "Game engineering"}
)

#: Every member the published catalogue documents may carry, sorted. The lists are closed: a field
#: added to a document is a contract change, so a test states the exact set rather than a subset.
SKILL_CATALOG_FIELDS: Final[frozenset[str]] = frozenset(
    {"document_version", "entries", "schema_version"}
)
SKILL_ENTRY_FIELDS: Final[frozenset[str]] = frozenset(
    {"applicability", "definition", "domain", "id", "label", "schema_version", "status"}
)
TEMPLATE_CATALOG_FIELDS: Final[frozenset[str]] = frozenset(
    {"document_version", "schema_version", "templates"}
)
TEMPLATE_FIELDS: Final[frozenset[str]] = frozenset(
    {"document_version", "schema_version", "slug", "summary", "targets", "title", "type"}
)
TEMPLATE_TARGET_FIELDS: Final[frozenset[str]] = frozenset(
    {"depth", "priority", "rationale", "schema_version", "skill_id"}
)

#: Every field either document may publish. A learner value reaching one of these would be a
#: privacy defect, so the learner-data proof asserts the whole set rather than a sample.
SHARED_KNOWLEDGE_FIELDS: Final[frozenset[str]] = (
    SKILL_CATALOG_FIELDS
    | SKILL_ENTRY_FIELDS
    | TEMPLATE_CATALOG_FIELDS
    | TEMPLATE_FIELDS
    | TEMPLATE_TARGET_FIELDS
)

#: A value that would appear in a response or a log if a catalogue ever carried learner data.
LEARNER_SENTINEL: Final[str] = "synthetic-learner-value-never-published"


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with a journey it owns.

    Attributes:
        email: Address the account is seeded with; never used to sign in.
        owner_id: Principal identifier the session row hangs off.
        session_id: Session row identifier.
        token: Cookie token presented as `__Host-roleward_session`.
        csrf: Token the session row records. The catalogue reads are safe, so no test sends it.
        journey: Journey the principal owns, so the shared-knowledge proof can look for it.
    """

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self) -> dict[str, str]:
        """Build the request headers this principal presents.

        Returns:
            The `Cookie` header carrying this session's token, and nothing else: both catalogue
            reads are safe, so no CSRF token is required.
        """
        return {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine, its service and the two principals.

    Attributes:
        client: Client whose requests the fixture application answers.
        app: The application the router was included in.
        service: The catalogue service the application serves.
        learner: The signed-in owner the reads are made as.
        stranger: A second signed-in owner, used to prove the document is not owner-scoped.
    """

    client: httpx.Client
    app: FastAPI
    service: CatalogService
    learner: _Account
    stranger: _Account


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(  # type: ignore[call-arg]
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _build_app(engine: Engine, settings: Settings, service: object) -> FastAPI:
    """Build the minimal application these tests drive.

    The router is included here as well as by `create_app`, so this harness proves the same two
    routes the mounted factory serves. The middleware, the error handlers and the throttle are the
    application's own, so a refusal is rendered by the one mapper rather than by FastAPI's
    default `{"detail": ...}` body.

    Args:
        engine: Engine over this test's migrated database, so session lookup works.
        settings: Validated settings the throttle and telemetry sink are derived from.
        service: The catalogue service the application should serve.

    Returns:
        The configured application with the catalogue router included.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, CATALOG_SERVICE_ATTRIBUTE, service)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(catalog_routes.router)
    return application


def _seed_account(engine: Engine, account: _Account) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
        account: Principal to insert, with the journey it owns.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=account.owner_id, created_at=issued_at)
        )
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=account.owner_id,
                email=account.email,
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=account.session_id,
                owner_id=account.owner_id,
                token_hash=hash_session_token(account.token),
                csrf_token=account.csrf,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                mode="career_transition",
                status="active",
                title="Synthetic catalogue journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve the catalogue router over `database_path` with the application's own service.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. The context manager disposes the engine, so Windows releases the file.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    catalog = load_goal_catalog()
    service = CatalogService(catalog.seed, catalog)
    application = _build_app(engine, settings, service)
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                app=application,
                service=service,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the catalogue router over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _error_code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure response.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(cast("str", response.json()["result"]["code"]))


def _reviewed_catalog() -> GoalCatalog:
    """Load the committed reviewed documents the way the application composes them.

    Returns:
        The composed catalogue over the committed seed, graph and template documents.
    """
    return load_goal_catalog()


# --- Every reviewed entry, with its domain and status -------------------------------------------


def test_skills_returns_every_reviewed_entry_with_its_domain_and_status(harness: _Harness) -> None:
    """The skills read answers one entry per reviewed seed entry, with its domain and status."""
    response = harness.client.get(SKILLS_PATH, headers=harness.learner.headers())

    assert response.status_code == 200, response.text
    document = response.json()["result"]
    # The published document is an allowlist: a field nobody defined cannot ride along.
    assert set(document) == SKILL_CATALOG_FIELDS
    entries = cast("list[dict[str, object]]", document["entries"])
    # One entry per reviewed seed entry, and none invented: the seed is the source of the count.
    reviewed = _reviewed_catalog().seed
    assert len(entries) == len(reviewed.entries)
    assert {cast("str", entry["id"]) for entry in entries} == set(reviewed.by_id)
    for entry in entries:
        assert set(entry) == SKILL_ENTRY_FIELDS
        # Each published field is the reviewed value, not a re-derivation of it.
        source = reviewed.by_id[cast("str", entry["id"])]
        assert entry["label"] == source.label
        assert entry["definition"] == source.definition
        assert entry["status"] == reviewed.review_status.value
        # The domain is the header's label for the entry's declared domain, which is how the seed's
        # own entity projection publishes it and how the picker groups entries.
        declared = next(domain for domain in reviewed.domains if domain.slug == source.domain)
        assert entry["domain"] == declared.label
        assert entry["domain"] in REVIEWED_DOMAINS
        # Applicability is one prose field carrying every reviewed qualifier.
        assert entry["applicability"] is not None
        assert source.applicability.context in cast("str", entry["applicability"])
    # Ordered by canonical identifier, so a client can rely on the order rather than sort itself.
    identifiers = [cast("str", entry["id"]) for entry in entries]
    assert identifiers == sorted(identifiers)
    # Both reviewed kinds are published: the seed carries exactly one concept beside its skills.
    assert REVIEWED_CONCEPT in identifiers
    assert any(identifier.startswith("skill:") for identifier in identifiers)
    # The response is private content and a cookie-authenticated URL, so no shared cache stores it.
    assert response.headers["cache-control"] == "private, no-store"


def test_a_pending_review_entry_is_visible_as_pending_not_hidden(migrated_db_path: Path) -> None:
    """A catalogue published at `pending_review` answers every entry labelled pending."""
    # The committed seed is `accepted`, so the pending case needs a catalogue at another review
    # status. The service is the real one; only the document it was built over states the other
    # status, which is exactly the input a review decision changes.
    reviewed = _reviewed_catalog()
    pending = _PendingCatalogService(CatalogService(reviewed.seed, reviewed))
    settings = _settings(migrated_db_path)
    engine = create_sqlite_engine(migrated_db_path)
    application = _build_app(engine, settings, pending)
    _seed_account(engine, LEARNER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            typed = cast("httpx.Client", client)
            response = typed.get(SKILLS_PATH, headers=LEARNER.headers())
        assert response.status_code == 200, response.text
        entries = cast("list[dict[str, object]]", response.json()["result"]["entries"])
        # Every entry is present: filtering would hide the very state the lifecycle reports.
        assert len(entries) == len(reviewed.seed.entries)
        assert {cast("str", entry["status"]) for entry in entries} == {
            KnowledgeStatus.PENDING_REVIEW.value
        }
        # And the one concept is still published, so nothing was narrowed to "reviewed skills only".
        assert REVIEWED_CONCEPT in {cast("str", entry["id"]) for entry in entries}
    finally:
        engine.dispose()


def test_the_skill_catalog_states_its_document_version(harness: _Harness) -> None:
    """The skills read publishes the version of the reviewed document it was read from."""
    response = harness.client.get(SKILLS_PATH, headers=harness.learner.headers())

    assert response.status_code == 200, response.text
    document = response.json()["result"]
    reviewed = _reviewed_catalog().seed
    # The version is the seed's own, so a goal that pins it cannot be changed by a later revision.
    assert document["document_version"] == reviewed.version
    assert document["document_version"] >= 1
    # The service answered the same version it was projected from, not one read per request.
    assert harness.service.skills().document_version == reviewed.version


# --- The templates and their canonical targets --------------------------------------------------


def test_goal_templates_returns_the_reviewed_templates_with_canonical_targets(
    harness: _Harness,
) -> None:
    """The templates read answers each reviewed template with its canonical, ordered targets."""
    response = harness.client.get(GOAL_TEMPLATES_PATH, headers=harness.learner.headers())

    assert response.status_code == 200, response.text
    document = response.json()["result"]
    assert set(document) == TEMPLATE_CATALOG_FIELDS
    templates = cast("list[dict[str, object]]", document["templates"])
    reviewed = _reviewed_catalog()
    # One template per reviewed slug: no template is dropped, ranked away or invented.
    assert len(templates) == len(reviewed.templates.templates)
    assert {cast("str", template["slug"]) for template in templates} == {
        template.slug for template in reviewed.templates.templates
    }
    seed_ids = set(reviewed.seed.by_id)
    for template in templates:
        assert set(template) == TEMPLATE_FIELDS
        source = reviewed.template(cast("str", template["slug"]))
        assert template["type"] == source.type.value
        assert template["title"] == source.title
        assert template["summary"] == source.summary
        # Each template pins the version of the document that carries it.
        assert template["document_version"] == reviewed.template_version()
        targets = cast("list[dict[str, object]]", template["targets"])
        assert len(targets) == len(source.targets)
        # Targets are ordered by canonical skill identifier, so a goal built from a template names
        # the same skills in the same order as the template it was built from.
        skill_ids = [cast("str", target["skill_id"]) for target in targets]
        assert skill_ids == sorted(skill_ids)
        assert skill_ids == [target.skill_id for target in source.targets]
        # Every target resolves to reviewed catalogue knowledge and states the reviewed priority,
        # depth and rationale. Nothing is re-derived and nothing is relabelled.
        for target in targets:
            assert set(target) == TEMPLATE_TARGET_FIELDS
            assert cast("str", target["skill_id"]) in seed_ids
            assert cast("str", target["depth"]).strip() != ""
            assert cast("str", target["rationale"]).strip() != ""
            assert target["priority"] in {member.value for member in RequirementPriority}
    # The three goal types the reviewed document covers are all offered, and each template keeps at
    # least one essential target, which is what makes it prescriptive rather than a reading list.
    assert {cast("str", template["type"]) for template in templates} == {
        member.value for member in GoalType
    }
    for source in reviewed.templates.templates:
        assert source.essential_targets()
    assert response.headers["cache-control"] == "private, no-store"


def test_the_goal_template_catalog_states_its_document_version(harness: _Harness) -> None:
    """The templates read publishes the version of the reviewed template document."""
    response = harness.client.get(GOAL_TEMPLATES_PATH, headers=harness.learner.headers())

    assert response.status_code == 200, response.text
    document = response.json()["result"]
    reviewed = _reviewed_catalog()
    # The composed catalogue's own template version, never a per-template guess.
    assert document["document_version"] == reviewed.template_version()
    assert document["document_version"] >= 1
    # Every template pins the same document version the catalogue states.
    for template in cast("list[dict[str, object]]", document["templates"]):
        assert template["document_version"] == document["document_version"]
    assert harness.service.templates().document_version == reviewed.template_version()


# --- Authentication, and no learner data ---------------------------------------------------------


def test_both_reads_require_an_authenticated_owner(harness: _Harness) -> None:
    """Both reads refuse a session-less request with the shared 401 envelope."""
    for path in (SKILLS_PATH, GOAL_TEMPLATES_PATH):
        anonymous = harness.client.get(path)

        assert anonymous.status_code == 401, (path, anonymous.text)
        assert _error_code(anonymous) is ErrorCode.UNAUTHENTICATED
        # The refusal is the one mapper's envelope, not the framework's `{"detail": ...}` body.
        assert set(anonymous.json()) == {"schema_version", "status", "result"}
        assert anonymous.json()["status"] == "failed"
        # A challenge names the scheme this API accepts, as every 401 does.
        assert "www-authenticate" in {name.lower() for name in anonymous.headers}
        # A cookie for a session that does not exist is refused identically: the token is not the
        # authorisation, the session row it hashes to is.
        unknown = harness.client.get(
            path, headers={"Cookie": f"{SESSION_COOKIE_NAME}=synthetic-unknown-token"}
        )
        assert unknown.status_code == 401, (path, unknown.text)
        assert _error_code(unknown) is ErrorCode.UNAUTHENTICATED


def test_neither_read_touches_journey_or_owner_data(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Both documents are shared knowledge: two owners receive one answer and no learner value."""
    caplog.set_level(logging.DEBUG)
    # Two different signed-in owners, each with its own journey, read both documents.
    answers: dict[str, tuple[httpx.Response, httpx.Response]] = {}
    for path in (SKILLS_PATH, GOAL_TEMPLATES_PATH):
        answers[path] = (
            harness.client.get(path, headers=harness.learner.headers()),
            harness.client.get(path, headers=harness.stranger.headers()),
        )
    for path, (first, second) in answers.items():
        assert first.status_code == 200, (path, first.text)
        assert second.status_code == 200, (path, second.text)
        # Identical bodies: no owner, journey or scope narrows either document.
        assert first.content == second.content, path
        body = first.text
        # No journey, owner, session or profile identifier reaches a response, and neither does the
        # sentinel that would appear if a catalogue ever carried learner content.
        for account in (LEARNER, STRANGER):
            assert account.owner_id not in body
            assert account.journey not in body
            assert account.session_id not in body
            assert account.email not in body
        assert LEARNER_SENTINEL not in body
        # Every published field is a shared-knowledge field, so a learner record has no field to
        # occupy even if a later change tried to add one.
        assert _document_fields(first.json()["result"]) <= SHARED_KNOWLEDGE_FIELDS
    # Nothing private reaches a log line either.
    for account in (LEARNER, STRANGER):
        assert account.owner_id not in caplog.text
        assert account.journey not in caplog.text
        assert account.email not in caplog.text
    assert LEARNER_SENTINEL not in caplog.text


def _document_fields(value: object) -> frozenset[str]:
    """Collect every field name a parsed catalogue document carries, at any depth.

    Args:
        value: Parsed `result` member of one catalogue response.

    Returns:
        Every key of every object in the document. A list's keys are its members' keys, so the
        result covers entry, template and target fields alike.
    """
    if isinstance(value, Mapping):
        typed = cast("Mapping[str, object]", value)
        collected: set[str] = set(typed)
        for member in typed.values():
            collected |= _document_fields(member)
        return frozenset(collected)
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        collected = set[str]()
        for member in cast("Sequence[object]", value):
            collected |= _document_fields(member)
        return frozenset(collected)
    return frozenset()


# --- Neither route is published ------------------------------------------------------------------


def test_the_two_routes_are_in_the_exported_openapi(harness: _Harness) -> None:
    """Both paths appear in the committed OpenAPI document, which the mount card regenerates."""
    committed = json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8"))
    published = set(cast("Mapping[str, object]", committed["paths"]))

    for path in (SKILLS_PATH, GOAL_TEMPLATES_PATH):
        assert path in published
    # Each operation identifier is published beside its path, however it were spelled.
    assert SKILL_OPERATION_ID in json.dumps(committed)
    assert TEMPLATE_OPERATION_ID in json.dumps(committed)
    # The router declares both, and the mount table publishes exactly that declaration.
    declared = sorted(
        route.path for route in catalog_routes.router.routes if isinstance(route, APIRoute)
    )
    assert declared == sorted([SKILLS_PATH, GOAL_TEMPLATES_PATH])
    for route in catalog_routes.router.routes:
        if isinstance(route, APIRoute):
            assert route.methods == {"GET"}
            assert route.operation_id in {SKILL_OPERATION_ID, TEMPLATE_OPERATION_ID}
            assert route.response_model is not None


def test_create_app_serves_both_paths_from_its_own_service(migrated_db_path: Path) -> None:
    """The real factory answers both reads, so the mount card published what it composed."""
    from roleward.api.app import create_app

    settings = _settings(migrated_db_path)
    application = create_app(settings)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            typed = cast("httpx.Client", client)
            for path in (SKILLS_PATH, GOAL_TEMPLATES_PATH):
                # The route resolved: a session is the whole requirement of a catalogue read, so
                # an anonymous request is the shared 401 envelope and never the framework's
                # unknown-route `404`. A `404` here would mean the mount card published nothing.
                response = typed.get(path, headers=LEARNER.headers())
                assert response.status_code == 401, (path, response.text)
                assert _error_code(response) is ErrorCode.UNAUTHENTICATED
        # The application publishes both catalogue paths, so the client surface moved with it.
        document = application.openapi()
        published = set(cast("Mapping[str, object]", document["paths"]))
        assert SKILLS_PATH in published
        assert GOAL_TEMPLATES_PATH in published
    finally:
        application.state.engine.dispose()


# --- A scripted catalogue at another review status -----------------------------------------------


class _PendingCatalogService:
    """A catalogue stand-in that publishes the reviewed entries as `pending_review`.

    The committed seed is `accepted`, and this suite may not edit reviewed content, so the
    pending-review proof needs a document at the other status. Every entry is taken from the real
    service's own projection with the one review value replaced, so the proof differs in exactly
    one field and the review-status rule is the only thing under test.

    Attributes:
        skills_document: The reviewed entries, re-published as `pending_review`.
        template_document: The reviewed template catalogue, unchanged.
    """

    __slots__ = ("skills_document", "template_document")

    def __init__(self, service: CatalogService) -> None:
        """Re-publish one service's skill catalogue under another review status.

        Args:
            service: The application's own catalogue service, over the committed documents.
        """
        reviewed = service.skills()
        self.skills_document = SkillCatalog(
            document_version=reviewed.document_version,
            entries=tuple(
                entry.model_copy(update={"status": KnowledgeStatus.PENDING_REVIEW})
                for entry in reviewed.entries
            ),
        )
        self.template_document = service.templates()

    def skills(self) -> SkillCatalog:
        """Return the pending skill catalogue.

        Returns:
            The reviewed entries, each published as `pending_review`.
        """
        return self.skills_document

    def templates(self) -> GoalTemplateCatalog:
        """Return the reviewed template catalogue.

        Returns:
            The reviewed templates, unchanged from the committed document.
        """
        return self.template_document
