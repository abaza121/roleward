"""Invariants of gap composition over pinned evidence (card I1.40).

The Gap Analyst proposes a classification and `analyse_gaps` composes the reviewed record from
the pinned records. These tests are the gate for what the card makes the composer hold.

**Coverage is exact.** The pinned requirements are numbered `r1..rN` once, in a deterministic
order that the context block and the coverage check share. Every pinned requirement is composed
exactly once: a missing finding, a duplicate, a reference the attempt never pinned and a finding
for a requirement outside the pin are all refused. A requirement nothing establishes is still
returned once, with the `unknown` basis.

**One basis, and the matrix reused.** One finding states one of the four bases, and the pair it
forms with a classification is the contract's own table rather than a second copy: a documented
finding cites a pinned source-backed claim about its own skill, a transfer cites the related
ability's claims plus a scope and a pinned hypothesis, a self-report cites the learner's own
claims and never a source, and an unknown finding cites nothing. A false proposal is refused
with `INVALID_DOCUMENT`; nothing is narrowed or dropped to make it pass.

**The response cannot supply identity.** `skill_id`, the requirement, claim and source versions,
the spans and the mapping edges come from the pinned records, so a proposal has no field for an
identifier, a version, an offset, an excerpt, an authorisation scope, an owner or an assessment,
and a response that adds one is refused by the schema rather than stored without it.

**The rule lives where the repair does.** `gap_proposal_rule` validates against the attempt
bound by `bound_attempt`, fails closed when nothing is bound and refuses another task's
document, which is the hook the gateway runs inside the attempt's single bounded repair.

**The frozen `backend-01` shape, encoded rather than described.** The candidate's C# claim is
documented, the self-reported HTTP API limitation is a confirmed learning gap, the netcode then
supports a scoped transfer to distributed systems, and API idempotency — an inferred requirement
no claim mentions — stays unknown with a learning-objective recommendation. The claim spans in
these fixtures are exact slices of the frozen scenario texts.

**Purity.** The composition reads no clock, opens no file and opens no socket, proved with an
audit hook, and the suite's autouse network guard stays in force. Every fixture here is
synthetic and comes from the committed `backend-01` scenario or from invented identifiers;
nothing reads reviewer-only annotation data, a provider or a credential.
"""

from __future__ import annotations

import dataclasses
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from typing import Final, Literal, cast

import pytest

from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.evidence import (
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
)
from roleward.engine.contracts.gap_analysis import (
    GAP_BASIS_CLASSIFICATIONS,
    GAP_BASIS_MAPPING_RELATIONS,
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    validate_gap_analysis,
)
from roleward.engine.contracts.knowledge import ContractValidationError, KnowledgeStatus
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
    CONTEXT_DATA_SENTENCE,
    MAX_INPUT_ITEMS,
    POLICY_VERSION,
    CandidateInputs,
    GapAnalysisResult,
    GapAttempt,
    GapClaimRef,
    GapFinding,
    GapRecommendation,
    PinnedClaim,
    RecommendationKind,
    RequirementFinding,
    analyse_gaps,
    bound_attempt,
    gap_analysis_context,
    gap_proposal_rule,
    require_gap_attempt,
    reviewed_skill_ids,
)
from roleward.engine.runtime.gap_proposal import GapAnalystProposal, ProposedGapFinding
from roleward.engine.runtime.input_text import VerifiedSpan
from roleward.engine.runtime.knowledge_seed import load_committed_seed

#: Frozen synthetic scenario whose texts the explicit requirement and claim spans quote.
SCENARIO_ID: Final[str] = "backend-01"

#: Application-issued identifiers the fixtures pin; every one is a lowercase UUIDv7.
JOB_SOURCE_ID: Final[str] = "source:0190f3a0-5555-7000-8000-000000000001"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-4444-7000-8000-000000000001"
RELIABILITY_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000001"
CSHARP_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000002"
DISTRIBUTED_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000003"
IDEMPOTENCY_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000004"
RUNBOOK_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000005"
CONCURRENCY_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000006"
CSHARP_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000001"
NETWORKING_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000002"
HTTP_LIMITATION_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000003"
CONCURRENCY_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000004"
OTHER_CSHARP_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000005"
ORPHAN_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000009"
EVIDENCE_ID: Final[str] = "evidence:0190f3a0-3000-7000-8000-000000000001"
ATTEMPT_ID: Final[str] = "attempt:0190f3a0-3000-7000-8000-000000000002"

#: Canonical skills the fixtures map and claim, all D-04 slugs the grammar accepts.
CSHARP_SKILL: Final[str] = "skill:csharp"
RELIABILITY_SKILL: Final[str] = "skill:http-api-reliability"
DISTRIBUTED_SKILL: Final[str] = "skill:distributed-systems"
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"
NETWORKING_SKILL: Final[str] = "skill:network-state-synchronisation"
CONCURRENCY_SKILL: Final[str] = "skill:concurrency-fundamentals"
RUNBOOK_SKILL: Final[str] = "skill:operational-runbooks"

#: Surface a candidate used for the transfer target, resolved to the distributed-systems skill.
TRANSFER_TARGET_SURFACE: Final[str] = "Backend concurrency and distributed state"

#: Surface a test uses for a decision that pins a skill its requirement does not map.
UNMAPPED_SURFACE: Final[str] = "A synthetic mapping surface"

#: Versions the fixtures pin; the reliability requirement is at 3 and the C# requirement at 2.
REQUIREMENT_VERSION: Final[int] = 3
OTHER_REQUIREMENT_VERSION: Final[int] = 2
CLAIM_VERSION: Final[int] = 4
SOURCE_VERSION: Final[int] = 2

#: Fixed observation and retrieval times, so no fixture reads a clock.
OBSERVED_AT: Final[datetime] = datetime(2026, 2, 2, 9, 0, tzinfo=UTC)

#: Passages quoted from the frozen scenario texts, each an exact slice of its document.
NETWORKING_QUOTE: Final[str] = "Owned the netcode for a squad-based shooter"
CSHARP_QUOTE: Final[str] = "Wrote the match-session allocator in C#"
HTTP_LIMITATION_QUOTE: Final[str] = (
    "I have not designed or delivered an HTTP API that other teams depend on in production"
)
CONCURRENCY_QUOTE: Final[str] = (
    "I am comfortable with C#, concurrency and profiling, and less comfortable with HTTP semantics."
)
PACKET_LOSS_QUOTE: Final[str] = (
    "Profiled and fixed a desynchronisation fault that only appeared under packet loss."
)
RELIABILITY_QUOTE: Final[str] = "Design reliable HTTP APIs"
CSHARP_ADVERT_QUOTE: Final[str] = "C# experience required"
DISTRIBUTED_ADVERT_QUOTE: Final[str] = "Experience with distributed systems is desirable"
RUNBOOK_ADVERT_QUOTE: Final[str] = "Keep operational runbooks current"
TRANSFER_CONDITION: Final[str] = (
    "A hypothesis only: debugging packet-loss desynchronisation in a tick-based game server may "
    "reduce the effort of learning backend concurrency, and it does not establish HTTP API design "
    "or production operations ability."
)

#: Requirement wordings, taken from the frozen advert or written here in the repository's own words.
RELIABILITY_TEXT: Final[str] = "Design reliable HTTP APIs that other teams can depend on."
CSHARP_TEXT: Final[str] = "C# experience required: our services are written in C# on .NET."
DISTRIBUTED_TEXT: Final[str] = "Experience with distributed systems is desirable, not essential."
IDEMPOTENCY_TEXT: Final[str] = (
    "Retried write requests should be handled idempotently, inferred from the reliability "
    "requirement rather than stated by the employer."
)
CONCURRENCY_TEXT: Final[str] = "Reason about concurrency in service code."
RUNBOOK_TEXT: Final[str] = "Keep operational runbooks current for the endpoints you own."

#: Depth the reliability and inferred idempotency requirements state.
RELIABILITY_DEPTH: Final[str] = "Working depth: design and delivery of a service others depend on."
IDEMPOTENCY_DEPTH: Final[str] = "Working depth: idempotent handling of retried write requests."


class NotAGapProposal(StrictModel):
    """A strict document from another task, which the gap rule must refuse rather than analyse."""

    note: str = "another task's document"


#: Audit-event prefixes that would mean the policy touched something outside its inputs.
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
    priority: RequirementPriority = RequirementPriority.ESSENTIAL,
    basis: RequirementBasis = RequirementBasis.EXPLICIT,
    skill_id: str,
    span: SourceSpan | None = None,
    depth: str | None = None,
) -> Requirement:
    """Build one validated synthetic requirement over the frozen advert.

    Args:
        identifier: `requirement:<uuid7>` identifier.
        text: Requirement wording.
        priority: Priority the posting states, or `uncertain` for an inferred topic.
        basis: Explicit when the advert states it, inferred when the engine proposed it.
        skill_id: The single canonical skill the requirement maps to.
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
        mapped_skill_ids=(skill_id,),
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


def _resolution(
    surface: str,
    canonical_id: str | None = None,
    *,
    outcome: ResolutionOutcome = ResolutionOutcome.REUSE,
) -> EntityResolution:
    """Build one reviewed resolver decision over a synthetic surface.

    Args:
        surface: Mention the caller resolved.
        canonical_id: Entry the decision pins; required for `reuse`.
        outcome: Reviewed outcome to state.

    Returns:
        The decision, keyed by the same normalised surface the resolver itself would produce.
    """
    key = normalise_alias_key(surface)
    if outcome is ResolutionOutcome.REUSE:
        assert canonical_id is not None, "a reuse decision pins one entry"
        return EntityResolution(
            surface_key=key,
            outcome=outcome,
            canonical_id=canonical_id,
            kind="skill",
            status=KnowledgeStatus.ACCEPTED,
            shortlist=(_candidate(canonical_id, surface),),
            rationale=f"Synthetic reviewed reuse of {canonical_id}.",
            catalog_version=1,
            context=None,
        )
    if outcome is ResolutionOutcome.AMBIGUOUS:
        return EntityResolution(
            surface_key=key,
            outcome=outcome,
            canonical_id=None,
            kind=None,
            status=None,
            shortlist=(
                _candidate(DISTRIBUTED_SKILL, "Distributed systems"),
                _candidate("skill:distributed-state-design", "Distributed state design"),
            ),
            rationale="Synthetic shared surface claimed by two reviewed entries.",
            catalog_version=1,
            context=None,
        )
    return EntityResolution(
        surface_key=key,
        outcome=outcome,
        canonical_id=None,
        kind=None,
        status=None,
        shortlist=(),
        rationale=f"No reviewed entry claims {key!r}.",
        catalog_version=1,
        context=None,
    )


def _requirements() -> tuple[RequirementFinding, ...]:
    """Build the four requirement findings of the frozen `backend-01` shape, out of order.

    Returns:
        Each requirement with its reviewed mapping decision: the reliability requirement at version
        3, the C# requirement at version 2, and the distributed-systems and inferred idempotency
        requirements at version 3.
    """
    return (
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
                RELIABILITY_REQUIREMENT_ID,
                text=RELIABILITY_TEXT,
                skill_id=RELIABILITY_SKILL,
                span=_job_span(RELIABILITY_QUOTE),
                depth=RELIABILITY_DEPTH,
            ),
            version=REQUIREMENT_VERSION,
            resolution=_resolution(RELIABILITY_TEXT, RELIABILITY_SKILL),
        ),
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
                CSHARP_REQUIREMENT_ID,
                text=CSHARP_TEXT,
                skill_id=CSHARP_SKILL,
                span=_job_span(CSHARP_ADVERT_QUOTE),
            ),
            version=OTHER_REQUIREMENT_VERSION,
            resolution=_resolution(CSHARP_TEXT, CSHARP_SKILL),
        ),
    )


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
        The pinned claim the policy consumes.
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
    """Build the candidate claims of the frozen `backend-01` shape, in document order.

    Returns:
        The documented C# and game-networking claims, the self-reported HTTP API limitation and the
        self-reported concurrency assertion.
    """
    candidate = _scenario_text("candidate_text")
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
            span=_verified(candidate, CSHARP_QUOTE, CV_SOURCE_ID),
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
            span=_verified(candidate, NETWORKING_QUOTE, CV_SOURCE_ID),
        ),
        _pinned(
            _claim(
                HTTP_LIMITATION_CLAIM_ID,
                RELIABILITY_SKILL,
                ClaimBasis.SELF_REPORTED,
                scope="HTTP API design and delivery in production",
                asserted_level="Not yet designed or delivered for other teams",
            ),
            surface="HTTP API design and delivery",
            uncertainty=Uncertainty.UNKNOWN,
            span=_verified(candidate, HTTP_LIMITATION_QUOTE, CV_SOURCE_ID),
        ),
        _pinned(
            _claim(
                CONCURRENCY_CLAIM_ID,
                CONCURRENCY_SKILL,
                ClaimBasis.SELF_REPORTED,
                scope="Concurrency while working in C#",
                asserted_level="comfortable",
            ),
            surface="Concurrency in C#",
            uncertainty=Uncertainty.STATED,
            span=_verified(candidate, CONCURRENCY_QUOTE, CV_SOURCE_ID),
        ),
    )


def _resolutions() -> tuple[EntityResolution, ...]:
    """Build every reviewed decision the fixture findings and claims reference.

    Returns:
        One decision per requirement surface, claim surface and transfer surface. The
        game-networking surface is resolved once, because a catalog answers a surface with one
        decision.
    """
    return (
        *(_finding.resolution for _finding in _requirements()),
        _resolution("C#", CSHARP_SKILL),
        _resolution("Unity multiplayer state synchronisation", NETWORKING_SKILL),
        _resolution("HTTP API design and delivery", RELIABILITY_SKILL),
        _resolution("Concurrency in C#", CONCURRENCY_SKILL),
        _resolution(TRANSFER_TARGET_SURFACE, DISTRIBUTED_SKILL),
    )


def _transfer() -> TransferHypothesis:
    """Build the candidate's game-networking transfer hypothesis.

    Returns:
        A hypothesis from the documented networking ability to the transfer target, with the packet
        loss passage as its starting quote.
    """
    return TransferHypothesis(
        logical_key="candidate:h1",
        reference="h1",
        status="hypothesis",
        from_skill="Unity multiplayer state synchronisation",
        to_skill=TRANSFER_TARGET_SURFACE,
        condition=TRANSFER_CONDITION,
        span=_verified(_scenario_text("candidate_text"), PACKET_LOSS_QUOTE, CV_SOURCE_ID),
    )


def _sources() -> tuple[SourceSnapshot, ...]:
    """Build the two snapshots the fixtures quote.

    Returns:
        The frozen candidate CV and advert, both at the pinned version.
    """
    return (
        _source(CV_SOURCE_ID, kind="cv", title="Synthetic candidate CV"),
        _source(JOB_SOURCE_ID, kind="job_text", title="Synthetic job advert"),
    )


def _inputs(
    *,
    claims: Sequence[PinnedClaim] | None = None,
    transfers: Sequence[TransferHypothesis] | None = None,
    resolutions: Sequence[EntityResolution] | None = None,
    sources: Sequence[SourceSnapshot] | None = None,
) -> CandidateInputs:
    """Build the candidate-side input bundle, with an override per collection.

    Args:
        claims: Claim overrides; `None` keeps the frozen set.
        transfers: Transfer overrides; `None` keeps the hypothesis.
        resolutions: Decision overrides; `None` keeps the frozen set.
        sources: Snapshot overrides; `None` keeps the two frozen snapshots.

    Returns:
        The validated candidate inputs for one analysis.
    """
    return CandidateInputs(
        sources=tuple(_sources() if sources is None else sources),
        claims=tuple(_claims() if claims is None else claims),
        transfers=tuple((_transfer(),) if transfers is None else transfers),
        resolutions=tuple(_resolutions() if resolutions is None else resolutions),
    )


def _gap_for_skill(result: GapAnalysisResult, skill_id: str) -> GapFinding:
    """Return the one finding a fixture result holds for a canonical skill.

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


def _extra_requirement(
    identifier: str,
    *,
    text: str,
    skill_id: str,
    quote: str,
    depth: str | None = None,
) -> RequirementFinding:
    """Build one additional explicit requirement with its reviewed mapping decision.

    Args:
        identifier: `requirement:<uuid7>` identifier.
        text: Requirement wording.
        skill_id: Canonical skill it maps to.
        quote: Exact advert passage the requirement cites.
        depth: Expected depth, when one is stated.

    Returns:
        The finding, which is not part of the frozen four.
    """
    return RequirementFinding(
        requirement=_requirement(
            identifier,
            text=text,
            skill_id=skill_id,
            span=_job_span(quote),
            depth=depth,
        ),
        version=REQUIREMENT_VERSION,
        resolution=_resolution(text, skill_id),
    )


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


def _proposal_finding(
    requirement: str,
    *,
    basis: GapBasis,
    classification: GapClassification,
    claim_refs: tuple[str, ...] = (),
    evidence_refs: tuple[str, ...] = (),
    transfer_scope: str | None = None,
    depth: str | None = None,
    rationale: str = "Synthetic reasoning over the pinned records.",
    uncertainty: str = "Synthetic residual uncertainty.",
) -> ProposedGapFinding:
    """Build one proposed finding over the fixture's call-local references.

    Args:
        requirement: Call-local requirement reference, for example `r2`.
        basis: Basis the finding claims.
        classification: Classification the basis supports.
        claim_refs: Call-local claim references the finding cites.
        evidence_refs: Call-local accepted-evidence references the finding cites.
        transfer_scope: Scope of an inferred transfer.
        depth: Expected depth the proposal repeats from the pinned requirement.
        rationale: Why the finding holds.
        uncertainty: What remains uncertain.

    Returns:
        The validated proposal finding, whose schema refuses any field it does not declare.
    """
    return ProposedGapFinding(
        requirement=requirement,
        basis=basis,
        classification=classification,
        depth=depth,
        uncertainty=uncertainty,
        rationale=rationale,
        claim_refs=claim_refs,
        evidence_refs=evidence_refs,
        transfer_scope=transfer_scope,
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

    The four references are the fixture's own numbering, which is by requirement identifier and
    analysed skill: `r1` maps `skill:http-api-reliability`, `r2` maps `skill:csharp`, `r3` maps
    `skill:distributed-systems` and `r4` maps `skill:api-idempotency`. Claims are numbered by
    identifier, so `c1` is the documented C# claim, `c2` the documented netcode claim and `c3` the
    self-reported HTTP API limitation.

    Returns:
        One finding per pinned requirement: a self-report the learner states as a limitation, a
        documented claim, a scoped transfer and an unknown.
    """
    return _proposal(
        _proposal_finding(
            "r1",
            basis=GapBasis.SELF_REPORTED,
            classification=GapClassification.CONFIRMED_LEARNING_GAP,
            claim_refs=("c3",),
            depth=RELIABILITY_DEPTH,
            rationale=(
                "The learner's own claim c3 states they have not designed an HTTP API other teams "
                "depend on, so the gap rests on that statement."
            ),
        ),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c1",),
            rationale=(
                "Claim c1 quotes the CV line about writing the match-session allocator in C#, "
                "which documents the requirement's own skill."
            ),
        ),
        _proposal_finding(
            "r3",
            basis=GapBasis.INFERRED_TRANSFER,
            classification=GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
            claim_refs=("c2",),
            transfer_scope=TRANSFER_CONDITION,
            depth=None,
            rationale=(
                "Claim c2 documents netcode ownership, which the pinned hypothesis transfers to "
                "distributed systems as a hypothesis only."
            ),
        ),
        _proposal_finding(
            "r4",
            basis=GapBasis.UNKNOWN,
            classification=GapClassification.UNKNOWN,
            depth=IDEMPOTENCY_DEPTH,
            rationale=(
                "No pinned claim is about api-idempotency, so the omission is unknown rather than "
                "a positive match or a confirmed gap."
            ),
        ),
    )


def _attempt(
    findings: Sequence[RequirementFinding] | None = None,
    candidate: CandidateInputs | None = None,
    *,
    evidence: Sequence[Evidence] = (),
) -> GapAttempt:
    """Build the pinned attempt over the frozen fixture shape.

    Args:
        findings: Requirement findings; `None` uses the four frozen ones.
        candidate: Candidate inputs; `None` uses the frozen bundle.
        evidence: Accepted evidence records to supply.

    Returns:
        The attempt with the reviewed catalog version and its reviewed identifiers.
    """
    return GapAttempt(
        findings=tuple(_requirements() if findings is None else findings),
        candidate=_inputs() if candidate is None else candidate,
        catalog_version=load_committed_seed().version,
        reviewed_skills=reviewed_skill_ids(load_committed_seed().version),
        accepted_evidence=tuple(evidence),
    )


def _analyse(
    findings: Sequence[RequirementFinding] | None = None,
    candidate: CandidateInputs | None = None,
    *,
    evidence: Sequence[Evidence] = (),
    proposal: GapAnalystProposal | None = None,
) -> GapAnalysisResult:
    """Compose the frozen fixture's proposal over the pinned attempt.

    Args:
        findings: Requirement findings; `None` uses the four frozen ones.
        candidate: Candidate inputs; `None` uses the frozen bundle.
        evidence: Accepted evidence records to supply.
        proposal: Proposal to compose; `None` uses the truthful one.

    Returns:
        The composed analysis result.
    """
    return analyse_gaps(
        _attempt(findings, candidate, evidence=evidence),
        _truthful_proposal() if proposal is None else proposal,
    )


def _refusal(
    findings: Sequence[RequirementFinding] | None = None,
    candidate: CandidateInputs | None = None,
    *,
    evidence: Sequence[Evidence] = (),
    proposal: GapAnalystProposal | None = None,
) -> str:
    """Run one composition expected to be refused and return its safe message.

    Args:
        findings: Requirement findings; `None` uses the four frozen ones.
        candidate: Candidate inputs; `None` uses the frozen bundle.
        evidence: Accepted evidence records to supply.
        proposal: Proposal to compose; `None` uses the truthful one.

    Returns:
        The refusal message, for a fragment assertion.

    Raises:
        AssertionError: If the composition is not refused, or is refused with another code.
    """
    with pytest.raises(ContractValidationError) as refused:
        _analyse(findings, candidate, evidence=evidence, proposal=proposal)
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    return str(refused.value)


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


# --- Coverage and the composed record ---------------------------------------------------------


def test_one_finding_per_requirement_and_skill_in_a_stable_order() -> None:
    """The composer returns one finding per pinned requirement, in a stable order."""
    result = _analyse()
    assert result.policy_version == POLICY_VERSION
    assert len(result.gaps) == 4
    pairs = [(gap.requirement.id, gap.skill_id) for gap in result.gaps]
    assert pairs == sorted(pairs), "the result orders findings by requirement and skill"
    assert {gap.skill_id for gap in result.gaps} == {
        RELIABILITY_SKILL,
        CSHARP_SKILL,
        DISTRIBUTED_SKILL,
        IDEMPOTENCY_SKILL,
    }
    assert _analyse(tuple(reversed(_requirements()))).gaps == result.gaps


def test_the_four_bases_are_visibly_distinct() -> None:
    """All four bases appear once, each with the classification its basis can honestly support."""
    result = _analyse()
    csharp = _gap_for_skill(result, CSHARP_SKILL)
    reliability = _gap_for_skill(result, RELIABILITY_SKILL)
    distributed = _gap_for_skill(result, DISTRIBUTED_SKILL)
    idempotency = _gap_for_skill(result, IDEMPOTENCY_SKILL)

    assert {
        csharp.basis: csharp.classification,
        reliability.basis: reliability.classification,
        distributed.basis: distributed.classification,
        idempotency.basis: idempotency.classification,
    } == {
        GapBasis.DOCUMENTED: GapClassification.SUPPORTED,
        GapBasis.SELF_REPORTED: GapClassification.CONFIRMED_LEARNING_GAP,
        GapBasis.INFERRED_TRANSFER: GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
        GapBasis.UNKNOWN: GapClassification.UNKNOWN,
    }
    assert {gap.basis for gap in result.gaps} == set(GapBasis)
    for gap in result.gaps:
        assert gap.classification in GAP_BASIS_CLASSIFICATIONS[gap.basis]
        assert gap.mapping.relation_type is GAP_BASIS_MAPPING_RELATIONS[gap.basis]
        assert gap.rationale.strip() and gap.uncertainty.strip()
        assert gap.recommendation.kind in set(RecommendationKind)
    assert result.findings_with_basis(GapBasis.UNKNOWN) == (idempotency,)


def test_the_application_fills_every_identifier_version_and_span() -> None:
    """Every pinned value in a finding comes from the records, never from the response."""
    gap = _gap_for_skill(_analyse(), CSHARP_SKILL)
    assert gap.basis is GapBasis.DOCUMENTED
    assert gap.requirement.id == CSHARP_REQUIREMENT_ID
    assert gap.requirement.version == OTHER_REQUIREMENT_VERSION
    assert gap.skill_id == CSHARP_SKILL
    assert gap.priority is RequirementPriority.ESSENTIAL
    assert [ref.id for ref in gap.claim_refs] == [CSHARP_CLAIM_ID]
    assert gap.claim_refs[0].version == CLAIM_VERSION
    assert gap.claim_refs[0].skill_id == CSHARP_SKILL
    assert [(ref.id, ref.version) for ref in gap.source_refs] == [(CV_SOURCE_ID, SOURCE_VERSION)]
    assert gap.mapping.relation_type is RelationType.MAPS_TO_SKILL
    assert gap.mapping.from_id == CSHARP_REQUIREMENT_ID
    assert gap.mapping.to_id == CSHARP_SKILL
    assert [span.excerpt for span in gap.spans] == [CSHARP_QUOTE]
    assert gap.evidence_refs == ()
    assert gap.transfer_scope is None
    assert gap.recommendation.kind is RecommendationKind.DIAGNOSTIC


def test_a_partially_supported_proposal_keeps_the_analyst_classification() -> None:
    """A documented finding the analyst reports as partial composes as partial, never supported."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.PARTIALLY_SUPPORTED,
            claim_refs=("c1",),
        ),
    )
    gap = _gap_for_skill(_analyse(proposal=proposal), CSHARP_SKILL)
    assert gap.classification is GapClassification.PARTIALLY_SUPPORTED
    assert gap.recommendation.kind is RecommendationKind.OBJECTIVE


def test_a_self_report_never_becomes_documented() -> None:
    """A self-report composes on its own basis and names no source and no evidence."""
    gap = _gap_for_skill(_analyse(), RELIABILITY_SKILL)
    assert gap.basis is GapBasis.SELF_REPORTED
    assert gap.classification is GapClassification.CONFIRMED_LEARNING_GAP
    assert [ref.id for ref in gap.claim_refs] == [HTTP_LIMITATION_CLAIM_ID]
    assert gap.source_refs == ()
    assert gap.evidence_refs == ()
    assert gap.transfer_scope is None
    assert gap.recommendation.kind is RecommendationKind.OBJECTIVE


def test_a_self_reported_assertion_stays_supported_on_its_own_basis() -> None:
    """A learner's assertion stays a self-report even when it reads like a positive match."""
    requirement = _extra_requirement(
        CONCURRENCY_REQUIREMENT_ID,
        text=CONCURRENCY_TEXT,
        skill_id=CONCURRENCY_SKILL,
        quote=RELIABILITY_QUOTE,
    )
    candidate = _inputs(resolutions=(*_resolutions(), requirement.resolution), transfers=())
    proposal = _proposal(
        _proposal_finding(
            "r1",
            basis=GapBasis.SELF_REPORTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c4",),
        )
    )
    gap = _gap_for_skill(_analyse((requirement,), candidate, proposal=proposal), CONCURRENCY_SKILL)
    assert gap.basis is GapBasis.SELF_REPORTED
    assert gap.classification is GapClassification.SUPPORTED
    assert gap.recommendation.kind is RecommendationKind.DIAGNOSTIC
    assert [span.excerpt for span in gap.spans] == [CONCURRENCY_QUOTE]
    assert gap.source_refs == ()


def test_game_networking_yields_a_scoped_transfer_hypothesis() -> None:
    """The frozen CV's netcode supports a scoped, hypothesised transfer, never coverage."""
    gap = _gap_for_skill(_analyse(), DISTRIBUTED_SKILL)
    assert gap.basis is GapBasis.INFERRED_TRANSFER
    assert gap.classification is GapClassification.TRANSFERABLE_NEEDS_VALIDATION
    assert gap.transfer_scope == TRANSFER_CONDITION
    assert gap.mapping.relation_type is RelationType.TRANSFERABLE_TO
    assert gap.mapping.from_id == NETWORKING_SKILL
    assert gap.mapping.to_id == DISTRIBUTED_SKILL
    assert [ref.id for ref in gap.claim_refs] == [NETWORKING_CLAIM_ID]
    assert gap.claim_refs[0].skill_id == NETWORKING_SKILL != gap.skill_id
    assert [(ref.id, ref.version) for ref in gap.source_refs] == [(CV_SOURCE_ID, SOURCE_VERSION)]
    assert gap.evidence_refs == ()
    assert gap.recommendation.kind is RecommendationKind.DIAGNOSTIC
    assert {span.excerpt for span in gap.spans} == {PACKET_LOSS_QUOTE, NETWORKING_QUOTE}


def test_a_transfer_cites_the_related_ability_and_never_the_analysed_skill() -> None:
    """A transfer's claim pins name the ability it starts from, so no direct claim is implied."""
    gap = _gap_for_skill(_analyse(), DISTRIBUTED_SKILL)
    assert gap.claim_refs
    assert {ref.skill_id for ref in gap.claim_refs} == {gap.mapping.from_id}
    assert gap.skill_id not in {ref.skill_id for ref in gap.claim_refs}
    assert gap.classification is not GapClassification.SUPPORTED


def test_api_idempotency_remains_an_inferred_objective() -> None:
    """No claim mentions idempotency, so the inferred requirement stays unknown."""
    gap = _gap_for_skill(_analyse(), IDEMPOTENCY_SKILL)
    requirement = next(
        finding
        for finding in _requirements()
        if finding.requirement.id == IDEMPOTENCY_REQUIREMENT_ID
    )
    assert requirement.requirement.basis is RequirementBasis.INFERRED
    assert requirement.requirement.priority is RequirementPriority.UNCERTAIN
    assert gap.basis is GapBasis.UNKNOWN
    assert gap.classification is GapClassification.UNKNOWN
    assert gap.claim_refs == () and gap.source_refs == () and gap.spans == ()
    assert gap.transfer_scope is None
    assert gap.recommendation.kind is RecommendationKind.OBJECTIVE
    assert "inferred objective" in gap.recommendation.text


def test_an_explicit_requirement_nothing_mentions_is_unknown_and_not_a_gap() -> None:
    """A skill no claim, transfer or evidence names is unknown, never a confirmed learning gap."""
    requirement = _extra_requirement(
        RUNBOOK_REQUIREMENT_ID,
        text=RUNBOOK_TEXT,
        skill_id=RUNBOOK_SKILL,
        quote=RUNBOOK_ADVERT_QUOTE,
    )
    candidate = _inputs(resolutions=(*_resolutions(), requirement.resolution), transfers=())
    proposal = _proposal(
        _proposal_finding("r1", basis=GapBasis.UNKNOWN, classification=GapClassification.UNKNOWN)
    )
    gap = _gap_for_skill(_analyse((requirement,), candidate, proposal=proposal), RUNBOOK_SKILL)
    assert gap.basis is GapBasis.UNKNOWN
    assert gap.classification.value == GapClassification.UNKNOWN.value
    assert gap.recommendation.kind is RecommendationKind.DIAGNOSTIC
    assert gap.claim_refs == () and gap.source_refs == () and gap.evidence_refs == ()
    assert gap.spans == ()


# --- Coverage, references and truthfulness are refused when they do not hold -------------------


def test_a_proposal_that_omits_a_requirement_is_refused() -> None:
    """Every pinned requirement is classified exactly once, so an omission is refused."""
    truthful = _truthful_proposal()
    message = _refusal(proposal=_proposal(*truthful.findings[:3]))
    assert "unclassified" in message and "r4" in message


def test_a_proposal_that_duplicates_a_requirement_is_refused() -> None:
    """Two findings for one requirement would weight it twice, so the schema refuses them."""
    truthful = _truthful_proposal()
    with pytest.raises(ValueError, match="exactly once"):
        _proposal(truthful.findings[0], truthful.findings[0])


def test_a_proposal_naming_an_unpinned_requirement_is_refused() -> None:
    """A finding for a requirement the attempt never pinned is refused, never composed."""
    extra = _proposal_finding(
        "r5", basis=GapBasis.UNKNOWN, classification=GapClassification.UNKNOWN
    )
    message = _refusal(proposal=_proposal(*_truthful_proposal().findings, extra))
    assert "did not pin" in message


def test_a_requirement_pinned_twice_is_refused_even_when_the_proposal_covers_it() -> None:
    """A repeated requirement and skill pair is refused before any proposal is read."""
    reliability = _requirements()[1]
    assert "analysed twice" in _refusal((*_requirements(), reliability))


def test_a_documented_finding_with_no_source_backed_claim_is_refused() -> None:
    """`documented` needs a source-backed claim about the requirement's own skill."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c3",),
        ),
    )
    assert "self_reported" in _refusal(proposal=proposal)


def test_a_documented_finding_citing_no_claim_is_refused() -> None:
    """A documented basis with no claim would assert something no record states."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2", basis=GapBasis.DOCUMENTED, classification=GapClassification.SUPPORTED
        ),
    )
    assert "at least one pinned claim" in _refusal(proposal=proposal)


def test_a_documented_finding_mixing_a_self_report_into_its_lineage_is_refused() -> None:
    """A documented finding cites only source-backed claims; a mixed citation is refused."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c1", "c3"),
        ),
    )
    assert "self_reported" in _refusal(proposal=proposal)


def test_a_transfer_without_scope_is_refused() -> None:
    """An inferred transfer states the conditions it holds at, or it reads as proof."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r3",
            basis=GapBasis.INFERRED_TRANSFER,
            classification=GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
            claim_refs=("c2",),
        ),
    )
    assert "scope at which it holds" in _refusal(proposal=proposal)


def test_a_transfer_needs_a_pinned_hypothesis() -> None:
    """A transfer the candidate analysis never proposed has no edge to cite, so it is refused."""
    candidate = _inputs(transfers=())
    message = _refusal(candidate=candidate)
    assert "pinned transfer hypothesis" in message


def test_a_transfer_citing_the_analysed_skill_is_refused() -> None:
    """A transfer rests on the related ability, never on a claim about the target skill."""
    direct = _pinned(
        _claim(
            OTHER_CSHARP_CLAIM_ID,
            DISTRIBUTED_SKILL,
            ClaimBasis.SOURCE_BACKED,
            scope="Synthetic target ability",
            asserted_level="Working knowledge",
            source_ids=(CV_SOURCE_ID,),
        ),
        surface="Distributed systems",
        uncertainty=Uncertainty.STATED,
        span=_verified(_scenario_text("candidate_text"), PACKET_LOSS_QUOTE, CV_SOURCE_ID),
    )
    candidate = _inputs(
        claims=(*_claims(), direct),
        resolutions=(*_resolutions(), _resolution("Distributed systems", DISTRIBUTED_SKILL)),
    )
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r3",
            basis=GapBasis.INFERRED_TRANSFER,
            classification=GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
            claim_refs=("c5",),
            transfer_scope=TRANSFER_CONDITION,
        ),
    )
    assert "never a transfer" in _refusal(candidate=candidate, proposal=proposal)


def test_a_finding_naming_an_unpinned_claim_reference_is_refused() -> None:
    """A claim reference the attempt never pinned names an unseen record."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c9",),
        ),
    )
    assert "did not pin" in _refusal(proposal=proposal)


def test_a_finding_naming_an_unpinned_evidence_reference_is_refused() -> None:
    """An evidence reference the attempt never pinned is refused, not dropped."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c1",),
            evidence_refs=("e1",),
        ),
    )
    assert "did not pin" in _refusal(proposal=proposal)


def test_a_finding_supplying_an_identifier_version_or_offset_is_refused() -> None:
    """The proposal schema has no field for an identifier, a version, an offset or an excerpt."""
    for extra in (
        {"skill_id": CSHARP_SKILL},
        {"requirement_id": CSHARP_REQUIREMENT_ID},
        {"version": 2},
        {"spans": [{"snapshot_id": CV_SOURCE_ID, "start": 0, "end": 1, "excerpt": "x"}]},
        {"owner_id": "owner-a"},
        {"mastery": "expert"},
        {"classification_score": 0.9},
    ):
        with pytest.raises(ValueError):
            ProposedGapFinding.model_validate(
                {
                    **_proposal_finding(
                        "r2",
                        basis=GapBasis.DOCUMENTED,
                        classification=GapClassification.SUPPORTED,
                        claim_refs=("c1",),
                    ).model_dump(),
                    **extra,
                }
            )


def test_a_finding_naming_an_identifier_as_a_reference_is_refused() -> None:
    """A reference is call-local: a `claim:` or `r-1` value is refused rather than resolved."""
    with pytest.raises(ValueError):
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=(CSHARP_CLAIM_ID,),
        )
    with pytest.raises(ValueError):
        _proposal_finding(
            "requirement-1", basis=GapBasis.UNKNOWN, classification=GapClassification.UNKNOWN
        )


def test_a_depth_the_record_does_not_state_is_refused() -> None:
    """The C# requirement states no depth, so the proposal may not give it one."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c1",),
            depth="Expert depth",
        ),
    )
    assert "expected depth" in _refusal(proposal=proposal)


def test_a_depth_the_record_states_is_stored_from_the_record() -> None:
    """A stated depth is stored as the record states it, and the composition still succeeds."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r1",
            basis=GapBasis.SELF_REPORTED,
            classification=GapClassification.CONFIRMED_LEARNING_GAP,
            claim_refs=("c3",),
            depth=RELIABILITY_DEPTH,
        ),
    )
    gap = _gap_for_skill(_analyse(proposal=proposal), RELIABILITY_SKILL)
    assert gap.depth == RELIABILITY_DEPTH


def test_an_unknown_finding_citing_support_is_refused() -> None:
    """An unknown finding cites nothing: a claim, an evidence record or a scope is refused."""
    for support in (
        _proposal_finding(
            "r4",
            basis=GapBasis.UNKNOWN,
            classification=GapClassification.UNKNOWN,
            claim_refs=("c1",),
            depth=IDEMPOTENCY_DEPTH,
        ),
        _proposal_finding(
            "r4",
            basis=GapBasis.UNKNOWN,
            classification=GapClassification.UNKNOWN,
            evidence_refs=("e1",),
            depth=IDEMPOTENCY_DEPTH,
        ),
        _proposal_finding(
            "r4",
            basis=GapBasis.UNKNOWN,
            classification=GapClassification.UNKNOWN,
            transfer_scope="Synthetic scope",
            depth=IDEMPOTENCY_DEPTH,
        ),
    ):
        message = _refusal(proposal=_with_finding(_truthful_proposal(), support))
        assert "cites no claim" in message


def test_a_classification_the_basis_cannot_support_is_refused() -> None:
    """A pair outside the contract's matrix is refused, never narrowed to a supported one."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.CONFIRMED_LEARNING_GAP,
            claim_refs=("c1",),
        ),
    )
    assert "cannot rest on the documented basis" in _refusal(proposal=proposal)
    transfer = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r3",
            basis=GapBasis.INFERRED_TRANSFER,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c2",),
            transfer_scope=TRANSFER_CONDITION,
        ),
    )
    assert "inferred_transfer" in _refusal(proposal=transfer)


def test_a_transfer_endpoint_the_pinned_catalog_did_not_review_is_refused() -> None:
    """The edge endpoints must be reviewed entries of the pinned catalog version."""
    attempt = GapAttempt(
        findings=_requirements(),
        candidate=_inputs(),
        catalog_version=load_committed_seed().version,
        reviewed_skills=(NETWORKING_SKILL,),
    )
    with pytest.raises(ContractValidationError) as refused:
        analyse_gaps(attempt, _truthful_proposal())
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert "not a reviewed entry" in str(refused.value)


def test_a_reviewed_catalog_at_another_version_is_refused() -> None:
    """The committed reviewed vocabulary must be the version the attempt pinned."""
    attempt = GapAttempt(
        findings=_requirements(),
        candidate=_inputs(),
        catalog_version=load_committed_seed().version + 1,
        reviewed_skills=(),
    )
    with pytest.raises(ContractValidationError) as refused:
        gap_analysis_context(attempt)
    assert "another version" in str(refused.value)


# --- Accepted evidence ------------------------------------------------------------------------


def _evidence(
    skill_id: str,
    *,
    direction: EvidenceClaimDirection = EvidenceClaimDirection.SUPPORTS,
    method: EvidenceMethod = EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
) -> Evidence:
    """Build one synthetic evidence record the caller has already accepted.

    Args:
        skill_id: Canonical skill the record is about.
        direction: Whether the record argues for or against the claim.
        method: How the evidence was obtained.

    Returns:
        A validated evidence record with synthetic provenance and no real content.
    """
    return Evidence(
        id=EVIDENCE_ID,
        skill_id=skill_id,
        scope="Synthetic scope at the required depth",
        method=method,
        claim_direction=direction,
        assistance_level=AssistanceLevel.UNASSISTED,
        attempt_id=ATTEMPT_ID,
        rubric_version="rubric/synthetic-depth-check/v1",
        observed_at=OBSERVED_AT,
    )


def test_accepted_evidence_is_only_additional_documentation() -> None:
    """A cited accepted record adds documentary references beside a documented basis."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c1",),
            evidence_refs=("e1",),
        ),
    )
    gap = _gap_for_skill(
        _analyse(evidence=(_evidence(CSHARP_SKILL),), proposal=proposal), CSHARP_SKILL
    )
    assert gap.evidence_refs == (EVIDENCE_ID,)
    assert gap.basis is GapBasis.DOCUMENTED
    assert gap.classification is GapClassification.SUPPORTED


def test_accepted_evidence_alone_does_not_create_a_documented_gap() -> None:
    """Evidence for a skill no claim mentions leaves the finding unknown, never documented."""
    evidence = _evidence(IDEMPOTENCY_SKILL, method=EvidenceMethod.WRITTEN_EXPLANATION)
    gap = _gap_for_skill(_analyse(evidence=(evidence,)), IDEMPOTENCY_SKILL)
    assert gap.basis is GapBasis.UNKNOWN
    assert gap.classification is GapClassification.UNKNOWN
    assert gap.evidence_refs == ()


def test_contradicting_evidence_cited_as_documentation_is_refused() -> None:
    """A contradicting record documents nothing, so citing it is refused rather than dropped."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            claim_refs=("c1",),
            evidence_refs=("e1",),
        ),
    )
    evidence = _evidence(CSHARP_SKILL, direction=EvidenceClaimDirection.CONTRADICTS)
    assert "does not document" in _refusal(evidence=(evidence,), proposal=proposal)


def test_an_assessed_evidence_record_never_promotes_a_transfer() -> None:
    """Evidence about the target skill leaves a transfer a hypothesis and cites nothing."""
    gap = _gap_for_skill(_analyse(evidence=(_evidence(DISTRIBUTED_SKILL),)), DISTRIBUTED_SKILL)
    assert gap.basis is GapBasis.INFERRED_TRANSFER
    assert gap.classification is GapClassification.TRANSFERABLE_NEEDS_VALIDATION
    assert gap.evidence_refs == ()
    assert gap.transfer_scope is not None


def test_a_transfer_citing_accepted_evidence_is_refused() -> None:
    """A transfer is a hypothesis; citing evidence would read as proof of the target ability."""
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r3",
            basis=GapBasis.INFERRED_TRANSFER,
            classification=GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
            claim_refs=("c2",),
            evidence_refs=("e1",),
            transfer_scope=TRANSFER_CONDITION,
        ),
    )
    message = _refusal(evidence=(_evidence(DISTRIBUTED_SKILL),), proposal=proposal)
    assert "cites no accepted evidence" in message


def test_an_evidence_record_is_never_required_for_a_documented_finding() -> None:
    """No attempt, rubric or evidence record is needed: a claim and its source are enough."""
    documented = _gap_for_skill(_analyse(), CSHARP_SKILL)
    assert documented.basis is GapBasis.DOCUMENTED
    assert documented.evidence_refs == ()
    assert documented.claim_refs and documented.source_refs and documented.spans


def test_a_repeated_evidence_record_is_refused() -> None:
    """One accepted evidence record supplied twice would be weighted twice."""
    evidence = _evidence(CSHARP_SKILL)
    with pytest.raises(ContractValidationError) as refused:
        _analyse(evidence=(evidence, evidence))
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert "share one identifier" in str(refused.value)


# --- The bound rule, the context block and purity ---------------------------------------------


def test_the_gap_rule_refuses_a_false_proposal_only_while_an_attempt_is_bound() -> None:
    """The gateway's rule validates against the bound attempt, and fails closed when unbound."""
    attempt = _attempt()
    false = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
        ),
    )
    with pytest.raises(ContractValidationError):
        gap_proposal_rule(_truthful_proposal())
    with bound_attempt(attempt):
        with pytest.raises(ContractValidationError):
            gap_proposal_rule(false)
        gap_proposal_rule(_truthful_proposal())
    with pytest.raises(ContractValidationError):
        gap_proposal_rule(_truthful_proposal())


def test_the_gap_rule_refuses_a_document_from_another_task() -> None:
    """The rule is registered for the gap task, so it refuses another task's document."""
    with bound_attempt(_attempt()):
        with pytest.raises(ContractValidationError):
            gap_proposal_rule(NotAGapProposal())


def test_the_context_block_numbers_the_pinned_records_and_marks_them_as_data() -> None:
    """The block numbers requirements, claims and evidence, and says its content is data."""
    context = gap_analysis_context(_attempt(evidence=(_evidence(CSHARP_SKILL),)))
    lines = context.splitlines()
    assert lines[0] == f"catalog_version: {load_committed_seed().version}"
    assert any(line.startswith("- r1 | requirement=") for line in lines)
    assert any(line.startswith("- r4 | requirement=") for line in lines)
    assert any(line.startswith("- c1 | claim=") for line in lines)
    assert any(line.startswith(f"- e1 | evidence={EVIDENCE_ID}") for line in lines)
    assert any(line.startswith(f"- {CSHARP_SKILL} |") for line in lines)
    assert lines[-1] == CONTEXT_DATA_SENTENCE
    assert "skill:http-api-reliability" in context


def test_the_rule_names_the_pinned_attempt_and_never_the_model_text() -> None:
    """A refusal names a reference, an invariant or a record identifier, never response prose."""
    prose = "A rationale that must never reach an error or a log record."
    proposal = _with_finding(
        _truthful_proposal(),
        _proposal_finding(
            "r2",
            basis=GapBasis.DOCUMENTED,
            classification=GapClassification.SUPPORTED,
            rationale=prose,
            uncertainty=prose,
        ),
    )
    message = _refusal(proposal=proposal)
    assert prose not in message


def test_the_same_attempt_and_proposal_compose_equal_results() -> None:
    """The composition is a pure function of the pinned attempt and the proposal."""
    first = _analyse()
    assert _analyse() == first
    shuffled = _inputs(
        claims=tuple(reversed(_claims())),
        resolutions=tuple(reversed(_resolutions())),
        sources=tuple(reversed(_sources())),
    )
    assert _analyse(tuple(reversed(_requirements())), shuffled) == first


def test_the_composition_reads_no_clock_opens_nothing_and_uses_no_socket() -> None:
    """Composing an analysis produces no file, socket or process effect at all."""
    attempt = _attempt()
    proposal = _truthful_proposal()
    with _effect_recorder() as events:
        analyse_gaps(attempt, proposal)
        require_gap_attempt(attempt)
    assert events == [], f"the composition produced effects: {events}"
    # The context renderer is the one step that reads an asset: the reviewed seed document the
    # pinned catalog version names, so the identifiers it lists are the reviewed ones.
    with _effect_recorder() as rendering:
        gap_analysis_context(attempt)
    assert set(rendering) == {"open"}, f"the renderer produced other effects: {rendering}"


def test_the_composition_holds_no_mutable_state_between_calls() -> None:
    """Successive compositions of the same attempt stay independent of each other."""
    first = _analyse()
    _analyse(evidence=(_evidence(CSHARP_SKILL),))
    assert _analyse() == first
    assert isinstance(first.gaps, tuple)


# --- Refusals of the pinned inputs ------------------------------------------------------------


def test_a_claim_resting_on_an_unseen_source_is_refused() -> None:
    """A claim whose stored source the caller did not supply is refused like a foreign one."""
    orphan = _pinned(
        _claim(
            ORPHAN_CLAIM_ID,
            CSHARP_SKILL,
            ClaimBasis.SOURCE_BACKED,
            scope="Synthetic scope",
            asserted_level="Working knowledge",
            source_ids=("source:0190f3a0-9999-7000-8000-000000000009",),
        ),
        surface="C#",
        uncertainty=Uncertainty.STATED,
        span=_verified(_scenario_text("candidate_text"), CSHARP_QUOTE, CV_SOURCE_ID),
    )
    assert "did not supply" in _refusal(candidate=_inputs(claims=(*_claims(), orphan)))


def test_a_claim_whose_surface_has_no_supplied_decision_is_refused() -> None:
    """A claim whose skill no supplied decision pins names an unseen mapping."""
    remaining = tuple(
        decision for decision in _resolutions() if decision.canonical_id != CSHARP_SKILL
    )
    assert "resolver decision" in _refusal(candidate=_inputs(resolutions=remaining))


def test_a_claim_presented_with_another_basis_is_refused() -> None:
    """A claim re-labelled against its own validated finding is refused as an invented basis."""
    original = _claims()[0]
    relabelled = PinnedClaim(
        claim=original.claim.model_copy(
            update={"basis": ClaimBasis.SELF_REPORTED, "source_ids": ()}
        ),
        version=original.version,
        finding=original.finding,
    )
    assert "finding states" in _refusal(candidate=_inputs(claims=(relabelled, *_claims()[1:])))


def test_a_basis_outside_the_closed_vocabulary_is_refused() -> None:
    """A finding carrying a basis such as `assessed` is refused before it can classify anything."""
    original = _claims()[0]
    tampered = replace(
        original, finding=replace(original.finding, basis=cast(ClaimBasis, "assessed"))
    )
    assert "closed claim basis" in _refusal(candidate=_inputs(claims=(tampered, *_claims()[1:])))


def test_an_unknown_uncertainty_value_is_refused() -> None:
    """A finding whose uncertainty is outside the closed vocabulary is refused, not guessed at."""
    original = _claims()[0]
    tampered = replace(
        original,
        finding=replace(original.finding, uncertainty=cast(Uncertainty, "unknown-ish")),
    )
    assert "closed uncertainty" in _refusal(candidate=_inputs(claims=(tampered, *_claims()[1:])))


def test_a_source_backed_claim_marked_unknown_is_refused() -> None:
    """A source-backed claim marked unknown contradicts its own basis and is refused."""
    original = _claims()[0]
    tampered = replace(original, finding=replace(original.finding, uncertainty=Uncertainty.UNKNOWN))
    assert "source-backed yet unknown" in _refusal(
        candidate=_inputs(claims=(tampered, *_claims()[1:]))
    )


def test_one_requirement_pinned_at_two_versions_is_refused() -> None:
    """Two findings pinning one requirement at different versions could resolve to either."""
    reliability = _requirements()[1]
    message = _refusal((*_requirements(), replace(reliability, version=OTHER_REQUIREMENT_VERSION)))
    assert "versions" in message


def test_one_source_supplied_at_two_versions_is_refused() -> None:
    """Two snapshots of one identifier at different versions make every source pin ambiguous."""
    duplicate = _source(
        CV_SOURCE_ID, kind="cv", title="Synthetic candidate CV", version=SOURCE_VERSION + 1
    )
    assert "two versions" in _refusal(candidate=_inputs(sources=(*_sources(), duplicate)))


def test_one_claim_supplied_at_two_versions_is_refused() -> None:
    """Two versions of one claim would make its pinned version ambiguous."""
    original = _claims()[0]
    message = _refusal(
        candidate=_inputs(claims=(*_claims(), replace(original, version=CLAIM_VERSION + 1)))
    )
    assert "two versions" in message


def test_a_requirement_mapping_the_requirement_does_not_carry_is_refused() -> None:
    """A decision that pins a skill the requirement does not map is refused, never adopted."""
    reliability = _requirements()[1]
    wrong = RequirementFinding(
        requirement=reliability.requirement,
        version=reliability.version,
        resolution=_resolution(UNMAPPED_SURFACE, DISTRIBUTED_SKILL),
    )
    message = _refusal(
        (wrong, *_requirements()[1:]),
        _inputs(resolutions=(*_resolutions(), wrong.resolution)),
    )
    assert "does not map the skill" in message


def test_a_deferred_requirement_mapping_is_refused() -> None:
    """An ambiguous mapping is a review decision, so the composer never picks an owner itself."""
    reliability = _requirements()[1]
    deferred = RequirementFinding(
        requirement=reliability.requirement,
        version=reliability.version,
        resolution=_resolution(RELIABILITY_TEXT, outcome=ResolutionOutcome.AMBIGUOUS),
    )
    others = tuple(
        decision
        for decision in _resolutions()
        if decision.surface_key != deferred.resolution.surface_key
    )
    message = _refusal(
        (deferred, *_requirements()[1:]),
        _inputs(resolutions=(*others, deferred.resolution)),
    )
    assert "ambiguous" in message


def test_a_requirement_citing_an_unsupplied_decision_is_refused() -> None:
    """A requirement citing a decision the caller did not supply names an unseen input."""
    reliability = _requirements()[1]
    remaining = tuple(
        decision
        for decision in _resolutions()
        if decision.surface_key != reliability.resolution.surface_key
    )
    assert "did not supply" in _refusal(candidate=_inputs(resolutions=remaining))


def test_two_decisions_for_one_surface_are_refused() -> None:
    """The caller's own decision set cannot make a mapping ambiguous."""
    message = _refusal(
        candidate=_inputs(resolutions=(*_resolutions(), _resolution("C#", CSHARP_SKILL)))
    )
    assert "answer one surface" in message


def test_a_transfer_quoting_an_unseen_snapshot_is_refused() -> None:
    """A transfer hypothesis quoting a snapshot the caller did not supply is refused."""
    unseen = "source:0190f3a0-9999-7000-8000-00000000000a"
    hypothesis = replace(_transfer(), span=replace(_transfer().span, snapshot_id=unseen))
    assert "did not supply" in _refusal(candidate=_inputs(transfers=(hypothesis,)))


def test_a_transfer_with_another_status_is_refused() -> None:
    """A transfer that claims to be more than a hypothesis is refused before it composes a gap."""
    hypothesis = replace(_transfer(), status=cast('Literal["hypothesis"]', "supported"))
    assert "status hypothesis" in _refusal(candidate=_inputs(transfers=(hypothesis,)))


def test_an_input_collection_beyond_the_bound_is_refused_whole() -> None:
    """A set larger than the documented bound is refused rather than analysed in part."""
    original = _claims()[0]
    oversized = tuple(replace(original, version=index + 1) for index in range(MAX_INPUT_ITEMS + 1))
    assert "at most" in _refusal(candidate=_inputs(claims=oversized))


# --- Retained detail and the projection's own invariants --------------------------------------


def test_every_finding_retains_versions_depth_rationale_uncertainty_and_spans() -> None:
    """Each finding keeps the detail IDD §7.1 lists, pinned to the versions it read."""
    result = _analyse()
    for gap in result.gaps:
        assert gap.requirement.id in {
            RELIABILITY_REQUIREMENT_ID,
            CSHARP_REQUIREMENT_ID,
            DISTRIBUTED_REQUIREMENT_ID,
            IDEMPOTENCY_REQUIREMENT_ID,
        }
        assert gap.requirement.version in {REQUIREMENT_VERSION, OTHER_REQUIREMENT_VERSION}
        assert gap.priority in set(RequirementPriority)
        assert gap.rationale.strip()
        assert gap.uncertainty.strip()
        assert gap.recommendation.text.strip()
        assert all(ref.version >= 1 for ref in gap.claim_refs)
        assert all(ref.version >= 1 for ref in gap.source_refs)
    assert _gap_for_skill(result, RELIABILITY_SKILL).depth == RELIABILITY_DEPTH
    assert _gap_for_skill(result, IDEMPOTENCY_SKILL).depth == IDEMPOTENCY_DEPTH
    assert _gap_for_skill(result, CSHARP_SKILL).depth is None


def test_every_retained_span_is_an_exact_slice_of_its_pinned_text() -> None:
    """A retained passage is the document's own slice at its offsets, never a retyped quotation."""
    candidate = _scenario_text("candidate_text")
    gap = _gap_for_skill(_analyse(), CSHARP_SKILL)
    span = gap.spans[0]
    assert span.snapshot_id == CV_SOURCE_ID
    assert candidate[span.start : span.end] == span.excerpt


def test_the_projection_has_no_mastery_or_assessment_field() -> None:
    """The finding is a gap projection: no proficiency, rubric, attempt, scope or owner field."""
    assert set(GapFinding.__dataclass_fields__) == {
        "requirement",
        "skill_id",
        "priority",
        "depth",
        "classification",
        "basis",
        "rationale",
        "uncertainty",
        "transfer_scope",
        "mapping",
        "claim_refs",
        "source_refs",
        "evidence_refs",
        "spans",
        "recommendation",
    }
    for forbidden in (
        "proficiency",
        "mastery",
        "skill_state",
        "rubric_version",
        "attempt_id",
        "assistance_level",
        "owner_id",
        "journey_id",
        "hiring_probability",
    ):
        assert forbidden not in GapFinding.__dataclass_fields__
    assert set(ProposedGapFinding.model_fields) == {
        "schema_version",
        "requirement",
        "basis",
        "classification",
        "depth",
        "uncertainty",
        "rationale",
        "claim_refs",
        "evidence_refs",
        "transfer_scope",
    }


def test_the_contract_claim_reference_is_recoverable_from_the_projection() -> None:
    """A projection claim reference converts to the contract's pin without losing its version."""
    gap = _gap_for_skill(_analyse(), CSHARP_SKILL)
    for ref in gap.claim_refs:
        assert isinstance(ref.as_record_ref, ClaimVersionRef)
        assert ref.as_record_ref.id == ref.id
        assert ref.as_record_ref.version == ref.version


def test_documented_self_reported_and_unknown_findings_mint_as_version_two_records() -> None:
    """The documented, self-reported and unknown findings are contract-valid records."""
    result = _analyse()
    claims = {pinned.claim.id: pinned.claim for pinned in _claims()}
    sources = {snapshot.id: snapshot for snapshot in _sources()}
    requirements = {finding.requirement.id: finding.requirement for finding in _requirements()}
    for index, skill_id in enumerate((CSHARP_SKILL, RELIABILITY_SKILL, IDEMPOTENCY_SKILL)):
        gap = _gap_for_skill(result, skill_id)
        analysis = GapAnalysis(
            id=f"gap:0190f3a0-{index + 1:04d}-7000-8000-00000000000a",
            requirement=gap.requirement,
            skill_id=gap.skill_id,
            classification=gap.classification,
            basis=gap.basis,
            rationale=gap.rationale,
            transfer_scope=gap.transfer_scope,
            mapping=gap.mapping,
            claim_refs=tuple(ref.as_record_ref for ref in gap.claim_refs),
            source_refs=gap.source_refs,
            review_status=KnowledgeStatus.PENDING_REVIEW,
        )
        cited = {ref.id for ref in gap.claim_refs}
        pinned = {ref.id for ref in gap.source_refs}
        validate_gap_analysis(
            analysis,
            requirement=requirements[gap.requirement.id],
            claims=tuple(claim for key, claim in claims.items() if key in cited),
            sources=tuple(snapshot for key, snapshot in sources.items() if key in pinned),
        )


def test_a_finding_refuses_a_repeated_reference() -> None:
    """The finding's own invariants refuse a repeated claim or source reference."""
    gap = _gap_for_skill(_analyse(), CSHARP_SKILL)
    with pytest.raises(ValueError, match="lists each claim once"):
        dataclasses.replace(gap, claim_refs=(*gap.claim_refs, *gap.claim_refs))
    with pytest.raises(ValueError, match="lists each source snapshot once"):
        dataclasses.replace(gap, source_refs=(*gap.source_refs, *gap.source_refs))


def test_a_finding_refuses_an_empty_rationale_uncertainty_or_recommendation() -> None:
    """A finding states why it holds; an empty narrative field is refused."""
    gap = _gap_for_skill(_analyse(), CSHARP_SKILL)
    with pytest.raises(ValueError, match="rationale"):
        dataclasses.replace(gap, rationale="   ")
    with pytest.raises(ValueError, match="uncertainty"):
        dataclasses.replace(gap, uncertainty=" ")
    with pytest.raises(ValueError, match="recommend"):
        dataclasses.replace(
            gap, recommendation=GapRecommendation(kind=RecommendationKind.OBJECTIVE, text="  ")
        )


def test_a_finding_refuses_support_its_basis_cannot_carry() -> None:
    """Unknown carries nothing, documented needs its source, and only a transfer carries a scope."""
    result = _analyse()
    unknown = _gap_for_skill(result, IDEMPOTENCY_SKILL)
    documented = _gap_for_skill(result, CSHARP_SKILL)
    transfer = _gap_for_skill(result, DISTRIBUTED_SKILL)
    with pytest.raises(ValueError, match="asserts nothing"):
        dataclasses.replace(unknown, claim_refs=documented.claim_refs)
    with pytest.raises(ValueError, match="cannot rest on the documented basis"):
        dataclasses.replace(unknown, basis=GapBasis.DOCUMENTED)
    with pytest.raises(ValueError, match="source"):
        dataclasses.replace(documented, source_refs=())
    with pytest.raises(ValueError, match="requires a transfer_scope"):
        dataclasses.replace(transfer, transfer_scope=None)
    with pytest.raises(ValueError, match="carries no transfer_scope"):
        dataclasses.replace(documented, transfer_scope="Synthetic scope")


def test_a_finding_refuses_a_mapping_that_points_elsewhere() -> None:
    """The cited edge must be the row the basis uses and must target the analysed skill."""
    gap = _gap_for_skill(_analyse(), CSHARP_SKILL)
    with pytest.raises(ValueError, match="cites the MAPS_TO_SKILL edge"):
        dataclasses.replace(
            gap,
            mapping=gap.mapping.model_copy(update={"relation_type": RelationType.TRANSFERABLE_TO}),
        )
    with pytest.raises(ValueError, match="must point at the analysed skill"):
        dataclasses.replace(
            gap, mapping=gap.mapping.model_copy(update={"to_id": RELIABILITY_SKILL})
        )


def test_a_result_refuses_one_requirement_and_skill_twice() -> None:
    """A result never weights one requirement and skill twice."""
    result = _analyse()
    with pytest.raises(ValueError, match="analysed once"):
        GapAnalysisResult(policy_version=POLICY_VERSION, gaps=(*result.gaps, result.gaps[0]))


def test_a_recommendation_states_a_kind_and_a_non_empty_step() -> None:
    """A recommendation is a closed kind with a non-empty sentence, never blank prose."""
    assert set(RecommendationKind) == {
        RecommendationKind.DIAGNOSTIC,
        RecommendationKind.OBJECTIVE,
    }
    with pytest.raises(ValueError, match="recommends"):
        GapRecommendation(kind=RecommendationKind.DIAGNOSTIC, text=" ")


def test_a_claim_reference_refuses_a_non_positive_version() -> None:
    """A claim pin is a positive record version, exactly like the contract's own reference."""
    with pytest.raises(ValueError, match="positive record version"):
        GapClaimRef(id=CSHARP_CLAIM_ID, version=0, skill_id=CSHARP_SKILL)
