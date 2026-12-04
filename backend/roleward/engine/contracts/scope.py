"""Authorisation scope carried separately from every payload.

`Scope` identifies the authenticated owner and, for a journey-bound operation, the journey. The
runtime builds it from the authenticated principal (plan section 5, Engine Spec section 3.1);
payloads never carry owner or journey fields, and this module deliberately offers no
`from_payload`-style helper so untrusted JSON cannot become an authorisation scope. Both fields are
required: an absent journey must be passed as an explicit `None`, so an owner-scoped call can never
silently widen into a journey-scoped or unscoped one.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import StringConstraints

from .base import StrictModel
from .ids import JourneyId

#: Authenticated principal identifier.
#:
#: D-04 fixes no grammar for an owner: the identifier belongs to the auth adapter (D-05/H1) and is
#: never accepted from a payload. Only emptiness is rejected here so a future auth adapter is not
#: blocked by an invented shape.
OwnerId = Annotated[str, StringConstraints(min_length=1)]


class Scope(StrictModel):
    """Immutable owner/journey authorisation scope with no default values.

    Attributes:
        owner_id: Authenticated owner (principal) identifier.
        journey_id: Journey the operation is bound to, or `None` for an owner-scoped operation.
            The field has no default, so every construction states the journey explicitly.
    """

    owner_id: OwnerId
    journey_id: JourneyId | None
