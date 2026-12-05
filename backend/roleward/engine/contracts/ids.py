"""Identifier types for the two grammars D-04 chose (plan section 17.2).

Canonical knowledge identifiers are human-reviewable slugs (`skill:api-idempotency`) that are
created once and never renamed. Instance record identifiers are a type prefix plus a lowercase
UUIDv7 (`journey:0190f3...`) generated only by the `IdFactory` port; this module validates them and
never generates them. Both grammars are closed: a value matching neither is not a persisted
identifier, which is also how a call-scoped model `temporary_id` (`t1`, `r2`) is rejected rather
than silently mapped to a record.

Canonical values are NFKC-normalised and ASCII-lowercased before grammar validation, then capped at
64 characters including the prefix. Instance values are validated exactly as written so an
uppercase or non-v7 UUID cannot pass review unnoticed.

Contract version 2 adds one identifier to the instance side: `claim:<uuid7>` for the private
`CompetencyClaim` record IDD §3.2 defines (plan §5 F-03, owner option A, CP7). It is a versioned
event, not a re-spelling of D-04: the v1 prefixes, patterns and aliases are unchanged, `ClaimId` is
the one new grammar, and `PersistedId` stays the v1 union. That last part matters beyond taste —
the committed `schema/v1/*.json` files embed the v1 instance pattern byte-for-byte, so widening
`INSTANCE_ID_PREFIXES` would silently restate every v1 schema that names a persisted identifier.
A v2 consumer therefore opts in by naming `ClaimId`, and no caller can reach a claim identifier
through a permissive fallback.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Annotated, Final

from pydantic import BeforeValidator, StringConstraints

#: Maximum length of a canonical identifier, including its type prefix (plan section 17.2).
CANONICAL_ID_MAX_LENGTH: Final[int] = 64

#: Type prefixes shared knowledge may use (plan section 17.2, canonical grammar).
CANONICAL_ID_PREFIXES: Final[tuple[str, ...]] = (
    "skill",
    "concept",
    "technology",
    "role",
    "objective",
    "resource",
    "exercise",
    "rubric",
)

#: Type prefixes instance records may use (plan section 17.2, instance grammar).
INSTANCE_ID_PREFIXES: Final[tuple[str, ...]] = (
    "journey",
    "profile",
    "experience",
    "requirement",
    "gap",
    "plan",
    "activity",
    "session",
    "attempt",
    "evaluation",
    "evidence",
    "observation",
    "note",
    "pack",
    "source",
    "span",
    "run",
    "event",
)

#: Slug body every canonical identifier shares: lowercase words joined by single hyphens.
CANONICAL_SLUG_PATTERN: Final[str] = r"[a-z0-9]+(?:-[a-z0-9]+)*"

#: Lowercase UUIDv7 in canonical hyphenated form with the RFC 9562 variant nibble.
UUID7_PATTERN: Final[str] = r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"

#: Full canonical grammar with any allowed prefix (plan section 17.2).
CANONICAL_ID_PATTERN: Final[str] = (
    rf"^(?:{'|'.join(CANONICAL_ID_PREFIXES)}):{CANONICAL_SLUG_PATTERN}$"
)

#: Full instance grammar with any allowed prefix (plan section 17.2).
INSTANCE_ID_PATTERN: Final[str] = rf"^(?:{'|'.join(INSTANCE_ID_PREFIXES)}):{UUID7_PATTERN}$"

_CANONICAL_ID_REGEX: Final[re.Pattern[str]] = re.compile(CANONICAL_ID_PATTERN)
_INSTANCE_ID_REGEX: Final[re.Pattern[str]] = re.compile(INSTANCE_ID_PATTERN)


def normalise_canonical_id(value: str) -> str:
    """Normalise a raw canonical identifier per D-04 before grammar validation.

    Args:
        value: Candidate identifier exactly as supplied by a caller or fixture.

    Returns:
        The value NFKC-normalised and lowercase. The result still has to match the canonical
        grammar; normalisation never supplies a missing prefix or hyphen.
    """
    return unicodedata.normalize("NFKC", value).lower()


def _normalise_canonical_input(value: object) -> object:
    """Apply canonical normalisation to text and pass anything else through unchanged.

    Args:
        value: Candidate value handed to the pydantic before-validator.

    Returns:
        The normalised string for text input, otherwise the original value so the normal string
        type check reports the failure instead of this helper.
    """
    if not isinstance(value, str):
        return value
    return normalise_canonical_id(value)


def is_canonical_id(value: str) -> bool:
    """Report whether a value is a valid canonical knowledge identifier.

    Args:
        value: Candidate identifier; compared after D-04 normalisation.

    Returns:
        True when the normalised value matches the canonical grammar and length cap.
    """
    normalised = normalise_canonical_id(value)
    return (
        len(normalised) <= CANONICAL_ID_MAX_LENGTH
        and _CANONICAL_ID_REGEX.fullmatch(normalised) is not None
    )


def is_instance_id(value: str) -> bool:
    """Report whether a value is a valid instance record identifier.

    Args:
        value: Candidate identifier, validated exactly as written.

    Returns:
        True when the value is an allowed type prefix plus a lowercase UUIDv7.
    """
    return _INSTANCE_ID_REGEX.fullmatch(value) is not None


# Canonical knowledge identifiers, one alias per D-04 prefix. Each narrows the grammar to its own
# prefix so a `skill:` value can never be stored in a concept record.
#
# `StringConstraints` deliberately precedes `BeforeValidator`: pydantic treats the metadata in
# order, and a before-validator in front of the constraints turns the identifier into a
# function-wrapped string whose exported JSON Schema keeps `maxLength` but silently drops
# `pattern`. The wire contract must carry the grammar (F-05), so the constraint stays inside the
# string schema and the normaliser wraps it. Validation order is unchanged either way: the
# before-validator still normalises before the grammar and length checks run.
SkillId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^skill:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]
ConceptId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^concept:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]
TechnologyId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^technology:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]
RoleId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^role:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]
ObjectiveId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^objective:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]
ResourceId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^resource:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]
ExerciseId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^exercise:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]
RubricId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^rubric:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
    BeforeValidator(_normalise_canonical_input),
]

#: Any canonical identifier, for records that accept the whole shared vocabulary.
CanonicalId = Annotated[
    str,
    StringConstraints(pattern=CANONICAL_ID_PATTERN, max_length=CANONICAL_ID_MAX_LENGTH),
    BeforeValidator(_normalise_canonical_input),
]

# Instance record identifiers, one alias per D-04 prefix. The UUIDv7 itself is generated by the
# `IdFactory` port, never here.
JourneyId = Annotated[str, StringConstraints(pattern=rf"^journey:{UUID7_PATTERN}$")]
ProfileId = Annotated[str, StringConstraints(pattern=rf"^profile:{UUID7_PATTERN}$")]
ExperienceId = Annotated[str, StringConstraints(pattern=rf"^experience:{UUID7_PATTERN}$")]
RequirementId = Annotated[str, StringConstraints(pattern=rf"^requirement:{UUID7_PATTERN}$")]
GapId = Annotated[str, StringConstraints(pattern=rf"^gap:{UUID7_PATTERN}$")]
PlanId = Annotated[str, StringConstraints(pattern=rf"^plan:{UUID7_PATTERN}$")]
ActivityId = Annotated[str, StringConstraints(pattern=rf"^activity:{UUID7_PATTERN}$")]
SessionId = Annotated[str, StringConstraints(pattern=rf"^session:{UUID7_PATTERN}$")]
AttemptId = Annotated[str, StringConstraints(pattern=rf"^attempt:{UUID7_PATTERN}$")]
EvaluationId = Annotated[str, StringConstraints(pattern=rf"^evaluation:{UUID7_PATTERN}$")]
EvidenceId = Annotated[str, StringConstraints(pattern=rf"^evidence:{UUID7_PATTERN}$")]
ObservationId = Annotated[str, StringConstraints(pattern=rf"^observation:{UUID7_PATTERN}$")]
NoteId = Annotated[str, StringConstraints(pattern=rf"^note:{UUID7_PATTERN}$")]
PackId = Annotated[str, StringConstraints(pattern=rf"^pack:{UUID7_PATTERN}$")]
SourceId = Annotated[str, StringConstraints(pattern=rf"^source:{UUID7_PATTERN}$")]
SpanId = Annotated[str, StringConstraints(pattern=rf"^span:{UUID7_PATTERN}$")]
RunId = Annotated[str, StringConstraints(pattern=rf"^run:{UUID7_PATTERN}$")]
EventId = Annotated[str, StringConstraints(pattern=rf"^event:{UUID7_PATTERN}$")]

# Contract version 2 (plan §5 F-03): a competency claim is a private, independently referable
# record, so it needs an application-issued identifier of its own. The prefix stays out of
# `INSTANCE_ID_PREFIXES` on purpose — see the module docstring: v1 aliases and the committed v1
# schemas must not change, and there is exactly one v2 claim grammar rather than a widened v1 one.

#: Type prefix of a private competency claim from contract version 2 (plan §5 F-03 option A).
CLAIM_ID_PREFIX: Final[str] = "claim"

#: Full v2 claim grammar: the `claim:` prefix plus one lowercase UUIDv7 (plan §5 F-03).
CLAIM_ID_PATTERN: Final[str] = rf"^{CLAIM_ID_PREFIX}:{UUID7_PATTERN}$"

_CLAIM_ID_REGEX: Final[re.Pattern[str]] = re.compile(CLAIM_ID_PATTERN)


def is_claim_id(value: str) -> bool:
    """Report whether a value is a contract-version-2 competency claim identifier.

    Args:
        value: Candidate identifier, validated exactly as written; a claim identifier is never
            case-normalised, so an uppercase UUID cannot pass as an application-issued one.

    Returns:
        True when the value is `claim:` followed by a lowercase UUIDv7.
    """
    return _CLAIM_ID_REGEX.fullmatch(value) is not None


#: A competency claim identifier, narrowed to its own v2 prefix so a `claim:` value can never be
#: stored in a v1 record and a v1 value can never be stored as a claim. Generated by the
#: `IdFactory` port; this module validates and never generates.
ClaimId = Annotated[str, StringConstraints(pattern=CLAIM_ID_PATTERN)]

#: Any instance record identifier, for records that accept the whole instance vocabulary.
InstanceId = Annotated[str, StringConstraints(pattern=INSTANCE_ID_PATTERN)]

#: Any identifier that may be persisted: exactly one of D-04's two grammars.
PersistedId = CanonicalId | InstanceId
