"""The application factory: the API composition root and nothing more.

`create_app(settings)` wires the transport to the engine and returns a configured FastAPI
application. It opens no database, creates no directory and contacts no provider, so building an
application for a test, an OpenAPI export or a process start has no side effect beyond reading the
prompt manifest, which is a packaged asset validated once at startup, and configuring how the input
audit record is delivered (see `i1_inputs.configure_audit_delivery`).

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
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Final, cast

from fastapi import FastAPI
from sqlalchemy import Engine

from roleward.adapters.llm.scripted import load_prompt_manifest
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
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


def _build_lifespan(
    engine: Engine,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build the application lifespan that releases the database engine.

    Args:
        engine: The engine `create_app` created and stored on the application.

    Returns:
        A lifespan whose shutdown disposes the engine. Disposal closes the pooled connections, which
        releases the SQLite file handle and checkpoints the WAL sidecar; it is a no-op for an engine
        that never opened a connection.

    Notes:
        Startup does nothing on purpose: a migration is a developer command, never an application
        startup step, so a process with an unmigrated database still starts and still answers
        `/healthz`. The lifespan exists only so the file handle is released deterministically.
    """

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncGenerator[None]:
        """Serve requests, then dispose the engine.

        Args:
            application: Application being served; unused, because the engine is captured here.

        Yields:
            Control while the process serves requests.
        """
        del application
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
        and two review routes. No database connection is opened, no telemetry file or directory is
        created and no external call is made.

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
    # Building the engine opens no connection and creates no file; the first statement a request
    # runs does that. Holding it on the application is what lets one lifespan dispose it.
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
        lifespan=_build_lifespan(engine),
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
