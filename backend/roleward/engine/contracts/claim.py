"""The version-2 private competency claim contract (plan §5 F-03 option A; IDD §3.2).

IDD §3.2 defines `CompetencyClaim` as an "Assertion about a learner's skill" keyed by skill,
objective when applicable, scope and asserted level. IDD §3.3 makes it the target of
`CLAIMS_COMPETENCY`, the subject of `ABOUT_SKILL`, and the claim that `SUPPORTS`/`CONTRADICTS`
evidence argues for or against. D-04's instance grammar had no prefix for that record, so B2 refused
all four rows with `INVALID_DOCUMENT` and raised the grammar gap as F-03. The owner resolved it at
CP7 with option A: `claim:<uuid7>` is a contract-version-2 event, and a claim is a typed, private,
independently referable record. This module is that contract.

Three rules from the decision shape the module.

**v2, never a re-spelling of v1.** `ClaimId` is the only new grammar (see `ids.py`) and this record
declares contract version 2. No v1 prefix is renamed, narrowed or re-spelled, and the committed
`schema/v1/` set stays byte-stable while I1.10 publishes the v2 schema beside it. A v1 document
therefore decodes exactly as it did, and a claim can never travel disguised as a `profile:` or an
`experience:` value: those aliases still refuse it, and `ClaimId` refuses them.

**Private, and not a child of a profile version.** The record names the skill, scope, asserted
level, basis and the source records it rests on. It carries no owner, journey or schema field: plan
§5 makes authorisation scope runtime-owned, so the authenticated invocation supplies `Scope` and
payload JSON never does. It is not embedded in `CandidateProfileVersion` either: `CLAIMS_COMPETENCY`
records the profile-to-claim link from the profile side, so a claim keeps one identity while a
profile is corrected into a new version.

**Claim, not assessment.** IDD §3.3 says "Claim is not an assessment", and IDD §5.1 separates
documented experience from assessed ability. There is therefore no rubric, method, assistance,
evidence-strength or evaluation field here; those belong to `Evidence` and to I4's promotion policy,
and `extra="forbid"` refuses them instead of storing an assessment in the wrong record.

The four claim edges are described by `CLAIM_RELATION_ENDPOINTS`, derived from the IDD §3.3 table
in `knowledge.py` rather than hand-listed. That module's `ENDPOINT_KIND_PREFIXES` still maps
`CompetencyClaim` to no identifier prefix, because editing the v1 relation table is I1.14's card,
not this one; `claim_edge_endpoints` is where the claim layer can already name and validate its own
end of each row without touching the frozen table.

Failures keep D-06's closed vocabulary. A record invariant raises `ValueError` inside the pydantic
validator, which the document boundary reports as a typed `ValidationError` — the same shape
`profile.py` and `knowledge.py` use. The claim identifier and a claim change set, which an
application service sees directly, raise `ContractValidationError` with the existing
`INVALID_DOCUMENT` code; no new error code is introduced and no identifier text is repeated.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Final, Literal, Self

from pydantic import AwareDatetime, StringConstraints, model_validator

from .base import StrictModel
from .enums import ErrorCode, RelationType
from .ids import ClaimId, EvidenceId, ObjectiveId, ProfileId, SkillId, SourceId, is_claim_id
from .knowledge import (
    PREFIX_ENDPOINT_KINDS,
    RELATION_ENDPOINT_KINDS,
    ContractValidationError,
    EndpointKind,
)

#: Wire contract version of the claim record (plan §5 F-03, owner option A at CP7).
#:
#: `base.StrictModel` deliberately keeps `schema_version` at 1 so the v1 wire documents stay
#: byte-stable; the claim is the contract event that adds a version rather than moving the shared
#: one. I1.10 exports this record to `schema/v2/CompetencyClaim.json` beside the untouched v1 set.
CLAIM_SCHEMA_VERSION: Final[Literal[2]] = 2

#: Scope within which a claim is asserted, for example a target depth or a domain (IDD §3.2).
#:
#: Free text on the B2 precedent: no specification enumerates scopes, and IDD §3.3's `ABOUT_SKILL`
#: constraint requires only that the scope be retained, not that it be a closed vocabulary.
ClaimScope = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Level the learner asserts at that scope, in their or the reviewer's words (IDD §3.2).
#:
#: Text, deliberately not `SkillState`: the public state vocabulary is a projection built from
#: evidence (IDD §5.2), so a self-asserted level must not be able to select one. I4 owns any
#: translation of this text into policy.
AssertedLevel = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]


class ClaimBasis(StrEnum):
    """What a claim rests on, keeping documented and self-reported claims distinguishable.

    IDD §5.1's evidence table calls a CV/LinkedIn export "Documented claims of experience; not
    independently verified" and a candidate correction "Self-reported knowledge or a disputed
    mapping; does not directly establish competence". Neither is an assessment, and the owner's F-03
    resolution keeps them apart, so the record states which one it is instead of inferring it from
    whether a source happens to be attached.

    Attributes:
        SOURCE_BACKED: A stored, authorised source record states the claim; `source_ids` names it.
        SELF_REPORTED: The learner asserted the claim itself; no stored source states it.
    """

    SOURCE_BACKED = "source_backed"  # IDD §5.1 "CV / LinkedIn export".
    SELF_REPORTED = "self_reported"  # IDD §5.1 "Candidate correction".


class CompetencyClaim(StrictModel):
    """One unassessed assertion about a learner's skill (IDD §3.2 `CompetencyClaim`).

    Inherits the closed field set and immutability of `StrictModel` and redeclares the contract
    version as 2, which is the approved version event rather than a second set of base rules. The
    redeclaration is the one place in the package that narrows an inherited field: `StrictModel`
    pins version 1 so every v1 document and committed schema stays byte-stable, and the claim is the
    contract event that adds a version beside it rather than moving the shared one.

    Attributes:
        schema_version: Wire contract version; always 2 for this record.
        id: `claim:<uuid7>` version-2 identifier (plan §5 F-03); generated by the application.
        skill_id: Canonical skill the claim is about — the `ABOUT_SKILL` target (IDD §3.3).
        objective_id: Objective the claim answers, when it answers one (IDD §3.2 "objectiveId if
            applicable").
        scope: Scope within which the claim holds (IDD §3.2 "scope"); `ABOUT_SKILL` must retain it
            (IDD §3.3).
        asserted_level: Level the learner asserts at that scope (IDD §3.2 "asserted level").
        basis: Whether a stored source states the claim or the learner reported it.
        source_ids: Authorised source records that state a `SOURCE_BACKED` claim, each once.
        asserted_at: When the claim was made; must carry a timezone.
    """

    # The frozen base declares `Literal[1]`; both checkers model a pydantic field as a mutable
    # attribute, so they call this narrowing an incompatible override even though the model is
    # frozen and the value is the version event itself. Suppressing exactly that assignment check is
    # cheaper and narrower than giving the record a second base model, which would stop it being a
    # `StrictModel` for storage and schema export.
    schema_version: Literal[2] = CLAIM_SCHEMA_VERSION  # type: ignore[assignment]
    id: ClaimId
    skill_id: SkillId
    objective_id: ObjectiveId | None = None
    scope: ClaimScope
    asserted_level: AssertedLevel
    basis: ClaimBasis
    source_ids: tuple[SourceId, ...] = ()
    asserted_at: AwareDatetime

    @model_validator(mode="after")
    def _basis_matches_the_source_links(self) -> Self:
        """Require exactly the source links the stated basis implies.

        The two bases are exclusive by definition rather than by convenience: a claim a stored
        source states is documented, and a claim no stored source states is the learner's own. A
        self-report carrying a source would be indistinguishable from documented evidence once the
        archive is read without the basis field.

        Returns:
            The validated claim unchanged.

        Raises:
            ValueError: If a `SOURCE_BACKED` claim names no source record, if a `SELF_REPORTED`
                claim names one, or if one source record is listed twice.
        """
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError(
                "a claim lists each source record once: IDD §3.2 gives a source one identity, "
                "and a repeated link would weight a single document twice when the claim is read."
            )
        if self.basis is ClaimBasis.SOURCE_BACKED and not self.source_ids:
            raise ValueError(
                "a source-backed claim must name the source record that states it; without one the "
                "basis field would assert documentation the payload does not carry (IDD §5.1)."
            )
        if self.basis is ClaimBasis.SELF_REPORTED and self.source_ids:
            raise ValueError(
                "a self-reported claim names no source record; a claim a stored source states is "
                "source-backed, and mixing the two hides which basis the claim actually has "
                "(IDD §5.1)."
            )
        return self


def parse_claim_id(value: object) -> str:
    """Validate an application-issued claim identifier and return it unchanged.

    This is the boundary helper an application service calls on an untrusted document before it
    mints or accepts a claim identifier. The pydantic alias reports the same grammar through a
    `ValidationError` that quotes the input; a temporary or lookalike identifier is untrusted text,
    so the typed failure here names the grammar and never repeats the submitted value.

    Args:
        value: Candidate identifier from a document, a tool argument or a model proposal.

    Returns:
        The identifier exactly as supplied, when it already matches the v2 claim grammar.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the value is not a `claim:` prefix
            followed by a lowercase UUIDv7.
    """
    if isinstance(value, str) and is_claim_id(value):
        return value
    raise ContractValidationError(
        ErrorCode.INVALID_DOCUMENT,
        "a competency claim identifier must be the application-issued form claim:<lowercase "
        "uuid7>; a call-scoped temporary id, another record's prefix or a lookalike is not a claim "
        "identifier.",
    )


#: Which field of an IDD §3.3 `Relation` carries one competency claim, keyed by relation type.
type ClaimEdgeEndpoint = Literal["from_id", "to_id"]


def _claim_relation_endpoints() -> dict[RelationType, ClaimEdgeEndpoint]:
    """Derive the IDD §3.3 rows that take a competency claim endpoint.

    Deriving the rows from `RELATION_ENDPOINT_KINDS` rather than listing them keeps one statement of
    the ontology: this table cannot disagree with `knowledge.py`, and a row that gains or loses a
    claim endpoint is followed here automatically.

    Returns:
        Relation type to the field that carries the claim identifier, for every row in which exactly
        one endpoint may be a `CompetencyClaim`.
    """
    endpoints: dict[RelationType, ClaimEdgeEndpoint] = {}
    for relation_type in RelationType:
        allowed_from, allowed_to = RELATION_ENDPOINT_KINDS[relation_type]
        claim_from = EndpointKind.COMPETENCY_CLAIM in allowed_from
        claim_to = EndpointKind.COMPETENCY_CLAIM in allowed_to
        # No IDD §3.3 row puts a claim at both ends, and one that did could not say which end a
        # single claim identifier belongs to. The table is closed, so this is a contract gap for
        # review, not a runtime branch to guess at.
        if claim_from and claim_to:
            continue
        if claim_from:
            endpoints[relation_type] = "from_id"
        elif claim_to:
            endpoints[relation_type] = "to_id"
    return endpoints


#: The four IDD §3.3 rows in which one endpoint is a competency claim, with that endpoint's field.
#:
#: `CLAIMS_COMPETENCY` points at the claim, `ABOUT_SKILL` is stated by the claim, and
#: `SUPPORTS`/`CONTRADICTS` point evidence at it. Immutable so no caller can add a row at runtime.
CLAIM_RELATION_ENDPOINTS: Final[Mapping[RelationType, ClaimEdgeEndpoint]] = MappingProxyType(
    _claim_relation_endpoints()
)


def _claim_relation_names() -> str:
    """Render the relation types that take a claim endpoint, in a stable order.

    Returns:
        The snake-case relation names joined by commas, sorted so the message is reproducible.
    """
    return ", ".join(sorted(relation_type.value for relation_type in CLAIM_RELATION_ENDPOINTS))


def _counterpart_kind_names(kinds: frozenset[EndpointKind]) -> str:
    """Render the endpoint kinds allowed at the other end of one claim row, sorted.

    Args:
        kinds: The row's endpoint kinds with `COMPETENCY_CLAIM` removed.

    Returns:
        The kind names as a bracketed comma-separated list, reproducible across runs.
    """
    return "[" + ", ".join(sorted(kind.value for kind in kinds)) + "]"


def claim_edge_endpoints(
    relation_type: RelationType,
    claim: CompetencyClaim,
    counterpart_id: ProfileId | SkillId | EvidenceId,
) -> tuple[str, str]:
    """Return the ordered `(from_id, to_id)` pair of one IDD §3.3 edge that takes a claim.

    The frozen v1 relation table cannot yet express a claim endpoint, so this function is the claim
    layer's own statement of the four rows: it puts the claim identifier on the end IDD §3.3 gives
    it, checks the other end against the same table, and keeps `ABOUT_SKILL` pointing at the skill
    the claim actually names. I1.14 folds the endpoint into `knowledge.py`; until then, a graph
    change set built here is the closest typed representation the contract layer can offer.

    Args:
        relation_type: Closed relation type; must appear in `CLAIM_RELATION_ENDPOINTS`.
        claim: Validated claim occupying its end of the edge.
        counterpart_id: Version-1 D-04 identifier of the other end, for example the profile version
            of `CLAIMS_COMPETENCY` or the evidence record of `SUPPORTS`/`CONTRADICTS`.

    Returns:
        The two identifiers in `Relation` field order, with the claim on the end IDD §3.3 assigns
        it — `to_id` for `CLAIMS_COMPETENCY`, `SUPPORTS` and `CONTRADICTS`, `from_id` for
        `ABOUT_SKILL`.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the relation takes no claim endpoint,
            when the counterpart identifier's kind is not the row's other endpoint kind, or when an
            `ABOUT_SKILL` edge names a skill the claim does not.
    """
    claim_end = CLAIM_RELATION_ENDPOINTS.get(relation_type)
    if claim_end is None:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{relation_type.value} takes no competency claim endpoint; IDD §3.3 puts a claim in "
            f"{_claim_relation_names()}.",
        )
    allowed_from, allowed_to = RELATION_ENDPOINT_KINDS[relation_type]
    counterpart_kinds = frozenset((allowed_from | allowed_to) - {EndpointKind.COMPETENCY_CLAIM})
    prefix, _, _ = counterpart_id.partition(":")
    # `PREFIX_ENDPOINT_KINDS` is the same prefix-to-kind map `validate_relation_graph` uses, so the
    # counterpart check here reads the IDD table instead of a second copy of it. An identifier whose
    # prefix is no endpoint kind (`journey`, `plan`, `run`) resolves to `None` and is refused.
    counterpart_kind = PREFIX_ENDPOINT_KINDS.get(prefix)
    if counterpart_kind not in counterpart_kinds:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{relation_type.value} needs a {_counterpart_kind_names(counterpart_kinds)} "
            "counterpart and the supplied identifier is not one; IDD §3.3 fixes both ends of the "
            "row.",
        )
    # `ABOUT_SKILL` is "Skill being claimed" (IDD §3.3), so the edge and the claim's own skill link
    # must agree; a mismatch would let one claim support an edge about a different competency.
    if relation_type is RelationType.ABOUT_SKILL and counterpart_id != claim.skill_id:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            "an ABOUT_SKILL edge must point at the skill the claim names; IDD §3.3 keeps the scope "
            "and asserted level on the claim that states it.",
        )
    if claim_end == "from_id":
        return (claim.id, counterpart_id)
    return (counterpart_id, claim.id)


def validate_claim_set(claims: Sequence[CompetencyClaim]) -> None:
    """Reject a claim change set that lists one identifier twice.

    Pure: no I/O, no storage and no mutation of the change set. A commit applies this check before
    it writes, following the `validate_relation_graph` and `validate_schedule` precedent, so a
    duplicate cannot reach storage where it would make a projection pick one claim arbitrarily.

    Args:
        claims: Claims of the proposed change set, in submission order.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when two claims share an identifier.
    """
    seen: set[str] = set()
    for claim in claims:
        if claim.id in seen:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "two claims share one identifier; D-04 issues a claim identifier once and never "
                "reassigns it, so a duplicate would let one claim silently replace another.",
            )
        seen.add(claim.id)
