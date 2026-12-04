"""Liveness route.

`GET /healthz` answers one question only: is this process able to accept a request? It reads no
database, touches no filesystem and needs no setting, so the liveness probe keeps working while the
configured database file or storage directory does not exist and while the provider is unreachable.
A dependency check would make an orchestration probe restart a healthy process, and a settings value
would risk putting configuration on an unauthenticated route.

The route is deliberately outside `/api/v1`: liveness is infrastructure, not a versioned API
contract. `HealthResponse` is a strict model so the OpenAPI document F2 exports describes the body
exactly; the envelope's failure shape is applied only when this route fails, which at I0 it cannot.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter

from roleward.engine.contracts.base import StrictModel

router = APIRouter()


class HealthResponse(StrictModel):
    """Liveness document.

    Attributes:
        status: Always `ok`; a failing process cannot return this body.
    """

    status: Literal["ok"] = "ok"


@router.get(
    "/healthz",
    response_model=HealthResponse,
    summary="Report process liveness",
    description="Liveness only: no database, filesystem or provider is consulted.",
)
def healthz() -> HealthResponse:
    """Report that this process is alive.

    Returns:
        The static liveness document. The function performs no I/O at all, so it does not depend on
        the database, storage, prompt assets or provider configuration.
    """
    return HealthResponse()
