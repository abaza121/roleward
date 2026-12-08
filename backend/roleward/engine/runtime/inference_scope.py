"""The deterministic inference scope: the reviewed keys a proposal may select, and nothing else.

Extraction, gap analysis and lesson or plan generation all ask a model to name what it means by
reference — `r4`, `c2`, a skill, a passage — and the application resolves every reference against
pinned records. Until this module there was no single value stating which keys those stages may
select: the gap composer refused an invented skill inside one function, a citation validator refused
a substituted snapshot inside another, and nothing published the bounded allowlist a caller could
check a proposal against before it was composed.

`build_inference_scope` publishes that value from records the application already reviewed: the
requirements pinned to one record version with their reviewed `mapped_skill_ids`, the reviewed
prerequisite edges of the pinned graph, the objectives the caller selected, and the citation
candidates the caller authorised. It reads no clock, opens no file, socket or database, calls no
model and writes nothing; the same records supplied in any order produce an equal scope.

**Exact keys, never a resolved name.** A requirement is in scope only at the version supplied; a
skill only when it is one of that requirement's reviewed mappings, compared as an exact identifier.
Nothing here resolves a mention, an abbreviation, a label, an alias or a substring: the reviewed
resolver decides those questions and stores the answer in `mapped_skill_ids`, and a second resolver
in the scope view could only disagree with the record a reviewer approved.

**Claims inform ordering, never the allowlist.** A competency claim states what a learner or a
document asserts; it is not a reviewed mapping. The builder accepts the claims a caller holds, so
every stage can be given one value, but no claim can add a skill, a prerequisite or a citation — a
claim naming a skill the requirement does not map adds nothing to the scope.

**Citations are exact and carry no content.** A candidate is the tuple the citation is keyed by —
source record, snapshot, version, span offsets and facet — and nothing else. No URL, locator,
excerpt, title or source text is stored here, so a scope can be logged, compared and handed to a
prompt without reproducing material or personal data. A source the learner excluded is never
admitted, even at an exactly matching version, because LKRES §6 requires an explicitly deselected
source to stay excluded.

**Refusals are values; the builder's refusals are typed.** The `permits_*` methods answer False for
a foreign, unknown, blank or impossible key and never raise, because "this key was not supplied" is
an ordinary answer a caller branches on. The builder refuses what no record could honestly mean — a
non-positive or boolean version, an empty requirement identifier, the same exact requirement key
with different content, or a prerequisite graph that is not reviewed and accepted — with the
repository's typed `ContractValidationError` and `INVALID_DOCUMENT`, its message naming the rule and
an application identifier only.

**Prerequisites come from one reviewed graph.** A requirement record carries its mapped skills but
no prerequisite edge; IDD §3.3 puts that edge in the reviewed `HAS_PREREQUISITE` graph the goal gap
and path derivations already read. The builder therefore takes that graph as an optional keyword:
`None` (the default) admits no prerequisite, and a supplied graph that is not accepted is refused
rather than narrowed, so an unreviewed dependency can never widen the allowlist.

**Two shapes this module states structurally.** A bare `Requirement` carries no record version of
its own, so the builder pins it at version 1 — the version a newly committed record has. A caller
holding any other version supplies a pinned finding instead, and `PinnedRequirement` is the
read-only shape it satisfies: this module deliberately does not import the gap-analysis runtime,
because that module will import the scope when it applies it. No existing contract type is renamed.

Deliberately not here: no validator change, no reuse digest, no splitting strategy, no prompt, no
transport, no storage and no new contract. Applying the allowlist to gap proposals belongs to a
later card; this module only publishes the value it consumes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from roleward.engine.contracts.claim import CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import ObjectiveId, RequirementId, SkillId, SourceId
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.runtime.knowledge_graph import KnowledgeGraph

#: Record version a requirement that is supplied as a bare record is pinned at.
#:
#: A `Requirement` is a validated record, not a version of one, so it carries no pin of its own. The
#: first committed version is 1 and `envelope.RecordVersion` forbids anything lower; a caller that
#: read another version supplies a pinned finding, so this default never overwrites a real pin.
FIRST_RECORD_VERSION: Final[int] = 1


class PinnedRequirement(Protocol):
    """A requirement record together with the record version a scope pins it at.

    `gap_analysis.RequirementFinding` is the repository's instance of this shape: a validated
    `Requirement`, the version the analysis read and the reviewed resolver decision that mapped it.
    This module states the two fields it reads structurally instead of importing that module,
    because a module-level import back would be a cycle once the gap runtime applies the scope, and
    both members are read-only, so a frozen finding satisfies the protocol unchanged.

    Attributes:
        requirement: The validated requirement record whose reviewed mapping is published.
        version: Record version the caller read, which must be a positive integer.
    """

    @property
    def requirement(self) -> Requirement:
        """Return the validated requirement record this value pins.

        Raises:
            NotImplementedError: Always; the protocol describes a shape and is never called.
        """
        raise NotImplementedError

    @property
    def version(self) -> int:
        """Return the record version the caller read.

        Raises:
            NotImplementedError: Always; the protocol describes a shape and is never called.
        """
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class RequirementScope:
    """One requirement at one record version, with the keys a proposal may name for it.

    Attributes:
        requirement_id: `requirement:<uuid7>` identifier the proposal refers to. It is the key the
            server resolves, never a label or an index into the prompt.
        requirement_version: Exact record version the run pinned. A finding for another version is
            a different scope, so a later review cannot silently change what this run meant.
        skill_ids: Reviewed `mapped_skill_ids` of that requirement version, deduplicated and sorted
            by canonical identifier. These are the only skills a proposal may name for it.
        prerequisite_skill_ids: Reviewed prerequisites of those skills, read from the pinned graph,
            deduplicated and sorted. Empty when no reviewed edge or no graph was supplied.
        basis: Whether the requirement is stated by the posting or inferred by the engine, kept so
            a consumer can weight a topic without re-reading the record.
        priority: Essential, desirable or uncertain, copied from the requirement for the same
            reason.
    """

    requirement_id: RequirementId
    requirement_version: RecordVersion
    skill_ids: tuple[SkillId, ...]
    prerequisite_skill_ids: tuple[SkillId, ...]
    basis: RequirementBasis
    priority: RequirementPriority

    def __post_init__(self) -> None:
        """Refuse a scope whose key is unusable or whose skill lists are not canonical.

        The builder raises the typed document failure for a malformed version before this value is
        constructed; this second gate keeps a directly constructed scope from carrying a key that
        no exact match could ever produce.

        Raises:
            ValueError: If the requirement identifier is blank, if the version is not a positive
                integer, or if a skill list is unsorted, repeated or carries a blank identifier.
        """
        if not self.requirement_id.strip():
            raise ValueError("a requirement scope names the requirement it pins")
        if not _is_pinned_version(self.requirement_version):
            raise ValueError("a requirement scope pins a positive record version")
        _require_canonical_skills(
            self.skill_ids, field="skill_ids", requirement_id=self.requirement_id
        )
        _require_canonical_skills(
            self.prerequisite_skill_ids,
            field="prerequisite_skill_ids",
            requirement_id=self.requirement_id,
        )


@dataclass(frozen=True, slots=True)
class CitationScope:
    """One citation candidate: the exact key a citation is allowed to name, and nothing else.

    A citation has no identifier of its own (D-04 defines no `citation:` prefix), so it is keyed by
    the tuple it already carries: the source record and immutable snapshot it belongs to, the
    snapshot version, the span offsets inside that snapshot's normalised text, and the facet the
    passage was retrieved for (LKRES §3). The value deliberately has no URL, locator, title or
    excerpt: identity is enough to permit or refuse a citation, and content never belongs in a
    scope that is logged or compared.

    `source_id` and `snapshot_id` are separate fields even though both use the repository's
    `source:<uuid7>` grammar, because they answer different questions: which source record the
    citation is about, and which immutable version of it was read. LKRES §3 requires that new
    content never be substituted under an old citation, so the version travels with the snapshot.

    Attributes:
        source_id: Source record identifier the candidate belongs to.
        snapshot_id: Exact snapshot identifier whose text the span addresses.
        version: Source version the snapshot carries, never a "latest" lookup.
        span_start: Zero-based code-point offset of the first character, at least zero.
        span_end: Exclusive offset of the end, strictly greater than `span_start`.
        facet: Facet label the passage was selected for, or `None` when it was selected for none.
    """

    source_id: SourceId
    snapshot_id: SourceId
    version: RecordVersion
    span_start: int
    span_end: int
    facet: str | None

    def __post_init__(self) -> None:
        """Refuse a candidate that cannot be a citation, so no malformed key enters a scope.

        Args:
            None; the fields are read from the value being constructed.

        Raises:
            ValueError: If a source or snapshot identifier is blank, if the version is not a
                positive integer, if an offset is not a non-negative integer, if the span is empty
                or inverted, or if the facet is present but blank.
        """
        if not self.source_id.strip():
            raise ValueError("a citation candidate names the source record it belongs to")
        if not self.snapshot_id.strip():
            raise ValueError("a citation candidate names the snapshot it addresses")
        if not _is_pinned_version(self.version):
            raise ValueError("a citation candidate pins a positive snapshot version")
        if not _is_offset(self.span_start) or not _is_offset(self.span_end):
            raise ValueError("a citation candidate states non-negative integer span offsets")
        if self.span_start >= self.span_end:
            raise ValueError(
                "a citation candidate satisfies span_start < span_end with an exclusive end; an "
                "empty span addresses no passage and no passage can support it (LKRES §3, §7)."
            )
        if self.facet is not None and not self.facet.strip():
            raise ValueError(
                "a citation candidate states a non-blank facet label or none; a blank label would "
                "claim a facet the manifest never selected (LKRES §3)."
            )


@dataclass(frozen=True, slots=True)
class InferenceScope:
    """The frozen allowlist one inference call may select from, in a deterministic order.

    Every collection is canonical: requirements are sorted by `(requirement_id, version)`, objective
    identifiers by identifier, citation candidates by `(source_id, snapshot_id, version, span_start,
    span_end, facet)` with `None` ordered before any label, and excluded sources by identifier. Two
    callers that supply the same records in another order therefore hold equal scopes, and a test
    that compares two runs compares the allowlists rather than the caller's iteration order.

    Attributes:
        requirement_scopes: Each pinned requirement once, with the skills and prerequisites a
            proposal may name for it.
        objective_ids: Approved objective identifiers the caller selected, each once, sorted.
        citation_candidates: Authorised candidates each once, sorted; none names an excluded source.
        excluded_source_ids: Sources the learner deselected, each once, sorted. A candidate from one
            is never admitted, so revoked material stays out of new inference (LKRES §6).
    """

    requirement_scopes: tuple[RequirementScope, ...]
    objective_ids: tuple[ObjectiveId, ...]
    citation_candidates: tuple[CitationScope, ...]
    excluded_source_ids: tuple[SourceId, ...]

    def __post_init__(self) -> None:
        """Prove the scope holds canonical, unique keys and no excluded citation candidate.

        Raises:
            ValueError: If a collection is unsorted or repeated, if an identifier is blank, or if a
                citation candidate names an excluded source. Each would make two equal allowlists
                compare unequal or let a deselected source stay selectable.
        """
        _require_canonical_scopes(self.requirement_scopes)
        _require_canonical_labels(self.objective_ids, field="objective_ids")
        _require_canonical_citations(self.citation_candidates)
        _require_canonical_labels(self.excluded_source_ids, field="excluded_source_ids")
        # Canonical order is checked before the overlap so a caller sees the ordering defect first;
        # an excluded source that is still a candidate is the more dangerous of the two.
        excluded = set(self.excluded_source_ids)
        still_listed = sorted(
            candidate.source_id
            for candidate in self.citation_candidates
            if candidate.source_id in excluded
        )
        if still_listed:
            raise ValueError(
                "an inference scope never lists a citation from an excluded source; LKRES §6 keeps "
                "an explicitly deselected source out of new retrieval and new inference."
            )

    def permits_requirement(self, requirement_id: str, version: int) -> bool:
        """Report whether one requirement is in scope at exactly this record version.

        Args:
            requirement_id: `requirement:<uuid7>` identifier a proposal names.
            version: Record version the proposal claims; `True` and `False` are not versions.

        Returns:
            True only when the scope holds that identifier at exactly that positive version. An
            unknown identifier, another version, a zero or negative version and a boolean all answer
            False rather than raising, because an out-of-scope key is an ordinary refusal.
        """
        return self._scope_for(requirement_id, version) is not None

    def permits_skill(self, requirement_id: str, version: int, skill_id: str) -> bool:
        """Report whether one reviewed mapping permits a skill for a requirement at a version.

        Args:
            requirement_id: `requirement:<uuid7>` identifier a proposal names.
            version: Record version the proposal claims.
            skill_id: Canonical `skill:<slug>` identifier the proposal names.

        Returns:
            True only when the requirement is in scope at that version and the skill is one of its
            reviewed mapped skills, compared as an exact identifier. A label, an abbreviation, a
            substring, another requirement's skill and a skill no record maps all answer False.
        """
        scope = self._scope_for(requirement_id, version)
        if scope is None:
            return False
        return skill_id in scope.skill_ids

    def permits_prerequisite(self, skill_id: str) -> bool:
        """Report whether one reviewed prerequisite is in scope for any pinned requirement.

        Args:
            skill_id: Canonical `skill:<slug>` identifier a proposal names as a prerequisite.

        Returns:
            True only when the pinned reviewed graph states the skill as a prerequisite of a skill
            some requirement scope maps. The question is not scoped to one requirement because a
            prerequisite is a property of the reviewed graph, and every scope that pulled the same
            edge in states the same reviewed identifier (plan §3 "Skill and citation stability").
        """
        if not skill_id.strip():
            return False
        return any(skill_id in scope.prerequisite_skill_ids for scope in self.requirement_scopes)

    def permits_citation(self, client: CitationScope) -> bool:
        """Report whether one citation key is exactly a supplied, non-excluded candidate.

        Args:
            client: Candidate a citation proposal names. It carries identifiers and offsets only,
                so no source text is read or compared.

        Returns:
            True only when every field — source, snapshot, version, both offsets and the facet —
            equals a supplied candidate and the candidate's source is not excluded. A re-versioned,
            re-spanned, re-faceted or re-snapshotted key is another key, never a near match.
        """
        if client.source_id in self.excluded_source_ids:
            return False
        return any(candidate == client for candidate in self.citation_candidates)

    def _scope_for(self, requirement_id: str, version: int) -> RequirementScope | None:
        """Return the scope pinned for one exact requirement key.

        Args:
            requirement_id: `requirement:<uuid7>` identifier a proposal names.
            version: Record version the proposal claims.

        Returns:
            The scope holding exactly that identifier and version, or `None` when the key is blank,
            not a positive integer, or simply not in this scope.
        """
        if not requirement_id.strip() or not _is_pinned_version(version):
            return None
        for scope in self.requirement_scopes:
            if scope.requirement_id == requirement_id and scope.requirement_version == version:
                return scope
        return None


def build_inference_scope(
    *,
    requirements: Sequence[Requirement | PinnedRequirement],
    claims: Sequence[CompetencyClaim] = (),
    citation_candidates: Sequence[CitationScope] = (),
    objective_ids: Sequence[str] = (),
    excluded_source_ids: Sequence[str] = (),
    graph: KnowledgeGraph | None = None,
) -> InferenceScope:
    """Build one deterministic allowlist from reviewed records and exact source versions.

    Args:
        requirements: Requirement records to publish. A bare `Requirement` is pinned at version 1;
            a pinned finding (`gap_analysis.RequirementFinding`) supplies its own version through
            the `PinnedRequirement` shape. The same identifier and version twice is one requirement
            when the content matches and a refusal when it does not.
        claims: Candidate claims the caller holds. They are accepted so every stage can be given one
            value and are deliberately not consulted: a claim is an assertion, never a reviewed
            mapping, so it can inform ordering later but cannot widen this allowlist.
        citation_candidates: Authorised citation keys. Each is copied into the scope in canonical
            order; one naming an excluded source is removed rather than permitted.
        objective_ids: Approved objective identifiers the caller selected, each once.
        excluded_source_ids: Sources the learner deselected; no candidate from one is admitted.
        graph: Reviewed prerequisite graph the pinned skills are read against. `None` admits no
            prerequisite; a graph that is not accepted is refused rather than narrowed.

    Returns:
        The frozen scope, with every collection in its documented deterministic order.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a requirement identifier is blank, a
            requirement version is not a positive integer, the same requirement key is supplied with
            different content, an objective, source or skill identifier is blank, or the graph is
            not reviewed and accepted. The message names the rule and an application identifier and
            never quotes source text or a claim's wording.
    """
    # A prerequisite graph that review has not accepted could admit a dependency no reviewer
    # decided, so it is refused whole rather than contributing part of its edges (IDD §3.5).
    if graph is not None and not graph.accepted():
        raise _invalid(
            "the inference scope reads prerequisites only from a reviewed, accepted graph; a "
            "document still awaiting review cannot widen the allowlist a proposal selects from."
        )
    scope_by_key: dict[tuple[str, int], RequirementScope] = {}
    # `claims` is deliberately not read below: a claim is the learner's or a document's assertion,
    # not a reviewed mapping, so no claim can add a requirement, a skill, a prerequisite or a
    # citation to the allowlist this function publishes.
    for item in requirements:
        requirement, version = _pinned_record(item)
        requirement_scope = _requirement_scope(requirement, version, graph)
        key = (requirement_scope.requirement_id, requirement_scope.requirement_version)
        pinned = scope_by_key.get(key)
        # An identical repeat is the same requirement; a different value under one exact key would
        # leave a reader unable to tell which mapping the run actually offered the model.
        if pinned is not None and pinned != requirement_scope:
            raise _invalid(
                f"requirement {requirement_scope.requirement_id} is supplied twice at version "
                f"{requirement_scope.requirement_version} with different content; one exact key "
                "names one reviewed record version, so the contradiction is refused."
            )
        scope_by_key[key] = requirement_scope
    excluded = _ordered_labels(excluded_source_ids, field="excluded source identifier")
    excluded_set = frozenset(excluded)
    # Exclusions are applied before ordering: a candidate from a deselected source is not offered
    # to a proposal at all, and the scope still records the exclusion that removed it (LKRES §6).
    candidates = {
        candidate for candidate in citation_candidates if candidate.source_id not in excluded_set
    }
    return InferenceScope(
        requirement_scopes=tuple(scope_by_key[key] for key in sorted(scope_by_key)),
        objective_ids=_ordered_labels(objective_ids, field="objective identifier"),
        citation_candidates=tuple(sorted(candidates, key=_citation_sort_key)),
        excluded_source_ids=excluded,
    )


def _pinned_record(item: Requirement | PinnedRequirement) -> tuple[Requirement, int]:
    """Return the requirement record and the record version a scope pins it at.

    Args:
        item: A validated `Requirement`, or a pinned finding satisfying `PinnedRequirement`.

    Returns:
        The requirement record plus the version to pin. A bare record pins version 1, because a
        `Requirement` carries no version of its own; a finding supplies the version it read.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the requirement identifier is blank or
            the supplied version is not a positive integer. A boolean is refused as well, because
            `True == 1` would otherwise be read as a version.
    """
    if isinstance(item, Requirement):
        requirement = item
        version: object = FIRST_RECORD_VERSION
    else:
        requirement = item.requirement
        version = item.version
    if not requirement.id.strip():
        raise _invalid(
            "an inference scope is keyed by requirement identifier; a blank identifier would name "
            "the record no proposal could resolve."
        )
    return requirement, _checked_version(version, requirement_id=requirement.id)


def _requirement_scope(
    requirement: Requirement, version: int, graph: KnowledgeGraph | None
) -> RequirementScope:
    """Compose one requirement's scope from its reviewed mapping and the pinned graph.

    Args:
        requirement: Validated requirement record; only its reviewed fields are read.
        version: Record version the caller pinned, already checked positive.
        graph: Reviewed prerequisite graph, or `None` when no prerequisite is admitted.

    Returns:
        The requirement scope, with canonical skill and prerequisite lists.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a mapped or prerequisite identifier
            is blank, which no reviewed record can carry.
    """
    skill_ids = _ordered_labels(
        requirement.mapped_skill_ids,
        field=f"reviewed mapped skill of requirement {requirement.id}",
    )
    prerequisites: set[str] = set()
    if graph is not None:
        # Only the mapped skills are asked; the graph has no say about which requirement exists,
        # and an edge between two other nodes never reaches this scope.
        for skill_id in skill_ids:
            prerequisites.update(graph.prerequisites_of(skill_id))
    return RequirementScope(
        requirement_id=requirement.id,
        requirement_version=version,
        skill_ids=skill_ids,
        prerequisite_skill_ids=_ordered_labels(
            tuple(prerequisites),
            field=f"reviewed prerequisite of requirement {requirement.id}",
        ),
        basis=requirement.basis,
        priority=requirement.priority,
    )


def _citation_sort_key(
    candidate: CitationScope,
) -> tuple[str, str, int, int, int, bool, str]:
    """Return the documented total order key of one citation candidate.

    `facet` is optional, and Python cannot compare `None` with a string, so the key orders a
    missing facet before any label and compares labels as text. That keeps the order total,
    deterministic and independent of the input order without inventing a label for "none".

    Args:
        candidate: Citation candidate to key.

    Returns:
        Source identifier, snapshot identifier, version, start, end, whether a facet is present and
        the facet text (empty when absent).
    """
    facet = candidate.facet
    return (
        candidate.source_id,
        candidate.snapshot_id,
        candidate.version,
        candidate.span_start,
        candidate.span_end,
        facet is not None,
        facet if facet is not None else "",
    )


def _is_pinned_version(value: object) -> bool:
    """Report whether one supplied value is a record version this scope can key on.

    Args:
        value: Candidate version, typed `object` because a decoded record or a caller's argument
            need not respect the annotation that documents it.

    Returns:
        True only for an integer at least 1 that is not a `bool`, since `True` compares equal to 1
        and must not be read as "version one".
    """
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _is_offset(value: object) -> bool:
    """Report whether one span offset is a non-negative integer code-point index.

    Args:
        value: Candidate offset, typed `object` for the same reason as `_is_pinned_version`.

    Returns:
        True for an integer at least zero that is not a `bool`.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _checked_version(value: object, *, requirement_id: str) -> int:
    """Return one requirement's pinned version, or refuse it with the typed document failure.

    Args:
        value: Version the caller supplied for `requirement_id`.
        requirement_id: Identifier used in the refusal so it names the record and no payload text.

    Returns:
        The version, when it is a positive integer that is not a `bool`.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` for a zero, negative, boolean or
            non-integer version. A version never means "latest", so an unusable pin is refused, not
            defaulted.
    """
    if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
        return value
    raise _invalid(
        f"requirement {requirement_id} must pin a positive record version; a scope never resolves "
        "'latest' and a missing or zero pin cannot name a reviewed record version."
    )


def _ordered_labels(values: Sequence[str], *, field: str) -> tuple[str, ...]:
    """Return one identifier collection deduplicated and sorted, refusing a blank identifier.

    Args:
        values: Identifiers a caller or a record supplied, in any order and possibly repeated.
        field: Collection name used in the refusal text.

    Returns:
        The distinct identifiers in ascending order, so the same set always produces the same tuple.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when one identifier is blank; a blank key
            could never match a reviewed record and would make the allowlist ambiguous.
    """
    seen: set[str] = set()
    for value in values:
        if not value.strip():
            raise _invalid(
                f"the inference scope refuses a blank {field}; every key in the allowlist must "
                "name a reviewed record an exact lookup can find."
            )
        seen.add(value)
    return tuple(sorted(seen))


def _require_canonical_skills(values: tuple[str, ...], *, field: str, requirement_id: str) -> None:
    """Require one requirement's skill list to be sorted, deduplicated and non-blank.

    Args:
        values: Skill identifiers the scope holds for one requirement.
        field: Field name used in the refusal text.
        requirement_id: Requirement the list belongs to, named in the refusal.

    Raises:
        ValueError: If an identifier is blank, or if the list is not exactly its own sorted,
            distinct form. A non-canonical list would let two equal allowlists compare unequal.
    """
    if any(not value.strip() for value in values):
        raise ValueError(
            f"a requirement scope lists no blank {field}; requirement {requirement_id} carries one"
        )
    if values != tuple(sorted(set(values))):
        raise ValueError(
            f"the {field} of requirement {requirement_id} are sorted by canonical identifier and "
            "listed once, so the same reviewed mapping always produces the same scope."
        )


def _require_canonical_labels(values: tuple[str, ...], *, field: str) -> None:
    """Require one top-level identifier collection to be sorted, distinct and non-blank.

    Args:
        values: Identifiers the scope holds in `field`.
        field: Field name used in the refusal text.

    Raises:
        ValueError: If an identifier is blank, or if the tuple is not its own sorted distinct form.
    """
    if any(not value.strip() for value in values):
        raise ValueError(f"an inference scope lists no blank identifier in {field}")
    if values != tuple(sorted(set(values))):
        raise ValueError(
            f"the {field} of an inference scope are sorted by identifier and listed once, so the "
            "same input in any order produces an equal scope."
        )


def _require_canonical_scopes(scopes: tuple[RequirementScope, ...]) -> None:
    """Require the requirement scopes to be sorted by identifier and version, with unique keys.

    Args:
        scopes: Requirement scopes the value holds.

    Raises:
        ValueError: If two scopes share one exact key, or if the order is not the documented one.
    """
    keys = [(scope.requirement_id, scope.requirement_version) for scope in scopes]
    if len(set(keys)) != len(keys):
        raise ValueError(
            "an inference scope holds one scope per requirement identifier and version; a repeated "
            "key would state two allowlists for one pinned record."
        )
    if keys != sorted(keys):
        raise ValueError(
            "the requirement scopes of an inference scope are sorted by requirement identifier "
            "then version, so the same input in any order produces an equal scope."
        )


def _require_canonical_citations(candidates: tuple[CitationScope, ...]) -> None:
    """Require the citation candidates to be unique and in the documented total order.

    Args:
        candidates: Citation candidates the value holds.

    Raises:
        ValueError: If one candidate is repeated, or if the order is not the documented one.
    """
    if len(set(candidates)) != len(candidates):
        raise ValueError(
            "an inference scope lists each citation candidate once; a repeated key would offer one "
            "passage twice for the same facet (LKRES §3)."
        )
    order = [_citation_sort_key(candidate) for candidate in candidates]
    if order != sorted(order):
        raise ValueError(
            "the citation candidates of an inference scope are sorted by source, snapshot, "
            "version, span and facet, so the same input in any order produces an equal scope."
        )


def _invalid(message: str) -> ContractValidationError:
    """Build one typed refusal of a scope input that no reviewed record could support.

    Args:
        message: Safe text naming the rule and an application identifier. It never quotes source
            text, a claim's scope or a requirement's wording, so it can be logged and shown.

    Returns:
        The typed document failure, ready to raise.
    """
    return ContractValidationError(ErrorCode.INVALID_DOCUMENT, message)
