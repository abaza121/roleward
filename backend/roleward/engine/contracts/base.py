"""Base primitives every versioned Roleward contract model derives from.

The wire contract has one version number, `CONTRACT_SCHEMA_VERSION` (plan section 5). Every model
built on `StrictModel` rejects unknown fields, refuses mutation after construction and carries the
version as a literal, so a payload that claims another version, or adds a field nobody defined,
fails validation instead of being silently narrowed.
"""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

#: The single wire-contract schema version (plan section 5).
#:
#: Changing a wire-visible or persisted shape is a version event: raise this value and add a
#: `schema/v2/` set in a later task. Two versions must never share a value.
CONTRACT_SCHEMA_VERSION: Final[Literal[1]] = 1


class StrictModel(BaseModel):
    """Immutable, closed Pydantic v2 base for every Roleward contract model.

    Subclasses inherit three rules and must not override them: unknown fields are rejected
    (`extra="forbid"`), instances cannot be mutated after construction (`frozen=True`) and the
    payload carries `schema_version` as `Literal[1]`. Assignment validation stays off because a
    frozen model never assigns; turning it on would only pay validation cost for an error.

    `schema_version` defaults to the current contract version so a model never loses the version it
    belongs to, while a payload supplying another version still fails because the field is a
    literal.

    Attributes:
        schema_version: Wire contract version; always `1` in this milestone.
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        validate_assignment=False,
    )

    schema_version: Literal[1] = CONTRACT_SCHEMA_VERSION
