"""The application factory: the API composition root and nothing more.

`create_app(settings)` wires the transport to the engine and returns a configured FastAPI
application. It opens no database, creates no directory and contacts no provider, so building an
application for a test, an OpenAPI export or a process start has no side effect beyond reading the
prompt manifest, which is a packaged asset validated once at startup.

Three boundaries are deliberately visible here:

* **Explicit scope.** The only route that reaches the engine is `/api/v1/meta`, and it receives
  `DEV_SCOPE` — a development-only principal recorded in ADR-004 (D-05) — through the router
  closure. H1 replaces this constant with the session principal; no route reads a scope from a
  request body or a query parameter.
* **No import-time app.** This module defines no module-level `app`. Reading the environment at
  import would make importing the module a startup event and would let a developer's `.env` decide
  whether a test module can even be imported. The process entry point constructs `Settings` once
  (with `roleward.api.settings.load_settings`) and passes it to `create_app`.
* **No secret reachable from a route.** The settings object is not stored on the application and is
  not passed to a route. `create_app` copies only the mode and environment name into the meta
  context, so the provider key, base URL and model are not reachable from request handling at all.

The interactive documentation pages are disabled: they are HTML that needs inline scripts, while
every response on this origin carries a CSP that admits no script (plan section 8). The OpenAPI
document itself is still generated from the routes and is exported to a committed file by F2.
"""

from __future__ import annotations

import uuid
from typing import Final

from fastapi import FastAPI

from roleward.adapters.llm.scripted import load_prompt_manifest
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import dev_fixtures, health, meta
from roleward.api.routes.meta import MetaContext, build_identifier
from roleward.api.settings import Settings
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.facade import OperationFacade

#: Development-only owner identifier for the I0 principal (ADR-004, D-05).
#:
#: It exists to exercise scope and isolation, not to authenticate a person; H1 replaces it with the
#: identifier of the authenticated session. It is not a secret and grants nothing beyond the
#: synthetic data this milestone serves.
DEV_PRINCIPAL_OWNER_ID: Final[str] = "dev-principal"

#: Scope every I0 route uses when it reaches the engine. Journey-bound operations pass the journey
#: explicitly once one exists; at I0 the only operation is shared knowledge, so the journey is
#: explicitly `None` rather than absent.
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


def create_app(settings: Settings) -> FastAPI:
    """Build the HTTP application for one validated configuration.

    Args:
        settings: Validated, frozen settings. They are read here, not stored, and only the derived
            non-secret mode and environment name are handed to the meta route.

    Returns:
        A configured application with the strict security headers, the request-ID and access-log
        middleware, the failure-envelope handlers and the liveness and meta routes. No database
        connection is opened and no external call is made.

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
    )
    # The middleware stack is installed before the handlers so registration order stays visible in
    # one place; Starlette builds it on first use.
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(health.router)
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
