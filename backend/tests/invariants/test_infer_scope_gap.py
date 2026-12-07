"""Invariants of the inference scope applied to gap composition (INF-D02).

`analyse_gaps` composes one finding per pinned requirement from stored records; INF-D01 published
the deterministic allowlist a run may select from, and this card makes the composer honour it.
`GapAttempt.scope` carries that allowlist and is optional: `None` keeps the composition every
earlier caller and test had, while a supplied scope adds refusals and not one field of its own.

**The scope is authoritative over the proposal, never over the pins.** A scope is built from the
same reviewed requirement records, the same reviewed graph and the same exact source versions the
attempt pinned. A composed finding is refused when its requirement is not in the scope at that
record version, when its analysed skill is not one of that requirement's reviewed mappings, when a
transfer starts from an ability the scope does not hold as a reviewed prerequisite, or when a
passage it retains is not an exact `CitationScope`: source, snapshot, version, offsets and facet,
with an excluded source refused even at a matching version.

**Nothing is narrowed to make a proposal pass.** A refusal is the typed `ContractValidationError`
carrying `INVALID_DOCUMENT`; it names a requirement, a canonical identifier or a stored passage,
never model text, and the composer returns no result and writes nothing, which these tests prove
with an audit hook rather than with a description.

**The honest paths stay unchanged.** A requirement nothing establishes is still returned once as
`unknown`, a missing evidence item is never turned into a confirmed gap, and supplying a scope that
permits everything the pins support composes exactly the findings the unscoped attempt composes —
the scope decides admission, never content.

Every fixture is synthetic and comes from the committed `backend-01` scenario or from invented
identifiers, and every value is built through the real contract constructors: no test hand-builds a
dictionary, reads a clock, opens a file, calls a provider or weakens an existing gap invariant.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Final

import pytest

from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.gap_analysis import GapBasis
from roleward.engine.contracts.knowledge import (
    ContractValidationError,
    KnowledgeStatus,
    RelationBasis,
)
from roleward.engine.contracts.requirements import (
    GapClassification,
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
)
from roleward.engine.ports.knowledge_catalog import AliasClaimKind, normalise_alias_key
from roleward.engine.runtime.candidate_analysis import (
    ClaimFinding,
    TransferHypothesis,
    Uncertainty,
)
from roleward.engine.runtime.entity_resolver import (
    EntityResolution,
    ResolutionCandidate,
    ResolutionOutcome,
)
from roleward.engine.runtime.gap_analysis import (
    CandidateInputs,
    GapAnalysisResult,
    GapAttempt,
    GapFinding,
    PinnedClaim,
    RequirementFinding,
    analyse_gaps,
    reviewed_skill_ids,
)
from roleward.engine.runtime.gap_proposal import GapAnalystProposal, ProposedGapFinding
from roleward.engine.runtime.inference_scope import (
    CitationScope,
    InferenceScope,
    build_inference_scope,
)
from roleward.engine.runtime.input_text import VerifiedSpan
from roleward.engine.runtime.knowledge_graph import EdgeProvenance, GraphEdge, KnowledgeGraph
from roleward.engine.runtime.knowledge_seed import load_committed_seed

#: Frozen synthetic scenario whose texts the fixture spans quote.
SCENARIO_ID: Final[str] = "backend-01"

#: Application-issued identifiers the fixtures pin; every one is a lowercase UUIDv7.
JOB_SOURCE_ID: Final[str] = "source:0190f3a0-5555-7000-8000-000000000001"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-4444-7000-8000-000000000001"
CV_SOURCE_RECORD_ID: Final[str] = "source:0190f3a0-4444-7000-8000-000000000002"
CSHARP_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000002"
DISTRIBUTED_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000003"
IDEMPOTENCY_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000004"
SUBSTITUTED_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000005"
CSHARP_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000001"
NETWORKING_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000002"

#: Canonical skills the fixtures map, claim and transfer over, all D-04 slugs.
CSHARP_SKILL: Final[str] = "skill:csharp"
DISTRIBUTED_SKILL: Final[str] = "skill:distributed-systems"
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"
NETWORKING_SKILL: Final[str] = "skill:network-state-synchronisation"

#: Surface a candidate used for the transfer target, resolved to the distributed-systems skill.
TRANSFER_TARGET_SURFACE: Final[str] = "Backend concurrency and distributed state"

#: Record versions the fixtures pin; the C# requirement is at 2 and the others at 3.
REQUIREMENT_VERSION: Final[int] = 3
CSHARP_REQUIREMENT_VERSION: Final[int] = 2
CLAIM_VERSION: Final[int] = 4
SOURCE_VERSION: Final[int] = 2

#: Fixed observation time, so no fixture reads a clock.
OBSERVED_AT: Final[datetime] = datetime(2026, 2, 2, 9, 0, tzinfo=UTC)

#: Passages quoted from the frozen scenario texts, each an exact slice of its document.
CSHARP_QUOTE: Final[str] = "Wrote the match-session allocator in C#"
NETWORKING_QUOTE: Final[str] = "Owned the netcode for a squad-based shooter"
PACKET_LOSS_QUOTE: Final[str] = (
    "Profiled and fixed a desynchronisation fault that only appeared under packet loss."
)
CSHARP_ADVERT_QUOTE: Final[str] = "C# experience required"
DISTRIBUTED_ADVERT_QUOTE: Final[str] = "Experience with distributed systems is desirable"

#: Requirement wordings, taken from the frozen advert or written here in the repository's own words.
CSHARP_TEXT: Final[str] = "C# experience required: our services are written in C# on .NET."
DISTRIBUTED_TEXT: Final[str] = "Experience with distributed systems is desirable, not essential."
IDEMPOTENCY_TEXT: Final[str] = (
    "Retried write requests should be handled idempotently, inferred from the reliability "
    "requirement rather than stated by the employer."
)
SUBSTITUTED_TEXT: Final[str] = "Reason about service behaviour under concurrent writes."

#: Depth the inferred idempotency requirement states.
IDEMPOTENCY_DEPTH: Final[str] = "Working depth: idempotent handling of retried write requests."

#: Transfer scope the fixture hypothesis states, kept out of every refusal message.
TRANSFER_CONDITION: Final[str] = (
    "A hypothesis only: debugging packet-loss desynchronisation in a tick-based game server may "
    "reduce the effort of learning backend concurrency, and it does not establish HTTP API design "
    "or production operations ability."
)

#: Proposal narratives, asserted absent from any refusal and from the scope itself.
CSHARP_RATIONALE: Final[str] = (
    "Claim c1 quotes the CV line about writing the match-session allocator in C#, which documents "
    "the requirement's own skill."
)
TRANSFER_RATIONALE: Final[str] = (
    "Claim c2 documents netcode ownership, which the pinned hypothesis transfers to distributed "
    "systems as a hypothesis only."
)
UNKNOWN_RATIONALE: Final[str] = (
    "No pinned claim is about api-idempotency, so the omission is unknown rather than a positive "
    "match or a confirmed gap."
)
UNCERTAINTY: Final[str] = "Synthetic residual uncertainty."

#: Audit-event prefixes that would mean the composer touched something outside its inputs.
EFFECT_EVENT_PREFIXES: Final[tuple[str, ...]] = ("open", "socket.", "subprocess.", "os.system")


def _scenario_text(attribute: str) -> str:
    """Return one frozen `backend-01` text through the repository's scenario loader.

    Args:
        attribute: `job_text` or `candidate_text`.

    Returns:
        The exact decoded text, which is the only text a fixture span may quote.

    Raises:
        AssertionError: If the scenario carries no text for the attribute, because the frozen
            fixture this card depends on is then broken rather than absent by design.
    """
    scenario = load_scenario(SCENARIO_ID)
    if attribute == "job_text":
        assert scenario.job_text is not None, "backend-01 must carry a job text"
        return scenario.job_text
    assert attribute == "candidate_text", f"unknown scenario text {attribute!r}"
    assert scenario.candidate_text is not None, "backend-01 must carry a candidate text"
    return scenario.candidate_text


def _verified(text: str, needle: str, snapshot_id: str) -> VerifiedSpan:
    """Build one verified passage from an exact slice of a document.

    Args:
        text: Document the passage must occur in.
        needle: Passage to quote; it must occur verbatim.
        snapshot_id: Snapshot identifier the passage addresses.

    Returns:
        The half-open code-point range and the exact excerpt the document holds there.
    """
    start = text.index(needle)
    return VerifiedSpan(
        snapshot_id=snapshot_id, start=start, end=start + len(needle), excerpt=needle
    )


def _cv_span(needle: str) -> VerifiedSpan:
    """Build one verified passage of the frozen candidate CV.

    Args:
        needle: Passage to quote verbatim from the candidate text.

    Returns:
        The verified span over the CV snapshot.
    """
    return _verified(_scenario_text("candidate_text"), needle, CV_SOURCE_ID)


def _job_span(needle: str) -> SourceSpan:
    """Build one exact excerpt of the frozen advert for an explicit requirement.

    Args:
        needle: Passage to quote from the advert.

    Returns:
        The validated source span the explicit requirement cites.
    """
    text = _scenario_text("job_text")
    start = text.index(needle)
    return SourceSpan(
        snapshot_id=JOB_SOURCE_ID,
        start=start,
        end=start + len(needle),
        excerpt=text[start : start + len(needle)],
        index_state="indexed",
    )


def _requirement(
    identifier: str,
    *,
    text: str,
    skill_id: str,
    mapped_skill_ids: tuple[str, ...] | None = None,
    priority: RequirementPriority = RequirementPriority.ESSENTIAL,
    basis: RequirementBasis = RequirementBasis.EXPLICIT,
    span: SourceSpan | None = None,
    depth: str | None = None,
) -> Requirement:
    """Build one validated synthetic requirement over the frozen advert.

    Args:
        identifier: `requirement:<uuid7>` identifier.
        text: Requirement wording.
        skill_id: The canonical skill the reviewed decision analyses.
        mapped_skill_ids: Reviewed mappings the requirement carries; `None` maps `skill_id` alone.
            A wider tuple is what a substituted mapping is chosen from.
        priority: Priority the posting states, or `uncertain` for an inferred topic.
        basis: Explicit when the advert states it, inferred when the engine proposed it.
        span: Exact advert passage for an explicit requirement.
        depth: Expected depth, when one is stated.

    Returns:
        The validated requirement, which refuses a span on an inferred item by itself.
    """
    return Requirement(
        id=identifier,
        snapshot_id=JOB_SOURCE_ID,
        text=text,
        priority=priority,
        basis=basis,
        span=span,
        target_depth=depth,
        mapped_skill_ids=((skill_id,) if mapped_skill_ids is None else mapped_skill_ids),
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _source(
    identifier: str, *, kind: str, title: str, version: int = SOURCE_VERSION
) -> SourceSnapshot:
    """Build one synthetic captured-source snapshot.

    Args:
        identifier: `source:<uuid7>` snapshot identifier.
        kind: Snapshot kind, for example `job_text` or `cv`.
        title: Human-readable title.
        version: Source version the snapshot carries.

    Returns:
        A validated snapshot with synthetic metadata and no real content.
    """
    return SourceSnapshot(
        id=identifier,
        version=version,
        kind=kind,
        title=title,
        locator="private://synthetic-fixture",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="indexed",
        content_hash="0" * 64,
        fetched_at=OBSERVED_AT,
        applicability="synthetic fixture analysis",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _candidate(canonical_id: str, label: str) -> ResolutionCandidate:
    """Build one reviewed catalog claim on a resolved surface.

    Args:
        canonical_id: Stable identifier the reviewed entry carries.
        label: Published label the claim matched.

    Returns:
        A label claim, which carries no alias context and no sense.
    """
    return ResolutionCandidate(
        canonical_id=canonical_id,
        kind="skill",
        label=label,
        domain="backend-engineering",
        status=KnowledgeStatus.ACCEPTED,
        claim=AliasClaimKind.LABEL,
        text=label,
        context=None,
        sense=None,
        context_supported=False,
    )


def _resolution(surface: str, canonical_id: str) -> EntityResolution:
    """Build one reviewed resolver decision that reuses a single canonical entry.

    Args:
        surface: Mention the caller resolved.
        canonical_id: Reviewed entry the decision pins.

    Returns:
        The decision, keyed by the same normalised surface the resolver itself would produce.
    """
    return EntityResolution(
        surface_key=normalise_alias_key(surface),
        outcome=ResolutionOutcome.REUSE,
        canonical_id=canonical_id,
        kind="skill",
        status=KnowledgeStatus.ACCEPTED,
        shortlist=(_candidate(canonical_id, surface),),
        rationale=f"Synthetic reviewed reuse of {canonical_id}.",
        catalog_version=1,
        context=None,
    )


def _findings() -> tuple[RequirementFinding, ...]:
    """Build the three requirement findings of the frozen `backend-01` shape, out of order.

    Returns:
        The documented C# requirement at version 2 and the distributed-systems and inferred
        idempotency requirements at version 3, each with its reviewed mapping decision.
    """
    return (
        RequirementFinding(
            requirement=_requirement(
                IDEMPOTENCY_REQUIREMENT_ID,
                text=IDEMPOTENCY_TEXT,
                priority=RequirementPriority.UNCERTAIN,
                basis=RequirementBasis.INFERRED,
                skill_id=IDEMPOTENCY_SKILL,
                depth=IDEMPOTENCY_DEPTH,
            ),
            version=REQUIREMENT_VERSION,
            resolution=_resolution(IDEMPOTENCY_TEXT, IDEMPOTENCY_SKILL),
        ),
        RequirementFinding(
            requirement=_requirement(
                DISTRIBUTED_REQUIREMENT_ID,
                text=DISTRIBUTED_TEXT,
                priority=RequirementPriority.DESIRABLE,
                skill_id=DISTRIBUTED_SKILL,
                span=_job_span(DISTRIBUTED_ADVERT_QUOTE),
            ),
            version=REQUIREMENT_VERSION,
            resolution=_resolution(DISTRIBUTED_TEXT, DISTRIBUTED_SKILL),
        ),
        RequirementFinding(
            requirement=_requirement(
                CSHARP_REQUIREMENT_ID,
                text=CSHARP_TEXT,
                skill_id=CSHARP_SKILL,
                span=_job_span(CSHARP_ADVERT_QUOTE),
            ),
            version=CSHARP_REQUIREMENT_VERSION,
            resolution=_resolution(CSHARP_TEXT, CSHARP_SKILL),
        ),
    )


def _csharp_finding() -> RequirementFinding:
    """Return the documented C# requirement's pinned finding.

    Returns:
        The requirement at version 2 whose reviewed mapping is `skill:csharp`.
    """
    csharp = next(
        finding for finding in _findings() if finding.requirement.id == CSHARP_REQUIREMENT_ID
    )
    return csharp


def _distributed_finding() -> RequirementFinding:
    """Return the distributed-systems requirement's pinned finding.

    Returns:
        The requirement at version 3 whose reviewed mapping is `skill:distributed-systems`.
    """
    distributed = next(
        finding for finding in _findings() if finding.requirement.id == DISTRIBUTED_REQUIREMENT_ID
    )
    return distributed


def _claim(
    identifier: str,
    skill_id: str,
    basis: ClaimBasis,
    *,
    scope: str,
    asserted_level: str,
    source_ids: tuple[str, ...] = (),
) -> CompetencyClaim:
    """Build one validated synthetic competency claim.

    Args:
        identifier: `claim:<uuid7>` identifier the application would have issued.
        skill_id: Canonical skill the claim is about.
        basis: Whether a stored source states the claim or the learner reported it.
        scope: Scope the claim holds at.
        asserted_level: The learner's own words about their level.
        source_ids: Snapshots a source-backed claim rests on.

    Returns:
        The validated claim; the contract itself refuses a basis/source mismatch.
    """
    return CompetencyClaim(
        id=identifier,
        skill_id=skill_id,
        scope=scope,
        asserted_level=asserted_level,
        basis=basis,
        source_ids=source_ids,
        asserted_at=OBSERVED_AT,
    )


def _pinned(
    claim: CompetencyClaim,
    *,
    surface: str,
    uncertainty: Uncertainty,
    span: VerifiedSpan,
    version: int = CLAIM_VERSION,
) -> PinnedClaim:
    """Pair one claim with the span-verified finding it was minted from.

    Args:
        claim: Validated claim record.
        surface: Skill label the candidate used, which must resolve to the claim's skill.
        uncertainty: What the CV leaves open about the claim.
        span: Verified passage the claim rests on.
        version: Record version the analysis pins.

    Returns:
        The pinned claim the composer consumes.
    """
    finding = ClaimFinding(
        logical_key=f"candidate:{claim.id}",
        reference="c1",
        skill=surface,
        basis=claim.basis,
        uncertainty=uncertainty,
        asserted_level=claim.asserted_level if claim.basis is ClaimBasis.SELF_REPORTED else None,
        experience_reference=None,
        span=span,
    )
    return PinnedClaim(claim=claim, version=version, finding=finding)


def _claims() -> tuple[PinnedClaim, ...]:
    """Build the two documented candidate claims of the frozen `backend-01` shape.

    Returns:
        The C# claim and the game-networking claim, each quoting an exact CV passage.
    """
    return (
        _pinned(
            _claim(
                CSHARP_CLAIM_ID,
                CSHARP_SKILL,
                ClaimBasis.SOURCE_BACKED,
                scope="Service code in a small game studio",
                asserted_level="Working knowledge from the match-session allocator",
                source_ids=(CV_SOURCE_ID,),
            ),
            surface="C#",
            uncertainty=Uncertainty.STATED,
            span=_cv_span(CSHARP_QUOTE),
        ),
        _pinned(
            _claim(
                NETWORKING_CLAIM_ID,
                NETWORKING_SKILL,
                ClaimBasis.SOURCE_BACKED,
                scope="Tick-based multiplayer state synchronisation",
                asserted_level="Owned the netcode for a squad-based shooter",
                source_ids=(CV_SOURCE_ID,),
            ),
            surface="Unity multiplayer state synchronisation",
            uncertainty=Uncertainty.STATED,
            span=_cv_span(NETWORKING_QUOTE),
        ),
    )


def _resolutions() -> tuple[EntityResolution, ...]:
    """Build every reviewed decision the fixture findings and claims reference.

    Returns:
        One decision per requirement surface, claim surface and transfer surface.
    """
    return (
        *(_finding.resolution for _finding in _findings()),
        _resolution("C#", CSHARP_SKILL),
        _resolution("Unity multiplayer state synchronisation", NETWORKING_SKILL),
        _resolution(TRANSFER_TARGET_SURFACE, DISTRIBUTED_SKILL),
    )


def _transfer() -> TransferHypothesis:
    """Build the candidate's game-networking transfer hypothesis.

    Returns:
        A hypothesis from the documented networking ability to the transfer target, with the
        packet-loss passage as its starting quote.
    """
    return TransferHypothesis(
        logical_key="candidate:h1",
        reference="h1",
        status="hypothesis",
        from_skill="Unity multiplayer state synchronisation",
        to_skill=TRANSFER_TARGET_SURFACE,
        condition=TRANSFER_CONDITION,
        span=_cv_span(PACKET_LOSS_QUOTE),
    )


def _sources() -> tuple[SourceSnapshot, ...]:
    """Build the two snapshots the fixtures quote.

    Returns:
        The frozen candidate CV and advert, both at the pinned source version.
    """
    return (
        _source(CV_SOURCE_ID, kind="cv", title="Synthetic candidate CV"),
        _source(JOB_SOURCE_ID, kind="job_text", title="Synthetic job advert"),
    )


def _inputs(
    resolutions: Sequence[EntityResolution] | None = None,
) -> CandidateInputs:
    """Build the candidate-side input bundle the fixtures pin.

    Args:
        resolutions: Reviewed decisions to supply; `None` uses the fixture's own set.

    Returns:
        The two snapshots, the two documented claims, the transfer hypothesis and the decisions.
    """
    return CandidateInputs(
        sources=_sources(),
        claims=_claims(),
        transfers=(_transfer(),),
        resolutions=tuple(_resolutions() if resolutions is None else resolutions),
    )


def _attempt(
    scope: InferenceScope | None = None,
    *,
    findings: Sequence[RequirementFinding] | None = None,
    resolutions: Sequence[EntityResolution] | None = None,
) -> GapAttempt:
    """Build the pinned attempt over the frozen fixture shape.

    Args:
        scope: Allowlist the run published, or `None` for the composition every earlier caller had.
        findings: Requirement findings; `None` uses the three frozen ones.
        resolutions: Reviewed resolver decisions to supply; `None` uses the fixture's own set.

    Returns:
        The attempt with the reviewed catalog version, its reviewed identifiers and the scope.
    """
    catalog_version = load_committed_seed().version
    return GapAttempt(
        findings=tuple(_findings() if findings is None else findings),
        candidate=_inputs(resolutions),
        catalog_version=catalog_version,
        reviewed_skills=reviewed_skill_ids(catalog_version),
        scope=scope,
    )


def _prerequisite_edge(dependent: str, prerequisite: str) -> GraphEdge:
    """Build one reviewed `HAS_PREREQUISITE` edge in the IDD §3.3 direction.

    Args:
        dependent: Canonical skill the prerequisite is required for, the edge's `from_id`.
        prerequisite: Canonical skill studied first, the edge's `to_id`.

    Returns:
        An accepted, pedagogically inferred edge with synthetic provenance.
    """
    return GraphEdge(
        from_id=dependent,
        to_id=prerequisite,
        type=RelationType.HAS_PREREQUISITE,
        basis=RelationBasis.INFERRED,
        status=KnowledgeStatus.ACCEPTED,
        condition=None,
        rationale="Synthetic reviewed prerequisite, stated for the scope allowlist only.",
        provenance=EdgeProvenance(
            publisher="synthetic fixture",
            reference="in-memory scope probe, never committed",
            version="1",
            licence="internal",
            permission_basis="pedagogical_inference",
        ),
    )


def _prerequisite_graph() -> KnowledgeGraph:
    """Compose the reviewed graph that states the transfer's starting ability as a prerequisite.

    Returns:
        A one-edge graph holding `HAS_PREREQUISITE` from distributed systems to game networking,
        so the scope permits the ability the fixture's transfer hypothesis starts from.
    """
    return KnowledgeGraph(
        version=1,
        seed_version=1,
        review_status=KnowledgeStatus.ACCEPTED,
        edges=(_prerequisite_edge(DISTRIBUTED_SKILL, NETWORKING_SKILL),),
    )


def _citation(
    span: VerifiedSpan,
    *,
    source_id: str = CV_SOURCE_ID,
    snapshot_id: str | None = None,
    version: int = SOURCE_VERSION,
    facet: str | None = None,
) -> CitationScope:
    """Build one citation candidate keyed by a fixture passage.

    Args:
        span: Verified passage the candidate authorises.
        source_id: Source record the candidate belongs to.
        snapshot_id: Snapshot the passage addresses; `None` uses the span's own snapshot.
        version: Snapshot version the candidate pins.
        facet: Facet the passage was selected for, or `None` for a gap passage.

    Returns:
        The validated candidate key.
    """
    return CitationScope(
        source_id=source_id,
        snapshot_id=span.snapshot_id if snapshot_id is None else snapshot_id,
        version=version,
        span_start=span.start,
        span_end=span.end,
        facet=facet,
    )


def _citations() -> tuple[CitationScope, ...]:
    """Build the candidates every passage the truthful proposal retains is keyed by.

    Returns:
        One facet-free candidate per CV passage the two claims and the hypothesis quote.
    """
    return (
        _citation(_cv_span(CSHARP_QUOTE)),
        _citation(_cv_span(NETWORKING_QUOTE)),
        _citation(_cv_span(PACKET_LOSS_QUOTE)),
    )


def _scope(
    *,
    findings: Sequence[RequirementFinding] | None = None,
    citations: Sequence[CitationScope] | None = None,
    excluded: Sequence[str] = (),
    prerequisites: bool = True,
) -> InferenceScope:
    """Build the run's allowlist over the fixture's reviewed records.

    Args:
        findings: Requirements the scope pins; `None` pins the three frozen ones.
        citations: Authorised citation keys; `None` uses the fixture's permitted passages.
        excluded: Sources the learner deselected.
        prerequisites: Whether the reviewed prerequisite graph is supplied. `False` admits no
            prerequisite, which is how an unreviewed transfer endpoint is exercised.

    Returns:
        The deterministic scope the attempt carries.
    """
    return build_inference_scope(
        requirements=tuple(_findings() if findings is None else findings),
        claims=tuple(pinned.claim for pinned in _claims()),
        citation_candidates=tuple(_citations() if citations is None else citations),
        excluded_source_ids=tuple(excluded),
        graph=_prerequisite_graph() if prerequisites else None,
    )


def _documented_finding(requirement: str = "r1") -> ProposedGapFinding:
    """Build the proposal's documented finding over the C# claim.

    Args:
        requirement: Call-local requirement reference, which is `r1` in the frozen numbering.

    Returns:
        A documented, supported finding citing the pinned C# claim.
    """
    return ProposedGapFinding(
        requirement=requirement,
        basis=GapBasis.DOCUMENTED,
        classification=GapClassification.SUPPORTED,
        uncertainty=UNCERTAINTY,
        rationale=CSHARP_RATIONALE,
        claim_refs=("c1",),
    )


def _transfer_finding(requirement: str = "r2") -> ProposedGapFinding:
    """Build the proposal's inferred-transfer finding over the pinned hypothesis.

    Args:
        requirement: Call-local requirement reference, which is `r2` in the frozen numbering.

    Returns:
        A transfer finding citing the pinned networking claim and the hypothesis's scope.
    """
    return ProposedGapFinding(
        requirement=requirement,
        basis=GapBasis.INFERRED_TRANSFER,
        classification=GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
        uncertainty=UNCERTAINTY,
        rationale=TRANSFER_RATIONALE,
        claim_refs=("c2",),
        transfer_scope=TRANSFER_CONDITION,
    )


def _unknown_finding(requirement: str = "r3") -> ProposedGapFinding:
    """Build the proposal's unknown finding for the inferred idempotency requirement.

    Args:
        requirement: Call-local requirement reference, which is `r3` in the frozen numbering.

    Returns:
        An unknown finding that cites nothing and repeats the requirement's stated depth.
    """
    return ProposedGapFinding(
        requirement=requirement,
        basis=GapBasis.UNKNOWN,
        classification=GapClassification.UNKNOWN,
        depth=IDEMPOTENCY_DEPTH,
        uncertainty=UNCERTAINTY,
        rationale=UNKNOWN_RATIONALE,
    )


def _proposal(*findings: ProposedGapFinding) -> GapAnalystProposal:
    """Build one proposal from the given findings.

    Args:
        findings: Proposed findings, in any order.

    Returns:
        The validated proposal.
    """
    return GapAnalystProposal(findings=tuple(findings))


def _truthful_proposal() -> GapAnalystProposal:
    """Build the proposal the frozen fixture's pinned records support.

    Returns:
        One finding per pinned requirement: a documented claim, a scoped transfer and an unknown
        the scope also permits.
    """
    return _proposal(_documented_finding(), _transfer_finding(), _unknown_finding())


def _with_finding(
    proposal: GapAnalystProposal, replacement: ProposedGapFinding
) -> GapAnalystProposal:
    """Replace the finding one proposal states for one requirement reference.

    Args:
        proposal: Proposal to copy.
        replacement: Finding that takes the place of the one with the same reference.

    Returns:
        The proposal with the replacement applied, in the original order.
    """
    return _proposal(
        *(
            replacement if finding.requirement == replacement.requirement else finding
            for finding in proposal.findings
        )
    )


def _gap_for_skill(result: GapAnalysisResult, skill_id: str) -> GapFinding:
    """Return the one finding a result holds for a canonical skill.

    Args:
        result: Analysis result to search.
        skill_id: Skill whose finding is wanted.

    Returns:
        The matching finding.

    Raises:
        AssertionError: If the result holds no finding, or more than one, for that skill.
    """
    matches = [gap for gap in result.gaps if gap.skill_id == skill_id]
    assert len(matches) == 1, f"expected one finding for {skill_id}, got {len(matches)}"
    return matches[0]


def _refused(
    attempt: GapAttempt, proposal: GapAnalystProposal
) -> tuple[ContractValidationError, str]:
    """Run one composition expected to be refused and return the typed error and its message.

    Args:
        attempt: Attempt to compose, carrying the scope under test.
        proposal: Proposal to compose.

    Returns:
        The raised failure and its message, for code and fragment assertions.

    Raises:
        AssertionError: If the composition is not refused, or is refused with another code.
    """
    with pytest.raises(ContractValidationError) as refused:
        analyse_gaps(attempt, proposal)
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    return refused.value, str(refused.value)


@contextmanager
def _effect_recorder() -> Generator[list[str]]:
    """Record file, socket and process audit events while the block runs.

    Yields:
        The list the hook appends to. `sys.addaudithook` cannot be removed once installed, so the
        hook stays for the session and records nothing outside this block.
    """
    events: list[str] = []
    active = {"recording": True}

    def observe(event: str, args: tuple[object, ...]) -> None:
        """Record one audit event whose name has a watched prefix.

        Args:
            event: Audit event name.
            args: Event arguments, ignored: the name is the whole signal for these prefixes.
        """
        del args
        if active["recording"] and any(
            event.startswith(prefix) for prefix in EFFECT_EVENT_PREFIXES
        ):
            events.append(event)

    sys.addaudithook(observe)
    try:
        yield events
    finally:
        active["recording"] = False


# --- A permitted finding passes ---------------------------------------------------------------


def test_a_scoped_gap_finding_with_permitted_requirement_skill_and_span_passes() -> None:
    """A finding whose requirement, skill and passage the scope permits is composed unchanged."""
    scope = _scope()
    # The three keys the truthful proposal selects are all in the published allowlist before the
    # composition runs, so the pass below is an admission decision rather than a relaxed check.
    assert scope.permits_requirement(CSHARP_REQUIREMENT_ID, CSHARP_REQUIREMENT_VERSION)
    assert scope.permits_skill(CSHARP_REQUIREMENT_ID, CSHARP_REQUIREMENT_VERSION, CSHARP_SKILL)
    assert scope.permits_citation(_citation(_cv_span(CSHARP_QUOTE)))
    assert scope.permits_citation(_citation(_cv_span(PACKET_LOSS_QUOTE)))

    result = analyse_gaps(_attempt(scope=scope), _truthful_proposal())

    assert len(result.gaps) == 3
    csharp = _gap_for_skill(result, CSHARP_SKILL)
    assert csharp.requirement.id == CSHARP_REQUIREMENT_ID
    assert csharp.requirement.version == CSHARP_REQUIREMENT_VERSION
    assert csharp.basis is GapBasis.DOCUMENTED
    assert [ref.id for ref in csharp.claim_refs] == [CSHARP_CLAIM_ID]
    assert csharp.spans == (_cv_span(CSHARP_QUOTE),)
    assert [ref.version for ref in csharp.source_refs] == [SOURCE_VERSION]

    # A scope may key a candidate by the source record a claim rests on while the passage it quotes
    # addresses a snapshot of that source: the composer matches that half of the pin too, so a
    # stored shape that keeps the two identifiers apart admits the same finding.
    split_claim = _pinned(
        _claim(
            CSHARP_CLAIM_ID,
            CSHARP_SKILL,
            ClaimBasis.SOURCE_BACKED,
            scope="Service code in a small game studio",
            asserted_level="Working knowledge from the match-session allocator",
            source_ids=(CV_SOURCE_RECORD_ID,),
        ),
        surface="C#",
        uncertainty=Uncertainty.STATED,
        span=_cv_span(CSHARP_QUOTE),
    )
    split_scope = _scope(
        findings=(_csharp_finding(),),
        citations=(_citation(_cv_span(CSHARP_QUOTE), source_id=CV_SOURCE_RECORD_ID),),
    )
    split_attempt = dataclasses.replace(
        _attempt(scope=split_scope, findings=(_csharp_finding(),)),
        candidate=CandidateInputs(
            sources=(
                *_sources(),
                _source(CV_SOURCE_RECORD_ID, kind="cv", title="Synthetic source record"),
            ),
            claims=(split_claim,),
            transfers=(),
            resolutions=_resolutions(),
        ),
    )

    split = analyse_gaps(split_attempt, _proposal(_documented_finding()))

    assert [ref.id for ref in split.gaps[0].source_refs] == [CV_SOURCE_RECORD_ID]


# --- Extra requirements, substituted skills and unreviewed endpoints ---------------------------


def test_an_extra_requirement_not_in_the_scope_is_refused_without_a_finding() -> None:
    """A pinned requirement the scope omits is refused, and no finding is returned for it."""
    scope = _scope(findings=(_csharp_finding(),))
    assert not scope.permits_requirement(DISTRIBUTED_REQUIREMENT_ID, REQUIREMENT_VERSION)

    failure, message = _refused(_attempt(scope=scope), _truthful_proposal())

    assert failure.code is ErrorCode.INVALID_DOCUMENT
    assert DISTRIBUTED_REQUIREMENT_ID in message
    assert "not in the inference scope" in message
    # The same scope composes the requirement it does permit, so the refusal left no partial state
    # behind: the only change is which findings the scope admits.
    permitted = analyse_gaps(
        _attempt(scope=scope, findings=(_csharp_finding(),)), _proposal(_documented_finding())
    )
    assert [gap.requirement.id for gap in permitted.gaps] == [CSHARP_REQUIREMENT_ID]


def test_a_substituted_skill_for_a_permitted_requirement_is_refused() -> None:
    """A review decision that pins another mapped skill than the scope published is refused."""
    attempt_finding = RequirementFinding(
        requirement=_requirement(
            SUBSTITUTED_REQUIREMENT_ID,
            text=SUBSTITUTED_TEXT,
            skill_id=DISTRIBUTED_SKILL,
            mapped_skill_ids=(CSHARP_SKILL, DISTRIBUTED_SKILL),
            span=_job_span(DISTRIBUTED_ADVERT_QUOTE),
        ),
        version=REQUIREMENT_VERSION,
        resolution=_resolution(SUBSTITUTED_TEXT, DISTRIBUTED_SKILL),
    )
    reviewed = RequirementFinding(
        requirement=_requirement(
            SUBSTITUTED_REQUIREMENT_ID,
            text=SUBSTITUTED_TEXT,
            skill_id=CSHARP_SKILL,
            span=_job_span(DISTRIBUTED_ADVERT_QUOTE),
        ),
        version=REQUIREMENT_VERSION,
        resolution=_resolution(SUBSTITUTED_TEXT, CSHARP_SKILL),
    )
    scope = _scope(findings=(reviewed,))
    resolutions = (*_resolutions(), _resolution(SUBSTITUTED_TEXT, DISTRIBUTED_SKILL))
    proposal = _proposal(
        ProposedGapFinding(
            requirement="r1",
            basis=GapBasis.UNKNOWN,
            classification=GapClassification.UNKNOWN,
            uncertainty=UNCERTAINTY,
            rationale="Nothing pinned is about the substituted skill.",
        )
    )
    assert scope.permits_skill(SUBSTITUTED_REQUIREMENT_ID, REQUIREMENT_VERSION, CSHARP_SKILL)
    assert not scope.permits_skill(
        SUBSTITUTED_REQUIREMENT_ID, REQUIREMENT_VERSION, DISTRIBUTED_SKILL
    )
    # The pins alone accept the substituted mapping, so the refusal is the scope's decision.
    unscoped = analyse_gaps(
        _attempt(findings=(attempt_finding,), resolutions=resolutions), proposal
    )
    assert _gap_for_skill(unscoped, DISTRIBUTED_SKILL).basis is GapBasis.UNKNOWN

    _failure, message = _refused(
        _attempt(scope=scope, findings=(attempt_finding,), resolutions=resolutions), proposal
    )

    assert SUBSTITUTED_REQUIREMENT_ID in message
    assert DISTRIBUTED_SKILL in message
    assert "not a reviewed mapping" in message


def test_an_unreviewed_prerequisite_or_transfer_endpoint_is_refused() -> None:
    """A transfer whose starting ability is not a reviewed prerequisite is refused."""
    attempt = _attempt(scope=_scope(prerequisites=False), findings=(_distributed_finding(),))
    proposal = _proposal(_transfer_finding("r1"))
    unreviewed = attempt.scope
    assert unreviewed is not None
    assert not unreviewed.permits_prerequisite(NETWORKING_SKILL)
    assert unreviewed.permits_skill(
        DISTRIBUTED_REQUIREMENT_ID, REQUIREMENT_VERSION, DISTRIBUTED_SKILL
    )

    _failure, message = _refused(attempt, proposal)

    assert NETWORKING_SKILL in message
    assert "reviewed prerequisite" in message
    assert DISTRIBUTED_REQUIREMENT_ID in message
    # Once the reviewed graph publishes the edge, the same proposal composes, so the refusal was
    # about the unreviewed endpoint rather than about transfers.
    permitted = analyse_gaps(_attempt(scope=_scope(), findings=(_distributed_finding(),)), proposal)
    transferred = _gap_for_skill(permitted, DISTRIBUTED_SKILL)
    assert transferred.mapping.relation_type is RelationType.TRANSFERABLE_TO
    assert transferred.mapping.from_id == NETWORKING_SKILL


# --- Exact citations, wrong versions and excluded sources -------------------------------------


def test_a_wrong_source_snapshot_or_version_citation_is_refused() -> None:
    """A passage at another snapshot or another version is not a candidate the scope authorises."""
    passage = _cv_span(CSHARP_QUOTE)
    findings = (_csharp_finding(),)
    proposal = _proposal(_documented_finding())
    # A matching version at the wrong snapshot: the advert never stated this claim, so the key
    # differs in the one field a near match would hide.
    wrong_snapshot = _scope(
        findings=findings, citations=(_citation(passage, snapshot_id=JOB_SOURCE_ID),)
    )
    failure, message = _refused(_attempt(wrong_snapshot, findings=findings), proposal)
    assert failure.code is ErrorCode.INVALID_DOCUMENT
    assert CV_SOURCE_ID in message
    assert f"{passage.start}-{passage.end}" in message
    # The right snapshot at another version: a re-versioned passage is another key, never a match.
    wrong_version = _scope(
        findings=findings, citations=(_citation(passage, version=SOURCE_VERSION + 1),)
    )
    _failure, versioned_message = _refused(_attempt(wrong_version, findings=findings), proposal)
    assert CV_SOURCE_ID in versioned_message
    assert "citation candidate" in versioned_message
    # The exact key is the one the permitted scope holds, so the two refusals above are exactness.
    exact = _scope(findings=findings, citations=(_citation(passage),))
    assert analyse_gaps(_attempt(exact, findings=findings), proposal).gaps[0].spans == (passage,)


def test_an_excluded_source_is_refused_even_at_a_matching_version() -> None:
    """A candidate from a deselected source is refused, and the matching version cannot help."""
    passage = _cv_span(CSHARP_QUOTE)
    findings = (_csharp_finding(),)
    proposal = _proposal(_documented_finding())
    permitted = _scope(findings=findings, citations=(_citation(passage),))
    excluded = _scope(findings=findings, citations=(_citation(passage),), excluded=(CV_SOURCE_ID,))

    assert permitted.permits_citation(_citation(passage))
    assert excluded.excluded_source_ids == (CV_SOURCE_ID,)
    listed = [
        candidate for candidate in excluded.citation_candidates if candidate == _citation(passage)
    ]
    assert listed == []
    assert not excluded.permits_citation(_citation(passage))

    _failure, message = _refused(_attempt(excluded, findings=findings), proposal)

    assert "excluded" in message
    assert CV_SOURCE_ID in message
    assert f"{passage.start}-{passage.end}" in message


# --- Coverage, unchanged behaviour and the scope's own content --------------------------------


def test_missing_evidence_still_returns_unknown_and_never_a_confirmed_gap() -> None:
    """A requirement nothing establishes stays unknown, and a claimless assertion is refused."""
    scope = _scope()
    result = analyse_gaps(_attempt(scope=scope), _truthful_proposal())

    unknown = result.findings_with_basis(GapBasis.UNKNOWN)
    assert [gap.requirement.id for gap in unknown] == [IDEMPOTENCY_REQUIREMENT_ID]
    gap = unknown[0]
    assert gap.classification is GapClassification.UNKNOWN
    assert gap.claim_refs == ()
    assert gap.source_refs == ()
    assert gap.evidence_refs == ()
    assert gap.spans == ()
    assert all(
        finding.classification is not GapClassification.CONFIRMED_LEARNING_GAP
        for finding in result.gaps
    )
    # A documented finding with no claim is refused rather than promoted on the record's behalf.
    promoted = _with_finding(
        _truthful_proposal(),
        ProposedGapFinding(
            requirement="r3",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            depth=IDEMPOTENCY_DEPTH,
            uncertainty=UNCERTAINTY,
            rationale="Nothing pinned supports this claim, so it is refused.",
        ),
    )
    _failure, message = _refused(_attempt(scope=scope), promoted)
    assert "names at least one pinned claim" in message


def test_no_scope_keeps_the_existing_gap_behavior_unchanged() -> None:
    """An attempt with no scope composes exactly the findings it composed before this card."""
    proposal = _truthful_proposal()
    unscoped = analyse_gaps(_attempt(), proposal)
    explicitly_none = analyse_gaps(_attempt(scope=None), proposal)

    assert explicitly_none == unscoped
    assert len(unscoped.gaps) == 3
    assert {gap.basis for gap in unscoped.gaps} == {
        GapBasis.DOCUMENTED,
        GapBasis.INFERRED_TRANSFER,
        GapBasis.UNKNOWN,
    }
    assert (
        _gap_for_skill(unscoped, DISTRIBUTED_SKILL).mapping.relation_type
        is RelationType.TRANSFERABLE_TO
    )
    # The scope only adds a refusal: the same attempt, scoped without the idempotency requirement,
    # refuses what the unscoped attempt composed.
    partial = _scope(findings=(_csharp_finding(), _distributed_finding()))
    _failure, message = _refused(_attempt(scope=partial), proposal)
    assert IDEMPOTENCY_REQUIREMENT_ID in message


def test_the_refusal_is_typed_and_commits_nothing() -> None:
    """A scoped refusal is the typed document failure, writes nothing and mutates no input."""
    scope = _scope(findings=(_csharp_finding(),))
    attempt = _attempt(scope=scope)
    proposal = _truthful_proposal()
    findings_before = attempt.findings
    candidate_before = attempt.candidate

    with _effect_recorder() as events:
        failure, message = _refused(attempt, proposal)

    assert failure.code is ErrorCode.INVALID_DOCUMENT
    # No model wording reaches the refusal: the narrative and the transfer scope are the proposal's
    # and the message names pinned identifiers only.
    for narrative in (CSHARP_RATIONALE, TRANSFER_RATIONALE, UNKNOWN_RATIONALE, TRANSFER_CONDITION):
        assert narrative not in message
    assert events == []
    assert attempt.findings == findings_before
    assert attempt.candidate == candidate_before
    assert attempt.scope is scope
    assert proposal == _truthful_proposal()
    # Nothing was committed by the refused call, so the permitted subset still composes.
    permitted = analyse_gaps(
        _attempt(scope=scope, findings=(_csharp_finding(),)), _proposal(_documented_finding())
    )
    assert [gap.requirement.id for gap in permitted.gaps] == [CSHARP_REQUIREMENT_ID]


def test_the_scope_never_carries_proposal_text_into_the_finding() -> None:
    """The scope decides admission only: it adds no field and no wording to a composed finding."""
    scope = _scope()
    proposal = _truthful_proposal()

    scoped = analyse_gaps(_attempt(scope=scope), proposal)
    unscoped = analyse_gaps(_attempt(), proposal)

    assert scoped == unscoped
    rendered = json.dumps(dataclasses.asdict(scope), sort_keys=True)
    for narrative in (CSHARP_RATIONALE, TRANSFER_RATIONALE, UNKNOWN_RATIONALE, UNCERTAINTY):
        assert narrative not in rendered
    csharp = _gap_for_skill(scoped, CSHARP_SKILL)
    assert csharp.rationale == CSHARP_RATIONALE
    assert csharp.uncertainty == UNCERTAINTY
    assert [ref.id for ref in csharp.claim_refs] == [CSHARP_CLAIM_ID]
    assert [ref.id for ref in csharp.source_refs] == [CV_SOURCE_ID]
    assert csharp.spans == (_cv_span(CSHARP_QUOTE),)
