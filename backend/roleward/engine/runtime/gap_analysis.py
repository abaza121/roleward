"""Deterministic gap policy: four bases, pinned lineage and no assessment dependency.

Engine Spec §4.2 puts `analyse_gaps` between requirement extraction and plan generation, IDD §7.1
step 4 makes it "map candidate experience to job requirements", and the card's deliverable is a
deterministic *application policy* rather than another model call. This module is that policy: it
reads what earlier I1 steps already validated — job requirements pinned to a record version,
candidate claims with their verified passages, the reviewed resolver decisions and, optionally, the
evidence records a caller has separately accepted — and returns one typed finding per analysed
(requirement, skill) pair. Nothing here reads a clock, draws a random value, opens a socket, calls a
provider or keeps state between calls, so the same inputs produce equal results.

A finding is a projection, not the stored record
------------------------------------------------
`roleward.engine.contracts.gap_analysis.GapAnalysis` is the version-2 stored record. It pins a
`gap:<uuid7>` identity and carries one rationale string; it has no field for the expected depth, the
supporting passage offsets, the residual uncertainty, the evidence identifiers or the recommended
diagnostic, all of which IDD §7.1 lists for a gap and the card asks this policy to retain. The
policy therefore returns `GapFinding` values: the contract's vocabulary and pinned references plus
exactly that retained detail. Minting the stored record — an application-issued gap identifier, the
review status and the objective links — stays with the composition card (I1.25), which is the only
place identifiers are issued (ADR-004 D-04). No identifier is generated here.

Four bases, visibly distinct
----------------------------
Each finding states what it actually rests on, using the closed `GapBasis` vocabulary the plan §5
candidate-evidence decision published. One finding carries one basis, and the four never blend:

* **documented** — a stored, authorised source states the candidate's claim of experience (IDD §5.1
  "Documented claims of experience"). The finding cites the claim identities and the exact source
  snapshot versions that state them. It is documentation, never independent verification, and it is
  not an I4 assessment.
* **inferred_transfer** — documented experience in a related ability plausibly reduces the effort of
  the requirement's skill. The finding is labelled a hypothesis, carries the transfer's conditions
  as its scope and cites `TRANSFERABLE_TO`; IDD §3.3 calls that row "Not proof of competence".
* **self_reported** — only the learner's own statement supports the finding (IDD §5.1 "Candidate
  correction"). It does not directly establish competence and names no source record.
* **unknown** — nothing mentions the skill. IDD §5.1 makes a missing mention unknown, and T04
  forbids reading an omission as a positive match *or* as a confirmed gap; the classification is
  therefore `unknown` and no claim, source, evidence or span is attached.

Precedence follows strength and never merges. A documented claim outranks a self-report about the
same skill, and the finding then cites only the documented claims; it does not also carry the
self-report's references, because one record states one basis. A self-report never becomes
documented, and an inferred transfer never becomes a supported gap and never cites accepted
evidence.

A transfer rests on documented experience
-----------------------------------------
T05 keeps "CV shows game networking" a scoped hypothesis. The policy only states a transfer when the
related ability itself is documented by a source-backed claim, because a hypothesis built on a
self-report would claim a transfer of experience the analysis does not hold. The related ability is
resolved through the reviewed resolver decisions, so the mapping edge it cites (`TRANSFERABLE_TO`
from that canonical skill to the analysed one) is exact rather than invented; a transfer whose
surfaces resolve ambiguously or not at all contributes nothing until review decides the mapping.

Accepted evidence is additional documentation, never mastery
------------------------------------------------------------
The card forbids this policy from depending on assessment infrastructure: no `Evidence` record, no
attempt and no rubric is required, and a documented finding is produced from a claim and its source
alone. When the caller supplies the evidence it has already accepted, the policy uses it in exactly
one way — as further documentation beside a documented basis whose skill it names and whose
direction supports the claim — and retains its identifier. Supplied evidence never creates a
documented basis where no claim exists, never lifts a self-report or a transfer, and never selects a
proficiency,
state or readiness verdict: `GapClassification` has no mastery member, and this module has no field
one could occupy. Contradicting evidence is not documentation and is left to I4's evidence policy,
which is also where any promotion decision lives.

Pinned lineage, and what is refused
-----------------------------------
Every reference a finding carries resolves inside the caller's supplied, authorised scope: the
requirement identity and record version, the claim identity and record version, the exact source
snapshot versions and the two typed endpoints of the mapping edge. There is no "latest" lookup, so a
later correction cannot silently change what an existing finding meant.

A caller's own change set cannot make a reference ambiguous. The policy refuses, with the existing
typed `ContractValidationError` and `INVALID_DOCUMENT` code and before anything is returned:

* a claim, source, transfer, requirement version or resolver decision the caller did not supply — an
  unseen reference is refused exactly like another owner's, which is the D-06 rule applied to the
  analysis inputs;
* one identifier supplied at two versions (a requirement, claim or snapshot pinned twice), because a
  reference could otherwise resolve to either;
* a basis outside `ClaimBasis`, or a claim presented with a basis its own validated finding does not
  state, which is the "invented basis" case — a re-labelled claim could otherwise dress a
  self-report as documentation;
* one requirement and skill analysed twice, because the result would weight one requirement twice.

A deferred resolver decision is not a failure of the analysis: a requirement whose reviewed mapping
is not a single `reuse` decision cannot be analysed, so the caller supplies the reviewed decision it
holds and the policy refuses anything else rather than choosing an owner itself (IDD §3.5 step 3,
T06).

Out of scope
------------
Review, correction and versioning of a finding are I1.24; turning a finding into a stored record and
reading it back is I1.25; deciding what an evidence record is worth is I4. This module writes
nothing, mutates no input (every input is a frozen value), and returns a value a caller may discard.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated, Final

from pydantic import StringConstraints

from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import Evidence, EvidenceClaimDirection
from roleward.engine.contracts.gap_analysis import (
    GAP_BASIS_CLASSIFICATIONS,
    GAP_BASIS_MAPPING_RELATIONS,
    ClaimVersionRef,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
)
from roleward.engine.contracts.ids import ClaimId, EvidenceId, SkillId
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.requirements import (
    GapClassification,
    GapRationale,
    GapTransferScope,
    Requirement,
    RequirementBasis,
    RequirementDepth,
    RequirementPriority,
)
from roleward.engine.contracts.sources import SourceSnapshot
from roleward.engine.ports.knowledge_catalog import normalise_alias_key
from roleward.engine.runtime.candidate_analysis import (
    ClaimFinding,
    TransferHypothesis,
    Uncertainty,
)
from roleward.engine.runtime.entity_resolver import EntityResolution, ResolutionOutcome
from roleward.engine.runtime.input_text import VerifiedSpan

#: Version of the policy this module applies (plan §5 "Extraction version identifiers").
#:
#: A substantive change to the precedence, the classification rule or the reason texts is a policy
#: change with its own version, so a stored analysis stays explainable by the policy behind it.
POLICY_VERSION: Final[str] = "gap-policy-v1"

#: Most items one analysis accepts in any single input collection.
#:
#: Every lookup in this module is bounded by the input sizes, and the extraction budgets already cap
#: them; this ceiling is a guard against an unbounded caller. A larger set is refused whole rather
#: than analysed in part, following the bounded-lookup rule the resolver applies.
MAX_INPUT_ITEMS: Final[int] = 512

#: What remains uncertain about one finding: one non-empty sentence, never a filler value.
GapUncertainty = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: The diagnostic or objective one finding recommends: one non-empty sentence.
RecommendationText = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

DOCUMENTED_RATIONALE: Final[str] = (
    "Claims {claims} state {skill} and the stored source snapshot(s) {sources} document them; the "
    "basis is documented experience, not an assessment and not independent verification."
)
PARTIAL_RATIONALE_SUFFIX: Final[str] = (
    " The extraction marked the documented coverage partial, so only part of the requirement is "
    "covered."
)
SELF_REPORTED_RATIONALE: Final[str] = (
    "The only claims about {skill} are the learner's own statements {claims}; no stored source "
    "documents them, so the basis is a self-report and never documentation."
)
LIMITATION_RATIONALE_SUFFIX: Final[str] = (
    " The learner states that the ability is missing, so the gap rests on that statement rather "
    "than on an inference from absent evidence."
)
TRANSFER_RATIONALE: Final[str] = (
    "Claims {claims} document the related ability {related}, which plausibly transfers to {skill} "
    "through the TRANSFERABLE_TO edge; the edge is a scoped hypothesis with conditions, not proof."
)
UNKNOWN_RATIONALE: Final[str] = (
    "No validated claim, transfer hypothesis or accepted evidence mentions {skill}; an omitted "
    "mention is unknown and is never read as a positive match or as a failure."
)

DOCUMENTED_UNCERTAINTY: Final[str] = (
    "Documented experience is not independently verified, and the depth the requirement states is "
    "unconfirmed by this analysis."
)
PARTIAL_UNCERTAINTY: Final[str] = (
    "The documented claim covers only part of the requirement, and the remainder is unestablished."
)
SELF_REPORTED_UNCERTAINTY: Final[str] = (
    "A self-report shows the learner's own view only; it does not directly establish competence."
)
TRANSFER_UNCERTAINTY: Final[str] = (
    "The transfer is a hypothesis that still needs validation; nothing here demonstrates the "
    "target ability."
)
UNKNOWN_UNCERTAINTY: Final[str] = (
    "Nothing was found either way, so the analysis asserts nothing about the candidate."
)

DOCUMENTED_DIAGNOSTIC: Final[str] = (
    "Ask for one worked example at the depth the requirement states, and check whether the "
    "learner's own account goes beyond the documented claim."
)
DOCUMENTED_OBJECTIVE: Final[str] = (
    "Plan one objective that covers the part of the requirement the documented claim leaves open, "
    "and record its result as new evidence rather than an assumed level."
)
SELF_REPORTED_DIAGNOSTIC: Final[str] = (
    "Ask a concrete question that working knowledge of the requirement answers, so the learner's "
    "own statement is checked rather than accepted as documentation."
)
SELF_REPORTED_OBJECTIVE: Final[str] = (
    "Make the missing ability a learning objective for this journey; the learner's own statement "
    "establishes the gap and no claim states the ability is present."
)
TRANSFER_DIAGNOSTIC: Final[str] = (
    "Validate the transfer with one short diagnostic task in the target ability before any plan "
    "counts it as progress."
)
UNKNOWN_OBJECTIVE: Final[str] = (
    "Treat the unmentioned topic as an inferred objective: no claim, transfer or accepted evidence "
    "mentions it, so the learning plan owns the objective."
)
UNKNOWN_DIAGNOSTIC: Final[str] = (
    "Ask one diagnostic question about the requirement; nothing validated mentions it, so the "
    "absence is unknown and never a confirmed gap."
)


class RecommendationKind(StrEnum):
    """What one finding recommends next, per IDD §7.1 "diagnostic or learning objective".

    Attributes:
        DIAGNOSTIC: Ask or set one check, because something is claimed and unverified, or because a
            transfer needs validating before a plan counts it.
        OBJECTIVE: Make the ability a learning objective, because the requirement is inferred, only
            partly covered, or stated by the learner as missing.
    """

    DIAGNOSTIC = "diagnostic"
    OBJECTIVE = "objective"


@dataclass(frozen=True, slots=True)
class GapRecommendation:
    """The next useful step for one finding: a diagnostic question or a learning objective.

    IDD §7.1 asks a gap record to carry "a recommended diagnostic or learning objective". The two
    are kept as a closed kind plus one sentence rather than as free text alone, so a reader can tell
    an asking step from a planned objective without parsing prose.

    Attributes:
        kind: Whether the recommendation is a diagnostic or an objective.
        text: The recommendation itself. It names no candidate text, only the finding's own basis,
            so it is safe to store beside the private record.
    """

    kind: RecommendationKind
    text: RecommendationText

    def __post_init__(self) -> None:
        """Refuse a recommendation that states no step.

        Raises:
            ValueError: If the text is blank once trimmed. The policy always supplies a template, so
                this is a composition defect rather than a learner outcome.
        """
        if not self.text.strip():
            raise ValueError("a gap recommendation states the step it recommends")


@dataclass(frozen=True, slots=True)
class GapClaimRef:
    """One candidate claim a finding rests on, with the skill it is about and the version it pins.

    The stored record's `ClaimVersionRef` answers "which claim, which version". A finding needs one
    more fact: a documented or self-reported finding cites claims about the requirement's skill,
    while an inferred transfer cites claims about the *related* ability it starts from. Carrying the
    skill beside the pin keeps that distinction visible instead of hiding it in position.

    Attributes:
        id: `claim:<uuid7>` identifier the application issued (D-04, plan §5 F-03).
        version: Record version of the claim this analysis pinned, never a "latest" lookup.
        skill_id: Canonical skill the claim is about, copied from the validated claim.
    """

    id: ClaimId
    version: RecordVersion
    skill_id: SkillId

    def __post_init__(self) -> None:
        """Refuse a reference that does not pin a claim, a version and a skill.

        Raises:
            ValueError: If the identifier or the skill is blank, or the version is not positive.
        """
        if not self.id.strip():
            raise ValueError("a gap claim reference names the claim it rests on")
        if not self.skill_id.strip():
            raise ValueError("a gap claim reference names the skill the claim is about")
        if isinstance(self.version, bool) or self.version < 1:
            raise ValueError("a gap claim reference pins a positive record version")

    @property
    def as_record_ref(self) -> ClaimVersionRef:
        """Return the stored record's claim pin, for a caller minting a `GapAnalysis`.

        Returns:
            The claim identifier and version, without the skill the projection keeps beside them.
        """
        return ClaimVersionRef(id=self.id, version=self.version)


@dataclass(frozen=True, slots=True)
class GapFinding:
    """One requirement analysed against the candidate, with everything the IDD §7.1 record keeps.

    The finding states a classification, the basis it rests on and the exact lineage behind it. It
    never states a proficiency, a state or a readiness verdict: a claim is not an assessment (IDD
    §3.3) and a transfer is a hypothesis (T05), so no field here could carry mastery.

    Attributes:
        requirement: Requirement identity and record version the analysis pinned.
        skill_id: Canonical skill the requirement maps to, and the target of the mapping edge.
        priority: Priority the requirement carries, retained so a plan can order the gaps.
        depth: Expected depth the requirement states, or `None` when it states none. Free text, on
            the contract's own precedent, so nothing here invents a depth vocabulary.
        classification: One of the five IDD §5.2 classes.
        basis: What the classification rests on: documented, inferred transfer, self-report or
            unknown, kept independent of the classification.
        rationale: Why this classification and basis hold, naming only identifiers and vocabulary.
        uncertainty: What the analysis still cannot establish.
        transfer_scope: Conditions at which a transfer hypothesis holds; present exactly when the
            basis is `inferred_transfer` (IDD §3.3, T05).
        mapping: The exact IDD §3.3 edge that produced the finding.
        claim_refs: Claims the finding rests on, each once, with its pinned version and skill.
        source_refs: Source snapshots the finding pins, each once, with its version.
        evidence_refs: Accepted evidence used only as additional documentation of a documented
            basis, each once. Empty for every other basis.
        spans: The verified passages behind the finding, deduplicated and ordered by snapshot and
            offset. Empty for an unknown basis.
        recommendation: The diagnostic or learning objective the finding recommends next.
    """

    requirement: RequirementVersionRef
    skill_id: SkillId
    priority: RequirementPriority
    depth: RequirementDepth | None
    classification: GapClassification
    basis: GapBasis
    rationale: GapRationale
    uncertainty: GapUncertainty
    transfer_scope: GapTransferScope | None
    mapping: GapMappingRef
    claim_refs: tuple[GapClaimRef, ...]
    source_refs: tuple[SourceVersionRef, ...]
    evidence_refs: tuple[EvidenceId, ...]
    spans: tuple[VerifiedSpan, ...]
    recommendation: GapRecommendation

    def __post_init__(self) -> None:
        """Prove the finding states one honest basis over its own pinned references.

        The checks run in a fixed order so the first failure names the most fundamental problem: a
        blank narrative field, then the basis/classification pair, then the support the basis
        requires, and finally the mapping edge the basis cites.

        Raises:
            ValueError: If a narrative field is blank, if the basis and classification contradict
                each other, if a reference is repeated or names another skill than the basis allows,
                if a documented basis carries no source or an unknown basis carries support, if the
                transfer scope is present on the wrong basis or missing from the right one, or if
                the mapping edge is not the one the basis cites.
        """
        self._require_visible_reasoning()
        self._require_basis_matches_classification()
        self._require_support_matches_basis()
        self._require_mapping_matches_basis()

    def _require_visible_reasoning(self) -> None:
        """Refuse a finding whose rationale, uncertainty or recommendation answers nothing.

        Raises:
            ValueError: If the rationale, the uncertainty note or the recommendation text is blank.
        """
        if not self.rationale.strip():
            raise ValueError(
                "a gap finding carries a rationale: IDD §5.2 requires the classification to be "
                "explainable, and an empty one would state a verdict with no reason."
            )
        if not self.uncertainty.strip():
            raise ValueError(
                "a gap finding states what remains uncertain; IDD §5.1 makes uncertainty part of "
                "the gap record rather than something a reader has to infer."
            )
        if not self.recommendation.text.strip():
            raise ValueError("a gap finding recommends a diagnostic or an objective")

    def _require_basis_matches_classification(self) -> None:
        """Refuse a basis/classification pair the contract's own matrix forbids.

        Raises:
            ValueError: If the basis is not one of the four closed members, or if the classification
                is outside what that basis can honestly support.
        """
        allowed = GAP_BASIS_CLASSIFICATIONS.get(self.basis)
        if allowed is None:
            raise ValueError(
                "a gap finding states one of the four declared bases; an invented basis is never "
                "stored (plan §5 candidate evidence semantics)."
            )
        if self.classification not in allowed:
            supported = ", ".join(sorted(classification.value for classification in allowed))
            raise ValueError(
                f"{self.classification.value} cannot rest on the {self.basis.value} basis; that "
                f"basis supports {supported} only."
            )

    def _require_support_matches_basis(self) -> None:
        """Require exactly the claims, sources, evidence and spans the stated basis implies.

        Raises:
            ValueError: If a claim, source or evidence record is repeated, if a non-unknown basis
                carries no claim, if the cited claims are about the wrong skill for the basis, if a
                documented basis carries no source or span, if a self-report names a source or an
                evidence record, if an unknown basis carries any support at all, or if the transfer
                scope is misplaced.
        """
        claim_ids = [ref.id for ref in self.claim_refs]
        if len(set(claim_ids)) != len(claim_ids):
            raise ValueError("a gap finding lists each claim once")
        source_ids = [ref.id for ref in self.source_refs]
        if len(set(source_ids)) != len(source_ids):
            raise ValueError("a gap finding lists each source snapshot once")
        evidence_ids = list(self.evidence_refs)
        if len(set(evidence_ids)) != len(evidence_ids):
            raise ValueError("a gap finding lists each accepted evidence record once")
        if self.basis is not GapBasis.UNKNOWN and not self.claim_refs:
            raise ValueError(
                "every asserting basis names the claim it rests on; a claim is not an assessment, "
                "but a finding with no claim would assert something no record states (IDD §5.1)."
            )
        self._require_claims_match_the_basis()
        is_transfer = self.basis is GapBasis.INFERRED_TRANSFER
        if is_transfer and self.transfer_scope is None:
            raise ValueError(
                "inferred_transfer requires a transfer_scope: IDD §3.3 makes TRANSFERABLE_TO 'Not "
                "proof of competence; conditions required'."
            )
        if not is_transfer and self.transfer_scope is not None:
            raise ValueError(f"{self.basis.value} carries no transfer_scope")

    def _require_claims_match_the_basis(self) -> None:
        """Check the cited claims, sources, evidence and spans against the stated basis.

        Raises:
            ValueError: If a documented finding cites a claim about another skill, names no source
                or no span; if a self-report names a source or evidence; if a transfer cites
                accepted evidence, or a claim about the analysed skill rather than the related one;
                or if an unknown finding carries claim, source, evidence or span support.
        """
        if self.basis is GapBasis.DOCUMENTED:
            self._require_claims_about(self.skill_id)
            if not self.source_refs:
                raise ValueError(
                    "a documented basis names the stored source that states the claim (IDD §5.1)."
                )
            if not self.spans:
                raise ValueError("a documented basis retains the verified passage it rests on")
        elif self.basis is GapBasis.SELF_REPORTED:
            self._require_claims_about(self.skill_id)
            if self.source_refs:
                raise ValueError(
                    "a self-reported basis names no source record; a claim a stored source states "
                    "is documented (IDD §5.1)."
                )
            if self.evidence_refs:
                raise ValueError(
                    "accepted evidence may only add to a documented basis; a self-report is never "
                    "lifted by evidence, and I4 owns any promotion decision."
                )
        elif self.basis is GapBasis.INFERRED_TRANSFER:
            self._require_claims_about(self.mapping.from_id)
            if self.evidence_refs:
                raise ValueError(
                    "an inferred transfer cites no accepted evidence: a transfer is a hypothesis "
                    "and evidence would read as proof of the target ability (IDD §3.3, T05)."
                )
        elif self.claim_refs or self.source_refs or self.evidence_refs or self.spans:
            raise ValueError(
                "an unknown basis asserts nothing, so it carries no claim, source, evidence or "
                "span; once one of those exists the finding must be classified (T04)."
            )

    def _require_claims_about(self, skill_id: SkillId) -> None:
        """Require every cited claim to be about one named skill.

        Args:
            skill_id: Skill the basis expects the cited claims to be about: the analysed skill for a
                documented or self-reported finding, the related ability for a transfer.

        Raises:
            ValueError: If a cited claim is about another skill. This is what keeps an inferred
                transfer from citing the requirement's own skill as if it were the evidence for it.
        """
        for ref in self.claim_refs:
            if ref.skill_id != skill_id:
                raise ValueError(
                    f"claim {ref.id} is about {ref.skill_id} rather than {skill_id}; a finding "
                    "cites claims about the ability its basis actually rests on (IDD §3.3)."
                )

    def _require_mapping_matches_basis(self) -> None:
        """Require the cited edge to be the one that produced this finding.

        Raises:
            ValueError: If the basis cites another relation, if the edge's target is not the
                analysed skill, or if a `MAPS_TO_SKILL` edge does not start at the pinned
                requirement.
        """
        expected = GAP_BASIS_MAPPING_RELATIONS[self.basis]
        if self.mapping.relation_type is not expected:
            raise ValueError(
                f"a {self.basis.value} finding cites the {expected.value} edge; IDD §3.3 gives "
                f"{self.mapping.relation_type.value} no role in producing a gap."
            )
        if self.mapping.to_id != self.skill_id:
            raise ValueError("the mapping edge must point at the analysed skill (IDD §3.3)")
        if expected is RelationType.MAPS_TO_SKILL and self.mapping.from_id != self.requirement.id:
            raise ValueError("a MAPS_TO_SKILL edge starts at the requirement this finding pins")


@dataclass(frozen=True, slots=True)
class GapAnalysisResult:
    """One deterministic run of the policy: a finding per analysed requirement and skill pair.

    Attributes:
        policy_version: Version of the policy that produced the findings, so a stored analysis stays
            explainable after the policy changes.
        gaps: The findings, ordered by requirement identifier and then skill, so the same inputs
            produce the same order whatever order the caller supplied them in.
    """

    policy_version: str
    gaps: tuple[GapFinding, ...]

    def __post_init__(self) -> None:
        """Prove the result is one policy version's answer with no requirement analysed twice.

        Raises:
            ValueError: If the policy version is blank, or if one requirement and skill pair appears
                twice. The second would weight one requirement twice when the result is read.
        """
        if not self.policy_version.strip():
            raise ValueError("a gap analysis result names the policy version it was produced by")
        pairs = [(gap.requirement.id, gap.skill_id) for gap in self.gaps]
        if len(set(pairs)) != len(pairs):
            raise ValueError("one requirement and skill is analysed once per result")

    def findings_with_basis(self, basis: GapBasis) -> tuple[GapFinding, ...]:
        """Return the findings that rest on one basis, in result order.

        Args:
            basis: Basis to select; the four members are visibly distinct, so this answers "what is
                documented, transferred, self-reported and unknown" without re-reading rationales.

        Returns:
            The matching findings, in the order the result holds them.
        """
        return tuple(gap for gap in self.gaps if gap.basis is basis)


@dataclass(frozen=True, slots=True)
class PinnedClaim:
    """One validated candidate claim with its record version and the finding it came from.

    The pair exists because the two halves answer different questions. `CompetencyClaim` carries the
    canonical skill, the basis the application recorded and the source records it rests on; the
    `ClaimFinding` carries the verified passage a reviewer can check and the extractor's own
    uncertainty about what the CV establishes. Neither is authoritative for an I4 assessment, and
    neither can be turned into one here.

    Attributes:
        claim: The validated, version-2 claim record.
        version: Record version of the claim the caller read, pinned by the analysis.
        finding: The span-verified candidate finding the claim was minted from.
    """

    claim: CompetencyClaim
    version: RecordVersion
    finding: ClaimFinding


@dataclass(frozen=True, slots=True)
class RequirementFinding:
    """One requirement record, pinned to a version, with the reviewed decision that mapped it.

    Attributes:
        requirement: The validated requirement record. Its mapped skills, priority, basis, span and
            depth are all used; nothing is re-derived from the raw posting.
        version: Record version of the requirement the analysis pins.
        resolution: The reviewed resolver decision that pinned the analysed skill. It must be a
            single `reuse` of one skill the requirement maps to.
    """

    requirement: Requirement
    version: RecordVersion
    resolution: EntityResolution


@dataclass(frozen=True, slots=True)
class CandidateInputs:
    """Everything the candidate side supplies to one analysis, all of it already validated.

    Attributes:
        sources: Source snapshots the caller holds in its authorised scope, each identifier once.
        claims: Validated candidate claims with their versions and their verified findings.
        transfers: Transfer hypotheses the candidate analysis proposed, in its own terms.
        resolutions: Reviewed resolver decisions for the claim and transfer surfaces. A surface with
            no decision is simply absent, and then it pins nothing.
    """

    sources: tuple[SourceSnapshot, ...] = ()
    claims: tuple[PinnedClaim, ...] = ()
    transfers: tuple[TransferHypothesis, ...] = ()
    resolutions: tuple[EntityResolution, ...] = ()


def _invalid(message: str) -> ContractValidationError:
    """Build one typed refusal of an analysis input that cannot support a finding.

    Args:
        message: Safe text naming the rule and the identifiers involved. It never quotes source
            text, a claim's scope or a recommendation, so it can be logged and shown.

    Returns:
        The typed document failure, ready to raise. D-06 keeps one vocabulary, so an input the
        caller did not supply and another owner's input are refused identically.
    """
    return ContractValidationError(ErrorCode.INVALID_DOCUMENT, message)


def _require_bounded(field: str, count: int) -> None:
    """Refuse an input collection larger than the documented bound.

    Args:
        field: Collection name, for the safe refusal text.
        count: Number of items the caller supplied.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the count exceeds `MAX_INPUT_ITEMS`.
            The whole set is refused rather than analysed in part, because a partial analysis would
            silently drop requirements the caller did supply.
    """
    if count <= MAX_INPUT_ITEMS:
        return
    raise _invalid(
        f"the analysis accepts at most {MAX_INPUT_ITEMS} {field}; analysing part of a larger set "
        "would silently drop the rest, so the whole input is refused instead."
    )


def _require_version(value: object, *, field: str) -> None:
    """Require one pinned record version to be a positive integer.

    Args:
        value: Candidate version, typed `object` because a decoded input need not respect the
            annotation that documents it.
        field: Field name, for the safe refusal text.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the value is not an integer at least
            1, or is a `bool`. A version never means "latest", so a missing or zero pin is refused.
    """
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return
    raise _invalid(f"the {field} pins a positive record version; a gap never reads 'latest'.")


def _closed_claim_basis(value: object) -> ClaimBasis:
    """Return the claim basis one finding states, refusing a value outside the closed vocabulary.

    Args:
        value: Basis a candidate finding carries, typed `object` because a decoded or re-labelled
            finding need not be a member even though the annotation says so.

    Returns:
        The basis, when it is one of the two members IDD §5.1 distinguishes.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the value is not a `ClaimBasis`. An
            invented basis such as `assessed` is refused rather than mapped to a gap basis.
    """
    if isinstance(value, ClaimBasis):
        return value
    raise _invalid(
        "a candidate finding states the closed claim basis source_backed or self_reported; an "
        "invented basis is never used to classify a gap (IDD §5.1; plan §5)."
    )


def _closed_uncertainty(value: object) -> Uncertainty:
    """Return the uncertainty one finding states, refusing a value outside the closed vocabulary.

    Args:
        value: Uncertainty a candidate finding carries, typed `object` for the same reason as
            `_closed_claim_basis`.

    Returns:
        The uncertainty, when it is one of the three members the candidate analysis publishes.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the value is not an `Uncertainty`.
    """
    if isinstance(value, Uncertainty):
        return value
    raise _invalid(
        "a candidate finding states the closed uncertainty stated, partial or unknown; a gap "
        "cannot infer how far a claim goes from anything else."
    )


def _index_sources(sources: Sequence[SourceSnapshot]) -> dict[str, SourceSnapshot]:
    """Index the supplied source snapshots by identifier, refusing a repeated one.

    Args:
        sources: Snapshots the caller holds in its authorised scope, in any order.

    Returns:
        Snapshot identifier to snapshot, for the versions a finding may pin.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when one identifier is supplied twice, or
            twice at different versions, which would make a version pin ambiguous.
    """
    indexed: dict[str, SourceSnapshot] = {}
    for snapshot in sources:
        existing = indexed.get(snapshot.id)
        if existing is not None:
            if existing.version != snapshot.version:
                raise _invalid(
                    f"source snapshot {snapshot.id} is supplied at two versions; a gap pins one "
                    "exact version and never re-labels the newest one (LKRES §3)."
                )
            raise _invalid(
                f"two supplied source snapshots share one identifier ({snapshot.id}); a repeated "
                "link would make a version reference ambiguous."
            )
        indexed[snapshot.id] = snapshot
    return indexed


def _index_claims(claims: Sequence[PinnedClaim]) -> dict[str, PinnedClaim]:
    """Index the supplied claims by identifier, refusing a repeated or doubly pinned one.

    Args:
        claims: Pinned claims the caller holds in its authorised scope, in any order.

    Returns:
        Claim identifier to pinned claim, for the references a finding may cite.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a claim identifier is supplied twice,
            when it carries two versions, or when its own version is not positive.
    """
    indexed: dict[str, PinnedClaim] = {}
    for pinned in claims:
        _require_version(pinned.version, field=f"claim {pinned.claim.id}")
        existing = indexed.get(pinned.claim.id)
        if existing is not None:
            if existing.version != pinned.version:
                raise _invalid(
                    f"claim {pinned.claim.id} is supplied at two versions; a gap pins one exact "
                    "version and never re-labels a corrected claim."
                )
            raise _invalid(
                f"two supplied claims share one identifier ({pinned.claim.id}); a repeated link "
                "would weight one claim twice."
            )
        indexed[pinned.claim.id] = pinned
    return indexed


def _index_resolutions(resolutions: Sequence[EntityResolution]) -> dict[str, EntityResolution]:
    """Index the reviewed resolver decisions by surface key, refusing a repeated one.

    Args:
        resolutions: Decisions the caller holds, in any order.

    Returns:
        Normalised surface key to decision, for the surfaces a claim or transfer names.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when two decisions answer one surface,
            because the caller's own set must not make a mapping ambiguous.
    """
    indexed: dict[str, EntityResolution] = {}
    for resolution in resolutions:
        if resolution.surface_key in indexed:
            raise _invalid(
                f"two supplied resolver decisions answer one surface ({resolution.surface_key}); a "
                "repeated decision would make the mapping ambiguous."
            )
        indexed[resolution.surface_key] = resolution
    return indexed


def _require_candidate(
    candidate: CandidateInputs,
    *,
    sources: Mapping[str, SourceSnapshot],
    resolutions: Mapping[str, EntityResolution],
) -> None:
    """Prove every candidate input a finding could cite resolves inside the supplied scope.

    Args:
        candidate: The validated candidate inputs.
        sources: Indexed source snapshots the caller supplied.
        resolutions: Indexed reviewed resolver decisions the caller supplied.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a claim's skill is not pinned by a
            single reviewed reuse, when a claim's basis contradicts its own finding, when a passage
            names a snapshot the caller did not supply, when a claim rests on an unseen source, when
            a transfer is not labelled a hypothesis, or when a transfer quotes an unseen snapshot.
    """
    for pinned in candidate.claims:
        basis = _closed_claim_basis(pinned.finding.basis)
        uncertainty = _closed_uncertainty(pinned.finding.uncertainty)
        _require_claim_agrees_with_finding(pinned, basis=basis, uncertainty=uncertainty)
        _require_pinned_claim_skill(pinned, resolutions)
        _require_supplied_span(pinned.finding.span, sources, field="claim")
        for source_id in pinned.claim.source_ids:
            if source_id not in sources:
                raise _invalid(
                    f"claim {pinned.claim.id} rests on source {source_id}, which the caller did "
                    "not supply; an unseen source and another owner's source are refused "
                    "identically (D-06)."
                )
    for transfer in candidate.transfers:
        _require_hypothesis(transfer.status)
        _require_supplied_span(transfer.span, sources, field="transfer hypothesis")


def _require_claim_agrees_with_finding(
    pinned: PinnedClaim, *, basis: ClaimBasis, uncertainty: Uncertainty
) -> None:
    """Require a claim record to state the basis its own validated finding states.

    Args:
        pinned: Claim and the finding it was minted from.
        basis: Closed basis the finding states.
        uncertainty: Closed uncertainty the finding states.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the two bases disagree, or when a
            source-backed finding claims to be unknown. Either case is a re-labelled claim, which
            would let a self-report read as documentation.
    """
    if pinned.claim.basis is not basis:
        raise _invalid(
            f"claim {pinned.claim.id} is presented as {pinned.claim.basis.value} while its finding "
            f"states {basis.value}; a basis is never re-labelled, because that would dress a "
            "self-report as documentation (IDD §5.1)."
        )
    if basis is ClaimBasis.SOURCE_BACKED and uncertainty is Uncertainty.UNKNOWN:
        raise _invalid(
            f"claim {pinned.claim.id} is source-backed yet unknown; a documented claim quotes a "
            "statement that establishes it, and unknown would contradict its own basis."
        )


def _require_pinned_claim_skill(
    pinned: PinnedClaim, resolutions: Mapping[str, EntityResolution]
) -> None:
    """Require the claim's canonical skill to be the one a reviewed decision pins.

    Args:
        pinned: Claim and the finding whose skill surface it was minted from.
        resolutions: Indexed reviewed resolver decisions the caller supplied.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when no supplied decision answers the
            claim's surface, when that decision is deferred rather than a single reuse, or when it
            pins another skill than the claim is about.
    """
    key = normalise_alias_key(pinned.finding.skill)
    resolution = resolutions.get(key)
    if resolution is None:
        raise _invalid(
            f"claim {pinned.claim.id} names the surface {key!r}, which no supplied resolver "
            "decision pins; an unseen mapping is refused exactly like another owner's (D-06)."
        )
    if resolution.outcome is not ResolutionOutcome.REUSE:
        raise _invalid(
            f"claim {pinned.claim.id} names a surface the reviewed catalog answers with "
            f"{resolution.outcome.value}; a deferred decision is reviewed before a gap may cite it."
        )
    if resolution.canonical_id != pinned.claim.skill_id:
        raise _invalid(
            f"claim {pinned.claim.id} is about {pinned.claim.skill_id} while its surface resolves "
            "to another entry; a canonical identifier is never invented by the analysis."
        )


def _require_hypothesis(status: object) -> None:
    """Require a transfer to carry the hypothesis label the candidate analysis published.

    Args:
        status: Status the transfer states, typed `object` because a decoded finding need not honour
            the literal annotation.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the transfer is not a hypothesis. T05
            keeps a transfer a hypothesis, so a supported or demonstrated label is refused.
    """
    if status == "hypothesis":
        return
    raise _invalid(
        "a transfer hypothesis states the status hypothesis; IDD §3.3 makes TRANSFERABLE_TO 'Not "
        "proof of competence', so no other label may reach a gap (T05)."
    )


def _require_supplied_span(
    span: VerifiedSpan, sources: Mapping[str, SourceSnapshot], *, field: str
) -> None:
    """Require a verified passage to quote a snapshot the caller supplied.

    Args:
        span: Passage the finding proved against its capture.
        sources: Indexed source snapshots the caller supplied.
        field: Finding kind, for the safe refusal text.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the passage names an unseen snapshot.
    """
    if span.snapshot_id in sources:
        return
    raise _invalid(
        f"the {field} quotes snapshot {span.snapshot_id}, which the caller did not supply; a "
        "passage is never cited from a source outside the caller's authorised scope (D-06)."
    )


def _require_distinct_evidence(evidence: Sequence[Evidence]) -> None:
    """Refuse the same accepted evidence record supplied twice.

    Args:
        evidence: Evidence records the caller has already accepted, in any order.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when two records share an identifier, which
            would weight one record twice if it were retained.
    """
    ids = [record.id for record in evidence]
    if len(set(ids)) == len(ids):
        return
    raise _invalid(
        "two supplied evidence records share one identifier; D-04 issues an evidence identifier "
        "once, and a repeated link would weight one record twice."
    )


def _require_requirement_findings(
    findings: Sequence[RequirementFinding],
    resolutions: Mapping[str, EntityResolution],
) -> None:
    """Prove each requirement finding is one pinned, reviewed mapping the caller supplied.

    Args:
        findings: Requirement findings to analyse, in any order.
        resolutions: Indexed reviewed resolver decisions the caller supplied.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a requirement maps no skill, when its
            cited decision was not among the supplied ones or is deferred, when the decision pins a
            skill the requirement does not map to, when one requirement is pinned at two versions,
            or when one requirement and skill is supplied twice.
    """
    versions: dict[str, int] = {}
    pairs: set[tuple[str, str]] = set()
    for finding in findings:
        _require_version(finding.version, field=f"requirement {finding.requirement.id}")
        skill_id = _require_reviewed_mapping(finding, resolutions)
        previous = versions.setdefault(finding.requirement.id, finding.version)
        if previous != finding.version:
            raise _invalid(
                f"requirement {finding.requirement.id} is supplied at versions {previous} and "
                f"{finding.version}; one analysis pins one exact version (IDD §3.2)."
            )
        pair = (finding.requirement.id, skill_id)
        if pair in pairs:
            raise _invalid(
                f"requirement {finding.requirement.id} and {skill_id} are analysed twice; a "
                "repeated pair would weight one requirement twice."
            )
        pairs.add(pair)


def _require_reviewed_mapping(
    finding: RequirementFinding, resolutions: Mapping[str, EntityResolution]
) -> str:
    """Return the skill one requirement finding analyses, refusing any mapping but a reuse.

    Args:
        finding: Requirement finding whose mapping decision is checked.
        resolutions: Indexed reviewed resolver decisions the caller supplied.

    Returns:
        Canonical skill identifier the decision pinned, which is one the requirement maps to.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the requirement maps no skill, when
            the cited decision was not supplied, when the decision is deferred, or when it pins a
            skill the requirement does not map to.
    """
    requirement = finding.requirement
    if not requirement.mapped_skill_ids:
        raise _invalid(
            f"requirement {requirement.id} maps no skill, so there is nothing to analyse; the "
            "mapping is reviewed before a gap is produced (IDD §3.5 step 3)."
        )
    supplied = resolutions.get(finding.resolution.surface_key)
    if supplied is None or supplied != finding.resolution:
        raise _invalid(
            f"requirement {requirement.id} cites a resolver decision the caller did not supply; an "
            "unseen decision is refused exactly like another owner's (D-06)."
        )
    if finding.resolution.outcome is not ResolutionOutcome.REUSE:
        raise _invalid(
            f"requirement {requirement.id} carries a {finding.resolution.outcome.value} mapping; a "
            "deferred decision is reviewed before the requirement is analysed (T06)."
        )
    skill_id = finding.resolution.canonical_id
    if skill_id is None or skill_id not in requirement.mapped_skill_ids:
        raise _invalid(
            f"requirement {requirement.id} does not map the skill its decision pins; the analysis "
            "never adds a mapping the reviewed requirement does not carry (IDD §3.3)."
        )
    return skill_id


def _gap_for(
    finding: RequirementFinding,
    *,
    claims: Sequence[PinnedClaim],
    transfers: Sequence[TransferHypothesis],
    sources: Mapping[str, SourceSnapshot],
    resolutions: Mapping[str, EntityResolution],
    evidence: Sequence[Evidence],
) -> GapFinding:
    """Classify one requirement finding, preferring the strongest basis its inputs support.

    Args:
        finding: Requirement finding to analyse, whose reviewed mapping is already proven.
        claims: Supplied claims, sorted by identifier so the choice is input-order independent.
        transfers: Supplied transfer hypotheses, in any order.
        sources: Indexed source snapshots the caller supplied.
        resolutions: Indexed reviewed resolver decisions the caller supplied.
        evidence: Evidence records the caller has already accepted.

    Returns:
        One finding carrying one basis: documented when a source-backed claim mentions the skill,
        self-reported when only the learner's own claims do, an inferred transfer when documented
        related experience transfers through a reviewed edge, and unknown when nothing mentions it.
    """
    skill_id = _analysed_skill(finding)
    direct = tuple(pinned for pinned in claims if pinned.claim.skill_id == skill_id)
    documented = tuple(
        pinned for pinned in direct if pinned.claim.basis is ClaimBasis.SOURCE_BACKED
    )
    if documented:
        return _documented_gap(finding, documented, sources=sources, evidence=evidence)
    if direct:
        return _self_reported_gap(finding, direct)
    transfer = _transfer_for(finding, claims=claims, transfers=transfers, resolutions=resolutions)
    if transfer is not None:
        related, anchors, hypothesis = transfer
        return _transfer_gap(finding, hypothesis, related, anchors, sources=sources)
    return _unknown_gap(finding)


def _analysed_skill(finding: RequirementFinding) -> str:
    """Return the canonical skill a proven requirement finding analyses.

    Args:
        finding: Requirement finding whose mapping is already proven to be a single reuse.

    Returns:
        The skill identifier the reviewed decision pins. It is one of the requirement's mapped
        skills, so no mapping is invented here.

    Raises:
        ValueError: If the decision carries no canonical identifier. `_require_reviewed_mapping`
            refuses that case first, so reaching this branch is a defect in this module.
    """
    skill_id = finding.resolution.canonical_id
    if skill_id is None:
        raise ValueError("a reuse decision carries the canonical identifier it pinned")
    return skill_id


def _documented_gap(
    finding: RequirementFinding,
    documented: Sequence[PinnedClaim],
    *,
    sources: Mapping[str, SourceSnapshot],
    evidence: Sequence[Evidence],
) -> GapFinding:
    """Build the documented finding: a source-backed claim and the snapshot that states it.

    Args:
        finding: Requirement finding being analysed.
        documented: Source-backed claims about the analysed skill, in any order.
        sources: Indexed source snapshots the caller supplied.
        evidence: Evidence records the caller has already accepted.

    Returns:
        A documented finding. It is `supported` when at least one claim states the ability plainly
        and `partially_supported` when the extraction marked every claim's coverage partial, which
        is the only uncertainty signal a validated claim carries.
    """
    skill_id = _analysed_skill(finding)
    claims = tuple(sorted(documented, key=_claim_order))
    plain = any(pinned.finding.uncertainty is Uncertainty.STATED for pinned in claims)
    classification = GapClassification.SUPPORTED if plain else GapClassification.PARTIALLY_SUPPORTED
    rationale = DOCUMENTED_RATIONALE.format(
        skill=skill_id,
        claims=_claim_ids(claims),
        sources=_source_ids(_source_refs(claims, sources)),
    )
    recommendation = GapRecommendation(
        kind=RecommendationKind.DIAGNOSTIC, text=DOCUMENTED_DIAGNOSTIC
    )
    uncertainty = DOCUMENTED_UNCERTAINTY
    if classification is GapClassification.PARTIALLY_SUPPORTED:
        rationale += PARTIAL_RATIONALE_SUFFIX
        uncertainty = PARTIAL_UNCERTAINTY
        recommendation = GapRecommendation(
            kind=RecommendationKind.OBJECTIVE, text=DOCUMENTED_OBJECTIVE
        )
    return _finding(
        finding,
        classification=classification,
        basis=GapBasis.DOCUMENTED,
        rationale=rationale,
        uncertainty=uncertainty,
        transfer_scope=None,
        mapping=_edge(RelationType.MAPS_TO_SKILL, finding.requirement.id, skill_id),
        claim_refs=_claim_refs(claims),
        source_refs=_source_refs(claims, sources),
        evidence_refs=_documenting_evidence(evidence, skill_id),
        spans=_spans(pinned.finding.span for pinned in claims),
        recommendation=recommendation,
    )


def _self_reported_gap(finding: RequirementFinding, direct: Sequence[PinnedClaim]) -> GapFinding:
    """Build the self-reported finding: only the learner's own statements mention the skill.

    Args:
        finding: Requirement finding being analysed.
        direct: Claims about the analysed skill, all self-reported, in any order.

    Returns:
        A self-reported finding. It is a `confirmed_learning_gap` when the learner states the
        ability is missing, and `supported` when they assert it; it names no source record and no
        accepted evidence, because a self-report is not documentation (IDD §5.1).
    """
    skill_id = _analysed_skill(finding)
    claims = tuple(sorted(direct, key=_claim_order))
    limitation = any(pinned.finding.uncertainty is Uncertainty.UNKNOWN for pinned in claims)
    classification = (
        GapClassification.CONFIRMED_LEARNING_GAP if limitation else GapClassification.SUPPORTED
    )
    rationale = SELF_REPORTED_RATIONALE.format(skill=skill_id, claims=_claim_ids(claims))
    recommendation = GapRecommendation(
        kind=RecommendationKind.DIAGNOSTIC, text=SELF_REPORTED_DIAGNOSTIC
    )
    if limitation:
        rationale += LIMITATION_RATIONALE_SUFFIX
        recommendation = GapRecommendation(
            kind=RecommendationKind.OBJECTIVE, text=SELF_REPORTED_OBJECTIVE
        )
    return _finding(
        finding,
        classification=classification,
        basis=GapBasis.SELF_REPORTED,
        rationale=rationale,
        uncertainty=SELF_REPORTED_UNCERTAINTY,
        transfer_scope=None,
        mapping=_edge(RelationType.MAPS_TO_SKILL, finding.requirement.id, skill_id),
        claim_refs=_claim_refs(claims),
        source_refs=(),
        evidence_refs=(),
        spans=_spans(pinned.finding.span for pinned in claims),
        recommendation=recommendation,
    )


def _transfer_for(
    finding: RequirementFinding,
    *,
    claims: Sequence[PinnedClaim],
    transfers: Sequence[TransferHypothesis],
    resolutions: Mapping[str, EntityResolution],
) -> tuple[str, tuple[PinnedClaim, ...], TransferHypothesis] | None:
    """Return the winning reviewed transfer for one requirement, or `None`.

    A hypothesis competes only when both of its surfaces resolve to a single reviewed reuse, its
    target is the analysed skill, and the related ability is itself documented by a source-backed
    claim. Among the survivors the lowest related-skill identifier wins, then the condition text, so
    the choice never depends on input order.

    Args:
        finding: Requirement finding being analysed.
        claims: Supplied claims, sorted by identifier.
        transfers: Supplied transfer hypotheses, in any order.
        resolutions: Indexed reviewed resolver decisions the caller supplied.

    Returns:
        The related canonical skill, the documented anchors of that ability and the winning
        hypothesis, or `None` when no reviewed, documented transfer targets the analysed skill. A
        deferred transfer stays in the candidate analysis for review instead of producing a gap.
    """
    skill_id = _analysed_skill(finding)
    documented = tuple(
        pinned for pinned in claims if pinned.claim.basis is ClaimBasis.SOURCE_BACKED
    )
    candidates: list[tuple[str, str, str, TransferHypothesis, tuple[PinnedClaim, ...]]] = []
    for hypothesis in transfers:
        related = _resolved_skill(hypothesis.from_skill, resolutions)
        target = _resolved_skill(hypothesis.to_skill, resolutions)
        if related is None or target != skill_id:
            continue
        anchors = tuple(pinned for pinned in documented if pinned.claim.skill_id == related)
        if not anchors:
            continue
        candidates.append(
            (related, hypothesis.condition, hypothesis.logical_key, hypothesis, anchors)
        )
    if not candidates:
        return None
    related, _, _, hypothesis, anchors = min(
        candidates, key=lambda item: (item[0], item[1], item[2])
    )
    return related, anchors, hypothesis


def _resolved_skill(surface: str, resolutions: Mapping[str, EntityResolution]) -> str | None:
    """Return the canonical skill a surface resolves to, or `None` when it is not a reviewed reuse.

    Args:
        surface: Ability label a candidate finding used, in its own terms.
        resolutions: Indexed reviewed resolver decisions the caller supplied.

    Returns:
        The pinned canonical identifier, or `None` for a surface no supplied decision answers or
        answers ambiguously, split, or as new. The caller treats `None` as "not reviewed yet", so a
        deferred mapping never becomes a canonical identifier by accident.
    """
    resolution = resolutions.get(normalise_alias_key(surface))
    if resolution is None or resolution.outcome is not ResolutionOutcome.REUSE:
        return None
    return resolution.canonical_id


def _transfer_gap(
    finding: RequirementFinding,
    hypothesis: TransferHypothesis,
    related: str,
    anchors: Sequence[PinnedClaim],
    *,
    sources: Mapping[str, SourceSnapshot],
) -> GapFinding:
    """Build the inferred-transfer finding: documented related experience, cited as a hypothesis.

    Args:
        finding: Requirement finding being analysed.
        hypothesis: Winning transfer hypothesis, whose condition becomes the finding's scope.
        related: Canonical skill the related ability resolved to, which starts the mapping edge.
        anchors: Source-backed claims about that related ability.
        sources: Indexed source snapshots the caller supplied.

    Returns:
        An inferred-transfer finding with `transferable_needs_validation`, citing
        `TRANSFERABLE_TO` from the related skill to the analysed one. It cites no accepted evidence,
        so a transfer can never read as proof of the target ability (IDD §3.3, T05).
    """
    skill_id = _analysed_skill(finding)
    ordered = tuple(sorted(anchors, key=_claim_order))
    return _finding(
        finding,
        classification=GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
        basis=GapBasis.INFERRED_TRANSFER,
        rationale=TRANSFER_RATIONALE.format(
            skill=skill_id,
            related=related,
            claims=_claim_ids(ordered),
        ),
        uncertainty=TRANSFER_UNCERTAINTY,
        transfer_scope=hypothesis.condition,
        mapping=_edge(RelationType.TRANSFERABLE_TO, related, skill_id),
        claim_refs=_claim_refs(ordered),
        source_refs=_source_refs(ordered, sources),
        evidence_refs=(),
        spans=_spans(_chain_spans(hypothesis.span, ordered)),
        recommendation=GapRecommendation(
            kind=RecommendationKind.DIAGNOSTIC, text=TRANSFER_DIAGNOSTIC
        ),
    )


def _unknown_gap(finding: RequirementFinding) -> GapFinding:
    """Build the unknown finding: nothing mentions the skill, so nothing is asserted.

    Args:
        finding: Requirement finding being analysed.

    Returns:
        An unknown finding with no claim, source, evidence or span. An inferred requirement
        recommends an objective, because the requirement is already the engine's own preparation
        topic; an explicit one recommends a diagnostic question, because the employer states it and
        the analysis has no evidence either way (IDD §5.1, T04).
    """
    skill_id = _analysed_skill(finding)
    inferred = finding.requirement.basis is RequirementBasis.INFERRED
    recommendation = GapRecommendation(
        kind=RecommendationKind.OBJECTIVE if inferred else RecommendationKind.DIAGNOSTIC,
        text=UNKNOWN_OBJECTIVE if inferred else UNKNOWN_DIAGNOSTIC,
    )
    return _finding(
        finding,
        classification=GapClassification.UNKNOWN,
        basis=GapBasis.UNKNOWN,
        rationale=UNKNOWN_RATIONALE.format(skill=skill_id),
        uncertainty=UNKNOWN_UNCERTAINTY,
        transfer_scope=None,
        mapping=_edge(RelationType.MAPS_TO_SKILL, finding.requirement.id, skill_id),
        claim_refs=(),
        source_refs=(),
        evidence_refs=(),
        spans=(),
        recommendation=recommendation,
    )


def _finding(
    finding: RequirementFinding,
    *,
    classification: GapClassification,
    basis: GapBasis,
    rationale: str,
    uncertainty: str,
    transfer_scope: str | None,
    mapping: GapMappingRef,
    claim_refs: tuple[GapClaimRef, ...],
    source_refs: tuple[SourceVersionRef, ...],
    evidence_refs: tuple[EvidenceId, ...],
    spans: tuple[VerifiedSpan, ...],
    recommendation: GapRecommendation,
) -> GapFinding:
    """Assemble one finding, copying the requirement's pinned identity and retained detail.

    Args:
        finding: Requirement finding being analysed.
        classification: Closed IDD §5.2 class the basis supports.
        basis: What the classification rests on.
        rationale: Why the pair holds.
        uncertainty: What the analysis still cannot establish.
        transfer_scope: Conditions of a transfer hypothesis, or `None` on every other basis.
        mapping: The IDD §3.3 edge that produced the finding.
        claim_refs: Claims it rests on.
        source_refs: Source snapshot versions it pins.
        evidence_refs: Accepted evidence used as additional documentation only.
        spans: Verified passages behind it.
        recommendation: The next diagnostic or objective.

    Returns:
        The validated finding. Its `__post_init__` proves the basis, classification, scope,
        references and edge agree before a caller can read it.
    """
    requirement = finding.requirement
    return GapFinding(
        requirement=RequirementVersionRef(id=requirement.id, version=finding.version),
        skill_id=_analysed_skill(finding),
        priority=requirement.priority,
        depth=requirement.target_depth,
        classification=classification,
        basis=basis,
        rationale=rationale,
        uncertainty=uncertainty,
        transfer_scope=transfer_scope,
        mapping=mapping,
        claim_refs=claim_refs,
        source_refs=source_refs,
        evidence_refs=evidence_refs,
        spans=spans,
        recommendation=recommendation,
    )


def _edge(relation_type: RelationType, from_id: str, to_id: str) -> GapMappingRef:
    """Build one exact IDD §3.3 edge reference from its type and both typed endpoints.

    Args:
        relation_type: `MAPS_TO_SKILL` or `TRANSFERABLE_TO`.
        from_id: Persisted identifier of the edge's from-end.
        to_id: Persisted identifier of the edge's to-end, which is the analysed skill.

    Returns:
        The mapping reference, validated by the contract model's own identifier grammars.
    """
    return GapMappingRef(relation_type=relation_type, from_id=from_id, to_id=to_id)


def _claim_order(pinned: PinnedClaim) -> tuple[str, int]:
    """Return the deterministic order key of one pinned claim.

    Args:
        pinned: Claim to order.

    Returns:
        Claim identifier and record version, so the order never depends on input order.
    """
    return (pinned.claim.id, pinned.version)


def _claim_ids(claims: Sequence[PinnedClaim]) -> str:
    """Render claim identifiers for a rationale, in a stable order.

    Args:
        claims: Claims to render.

    Returns:
        The identifiers, comma-separated and sorted, so equal inputs produce equal rationale text.
    """
    return ", ".join(sorted(pinned.claim.id for pinned in claims))


def _source_ids(refs: Sequence[SourceVersionRef]) -> str:
    """Render pinned source identifiers for a rationale, in a stable order.

    Args:
        refs: Source references to render.

    Returns:
        The identifiers, comma-separated and sorted.
    """
    return ", ".join(sorted(ref.id for ref in refs))


def _claim_refs(claims: Sequence[PinnedClaim]) -> tuple[GapClaimRef, ...]:
    """Return one reference per claim, sorted for a deterministic result.

    Args:
        claims: Claims a finding rests on, already deduplicated by identifier.

    Returns:
        The references, ordered by skill, identifier and version.
    """
    refs = [
        GapClaimRef(id=pinned.claim.id, version=pinned.version, skill_id=pinned.claim.skill_id)
        for pinned in claims
    ]
    return tuple(sorted(refs, key=lambda ref: (ref.skill_id, ref.id, ref.version)))


def _source_refs(
    claims: Sequence[PinnedClaim], sources: Mapping[str, SourceSnapshot]
) -> tuple[SourceVersionRef, ...]:
    """Return the pinned version of every source one claim set rests on.

    Args:
        claims: Documented claims whose `source_ids` are resolved.
        sources: Indexed source snapshots the caller supplied; every identifier already resolved.

    Returns:
        One reference per source snapshot, ordered by identifier, so a documented finding keeps the
        complete lineage IDD §5.1 requires.
    """
    versions = {
        source_id: sources[source_id].version
        for pinned in claims
        for source_id in pinned.claim.source_ids
    }
    return tuple(
        SourceVersionRef(id=source_id, version=version)
        for source_id, version in sorted(versions.items())
    )


def _documenting_evidence(evidence: Sequence[Evidence], skill_id: str) -> tuple[EvidenceId, ...]:
    """Return the accepted evidence that may add documentation to one documented finding.

    Only a supporting record about the analysed skill is documentary. A contradicting record is not
    documentation, and an evidence record never changes the classification or states a level: I4
    owns what evidence is worth, and this policy only retains the reference.

    Args:
        evidence: Evidence records the caller has already accepted.
        skill_id: Canonical skill the documented finding is about.

    Returns:
        The matching evidence identifiers, sorted, so the result is deterministic.
    """
    return tuple(
        sorted(
            record.id
            for record in evidence
            if record.skill_id == skill_id
            and record.claim_direction is EvidenceClaimDirection.SUPPORTS
        )
    )


def _spans(items: Iterable[VerifiedSpan]) -> tuple[VerifiedSpan, ...]:
    """Deduplicate and order the verified passages one finding retains.

    Args:
        items: Passages the finding rests on, in any order and possibly repeated by two claims that
            quoted one sentence.

    Returns:
        One passage per (snapshot, start, end), ordered by snapshot and offset, so the result does
        not depend on the order the inputs arrived in.
    """
    unique = {(span.snapshot_id, span.start, span.end): span for span in items}
    return tuple(unique[key] for key in sorted(unique))


def _chain_spans(first: VerifiedSpan, claims: Sequence[PinnedClaim]) -> tuple[VerifiedSpan, ...]:
    """Return the transfer's own passage followed by the anchors' passages, before deduplication.

    Args:
        first: Passage the transfer hypothesis quotes.
        claims: Documented claims about the related ability.

    Returns:
        Every passage the transfer finding retains, in a stable order for `_spans`.
    """
    return (first, *(pinned.finding.span for pinned in claims))


def _gap_order(finding: GapFinding) -> tuple[str, str]:
    """Return the deterministic order key of one finding.

    Args:
        finding: Finding to order.

    Returns:
        Requirement identifier and analysed skill, so the result order never depends on input order.
    """
    return (finding.requirement.id, finding.skill_id)


def analyse_gaps(
    findings: Sequence[RequirementFinding],
    candidate: CandidateInputs,
    *,
    accepted_evidence: Sequence[Evidence] = (),
) -> GapAnalysisResult:
    """Classify every supplied requirement against the validated candidate evidence.

    The policy is pure and deterministic: it reads no clock, draws no random value, opens no socket
    and calls no model, and it writes nothing. Every reference it returns resolves inside the inputs
    the caller supplied, so a finding can never cite an unseen or foreign record.

    Args:
        findings: Requirement findings to analyse; each is a validated requirement pinned to a
            record version together with the reviewed resolver decision that mapped it. One entry
            per analysed requirement and skill.
        candidate: Validated candidate claims, transfer hypotheses, the source snapshots they quote
            and the reviewed resolver decisions for their surfaces.
        accepted_evidence: Evidence records the caller has already accepted, if any. They are used
            only as additional documentation beside a documented basis; an empty sequence is the
            normal case and is never a reason to refuse a documented finding.

    Returns:
        The findings, ordered by requirement identifier and skill, with the applied policy version.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when an input references something the
            caller did not supply, pins one identifier at two versions, states a basis outside the
            closed vocabulary or contradicts the basis of its own validated finding, maps a
            requirement to a skill it does not carry, or analyses one requirement and skill twice.
            Nothing is returned and nothing is written.
    """
    _require_bounded("requirement findings", len(findings))
    _require_bounded("source snapshots", len(candidate.sources))
    _require_bounded("claims", len(candidate.claims))
    _require_bounded("transfer hypotheses", len(candidate.transfers))
    _require_bounded("resolver decisions", len(candidate.resolutions))
    _require_bounded("accepted evidence records", len(accepted_evidence))

    sources = _index_sources(candidate.sources)
    claims = _index_claims(candidate.claims)
    resolutions = _index_resolutions(candidate.resolutions)
    _require_candidate(candidate, sources=sources, resolutions=resolutions)
    _require_distinct_evidence(accepted_evidence)
    _require_requirement_findings(findings, resolutions)

    ordered_claims = tuple(sorted(claims.values(), key=_claim_order))
    ordered_transfers = tuple(sorted(candidate.transfers, key=_hypothesis_order))
    gaps = tuple(
        _gap_for(
            finding,
            claims=ordered_claims,
            transfers=ordered_transfers,
            sources=sources,
            resolutions=resolutions,
            evidence=accepted_evidence,
        )
        for finding in sorted(findings, key=_finding_order)
    )
    return GapAnalysisResult(
        policy_version=POLICY_VERSION, gaps=tuple(sorted(gaps, key=_gap_order))
    )


def _hypothesis_order(hypothesis: TransferHypothesis) -> tuple[str, str, str]:
    """Return the deterministic order key of one transfer hypothesis.

    Args:
        hypothesis: Hypothesis to order.

    Returns:
        Related skill surface, condition and logical key, so two hypotheses never tie on order.
    """
    return (hypothesis.from_skill, hypothesis.condition, hypothesis.logical_key)


def _finding_order(finding: RequirementFinding) -> tuple[str, str]:
    """Return the deterministic order key of one requirement finding.

    Args:
        finding: Requirement finding to order.

    Returns:
        Requirement identifier and analysed skill, so the traversal order never depends on the order
        the caller supplied the findings in.
    """
    return (finding.requirement.id, _analysed_skill(finding))
