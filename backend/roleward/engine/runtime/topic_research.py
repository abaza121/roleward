"""Bound one fixture topic research run: canonical lookup first, then review-only proposals.

Engine Spec section 4.2 gives the researcher the inputs "missing skill, version, budget" and the
outputs "retrieved source metadata, source spans, unresolved topics; no fabricated links", and it
gives the extractor "approved public sources" in and "proposed canonical entities and edges; no
private data" out. This module is those two operations (`research_topic` and `extract_knowledge`)
over the seams I1 has already frozen: `KnowledgeCatalog` and `resolve_entity` for canonical lookup,
`TopicAcquisition` and its fixture adapter for public passages, and the D-06 error model for a
refusal. Registering the operations on the facade is I1.25; nothing here builds a store, a gateway
or a transport.

Lookup before research
----------------------
IDD section 4.1 seeds demand-driven growth with "retrieve existing nodes and aliases first" and
"research only what is missing, stale or disputed", and IDD section 3.5 step 2 puts canonical lookup
ahead of any new entity. The order is therefore fixed and observable: every requested topic is
resolved against the reviewed catalog before an acquisition request exists.

* An unambiguous reviewed surface is `reused`: the result carries the stable canonical identifier,
  kind, review status and the claim the surface matched, and **no acquisition runs for it**, even
  when the frozen corpus would answer the same label.
* A surface more than one entry claims, or one entry claims in more than one sense, is `deferred`:
  the resolution's shortlist and rationale travel with the outcome and the topic is not researched,
  because choosing between the owners is a review act and not a lookup (IDD section 3.5 step 3,
  T06).
* Only an unknown (`new`) surface reaches the acquisition port, and only its public query fields
  do. The catalog is read, never written: a research run appends no entry, no alias and no version.

A run is one bounded batch
--------------------------
Engine Spec section 4.4 and LKRES section 9 fix the research budget, and the port enforces it.
Every topic that still needs sources is collected first and answered by **one** `TopicAcquisition`
call, so the run really is one batch rather than one unbounded call per topic. The topic cap is
applied here, before the port: the first `MAX_TOPICS_PER_RUN` topics that need research are sent and
every further one is reported as `budget_exhausted` rather than dropped, so a caller sees the
residual unknown the Engine Spec asks to be reported instead of a quietly shorter run. A topic that
submits more than `MAX_QUERIES_PER_TOPIC` queries, or queries that disagree on their source limit,
is refused whole with the same reason: running the first three would be the silent narrowing the
Engine Spec forbids.

Unresolved stays visible
------------------------
A topic that cannot be answered is an explicit outcome with a closed reason, and never a shorter,
older or invented passage:

* `private_query` — the label or a query field carried private or unpublished text. The refusal
  comes from the port's own policy rule before anything is sent, and a label that may not be
  published is reported under `withheld_label`, so the rejected text is never echoed into a
  result, an error or a log (LK-06).
* `invalid_query`, `budget_exhausted` and `malformed_record` — the port's own typed refusals, mapped
  to this module's closed vocabulary.
* `no_permitted_source` and `no_permitted_excerpt` — nothing matched, or only records that may not
  show text. The metadata-only records are kept in the outcome as partial metadata with
  `excerpt=None`, which is LK-03's "no fake excerpt; missing coverage shown".
* `ambiguous_canonical` and `split_canonical` — the deferral above.
* `adapter_failure` — the acquisition adapter could not answer. The reviewed knowledge already in
  the catalog is untouched and the topic stays unresolved, which is LKRES section 9's recoverable
  `limited` behaviour for a search failure.

Proposals are review-only
-------------------------
`extract_knowledge` turns the permitted passages of a researched topic into typed
`KnowledgeProposal` values: one candidate entity (skill or concept, as the request named it), one
applicability statement and, when a passage actually states one, a definition. Every proposal
carries a `PassageSpan` — the exact pinned passage, its half-open code-point offsets, the exact
quoted text, and the source title, canonical https locator, version and retrieval date — so a
reviewer can check the quote against the version it came from. A definition proposal exists only
when the source itself says the label "is", "means" or "refers to" something, and the type re-proves
that rule; nothing here writes a definition in the engine's own words. Proposals are
`KnowledgeStatus.PROPOSED`, the catalog is not written and no identifier is minted: accepting a
proposal, merging it or minting a canonical ID stays a reviewed write (ADR-004 D-04).

Deterministic, offline and text-free
------------------------------------
Nothing here reads a clock, opens a socket, calls a model or keeps state between calls, and the
suite's network guard stays in force. Outcomes are ordered by casefolded topic label, proposals by
topic, kind, `passage_order_key`, then offsets, so the same inputs produce equal results. No error
carries a label, a query term, a title, an excerpt or a locator: refusals travel as a closed reason
and, where the port stated them, the allowlisted `field` and `limit`.

What this module deliberately does not do: it does not filter passages by a technology version (the
pinned `version` of each passage is carried so I1.22 and the library can judge applicability), it
does not evaluate authority or freshness (LKRES section 4.1), it does not build a source pack
(LKRES section 5) and it does not register the two operations (I1.25).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.ports.knowledge_catalog import KnowledgeCatalog
from roleward.engine.ports.store import InvalidDocumentFailure
from roleward.engine.ports.topic_research import (
    MAX_QUERIES_PER_TOPIC,
    MAX_TOPIC_LABEL_CHARS,
    MAX_TOPICS_PER_RUN,
    PRIVATE_QUERY_MESSAGE,
    PublicTopicQuery,
    TopicAcquisition,
    TopicDomain,
    TopicPassage,
    TopicRefusal,
    TopicResearchError,
    TopicResearchRequest,
    TopicResearchResult,
    TopicResearchUsage,
    TopicStatus,
    build_public_query,
    normalise_topic_label,
    passage_order_key,
)
from roleward.engine.runtime.entity_resolver import (
    EntityResolution,
    ResolutionCandidate,
    ResolutionOutcome,
    resolve_entity,
)
from roleward.engine.runtime.errors import BudgetFailure, ProviderFailure, ValidationFailure

#: Facade operation name of the researcher (Engine Spec section 4.2).
RESEARCH_TOPIC: Final[str] = "research_topic"

#: Facade operation name of the extractor (Engine Spec section 4.2).
EXTRACT_KNOWLEDGE: Final[str] = "extract_knowledge"

#: Prefix of the placeholder an outcome reports when the requested label may not be published.
#:
#: LK-06 refuses private content "prior to external search", and the same rule has to hold for the
#: result: a CV sentence pasted into the topic field must not come back in a payload, an error or a
#: log line. The refusal's closed reason says what happened; `withheld_label` appends the request
#: position so two refused labels in one run stay distinct and each topic is still answered once.
WITHHELD_TOPIC_LABEL: Final[str] = "(withheld private topic)"

#: Safe text an empty or duplicated request carries; it never names a topic.
INVALID_REQUEST_MESSAGE: Final[str] = (
    "a research run needs at least one requested topic, and each topic must appear once with its "
    "own requested kind, so the run is refused before any lookup or acquisition"
)

#: Safe text a topic that spends more than its query budget carries.
QUERY_BUDGET_MESSAGE: Final[str] = (
    "the topic submits more public queries than the research budget allows, so it stays unresolved "
    "instead of being answered from a silently shortened query set"
)

#: Safe text a topic whose queries disagree on their source limit carries.
QUERY_LIMIT_MESSAGE: Final[str] = (
    "the topic's public queries disagree on how many sources it may pin, so one topic would have "
    "two different result budgets and the topic is refused"
)

#: Safe text a query that names another topic carries.
QUERY_TOPIC_MESSAGE: Final[str] = (
    "a theme query must be about the topic it is filed under, so the query set is refused rather "
    "than filed under a label it does not belong to"
)

#: Sentence ends a passage is split on, without consuming the sentence's own text.
SENTENCE_BREAK: Final[re.Pattern[str]] = re.compile(r"(?<=[.!?])\s+|\n\s*")

#: Definitional predicates a sentence has to carry after the label to state a definition.
#:
#: The list is deliberately short and assertive: an "is not", "supports" or "runs" sentence is a
#: statement about the topic, not a statement of what the topic means, so it never becomes a
#: definition proposal.
DEFINITION_CUES: Final[tuple[str, ...]] = (
    " is defined as ",
    " is ",
    " are ",
    " means ",
    " refers to ",
)

#: Declaration order of the closed domain vocabulary, for deterministic applicability ordering.
DOMAIN_ORDER: Final[Mapping[TopicDomain, int]] = MappingProxyType(
    {domain: index for index, domain in enumerate(TopicDomain)}
)


class ProposalKind(StrEnum):
    """What one review-only proposal asserts about a topic (Engine Spec section 4.2).

    The four members are the facets a permitted passage can support without a model: the candidate
    entity itself, where it applies, and — only when the passage says so — what it means. There is
    no member for a relation, because Engine Spec section 4.2 `extract_knowledge` may propose
    entities and edges and this fixture extractor has no evidence for an edge: a relation needs two
    reviewed endpoints and a stated basis, which belongs to I1.14's validator and a reviewed change
    set, not to a passage.

    Attributes:
        SKILL_CANDIDATE: The researched topic may deserve a canonical skill entry, and this passage
            is the material a reviewer reads first.
        CONCEPT_CANDIDATE: The same, for a topic the request named as a concept.
        APPLICABILITY: The public domain and matched public terms the passage was found under, so a
            reviewer sees where the topic was looked for.
        DEFINITION: The passage states what the label means, quoted exactly. The span's text is the
            assertion; the engine writes no definition of its own.
    """

    SKILL_CANDIDATE = "skill_candidate"
    CONCEPT_CANDIDATE = "concept_candidate"
    APPLICABILITY = "applicability"
    DEFINITION = "definition"


#: Presentation order of the proposal kinds inside one topic, so a result is reproducible.
PROPOSAL_ORDER: Final[Mapping[ProposalKind, int]] = MappingProxyType(
    {
        ProposalKind.SKILL_CANDIDATE: 0,
        ProposalKind.CONCEPT_CANDIDATE: 1,
        ProposalKind.APPLICABILITY: 2,
        ProposalKind.DEFINITION: 3,
    }
)


class CandidateKind(StrEnum):
    """Which canonical entity kind a request is missing (Engine Spec section 4.2 input).

    The request states the kind it is missing — a gap analysis knows whether it looked for a skill
    or a concept — so the extractor never has to guess a kind from prose. The proposal still only
    proposes it: review decides whether the entity becomes canonical, and IDD section 3.2 keeps the
    kind a property of the reviewed entry.

    Attributes:
        SKILL: A practice or technique the seed would file as `skill:`.
        CONCEPT: A principle or idea the seed would file as `concept:`.
    """

    SKILL = "skill"
    CONCEPT = "concept"

    @property
    def candidate_proposal(self) -> ProposalKind:
        """Return the candidate proposal kind this requested kind yields.

        Returns:
            `ProposalKind.SKILL_CANDIDATE` for `SKILL` and `ProposalKind.CONCEPT_CANDIDATE` for
            `CONCEPT`.
        """
        return (
            ProposalKind.SKILL_CANDIDATE
            if self is CandidateKind.SKILL
            else ProposalKind.CONCEPT_CANDIDATE
        )


class TopicOutcomeKind(StrEnum):
    """What one requested topic yielded (Engine Spec section 4.2; LK-03).

    Attributes:
        REUSED: The reviewed catalog already names the topic; the outcome carries the resolution and
            no acquisition ran.
        DEFERRED: The reviewed catalog names the surface more than once, or in more than one sense,
            so review has to decide and no acquisition ran.
        PROPOSED: At least one permitted passage with an exact excerpt was pinned, and extraction
            can propose knowledge from it.
        LIMITED: Sources matched but none may show an excerpt, so their metadata is reported and no
            proposal is possible (LK-03).
        UNRESOLVED: Nothing usable was obtained; the outcome states the reason and any partial
            metadata.
    """

    REUSED = "reused"
    DEFERRED = "deferred"
    PROPOSED = "proposed"
    LIMITED = "limited"
    UNRESOLVED = "unresolved"

    @property
    def resolved(self) -> bool:
        """Report whether the topic reached an answer without needing follow-up.

        Returns:
            True only for `REUSED` and `PROPOSED`. `DEFERRED`, `LIMITED` and `UNRESOLVED` all keep
            the topic visible as something a reviewer or a retry still has to handle.
        """
        return self in (TopicOutcomeKind.REUSED, TopicOutcomeKind.PROPOSED)


class TopicUnresolvedReason(StrEnum):
    """Closed reason a topic is not `reused` or `proposed` (plan I1.21 acceptance).

    Every member means "no proposal; report the topic as unresolved", so a caller can handle them
    alike and use the member only to explain why. The vocabulary is closed because each member maps
    to a decision this module is allowed to make and to text that quotes no source, query or label.

    Attributes:
        AMBIGUOUS_CANONICAL: More than one reviewed entry claims the matched surface (I1.13's
            `ambiguous`). Choosing one is a review act.
        SPLIT_CANONICAL: One reviewed entry claims the matched surface in more than one sense, so it
            has to be split by sense rather than merged.
        PRIVATE_QUERY: The label or a query field carried private or unpublished text, refused
            before anything reached the port (LK-06).
        INVALID_QUERY: The public query or the label is not usable as submitted.
        BUDGET_EXHAUSTED: The run or the topic asked for more topics, queries, sources or excerpt
            bytes than the budget allows (Engine Spec section 4.4; LKRES section 9).
        MALFORMED_RECORD: An acquisition record could not be read whole.
        NO_PERMITTED_SOURCE: No permitted source covers the public topic (LKRES section 5).
        NO_PERMITTED_EXCERPT: Sources matched but neither their rights nor their access allow an
            excerpt (LK-03).
        ADAPTER_FAILURE: The acquisition adapter failed, so the topic stays unresolved and the
            catalog is left as it was (LK-10).
    """

    AMBIGUOUS_CANONICAL = "ambiguous_canonical"
    SPLIT_CANONICAL = "split_canonical"
    PRIVATE_QUERY = "private_query"
    INVALID_QUERY = "invalid_query"
    BUDGET_EXHAUSTED = "budget_exhausted"
    MALFORMED_RECORD = "malformed_record"
    NO_PERMITTED_SOURCE = "no_permitted_source"
    NO_PERMITTED_EXCERPT = "no_permitted_excerpt"
    ADAPTER_FAILURE = "adapter_failure"

    @property
    def message(self) -> str:
        """Return the safe sentence this reason reports.

        Returns:
            Engine-authored text that names the rule and quotes no label, query, title or excerpt,
            so it can be shown or logged unchanged.
        """
        return REASON_TEXT[self]


#: Safe text of each unresolved reason, kept beside the enum's members.
REASON_TEXT: Final[Mapping[TopicUnresolvedReason, str]] = MappingProxyType(
    {
        TopicUnresolvedReason.AMBIGUOUS_CANONICAL: (
            "more than one reviewed canonical entry claims this surface, so the choice is deferred "
            "to review instead of being made here"
        ),
        TopicUnresolvedReason.SPLIT_CANONICAL: (
            "one reviewed entry claims this surface in more than one sense, so it has to be split "
            "by sense before it can be used"
        ),
        TopicUnresolvedReason.PRIVATE_QUERY: (
            "the request carried private or unpublished text, so it was refused before anything "
            "reached the acquisition port"
        ),
        TopicUnresolvedReason.INVALID_QUERY: (
            "the public query is not usable as submitted, so no source was read for this topic"
        ),
        TopicUnresolvedReason.BUDGET_EXHAUSTED: (
            "the research budget was exhausted, so this topic stays uncovered rather than being "
            "narrowed silently"
        ),
        TopicUnresolvedReason.MALFORMED_RECORD: (
            "a source record could not be read whole, so no passage is reported for this topic"
        ),
        TopicUnresolvedReason.NO_PERMITTED_SOURCE: (
            "no permitted source covers this public topic, so nothing is reported for it"
        ),
        TopicUnresolvedReason.NO_PERMITTED_EXCERPT: (
            "the matching sources are inaccessible or metadata-only, so they are reported without "
            "an excerpt and the topic stays uncovered"
        ),
        TopicUnresolvedReason.ADAPTER_FAILURE: (
            "the acquisition adapter could not answer, so the knowledge already in the catalog is "
            "preserved and this topic stays unresolved"
        ),
    }
)

#: D-06 refusal each port refusal maps to, so no second vocabulary is invented.
REFUSAL_REASONS: Final[Mapping[TopicRefusal, TopicUnresolvedReason]] = MappingProxyType(
    {
        TopicRefusal.PRIVATE_QUERY: TopicUnresolvedReason.PRIVATE_QUERY,
        TopicRefusal.INVALID_QUERY: TopicUnresolvedReason.INVALID_QUERY,
        TopicRefusal.BUDGET_EXHAUSTED: TopicUnresolvedReason.BUDGET_EXHAUSTED,
        TopicRefusal.MALFORMED_RECORD: TopicUnresolvedReason.MALFORMED_RECORD,
    }
)


@dataclass(frozen=True, slots=True)
class RequestedTopic:
    """One topic a research run must answer: its public label, requested kind and public queries.

    The label and kind are engine-side request data; they are never part of a query. Only the
    payloads below become public queries, and only through the port's own `build_public_query`, so a
    field the port does not approve is refused there and cannot cross by being ignored.

    Attributes:
        topic: Public topic or skill label as the caller wrote it, for example `Python async tasks`.
            It is normalised for lookup and reporting, so `  Python   async tasks ` and
            `Python async tasks` are one request. A label that may not be published is refused as
            private before it is looked up.
        kind: Canonical kind the caller is missing (Engine Spec section 4.2 input). It only selects
            the candidate proposal's kind; nothing here mints or promotes an entity.
        queries: Public query payloads for this topic, each with only `PUBLIC_QUERY_FIELDS`. Empty
            means the topic itself is the query. More than `MAX_QUERIES_PER_TOPIC` payloads are a
            budget refusal for that topic, not a silent truncation.
    """

    topic: str
    kind: CandidateKind = CandidateKind.SKILL
    queries: tuple[Mapping[str, object], ...] = ()

    def __post_init__(self) -> None:
        """Prove the request holds the shapes this module documents.

        Raises:
            ValueError: If the topic is not text, the kind is not a `CandidateKind` member, the
                queries are not a tuple of mappings, or one payload is not a mapping. Each case is a
                caller defect, because the privacy rules are enforced later with the port's own
                refusal rather than by a constructor that could hide them.
        """
        if type(self.topic) is not str:
            raise ValueError("a requested topic needs a text label")
        if type(self.kind) is not CandidateKind:
            raise ValueError("a requested topic needs a CandidateKind member")
        if type(self.queries) is not tuple:
            raise ValueError("a requested topic carries its public queries as a tuple")
        for payload in self.queries:
            require_payload(payload)


@dataclass(frozen=True, slots=True)
class PassageSpan:
    """The exact span one proposal quotes from one pinned passage.

    The value mirrors the `SourceSpan` fields Engine Spec section 3.1 requires — the source version,
    the half-open offsets and the exact excerpt — so a reviewer can check the quote against the
    version it came from without reaching the adapter. Offsets are zero-based Unicode code points
    with an exclusive end, in the pinned excerpt, exactly as Engine Spec section 3.2 defines them.

    Attributes:
        passage: The pinned passage this span addresses, with its own title, locator, version,
            retrieval date, rights and access. A passage without an excerpt cannot be addressed,
            which is what keeps a proposal off metadata-only material.
        start: Inclusive start offset of the quote inside the passage's excerpt.
        end: Exclusive end offset of the quote inside the passage's excerpt.
        excerpt: The exact quoted text, proved below to equal `passage.excerpt[start:end]`.
    """

    passage: TopicPassage
    start: int
    end: int
    excerpt: str

    def __post_init__(self) -> None:
        """Prove the offsets address the exact quoted text of a permitted passage.

        Raises:
            ValueError: If the passage is not a `TopicPassage`, it carries no excerpt, either
                offset is not a plain integer, the range is not ordered inside the excerpt, the
                quote is blank, or the quoted text is not exactly the passage's own slice. Each case
                is a defect in this module, not a learner outcome.
        """
        if type(self.passage) is not TopicPassage:
            raise ValueError("a span needs a pinned TopicPassage")
        pinned = self.passage.excerpt
        if pinned is None:
            raise ValueError(
                "a span needs a permitted excerpt; a metadata-only or inaccessible passage may "
                "never carry a proposal"
            )
        if type(self.start) is not int or type(self.end) is not int:
            raise ValueError("a span's offsets are plain integers")
        if not 0 <= self.start < self.end <= len(pinned):
            raise ValueError(
                f"the span [{self.start}, {self.end}) is not an ordered range inside the "
                f"{len(pinned)}-code-point passage"
            )
        if not self.excerpt.strip():
            raise ValueError("a span must quote non-blank text")
        if self.excerpt != pinned[self.start : self.end]:
            raise ValueError(
                "the quoted text is not the passage's own slice, so the span would cite text the "
                "source did not produce"
            )

    @property
    def code_points(self) -> int:
        """Return the quoted length in Unicode code points.

        Returns:
            The number of code points the quote covers, which is `end - start` by construction.
        """
        return self.end - self.start

    @property
    def byte_length(self) -> int:
        """Return the quoted length in UTF-8 bytes.

        Returns:
            The byte count a citation byte budget is measured in; it exceeds `code_points` whenever
            the quote carries a multi-byte character.
        """
        return len(self.excerpt.encode("utf-8"))


@dataclass(frozen=True, slots=True)
class KnowledgeProposal:
    """One review-only assertion a permitted passage supports, with its exact citation.

    A proposal is not knowledge. It is a candidate a reviewer reads, and the catalog is untouched:
    the status is always `PROPOSED`, no identifier is minted and a definition is only ever the
    source's own sentence, quoted.

    Attributes:
        kind: Which facet the proposal asserts (Engine Spec section 4.2).
        label: Candidate label, the requested public topic label. It is normalised, printable and
            inside the port's label ceiling, so a proposal can never carry pasted private text.
        span: Exact citation: the pinned passage with its version and locator, the code-point
            offsets and the quoted text.
        domains: Distinct public domain hints the topic's queries carried, in the closed
            vocabulary's order. Empty when the caller left the domain open; it records where the
            topic was looked for and is never inferred from the passage.
        matched_terms: Casefolded public terms the passage matched, as the port reports them.
        status: Review lifecycle, always `PROPOSED`. Accepting a proposal is a reviewed write and
            not this module's job, so a value that is not `PROPOSED` is refused.
    """

    kind: ProposalKind
    label: str
    span: PassageSpan
    domains: tuple[TopicDomain, ...] = ()
    matched_terms: tuple[str, ...] = ()
    status: KnowledgeStatus = KnowledgeStatus.PROPOSED

    def __post_init__(self) -> None:
        """Prove the proposal is public, review-only and true to its kind.

        Raises:
            ValueError: If the kind or status is not its declared member, the label is not a public
                normalised label, the span is not a `PassageSpan`, the domains or matched terms are
                not in deterministic order, or a definition proposal's quote does not itself state a
                definition of the label. Each case is a defect in this module, and the last one is
                the invariant that keeps a definition from being claimed rather than quoted.
        """
        if type(self.kind) is not ProposalKind:
            raise ValueError("a proposal needs a ProposalKind member")
        if self.status is not KnowledgeStatus.PROPOSED:
            raise ValueError(
                "a proposal is review-only: accepting or rejecting it is a reviewed write, so only "
                "KnowledgeStatus.PROPOSED is valid here"
            )
        require_public_label(self.label)
        if type(self.span) is not PassageSpan:
            raise ValueError("a proposal needs a PassageSpan")
        require_domains(self.domains)
        require_terms(self.matched_terms)
        if self.kind is ProposalKind.DEFINITION and not states_definition(
            self.span.excerpt, normalise_topic_label(self.label).casefold()
        ):
            raise ValueError(
                "a definition proposal must quote a sentence that states what the label means; the "
                "engine never writes a definition the passage does not state"
            )


@dataclass(frozen=True, slots=True)
class TopicOutcome:
    """What one requested topic yielded, and why whenever it is not an answer.

    Attributes:
        topic: Public topic label the outcome is about. It is the normalised request label, or the
            placeholder `withheld_label` builds when the request label itself may not be published.
        outcome: Honest result of lookup-then-research (Engine Spec section 4.2).
        kind: Canonical kind the caller asked for, carried so extraction proposes the right
            candidate without guessing from prose.
        resolution: Canonical lookup result for the label, or `None` when the lookup never ran
            because the label was refused first. It is the reviewed evidence for a reuse or a
            deferral and is never rewritten here.
        passages: Pinned passages in `passage_order_key` order. They carry an excerpt only for a
            `PROPOSED` outcome; a `LIMITED` outcome keeps metadata-only passages as partial metadata
            and every other outcome carries none.
        domains: Distinct public domain hints of the topic's queries, in the closed vocabulary's
            order; empty when no query was built.
        reason: Closed reason the topic is not `reused` or `proposed`; `None` for both of those.
        refusal: The port's typed refusal behind a query or record outcome, when the reason came
            from the acquisition seam; `None` otherwise.
    """

    topic: str
    outcome: TopicOutcomeKind
    kind: CandidateKind
    resolution: EntityResolution | None = None
    passages: tuple[TopicPassage, ...] = ()
    domains: tuple[TopicDomain, ...] = ()
    reason: TopicUnresolvedReason | None = None
    refusal: TopicRefusal | None = None

    def __post_init__(self) -> None:
        """Prove the outcome states exactly what its kind allows.

        Raises:
            ValueError: If a field is not its declared type, the topic is not a public normalised
                label, the passages are out of order or carry an excerpt they may not, a resolved
                outcome states an unresolved reason, an unresolved one states none, the resolution
                does not match the kind, or the reason does not match the resolution's deferral.
                Each case is a defect in this module, not a learner outcome.
        """
        if type(self.outcome) is not TopicOutcomeKind:
            raise ValueError("a topic outcome needs a TopicOutcomeKind member")
        if type(self.kind) is not CandidateKind:
            raise ValueError("a topic outcome needs a CandidateKind member")
        require_public_label(self.topic)
        require_domains(self.domains)
        require_passages(self.passages)
        if self.resolution is not None and type(self.resolution) is not EntityResolution:
            raise ValueError("a topic outcome resolution must be an EntityResolution")
        if self.refusal is not None and type(self.refusal) is not TopicRefusal:
            raise ValueError("a topic outcome refusal must be a TopicRefusal member")
        if self.outcome.resolved and (self.reason is not None or self.refusal is not None):
            raise ValueError("a resolved topic outcome states no unresolved reason and no refusal")
        if not self.outcome.resolved and self.reason is None:
            raise ValueError("an outcome that is not resolved must state its reason")
        has_excerpt = any(passage.excerpt is not None for passage in self.passages)
        if self.outcome is TopicOutcomeKind.REUSED:
            require_resolution(self.resolution, ResolutionOutcome.REUSE)
            require_no_passages(self.passages)
        elif self.outcome is TopicOutcomeKind.DEFERRED:
            self._require_deferral()
        elif self.outcome is TopicOutcomeKind.PROPOSED:
            require_resolution(self.resolution, ResolutionOutcome.NEW)
            if not has_excerpt:
                raise ValueError("a proposed outcome needs at least one permitted excerpt")
        elif self.outcome is TopicOutcomeKind.LIMITED:
            require_resolution(self.resolution, ResolutionOutcome.NEW)
            if not self.passages or has_excerpt:
                raise ValueError(
                    "a limited outcome keeps the metadata of the sources that matched and no "
                    "excerpt, because none may be shown"
                )
            if self.reason is not TopicUnresolvedReason.NO_PERMITTED_EXCERPT:
                raise ValueError("a limited outcome states that no permitted excerpt exists")
            if self.refusal is not None:
                raise ValueError(
                    "a limited outcome reports sources that matched without an excerpt, so no "
                    "refusal stands behind it"
                )
        else:
            if has_excerpt:
                raise ValueError("an unresolved outcome must not carry an excerpt")
            if self.resolution is not None and self.resolution.outcome is not ResolutionOutcome.NEW:
                raise ValueError(
                    "an unresolved outcome either never reached the catalog or is an unknown topic"
                )

    def _require_deferral(self) -> None:
        """Prove a deferred outcome carries the deferral its resolution decided.

        Raises:
            ValueError: If the resolution is not a deferral, or the reason names a different
                deferral than the resolution's own outcome.
        """
        resolution = require_resolution(self.resolution, None)
        if resolution.outcome is ResolutionOutcome.AMBIGUOUS:
            expected = TopicUnresolvedReason.AMBIGUOUS_CANONICAL
        elif resolution.outcome is ResolutionOutcome.SPLIT:
            expected = TopicUnresolvedReason.SPLIT_CANONICAL
        else:
            raise ValueError("a deferred outcome needs an ambiguous or split resolution")
        if self.reason is not expected:
            raise ValueError("a deferred outcome's reason must match its resolution's outcome")
        require_no_passages(self.passages)

    @property
    def needs_review(self) -> bool:
        """Report whether the topic still needs a review or a retry.

        Returns:
            True for every outcome other than `reused` and `proposed`.
        """
        return not self.outcome.resolved

    @property
    def reused_claim(self) -> ResolutionCandidate | None:
        """Return the reviewed claim a reuse resolved to, or `None` for every other outcome.

        Returns:
            The single shortlist entry of a `reused` outcome — its canonical identifier, label,
            kind, domain and review status — or `None` when no approved knowledge was reused.
        """
        if self.outcome is not TopicOutcomeKind.REUSED or self.resolution is None:
            return None
        return self.resolution.shortlist[0]


@dataclass(frozen=True, slots=True)
class TopicResearchReport:
    """One research run: every requested topic's outcome, the catalog version and the usage.

    Attributes:
        catalog_version: Reviewed catalog version the run was resolved against, or `None` when the
            catalog held nothing. Every resolution in the report was made against it, so a proposal
            can be traced to one reviewed vocabulary.
        outcomes: One outcome per requested topic, ordered by casefolded topic label, so equal runs
            compare equal.
        usage: What the run consumed against the acquisition budget, or `None` when the adapter
            refused or failed without reporting usage. Unknown usage is never reported as zero
            (LKRES section 9), which is why it is optional rather than padded.
    """

    catalog_version: int | None
    outcomes: tuple[TopicOutcome, ...]
    usage: TopicResearchUsage | None

    def __post_init__(self) -> None:
        """Prove the report is ordered, distinct and consistent with the version it used.

        Raises:
            ValueError: If no topic was reported, a topic repeats, the outcomes are not in
                casefolded topic order, the catalog version is not a positive integer or `None`, a
                resolution disagrees with the report's version, or the usage claims more topics than
                were reported. Each case is a defect in this module.
        """
        if not self.outcomes:
            raise ValueError("a research report needs at least one topic")
        if self.catalog_version is not None and (
            type(self.catalog_version) is not int or self.catalog_version < 1
        ):
            raise ValueError("a research report's catalog version is a positive integer or None")
        keys = [outcome.topic.casefold() for outcome in self.outcomes]
        if len(set(keys)) != len(keys):
            raise ValueError("a research report must answer each topic once")
        if keys != sorted(keys):
            raise ValueError(
                "research outcomes must be ordered by casefolded topic label, so a run is "
                "reproducible"
            )
        for outcome in self.outcomes:
            resolution = outcome.resolution
            if resolution is not None and resolution.catalog_version != self.catalog_version:
                raise ValueError(
                    "every resolution of one run reads the catalog version the report names"
                )
        if self.usage is not None and self.usage.topics > len(self.outcomes):
            raise ValueError("usage cannot report more topics than the run was asked about")

    @property
    def unresolved(self) -> tuple[TopicOutcome, ...]:
        """Return the outcomes that still need review or a retry.

        Returns:
            The `deferred`, `limited` and `unresolved` outcomes, in report order.
        """
        return tuple(outcome for outcome in self.outcomes if outcome.needs_review)

    @property
    def reused(self) -> tuple[TopicOutcome, ...]:
        """Return the outcomes that reused approved canonical knowledge.

        Returns:
            The `reused` outcomes, in report order, so a caller can see which topics needed no
            research at all.
        """
        return tuple(
            outcome for outcome in self.outcomes if outcome.outcome is TopicOutcomeKind.REUSED
        )


@dataclass(frozen=True, slots=True)
class ExtractedTopic:
    """One research outcome together with the review-only proposals drawn from its passages.

    Attributes:
        outcome: The outcome the proposals were extracted from, unchanged, so an unresolved topic
            stays visible beside the proposals of the topics that were answered.
        proposals: Proposals in `proposal_order`, empty for every outcome other than `proposed`.
    """

    outcome: TopicOutcome
    proposals: tuple[KnowledgeProposal, ...] = ()

    def __post_init__(self) -> None:
        """Prove the proposals belong to this outcome and to its permitted passages.

        Raises:
            ValueError: If the outcome is not a `TopicOutcome`, proposals are attached to a topic
                that was not researched, a proposal's label is another topic's, a proposal's passage
                is not one of the outcome's passages, or the proposals are out of order. Each case
                is a defect in this module.
        """
        if type(self.outcome) is not TopicOutcome:
            raise ValueError("an extracted topic needs a TopicOutcome")
        if self.proposals and self.outcome.outcome is not TopicOutcomeKind.PROPOSED:
            raise ValueError(
                "only a proposed outcome carries proposals; an unresolved topic stays unresolved "
                "instead of being filled with material it does not have"
            )
        pinned = set(self.outcome.passages)
        for proposal in self.proposals:
            if type(proposal) is not KnowledgeProposal:
                raise ValueError("an extracted topic carries KnowledgeProposal values")
            if proposal.label != self.outcome.topic:
                raise ValueError("a proposal's label is the topic it was extracted for")
            if proposal.span.passage not in pinned:
                raise ValueError("a proposal must cite a passage of its own topic's outcome")
        if self.proposals != tuple(sorted(self.proposals, key=proposal_order)):
            raise ValueError(
                "proposals must be ordered by proposal_order, so a run is reproducible"
            )


@dataclass(frozen=True, slots=True)
class KnowledgeExtraction:
    """The review-only proposals of one research run, with every unresolved topic still visible.

    Attributes:
        catalog_version: Reviewed catalog version the run was resolved against, carried from the
            report so a proposal can be traced to one vocabulary.
        topics: One entry per researched topic, ordered by casefolded topic label.
        usage: What the research run consumed, or `None` when it was not reported; extraction reads
            nothing and consumes no budget of its own.
    """

    catalog_version: int | None
    topics: tuple[ExtractedTopic, ...]
    usage: TopicResearchUsage | None

    def __post_init__(self) -> None:
        """Prove the extraction is ordered, complete and traceable to one catalog version.

        Raises:
            ValueError: If no topic is present, a topic repeats, the topics are not in casefolded
                order, a topic's resolution disagrees with the catalog version, or the flattened
                proposals are not in `proposal_order`. Each case is a defect in this module.
        """
        if not self.topics:
            raise ValueError("an extraction needs at least one topic")
        keys = [topic.outcome.topic.casefold() for topic in self.topics]
        if len(set(keys)) != len(keys):
            raise ValueError("an extraction answers each topic once")
        if keys != sorted(keys):
            raise ValueError(
                "extracted topics must be ordered by casefolded topic label, so a run is "
                "reproducible"
            )
        for topic in self.topics:
            resolution = topic.outcome.resolution
            if resolution is not None and resolution.catalog_version != self.catalog_version:
                raise ValueError(
                    "every extraction of one run reads the catalog version the result names"
                )
        if self.proposals != tuple(sorted(self.proposals, key=proposal_order)):
            raise ValueError(
                "proposals must be ordered by proposal_order, so a run is reproducible"
            )

    @property
    def proposals(self) -> tuple[KnowledgeProposal, ...]:
        """Return every proposal of the run in deterministic order.

        Returns:
            The proposals of every topic, ordered by casefolded topic label and then by
            `proposal_order`.
        """
        return tuple(proposal for topic in self.topics for proposal in topic.proposals)

    @property
    def unresolved(self) -> tuple[TopicOutcome, ...]:
        """Return the outcomes that produced no proposal because they need review or a retry.

        Returns:
            The `deferred`, `limited` and `unresolved` outcomes, in topic order.
        """
        return tuple(topic.outcome for topic in self.topics if topic.outcome.needs_review)

    @property
    def reused(self) -> tuple[TopicOutcome, ...]:
        """Return the outcomes that reused approved canonical knowledge instead of proposing new.

        Returns:
            The `reused` outcomes, in topic order.
        """
        return tuple(
            topic.outcome
            for topic in self.topics
            if topic.outcome.outcome is TopicOutcomeKind.REUSED
        )


def research_topic(
    requested: Sequence[RequestedTopic],
    *,
    catalog: KnowledgeCatalog,
    acquisition: TopicAcquisition,
) -> TopicResearchReport:
    """Resolve one bounded run of topics against the catalog, then research only what is missing.

    Every requested topic is looked up first. A reviewed surface is reused or deferred with no
    acquisition at all; only an unknown, public-safe topic contributes public queries to the single
    `TopicAcquisition` call of the run. The run never exceeds the topic, query, source or excerpt
    budgets, and every topic that could not be answered is reported with its closed reason.

    Args:
        requested: Topics this run must answer, in the caller's order. At most
            `MAX_TOPICS_PER_RUN` of them may need research; each may carry at most
            `MAX_QUERIES_PER_TOPIC` public query payloads. A duplicate topic label is a request
            defect, because one topic has one requested kind.
        catalog: Read-only reviewed catalog. It is read through `resolve_entity` and never written.
        acquisition: Public passage seam. It is called at most once, with only the public queries of
            the topics that reached it.

    Returns:
        One outcome per requested topic in casefolded topic order, the catalog version the run was
        resolved against, and the usage the adapter reported (or `None` when it reported none).

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the request is empty, holds an entry that is not
            a `RequestedTopic`, or names one topic twice. The details name the field and never quote
            a label.
        InvalidDocumentFailure: If the stored catalog cannot be decoded as reviewed content. It is
            not turned into an unresolved topic, because a damaged catalog is a defect and not an
            absent source.
        ProviderFailure: If a collaborator fails in a way this run has no vocabulary for. The
            acquisition seam's own documented failures become unresolved outcomes instead; anything
            else is a defect the caller has to see.
    """
    wanted = tuple(requested)
    require_request(wanted)
    catalog_version = catalog.current_version()
    outcomes: list[TopicOutcome] = []
    pending: list[_PendingTopic] = []
    for position, item in enumerate(wanted, start=1):
        # A queued topic's outcome is produced by the acquisition call, so only an answered topic
        # contributes an outcome here; appending a placeholder would report the topic twice.
        answered = _lookup_then_queue(item, position, catalog, pending)
        if answered is not None:
            outcomes.append(answered)
    usage: TopicResearchUsage | None = TopicResearchUsage(
        topics=0, queries=0, sources=0, passage_bytes=0
    )
    if pending:
        usage = _acquire(pending, acquisition, outcomes)
    ordered = tuple(sorted(outcomes, key=lambda outcome: outcome.topic.casefold()))
    return TopicResearchReport(catalog_version=catalog_version, outcomes=ordered, usage=usage)


def extract_knowledge(report: TopicResearchReport, /) -> KnowledgeExtraction:
    """Turn one research report's permitted passages into review-only typed proposals.

    Nothing is written and nothing is decided: each researched topic yields a candidate entity, an
    applicability statement and, only where the passage states one, a definition, each with the
    exact pinned passage, version, locator and code-point span. Topics that were reused, deferred,
    limited or unresolved produce no proposals and stay in the result with their reason.

    Args:
        report: Report of one run, produced by `research_topic` over the same catalog.

    Returns:
        The proposals in deterministic order with every unresolved topic still visible.

    Raises:
        ValueError: If a proposal cannot be built from a passage, which the span, proposal and
            extraction types report as a defect rather than hiding.
    """
    return KnowledgeExtraction(
        catalog_version=report.catalog_version,
        topics=tuple(_extract_topic(outcome) for outcome in report.outcomes),
        usage=report.usage,
    )


def require_request(wanted: Sequence[RequestedTopic]) -> None:
    """Refuse a request this run cannot answer honestly.

    Args:
        wanted: Topics the caller submitted, in the caller's order.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the request is empty, holds an entry that is not
            a `RequestedTopic`, or names one casefolded topic label twice. A duplicate cannot be
            merged, because the two entries may ask for different candidate kinds, and answering
            one of them would drop the other silently.
    """
    if not wanted:
        raise _invalid_request()
    labels: set[str] = set()
    for item in wanted:
        if type(item) is not RequestedTopic:
            raise _invalid_request()
        key = normalise_topic_label(item.topic).casefold()
        if key in labels:
            raise _invalid_request()
        labels.add(key)


@dataclass(frozen=True, slots=True)
class _PendingTopic:
    """One unknown, public-safe topic waiting for the run's single acquisition call.

    Attributes:
        label: Normalised public topic label the outcome will report.
        kind: Canonical kind the caller asked for.
        queries: Validated public queries of this topic, at least one.
        resolution: The `new` resolution that sent the topic to acquisition.
    """

    label: str
    kind: CandidateKind
    queries: tuple[PublicTopicQuery, ...]
    resolution: EntityResolution


def _lookup_then_queue(
    item: RequestedTopic,
    position: int,
    catalog: KnowledgeCatalog,
    pending: list[_PendingTopic],
) -> TopicOutcome | None:
    """Answer one requested topic from the catalog, or queue it for the run's acquisition call.

    The order is fixed: publishable label, canonical lookup, reuse or deferral, then the query set.
    Only an unknown topic whose queries are public and inside the budget is appended to `pending`.

    Args:
        item: Topic the caller requested.
        position: One-based position of the request, used only for a withheld label placeholder.
        catalog: Read-only reviewed catalog the lookup reads.
        pending: Topics already waiting for acquisition; mutated when this topic joins them.

    Returns:
        The topic's outcome when the catalog answered it, or `None` when it was queued and the
        acquisition call will produce its outcome.
    """
    raw_label = item.topic
    label = normalise_topic_label(raw_label)
    # A label that may not be published is refused before the catalog is read, because a resolution
    # would echo the label back as its lookup key. The refusal keeps only the closed reason, and the
    # raw text is checked first: normalising a pasted sentence would collapse its line breaks and
    # turn content the port refuses into a label it would accept (LK-06).
    raw_refusal = private_shape_refusal(raw_label)
    if raw_refusal is not None:
        return refused_outcome(withheld_label(position), item.kind, raw_refusal)
    label_refusal = refused_label(label)
    if label_refusal is not None:
        return refused_outcome(withheld_label(position), item.kind, label_refusal)
    resolution = resolve_label(catalog, label)
    if resolution is None:
        return unresolved_outcome(label, item.kind, TopicUnresolvedReason.INVALID_QUERY)
    if resolution.outcome is ResolutionOutcome.REUSE:
        return TopicOutcome(
            topic=label,
            outcome=TopicOutcomeKind.REUSED,
            kind=item.kind,
            resolution=resolution,
        )
    # `EntityResolution.deferred` is true for `new` as well, because a new entity also needs
    # review; only ambiguity or a split however withholds the surface from research.
    if resolution.outcome in (ResolutionOutcome.AMBIGUOUS, ResolutionOutcome.SPLIT):
        return TopicOutcome(
            topic=label,
            outcome=TopicOutcomeKind.DEFERRED,
            kind=item.kind,
            resolution=resolution,
            reason=deferral_reason(resolution.outcome),
        )
    # Only an unknown surface is researched. The query set is built from the payloads through the
    # port's own factory, so a private field is refused here and never reaches an adapter.
    queries, query_refusal = topic_queries(label, item.queries)
    if query_refusal is not None:
        return refused_outcome(label, item.kind, query_refusal, resolution=resolution)
    if len(pending) >= MAX_TOPICS_PER_RUN:
        return unresolved_outcome(
            label, item.kind, TopicUnresolvedReason.BUDGET_EXHAUSTED, resolution=resolution
        )
    pending.append(
        _PendingTopic(label=label, kind=item.kind, queries=queries, resolution=resolution)
    )
    return None


def resolve_label(catalog: KnowledgeCatalog, label: str) -> EntityResolution | None:
    """Resolve one publishable label against the reviewed catalog.

    Args:
        catalog: Read-only reviewed catalog.
        label: Normalised public topic label.

    Returns:
        The resolution, or `None` when the resolver refuses the label as more than one bounded
        mention. The label already passed the port's public rule, so the only refusal left is the
        resolver's own token and character bound.

    Raises:
        InvalidDocumentFailure: If the stored catalog row cannot be decoded, which is a catalog
            defect and must not be reported as an unresolvable topic.
    """
    try:
        return resolve_entity(catalog, surface=label)
    except InvalidDocumentFailure:
        raise
    except ValidationFailure:
        return None


def private_shape_refusal(text: str) -> TopicResearchError | None:
    """Return the refusal for a label shaped like private content rather than one public line.

    The rule is the port's own — a public label is one short printable line — applied to the raw
    request text before normalisation. Normalising first would collapse a pasted sentence's line
    breaks, so the very content the port refuses could become a label it accepts and sends (LK-06).

    Args:
        text: Topic label exactly as the caller wrote it.

    Returns:
        The typed refusal when the raw text is not one short printable line, otherwise `None`.
    """
    if not text.isprintable() or len(text) > MAX_TOPIC_LABEL_CHARS:
        return TopicResearchError(
            TopicRefusal.PRIVATE_QUERY,
            PRIVATE_QUERY_MESSAGE,
            details={"field": "topic", "limit": MAX_TOPIC_LABEL_CHARS},
        )
    return None


def withheld_label(position: int) -> str:
    """Return the placeholder a refused label is reported under.

    Args:
        position: One-based position of the request in the run.

    Returns:
        `WITHHELD_TOPIC_LABEL` followed by the position, so two refused labels in one run stay
        distinct and the report can still answer each requested topic once.
    """
    return f"{WITHHELD_TOPIC_LABEL} {position}"


def refused_label(label: str) -> TopicResearchError | None:
    """Return the port's refusal for a label that may not be published, or `None`.

    The check *is* the port's rule, applied by building a query from the label alone: the same
    printable-and-bounded rule decides what may be sent and what may be shown, so the runtime cannot
    drift from the seam it guards (LK-06).

    Args:
        label: Normalised topic label.

    Returns:
        The typed refusal when the label cannot be published as a public query, otherwise `None`.
    """
    try:
        PublicTopicQuery(topic=label)
    except TopicResearchError as error:
        return error
    return None


def topic_queries(
    label: str,
    payloads: Sequence[Mapping[str, object]],
) -> tuple[tuple[PublicTopicQuery, ...], TopicResearchError | None]:
    """Build one topic's public queries, refusing the topic whole when any query is unusable.

    Args:
        label: Normalised public topic label the queries are filed under.
        payloads: Public query payloads, empty to query the topic label itself.

    Returns:
        The validated queries and `None`, or an empty tuple and the refusal that applies to the
        whole topic: more payloads than `MAX_QUERIES_PER_TOPIC`, a payload the port refuses, a
        payload filed under another topic, or queries that disagree on their source limit.
    """
    if len(payloads) > MAX_QUERIES_PER_TOPIC:
        return (), _budget_refusal("queries", MAX_QUERIES_PER_TOPIC, QUERY_BUDGET_MESSAGE)
    if not payloads:
        return (PublicTopicQuery(topic=label),), None
    built: list[PublicTopicQuery] = []
    for payload in payloads:
        try:
            query = build_public_query(payload)
        except TopicResearchError as error:
            return (), error
        if query.topic.casefold() != label.casefold():
            return (), _invalid_query_refusal(QUERY_TOPIC_MESSAGE, field="topic")
        built.append(query)
    if len({query.result_limit for query in built}) > 1:
        return (), _invalid_query_refusal(QUERY_LIMIT_MESSAGE, field="result_limit")
    return tuple(built), None


def _acquire(
    pending: Sequence[_PendingTopic],
    acquisition: TopicAcquisition,
    outcomes: list[TopicOutcome],
) -> TopicResearchUsage | None:
    """Answer every queued topic with one acquisition call and append their outcomes.

    Args:
        pending: Unknown public-safe topics and their validated queries, at most
            `MAX_TOPICS_PER_RUN` of them.
        acquisition: Public passage seam; called once.
        outcomes: Outcomes built so far; the acquired topics' outcomes are appended.

    Returns:
        The usage the adapter reported, or `None` when it refused or failed. A refusal or failure
        appends an unresolved outcome for every queued topic, because the seam returns no partial
        result and neither may this run.
    """
    queries = tuple(query for topic in pending for query in topic.queries)
    try:
        request = TopicResearchRequest(queries=queries)
    except TopicResearchError as error:
        outcomes.extend(
            refused_outcome(topic.label, topic.kind, error, resolution=topic.resolution)
            for topic in pending
        )
        return None
    try:
        result = acquisition.research(request)
    except TopicResearchError as error:
        outcomes.extend(
            refused_outcome(topic.label, topic.kind, error, resolution=topic.resolution)
            for topic in pending
        )
        return None
    except ProviderFailure, BudgetFailure:
        outcomes.extend(
            unresolved_outcome(
                topic.label,
                topic.kind,
                TopicUnresolvedReason.ADAPTER_FAILURE,
                resolution=topic.resolution,
            )
            for topic in pending
        )
        return None
    return _map_result(pending, result, outcomes)


def _map_result(
    pending: Sequence[_PendingTopic],
    result: TopicResearchResult,
    outcomes: list[TopicOutcome],
) -> TopicResearchUsage | None:
    """Turn one adapter result into per-topic outcomes and return its usage.

    Args:
        pending: Topics the request submitted, in submission order.
        result: Adapter result, already in casefolded topic order.
        outcomes: Outcomes built so far; one per submitted topic is appended.

    Returns:
        The adapter's usage, or `None` when the result does not answer exactly the submitted topics
        or disagrees with the queries the run submitted. Both are adapter defects, and reporting
        either as an answer would hide a lost, invented or unbudgeted result.
    """
    by_topic = {topic_result.topic.casefold(): topic_result for topic_result in result.results}
    expected = {topic.label.casefold() for topic in pending}
    submitted_queries = sum(len(topic.queries) for topic in pending)
    if (
        len(result.results) != len(pending)
        or set(by_topic) != expected
        or result.usage.queries != submitted_queries
    ):
        outcomes.extend(
            unresolved_outcome(
                topic.label,
                topic.kind,
                TopicUnresolvedReason.ADAPTER_FAILURE,
                resolution=topic.resolution,
            )
            for topic in pending
        )
        return None
    for topic in pending:
        answer = by_topic[topic.label.casefold()]
        domains = tuple(
            sorted(
                {query.domain for query in topic.queries if query.domain is not None},
                key=lambda domain: DOMAIN_ORDER[domain],
            )
        )
        if answer.status is TopicStatus.PASSAGES:
            outcome = TopicOutcomeKind.PROPOSED
            reason = None
        elif answer.status is TopicStatus.INCOMPLETE:
            outcome = TopicOutcomeKind.LIMITED
            reason = TopicUnresolvedReason.NO_PERMITTED_EXCERPT
        else:
            outcome = TopicOutcomeKind.UNRESOLVED
            reason = TopicUnresolvedReason.NO_PERMITTED_SOURCE
        outcomes.append(
            TopicOutcome(
                topic=topic.label,
                outcome=outcome,
                kind=topic.kind,
                resolution=topic.resolution,
                passages=answer.passages,
                domains=domains,
                reason=reason,
            )
        )
    return result.usage


def refused_outcome(
    topic: str,
    kind: CandidateKind,
    error: TopicResearchError,
    *,
    resolution: EntityResolution | None = None,
) -> TopicOutcome:
    """Build the unresolved outcome one typed refusal produces.

    Args:
        topic: Public label the outcome reports; the `withheld_label` placeholder when the label
            itself was refused.
        kind: Canonical kind the caller asked for.
        error: The port's refusal; only its closed kind is read, so no refused text is echoed.
        resolution: The `new` resolution that sent an unknown topic to acquisition, or `None` when
            the refusal happened before the lookup.

    Returns:
        An `unresolved` outcome carrying the mapped reason and the port's refusal kind.
    """
    reason = REFUSAL_REASONS[error.kind]
    return TopicOutcome(
        topic=topic,
        outcome=TopicOutcomeKind.UNRESOLVED,
        kind=kind,
        resolution=resolution,
        reason=reason,
        refusal=error.kind,
    )


def unresolved_outcome(
    topic: str,
    kind: CandidateKind,
    reason: TopicUnresolvedReason,
    *,
    resolution: EntityResolution | None = None,
) -> TopicOutcome:
    """Build an unresolved outcome that has no port refusal behind it.

    Args:
        topic: Public label the outcome reports.
        kind: Canonical kind the caller asked for.
        reason: Closed reason the topic stays unresolved.
        resolution: The `new` resolution that sent the topic to acquisition, or `None` when the
            reason was decided before or without a lookup.

    Returns:
        The unresolved outcome.
    """
    return TopicOutcome(
        topic=topic,
        outcome=TopicOutcomeKind.UNRESOLVED,
        kind=kind,
        resolution=resolution,
        reason=reason,
    )


def deferral_reason(outcome: ResolutionOutcome) -> TopicUnresolvedReason:
    """Return the closed reason a deferral reports.

    Args:
        outcome: A deferred resolution outcome, `AMBIGUOUS` or `SPLIT`.

    Returns:
        The matching reason.

    Raises:
        ValueError: If the outcome is not a deferral, which no caller may pass.
    """
    if outcome is ResolutionOutcome.AMBIGUOUS:
        return TopicUnresolvedReason.AMBIGUOUS_CANONICAL
    if outcome is ResolutionOutcome.SPLIT:
        return TopicUnresolvedReason.SPLIT_CANONICAL
    raise ValueError("only an ambiguous or split resolution defers a topic to review")


def _extract_topic(outcome: TopicOutcome) -> ExtractedTopic:
    """Build one topic's review-only proposals from its permitted passages.

    Args:
        outcome: Research outcome of one topic.

    Returns:
        The outcome with its proposals; empty unless the outcome is `proposed`. A passage without an
        excerpt inside a proposed outcome yields no proposal, because a proposal without a quote
        would be a fabricated citation.
    """
    if outcome.outcome is not TopicOutcomeKind.PROPOSED:
        return ExtractedTopic(outcome=outcome)
    proposals: list[KnowledgeProposal] = []
    for passage in outcome.passages:
        proposals.extend(_passage_proposals(outcome, passage))
    return ExtractedTopic(
        outcome=outcome,
        proposals=tuple(sorted(proposals, key=proposal_order)),
    )


def _passage_proposals(
    outcome: TopicOutcome, passage: TopicPassage
) -> tuple[KnowledgeProposal, ...]:
    """Build the proposals one permitted passage supports.

    Args:
        outcome: Proposed outcome the passage belongs to.
        passage: Pinned passage; one without an excerpt supports no proposal at all.

    Returns:
        The candidate proposal, the applicability statement and one definition proposal per sentence
        that states a definition of the label, all citing the same pinned passage. A passage in a
        proposed outcome may still lack an excerpt when another source of the same topic carried
        one, and then it yields nothing: a proposal without a quote would be a fabricated citation.
    """
    excerpt = passage.excerpt
    if excerpt is None:
        return ()
    whole = PassageSpan(passage=passage, start=0, end=len(excerpt), excerpt=excerpt)
    proposals = [
        KnowledgeProposal(
            kind=outcome.kind.candidate_proposal,
            label=outcome.topic,
            span=whole,
            domains=outcome.domains,
            matched_terms=passage.matched_terms,
        ),
        KnowledgeProposal(
            kind=ProposalKind.APPLICABILITY,
            label=outcome.topic,
            span=whole,
            domains=outcome.domains,
            matched_terms=passage.matched_terms,
        ),
    ]
    for start, end in definition_spans(outcome.topic, excerpt):
        proposals.append(
            KnowledgeProposal(
                kind=ProposalKind.DEFINITION,
                label=outcome.topic,
                span=PassageSpan(
                    passage=passage,
                    start=start,
                    end=end,
                    excerpt=excerpt[start:end],
                ),
                domains=outcome.domains,
                matched_terms=passage.matched_terms,
            )
        )
    return tuple(proposals)


def definition_spans(label: str, text: str) -> tuple[tuple[int, int], ...]:
    """Return the code-point spans of the sentences that state what the label means.

    Args:
        label: Public topic label the passage was researched for.
        text: Exact pinned excerpt.

    Returns:
        One half-open span per sentence that names the label and then gives its meaning with one of
        `DEFINITION_CUES`. Empty when the passage says something else about the topic, in which case
        no definition proposal exists.
    """
    key = normalise_topic_label(label).casefold()
    if not key:
        return ()
    return tuple(
        (start, end)
        for start, end in sentence_spans(text)
        if states_definition(text[start:end], key)
    )


def sentence_spans(text: str) -> tuple[tuple[int, int], ...]:
    """Split one passage into trimmed sentence spans without losing its offsets.

    Args:
        text: Exact pinned excerpt.

    Returns:
        The half-open code-point span of each non-blank sentence, in order. The split is lexical
        (a terminator followed by whitespace, or a line break) and keeps every character inside some
        span, so an offset a proposal reports is an offset in the source's own text.
    """
    spans: list[tuple[int, int]] = []
    start = 0
    for match in SENTENCE_BREAK.finditer(text):
        _append_sentence(text, start, match.start(), spans)
        start = match.end()
    _append_sentence(text, start, len(text), spans)
    return tuple(spans)


def _append_sentence(text: str, start: int, end: int, spans: list[tuple[int, int]]) -> None:
    """Append one candidate sentence's trimmed span, skipping blank text.

    Args:
        text: Exact pinned excerpt.
        start: Inclusive start of the candidate sentence, terminator excluded.
        end: Exclusive end of the candidate sentence, terminator excluded.
        spans: Spans collected so far; a non-blank sentence is appended.
    """
    sentence = text[start:end]
    stripped = sentence.strip()
    if not stripped:
        return
    leading = len(sentence) - len(sentence.lstrip())
    trailing = len(sentence) - len(sentence.rstrip())
    spans.append((start + leading, end - trailing))


def states_definition(sentence: str, label_key: str) -> bool:
    """Report whether one sentence states what a label means.

    Args:
        sentence: Exact sentence from a pinned passage.
        label_key: Casefolded, normalised label to look for.

    Returns:
        True only when the sentence names the label on token boundaries and then gives its meaning
        with a definitional cue followed by content. "A frame budget is the wall time one frame may
        spend" states a definition of `frame budget`; "Fixed-step simulation keeps the simulation
        stable" says nothing about the meaning of the label, so it does not.
    """
    folded = sentence.casefold()
    start = folded.find(label_key)
    while start >= 0:
        end = start + len(label_key)
        bounded_before = start == 0 or not folded[start - 1].isalnum()
        bounded_after = end >= len(folded) or not folded[end].isalnum()
        if bounded_before and bounded_after and _cue_follows(folded, end):
            return True
        start = folded.find(label_key, start + 1)
    return False


def _cue_follows(folded: str, end: int) -> bool:
    """Report whether a definitional cue with content follows the label in one sentence.

    Args:
        folded: Casefolded sentence.
        end: Exclusive end offset of the label inside it.

    Returns:
        True when a cue starts at `end` and non-blank content follows it, so "X is." alone is not
        read as a definition.
    """
    for cue in DEFINITION_CUES:
        if folded.startswith(cue, end) and folded[end + len(cue) :].strip():
            return True
    return False


def require_payload(payload: object) -> None:
    """Refuse a query payload that is not a mapping of public fields.

    Args:
        payload: Candidate payload, typed `object` because a request may be built from an untyped
            data holder and the port's factory would otherwise fail on its own field-set difference.

    Raises:
        ValueError: If the payload is not a mapping.
    """
    if not isinstance(payload, Mapping):
        raise ValueError("a public query payload must be a mapping of public fields")


def proposal_order(proposal: KnowledgeProposal) -> tuple[str, int, str, str, str, int, int]:
    """Return the one ordering key of proposals, so every extraction is reproducible.

    Args:
        proposal: Proposal to place in an extraction.

    Returns:
        A key of the casefolded label, the kind's presentation order, the passage's own
        `passage_order_key`, then the span's start and end. Two proposals built from equal inputs
        always compare equal.
    """
    passage = proposal.span.passage
    return (
        proposal.label.casefold(),
        PROPOSAL_ORDER[proposal.kind],
        passage.source_title.casefold(),
        passage.locator.casefold(),
        passage.version.casefold(),
        proposal.span.start,
        proposal.span.end,
    )


def require_public_label(label: str) -> None:
    """Refuse a label this module may not publish.

    Args:
        label: Candidate topic or proposal label.

    Raises:
        ValueError: If the label is not text, is blank, carries a control character or runs past
            `MAX_TOPIC_LABEL_CHARS`. It is the port's own public-label shape, restated here because
            these values are produced by this module and a defect must not become a published value.
    """
    if type(label) is not str or not label.strip():
        raise ValueError("a result label must be non-empty text")
    if not label.isprintable() or len(label) > MAX_TOPIC_LABEL_CHARS:
        raise ValueError(
            "a result label is one short printable line, so private text cannot be published"
        )
    if normalise_topic_label(label) != label:
        raise ValueError("a result label must already be normalised")


def require_domains(domains: tuple[TopicDomain, ...]) -> None:
    """Refuse a domain tuple that is not a distinct, ordered slice of the closed vocabulary.

    Args:
        domains: Candidate domain hints.

    Raises:
        ValueError: If an entry is not a `TopicDomain`, an entry repeats, or the entries are not in
            the declared order. Each case would make an applicability proposal depend on input
            order.
    """
    if type(domains) is not tuple:
        raise ValueError("domain hints travel as a tuple")
    for domain in domains:
        if type(domain) is not TopicDomain:
            raise ValueError("a domain hint must be a TopicDomain member")
    if domains != tuple(sorted(set(domains), key=lambda domain: DOMAIN_ORDER[domain])):
        raise ValueError("domain hints must be distinct and in the declared domain order")


def require_terms(terms: tuple[str, ...]) -> None:
    """Refuse a matched-term tuple that is not casefolded, distinct and sorted.

    Args:
        terms: Candidate matched terms, as the port reports them.

    Raises:
        ValueError: If a term is not text, is blank or is not casefolded, a term repeats, or the
            terms are not sorted. Each case would make a proposal's content depend on input order.
    """
    if type(terms) is not tuple:
        raise ValueError("matched terms travel as a tuple")
    for term in terms:
        if type(term) is not str or not term.strip() or term != term.casefold():
            raise ValueError("a matched term is non-blank casefolded text")
    if terms != tuple(sorted(set(terms))):
        raise ValueError("matched terms must be distinct and sorted")


def require_passages(passages: tuple[TopicPassage, ...]) -> None:
    """Refuse a passage tuple that is out of the port's own order.

    Args:
        passages: Candidate pinned passages.

    Raises:
        ValueError: If an entry is not a `TopicPassage` or the entries are not in
            `passage_order_key` order, which would make a result depend on adapter order.
    """
    if type(passages) is not tuple:
        raise ValueError("pinned passages travel as a tuple")
    for passage in passages:
        if type(passage) is not TopicPassage:
            raise ValueError("a pinned passage must be a TopicPassage")
    if passages != tuple(sorted(passages, key=passage_order_key)):
        raise ValueError("pinned passages must be ordered by passage_order_key")


def require_no_passages(passages: tuple[TopicPassage, ...]) -> None:
    """Refuse a passage tuple where the outcome kind allows none.

    Args:
        passages: Candidate pinned passages.

    Raises:
        ValueError: If any passage is present. A reuse or a deferral is a catalog answer, so a
            passage beside it would suggest source coverage nobody acquired.
    """
    if passages:
        raise ValueError("this outcome is answered from the catalog and carries no passages")


def require_resolution(
    resolution: EntityResolution | None,
    expected: ResolutionOutcome | None,
) -> EntityResolution:
    """Require a resolution, optionally of one expected outcome.

    Args:
        resolution: Resolution the outcome carries.
        expected: Outcome the resolution must have, or `None` to accept either deferral.

    Returns:
        The resolution, narrowed so callers can read its fields.

    Raises:
        ValueError: If the resolution is missing or its outcome is not the expected one.
    """
    if resolution is None:
        raise ValueError("this outcome requires the canonical lookup it was decided on")
    if expected is not None and resolution.outcome is not expected:
        raise ValueError(
            f"this outcome requires a {expected.value} resolution, not {resolution.outcome.value}"
        )
    return resolution


def _invalid_request() -> ValidationFailure:
    """Build the failure an empty, duplicated or mistyped request produces.

    Returns:
        The failure to raise at the call site; it names the field and never a label.
    """
    return ValidationFailure(
        ErrorCode.INVALID_DOCUMENT,
        INVALID_REQUEST_MESSAGE,
        details={"field": "topics"},
    )


def _budget_refusal(field: str, limit: int, message: str) -> TopicResearchError:
    """Build the refusal for a topic that spends more than its query budget.

    Args:
        field: Which budget was exceeded.
        limit: The ceiling the request passed.
        message: Safe text naming the rule.

    Returns:
        The refusal with the allowlisted `field` and `limit` facts.
    """
    return TopicResearchError(
        TopicRefusal.BUDGET_EXHAUSTED,
        message,
        details={"field": field, "limit": limit},
    )


def _invalid_query_refusal(message: str, *, field: str) -> TopicResearchError:
    """Build the refusal for a query set the contract cannot use.

    Args:
        message: Safe text naming the rule.
        field: Which query field failed.

    Returns:
        The refusal with the allowlisted `field` fact.
    """
    return TopicResearchError(TopicRefusal.INVALID_QUERY, message, details={"field": field})
