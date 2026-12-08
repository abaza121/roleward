"""The compatible-reuse signature of one analysis request, and the decision that reads it.

A02 admits work under a replay key, and A06 will let a later request join an analysis that already
committed the same work. Those are two different questions, and answering both with one value is how
a system starts handing one request another request's result: a replay key states "this caller
already asked for this", while reusable work states "these exact pins produced this result".
`compatibility_digest` publishes the second value from pins the application already reviewed, and
`assess_reuse` reads it against one stored candidate to answer `eligible` or one closed refusal.
Nothing here reads a clock, a file, a socket, a database, a provider or a model, and nothing here
names an idempotency key.

**The digest covers every pin, and nothing else.** Owner, journey, kind, each pinned source
identity, the requirement-scope digest, the catalog, prompt, schema and policy identities, the model
profile and the excluded sources are hashed as canonical JSON with sorted keys, so the same pins in
any order — and a pin supplied twice — produce the same lowercase hexadecimal digest. A change in
any one of them produces a different digest, which is what makes a version bump mean something: a
result produced under another prompt, rubric, catalog or model profile cannot be read as this
request's answer.

**The digest carries no text.** A pin is an identifier, a version and a content hash: no source
text, excerpt, prompt, provider payload or model output enters the document, so a digest can be
logged, compared and stored beside a run without reproducing the private material it describes
(LKRES §7). A content hash is the one opaque member, and it is a hash, never the content.

**Reuse is not replay.** `open_run` answers `REPLAY` for a caller that presents the key its own run
was pinned under, and returns that run's rendered result unchanged. `assess_reuse` never sees a key,
never sees a request document and never returns a stored result; it answers whether a *different*
request may adopt an existing committed run because every pin matches. The decisions are
deliberately disjoint, so a compatibility question cannot be satisfied by a replay lookup, nor a
replay by a matching signature.

**Eligibility fails closed and says why.** A candidate is eligible only when it exists, its pins
hash to the requested digest, its status is `complete`, its result is committed, no revoked source
touches what it read or excluded, it is not deleted and its owner and journey match. Every other
answer is `eligible=False` with the most specific closed reason, and it names no run identifier, so
a refused candidate — in particular a foreign one — cannot be acted on by accident. A queued,
running, partial, needs-input, failed or interrupted candidate is never eligible even when its pins
match exactly, because an incomplete result cannot satisfy another step's dependency (plan §3
"Persistence, provider and rollout").

**Authority belongs to the caller's read.** Revocation and deletion arrive on `ExistingWork` and are
never inferred here: this module holds no store, so the application reads the authoritative source
state and passes the revoked identifiers and the deletion flag with the candidate. A refusal is a
statement about a candidate the caller already read, never a claim about the store.

**Refusals are values, never exceptions.** A decision is data a caller branches on, so an unknown
candidate, a stale pin and a foreign scope are all ordinary answers. The one contradiction refused
structurally is a self-inconsistent decision — eligible while naming a refusal reason, eligible
without a run identifier, or refused while naming one — because no caller could act on it honestly.

Deliberately not here: no store, no admission, no worker, no route, no retry, no replay key, no
splitting strategy and no new contract. D05 consumes this decision when it selects committed child
work, and A06 reconciles the minimal admission digest A02 computes with the full signature published
here; neither wiring belongs in this module.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from roleward.engine.ports.store import payload_content_hash

#: Closed analysis kinds whose committed results may be compared and reused.
#:
#: A digest is only meaningful inside one kind: the same pinned sources analysed for the advert, for
#: the gap derivation and for the combined review are three results, never one, so `kind` is part of
#: every signature and a candidate of another kind can never match.
type AnalysisKind = Literal["job", "review", "gaps"]

#: Closed status vocabulary one existing candidate can be read at, mirroring the durable run states.
#:
#: `complete` is the only reusable member. The asynchronous members (`queued`, `running`) and the
#: unfinished ones (`partial`, `needs_input`) may still finish, and the terminal failures (`failed`,
#: `interrupted`) never will; all six are ineligible, and each is reported as `incomplete` so the
#: reason never implies which of them the row is in.
type ExistingWorkStatus = Literal[
    "queued",
    "running",
    "complete",
    "partial",
    "needs_input",
    "failed",
    "interrupted",
]

#: Closed reason accompanying one reuse decision, most specific first in the documented precedence.
#:
#: `exact_match` is the only reason an eligible decision carries. The others are refusals: no
#: candidate at all, a different pin set, an unfinished or uncommitted result, a withdrawn source, a
#: deleted row and another owner's or journey's scope. The vocabulary is closed because A06 and D05
#: branch on it and a status read may show it, so an open string would make both a guess.
type ReuseReason = Literal[
    "exact_match",
    "no_candidate",
    "incomplete",
    "not_committed",
    "stale_pins",
    "revoked_source",
    "deleted",
    "foreign_scope",
]


@dataclass(frozen=True, slots=True)
class SourcePin:
    """One exact source version a request read, with the hash that fixes its content.

    `source_id` and `snapshot_id` are separate fields because they answer different questions: which
    source record the work is about, and which immutable version of it was read. Both use the
    repository's `source:<uuid7>` grammar, and neither is a "latest" reference — a request that read
    version 2 of a snapshot pins version 2 even after the snapshot advances (LKRES §3).

    Attributes:
        source_id: Source record identifier the pinned snapshot belongs to.
        snapshot_id: Exact snapshot identifier whose text the request read.
        version: Source version the snapshot carries, as a positive integer.
        content_hash: Lowercase hexadecimal SHA-256 of the snapshot text the request consumed. It
            is what makes "same version, different bytes" detectable without carrying the bytes, and
            it is the only opaque member of a pin.
    """

    source_id: str
    snapshot_id: str
    version: int
    content_hash: str


@dataclass(frozen=True, slots=True)
class CompatibilityPins:
    """Every input a committed result must share before another request may reuse it.

    The value is built by the application service from records it already resolved under its
    authenticated scope, and it is deliberately flat and JSON-shaped: identifiers, versions and
    hashes only, so the same pins can be rendered canonically, compared and logged. The owner and
    journey are pins like any other here, which is why a candidate from another account can never
    hash to the same digest even before `assess_reuse` reports it as foreign.

    Attributes:
        owner_id: Authenticated owner the request belongs to.
        journey_id: `journey:<uuid7>` identifier the request is scoped to.
        kind: Analysis kind whose result the request asks for.
        input_pins: Exact source versions the request reads, in any order and possibly repeated; the
            digest sorts and deduplicates them by `(source_id, snapshot_id, version, content_hash)`.
        requirement_scope_digest: Digest of the requirement scope the request pinned, so a review of
            another requirement set is a different request even over the same sources.
        catalog_version: Version of the knowledge catalog the request resolves against.
        prompt_version: Version of the prompt the request would send, or `None` when the kind calls
            no model; a prompt change invalidates a committed result.
        schema_version: Version of the response document the request would validate.
        policy_version: Version of the analysis or rubric policy the request applies, or `None` when
            the kind has no policy of its own.
        model_profile: Configured model profile the request would call, because a result produced
            under another profile is not the answer this request would get.
        excluded_source_ids: Sources the learner deselected, in any order and possibly repeated. A
            withdrawn source stays part of the signature, so reusing work that read or excluded it
            can be refused rather than silently re-permitted (LKRES §6).
    """

    owner_id: str
    journey_id: str
    kind: AnalysisKind
    input_pins: tuple[SourcePin, ...]
    requirement_scope_digest: str
    catalog_version: int
    prompt_version: str | None
    schema_version: int
    policy_version: str | None
    model_profile: str
    excluded_source_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ExistingWork:
    """One stored candidate a reuse decision is asked about, as the authoritative read states it.

    Every field is what the application read, not what this module derives: the pins the candidate
    was recorded with, its durable status, whether its result is committed, the sources the
    authoritative read reports as revoked, and whether the row is deleted. Passing the revocation
    and the deletion flag in keeps this module free of a store while still letting a withdrawn or
    erased candidate fail closed.

    Attributes:
        run_id: `run:<uuid7>` identifier of the existing run, reported only by an eligible decision.
        pins: Pins the candidate was recorded with; compared by digest, never by raw equality, so
            order and repeats cannot change the answer.
        status: Durable status of the candidate; only `complete` can be reused.
        result_committed: Whether the candidate's validated result document is committed. It is
            independent of `status`, because a row can finish running before its result commits.
        revoked_source_ids: Sources the authoritative read reports as withdrawn for this candidate,
            in any order. One that intersects what the candidate read or excluded refuses reuse.
        deleted: Whether the candidate's row is deleted; that outranks every other refusal.
    """

    run_id: str
    pins: CompatibilityPins
    status: ExistingWorkStatus
    result_committed: bool
    revoked_source_ids: tuple[str, ...] = ()
    deleted: bool = False


@dataclass(frozen=True, slots=True)
class ReuseDecision:
    """The answer to one compatibility question: reuse this run, or one closed reason why not.

    The value states its own consistency, so a caller never has to guess whether `run_id` is usable:
    an eligible decision names the run it may adopt, and a refusal names none. That asymmetry is
    deliberate — echoing a foreign, deleted or stale identifier back to a caller that was just
    refused would hand it something it may not act on.

    Attributes:
        eligible: Whether the candidate may be adopted for the requested pins.
        run_id: Run identifier to reuse when eligible, or `None` for every refusal.
        reason: `exact_match` when eligible, otherwise the most specific closed refusal.
    """

    eligible: bool
    run_id: str | None
    reason: ReuseReason

    def __post_init__(self) -> None:
        """Refuse a decision that contradicts itself before a caller can act on it.

        Raises:
            ValueError: If `eligible` does not agree with `reason`, if an eligible decision names no
                run identifier, or if a refusal names one. Each would leave a caller unable to tell
                whether the run may be used.
        """
        if self.eligible != (self.reason == "exact_match"):
            raise ValueError(
                "a reuse decision is eligible exactly when its reason is exact_match; any other "
                "reason is a refusal and every refusal is ineligible."
            )
        if self.eligible and (self.run_id is None or not self.run_id.strip()):
            raise ValueError("an eligible reuse decision names the run it authorises reusing")
        if not self.eligible and self.run_id is not None:
            raise ValueError(
                "a refused reuse decision names no run; a stale, deleted or foreign identifier "
                "must not travel with a refusal a caller could act on."
            )


def compatibility_digest(pins: CompatibilityPins) -> str:
    """Return the stable SHA-256 signature of one request's pins.

    Args:
        pins: Reviewed pins of one request, in any order and possibly repeating a source pin or an
            excluded identifier. No idempotency key, replay alias or request document is read,
            because none of them is part of this value.

    Returns:
        Sixty-four lowercase hexadecimal characters: SHA-256 over the canonical JSON document
        `_digest_document` renders. The same pins in any order, with or without a repeated pin,
        return the same value, and any changed pin returns a different one.
    """
    return payload_content_hash(_digest_document(pins))


def assess_reuse(pins: CompatibilityPins, candidate: ExistingWork | None) -> ReuseDecision:
    """Decide whether one existing run may be reused for the requested pins.

    The checks run from the most specific authoritative fact to the least: existence, scope,
    deletion, revocation, pins, status and commit. A refusal therefore reports the state that
    disqualifies the candidate rather than a generic mismatch, and a candidate whose pins differ is
    only called `stale_pins` once it is known to be this owner's, this journey's, undeleted and
    untouched by revocation.

    Args:
        pins: Pins of the request asking for a result.
        candidate: The stored candidate read under the same scope, or `None` when no run matched the
            request's scope and kind.

    Returns:
        An eligible decision naming the candidate's run, or an ineligible decision carrying the most
        specific closed reason and no run identifier.
    """
    if candidate is None:
        return _refused("no_candidate")
    # Scope is checked first: a foreign row is not a near match whose pins merely drifted, and its
    # identifier must never be reported to a caller that may not read it (D-06).
    if candidate.pins.owner_id != pins.owner_id or candidate.pins.journey_id != pins.journey_id:
        return _refused("foreign_scope")
    if candidate.deleted:
        return _refused("deleted")
    # Revocation is checked before the digest so the reason states the authoritative fact: a result
    # derived from withdrawn material cannot be adopted, even when every version still matches.
    if _touches_revoked_source(pins, candidate):
        return _refused("revoked_source")
    if compatibility_digest(candidate.pins) != compatibility_digest(pins):
        return _refused("stale_pins")
    # Status is checked before the commit flag: an unfinished row may still commit its result, while
    # a finished row that committed nothing will never become the result this request needs.
    if candidate.status != "complete":
        return _refused("incomplete")
    if not candidate.result_committed:
        return _refused("not_committed")
    return ReuseDecision(eligible=True, run_id=candidate.run_id, reason="exact_match")


def _digest_document(pins: CompatibilityPins) -> dict[str, object]:
    """Render one pin set as the canonical JSON document the digest hashes.

    The document keys are this digest's own vocabulary. Renaming one is a digest change like any
    other, so the vocabulary is stated once here rather than repeated at every call site. Every
    value is an identifier, a version or a content hash; no source text, prompt or model output can
    enter the document because no pin field can hold one.

    Args:
        pins: Pins to render. Source pins and excluded identifiers are normalised here, so the
            document depends on the set of pins and never on the caller's order.

    Returns:
        A JSON-shaped mapping ready for the repository's one canonical encoder.
    """
    return {
        "owner_id": pins.owner_id,
        "journey_id": pins.journey_id,
        "kind": pins.kind,
        "input_pins": [
            {
                "source_id": pin.source_id,
                "snapshot_id": pin.snapshot_id,
                "version": pin.version,
                "content_hash": pin.content_hash,
            }
            for pin in _canonical_source_pins(pins.input_pins)
        ],
        "requirement_scope_digest": pins.requirement_scope_digest,
        "catalog_version": pins.catalog_version,
        "prompt_version": pins.prompt_version,
        "schema_version": pins.schema_version,
        "policy_version": pins.policy_version,
        "model_profile": pins.model_profile,
        "excluded_source_ids": list(_canonical_identifiers(pins.excluded_source_ids)),
    }


def _canonical_source_pins(pins: Sequence[SourcePin]) -> tuple[SourcePin, ...]:
    """Return the source pins sorted and deduplicated by their documented identity tuple.

    Args:
        pins: Source pins a caller supplied, in any order and possibly repeated.

    Returns:
        Each distinct `(source_id, snapshot_id, version, content_hash)` once, in ascending order, so
        two callers that read the same sources in another order hold the same digest.
    """
    distinct = {(pin.source_id, pin.snapshot_id, pin.version, pin.content_hash) for pin in pins}
    return tuple(
        SourcePin(
            source_id=source_id,
            snapshot_id=snapshot_id,
            version=version,
            content_hash=content_hash,
        )
        for source_id, snapshot_id, version, content_hash in sorted(distinct)
    )


def _canonical_identifiers(values: Sequence[str]) -> tuple[str, ...]:
    """Return one identifier collection sorted and deduplicated.

    Args:
        values: Identifiers a caller supplied, in any order and possibly repeated.

    Returns:
        The distinct identifiers in ascending order, so the same excluded set always renders to the
        same digest input.
    """
    return tuple(sorted(set(values)))


def _touches_revoked_source(pins: CompatibilityPins, candidate: ExistingWork) -> bool:
    """Report whether a revoked source appears among what this work read or excluded.

    The candidate's own pins and exclusions are the primary question, and the requested pins are
    checked as well: a request that names a withdrawn source must fail closed rather than adopt
    work that happened to be recorded before the withdrawal. Because a matching digest implies
    identical source sets, the wider check can never refuse an otherwise eligible match.

    Args:
        pins: Pins of the request asking for a result.
        candidate: Stored candidate with the revocation list the authoritative read returned.

    Returns:
        True when one revoked identifier is a pinned input source or an excluded source of either
        pin set, and False otherwise — including the ordinary case where the candidate's revocation
        list names sources this work never touched.
    """
    revoked = set(candidate.revoked_source_ids)
    if not revoked:
        return False
    touched = {pin.source_id for pin in candidate.pins.input_pins}
    touched.update(pin.source_id for pin in pins.input_pins)
    touched.update(candidate.pins.excluded_source_ids)
    touched.update(pins.excluded_source_ids)
    return not revoked.isdisjoint(touched)


def _refused(reason: ReuseReason) -> ReuseDecision:
    """Build one refusal that states a closed reason and names no run.

    Args:
        reason: Reason the candidate cannot be reused. It is never `exact_match`; the decision's own
            invariant refuses that contradiction.

    Returns:
        An ineligible decision with no run identifier, so a refused candidate's identifier never
        reaches a caller that may not act on it.
    """
    return ReuseDecision(eligible=False, run_id=None, reason=reason)
