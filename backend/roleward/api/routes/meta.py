"""Meta route: what this build speaks, how it is configured and which features are on.

`GET /api/v1/meta` is the browser shell's one source for version and mode badges, and the handshake
a frontend can use before it trusts any response shape. It reports:

* the contract schema version and the exported contract names, taken from the engine's
  `describe_contracts` operation through `OperationFacade.execute` — the API composes the section
  from the facade's validated result rather than reading the contract manifest a second way;
* the prompt manifest version and the independent policy versions (plan section 5: prompt, rubric
  and policy versions move separately from the wire contract version);
* a build identifier, the `fixture`/`live` mode and the environment name;
* the feature flags this build can honour.

**No secret can appear here.** The route closure receives only non-secret, derived values: the mode,
the environment name, the build identifier, an integer manifest version and a `Scope`. It never
receives the `Settings` object, so the provider URL, model and above all the API key are not
reachable from the handler and cannot be serialised by accident. The flags are derived from those
values too, never from a client request.

The development principal is explicit: `build_router` is given the `Scope` the application
chose, and H1 replaces that scope with the session principal. No route reads a scope from the
request body or a query parameter.
"""

from __future__ import annotations

import importlib.metadata
from dataclasses import dataclass
from typing import Annotated, Final, Literal

from fastapi import APIRouter
from pydantic import Field, StringConstraints

from roleward.api.settings import DEV_ENVIRONMENT, LlmMode
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.notebook import SOURCE_POLICY_VERSION
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.facade import OperationFacade
from roleward.engine.runtime.operation_registry import (
    DESCRIBE_CONTRACTS,
    DescribeContractsResult,
)

#: Installed distribution whose version forms the build identifier.
DISTRIBUTION_NAME: Final[str] = "roleward"

#: Version reported when the package metadata is unavailable (a source tree without an install).
FALLBACK_VERSION: Final[str] = "0.0.0"


def build_identifier() -> str:
    """Return the build identifier the meta route reports.

    Returns:
        `roleward/<distribution version>`, for example `roleward/0.0.0`. The packaged distribution
        version is a real build fact; a release pipeline can replace this function's source with the
        commit identifier without adding a tenth environment variable to plan section 7. It is not a
        secret and not deployment-specific configuration.
    """
    try:
        version = importlib.metadata.version(DISTRIBUTION_NAME)
    except importlib.metadata.PackageNotFoundError:
        version = FALLBACK_VERSION
    return f"{DISTRIBUTION_NAME}/{version}"


class ContractSection(StrictModel):
    """Contract facts reported by the engine's `describe_contracts` operation.

    Attributes:
        contract_schema_version: The single wire-contract version this build speaks.
        exported_models: Exported contract names in manifest order; a client can compare its own
            generated set against it.
    """

    contract_schema_version: Literal[1] = CONTRACT_SCHEMA_VERSION
    exported_models: tuple[str, ...]


class PromptSection(StrictModel):
    """Prompt asset facts.

    Attributes:
        prompt_manifest_version: Version of `prompts/manifest.json`, loaded and validated once at
            application startup so a broken prompt set fails the process instead of a request.
    """

    prompt_manifest_version: int = Field(ge=1)


class PolicySection(StrictModel):
    """Independent policy versions the engine's contracts were written against (plan section 5).

    Attributes:
        evidence_policy_version: Evidence policy version recorded on projections. Enforcement is
            I4 work; the placeholder version is reported now so the UI cannot imply it is final.
        source_policy_version: Source selection policy version recorded on a lesson source pack.
    """

    evidence_policy_version: str
    source_policy_version: str


class FeatureFlags(StrictModel):
    """Feature flags this build can honour, derived from settings only.

    Attributes:
        dev_fixtures: Whether the dev-only fixture routes may be served. True only when the
            environment is exactly `dev`, so an unknown environment fails closed.
        live_provider: Whether a real provider endpoint is configured (`fixture` mode makes no
            HTTP call).
        streaming_chat: Whether this build serves a streamed tutor turn. True: one named event
            stream, `GET /api/v1/operations/{run_id}/events`, carries a tutor turn as provisional
            `text_delta` frames followed by the one validated `completed` frame, and
            `GET /api/v1/operations/{run_id}` is the documented polling fallback for a client that
            cannot hold the connection open.
    """

    dev_fixtures: bool
    live_provider: bool
    streaming_chat: bool


class MetaResponse(StrictModel):
    """The whole `/api/v1/meta` document.

    Attributes:
        contract: Contract version and exported names from the engine operation.
        prompts: Prompt manifest version.
        policies: Independent policy versions.
        build_id: Build identifier, for example `roleward/0.0.0`.
        mode: Provider mode, `fixture` or `live`.
        environment: Environment name the process was started with.
        feature_flags: Capabilities this build can honour.
    """

    contract: ContractSection
    prompts: PromptSection
    policies: PolicySection
    build_id: Annotated[str, StringConstraints(min_length=1)]
    mode: LlmMode
    environment: Annotated[str, StringConstraints(min_length=1)]
    feature_flags: FeatureFlags


@dataclass(frozen=True, slots=True)
class MetaContext:
    """Composition facts the meta handler needs, deliberately without the settings object.

    A frozen dataclass, not a contract model: it never crosses the wire and carries the facade and
    scope objects a strict model must not serialise.

    Attributes:
        facade: Operation facade backing the contract section, wired to `describe_contracts`.
        scope: Authorisation scope for the call. The application passes its dev principal at I0;
            H1 passes the session principal.
        environment: Environment name, used for the response and the dev-fixture flag.
        mode: Provider mode, used for the response and the live-provider flag.
        prompt_manifest_version: Validated prompt manifest version, read once at startup.
        build_id: Build identifier to report.
    """

    facade: OperationFacade
    scope: Scope
    environment: str
    mode: LlmMode
    prompt_manifest_version: int
    build_id: str


def _contract_section(context: MetaContext) -> ContractSection:
    """Run `describe_contracts` and validate its envelope result into the meta section.

    Args:
        context: Composition facts, including the facade and the explicit scope.

    Returns:
        The contract section built from the operation's validated result.

    Raises:
        pydantic.ValidationError: If the facade returned no result document for
            `describe_contracts`. That is a defect in the engine wiring, so it propagates to the
            catch-all handler and becomes a logged `INTERNAL` 500 instead of a plausible-looking
            meta document.
    """
    envelope = context.facade.execute(DESCRIBE_CONTRACTS, context.scope, {}, {})
    contracts = DescribeContractsResult.model_validate(envelope.result)
    return ContractSection(
        contract_schema_version=contracts.contract_schema_version,
        exported_models=contracts.exported_models,
    )


def _meta_response(context: MetaContext) -> MetaResponse:
    """Compose the meta document from the facade result and the already-derived facts.

    Args:
        context: Composition facts; contains no secret.

    Returns:
        The meta document.
    """
    return MetaResponse(
        contract=_contract_section(context),
        prompts=PromptSection(prompt_manifest_version=context.prompt_manifest_version),
        policies=PolicySection(
            evidence_policy_version=EVIDENCE_POLICY_VERSION,
            source_policy_version=SOURCE_POLICY_VERSION,
        ),
        build_id=context.build_id,
        mode=context.mode,
        environment=context.environment,
        feature_flags=FeatureFlags(
            dev_fixtures=context.environment == DEV_ENVIRONMENT,
            live_provider=context.mode == LlmMode.LIVE,
            # `sessions.build_router` serves `GET /api/v1/operations/{run_id}/events`, the SSE
            # stream that honours this flag; the web client consumes it.
            streaming_chat=True,
        ),
    )


def build_router(context: MetaContext) -> APIRouter:
    """Build the `/api/v1/meta` router bound to one application's composition facts.

    Args:
        context: Facade, explicit scope and derived non-secret facts. Binding them in a closure
            keeps the handler free of globals and prevents it from reading settings or a client
            supplied scope.

    Returns:
        A router serving `GET /api/v1/meta`.
    """
    router = APIRouter(prefix="/api/v1", tags=["operations"])

    @router.get(
        "/meta",
        response_model=MetaResponse,
        summary="Report build, contract and mode",
        description="Contract, prompt, policy, mode and feature facts for this build.",
    )
    def meta() -> MetaResponse:
        """Report this build's contract, prompt, policy, mode and feature facts.

        Returns:
            The meta document; it contains no secret, no provider URL and no payload text.
        """
        return _meta_response(context)

    return router
