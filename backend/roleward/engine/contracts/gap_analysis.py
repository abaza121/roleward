"""The version-3 private gap analysis record (IDD §5.2; ADR-017 decision 2).

IDD §5.2 keeps a role gap classification "a separate projection" over the five classes supported,
transferable/needs validation, partially supported, confirmed learning gap and unknown. I0 published
that projection as `GapRecord` with a candidate-evidence link, because the classification vocabulary
was written when assessment evidence was the only thing a gap could rest on. Plan §5's candidate
evidence decision (option A at CP7) separates two questions the v1 record fused:

* **Classification** — how far candidate experience covers one requirement. Still the five IDD §5.2
  classes, unchanged, plus ADR-017 decision 2's `suspected` verification request.
* **Basis** — what the analysis actually rests on: a documented claim, an inferred transfer, the
  learner's own report, or nothing at all. This is a closed independent field, never derived from
  the classification and never derived by it.

The versioned record, `GapAnalysis`, is the same `gap:<uuid7>` record at a later contract version
rather than a second identifier space: a stored gap keeps one identity, and each version row of it
decodes through the model the store registers for that version. `GapRecord` keeps its fields, its
version and its evidence rules — no field added, narrowed or renamed — so every v1 document decodes
exactly as it did; the only addition is that the v1 model refuses the version-3 `suspected` class
its published document does not carry. Two published documents are frozen, because the sixth
classification widens a vocabulary both of them embed: `schema/v1/GapRecord.json` and
`schema/v2/GapAnalysis.json` keep their bytes, and this contract publishes version 3 in
`schema/v5/`.

Three rules shape the record.

**Documented experience is not assessment evidence.** IDD §5.1 calls a CV or LinkedIn export
"Documented claims of experience; not independently verified" and a candidate correction
"Self-reported knowledge or a disputed mapping; does not directly establish competence". Both are
claims, so a candidate claim supports an experience mapping here without an I4 assessment evidence
record. This module therefore carries no `evidence_ids`, no `Evidence` link, no method, assistance
or rubric field, and no `assessed` basis: `extra="forbid"` refuses them rather than storing an
assessment in a gap projection. Promotion policy stays with I4.

**Omission is unknown, never support.** T04 — "CV omits distributed systems" — must read unknown.
An unknown basis carries no claim and no source and pairs only with the unknown classification or
with `suspected`, the one other answer that asserts nothing; any other pair would report a skill the
CV never mentions as a classification the data does not support (IDD §5.1; ADR-017 decision 2).

**Transfer stays a hypothesis.** T05 — "CV shows game networking" — is a scoped transfer, not
mastery. `inferred_transfer` requires a `transfer_scope` (IDD §3.3 makes `TRANSFERABLE_TO` "Not
proof of competence; conditions required"), cites that edge as its mapping, and pairs with
`transferable_needs_validation` or with `suspected`: which of the two an analysis states is how it
says whether the transfer itself needs validating or whether the requirement may simply be unmet.
IDD §5.2 keeps `transferable_needs_validation` outside the evidence-backed classes, and `suspected`
is outside them too, so neither reads as mastery. Its claims are about the edge's `from_id` — the
related ability the transfer starts from — and never about the analysed skill, because the
documented experience that makes T05 a hypothesis is the related one; the analysed skill is only
the edge's target, which stays unproven.

**Lineage is exact.** The record pins the requirement record version, each candidate source
snapshot's identifier and version, and each competency claim's identifier and version. There is no
"latest" reference: every version is a required positive integer, and the mapping names the exact
IDD §3.3 edge (relation type plus both endpoints) that produced the analysis. `CompetencyClaim`
carries the claim grammar plan §5 F-03 published, so a claim reference is a `claim:<uuid7>` value
and never a re-spelled `profile:` or `experience:` identifier.

Failures keep D-06's closed vocabulary, like `claim.py` and `knowledge.py`. A record invariant
raises `ValueError` inside a model validator, which the document boundary reports as a typed
`ValidationError`; the cross-record check raises `ContractValidationError` with `INVALID_DOCUMENT`
and no payload text, and it runs before any write, so a refused analysis leaves no partial record.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Literal, Self

from pydantic import model_validator

from .base import StrictModel
from .claim import ClaimBasis, CompetencyClaim
from .enums import ErrorCode, RelationType
from .envelope import RecordVersion
from .ids import (
    ClaimId,
    GapId,
    ObjectiveId,
    PersistedId,
    RequirementId,
    SkillId,
    SourceId,
)
from .knowledge import ContractValidationError, KnowledgeStatus
from .requirements import (
    GapClassification,
    GapRationale,
    GapTransferScope,
    Requirement,
)
from .sources import SourceSnapshot

#: Wire contract version of the gap analysis record (ADR-017 decision 2).
#:
#: `StrictModel` keeps `CONTRACT_SCHEMA_VERSION` at 1 so the v1 wire documents stay byte-stable; a
#: gap analysis is the version event that adds a version of the same record rather than moving the
#: shared one. Version 2 published the typed basis and pinned lineage; version 3 adds the
#: `suspected` classification, which widens the vocabulary both `schema/v1/GapRecord.json` and
#: `schema/v2/GapAnalysis.json` embed. Those two documents therefore stay frozen at their
#: published bytes and this record publishes in `schema/v5/`.
GAP_ANALYSIS_SCHEMA_VERSION: Final[Literal[3]] = 3


class GapBasis(StrEnum):
    """What one gap analysis actually rests on, kept independent of its classification.

    The four members are the bases plan §5 names: documented, inferred transfer, self-report and
    unknown. Each is a row of IDD §5.1's evidence table or the absence of one, and none is an
    assessment result — that would be an I4 evidence record, which this contract deliberately
    cannot link.

    Attributes:
        DOCUMENTED: A stored authorised source states the candidate's claim of experience, for
            example a CV or LinkedIn export (IDD §5.1 "Documented claims of experience").
        INFERRED_TRANSFER: The analysis infers a possible transfer from a related ability. It is a
            hypothesis with a scope and rationale, never proof (IDD §3.3 `TRANSFERABLE_TO`; T05).
        SELF_REPORTED: The learner asserted the claim themselves, for example through a correction.
            It does not directly establish competence (IDD §5.1 "Candidate correction").
        UNKNOWN: Nothing was found or asserted. A CV that omits a skill means unknown, never a
            confirmed gap (IDD §5.1 "missing mention is unknown"; T04).
    """

    DOCUMENTED = "documented"  # IDD §5.1 "CV / LinkedIn export".
    INFERRED_TRANSFER = "inferred_transfer"  # IDD §3.3 `TRANSFERABLE_TO`; T05.
    SELF_REPORTED = "self_reported"  # IDD §5.1 "Candidate correction".
    UNKNOWN = "unknown"  # IDD §5.1 "missing mention is unknown"; T04.


#: Classifications that assert candidate experience covers (part of) the requirement.
#:
#: These two are the "positive matches" the card refuses without a supporting claim. A
#: `CONFIRMED_LEARNING_GAP` is deliberately absent: it asserts that experience does *not* cover the
#: requirement. `TRANSFERABLE_NEEDS_VALIDATION` is absent because IDD §3.3 makes a transfer "Not
#: proof of competence", and `SUSPECTED` and `UNKNOWN` assert nothing at all (T04; ADR-017
#: decision 2).
POSITIVE_GAP_CLASSIFICATIONS: Final[frozenset[GapClassification]] = frozenset(
    {
        GapClassification.SUPPORTED,
        GapClassification.PARTIALLY_SUPPORTED,
    }
)

#: The classification each basis can honestly support, closed and independent of the field types.
#:
#: The two fields stay separate values — nothing derives one from the other — but a pair outside
#: this table contradicts itself. A documented claim cannot establish a confirmed learning gap
#: (documentation states experience, not its absence), a self-report is not documentation (IDD
#: §5.1), an inferred transfer is `TRANSFERABLE_NEEDS_VALIDATION` or a `SUSPECTED` verification
#: request and never a supported gap (T05), and an unknown basis asserts nothing so only `UNKNOWN`
#: or `SUSPECTED` can sit beside it (T04). `SUSPECTED` is reachable from exactly those two bases,
#: because each of them already says the analysis makes no claim about coverage: a documented claim
#: or a self-report that produced a suspicion would be a claim the record does not carry (ADR-017
#: decision 2). `CONFIRMED_LEARNING_GAP` remains reachable through a self-report, because a learner
#: may state a limitation; I4 owns any assessment-backed gap, which would be another contract
#: version.
GAP_BASIS_CLASSIFICATIONS: Final[Mapping[GapBasis, frozenset[GapClassification]]] = (
    MappingProxyType(
        {
            GapBasis.DOCUMENTED: frozenset(
                {GapClassification.SUPPORTED, GapClassification.PARTIALLY_SUPPORTED}
            ),
            GapBasis.INFERRED_TRANSFER: frozenset(
                {
                    GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
                    GapClassification.SUSPECTED,
                }
            ),
            GapBasis.SELF_REPORTED: frozenset(
                {
                    GapClassification.SUPPORTED,
                    GapClassification.PARTIALLY_SUPPORTED,
                    GapClassification.CONFIRMED_LEARNING_GAP,
                }
            ),
            GapBasis.UNKNOWN: frozenset({GapClassification.UNKNOWN, GapClassification.SUSPECTED}),
        }
    )
)

#: The IDD §3.3 mapping edge each basis cites, keyed by basis.
#:
#: A documented, self-reported or unknown analysis cites the requirement's `MAPS_TO_SKILL` edge: the
#: gap exists because the requirement involves that skill. A transfer hypothesis cites the
#: `TRANSFERABLE_TO` edge from the related ability, whose target is the same skill. No other
#: relation can produce a gap, so the table is closed rather than a permissive "any edge" field.
GAP_BASIS_MAPPING_RELATIONS: Final[Mapping[GapBasis, RelationType]] = MappingProxyType(
    {
        GapBasis.DOCUMENTED: RelationType.MAPS_TO_SKILL,
        GapBasis.INFERRED_TRANSFER: RelationType.TRANSFERABLE_TO,
        GapBasis.SELF_REPORTED: RelationType.MAPS_TO_SKILL,
        GapBasis.UNKNOWN: RelationType.MAPS_TO_SKILL,
    }
)


class RequirementVersionRef(StrictModel):
    """The requirement a gap analysis is about, pinned to one record version.

    Attributes:
        id: `requirement:<uuid7>` identifier of the requirement.
        version: Record version the analysis pinned. Required and positive: the analysis never
            resolves "the latest requirement", because a later review would then silently change
            what an existing analysis meant (plan §5 lineage; IDD §3.2).
    """

    id: RequirementId
    version: RecordVersion


class SourceVersionRef(StrictModel):
    """One candidate source snapshot the analysis rests on, pinned to its version.

    Attributes:
        id: `source:<uuid7>` identifier of the captured snapshot.
        version: Source version the snapshot carries (LKRES §3), not a "latest" lookup. A gap
            analysis must stay reproducible after a newer source snapshot exists.
    """

    id: SourceId
    version: RecordVersion


class ClaimVersionRef(StrictModel):
    """One competency claim the analysis rests on, pinned to its record version.

    Attributes:
        id: `claim:<uuid7>` identifier published by the plan §5 F-03 contract event.
        version: Record version the analysis pinned; the application copies it from the authorised
            scoped read, so a claim corrected afterwards does not silently change this analysis.
    """

    id: ClaimId
    version: RecordVersion


class GapMappingRef(StrictModel):
    """The exact IDD §3.3 edge that produced one gap analysis.

    A relation has no identifier of its own; its identity is the ordered pair of typed endpoints
    under one closed relation type. Stating all three keeps the reference exact without inventing a
    relation identifier or a "latest edge" lookup.

    Attributes:
        relation_type: Closed relation type; a gap analysis cites `MAPS_TO_SKILL` or, for a transfer
            hypothesis, `TRANSFERABLE_TO`.
        from_id: D-04 identifier of the edge's from-end, in IDD §3.3 direction.
        to_id: D-04 identifier of the edge's to-end, which is the analysed skill.
    """

    relation_type: RelationType
    from_id: PersistedId
    to_id: PersistedId


class GapAnalysis(StrictModel):
    """One requirement analysed against the candidate, at contract version 3.

    This is a later schema version of the `gap:<uuid7>` record `GapRecord` publishes at version 1,
    not a second identifier space: both models are registered for the same stored record type, and
    the version a stored payload declares selects the model that decodes it.

    Attributes:
        schema_version: Wire contract version; always 3 for this record.
        id: `gap:<uuid7>` instance identifier, shared with the version-1 record.
        requirement: Requirement identifier and record version this analysis is about.
        skill_id: Canonical skill the requirement maps to, and the target of the mapping edge.
        objective_ids: Learning objectives that cover the requirement, when objectives exist yet.
        classification: One of the six gap classes: IDD §5.2's five plus ADR-017 decision 2's
            `SUSPECTED`, which asks for verification and asserts nothing.
        basis: What the classification rests on (documented, inferred transfer, self-report or
            unknown), independent of the classification itself.
        rationale: Why this classification and basis hold, including what remains unknown (Engine
            Spec §3.1 GapRecord "rationale"; IDD §5.1 "uncertainty").
        transfer_scope: Scope at which a transfer hypothesis holds; required exactly for an
            `INFERRED_TRANSFER` basis and refused for every other one (IDD §3.3; T05).
        mapping: The exact requirement-to-skill or transfer edge that produced the analysis.
        claim_refs: Competency claims the analysis rests on, each once, with its pinned version. A
            claim is a claim, not an assessment: it can support documented or self-reported
            experience without an I4 evidence record (IDD §5.1).
        source_refs: Candidate source snapshots the analysis rests on, each once, with its pinned
            version. A documented basis names at least one, and every source a cited claim rests on
            is pinned here too, so the lineage is complete (IDD §5.1).
        review_status: Review lifecycle of this analysis, reusing the shared `KnowledgeStatus`.
    """

    # The frozen base declares `Literal[1]`; see `CompetencyClaim.schema_version` for why narrowing
    # it is the version event itself and the single assignment check is suppressed rather than
    # giving the record a second base model that would stop it being a `StrictModel`.
    schema_version: Literal[3] = GAP_ANALYSIS_SCHEMA_VERSION  # type: ignore[assignment]
    id: GapId
    requirement: RequirementVersionRef
    skill_id: SkillId
    objective_ids: tuple[ObjectiveId, ...] = ()
    classification: GapClassification
    basis: GapBasis
    rationale: GapRationale
    transfer_scope: GapTransferScope | None = None
    mapping: GapMappingRef
    claim_refs: tuple[ClaimVersionRef, ...] = ()
    source_refs: tuple[SourceVersionRef, ...] = ()
    review_status: KnowledgeStatus

    @model_validator(mode="after")
    def _basis_classification_and_lineage_agree(self) -> Self:
        """Refuse a record whose basis, classification, scope and lineage contradict each other.

        The checks run in a fixed order so the first failure names the most fundamental problem: a
        repeated reference, then the basis/classification pair, then the support the basis requires,
        and finally the mapping edge the basis cites.

        Returns:
            The validated analysis unchanged.

        Raises:
            ValueError: If a claim or source reference is repeated, if the basis and classification
                cannot both be true, if a positive match carries no claim, if a documented basis
                carries no source or a self-report carries one, if the transfer scope is present on
                the wrong basis or missing from the right one, or if the mapping edge does not match
                the requirement, the skill or the basis.
        """
        self._require_distinct_refs()
        self._require_basis_matches_classification()
        self._require_support_for_basis()
        self._require_mapping_matches_basis()
        return self

    def _require_distinct_refs(self) -> None:
        """Refuse a claim or source listed twice, which would weight one record twice.

        Raises:
            ValueError: If two claim references share an identifier, or two source references do.
        """
        claim_ids = [ref.id for ref in self.claim_refs]
        if len(set(claim_ids)) != len(claim_ids):
            raise ValueError(
                "a gap analysis lists each claim once: IDD §3.2 gives a claim one identity, and a "
                "repeated link would weight one claim twice when the analysis is read."
            )
        source_ids = [ref.id for ref in self.source_refs]
        if len(set(source_ids)) != len(source_ids):
            raise ValueError(
                "a gap analysis lists each source snapshot once: LKRES §3 gives a snapshot one "
                "identity, and a repeated link would weight one document twice."
            )

    def _require_basis_matches_classification(self) -> None:
        """Refuse a basis/classification pair that contradicts itself.

        Raises:
            ValueError: If the pair is outside `GAP_BASIS_CLASSIFICATIONS`, naming the basis, the
                classification and the classes that basis can honestly support.
        """
        allowed = GAP_BASIS_CLASSIFICATIONS[self.basis]
        if self.classification not in allowed:
            supported = ", ".join(sorted(classification.value for classification in allowed))
            raise ValueError(
                f"{self.classification.value} cannot rest on the {self.basis.value} basis; that "
                f"basis supports {supported} only. IDD §5.1 keeps documented and self-reported "
                "claims distinct from assessed evidence, IDD §3.3 makes a transfer a scoped "
                "hypothesis rather than proof, and an omitted skill is unknown (T04, T05)."
            )

    def _require_support_for_basis(self) -> None:
        """Require exactly the claim and source references the stated basis implies.

        Raises:
            ValueError: If a positive match carries no claim, if any asserting basis carries no
                claim at all, if a documented basis carries no source, if a self-report carries a
                source, if an unknown basis carries either, or if a transfer scope is present on
                the wrong basis or missing from the right one.
        """
        if self.classification in POSITIVE_GAP_CLASSIFICATIONS and not self.claim_refs:
            raise ValueError(
                f"{self.classification.value} asserts that candidate experience covers the "
                "requirement, so it needs at least one competency claim. A documented CV statement "
                "or a self-report is a claim record, not an I4 assessment evidence record (IDD "
                "§5.1; plan §5 candidate evidence semantics)."
            )
        if self.basis is not GapBasis.UNKNOWN and not self.claim_refs:
            raise ValueError(
                f"the {self.basis.value} basis names the competency claim it rests on; without one "
                "the record would assert something about the candidate that no stored claim "
                "states, and IDD §5.1 keeps a claim distinct from assessment evidence."
            )
        if self.basis is GapBasis.DOCUMENTED and not self.source_refs:
            raise ValueError(
                "a documented basis names the stored source that states the claim: IDD §5.1 marks "
                "a CV or LinkedIn export as documented claims of experience, and without the "
                "source reference the record would assert documentation it does not carry."
            )
        if self.basis is GapBasis.SELF_REPORTED and self.source_refs:
            raise ValueError(
                "a self-reported basis names no source record; a claim a stored source states is "
                "documented, and carrying both would hide which basis the analysis actually has "
                "(IDD §5.1)."
            )
        if self.basis is GapBasis.UNKNOWN and (self.claim_refs or self.source_refs):
            raise ValueError(
                "an unknown basis names no claim and no source: IDD §5.1 makes an omitted skill "
                "unknown, and once a claim or a source supports something about the candidate the "
                "gap must be classified rather than reported as unknown (T04)."
            )
        is_transfer = self.basis is GapBasis.INFERRED_TRANSFER
        if is_transfer and self.transfer_scope is None:
            raise ValueError(
                "inferred_transfer requires a transfer_scope: IDD §3.3 makes TRANSFERABLE_TO 'Not "
                "proof of competence; conditions required', so a transfer hypothesis must state "
                "the scope it applies to (T05)."
            )
        if not is_transfer and self.transfer_scope is not None:
            raise ValueError(
                f"{self.basis.value} carries no transfer_scope: IDD §3.3 gives a transfer "
                "condition meaning only for a transfer hypothesis (T05)."
            )

    def _require_mapping_matches_basis(self) -> None:
        """Require the cited edge to be the one that produced this analysis.

        Raises:
            ValueError: If the mapping's target is not the analysed skill, if it is not the edge
                the basis cites, or if a `MAPS_TO_SKILL` edge does not start at the pinned
                requirement.
        """
        expected_relation = GAP_BASIS_MAPPING_RELATIONS[self.basis]
        if self.mapping.relation_type is not expected_relation:
            raise ValueError(
                f"a {self.basis.value} analysis cites the {expected_relation.value} edge; IDD §3.3 "
                f"gives {self.mapping.relation_type.value} no role in producing a gap."
            )
        if self.mapping.to_id != self.skill_id:
            raise ValueError(
                "the mapping edge must point at the analysed skill: IDD §3.3 makes MAPS_TO_SKILL "
                "point at the skill the requirement involves and TRANSFERABLE_TO point at the "
                "target ability, so an edge whose target is another skill cannot explain this gap."
            )
        if (
            expected_relation is RelationType.MAPS_TO_SKILL
            and self.mapping.from_id != self.requirement.id
        ):
            raise ValueError(
                "a MAPS_TO_SKILL edge starts at the requirement this analysis pins: IDD §3.3 "
                "defines the row as Requirement → Skill, so an edge from another node cannot be "
                "its mapping."
            )


def _index_claims(claims: Sequence[CompetencyClaim]) -> dict[str, CompetencyClaim]:
    """Index supplied claims by identifier, refusing a repeated one.

    Args:
        claims: Claims the caller read in its authorised scope, in any order.

    Returns:
        Claim identifier to claim, for the references the analysis may resolve.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the same claim identifier is supplied
            twice, because the caller's own change set must not make a resolution ambiguous.
    """
    indexed: dict[str, CompetencyClaim] = {}
    for claim in claims:
        if claim.id in indexed:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "two supplied claims share one identifier; D-04 issues a claim identifier once and "
                "never reassigns it, so a duplicate would make a reference ambiguous.",
            )
        indexed[claim.id] = claim
    return indexed


def _index_sources(sources: Sequence[SourceSnapshot]) -> dict[str, SourceSnapshot]:
    """Index supplied source snapshots by identifier, refusing a repeated one.

    Args:
        sources: Snapshots the caller read in its authorised scope, in any order.

    Returns:
        Snapshot identifier to snapshot, for the references the analysis may resolve.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the same snapshot identifier is
            supplied twice, because a reference could otherwise resolve to either version.
    """
    indexed: dict[str, SourceSnapshot] = {}
    for snapshot in sources:
        if snapshot.id in indexed:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "two supplied source snapshots share one identifier; LKRES §3 keeps one identity "
                "per snapshot, so a duplicate would make a version reference ambiguous.",
            )
        indexed[snapshot.id] = snapshot
    return indexed


def _require_claim_matches_analysis(
    ref: ClaimVersionRef, claim: CompetencyClaim, analysis: GapAnalysis
) -> None:
    """Check that one resolved claim can support this analysis.

    A documented, self-reported or unknown analysis rests on a claim about the analysed skill. An
    inferred transfer is the one basis that does not: IDD §3.3 and T05 rest it on documented
    experience of a *related* ability, so its claims must be about the mapping edge's `from_id` —
    the skill the `TRANSFERABLE_TO` edge starts from — and must be source-backed. That branch stays
    narrow: `_require_mapping_matches_basis` already proved the edge is `TRANSFERABLE_TO` and that
    its `to_id` is the analysed skill, so nothing here widens the relation or the target.

    Args:
        ref: The claim reference the analysis carries; its version is the pin the caller copied.
        claim: The claim the reference resolved to inside the caller's scope.
        analysis: The analysis being validated.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the claim is about the wrong skill
            for this basis — another skill for a documented, self-reported or unknown analysis, or
            anything but the related ability for a transfer — or when its basis cannot support the
            analysis's basis. A self-report never documents, and a source-backed claim is not a
            self-report.
    """
    if analysis.basis is GapBasis.INFERRED_TRANSFER:
        if claim.skill_id != analysis.mapping.from_id:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"claim {ref.id} is not about the related ability this transfer starts from; IDD "
                "§3.3 and T05 rest a transfer on documented experience of the mapping's from-end, "
                "so a claim about the analysed skill or a third skill cannot support it.",
            )
        if claim.basis is not ClaimBasis.SOURCE_BACKED:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"claim {ref.id} is self-reported and cannot document the related ability a "
                "transfer rests on; IDD §5.1 separates a documented claim from a candidate "
                "correction, and T05 keeps the transfer a hypothesis over documented experience.",
            )
        return
    if claim.skill_id != analysis.skill_id:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"claim {ref.id} is about another skill; IDD §3.3 keeps ABOUT_SKILL pointing at the "
            "skill being claimed, so it cannot support a gap about this one.",
        )
    if analysis.basis is GapBasis.DOCUMENTED and claim.basis is not ClaimBasis.SOURCE_BACKED:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"claim {ref.id} is self-reported and cannot document experience; IDD §5.1 separates a "
            "documented claim from a candidate correction.",
        )
    if analysis.basis is GapBasis.SELF_REPORTED and claim.basis is not ClaimBasis.SELF_REPORTED:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"claim {ref.id} is source-backed and cannot be presented as a self-report; IDD §5.1 "
            "keeps a documented claim distinct from a candidate correction.",
        )


def validate_gap_analysis(
    analysis: GapAnalysis,
    *,
    requirement: Requirement,
    claims: Sequence[CompetencyClaim],
    sources: Sequence[SourceSnapshot],
) -> None:
    """Reject an analysis whose pinned references do not resolve inside the caller's scope.

    The model validator proves the record is internally consistent; this pure check proves its
    lineage. The caller passes the requirement and the claims and source snapshots it read through
    its authorised store scope, so a reference to another owner's claim or source is absent from
    these sequences and fails exactly like an unknown one — the same indistinguishable outcome D-06
    requires for a foreign read. Nothing is written here, so a refusal leaves no partial record.

    A source snapshot carries its own version, so its pin is verified exactly. A requirement or
    claim record version is assigned by the store and is not part of the contract payload: the
    analysis pins the version the caller read, and this check verifies the identity, subject and
    basis those payloads can prove. Staleness of the pin itself is the store's optimistic-version
    check, not a document defect.

    Args:
        analysis: Validated version-3 gap analysis whose lineage is checked.
        requirement: The requirement record the caller holds in scope.
        claims: The claims the caller holds in scope; only these may be referenced.
        sources: The source snapshots the caller holds in scope; only these may be referenced.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the requirement identity differs from
            the pinned one, when a claim or source reference does not resolve, when a source
            reference names another version than the supplied snapshot, when a claim is about the
            wrong skill for the analysis's basis (another skill for a documented, self-reported or
            unknown analysis, anything but the mapping's `from_id` for a transfer), when a claim's
            basis cannot support the analysis's basis, or when a claim's own source is missing
            from the analysis lineage.
    """
    if requirement.id != analysis.requirement.id:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            "the supplied requirement is not the one this analysis pins; the record state the "
            "version it analysed rather than reading whatever requirement is current.",
        )
    claims_by_id = _index_claims(claims)
    sources_by_id = _index_sources(sources)
    for claim_ref in analysis.claim_refs:
        claim = claims_by_id.get(claim_ref.id)
        if claim is None:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"claim reference {claim_ref.id} does not resolve in the caller's scope; an "
                "unknown claim and another owner's claim are refused identically (D-06).",
            )
        _require_claim_matches_analysis(claim_ref, claim, analysis)
    for source_ref in analysis.source_refs:
        snapshot = sources_by_id.get(source_ref.id)
        if snapshot is None:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"source reference {source_ref.id} does not resolve in the caller's scope; an "
                "unknown snapshot and another owner's snapshot are refused identically (D-06).",
            )
        if snapshot.version != source_ref.version:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"source reference {source_ref.id} pins version {source_ref.version} but the "
                f"supplied snapshot is version {snapshot.version}; a gap analysis keeps the exact "
                "version it analysed and never re-labels the newest one (LKRES §3).",
            )
    analysis_source_ids = {source_ref.id for source_ref in analysis.source_refs}
    for claim_ref in analysis.claim_refs:
        claim = claims_by_id[claim_ref.id]
        for source_id in claim.source_ids:
            if source_id not in analysis_source_ids:
                raise ContractValidationError(
                    ErrorCode.INVALID_DOCUMENT,
                    f"claim {claim_ref.id} rests on source {source_id} which the analysis does not "
                    "pin; documented experience must keep its exact source lineage (IDD §5.1).",
                )
