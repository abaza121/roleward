"""Unmounted catalogue routes: the reviewed skills and the reviewed goal templates.

Two paths under `/api/v1`, the transport mapping the technical design proposes for the shared
vocabulary the goal picker reads (plan §7.3):

* **`GET /skills`** answers the reviewed skill-and-concept catalogue — one entry per reviewed seed
  entry with its canonical identifier, label, definition, domain, applicability and review status.
* **`GET /goal-templates`** answers the reviewed goal-template catalogue — one template per reviewed
  template with its goal type, title, summary, its version and its canonical targets.

Both are shared reviewed knowledge, so both need a session and nothing else
----------------------------------------------------------------------------
A catalogue is not journey data and not owner data: it carries no profile, goal, note, source or
passage, so there is no scope to apply inside a statement and no identifier to check against the
caller's account. That is why these two routes depend on `require_session` rather than on
`principal_scope` or `journey_scope`: a signed-in owner is the whole authorisation requirement
(`list_skill_catalog` in plan §7.3 lists exactly that), and a request without a session is refused
by the same H1 dependency every other route uses, before this handler runs.

Neither read has anything to vary by caller, which is what makes them safe
-------------------------------------------------------------------------
No query parameter, body, header or path segment changes either document, so a refused request and a
successful one differ only in the session the caller presented. The responses still carry
`Cache-Control: private, no-store`: they are identical for every signed-in owner, but a shared cache
keyed on a cookie-authenticated URL is a cache that can serve one owner's session a page it never
asked for, and `private` states that no shared cache may store it. No ETag is published because
nothing here needs conditional revalidation — the documents change only when a reviewed file
changes, which is a deploy — and no entry value is a credential or a personal datum that
revalidation would protect.

The service arrives through one documented seam
-----------------------------------------------
`catalog_service` reads the application's `CatalogService` from `app.state` under
`CATALOG_SERVICE_ATTRIBUTE`, exactly as `application_readiness_surface` reads the readiness surface.
`create_app` composes none today, so a request that reached either path through the real factory
would be a start-up defect reported as `INTERNAL` rather than a missing document. The mount card
(W5.09a) binds the composed instance on that attribute and includes this router; this module adds no
route to `api/routes/__init__.py` and `create_app` mounts none of them, so the committed
`openapi.json` and the generated TypeScript client are unchanged by this card.

A refusal is typed, never a second envelope
-------------------------------------------
`401` without a session is the shared failure envelope `require_session` raises; an unreadable
service binding is `INTERNAL`; and a frame the document no longer satisfies is `INVALID_DOCUMENT`,
raised by the contract model rather than by this module. No route builds a failure body, and no
refusal echoes a submitted value — neither read accepts one.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import StringConstraints

from roleward.api.auth import require_session
from roleward.api.catalog import CatalogService
from roleward.api.errors import FailureEnvelope
from roleward.api.routes.auth import CACHE_CONTROL_HEADER
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.catalog import GoalTemplateCatalog, SkillCatalog
from roleward.engine.contracts.enums import OperationStatus

#: Prefix both catalogue routes carry. They are `/api/v1` roots rather than journey sub-resources,
#: because the documents are shared knowledge and naming a journey would imply a scope they lack.
ROUTER_PREFIX: Final[str] = "/api/v1"

#: Tag both routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "catalog"

#: Status both reads answer with, because each returned the reviewed document.
READ_STATUS: Final[int] = status.HTTP_200_OK

#: Cache directive both reads state.
#:
#: The `no-store` of every other read in this API, plus `private`: the two documents are identical
#: for every signed-in owner, but the URL they are served under is authenticated by a cookie, and a
#: shared cache that stored one would replay it to whichever request arrived next. `private` states
#: that only the caller's own client may keep the response.
CACHE_CONTROL_VALUE: Final[str] = "private, no-store"

#: Name the application's composed catalogue service is stored under on `app.state`.
CATALOG_SERVICE_ATTRIBUTE: Final[str] = "catalog_service"

#: Safe text an application without a composed service reports rather than serving a stale document.
MISSING_CATALOG_SERVICE_MESSAGE: Final[str] = (
    "this application holds no catalogue service; the mount card composes one over the loaded seed "
    "and goal catalogue onto app.state before the catalogue router is included"
)

#: Description of the 401 both routes document.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope. The catalogue is shared "
    "reviewed knowledge rather than journey data, so a session is the whole requirement and no "
    "journey or owner scope narrows it."
)

#: Description of the 500 both routes document.
INTERNAL_RESPONSE_DESCRIPTION: Final[str] = (
    "The application holds no composed catalogue service, or the committed document no longer "
    "satisfies its contract. Either is a start-up or data defect reported as a generic failure; no "
    "document text, value or identifier is echoed."
)

#: One non-blank response string; every rendered document name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class SkillCatalogEnvelope(StrictModel):
    """Success envelope of the reviewed skill-and-concept catalogue read.

    Attributes:
        status: Always `complete`.
        result: The reviewed catalogue document: its document version and every reviewed entry with
            its canonical identifier, label, definition, domain, applicability and review status.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: SkillCatalog


class GoalTemplateCatalogEnvelope(StrictModel):
    """Success envelope of the reviewed goal-template catalogue read.

    Attributes:
        status: Always `complete`.
        result: The reviewed template document: its document version and every reviewed template
            with its goal type, title, summary and canonical targets.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: GoalTemplateCatalog


def catalog_service(request: Request) -> CatalogService:
    """Return the catalogue service the application was composed with.

    Args:
        request: Request being handled. The mount card stores the composed service on `app.state`,
            so no module-level service exists and one process cannot serve two seeds.

    Returns:
        The application's catalogue service. Reading the attribute opens no connection, reads no
        file and calls no model: both documents were projected when the service was constructed.

    Raises:
        RuntimeError: If the application holds no service, which means this router was included by
            an application that did not compose one. That is a start-up defect reported as
            `INTERNAL`, not a learner outcome.

    Notes:
        The returned value is a `cast` rather than an `isinstance` check for the same reason
        `application_readiness_surface` casts: what matters is the two method contracts, and a
        runtime type check would assert the class a test chose rather than what it answers. A test
        application installs its own implementation on the same attribute and this accessor serves
        it unchanged.
    """
    service: object = getattr(request.app.state, CATALOG_SERVICE_ATTRIBUTE, None)
    if service is None:
        raise RuntimeError(MISSING_CATALOG_SERVICE_MESSAGE)
    return cast("CatalogService", service)


@router.get(
    "/skills",
    response_model=SkillCatalogEnvelope,
    status_code=READ_STATUS,
    operation_id="listSkillCatalog",
    summary="List the reviewed skill and concept catalogue",
    description=(
        "Read the reviewed shared vocabulary a goal picker chooses targets from: one entry per "
        "reviewed skill or concept, with its canonical `skill:<slug>` or `concept:<slug>` "
        "identifier, its label, its definition, the seeded domain it belongs to, where it applies "
        "and its review status. The document states the version of the reviewed catalogue it was "
        "read from, so a goal that pins it cannot be changed by a later content revision. Entries "
        "are ordered by canonical identifier. A `pending_review` entry is published as pending "
        "rather than hidden: the picker is where that decision is meant to be visible. The answer "
        "carries no owner, journey, profile, goal, note or passage text, and no parameter changes "
        "it."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
def list_skill_catalog(
    response: Response,
    service: Annotated[CatalogService, Depends(catalog_service)],
    _principal: Annotated[object, Depends(require_session)],
) -> SkillCatalogEnvelope:
    """Read the reviewed skill-and-concept catalogue.

    Args:
        response: Response the no-store header is attached to.
        service: The composed catalogue service this application serves.
        _principal: The authenticated session, resolved by `require_session`. It is depended on for
            the refusal and not read: the catalogue is shared knowledge, so who the caller is
            cannot change the document.

    Returns:
        The success envelope with the reviewed catalogue, uncacheable.

    Raises:
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    catalog = service.skills()
    response.headers[CACHE_CONTROL_HEADER] = CACHE_CONTROL_VALUE
    return SkillCatalogEnvelope(result=catalog)


@router.get(
    "/goal-templates",
    response_model=GoalTemplateCatalogEnvelope,
    status_code=READ_STATUS,
    operation_id="listGoalTemplates",
    summary="List the reviewed goal templates",
    description=(
        "Read the reviewed goal templates a project, new-stack or not-yet-analysed role goal "
        "starts from: one template per reviewed slug, with its closed goal type, its title, its "
        "summary, the version of the reviewed template document it was read from and its "
        "canonical targets. Each target names a canonical `skill:` identifier with the "
        "priority, the depth and the rationale the reviewed document states, so a target is "
        "authored preparation advice and never an employer requirement. Templates are ordered "
        "by goal type and slug, and each template's targets by skill identifier. The answer "
        "carries no employer, posting, requirement, owner, journey or learner content, and no "
        "parameter changes it."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
def list_goal_templates(
    response: Response,
    service: Annotated[CatalogService, Depends(catalog_service)],
    _principal: Annotated[object, Depends(require_session)],
) -> GoalTemplateCatalogEnvelope:
    """Read the reviewed goal-template catalogue.

    Args:
        response: Response the no-store header is attached to.
        service: The composed catalogue service this application serves.
        _principal: The authenticated session, resolved by `require_session`. It is depended on for
            the refusal and not read: the templates are shared knowledge, so who the caller is
            cannot change the document.

    Returns:
        The success envelope with the reviewed template catalogue, uncacheable.

    Raises:
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    catalog = service.templates()
    response.headers[CACHE_CONTROL_HEADER] = CACHE_CONTROL_VALUE
    return GoalTemplateCatalogEnvelope(result=catalog)


__all__ = [
    "CACHE_CONTROL_VALUE",
    "CATALOG_SERVICE_ATTRIBUTE",
    "GoalTemplateCatalogEnvelope",
    "MISSING_CATALOG_SERVICE_MESSAGE",
    "NonBlankText",
    "READ_STATUS",
    "ROUTER_PREFIX",
    "ROUTER_TAG",
    "SkillCatalogEnvelope",
    "catalog_service",
    "list_goal_templates",
    "list_skill_catalog",
    "router",
]
