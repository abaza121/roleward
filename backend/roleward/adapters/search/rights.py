"""The reviewed rights, licence, attribution and quota row of each allowlisted search provider.

D-24 makes search "rights-first": a fetched page may be cited with attribution and licence, and an
excerpt is citation-only, so the pack must be able to say which reuse position applies to each
provider it queried. Until this module existed that position lived in prose — a docstring here, an
ADR sentence there — and a provider whose rights nobody had reviewed was indistinguishable from a
reviewed one. This module turns the position into one immutable table keyed by the port's own
`SearchProviderName`, and nothing else: it declares no second provider abstraction, adds no field to
`SearchResult`, and speaks the closed limit vocabulary of `roleward.engine.ports.search`.

What one row records
--------------------
Each row is a `SearchProviderRights` value with six reviewed facts.

* **`status`** — the closed `SearchRightsStatus`: `reviewed`, `pending_review` or `refused`. It is
  deliberately the visibility the corpus already uses (`KnowledgeStatus.PENDING_REVIEW`,
  `SourceEvaluationDecision.PENDING_REVIEW`), so a provider whose rights are not reviewed is
  reported as pending by a lookup instead of being silently usable. No row defaults to `reviewed`:
  a provider with no row is an `UNKNOWN_PROVIDER` refusal and a `refused` provider cannot be
  composed into a family at all.
* **`rights_statement`** — a short statement *name*, never a URL and never a paragraph of legal
  text pasted from a provider's site. It names the reviewed position the product relies on
  (citation-only reuse of a search hit) so a later reviewer has one identifier to approve.
* **`licence`** — the provider's content licence or terms identifier as a short string, or `None`
  for the explicit absence of one. `None` is a recorded fact ("this provider publishes no content
  licence"), not an empty field a caller may read as "no restriction".
* **`attribution`** — what a rendered result must carry, as the closed `SearchAttribution` value
  rather than prose, so a renderer can branch on it: `none`, `provider_name` or `provider_link`.
* **`quota`** — the reviewed free-tier bound the adapter must respect, as a `SearchQuota` of
  requests per run and results per query.
* **`refresh_seconds`** — the cache window the family replays one provider document for, which is
  `roleward.adapters.search.cache.DEFAULT_CACHE_WINDOW_SECONDS` (D-24's URL-hash cache).

Who owns the final rights statement
----------------------------------
CP15 and the project's legal review own the final rights statement. Every row below is recorded as
`pending_review` because no such review has happened yet — `docs/evidence/i5/cp15/limitations.md`
records the position as limitation L28 ("a per-provider rights and quota registry ... is pending";
"which licence attaches to a fetched page is a recorded state, not a reviewed permission"). Moving a
row to `reviewed` is therefore a reviewed change to this table with a recorded decision behind it,
never a code default, and marking a row `refused` is the same kind of change in the other direction.
The licence identifiers and attribution requirements below are the product team's reading of what
each provider publishes; they are recorded so the review has something exact to approve or correct.

Quota numbers
-------------
`SearchQuota` carries D-24's reviewed deployment budget — at most nine queries per run and ten
results per query — applied per provider, because that is the only bound this repository has
reviewed. A provider whose published free-tier limit is *stricter* than that budget is a CP15
review action: the row's `quota` and the adapter's own request cap are lowered together, so the
registry never carries an invented commercial figure and the adapter never exceeds what the row
states. The numbers are mirrored from `roleward.api.settings` rather than imported from it, because
an adapter must not depend on the API layer; a test pins the two together the way the search timeout
is already pinned.

Immutability
------------
The table is a `MappingProxyType` over frozen dataclasses, so a caller can read one row and cannot
mutate, replace or extend the reviewed set. A deployment with a different review state supplies its
own overlay to the composition functions instead of editing this one, which keeps the reviewed table
a constant and makes an alternative state explicit at the call site.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from roleward.adapters.search.cache import DEFAULT_CACHE_WINDOW_SECONDS
from roleward.engine.ports.search import (
    MAX_RESULTS_PER_QUERY,
    SOURCE_PROVIDERS,
    SearchProviderName,
)

#: Most queries one provider may be asked in a research run (D-24 "at most 9 queries/run").
#:
#: It mirrors `roleward.api.settings.DEFAULT_SEARCH_MAX_QUERIES_PER_RUN` instead of importing it: an
#: adapter must stay independent of the API layer (ADR-001), and the two are pinned together by
#: `tests/adapters/test_i5_search_registry.py` exactly as the search timeout already is.
REVIEWED_QUERIES_PER_RUN: Final[int] = 9

#: Most results one query may keep from one provider (D-24 "10 results/query"), mirrored for the
#: same reason and pinned by the same test to `roleward.engine.ports.search.MAX_RESULTS_PER_QUERY`.
REVIEWED_RESULTS_PER_QUERY: Final[int] = MAX_RESULTS_PER_QUERY


class SearchRightsStatus(StrEnum):
    """Closed review state of one provider's rights position (D-24 "rights-first"; CP15).

    It is the visibility the corpus already publishes, so "pending" means the same thing for a
    provider as for a knowledge entry: recorded, usable only with its state visible, and never
    promoted by a default.

    Attributes:
        REVIEWED: Legal review approved the statement this row names, so the provider may be used
            within it. Every row is set by hand after a recorded review; nothing infers it.
        PENDING_REVIEW: Recorded but not yet reviewed, so a lookup reports it as pending and a run
            record can say the position is provisional. The provider stays selectable because the
            review is open, not because it was forgotten.
        REFUSED: Review refused this use of the provider, so it cannot be composed into a family at
            all and never silently degrades to "allowed because it is free".
    """

    REVIEWED = "reviewed"
    PENDING_REVIEW = "pending_review"
    REFUSED = "refused"


class SearchAttribution(StrEnum):
    """What a rendered search result must carry from its provider (D-24 "with attribution").

    It is data rather than prose so a renderer branches on one closed value instead of reading a
    sentence, and so a missing attribution is a typed defect rather than a style omission.

    Attributes:
        NONE: The provider requires no attribution for a search hit.
        PROVIDER_NAME: The rendered result carries the provider's display name.
        PROVIDER_LINK: The rendered result carries the provider's display name and a link to the
            page it found, which is the attribution a share-alike content licence asks for.
    """

    NONE = "none"
    PROVIDER_NAME = "provider_name"
    PROVIDER_LINK = "provider_link"


class SearchRightsRefusalKind(StrEnum):
    """Closed reason a provider's rights row cannot be used for a search family.

    The vocabulary is shaped like the engine's `UNKNOWN_REFERENCE` — an absent or unusable reference
    — but stays in the adapter package, because the engine's error model is not a dependency of an
    adapter and a caller maps one closed value either way.

    Attributes:
        UNKNOWN_PROVIDER: The registry holds no row for the provider, which is a refusal and never a
            default `reviewed`.
        RIGHTS_REFUSED: The row exists and its review refused this use of the provider.
    """

    UNKNOWN_PROVIDER = "unknown_provider"
    RIGHTS_REFUSED = "rights_refused"


class SearchRightsRefusal(ValueError):
    """Raised when a provider has no usable rights row, with the closed reason on the value.

    The class is the one catch point for a rights decision that stops composition, so a caller can
    tell an unregistered provider from a refused one without parsing a message. The message names
    the provider and its status only: no licence text, no URL and no credential reaches it.

    Attributes:
        provider: The provider whose row is missing or refused.
        kind: Closed reason the row could not be used.
        status: The row's review state, or `None` when the registry holds no row at all.
    """

    def __init__(
        self,
        provider: SearchProviderName,
        kind: SearchRightsRefusalKind,
        *,
        status: SearchRightsStatus | None,
    ) -> None:
        """Build one refusal from the provider, its closed kind and its review state.

        Args:
            provider: Provider that cannot be used.
            kind: Whether the row is missing or refuses this use.
            status: The row's review state, or `None` for a missing row.
        """
        detail = "no rights row" if status is None else status.value
        super().__init__(
            f"{provider.value}: rights {detail}; a search family may query a provider with a "
            "recorded rights row that is not refused"
        )
        self.provider = provider
        self.kind = kind
        self.status = status


@dataclass(frozen=True, slots=True)
class SearchQuota:
    """The reviewed free-tier bound one provider's adapter must respect (D-24).

    Both numbers are the reviewed deployment budget rather than a provider's marketing figure: the
    registry records what this product promised to respect, and a stricter provider limit lowers
    both the number here and the adapter's own cap in one reviewed change.

    Attributes:
        requests_per_run: Most calls one research run may make to this provider, from 1 to the
            documented per-run query budget.
        results_per_query: Most results one query may keep from this provider, from 1 to
            `MAX_RESULTS_PER_QUERY`.
    """

    requests_per_run: int
    results_per_query: int

    def __post_init__(self) -> None:
        """Prove both bounds are positive and inside the documented caps.

        Raises:
            ValueError: If either value is not a positive integer, or if the per-query bound
                exceeds `MAX_RESULTS_PER_QUERY` or the per-run bound exceeds
                `REVIEWED_QUERIES_PER_RUN`. A quota outside the reviewed budget is a table defect,
                because an adapter would then be allowed to exceed what was reviewed.
        """
        if type(self.requests_per_run) is not int or self.requests_per_run < 1:
            raise ValueError("a search quota needs a positive request bound per run")
        if type(self.results_per_query) is not int or not 1 <= self.results_per_query:
            raise ValueError("a search quota needs a positive result bound per query")
        if self.requests_per_run > REVIEWED_QUERIES_PER_RUN:
            raise ValueError("a search quota may not exceed the reviewed queries-per-run budget")
        if self.results_per_query > REVIEWED_RESULTS_PER_QUERY:
            raise ValueError("a search quota may not exceed the reviewed results-per-query budget")


@dataclass(frozen=True, slots=True)
class SearchProviderRights:
    """One provider's reviewed rights position: the row a lookup returns and a run record keeps.

    Attributes:
        provider: Provider this row describes; it is a concrete source provider and never the
            `free` composite, which has no rights of its own.
        display_name: The provider's name as a rendered attribution shows it.
        status: Closed review state; `pending_review` is visible rather than silently allowed.
        rights_statement: Short name of the statement the product relies on. It is a name, never a
            URL and never pasted legal text.
        licence: Short content-licence or terms identifier, or `None` for the explicit absence of
            one.
        attribution: What a rendered result must carry, as a closed `SearchAttribution` value.
        quota: The reviewed request and result bound the adapter respects.
        refresh_seconds: Cache window the family replays one provider document for.
    """

    provider: SearchProviderName
    display_name: str
    status: SearchRightsStatus
    rights_statement: str
    licence: str | None
    attribution: SearchAttribution
    quota: SearchQuota
    refresh_seconds: float

    def __post_init__(self) -> None:
        """Prove the row describes a concrete provider with closed, non-empty, positive values.

        Raises:
            ValueError: If the provider is not a concrete source provider, the status or
                attribution is not a member of its closed enum, a text field is blank, or the
                refresh window is not a positive finite number of seconds.
        """
        if type(self.provider) is not SearchProviderName or self.provider not in SOURCE_PROVIDERS:
            raise ValueError("a rights row describes a concrete source provider, never the family")
        if type(self.status) is not SearchRightsStatus:
            raise ValueError("a rights row status must be a SearchRightsStatus member")
        if type(self.attribution) is not SearchAttribution:
            raise ValueError("a rights row attribution must be a SearchAttribution member")
        if not self.display_name.strip():
            raise ValueError("a rights row needs the provider name an attribution shows")
        if not self.rights_statement.strip():
            raise ValueError("a rights row names the rights statement it relies on")
        if self.licence is not None and not self.licence.strip():
            raise ValueError("a rights row records a licence identifier or its explicit absence")
        if type(self.quota) is not SearchQuota:
            raise ValueError("a rights row needs a SearchQuota")
        if not 0 < self.refresh_seconds < float("inf"):
            raise ValueError("a rights row needs a positive, finite cache window")

    @property
    def is_reviewed(self) -> bool:
        """Report whether the rights statement is legally reviewed.

        Returns:
            True only for `SearchRightsStatus.REVIEWED`, so a caller can surface a pending position
            instead of treating silence as approval.
        """
        return self.status is SearchRightsStatus.REVIEWED

    @property
    def is_refused(self) -> bool:
        """Report whether review refused this use of the provider.

        Returns:
            True only for `SearchRightsStatus.REFUSED`, which the composition path treats as a
            configuration defect rather than a runtime outcome.
        """
        return self.status is SearchRightsStatus.REFUSED

    def attribution_label(self) -> str:
        """Return the text a rendered result carries for this provider.

        Returns:
            The provider's display name when an attribution is required, and the empty string for
            `SearchAttribution.NONE`, so a renderer never prints the word "none" as a credit.
        """
        return "" if self.attribution is SearchAttribution.NONE else self.display_name


def _row(
    provider: SearchProviderName,
    *,
    display_name: str,
    rights_statement: str,
    licence: str | None,
    attribution: SearchAttribution,
    status: SearchRightsStatus = SearchRightsStatus.PENDING_REVIEW,
) -> SearchProviderRights:
    """Build one row with the reviewed quota, cache window and default review state.

    Args:
        provider: Provider the row describes.
        display_name: Name a rendered attribution shows.
        rights_statement: Short name of the statement the product relies on.
        licence: Content-licence or terms identifier, or `None` for its explicit absence.
        attribution: What a rendered result must carry.
        status: Review state; `pending_review` until CP15's legal review records a decision.

    Returns:
        The validated row.
    """
    return SearchProviderRights(
        provider=provider,
        display_name=display_name,
        status=status,
        rights_statement=rights_statement,
        licence=licence,
        attribution=attribution,
        quota=SearchQuota(
            requests_per_run=REVIEWED_QUERIES_PER_RUN,
            results_per_query=REVIEWED_RESULTS_PER_QUERY,
        ),
        refresh_seconds=DEFAULT_CACHE_WINDOW_SECONDS,
    )


def _reviewed_registry() -> Mapping[SearchProviderName, SearchProviderRights]:
    """Build the immutable reviewed table and prove it covers every source provider.

    Returns:
        A read-only mapping from each concrete provider to its reviewed row.

    Raises:
        ValueError: If a row's own provider disagrees with its key or a source provider has no row,
            both of which are defects in this module rather than a runtime condition.
    """
    rows = (
        _row(
            SearchProviderName.MICROSOFT_LEARN,
            display_name="Microsoft Learn",
            rights_statement="learn-docs-search-citation-only",
            licence="cc-by-4.0",
            attribution=SearchAttribution.PROVIDER_LINK,
        ),
        _row(
            SearchProviderName.MDN,
            display_name="MDN Web Docs",
            rights_statement="mdn-search-citation-only",
            licence="cc-by-sa-2.5",
            attribution=SearchAttribution.PROVIDER_LINK,
        ),
        _row(
            SearchProviderName.WIKIPEDIA,
            display_name="Wikipedia",
            rights_statement="wikipedia-api-citation-only",
            licence="cc-by-sa-4.0",
            attribution=SearchAttribution.PROVIDER_LINK,
        ),
        _row(
            SearchProviderName.STACK_EXCHANGE,
            display_name="Stack Exchange",
            rights_statement="stack-exchange-api-citation-only",
            licence="cc-by-sa-4.0",
            attribution=SearchAttribution.PROVIDER_LINK,
        ),
        # Brave publishes API terms but no content licence for the pages it indexes, so `None`
        # records the explicit absence rather than implying reuse is unconstrained. Its terms name
        # the brand a result must carry, which `provider_name` states as data.
        _row(
            SearchProviderName.BRAVE,
            display_name="Brave Search",
            rights_statement="brave-search-api-citation-only",
            licence=None,
            attribution=SearchAttribution.PROVIDER_NAME,
        ),
    )
    table: dict[SearchProviderName, SearchProviderRights] = {}
    for row in rows:
        if row.provider in table:
            raise ValueError("a provider carries one reviewed rights row")
        table[row.provider] = row
    missing = [provider.value for provider in SOURCE_PROVIDERS if provider not in table]
    if missing:
        raise ValueError(f"the rights registry has no row for {', '.join(missing)}")
    return MappingProxyType(table)


#: The reviewed rights table: one immutable row per allowlisted source provider (D-24; CP15).
PROVIDER_RIGHTS: Final[Mapping[SearchProviderName, SearchProviderRights]] = _reviewed_registry()


def provider_rights(
    provider: SearchProviderName,
    *,
    registry: Mapping[SearchProviderName, SearchProviderRights] = PROVIDER_RIGHTS,
) -> SearchProviderRights:
    """Return one provider's reviewed rights row, refusing a provider it does not hold.

    Args:
        provider: Provider a caller is about to use.
        registry: Table to read; the reviewed constant unless a deployment or a test supplies its
            own overlay.

    Returns:
        The provider's row, including its status, so a caller can surface `pending_review` instead
        of treating an unreviewed position as approval.

    Raises:
        SearchRightsRefusal: With kind `UNKNOWN_PROVIDER` when the registry holds no row. A missing
            row is a refusal rather than an inferred default, so an unregistered provider can never
            become usable by omission.
    """
    row = registry.get(provider)
    if row is None:
        raise SearchRightsRefusal(provider, SearchRightsRefusalKind.UNKNOWN_PROVIDER, status=None)
    return row


def require_composable_rights(
    provider: SearchProviderName,
    *,
    registry: Mapping[SearchProviderName, SearchProviderRights] = PROVIDER_RIGHTS,
) -> SearchProviderRights:
    """Return a provider's row only when a search family may query it.

    This is the one gate the composition path uses: a provider with no row is refused because
    nobody recorded its position, and a `refused` provider is refused because review said so. A
    `pending_review` provider passes, because an open review is not a refusal — its state stays
    visible on the row the caller receives.

    Args:
        provider: Provider a family is about to query.
        registry: Table to read; the reviewed constant unless an overlay was supplied.

    Returns:
        The provider's row, when the family may query the provider.

    Raises:
        SearchRightsRefusal: With kind `UNKNOWN_PROVIDER` when there is no row, and kind
            `RIGHTS_REFUSED` when the row's status is `SearchRightsStatus.REFUSED`. The message
            names the provider and its status only.
    """
    row = provider_rights(provider, registry=registry)
    if row.is_refused:
        raise SearchRightsRefusal(
            provider, SearchRightsRefusalKind.RIGHTS_REFUSED, status=row.status
        )
    return row


def composable_providers(
    *, registry: Mapping[SearchProviderName, SearchProviderRights] = PROVIDER_RIGHTS
) -> tuple[SearchProviderName, ...]:
    """Return the providers a family may query, in the port's documented priority order.

    Args:
        registry: Table to read; the reviewed constant unless an overlay was supplied.

    Returns:
        The source providers whose row is present and not refused, in `SOURCE_PROVIDERS` order, so a
        caller can show what the reviewed table allows before building anything.
    """
    return tuple(
        provider
        for provider in SOURCE_PROVIDERS
        if (row := registry.get(provider)) is not None and not row.is_refused
    )
