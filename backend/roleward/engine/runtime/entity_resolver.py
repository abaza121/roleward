"""Resolve one proposed mention against the reviewed catalog: reuse, new, ambiguous or split.

IDD §3.5 step 3 decides between "resolve to existing entity, propose new entity, or defer
ambiguity", and the IDD §12 helper table names the four answers this module returns: `reuse`, `new`,
`ambiguous` and `split`. `resolve_entity` is the deterministic, side-effect-free decision over the
reviewed vocabulary: it reads `KnowledgeCatalog`, returns a shortlist with its rationale, and writes
neither the shared catalog nor any learner record. Engine Spec §4.2's `resolve_entity` operation is
registered on the facade by `I1.25`; this module is the decision that operation will call.

Exact and bounded, never a substring search
-------------------------------------------
The lookup compares whole keys, never character substrings, and every key it asks about is anchored
on token boundaries of the mention:

* the whole mention is asked about first;
* if it matches nothing, contiguous token windows of it are asked about, longest first, up to
  `MAX_WINDOW_TOKENS` tokens;
* the longest matching window wins, so `ASP.NET Core dependency injection` resolves its own
  reviewed label and is never reduced to the shorter `dependency injection`;
* `DIP` is one key of its own, so it cannot decay into `DI` inside it, even though the two
  characters `di` appear in it.

A text `in`-comparison over normalised strings would do both of those wrong things, which is why
there is no such comparison here: the catalog is asked for exact keys and the answer is grouped by
key.

Bounds are explicit rather than silent. A mention longer than `MAX_SURFACE_CHARACTERS` or
`MAX_SURFACE_TOKENS` is refused with `INVALID_DOCUMENT` instead of being truncated, because the
caller is supposed to pass one mention — a label, an alias or a short phrase — and a truncated
mention would resolve to something the caller never wrote. The candidate-key set is at most 57 keys
for the widest permitted mention, and `KnowledgeCatalog` refuses more than `MAX_LOOKUP_KEYS`.

A shared surface is deferred, never chosen
------------------------------------------
`DI` is claimed by `skill:dependency-injection` (a technique) and by
`skill:aspnet-core-dependency-injection` (a framework implementation) in the reviewed seed. The
surface is therefore not a name with two candidates; it is one form with two meanings, and choosing
between them is a review decision (IDD §3.5 step 3 forbids merging on similarity; T06 requires the
ambiguity to be deferred and explainable). So:

* exactly one owner with one sense → `reuse`, and the result carries the stable canonical ID its
  claims already have;
* more than one owner → `ambiguous`, with every claim's canonical ID, kind, label, domain, context,
  sense, claim kind and review status, in a deterministic order;
* one owner claiming the form in more than one sense → `split`: the surface has to be separated by
  sense rather than treated as one synonym. The 0004 alias key holds one row per (key, entry,
  version), so today's tables cannot record one entry claiming one key twice; the rule is total for
  the seed and schema that can, and a test drives it through the port rather than the adapter;
* no claim at all → `new`, with no identifier: a new canonical ID is minted by a reviewed proposal,
  never by a resolver (ADR-004 D-04).

`context` is input to the decision but never a tie-breaker. Each candidate records whether the
reviewed context it was recorded in appears, on token boundaries, in the supplied context; that is
a diagnostic for the reviewer, and a shared surface stays `ambiguous` even when exactly one
candidate's context appears. Deciding that "this mention probably means the framework one" is
exactly the silent merge D-04 and the card's acceptance criteria forbid, and the reviewed `DI`
contexts are still restatements of the intended meaning rather than observable cues (CP8 pre-review
§6). Context is therefore carried, not decisive.

No inflation
------------
A resolution copies the entry's own kind, label and review status and adds nothing: it never
promotes a concept to a skill, never mints a level or a proficiency, and never states coverage or
maturity the seed does not record. A `pending_review` entry resolves as `pending_review`, and
`EntityResolution` has no field a level, coverage or hiring probability could occupy — a test pins
its field set so a later change has to be a deliberate interface change.

`reuse` is a lexical answer, not a semantic one: it says the reviewed catalog already names this
surface form and the mention should attach to that identifier. It does not say the mention's claim
is established, and the caller keeps the evidence question.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.ports.knowledge_catalog import (
    AliasClaimKind,
    CatalogClaim,
    KnowledgeCatalog,
    normalise_alias_key,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.knowledge_seed import Sense

#: Longest mention, in characters, one lookup accepts.
#:
#: A reviewed alias is a short phrase; the ceiling keeps one resolution's key set bounded and
#: refuses a passage rather than silently resolving part of it.
MAX_SURFACE_CHARACTERS: Final[int] = 256

#: Longest mention, in tokens, one lookup accepts.
MAX_SURFACE_TOKENS: Final[int] = 12

#: Longest contiguous token window of a mention that may be looked up.
#:
#: It bounds the candidate-key set at `12 + 11 + 10 + 9 + 8 + 7 = 57` keys for the widest permitted
#: mention, comfortably inside `KnowledgeCatalog.MAX_LOOKUP_KEYS`.
MAX_WINDOW_TOKENS: Final[int] = 6

#: Longest supplied context whose reviewed contexts are checked for support.
#:
#: Support never changes an outcome, so an over-long context simply records no support rather than
#: being scanned without a bound: the conservative direction, because absent support cannot promote
#: a claim.
MAX_CONTEXT_CHARACTERS: Final[int] = 4000

REUSE_RATIONALE: Final[str] = (
    "The reviewed catalog claims {surfaces} for one canonical entry, {canonical_id}; the stable "
    "identifier is reused as it stands."
)
AMBIGUOUS_RATIONALE: Final[str] = (
    "The reviewed catalog claims {surfaces} through {count} canonical entries ({owners}); the "
    "surface is shared, so the choice is deferred to review instead of being made here."
)
CONFLICTING_RATIONALE: Final[str] = (
    "The mention names {surface_count} reviewed surfaces ({surfaces}) claimed by {count} canonical "
    "entries ({owners}); the surfaces conflict, so the choice is deferred to review instead of "
    "being merged."
)
SPLIT_RATIONALE: Final[str] = (
    "The reviewed catalog claims {surfaces} for {canonical_id} in {count} different senses; the "
    "surface has to be split by sense rather than merged into one synonym."
)
NEW_RATIONALE: Final[str] = (
    "No reviewed canonical entry or alias claims {surface!r}; the proposal is new and needs a "
    "reviewed identifier before it can be used."
)


class ResolutionOutcome(StrEnum):
    """What one mention resolved to (IDD §12 helper table, Engine Spec §4.2 `resolve_entity`).

    Attributes:
        REUSE: Exactly one reviewed entry claims the matched surface in one sense.
        NEW: Nothing in the reviewed catalog claims the mention.
        AMBIGUOUS: More than one reviewed entry claims the matched surface.
        SPLIT: One reviewed entry claims the matched surface in more than one sense.
    """

    REUSE = "reuse"
    NEW = "new"
    AMBIGUOUS = "ambiguous"
    SPLIT = "split"


@dataclass(frozen=True, slots=True)
class ResolutionCandidate:
    """One reviewed claim on the matched surface, as the shortlist reports it.

    Everything here is copied from the catalog: the shortlist explains a deferral, it never argues
    for one candidate over another and never adds a judgement of its own.

    Attributes:
        canonical_id: Stable D-04 identifier of the entry that claims the surface (ADR-004 D-04).
        kind: Canonical kind the entry declares; a concept stays a concept.
        label: The entry's published label (IDD §3.2).
        domain: Domain slug the entry was reviewed in.
        status: Review lifecycle of the entry; a pending entry stays pending.
        claim: Whether the matched row is the entry's label or one of its aliases.
        text: Surface form as the seed wrote it, for display beside the match.
        context: Context the alias was recorded in, or `None` for a label claim.
        sense: Sense the alias names in that context, or `None` for a label claim.
        context_supported: Whether the reviewed context appears, on token boundaries, in the context
            the caller supplied. A diagnostic only; it never decides an outcome.
    """

    canonical_id: str
    kind: str
    label: str
    domain: str
    status: KnowledgeStatus
    claim: AliasClaimKind
    text: str
    context: str | None
    sense: Sense | None
    context_supported: bool

    def __post_init__(self) -> None:
        """Refuse a candidate that could not have come from a claim's own shape.

        Raises:
            ValueError: If an identifier, kind, label or domain is blank, or if the claim kind and
                the alias fields disagree. Each case is a defect in this module or the catalog, not
                a learner outcome.
        """
        for field, value in (
            ("canonical_id", self.canonical_id),
            ("kind", self.kind),
            ("label", self.label),
            ("domain", self.domain),
            ("text", self.text),
        ):
            if not value:
                raise ValueError(f"a resolution candidate needs a non-empty {field}")
        if self.claim is AliasClaimKind.LABEL:
            if self.context is not None or self.sense is not None:
                raise ValueError("a label candidate carries no alias context and no sense")
        elif self.context is None or self.sense is None:
            raise ValueError("an alias candidate carries the context and sense it was recorded in")


@dataclass(frozen=True, slots=True)
class EntityResolution:
    """The decision for one mention: its outcome, the matched surface, the shortlist and why.

    Attributes:
        surface_key: Normalised key the decision is about: the matching key when exactly one key
            matched, otherwise the whole mention's key — nothing matched, or several keys of the
            same length did and the decision is about the mention rather than one surface. It is
            catalog-shaped text, not the caller's payload.
        outcome: `reuse`, `new`, `ambiguous` or `split` (IDD §12).
        canonical_id: Stable identifier of the reused entry, or `None` when nothing was reused.
        kind: Canonical kind of the reused entry, or `None`.
        status: Review lifecycle of the reused entry, or `None`. Copied, never raised.
        shortlist: Every claim on the matched surface, in a deterministic order; empty only for
            `new`. It is what lets a reviewer see the deferral's evidence.
        rationale: One safe sentence naming the matched key or keys and the reason for the outcome.
            It never quotes the caller's raw text beyond the normalised keys.
        catalog_version: Reviewed catalog version the decision was made against, or `None` when the
            catalog holds nothing yet.
        context: The caller's context, echoed for the reviewer. It is never stored and never decided
            with.
    """

    surface_key: str
    outcome: ResolutionOutcome
    canonical_id: str | None
    kind: str | None
    status: KnowledgeStatus | None
    shortlist: tuple[ResolutionCandidate, ...]
    rationale: str
    catalog_version: int | None
    context: str | None

    def __post_init__(self) -> None:
        """Prove the result states exactly what its outcome allows.

        Raises:
            ValueError: If the matched key or rationale is blank, if a non-reuse outcome carries a
                canonical identifier, kind or status, if `new` carries a shortlist, if `reuse` or
                `ambiguous`/`split` carry none, if a `reuse` shortlist names another entry, or if an
                `ambiguous` shortlist names only one entry. Each case is a defect in this module.
        """
        if not self.surface_key or not self.rationale:
            raise ValueError("a resolution needs a matched key and a rationale")
        if self.outcome is ResolutionOutcome.NEW:
            if self.canonical_id is not None or self.kind is not None or self.status is not None:
                raise ValueError(
                    "an unknown mention carries no canonical identifier, kind or status"
                )
            if self.shortlist:
                raise ValueError("an unknown mention has no shortlist")
            return
        if not self.shortlist:
            raise ValueError("a resolved or deferred mention carries the claims it was decided on")
        if self.outcome is ResolutionOutcome.REUSE:
            if self.canonical_id is None or self.kind is None or self.status is None:
                raise ValueError(
                    "a reused mention carries its canonical identifier, kind and status"
                )
            if any(candidate.canonical_id != self.canonical_id for candidate in self.shortlist):
                raise ValueError("a reuse shortlist names only the reused entry")
            return
        if self.canonical_id is not None or self.kind is not None or self.status is not None:
            raise ValueError("a deferred mention carries no decided identifier, kind or status")
        owners = {candidate.canonical_id for candidate in self.shortlist}
        if self.outcome is ResolutionOutcome.AMBIGUOUS and len(owners) < 2:
            raise ValueError("an ambiguous mention has more than one claiming entry")
        if self.outcome is ResolutionOutcome.SPLIT and len(owners) != 1:
            raise ValueError("a split mention is one entry claiming more than one sense")

    @property
    def deferred(self) -> bool:
        """Report whether the decision needs review before it may be used.

        Returns:
            False only for `reuse`: every other outcome is a proposal that review has to decide.
        """
        return self.outcome is not ResolutionOutcome.REUSE


def resolve_entity(
    catalog: KnowledgeCatalog,
    *,
    surface: str,
    context: str | None = None,
) -> EntityResolution:
    """Resolve one proposed mention against the reviewed catalog.

    The mention is looked up as a whole key first and, failing that, as contiguous token windows of
    it, longest first; the longest match decides. Only exact keys are compared, so no reviewed key
    can match part of another key's text.

    Args:
        catalog: Read-only reviewed catalog, seeded from the committed seed document.
        surface: The mention to resolve: a label, an alias or a short phrase a requirement or CV
            used. It is not a passage; a mention beyond the documented bounds is refused.
        context: Optional surrounding text the mention appeared in, for example the requirement
            sentence or the configuration section. It is recorded with each candidate's support flag
            and echoed in the result, but it never breaks a tie.

    Returns:
        The outcome, the matched key, the reviewed claims behind it and the rationale.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the mention is empty, longer than
            `MAX_SURFACE_CHARACTERS` or longer than `MAX_SURFACE_TOKENS`. The detail names the field
            and the limit and never quotes the mention.
        InvalidDocumentFailure: If the stored catalog row cannot be decoded as reviewed content.
    """
    key = normalise_alias_key(surface)
    _require_resolvable(surface, key)
    tokens = tuple(key.split(" "))
    context_tokens = _context_tokens(context)
    keys = _candidate_keys(tokens)
    claims = catalog.claims_for_keys(keys)
    match = _longest_match(keys, claims.claims)
    if not match.claims:
        return EntityResolution(
            surface_key=key,
            outcome=ResolutionOutcome.NEW,
            canonical_id=None,
            kind=None,
            status=None,
            shortlist=(),
            rationale=NEW_RATIONALE.format(surface=key),
            catalog_version=claims.catalog_version,
            context=context,
        )
    surface_key = match.keys[0] if len(match.keys) == 1 else key
    surfaces = _surfaces(match.keys)
    candidates = tuple(
        sorted(
            (_candidate(claim, context_tokens) for claim in match.claims),
            key=_candidate_order,
        )
    )
    owners = sorted({candidate.canonical_id for candidate in candidates})
    senses = {candidate.sense for candidate in candidates if candidate.sense is not None}
    if len(owners) > 1:
        shared = AMBIGUOUS_RATIONALE.format(
            surfaces=surfaces, count=len(owners), owners=", ".join(owners)
        )
        conflicting = CONFLICTING_RATIONALE.format(
            surface_count=len(match.keys),
            surfaces=surfaces,
            count=len(owners),
            owners=", ".join(owners),
        )
        return EntityResolution(
            surface_key=surface_key,
            outcome=ResolutionOutcome.AMBIGUOUS,
            canonical_id=None,
            kind=None,
            status=None,
            shortlist=candidates,
            rationale=shared if len(match.keys) == 1 else conflicting,
            catalog_version=claims.catalog_version,
            context=context,
        )
    reusable = candidates[0]
    if len(senses) > 1:
        return EntityResolution(
            surface_key=surface_key,
            outcome=ResolutionOutcome.SPLIT,
            canonical_id=None,
            kind=None,
            status=None,
            shortlist=candidates,
            rationale=SPLIT_RATIONALE.format(
                surfaces=surfaces, canonical_id=reusable.canonical_id, count=len(senses)
            ),
            catalog_version=claims.catalog_version,
            context=context,
        )
    return EntityResolution(
        surface_key=surface_key,
        outcome=ResolutionOutcome.REUSE,
        canonical_id=reusable.canonical_id,
        kind=reusable.kind,
        status=reusable.status,
        shortlist=candidates,
        rationale=REUSE_RATIONALE.format(surfaces=surfaces, canonical_id=reusable.canonical_id),
        catalog_version=claims.catalog_version,
        context=context,
    )


def _require_resolvable(surface: str, key: str) -> None:
    """Refuse a mention the bounded lookup cannot answer honestly.

    Args:
        surface: The mention exactly as the caller supplied it.
        key: Its normalised lookup key.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the key is empty, the mention is longer than
            `MAX_SURFACE_CHARACTERS` or it carries more than `MAX_SURFACE_TOKENS` tokens. The
            mention is not quoted in the failure; the field and the limit are.
    """
    if not key:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "The mention is empty after normalisation, so there is nothing to resolve.",
            details={"field": "surface"},
        )
    if len(surface) > MAX_SURFACE_CHARACTERS:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "The mention is longer than one bounded lookup accepts; resolve the mention itself, "
            "not the passage it appeared in.",
            details={"field": "surface", "limit": MAX_SURFACE_CHARACTERS},
        )
    tokens = key.count(" ") + 1
    if tokens > MAX_SURFACE_TOKENS:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "The mention carries more tokens than one bounded lookup accepts; resolve the mention "
            "itself, not the passage it appeared in.",
            details={"field": "surface", "limit": MAX_SURFACE_TOKENS},
        )


def _candidate_keys(tokens: Sequence[str]) -> tuple[str, ...]:
    """Build the exact keys one mention may match, longest first.

    Args:
        tokens: Normalised tokens of the mention.

    Returns:
        The whole mention's key followed by every contiguous token window of it, in descending
        length and then ascending start position, with duplicates removed. The widest permitted
        mention produces 57 keys.
    """
    longest = min(len(tokens), MAX_WINDOW_TOKENS)
    keys: dict[str, None] = {}
    for length in range(longest, 0, -1):
        for start in range(len(tokens) - length + 1):
            keys.setdefault(" ".join(tokens[start : start + length]), None)
    return tuple(keys)


@dataclass(frozen=True, slots=True)
class _Match:
    """The claims one mention matched, and the keys that carried them.

    Attributes:
        keys: Matched keys of the winning length, in lookup order. More than one means the mention
            named several reviewed surfaces of the same length, which is a conflict rather than one
            shared surface.
        claims: Every claim on those keys, in lookup order and then catalog order.
    """

    keys: tuple[str, ...]
    claims: tuple[CatalogClaim, ...]


def _longest_match(keys: Sequence[str], claims: Sequence[CatalogClaim]) -> _Match:
    """Select the claims on the longest matching key(s) of one mention.

    Args:
        keys: Candidate keys in lookup order, longest first.
        claims: Every claim the catalog returned for those keys.

    Returns:
        The matched keys of the longest length that matched anything and every claim on them; both
        empty when no key matched. Two different keys of the same length can both match, which is
        why the length is compared rather than the first hit: the mention then named two reviewed
        surfaces and neither may be dropped.
    """
    by_key: dict[str, list[CatalogClaim]] = {}
    for claim in claims:
        by_key.setdefault(claim.key, []).append(claim)
    matching = tuple(key for key in keys if key in by_key)
    if not matching:
        return _Match(keys=(), claims=())
    longest = max(key.count(" ") + 1 for key in matching)
    matched_keys = tuple(key for key in matching if key.count(" ") + 1 == longest)
    return _Match(
        keys=matched_keys,
        claims=tuple(claim for key in matched_keys for claim in by_key[key]),
    )


def _surfaces(keys: Sequence[str]) -> str:
    """Render matched keys for a rationale sentence.

    Args:
        keys: Matched keys, in lookup order.

    Returns:
        The quoted keys, comma-separated, so a reviewer can see which reviewed surfaces matched.
    """
    return ", ".join(repr(key) for key in keys)


def _candidate(claim: CatalogClaim, context_tokens: Sequence[str]) -> ResolutionCandidate:
    """Render one catalog claim as a shortlist candidate.

    Args:
        claim: Reviewed claim on the matched surface.
        context_tokens: Normalised tokens of the caller's context, empty when none was supplied.

    Returns:
        The candidate with its context-support diagnostic.
    """
    return ResolutionCandidate(
        canonical_id=claim.canonical_id,
        kind=claim.kind,
        label=claim.label,
        domain=claim.domain,
        status=claim.status,
        claim=claim.claim,
        text=claim.text,
        context=claim.context,
        sense=claim.sense,
        context_supported=_context_supports(claim.context, context_tokens),
    )


def _candidate_order(candidate: ResolutionCandidate) -> tuple[str, str, str, str]:
    """Sort shortlist candidates deterministically.

    Args:
        candidate: Candidate to sort.

    Returns:
        A key ordering by canonical identifier, then claim kind, sense and context, so the same
        catalog always produces the same shortlist.
    """
    return (
        candidate.canonical_id,
        candidate.claim.value,
        "" if candidate.sense is None else candidate.sense.value,
        candidate.context or "",
    )


def _context_tokens(context: str | None) -> tuple[str, ...]:
    """Normalise the caller's context into tokens for the support diagnostic.

    Args:
        context: Supplied context, or `None`.

    Returns:
        The normalised tokens, or an empty tuple when no context was supplied or it is longer than
        `MAX_CONTEXT_CHARACTERS`: an over-long context records no support, which can never promote a
        claim because support is diagnostic only.
    """
    if context is None or len(context) > MAX_CONTEXT_CHARACTERS:
        return ()
    key = normalise_alias_key(context)
    return () if not key else tuple(key.split(" "))


def _context_supports(claim_context: str | None, context_tokens: Sequence[str]) -> bool:
    """Report whether a reviewed context appears in the supplied context on token boundaries.

    Args:
        claim_context: Context the claim was recorded in, or `None` for a label claim.
        context_tokens: Normalised tokens of the supplied context.

    Returns:
        True only when the reviewed context's token sequence appears contiguously in the supplied
        context. The reviewed context text is the only text compared, so this cannot be satisfied by
        the mention itself.
    """
    if claim_context is None or not context_tokens:
        return False
    needle = tuple(normalise_alias_key(claim_context).split(" "))
    if not needle or len(needle) > len(context_tokens):
        return False
    return any(
        tuple(context_tokens[start : start + len(needle)]) == needle
        for start in range(len(context_tokens) - len(needle) + 1)
    )
