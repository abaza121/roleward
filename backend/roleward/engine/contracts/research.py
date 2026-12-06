"""The research-query planner contract: the model proposes public queries, the runtime approves.

D-25 and plan §7.6 split research planning in two. The model reads the objective, the rubric
criteria, the facet labels the coverage report raised for the round, the target technology and
version, the eligible public domains and the remaining budget, and returns a typed proposal: query
text, the facet it addresses, a rationale, a domain hint, the kind of source the facet needs and a
priority. The runtime is the
only approver: it rejects a URL, an email address or a private-field marker, refuses a facet the
coverage report did not raise, deduplicates the batch, caps it at nine queries and executes the
search itself (D-24). The model never receives a page, a search result or a credential, and this
module gives it nowhere to put one.

A proposal is not authoritative state
-------------------------------------
The proposal is model output, not a record the runtime may trust. `ResearchQueryProposal`
is closed (`StrictModel` refuses every field it does not declare) and carries no scope, owner,
journey, run, source, passage or budget field, so a response cannot widen the run, address a
record or claim a retrieval result. The approval record — the approved plan, the raw proposal
digest, the repair state and the follow-up round — is assembled by
`roleward.engine.runtime.notebook.plan_research_queries`; it is deliberately not a model output,
because the model must not be able to say that it was approved.

What this module deliberately does not do
-----------------------------------------
It fetches nothing, calls no provider, reads no clock and imports no adapter. The closed
vocabularies at the bottom of the file name the states of the runtime's approval record, not a
wire field the model may set. The one digest helper exists so the runtime can record which exact
proposal it approved without storing model text that a refusal could make private.

The proposal is the gateway's output schema, named by the prompt manifest's
`ResearchQueryProposal` entry. The owner approved the `SEARCH.04-SCHEMA` allowlist extension that
publishes both the proposal and its nested query as new `schema/v3/ResearchQueryProposal.json` and
`schema/v3/ProposedResearchQuery.json` documents; no committed v1, v2 or other v3 file moved, and
`export-schemas --check` proves it.
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AfterValidator, Field, StringConstraints, model_validator

from .base import ContentHash, StrictModel, content_hash_of
from .ids import ObjectiveId

#: Prompt-tree task slug of the query planner (`prompts/tasks/research-query/`).
RESEARCH_QUERY_TASK: Final[str] = "research-query"

#: Name of the versioned output document one planner attempt must satisfy.
RESEARCH_QUERY_OUTPUT_SCHEMA_NAME: Final[str] = "ResearchQueryProposal"

#: Version of that output document. A changed field set is a new version directory and entry.
RESEARCH_QUERY_OUTPUT_SCHEMA_VERSION: Final[int] = 1

#: Policy version the planner and its runtime approval record declare.
#:
#: It repeats the frozen `research-query/v1` asset's own policy marker, so a later change to the
#: public field set, the refusal rule or the caps is a policy version event rather than an
#: incidental edit that silently reinterprets an existing plan.
RESEARCH_QUERY_POLICY_VERSION: Final[str] = "research-policy:v1"

#: Absolute ceiling on approved queries for one run: three topics of three queries (D-24).
MAX_RESEARCH_QUERIES_PER_RUN: Final[int] = 9

#: Ceiling on the queries one proposal may carry, so an absurd response is a schema refusal.
#:
#: It is higher than `MAX_RESEARCH_QUERIES_PER_RUN` on purpose: the runtime must be able to
#: truncate an over-cap proposal and record the count (D-25), which a schema bound at nine would
#: turn into a wholesale refusal instead.
MAX_PROPOSED_QUERIES: Final[int] = 32

#: Ceiling on one public query line, matching the search port's `MAX_QUERY_CHARS`.
MAX_QUERY_TEXT_CHARS: Final[int] = 120

#: Ceiling on one plan or query rationale, so a response stays reviewable.
MAX_QUERY_RATIONALE_CHARS: Final[int] = 600

#: Ceiling on one facet label, matching the notebook runtime's `MAX_FACET_CHARS`.
MAX_RESEARCH_FACET_CHARS: Final[int] = 96

#: Ceiling on one public domain hint, matching the notebook runtime's `MAX_DOMAIN_HINT_CHARS`.
MAX_RESEARCH_DOMAIN_CHARS: Final[int] = 48

#: Ceiling on one documented source-type label, for example `vendor documentation`.
MAX_SOURCE_TYPE_CHARS: Final[int] = 64


def _reject_line_break(value: str) -> str:
    """Reject a line break in one public planning field.

    Args:
        value: Text after Pydantic stripped its surrounding whitespace.

    Returns:
        The unchanged single-line text.

    Raises:
        ValueError: If the text contains a line break. A second line could open a Markdown block
            in a later display or carry pasted private content; the planner proposes search words
            and a short rationale, never a document.
    """
    if "\n" in value or "\r" in value:
        raise ValueError(
            "a proposed planning field is one public line: a line break could open a Markdown "
            "block or carry pasted private content, and the planner proposes search words, not a "
            "document."
        )
    return value


#: One public query line a planner proposes, without a URL, scheme or private marker.
ResearchQueryText = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_QUERY_TEXT_CHARS,
        strip_whitespace=True,
    ),
    AfterValidator(_reject_line_break),
]

#: Why one query addresses one facet, in one public paragraph.
ResearchQueryRationale = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_QUERY_RATIONALE_CHARS,
        strip_whitespace=True,
    ),
    AfterValidator(_reject_line_break),
]

#: One facet label copied from the coverage report, so the runtime can map the query back.
ResearchFacetName = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_RESEARCH_FACET_CHARS,
        strip_whitespace=True,
    ),
    AfterValidator(_reject_line_break),
]

#: One public domain hint, or `None` when the run declared none.
ResearchDomainHint = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_RESEARCH_DOMAIN_CHARS,
        strip_whitespace=True,
    ),
    AfterValidator(_reject_line_break),
]

#: One documented kind of source the facet needs, for example `engineering reference`.
ResearchSourceType = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_SOURCE_TYPE_CHARS,
        strip_whitespace=True,
    ),
    AfterValidator(_reject_line_break),
]


class ProposedResearchQuery(StrictModel):
    """One public query a planner proposes, before the runtime approves or refuses it.

    The field set is the whole proposal: a facet copied from the coverage report, public search
    words, an auditable rationale, the optional domain hint, the kind of source the facet needs and
    a priority. There is no field for a URL, a locator, a fetch instruction, a scope, an owner, a
    candidate, an employer, a note or a submitted answer, and `StrictModel` refuses every key this
    class does not declare.

    Attributes:
        facet: Facet of the coverage report this query addresses, copied from the report so the
            runtime can map it back to what is missing (D-25).
        query_text: Public words a learner would type into a public search box; the runtime, not
            this model, turns them into a search request.
        rationale: Why this query, for this facet, at this priority, in one public paragraph a
            reviewer can audit (D-25).
        domain: Public domain hint when the run declared one, otherwise `None`. The runtime refuses
            a hint the run did not declare eligible.
        source_type: Documented kind of source the facet needs, for example vendor documentation or
            an engineering reference. It stays a documented string because no specification
            enumerates source kinds for research planning.
        priority: Search order; `1` spends the budget first. Priorities are unique inside one
            proposal, and the runtime sorts by this number before it caps and deduplicates.
    """

    facet: ResearchFacetName
    query_text: ResearchQueryText
    rationale: ResearchQueryRationale
    domain: ResearchDomainHint | None = None
    source_type: ResearchSourceType
    priority: int = Field(ge=1, le=MAX_PROPOSED_QUERIES, strict=True)


class ResearchQueryProposal(StrictModel):
    """The facets and public queries one planner response proposes (D-25, plan §7.6).

    A proposal may cover a subset of the facets the round raised when the remaining budget cannot
    search them all; the runtime refuses a facet the round did not raise and maps every query back
    to the report's own label. The document is closed and carries no retrieval result, no
    budget, no scope and no approval field, so a model cannot claim that a query was run.

    Attributes:
        objective_id: `objective:<slug>` objective the unresolved facets belong to.
        facets: Facets the coverage report raised and the plan addresses, each once, in the order
            the report stated them.
        queries: Proposed public queries, at least one and at most `MAX_PROPOSED_QUERIES`. The
            runtime sorts them by priority before it deduplicates and caps them.
        rationale: Why the plan spends the remaining budget in this order, in one public paragraph.
    """

    objective_id: ObjectiveId
    facets: tuple[ResearchFacetName, ...] = Field(min_length=1)
    queries: tuple[ProposedResearchQuery, ...] = Field(
        min_length=1,
        max_length=MAX_PROPOSED_QUERIES,
    )
    rationale: ResearchQueryRationale

    @model_validator(mode="after")
    def _queries_name_declared_facets(self) -> Self:
        """Require every query to address a facet the proposal itself declares, once each.

        Returns:
            The validated proposal unchanged.

        Raises:
            ValueError: If a declared facet repeats, or a query names a facet outside `facets`. The
                runtime still checks the declared facets against the coverage report; this rule
                only keeps the proposal internally coherent, so a query cannot point at a facet the
                document never states.
        """
        declared = [facet.casefold() for facet in self.facets]
        if len(set(declared)) != len(declared):
            raise ValueError(
                "a proposal declares each facet once; a repeated facet would let one query plan "
                "count as two and would make the runtime's mapping to the coverage report "
                "ambiguous."
            )
        for index, query in enumerate(self.queries):
            if query.facet.casefold() not in declared:
                raise ValueError(
                    f"queries[{index}].facet is not one of the facets this proposal declares; a "
                    "query must address a facet the document states, so the runtime can map it "
                    "back to the coverage report."
                )
        return self

    @model_validator(mode="after")
    def _priorities_are_unique(self) -> Self:
        """Refuse two queries that claim the same priority.

        Returns:
            The validated proposal unchanged.

        Raises:
            ValueError: If one priority appears twice. The runtime spends the budget in priority
                order, and a tie would make the order depend on the response's field order rather
                than on the plan the model stated.
        """
        priorities = [query.priority for query in self.queries]
        if len(set(priorities)) != len(priorities):
            raise ValueError(
                "a proposal gives each query a unique priority; the runtime spends the budget in "
                "priority order, so a tie would make the order arbitrary."
            )
        return self


def proposal_digest(proposal: ResearchQueryProposal) -> ContentHash:
    """Return the canonical digest of one proposal, so an approval names exact model output.

    The payload is the validated proposal's own fields in a fixed shape — sorted keys, no
    insignificant whitespace — so two producers of the same proposal compute the same digest on
    every platform. The digest is a reference, not a record: it lets a reviewer tell two proposals
    apart without the runtime keeping model text that a refusal could make private.

    Args:
        proposal: The validated proposal whose digest the approval record stores.

    Returns:
        The lowercase SHA-256 digest over the canonical JSON payload.
    """
    payload = proposal.model_dump(mode="json")
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return content_hash_of(canonical)


class ResearchQueryRepairState(StrEnum):
    """How many of the one permitted validation repairs a planner attempt spent.

    ADR-005 and Engine Spec §4.4 allow one repair of a response that fails validation. The state is
    recorded on the approval record so a reviewer can tell a first-attempt plan from a repaired one
    without reading a model transcript.

    Attributes:
        NOT_NEEDED: The first response was approvable; no repair was asked for.
        REPAIRED: The first response was refused (or the gateway repaired a schema failure) and the
            second produced the approved plan.
        EXHAUSTED: The first response was refused and the single permitted repair was already spent,
            failed or unavailable, so no query was approved.
    """

    NOT_NEEDED = "not_needed"
    REPAIRED = "repaired"
    EXHAUSTED = "exhausted"


class ResearchQueryDropReason(StrEnum):
    """Why one proposed query was not approved into the plan (D-25).

    Attributes:
        DUPLICATE: The query repeats another query of the same plan or of an earlier round, compared
            casefolded and whitespace-normalised. The first occurrence in priority order is kept and
            the later one is recorded as dropped.
    """

    DUPLICATE = "duplicate"


class ResearchQueryPlanStatus(StrEnum):
    """Whether the runtime approved a plan or ended a planning round as limited (D-25).

    Attributes:
        APPROVED: At least one public query was approved, or the round honestly needed none because
            the recomputed coverage was already complete.
        LIMITED: No query was approved; the record states the refused public field or the exhausted
            budget, never model text.
    """

    APPROVED = "approved"
    LIMITED = "limited"
