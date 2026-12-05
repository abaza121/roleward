"""The application factory: the API composition root and nothing more.

`create_app(settings)` wires the transport to the engine and returns a configured FastAPI
application. It opens no database, creates no directory and contacts no provider, so building an
application for a test, an OpenAPI export or a process start has no side effect beyond reading the
prompt manifest, which is a packaged asset validated once at startup.

Three boundaries are deliberately visible here:

* **Explicit scope.** `/api/v1/meta` is the one route that still receives `DEV_SCOPE` through the
  router closure: a development-only principal recorded in ADR-004 (D-05) that exists to exercise
  the seam, authenticates nobody and grants no user data. Every authentication route in H1 resolves
  its own principal from the session cookie, so no route reads a scope from a request body, a query
  parameter or a header, and H2 adds the journey-scoped dependencies beside them.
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
document itself is still generated from the routes and is exported to a committed file by F2.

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
from typing import Final

from fastapi import FastAPI
from sqlalchemy import Engine

from roleward.adapters.llm.scripted import load_prompt_manifest
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.api.auth import SignInThrottle
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import auth, dev_fixtures, health, journeys, meta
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
        middleware, the failure-envelope handlers, the liveness and meta routes and the four
        authentication routes. No database connection is opened, no telemetry file or directory is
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
    application = FastAPI(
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
    application.include_router(health.router)
    application.include_router(auth.router)
    # The journey router is imported and mounted directly, so `routes/__init__.py` keeps listing
    # only the modules it documented before H2 and no package-level re-export has to change.
    application.include_router(journeys.router)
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
