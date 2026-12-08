"""Invariants of the published inference scope (INF-D01).

Extraction, gap analysis and generation need one deterministic allowlist built from reviewed
mappings and exact source versions, so a proposal can select only supplied keys and the server can
refuse invented skills, substituted mappings and wrong-version citations. `build_inference_scope`
publishes that value; these tests are the gate for what it makes the allowlist hold.

**One value, one order.** The same records supplied in any order build an equal scope, and the
published order is the documented one — requirement identifier then version, objectives by
identifier, citations by source, snapshot, version, span and facet. Nothing here compares a repr as
a proxy for equality: the dataclass equality and a JSON projection are both asserted.

**Exact keys, and no second resolver.** A requirement is permitted only at the version supplied, a
skill only when it is one of that requirement's reviewed mapped skills, and a prerequisite only
when the pinned reviewed graph states it. An abbreviation, a substring, another requirement's
mapping and another journey's identifier all answer false rather than resolving to a near match.

**Claims never widen the allowlist.** A self-reported claim, and equally a source-backed one, is
accepted by the builder and cannot add a skill: a claim is an assertion, not a reviewed mapping.

**Citations are exact and carry no content.** A candidate is permitted only at its exact source,
snapshot, version, span and facet; an excluded source is never permitted even when the version
matches; and the scope holds identifiers and offsets only, never a URL, locator, excerpt, title,
requirement wording or claim text.

**Refusals are values, and builder refusals are typed.** The `permits_*` methods answer false for
foreign, unknown, blank and impossible keys without raising, while the builder refuses a malformed
version, a duplicate exact key with different content and an empty identifier with the repository's
`ContractValidationError` carrying `INVALID_DOCUMENT`.

Every fixture is synthetic and built through the real contract constructors, so these tests prove
the repository's types rather than hand-built dictionaries. No test reads a file, a clock, a
provider or a network, and the suite's autouse transport guard stays in force.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime
from typing import Final

import pytest

from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.knowledge import (
    ContractValidationError,
    KnowledgeStatus,
    RelationBasis,
)
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.sources import SourceSpan
from roleward.engine.ports.knowledge_catalog import AliasClaimKind, normalise_alias_key
from roleward.engine.runtime.entity_resolver import (
    EntityResolution,
    ResolutionCandidate,
    ResolutionOutcome,
)
from roleward.engine.runtime.gap_analysis import RequirementFinding
from roleward.engine.runtime.inference_scope import (
    CitationScope,
    InferenceScope,
    RequirementScope,
    build_inference_scope,
)
from roleward.engine.runtime.knowledge_graph import EdgeProvenance, GraphEdge, KnowledgeGraph

#: Application-issued requirement identifiers, each a lowercase UUIDv7.
RELIABILITY_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000001"
REVIEW_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000002"
UNMAPPED_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1000-7000-8000-000000000003"
FOREIGN_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-1099-7000-8000-000000000099"

#: Source and snapshot identifiers, all on the repository's single `source:` grammar.
JOB_SOURCE_ID: Final[str] = "source:0190f3a0-5555-7000-8000-000000000001"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-4444-7000-8000-000000000001"
RELIABILITY_SOURCE_ID: Final[str] = "source:0190f3a0-7777-7000-8000-000000000001"
RELIABILITY_SNAPSHOT_ID: Final[str] = "source:0190f3a0-7777-7000-8000-000000000011"
OBSERVABILITY_SOURCE_ID: Final[str] = "source:0190f3a0-7777-7000-8000-000000000002"
OBSERVABILITY_SNAPSHOT_ID: Final[str] = "source:0190f3a0-7777-7000-8000-000000000012"
EXCLUDED_SOURCE_ID: Final[str] = "source:0190f3a0-7777-7000-8000-000000000003"
FOREIGN_SOURCE_ID: Final[str] = "source:0190f3a0-8899-7000-8000-000000000099"
FOREIGN_SNAPSHOT_ID: Final[str] = "source:0190f3a0-8899-7000-8000-000000000098"

#: Canonical identifiers the reviewed fixtures map, claim or exclude.
RELIABILITY_SKILL: Final[str] = "skill:http-api-reliability"
OBSERVABILITY_SKILL: Final[str] = "skill:observability"
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"
CONCURRENCY_SKILL: Final[str] = "skill:concurrency-fundamentals"
UNREVIEWED_SKILL: Final[str] = "skill:not-in-the-reviewed-graph"
FOREIGN_SKILL: Final[str] = "skill:another-journeys-skill"

#: Approved objectives the caller selected, in the reverse of their published order.
FIRST_OBJECTIVE_ID: Final[str] = "objective:0190f3a0-8888-7000-8000-000000000001"
SECOND_OBJECTIVE_ID: Final[str] = "objective:0190f3a0-8888-7000-8000-000000000002"

#: Claim and evidence identifiers; only the claim is read by the scope's input rules.
CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000001"
OTHER_CLAIM_ID: Final[str] = "claim:0190f3a0-2000-7000-8000-000000000002"

#: Versions the fixtures pin; each is a positive integer, deliberately not 1 everywhere.
REQUIREMENT_VERSION: Final[int] = 3
OTHER_REQUIREMENT_VERSION: Final[int] = 2
UNMAPPED_REQUIREMENT_VERSION: Final[int] = 5
SNAPSHOT_VERSION: Final[int] = 2

#: Fixed observation time, so no fixture reads a clock.
OBSERVED_AT: Final[datetime] = datetime(2026, 2, 2, 9, 0, tzinfo=UTC)

#: Synthetic document text and the exact slice an explicit requirement cites.
JOB_TEXT: Final[str] = "Design reliable HTTP APIs that other teams depend on, in C# services."
SPAN_EXCERPT: Final[str] = "Design reliable HTTP APIs"
REQUIREMENT_TEXT: Final[str] = "Design reliable HTTP APIs that other teams can depend on."

#: Claim wording, kept distinct from every identifier so a leak into the scope is detectable.
CLAIM_SCOPE: Final[str] = "Service code in a small game studio"
CLAIM_LEVEL: Final[str] = "Working knowledge from the match-session allocator"

#: Depth an inferred requirement states, used to prove the field set carries no free text.
STATED_DEPTH: Final[str] = "Working depth: design and delivery of a service others depend on."


def _span() -> SourceSpan:
    """Build the exact advert passage an explicit requirement cites.

    Returns:
        The validated half-open span over the synthetic advert text.
    """
    start = JOB_TEXT.index(SPAN_EXCERPT)
    return SourceSpan(
        snapshot_id=JOB_SOURCE_ID,
        start=start,
        end=start + len(SPAN_EXCERPT),
        excerpt=SPAN_EXCERPT,
        index_state="indexed",
    )


def _requirement(
    identifier: str,
    *,
    skill_ids: tuple[str, ...] = (RELIABILITY_SKILL, OBSERVABILITY_SKILL),
    priority: RequirementPriority = RequirementPriority.ESSENTIAL,
    basis: RequirementBasis = RequirementBasis.EXPLICIT,
) -> Requirement:
    """Build one validated synthetic requirement over the synthetic advert.

    Args:
        identifier: `requirement:<uuid7>` identifier the application would have issued.
        skill_ids: Reviewed mappings the requirement carries.
        priority: Priority the posting states, or `uncertain` for an inferred topic.
        basis: Explicit when the advert states it, inferred when the engine proposed it.

    Returns:
        The validated requirement; the contract itself refuses a span on an inferred item.
    """
    return Requirement(
        id=identifier,
        snapshot_id=JOB_SOURCE_ID,
        text=REQUIREMENT_TEXT,
        priority=priority,
        basis=basis,
        span=_span() if basis is RequirementBasis.EXPLICIT else None,
        target_depth=STATED_DEPTH,
        mapped_skill_ids=skill_ids,
        review_status=KnowledgeStatus.ACCEPTED,
    )


def _resolution(surface: str, skill_id: str) -> EntityResolution:
    """Build one reviewed resolver decision over a synthetic surface.

    Args:
        surface: Mention the caller resolved, normalised the way the resolver would key it.
        skill_id: Reviewed entry the decision reuses.

    Returns:
        A valid reuse decision, which the requirement finding constructor requires.
    """
    return EntityResolution(
        surface_key=normalise_alias_key(surface),
        outcome=ResolutionOutcome.REUSE,
        canonical_id=skill_id,
        kind="skill",
        status=KnowledgeStatus.ACCEPTED,
        shortlist=(
            ResolutionCandidate(
                canonical_id=skill_id,
                kind="skill",
                label=surface,
                domain="backend-engineering",
                status=KnowledgeStatus.ACCEPTED,
                claim=AliasClaimKind.LABEL,
                text=surface,
                context=None,
                sense=None,
                context_supported=False,
            ),
        ),
        rationale=f"Synthetic reviewed reuse of {skill_id}.",
        catalog_version=1,
        context=None,
    )


def _finding(requirement: Requirement, version: int) -> RequirementFinding:
    """Pin one requirement record to a record version with the decision that mapped it.

    Args:
        requirement: Validated requirement record.
        version: Record version the analysis read, which may be malformed for a refusal case.

    Returns:
        The finding the scope builder accepts, with a reviewed mapping decision.
    """
    skill_id = next(iter(requirement.mapped_skill_ids), RELIABILITY_SKILL)
    return RequirementFinding(
        requirement=requirement,
        version=version,
        resolution=_resolution(f"Synthetic surface for {skill_id}", skill_id),
    )


def _claim(
    identifier: str,
    skill_id: str,
    basis: ClaimBasis,
    *,
    source_ids: tuple[str, ...] = (),
) -> CompetencyClaim:
    """Build one validated synthetic competency claim.

    Args:
        identifier: `claim:<uuid7>` identifier the application would have issued.
        skill_id: Canonical skill the claim is about.
        basis: Whether a stored source states the claim or the learner reported it.
        source_ids: Snapshots a source-backed claim rests on.

    Returns:
        The validated claim; the contract itself refuses a basis/source mismatch.
    """
    return CompetencyClaim(
        id=identifier,
        skill_id=skill_id,
        scope=CLAIM_SCOPE,
        asserted_level=CLAIM_LEVEL,
        basis=basis,
        source_ids=source_ids,
        asserted_at=OBSERVED_AT,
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


def _graph(*edges: GraphEdge, status: KnowledgeStatus = KnowledgeStatus.ACCEPTED) -> KnowledgeGraph:
    """Compose one reviewed prerequisite graph over the supplied edges.

    Args:
        edges: Reviewed structural edges the graph holds.
        status: Review lifecycle the document is published under.

    Returns:
        A graph in the loader's canonical `(type, from_id, to_id)` order.
    """
    return KnowledgeGraph(
        version=1,
        seed_version=1,
        review_status=status,
        edges=tuple(sorted(edges, key=GraphEdge.sort_key)),
    )


def _citation(
    *,
    source_id: str = RELIABILITY_SOURCE_ID,
    snapshot_id: str = RELIABILITY_SNAPSHOT_ID,
    version: int = SNAPSHOT_VERSION,
    span_start: int = 10,
    span_end: int = 40,
    facet: str | None = "reliability",
) -> CitationScope:
    """Build one authorised citation candidate.

    Args:
        source_id: Source record the candidate belongs to.
        snapshot_id: Snapshot whose text the span addresses.
        version: Snapshot version the candidate pins.
        span_start: Zero-based first offset of the passage.
        span_end: Exclusive end offset of the passage.
        facet: Facet the passage was selected for, or `None`.

    Returns:
        The validated candidate key.
    """
    return CitationScope(
        source_id=source_id,
        snapshot_id=snapshot_id,
        version=version,
        span_start=span_start,
        span_end=span_end,
        facet=facet,
    )


def _findings() -> tuple[RequirementFinding, ...]:
    """Build the two pinned requirements the ordering and determinism tests permute.

    Returns:
        The reliability requirement at version 3 and the review requirement at version 2, listed
        in the reverse of their published order.
    """
    return (
        _finding(
            _requirement(REVIEW_REQUIREMENT_ID, skill_ids=(IDEMPOTENCY_SKILL,)),
            OTHER_REQUIREMENT_VERSION,
        ),
        _finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),
    )


def test_the_same_inputs_in_any_order_build_an_equal_scope() -> None:
    """Reordering any input collection produces the same canonical allowlist."""
    findings = _findings()
    claims = (_claim(CLAIM_ID, CONCURRENCY_SKILL, ClaimBasis.SELF_REPORTED),)
    candidates = (
        _citation(
            source_id=OBSERVABILITY_SOURCE_ID,
            snapshot_id=OBSERVABILITY_SNAPSHOT_ID,
            span_start=0,
            span_end=20,
            facet=None,
        ),
        _citation(),
    )
    graph = _graph(_prerequisite_edge(RELIABILITY_SKILL, CONCURRENCY_SKILL))

    ordered = build_inference_scope(
        requirements=findings,
        claims=claims,
        citation_candidates=candidates,
        objective_ids=(SECOND_OBJECTIVE_ID, FIRST_OBJECTIVE_ID),
        excluded_source_ids=(EXCLUDED_SOURCE_ID,),
        graph=graph,
    )
    reordered = build_inference_scope(
        requirements=tuple(reversed(findings)),
        claims=tuple(reversed(claims)),
        citation_candidates=tuple(reversed(candidates)),
        objective_ids=(FIRST_OBJECTIVE_ID, SECOND_OBJECTIVE_ID, FIRST_OBJECTIVE_ID),
        excluded_source_ids=(EXCLUDED_SOURCE_ID, EXCLUDED_SOURCE_ID),
        graph=graph,
    )

    assert ordered == reordered
    assert dataclasses.asdict(ordered) == dataclasses.asdict(reordered)
    assert json.dumps(dataclasses.asdict(ordered), sort_keys=True) == json.dumps(
        dataclasses.asdict(reordered), sort_keys=True
    )
    assert [scope.requirement_id for scope in ordered.requirement_scopes] == [
        RELIABILITY_REQUIREMENT_ID,
        REVIEW_REQUIREMENT_ID,
    ]
    assert ordered.objective_ids == (FIRST_OBJECTIVE_ID, SECOND_OBJECTIVE_ID)
    assert [candidate.source_id for candidate in ordered.citation_candidates] == [
        RELIABILITY_SOURCE_ID,
        OBSERVABILITY_SOURCE_ID,
    ]
    assert ordered.excluded_source_ids == (EXCLUDED_SOURCE_ID,)


def test_only_exact_requirement_versions_are_permitted() -> None:
    """A requirement is permitted at each pinned version and at no other value."""
    record = _requirement(RELIABILITY_REQUIREMENT_ID)
    scope = build_inference_scope(
        requirements=(
            _finding(record, REQUIREMENT_VERSION),
            _finding(record, OTHER_REQUIREMENT_VERSION),
        )
    )

    assert scope.permits_requirement(RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION)
    assert scope.permits_requirement(RELIABILITY_REQUIREMENT_ID, OTHER_REQUIREMENT_VERSION)
    for version in (1, 4, 0, -1):
        assert not scope.permits_requirement(RELIABILITY_REQUIREMENT_ID, version)
    assert not scope.permits_requirement(REVIEW_REQUIREMENT_ID, REQUIREMENT_VERSION)

    # A bare record carries no version of its own, so it is pinned at the first committed version.
    bare = build_inference_scope(requirements=(record,))
    assert bare.requirement_scopes[0].requirement_version == 1
    assert bare.permits_requirement(RELIABILITY_REQUIREMENT_ID, 1)
    assert not bare.permits_requirement(RELIABILITY_REQUIREMENT_ID, OTHER_REQUIREMENT_VERSION)


def test_only_reviewed_mapped_skills_are_permitted_for_a_requirement() -> None:
    """Only a requirement's own reviewed mappings are permitted, and never a near match."""
    scope = build_inference_scope(
        requirements=(
            _finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),
            _finding(
                _requirement(REVIEW_REQUIREMENT_ID, skill_ids=(IDEMPOTENCY_SKILL,)),
                OTHER_REQUIREMENT_VERSION,
            ),
            _finding(
                _requirement(UNMAPPED_REQUIREMENT_ID, skill_ids=()),
                UNMAPPED_REQUIREMENT_VERSION,
            ),
        )
    )

    assert scope.requirement_scopes[0].skill_ids == (RELIABILITY_SKILL, OBSERVABILITY_SKILL)
    assert scope.permits_skill(RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, RELIABILITY_SKILL)
    assert scope.permits_skill(RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, OBSERVABILITY_SKILL)
    # Another requirement's reviewed mapping is not this requirement's mapping.
    assert not scope.permits_skill(
        RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, IDEMPOTENCY_SKILL
    )
    assert scope.permits_skill(REVIEW_REQUIREMENT_ID, OTHER_REQUIREMENT_VERSION, IDEMPOTENCY_SKILL)
    # A label, an abbreviation and a substring never resolve to the mapped identifier.
    for near_match in (
        "http-api-reliability",
        "skill:http-api",
        "skill:reliability",
        UNREVIEWED_SKILL,
    ):
        assert not scope.permits_skill(RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, near_match)
    # A requirement whose reviewed mapping is empty permits itself and no skill at all.
    assert scope.permits_requirement(UNMAPPED_REQUIREMENT_ID, UNMAPPED_REQUIREMENT_VERSION)
    assert not scope.permits_skill(
        UNMAPPED_REQUIREMENT_ID, UNMAPPED_REQUIREMENT_VERSION, RELIABILITY_SKILL
    )


def test_a_self_reported_claim_does_not_widen_the_skill_allowlist() -> None:
    """Neither a self-reported nor a source-backed claim can add a skill to the scope."""
    self_reported = _claim(CLAIM_ID, CONCURRENCY_SKILL, ClaimBasis.SELF_REPORTED)
    documented = _claim(
        OTHER_CLAIM_ID,
        UNREVIEWED_SKILL,
        ClaimBasis.SOURCE_BACKED,
        source_ids=(CV_SOURCE_ID,),
    )
    scope = build_inference_scope(
        requirements=(_finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),),
        claims=(self_reported, documented),
    )

    mapped = {
        skill
        for requirement_scope in scope.requirement_scopes
        for skill in requirement_scope.skill_ids
    }
    assert CONCURRENCY_SKILL not in mapped
    assert UNREVIEWED_SKILL not in mapped
    assert not scope.permits_skill(
        RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, CONCURRENCY_SKILL
    )
    assert not scope.permits_skill(
        RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, UNREVIEWED_SKILL
    )
    assert not scope.permits_prerequisite(CONCURRENCY_SKILL)
    assert scope.permits_skill(RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, RELIABILITY_SKILL)


def test_prerequisites_are_permitted_only_when_reviewed() -> None:
    """A prerequisite is admitted only from an accepted reviewed graph edge."""
    graph = _graph(_prerequisite_edge(RELIABILITY_SKILL, CONCURRENCY_SKILL))
    scope = build_inference_scope(
        requirements=(_finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),),
        graph=graph,
    )

    assert scope.requirement_scopes[0].prerequisite_skill_ids == (CONCURRENCY_SKILL,)
    assert scope.permits_prerequisite(CONCURRENCY_SKILL)
    # A skill the reviewed graph states no prerequisite for is not a prerequisite.
    assert not scope.permits_prerequisite(OBSERVABILITY_SKILL)
    assert not scope.permits_prerequisite(UNREVIEWED_SKILL)
    # A prerequisite is not thereby one of the requirement's own reviewed mappings.
    assert not scope.permits_skill(
        RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, CONCURRENCY_SKILL
    )

    without_graph = build_inference_scope(
        requirements=(_finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),)
    )
    assert without_graph.requirement_scopes[0].prerequisite_skill_ids == ()
    assert not without_graph.permits_prerequisite(CONCURRENCY_SKILL)

    # A graph still awaiting review could admit a dependency no reviewer decided, so it is refused
    # whole rather than contributing the part of its edges that happens to look acceptable.
    pending = _graph(
        _prerequisite_edge(RELIABILITY_SKILL, CONCURRENCY_SKILL),
        status=KnowledgeStatus.PENDING_REVIEW,
    )
    with pytest.raises(ContractValidationError) as refused:
        build_inference_scope(
            requirements=(_finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),),
            graph=pending,
        )
    assert refused.value.code is ErrorCode.INVALID_DOCUMENT


def test_citations_require_the_exact_snapshot_version_span_and_facet() -> None:
    """A citation matches only on every key field, and near misses are refused."""
    reliability = _citation()
    observability = _citation(
        source_id=OBSERVABILITY_SOURCE_ID,
        snapshot_id=OBSERVABILITY_SNAPSHOT_ID,
        span_start=0,
        span_end=20,
        facet=None,
    )
    scope = build_inference_scope(requirements=(), citation_candidates=(observability, reliability))

    # Source order, then snapshot order and then the span order, never the input order.
    assert scope.citation_candidates == (reliability, observability)
    assert scope.permits_citation(reliability)
    assert scope.permits_citation(observability)

    substitutions = (
        dataclasses.replace(reliability, version=SNAPSHOT_VERSION + 1),
        dataclasses.replace(reliability, span_start=11),
        dataclasses.replace(reliability, span_end=41),
        dataclasses.replace(reliability, facet=None),
        dataclasses.replace(reliability, facet="idempotency"),
        dataclasses.replace(reliability, snapshot_id=OBSERVABILITY_SNAPSHOT_ID),
        dataclasses.replace(reliability, source_id=OBSERVABILITY_SOURCE_ID),
        dataclasses.replace(
            reliability, source_id=FOREIGN_SOURCE_ID, snapshot_id=FOREIGN_SNAPSHOT_ID
        ),
    )
    for substituted in substitutions:
        assert not scope.permits_citation(substituted)
    # The exact facet label is part of the key: no facet is a different key from one label.
    assert not scope.permits_citation(dataclasses.replace(observability, facet="reliability"))


def test_an_excluded_source_is_never_permitted_even_at_a_matching_version() -> None:
    """A deselected source is refused at its exact version and never offered to a proposal."""
    excluded = _citation(
        source_id=EXCLUDED_SOURCE_ID,
        snapshot_id=RELIABILITY_SNAPSHOT_ID,
        version=SNAPSHOT_VERSION,
        span_start=50,
        span_end=90,
        facet="reliability",
    )
    kept = _citation()
    scope = build_inference_scope(
        requirements=(),
        citation_candidates=(excluded, kept),
        excluded_source_ids=(EXCLUDED_SOURCE_ID,),
    )

    assert not scope.permits_citation(excluded)
    assert excluded not in scope.citation_candidates
    assert scope.citation_candidates == (kept,)
    assert scope.excluded_source_ids == (EXCLUDED_SOURCE_ID,)
    assert scope.permits_citation(kept)
    # The refusal is by source, not by a missing key: the same exact key built again still matches
    # the excluded source and is refused while that source stays excluded.
    rebuilt = _citation(
        source_id=EXCLUDED_SOURCE_ID,
        snapshot_id=RELIABILITY_SNAPSHOT_ID,
        version=SNAPSHOT_VERSION,
        span_start=50,
        span_end=90,
        facet="reliability",
    )
    assert rebuilt == excluded
    assert not scope.permits_citation(rebuilt)


def test_foreign_and_unknown_references_return_false_without_raising() -> None:
    """Every foreign, unknown or impossible key is a false answer, never an exception."""
    candidate = _citation()
    empty = build_inference_scope(requirements=())
    assert empty.requirement_scopes == ()
    assert empty.objective_ids == ()
    assert empty.citation_candidates == ()
    assert empty.excluded_source_ids == ()
    assert not empty.permits_requirement(RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION)
    assert not empty.permits_skill(
        RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, RELIABILITY_SKILL
    )
    assert not empty.permits_prerequisite(CONCURRENCY_SKILL)
    assert not empty.permits_citation(candidate)

    scope = build_inference_scope(
        requirements=(_finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),),
        citation_candidates=(candidate,),
    )
    assert not scope.permits_requirement(FOREIGN_REQUIREMENT_ID, REQUIREMENT_VERSION)
    assert not scope.permits_requirement(RELIABILITY_REQUIREMENT_ID, OTHER_REQUIREMENT_VERSION)
    assert not scope.permits_skill(FOREIGN_REQUIREMENT_ID, REQUIREMENT_VERSION, RELIABILITY_SKILL)
    assert not scope.permits_skill(RELIABILITY_REQUIREMENT_ID, REQUIREMENT_VERSION, FOREIGN_SKILL)
    assert not scope.permits_prerequisite(FOREIGN_SKILL)
    assert not scope.permits_citation(
        _citation(source_id=FOREIGN_SOURCE_ID, snapshot_id=FOREIGN_SNAPSHOT_ID)
    )
    # A value that cannot be a version or a key is refused as a value, not raised.
    assert not scope.permits_requirement(RELIABILITY_REQUIREMENT_ID, True)
    assert not scope.permits_requirement(RELIABILITY_REQUIREMENT_ID, False)
    assert not scope.permits_requirement("", REQUIREMENT_VERSION)
    assert not scope.permits_skill(RELIABILITY_REQUIREMENT_ID, 0, RELIABILITY_SKILL)
    assert not scope.permits_prerequisite("")


def test_a_malformed_version_or_duplicate_exact_key_is_refused() -> None:
    """The builder refuses a version no record can hold and one key with two contents."""
    record = _requirement(RELIABILITY_REQUIREMENT_ID)
    for version in (0, -1, True):
        with pytest.raises(ContractValidationError) as refused:
            build_inference_scope(requirements=(_finding(record, version),))
        assert refused.value.code is ErrorCode.INVALID_DOCUMENT

    # One identifier at one version is one reviewed record version; two contents are a
    # contradiction the caller has to resolve, not two allowlists for the same key.
    conflicting = _finding(
        _requirement(RELIABILITY_REQUIREMENT_ID, skill_ids=(IDEMPOTENCY_SKILL,)),
        REQUIREMENT_VERSION,
    )
    with pytest.raises(ContractValidationError) as duplicated:
        build_inference_scope(requirements=(_finding(record, REQUIREMENT_VERSION), conflicting))
    assert duplicated.value.code is ErrorCode.INVALID_DOCUMENT
    assert RELIABILITY_REQUIREMENT_ID in str(duplicated.value)

    # An identical repeat is the same requirement stated twice, so it is one scope.
    repeated = build_inference_scope(
        requirements=(
            _finding(record, REQUIREMENT_VERSION),
            _finding(record, REQUIREMENT_VERSION),
        )
    )
    assert len(repeated.requirement_scopes) == 1

    # A blank identifier cannot key a reviewed record version at all.
    blank = record.model_copy(update={"id": ""})
    with pytest.raises(ContractValidationError) as empty:
        build_inference_scope(requirements=(_finding(blank, REQUIREMENT_VERSION),))
    assert empty.value.code is ErrorCode.INVALID_DOCUMENT

    # An unreviewed prerequisite graph and a blank objective identifier are refused typed too.
    with pytest.raises(ContractValidationError):
        build_inference_scope(requirements=(), graph=_graph(status=KnowledgeStatus.PROPOSED))
    with pytest.raises(ContractValidationError):
        build_inference_scope(requirements=(), objective_ids=("",))


def test_the_scope_carries_no_source_text_or_private_content() -> None:
    """The scope is identifiers, versions, offsets and closed enums only."""
    assert tuple(field.name for field in dataclasses.fields(RequirementScope)) == (
        "requirement_id",
        "requirement_version",
        "skill_ids",
        "prerequisite_skill_ids",
        "basis",
        "priority",
    )
    assert tuple(field.name for field in dataclasses.fields(CitationScope)) == (
        "source_id",
        "snapshot_id",
        "version",
        "span_start",
        "span_end",
        "facet",
    )
    assert tuple(field.name for field in dataclasses.fields(InferenceScope)) == (
        "requirement_scopes",
        "objective_ids",
        "citation_candidates",
        "excluded_source_ids",
    )

    scope = build_inference_scope(
        requirements=(_finding(_requirement(RELIABILITY_REQUIREMENT_ID), REQUIREMENT_VERSION),),
        claims=(
            _claim(
                CLAIM_ID,
                RELIABILITY_SKILL,
                ClaimBasis.SOURCE_BACKED,
                source_ids=(CV_SOURCE_ID,),
            ),
        ),
        citation_candidates=(_citation(),),
        objective_ids=(FIRST_OBJECTIVE_ID,),
        graph=_graph(_prerequisite_edge(RELIABILITY_SKILL, CONCURRENCY_SKILL)),
    )
    projection = json.dumps(dataclasses.asdict(scope), sort_keys=True, default=str)
    for private in (
        REQUIREMENT_TEXT,
        SPAN_EXCERPT,
        JOB_TEXT,
        CLAIM_SCOPE,
        CLAIM_LEVEL,
        STATED_DEPTH,
        "private://",
        "http://",
        "https://",
    ):
        assert private not in projection
    assert RELIABILITY_SKILL in projection
    assert CONCURRENCY_SKILL in projection
