"""The application factory: the API composition root and nothing more.

`create_app(settings)` wires the transport to the engine and returns a configured FastAPI
application. Building it opens no database, creates no directory and contacts no provider, so
building one for a test, an OpenAPI export or a process start has no side effect beyond reading the
prompt manifest, which is a packaged asset validated once at startup, and configuring how the input
audit record is delivered (see `i1_inputs.configure_audit_delivery`). What a *start* does is stated
below: the lifespan records the committed reviewed catalog before the first request is served.

Three boundaries are deliberately visible here:

* **Explicit scope.** `/api/v1/meta` is the one route that still receives `DEV_SCOPE` through the
  router closure: a development-only principal recorded in ADR-004 (D-05) that exists to exercise
  the seam, authenticates nobody and grants no user data. Every authentication route in H1 resolves
  its own principal from the session cookie, so no route reads a scope from a request body, a query
  parameter or a header, and H2 adds the journey-scoped dependencies beside them. The journey,
  input, analysis and review routers likewise take their owner and journey from the session and the
  path only, mounted here in every environment rather than behind the dev flag, so every
  authenticated route is scoped exactly as the journey routes are.
* **No import-time app.** This module defines no module-level `app`. Reading the environment at
  import would make importing the module a startup event and would let a developer's `.env` decide
  whether a test module can even be imported. The process entry point constructs `Settings` once
  (with `roleward.api.settings.load_settings`) and passes it to `create_app`.
* **No secret reachable from a route.** The settings object is not stored on the application and is
  not passed to a route. `create_app` copies only the mode and environment name into the meta
  context, so the provider key, base URL and model are not reachable from request handling at all.
  The database engine it does hold on `app.state` carries the configured file path and nothing else,
  the telemetry sink it holds carries the configured storage path that the local mode writes under,
  and the sign-in throttle it holds is a derived, secret-free collaborator: three integers and a
  clock, built from the auth settings rather than being the settings. None of them opens, creates or
  lists anything while the application is built.

The interactive documentation pages are disabled: they are HTML that needs inline scripts, while
every response on this origin carries a CSP that admits no script (plan section 8). The OpenAPI
document itself is still generated from the routes and is exported to a committed file by F2. The
application publishes it with every inline schema definition hoisted into `components.schemas`,
because a request body declared through `openapi_extra` carries document-root pointers that a path
item cannot resolve; without that step the pinned client generator refuses the document instead of
generating from it. The relocation changes no property, bound or description and repeats to the
same document.

The database engine is created once, held on the application and disposed in the lifespan. Creating
it opens no connection and creates no file, which is what keeps `create_app` side-effect free and
lets `/healthz` and `/api/v1/meta` answer on a host whose configured database does not exist. A
test that enters `with TestClient(...) as client` runs the lifespan and therefore releases the file
handle on every platform when the block exits.

The reviewed catalog is seeded by the lifespan, not by a request
----------------------------------------------------------------
The shared vocabulary every analyst attempt reads is the stored reviewed catalog, and nothing on a
request path writes it. The lifespan therefore records the committed seed document once, through
the catalog adapter's existing write seam and before the application serves its first request, so a
migrated database serves an analysis surface with a reviewed vocabulary whether or not a test ever
seeded it. The write is idempotent — the adapter reports an unchanged version instead of writing a
second one — so a restart over the same file adds nothing.

One failure is tolerated: a database that is not migrated. A process whose configured database file
does not exist, or records no migration revision, skips the seed with one structured record and
starts exactly as before, so `/healthz` and `/api/v1/meta` still answer on a host the migration gate
has not seen yet. Nothing else is caught: a present schema that refuses the seed fails the start
instead of serving a surface whose first analysis would be refused for want of a vocabulary.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Final, cast

from fastapi import FastAPI
from sqlalchemy import Engine, inspect

from roleward.adapters.llm.scripted import load_prompt_manifest
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.api.auth import SignInThrottle
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import (
    auth,
    dev_fixtures,
    health,
    i1_analysis,
    i1_inputs,
    i1_review,
    journeys,
    meta,
)
from roleward.api.routes.meta import MetaContext, build_identifier
from roleward.api.settings import Settings
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.knowledge_catalog import CatalogSeedReceipt, CatalogWrite
from roleward.engine.runtime.facade import OperationFacade

#: Development-only owner identifier for the meta probe (ADR-004, D-05).
#:
#: It exists to exercise scope and isolation in the one route that reaches the engine without a
#: session, and it authenticates nobody: `DEV_SCOPE` grants no user data, names no account and is
#: not accepted from any request. The authentication routes never use it.
DEV_PRINCIPAL_OWNER_ID: Final[str] = "dev-principal"

#: Scope the meta probe uses when it reaches the engine. Journey-bound operations pass the journey
#: explicitly once one exists; the meta probe is owner-scoped, so the journey is explicitly `None`
#: rather than absent.
DEV_SCOPE: Final[Scope] = Scope(owner_id=DEV_PRINCIPAL_OWNER_ID, journey_id=None)

#: Key of the JSON Schema definitions block pydantic emits beside an inline schema fragment.
INLINE_DEFINITIONS_KEY: Final[str] = "$defs"

#: Pointer prefix an inline fragment's nested-model references carry: document-root relative, so it
#: does not resolve from the path item the fragment is published under.
INLINE_DEFINITIONS_REF_PREFIX: Final[str] = "#/$defs/"

#: Pointer prefix a published component is referenced by.
COMPONENT_REF_PREFIX: Final[str] = "#/components/schemas/"

#: Table the migration gate reads its recorded revision from.
#:
#: Alembic creates and owns it, so its presence is the one fact that separates a migrated database
#: from a file the gate has never seen. The start-up seed asks for the same record the gate reports
#: rather than guessing from the database's size or from the tables it happens to find.
MIGRATION_RECORD_TABLE: Final[str] = "alembic_version"

#: Logger the one start-up catalog record is written to.
CATALOG_LOGGER_NAME: Final[str] = "roleward.api.catalog"

#: Event of the record a start writes when it stored the committed catalog for the first time.
CATALOG_SEEDED_EVENT: Final[str] = "catalog_seeded"

#: Event of the record a start writes when the committed catalog was already stored unchanged.
CATALOG_SEEDED_UNCHANGED_EVENT: Final[str] = "catalog_seeded_unchanged"

#: Event of the record a start writes when it skipped seeding an unmigrated database.
CATALOG_SEED_SKIPPED_EVENT: Final[str] = "catalog_seeded_skipped"

#: Fixed reason the skipped record carries.
#:
#: It names the one tolerated case, so an operator reads why the vocabulary is absent without the
#: record holding a database path, a statement or any reviewed text.
CATALOG_SEED_SKIP_REASON: Final[str] = "the database holds no migrated schema"

_CATALOG_LOGGER: Final[logging.Logger] = logging.getLogger(CATALOG_LOGGER_NAME)


def _schema_objects_with_inline_definitions(value: object) -> list[dict[str, object]]:
    """Collect every schema object in a JSON document that carries an inline `$defs` block.

    Args:
        value: Any value of the generated document; `create_app` passes the whole document.

    Returns:
        The mappings that hold a `$defs` member, outermost first. The list is materialised before
        the caller changes anything, so popping a block cannot disturb the traversal.
    """
    found: list[dict[str, object]] = []
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        children = list(mapping.values())
        if INLINE_DEFINITIONS_KEY in mapping:
            found.append(mapping)
    elif isinstance(value, list):
        children = list(cast("list[object]", value))
    else:
        return found
    for child in children:
        found.extend(_schema_objects_with_inline_definitions(child))
    return found


def _repoint_inline_definition_refs(value: object) -> None:
    """Point every inline definition reference at the component it was published as.

    Args:
        value: Any value of the generated document, mutated in place when it is a mapping or a
            list. A reference is only rewritten when it names an inline definition; a reference to
            a component, a scalar or an external document is left exactly as it was.
    """
    if isinstance(value, dict):
        mapping = cast("dict[str, object]", value)
        reference = mapping.get("$ref")
        if isinstance(reference, str) and reference.startswith(INLINE_DEFINITIONS_REF_PREFIX):
            mapping["$ref"] = COMPONENT_REF_PREFIX + reference.removeprefix(
                INLINE_DEFINITIONS_REF_PREFIX
            )
        children = list(mapping.values())
    elif isinstance(value, list):
        children = list(cast("list[object]", value))
    else:
        return
    for child in children:
        _repoint_inline_definition_refs(child)


def _hoist_inline_definitions(document: dict[str, object]) -> None:
    """Publish every inline `$defs` entry as a component schema and repoint its references.

    A request body declared through `openapi_extra` is a JSON Schema fragment that pydantic builds
    on its own, so its nested models sit under a local `$defs` block and are referenced with
    document-root pointers such as `#/$defs/PreviewProvenance`. Those pointers do not resolve from
    the path item the fragment is embedded in, which makes the pinned `openapi-typescript` refuse
    the document instead of generating a client from it. Hoisting each entry into
    `components.schemas` and rewriting the pointers relocates the same schemas: no property, bound,
    format or description changes, and the request body still describes exactly what the routes
    validate.

    Args:
        document: Generated OpenAPI document; mutated in place so the exporter, the committed file
            and a served document stay byte-comparable.

    Raises:
        RuntimeError: If `components` is not an object, an inline block is not an object, or a
            definition's name is already published with a different body. A real collision fails
            the publication loudly rather than publishing one schema under another's name.
    """
    components_value = document.setdefault("components", {})
    if not isinstance(components_value, dict):
        raise RuntimeError("the OpenAPI document's components member is not an object")
    schemas_value = cast("dict[str, object]", components_value).setdefault("schemas", {})
    if not isinstance(schemas_value, dict):
        raise RuntimeError("the OpenAPI document's components.schemas member is not an object")
    schemas = cast("dict[str, object]", schemas_value)
    for container in _schema_objects_with_inline_definitions(document):
        definitions_value = container.pop(INLINE_DEFINITIONS_KEY)
        if not isinstance(definitions_value, dict):
            raise RuntimeError("an inline schema definitions block is not an object")
        for name, definition in cast("dict[str, object]", definitions_value).items():
            published = schemas.get(name)
            if published is not None and published != definition:
                raise RuntimeError(
                    f"the inline schema definition {name!r} collides with a published component"
                )
            schemas[name] = definition
    _repoint_inline_definition_refs(document)


class _PublishingApplication(FastAPI):
    """Application whose generated document is dereferenceable by the pinned client generator.

    It changes no routing and no request handling; the only thing it adds is the publication step
    `_hoist_inline_definitions` performs, so a body declared through `openapi_extra` is published
    as reusable components rather than as pointers the document cannot resolve.
    """

    def openapi(self) -> dict[str, object]:
        """Generate the document and publish its inline definitions as component schemas.

        Returns:
            The application's OpenAPI document, cached by the base implementation, with every
            inline `$defs` block relocated to `components.schemas` and every pointer to it
            rewritten to the new location.
        """
        document = cast("dict[str, object]", super().openapi())
        _hoist_inline_definitions(document)
        return document


def new_run_id() -> RunId:
    """Mint one operation run identifier for the facade.

    Returns:
        A fresh lowercase `run:<uuid7>` value. D-04 requires identifiers to come from an injected
        authority; the ids port that will own this generation is not implemented in the tasks this
        shell depends on, so the composition root supplies the only implementation the API calls.
        It is replaced when that port lands, without changing a route.
    """
    return f"run:{uuid.uuid7()}"


def _migrated_schema_present(engine: Engine, database_path: Path) -> bool:
    """Report whether the configured database holds the migrated schema.

    Args:
        engine: Engine over the configured database. It is only opened for a file that already
            exists, because opening a SQLite path that names no file creates it.
        database_path: Configured database file, including `:memory:` or a path whose directory is
            absent.

    Returns:
        True when the file exists and records a migration revision. False for a database that is not
        migrated: a missing file, a file that is not a database yet, and the in-memory sentinel all
        report no schema.

    Notes:
        The probe reads the same record the migration gate reports and writes nothing: the inspector
        asks the schema whether `alembic_version` exists. A file that exists but holds no schema is
        therefore skipped as an unmigrated database instead of being seeded into an implicit file,
        and no directory or database file is created for a process that starts without one. A
        schema recorded at an older revision is reported as migrated — the tables the seed writes
        arrive in one revision — so an incomplete schema fails the seed rather than being skipped.
    """
    if not database_path.is_file():
        return False
    return inspect(engine).has_table(MIGRATION_RECORD_TABLE)


def _receipt_fields(receipt: CatalogSeedReceipt) -> dict[str, int]:
    """Build the closed field set of one start-up catalog record.

    Args:
        receipt: Receipt the seeding call returned for the committed document.

    Returns:
        The catalog version and the entry and claim counts of that version, so an operator can see
        what the start recorded without any database path, statement or reviewed text.
    """
    return {
        "catalog_version": receipt.catalog_version,
        "entry_count": receipt.entry_count,
        "alias_count": receipt.alias_count,
    }


def _seed_reviewed_catalog(engine: Engine, database_path: Path) -> None:
    """Record the committed reviewed catalog once, before the process serves a request.

    Args:
        engine: Engine the application holds for the configured database.
        database_path: Configured database file, used to recognise an unmigrated database without
            opening and thereby creating it.

    Raises:
        CatalogSeedConflict: If the stored version holds different content from the committed
            document. A reviewed version is immutable, so the start fails instead of overwriting it.
        CatalogWriteFailure: If the schema refuses a catalog row, in which case nothing of the
            version was stored.
        KnowledgeSeedError: If the committed seed document is missing, unreadable or invalid. That
            is a broken build, and a process must not serve an analysis surface without it.

    Notes:
        The write is only skipped when the migration gate has no record for the database, and the
        skip is one record that names the fixed reason. A second start over the same database asks
        the adapter for the same version, receives the no-op receipt, and writes nothing; the entry
        and claim counts are unchanged and the tables still hold one version.
    """
    if not _migrated_schema_present(engine, database_path):
        _CATALOG_LOGGER.info(CATALOG_SEED_SKIPPED_EVENT, extra={"reason": CATALOG_SEED_SKIP_REASON})
        return
    receipt = SqliteKnowledgeCatalog(engine).seed_committed_catalog()
    event = (
        CATALOG_SEEDED_EVENT
        if receipt.outcome is CatalogWrite.WRITTEN
        else CATALOG_SEEDED_UNCHANGED_EVENT
    )
    _CATALOG_LOGGER.info(event, extra=_receipt_fields(receipt))


def _build_lifespan(
    engine: Engine,
    database_path: Path,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build the application lifespan that seeds the catalog and releases the engine.

    Args:
        engine: The engine `create_app` created and stored on the application.
        database_path: Configured database file the engine was built for; the start-up seed reads
            it to tell an unmigrated database from a migrated one without creating a file.

    Returns:
        A lifespan that records the committed reviewed catalog at start-up and disposes the engine
        at shutdown. Disposal closes the pooled connections, which releases the SQLite file handle
        and checkpoints the WAL sidecar; it is a no-op for an engine that never opened a connection.

    Notes:
        The seed runs before the first request is served, because every analyst attempt reads the
        stored vocabulary and a request path must never write it. It is idempotent, so a restart
        over the same database is a no-op receipt rather than a second version. The one tolerated
        failure is an unmigrated database, which is skipped with one record so the process still
        answers `/healthz`; any other failure propagates out of startup.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None]:
        """Record the reviewed catalog, serve requests, then dispose the engine.

        Args:
            application: Application being served; unused, because the engine is captured here.

        Yields:
            Control while the process serves requests, only after the catalog write or its
            documented skip has completed.
        """
        del application
        _seed_reviewed_catalog(engine, database_path)
        try:
            yield
        finally:
            engine.dispose()

    return lifespan


def create_app(settings: Settings) -> FastAPI:
    """Build the HTTP application for one validated configuration.

    Args:
        settings: Validated, frozen settings. They are read here, not stored, and only the derived
            non-secret mode and environment name are handed to the meta route. The one value the
            application keeps is the database engine built from `settings.db_path`.

    Returns:
        A configured application with the strict security headers, the request-ID and access-log
        middleware, the failure-envelope handlers, the liveness and meta routes, the four
        authentication routes, the four journey routes, the four authenticated input routes — whose
        audit record is delivered under the default logging configuration — and the three analysis
        and two review routes. Building it opens no database connection, creates no telemetry file
        or directory and makes no external call; the lifespan it carries records the committed
        reviewed catalog once when the process starts serving, and skips that write on an
        unmigrated database.

    Raises:
        MissingFixtureError: If the packaged prompt manifest is absent. That is a broken build, and
            failing at startup is what keeps `/api/v1/meta` from reporting a version nothing
            verified.
        pydantic.ValidationError: If the prompt manifest does not satisfy its contract.
    """
    # Validate the prompt asset index once: a broken set fails the process, not a request.
    prompt_manifest = load_prompt_manifest()
    facade = OperationFacade(new_run_id=new_run_id)
    build_id = build_identifier()
    # Building the engine opens no connection and creates no file; the lifespan's catalog seed is
    # the first statement the process runs. Holding it on the application is what lets one lifespan
    # dispose it.
    engine = create_sqlite_engine(settings.db_path)
    application = _PublishingApplication(
        title="Roleward API",
        version=build_id,
        description=(
            "Job-specific, source-grounded learning workspace API. "
            "Errors use the documented failure envelope, never a traceback."
        ),
        docs_url=None,
        redoc_url=None,
        debug=False,
        lifespan=_build_lifespan(engine, settings.db_path),
    )
    application.state.engine = engine
    # One throttle per application: every request to this app shares the counters, and a caller that
    # built settings with different bounds (or a test) gets exactly the throttle those settings ask
    # for. It holds no secret, so no credential becomes reachable from request handling.
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    # The sink is selected from the closed mode and holds only the directory it may write under. The
    # `off` default installs a sink that discards every record, so this adds no file, directory or
    # log line to a default deployment.
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    # The middleware stack is installed before the handlers so registration order stays visible in
    # one place; Starlette builds it on first use.
    add_http_middleware(application)
    register_error_handlers(application)
    # The input audit record is an INFO event on its own logger, which the default root level would
    # discard. This sets that one logger's level and, when the process configured no logging at all,
    # gives it the handler that delivers it; no root level changes and no other logger starts
    # emitting, so building the application adds no unrelated log volume.
    i1_inputs.configure_audit_delivery()
    application.include_router(health.router)
    application.include_router(auth.router)
    # The journey router is imported and mounted directly, so `routes/__init__.py` keeps listing
    # only the modules it documented before H2 and no package-level re-export has to change.
    application.include_router(journeys.router)
    # The input router is mounted unconditionally, not behind `settings.is_dev`: its four routes
    # resolve the principal and the journey scope through the same session and CSRF dependencies
    # the journey routes use, so every environment serves them scoped and no environment serves an
    # unscoped variant. It is included after the journey router, whose `/journeys/{journey_id}`
    # pattern cannot match a path of the input collection's depth.
    application.include_router(i1_inputs.router)
    # The analysis and review routers are mounted the same unconditional way, and after the journey
    # router for the same reason: their paths are deeper than `/journeys/{journey_id}`, so the one
    # journey pattern cannot shadow them. Both resolve the principal, the CSRF token and the
    # journey scope through the session and the path before any data access, so no environment
    # serves them unscoped and none gains a dev-only variant. Mounting reaches no provider: the
    # analysis service resolves its gateway through the router's own dependency, which is the
    # committed scripted adapter.
    application.include_router(i1_analysis.router)
    application.include_router(i1_review.router)
    # The dev fixture routes are registered only in the `dev` environment, so elsewhere the paths
    # do not exist at all: the unknown-route handler answers with the same NOT_FOUND failure
    # envelope as any other missing resource, and nothing in the document hints at them.
    if settings.is_dev:
        application.include_router(dev_fixtures.router)
    application.include_router(
        meta.build_router(
            MetaContext(
                facade=facade,
                scope=DEV_SCOPE,
                environment=settings.env,
                mode=settings.llm_mode,
                prompt_manifest_version=prompt_manifest.manifest_version,
                build_id=build_id,
            )
        )
    )
    return application
