"""Base primitives every versioned Roleward contract model derives from.

The wire contract has one version number, `CONTRACT_SCHEMA_VERSION` (plan section 5). Every model
built on `StrictModel` rejects unknown fields, refuses mutation after construction and carries the
version as a literal, so a payload that claims another version, or adds a field nobody defined,
fails validation instead of being silently narrowed.

One digest and three provenance scalars live here because several contract modules share them and
none of them belongs to a single record. `ContentHash` with its `content_hash_of` helper is the
digest a derived document, an export or a deletion receipt publishes, so a later reader can detect
a change. `PolicyVersion`, `PromptVersion` and `ModelIdentifier` are the independent version and
provider strings plan section 5 keeps beside the wire contract version. None of them is a D-04
identifier: a policy or prompt version is never a prefix plus a UUID, and a model identifier is
provider configuration rather than engine-owned identity.
"""

from __future__ import annotations

import hashlib
from typing import Annotated, Final, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints

#: The single wire-contract schema version (plan section 5).
#:
#: Changing a wire-visible or persisted shape is a version event: raise this value and add a
#: `schema/v2/` set in a later task. Two versions must never share a value.
CONTRACT_SCHEMA_VERSION: Final[Literal[1]] = 1

#: Lowercase SHA-256 digest of one canonical byte sequence, as a derived artefact publishes it.
#:
#: The pattern fixes the encoding and the case, so two producers of the same document compare equal
#: as text as well as by digest. The algorithm is SHA-256 because every digest the engine already
#: stores (`content_hash`, the pack hash, a receipt) uses it. A digest is not an identifier: it
#: never addresses a record and is recomputed from the bytes rather than minted.
ContentHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

#: Version of one policy or rubric family, independent of the wire contract version.
#:
#: Plan section 5 keeps policy, prompt and rubric versions replaceable one at a time, so this is a
#: documented non-empty string (for example `evidence-policy/v1`) rather than an integer that would
#: imply the contract set moved with it.
PolicyVersion = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Version of one task prompt, for example `assessor/v1`.
#:
#: Prompt assets are versioned per task (plan section 7.4), and a stored evaluation, turn or smoke
#: report records the exact version it was produced from, so a later prompt change cannot rewrite an
#: earlier judgement.
PromptVersion = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Provider model identifier, for example a published deployment alias.
#:
#: Recorded for provenance only, never to select a model at runtime: composition reads the model
#: from server-side settings, so a stored record cannot redirect a call. It is a documented string
#: because no specification fixes an identifier grammar for a provider's own model names.
ModelIdentifier = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]


def _reject_second_line(value: str) -> str:
    """Reject a line break in a text field a document inserts as one paragraph.

    Args:
        value: Text after its surrounding whitespace was stripped.

    Returns:
        The text unchanged when it is a single paragraph.

    Raises:
        ValueError: If the text contains a line break. A second line could open a Markdown block
            (heading, fence, table or list item) in a derived document, which would turn model
            prose into document structure (I2.02 "narratives are plain text"; ADR-006 renders no
            raw HTML).
    """
    if "\n" in value or "\r" in value:
        raise ValueError(
            "plain prose is a single paragraph: a line break could open a Markdown block inside "
            "the derived document, and I2.02 requires narratives to be plain text."
        )
    return value


#: Plain prose of one paragraph: a narrative, an assumption, a criterion, a rationale or a reason.
#:
#: The line-break rule is not cosmetic. Each of these strings is inserted into a rendered document
#: as a paragraph, so a value carrying a second line could open a heading, fence, table or list the
#: renderer would then interpret. Rejecting the break is the one control a contract can enforce
#: here; escaping stays with the renderer.
PlainProse = Annotated[
    str,
    StringConstraints(min_length=1, strip_whitespace=True),
    AfterValidator(_reject_second_line),
]

#: Body of one derived document section, appendix or prompt: Markdown the renderer produced.
DerivedMarkdown = Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]


def content_hash_of(text: str) -> str:
    """Return the lowercase SHA-256 digest of one canonical UTF-8 text.

    Args:
        text: Canonical text of a derived document, or a canonical JSON payload. Callers serialise
            deterministically first (sorted keys, no insignificant whitespace), because this helper
            hashes exactly the bytes it is given and adds no normalisation of its own.

    Returns:
        The 64-character lowercase hexadecimal digest, matching the `ContentHash` pattern.
    """
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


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
