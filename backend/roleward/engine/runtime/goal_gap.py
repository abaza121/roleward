"""Derive the goal gap: what a goal needs, less the coverage accepted evidence gives it (I5.04).

ADR-014 §4 defines the gap as the goal's targets plus their `HAS_PREREQUISITE` closure, minus
accepted evidence **at the target's stated depth and scope**. IDD §5.4 repeats the four states the
report may name and the two rules that carry its honesty: "Narrow or partial evidence leaves the
skill in the gap", and a self-report is never evidence. This module is that derivation and nothing
else — it reads a pinned goal, a pinned profile, one store's records and the reviewed catalogue, and
returns one `GoalGap`.

What the derivation decides, and where each rule lives
-----------------------------------------------------
* **The closure is read through the catalogue, never parsed here.** `_closure` starts from the
  goal's targets and walks `GoalCatalog.prerequisites_of` transitively, so the reviewed graph
  document is the only source of an edge (ADR-009; plan §7.4). Each skill appears once, and a
  prerequisite no target names is labelled with the basis *and depth* of the target that pulled it
  in: the foundation is required for the same reason and to the same depth as the thing it supports,
  and inventing a smaller depth for it would state a rule the reviewed material does not.
* **A shared prerequisite is labelled deterministically.** When several targets pull in one
  prerequisite, its label order decides: the strongest basis wins, then the stronger priority, then
  the lower target identifier. A skill that is itself a goal target never takes a prerequisite's
  label — it keeps its own basis, because relabelling a learner-added target as an employer
  requirement would fabricate provenance (D-27).
* **Coverage reuses the evidence policy rather than restating it.** A record demonstrates a skill
  only when `can_support_demonstration` accepts it (supporting direction, a judged method, and
  either an unassisted pass or the labelled assisted tier ADR-017 decision 3 admits), the
  evaluation that minted it published `met`, and its objective's depth covers the target's. A
  `partially_met` verdict, an unlabelled hinted answer and a reading completion therefore never
  reach `evidenced`. This module adds no assistance rule of its own: the contract is the one place
  that decides which assistance may demonstrate, so the gap cannot drift from the projection.
  Records a retired review withdrew are removed through `retracted_evidence`, the same helper the
  I4.03 fold uses, so the two folds cannot disagree about which records are live.
* **Depth is one documented rule of data.** `depth_covers` answers exact equality, plus the single
  compound reviewed depth `"explain and apply"` covering `"explain"` and `"apply"`. Nothing else is
  inferred; an unknown pair is "does not cover", because a semantic ordering over free-text depths
  would be a rule no specification states.
* **Every required objective, not most of them.** The objectives addressing a skill are the current
  `objective:` records whose target is that skill, and a skill is `evidenced` only when each of them
  has an accepted demonstration at the required depth — the conservative all-required rule. A skill
  no objective record addresses is covered by any demonstrating record for the skill, because there
  is no objective to check and the record is the only statement of what was assessed.

States, literally as the contract's own docstring defines them
-------------------------------------------------------------
`evidenced` as above; else `self_reported` when the saved profile lists the skill at any level (a
claim, never evidence: D-26); else `missing` when the journey holds any evidence record about the
skill that survived retraction, because work exists and it does not cover the target; else
`unknown`, because nothing was gathered and nothing was claimed, and an omission never reads as a
confirmed gap (IDD §5.1; T04).

Scope, versions and the cache
-----------------------------
The journey comes from `Scope`, never from a payload. The report pins the goal version it read, the
graph version the closure was actually read from, the profile version whose self-reports produced
its `self_reported` states, the evidence policy version the coverage was decided under and the
journal `watermark` its records were read at. It is stored as one `goal_gap` row keyed by those four
versions: a second derivation whose document is byte-identical returns the stored row and reads no
clock, while a changed record set at the same pins replaces the row rather than serving stale
coverage.

Two composition notes explain why the pins are read the way they are. The goal and the profile
travel through their own versioned stores, because each is addressed by a version the report must be
able to re-read and neither store exposes a transaction to the caller (`GoalStore`,
`SkillProfileStore`). The derivation's *records*, by contrast, arrive from the gap store in one read
transaction together with the watermark, which is the property that matters: a report whose
watermark did not cover its own inputs would claim a journal head it never read. That is also why
this service holds no separate `RecordStore`: reading evidence, objectives and the head through
three calls would break exactly that property. The read carries the evaluation and observation rows
as well, because without the evaluation aggregate nothing could demonstrate, and without the
observations a record a retired review withdrew would still count.

Two refusals, and what this module never does
--------------------------------------------
A goal target the reviewed catalogue does not hold is `UNKNOWN_REFERENCE` naming the skill, because
a gap over an unknown node cannot be honest (ADR-014 §9): the goal page renders such a target as not
covered and no item is invented for it. A journey whose owner holds no profile version cannot be
reported at all — `NO_PROFILE_MESSAGE` says why — because the document must name the profile it
read and `GoalGap.profile_version` has no "absent" member.

Nothing here writes SQL, opens a connection, mints an identifier, reads wall-clock time, calls a
model, or writes a skill-state, evidence, profile or goal row. The adapter owns the statements and
the short transactions, exactly as `readiness.py` splits its responsibilities.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final, Protocol

from roleward.engine.contracts.assessment import EventWatermark, Observation
from roleward.engine.contracts.base import PolicyVersion
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome
from roleward.engine.contracts.evidence import (
    EVIDENCE_POLICY_VERSION,
    Evidence,
    can_support_demonstration,
)
from roleward.engine.contracts.goal import Goal, GoalTarget, TargetBasis
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapItem, GoalGapState
from roleward.engine.contracts.ids import EvidenceId, ObjectiveId, SkillId
from roleward.engine.contracts.planning import LearningObjective, ObjectiveDepth
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import SelfReportedLevel, SkillProfileVersion
from roleward.engine.ports.store import (
    GoalStore,
    NotFoundFailure,
    SkillProfileStore,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.evidence import (
    AcceptedEvidence,
    ProjectionRecords,
    retracted_evidence,
)
from roleward.engine.runtime.goal import LEARNER_UNSTATED_TARGET_DEPTH, UNSTATED_TARGET_DEPTH
from roleward.engine.runtime.goal_catalog import GoalCatalog
from roleward.engine.runtime.operation_registry import (
    DERIVE_GOAL_GAP,
    DeriveGoalGapPayload,
    OperationHandler,
    OperationRequest,
)

#: Value the `projections.kind` column holds for one stored goal gap (migration 0006).
#:
#: Migration 0006 states the closed `kind` vocabulary, and the engine names the value its adapter
#: writes, exactly as `SKILL_STATE_PROJECTION_KIND` does for the I4.03 family.
GOAL_GAP_PROJECTION_KIND: Final[str] = "goal_gap"

#: Evidence scope the gap is decided at: the journey's objective scope.
#:
#: The assessment composition states one scope for every record it mints, and a coverage report can
#: only compare like with like, so a record gathered at another scope never demonstrates a target.
#: The value is restated rather than imported because an engine module may not import
#: `roleward.api.composition` (see `tests/architecture/test_boundaries.py`), and a gap test pins the
#: literal so a change to either copy shows up as a failing coverage case rather than as silence.
GOAL_GAP_EVIDENCE_SCOPE: Final[str] = "objective"

#: The one compound reviewed depth the depth comparison knows about.
COMPOUND_DEPTH: Final[str] = "explain and apply"

#: Single depths the compound reviewed depth covers: the whole of the gap's extra knowledge.
#:
#: Objectives and targets carry free-text depths and no specification enumerates them, so the depth
#: rule cannot be an ordering: `"explain and apply"` names both halves and therefore covers each of
#: them, and every other pair is decided by exact equality alone.
_COVERED_BY_COMPOUND: Final[Mapping[str, frozenset[str]]] = MappingProxyType(
    {COMPOUND_DEPTH: frozenset({"explain", "apply"})}
)

#: Target depths that state no depth at all, so any accepted demonstration covers them.
#:
#: `GoalTarget.depth` is required while the reviewed material behind a target may state nothing, so
#: I5.02 and I5.03 record one of these two fixed sentences instead of inventing a depth. A source
#: that stated no depth asked for no particular one, which leaves the depth rule nothing to compare.
UNSTATED_TARGET_DEPTHS: Final[frozenset[str]] = frozenset(
    {UNSTATED_TARGET_DEPTH, LEARNER_UNSTATED_TARGET_DEPTH}
)

#: Strength order of a target basis, used only to choose the label one shared prerequisite takes.
#:
#: An employer requirement is the only *stated* basis (D-27), so it comes first. The three template
#: bases are equally inferred and their order here is a deterministic tie-break rather than a claim
#: that one is stronger. `learner_added` comes last: it is the learner's own wish, not something the
#: goal's source asked for.
_BASIS_STRENGTH: Final[Mapping[TargetBasis, int]] = MappingProxyType(
    {
        TargetBasis.JOB_REQUIREMENT: 0,
        TargetBasis.ROLE_TEMPLATE: 1,
        TargetBasis.PROJECT_TEMPLATE: 2,
        TargetBasis.STACK_TEMPLATE: 3,
        TargetBasis.LEARNER_ADDED: 4,
    }
)

#: Priority order used as the second of the three label tie-breaks.
#:
#: It restates the closed ordering `requirement.priority` already carries — essential, desirable,
#: uncertain (PRD US-02) — because the goal runtime keeps its own copy of that order private to
#: `goal.py`, and this module must reach the same decision without importing a private name.
_PRIORITY_ORDER: Final[Mapping[RequirementPriority, int]] = MappingProxyType(
    {
        RequirementPriority.ESSENTIAL: 0,
        RequirementPriority.DESIRABLE: 1,
        RequirementPriority.UNCERTAIN: 2,
    }
)

#: Text a derivation refuses a journey whose owner holds no profile version with.
#:
#: The report pins the profile version whose self-reports produced its `self_reported` states, and
#: `GoalGap.profile_version` is a positive version with no "absent" member. Inventing version 1 for
#: a profile nobody saved would state a self-report the learner never made, so the derivation
#: refuses instead. The onboarding rail commits the profile before it creates the journey, so a
#: journey that reaches this refusal is one whose steps ran out of order.
NO_PROFILE_MESSAGE: Final[str] = (
    "the journey's owner has saved no skill profile version, so the goal gap cannot pin the "
    "profile it read; the report names the version of every input it rests on, and a profile "
    "version nobody saved would make its self-reported states unexplainable"
)

#: Maximum number of identifiers one item's reason spells out before it summarises the rest.
#:
#: `GapReason` is bounded at 500 characters and a canonical identifier is up to 64, so a skill with
#: many objectives would otherwise push the sentence past its own contract.
_REASON_LIST_LIMIT: Final[int] = 3


def depth_covers(objective_depth: ObjectiveDepth | None, target_depth: ObjectiveDepth) -> bool:
    """Report whether one objective's depth covers the depth a goal target asks for.

    This function is the whole depth rule, and the rule is data: exact equality, plus the single
    compound reviewed depth `"explain and apply"` covering `"explain"` and `"apply"`. Nothing else
    is inferred — a semantic ordering over free-text depths would be a rule no specification states
    — so an unknown pair, an objective that states no depth and a narrower single depth all answer
    "does not cover".

    Args:
        objective_depth: Depth the objective behind the evidence states, or `None` when the
            objective states none or the evidence names no objective at all.
        target_depth: Depth the goal target asks for. A caller passes one of the "unstated depth"
            sentences here only through `_demonstrates`, which skips the comparison for those.

    Returns:
        True when the objective's depth equals the target's, or when it is `"explain and apply"`
        and the target asks for `"explain"` or `"apply"`; False otherwise.
    """
    if objective_depth is None:
        return False
    if objective_depth == target_depth:
        return True
    return target_depth in _COVERED_BY_COMPOUND.get(objective_depth, frozenset())


@dataclass(frozen=True, slots=True)
class GapRecords:
    """Everything one goal-gap derivation reads, at one journal watermark.

    A store returns this from one read transaction: the watermark is the scope's `events.event_seq`
    head and every record below was committed at or below it, so the report can name the journal
    head its inputs were read through (Engine Spec §3.1).

    Attributes:
        watermark: Journal head the records were read at; zero for an empty journal.
        evidence: Evidence records of the journey, each with the aggregate of the evaluation that
            minted it, in identifier order. `aggregate=None` means the record came from no
            evaluation, which is why it can never demonstrate anything.
        observations: Observations of the journey, in identifier order. The derivation reads them
            only so `retracted_evidence` can name what a retired review withdrew.
        objectives: Current learning-objective records of the journey, in identifier order; their
            target skill and depth are what the coverage rule compares.
    """

    watermark: EventWatermark
    evidence: tuple[AcceptedEvidence, ...]
    observations: tuple[Observation, ...] = ()
    objectives: tuple[LearningObjective, ...] = ()


@dataclass(frozen=True, slots=True)
class StoredGoalGap:
    """One stored `goal_gap` row, with its re-verified hash and update instant.

    Attributes:
        gap: Decoded gap document; its content hash was verified against the stored value.
        content_hash: Stored SHA-256 of the document's canonical payload bytes.
        updated_at: Instant the row was last written, timezone-aware.
    """

    gap: GoalGap
    content_hash: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class GoalGapWrite:
    """Outcome of storing one goal gap.

    Attributes:
        stored: The row now visible for the pinned versions.
        written: True when this call inserted or replaced the row; False when the stored document
            already held this payload, which is what "a replay writes nothing new" means.
    """

    stored: StoredGoalGap
    written: bool


class GoalGapStore(Protocol):
    """The one read and the two cache operations behind a goal gap (I5.04; SQLite at X.10).

    The protocol lives in the engine so the runtime holds no SQL: `roleward.adapters.persistence.
    paths` implements it over the frozen `projections` table, and a test fake can implement the same
    three methods. Every method takes the caller's `Scope` first and applies it inside its
    statement, and every one refuses an owner-scoped `Scope`, because a gap belongs to a journey.

    The inputs arrive through this port rather than through separate record and journal handles so
    one transaction fixes both the watermark and the records it covers: a projection whose watermark
    did not cover its own inputs would claim a journal head it never read.
    """

    def gap_records(self, scope: Scope) -> GapRecords:
        """Read the evidence, observations, objectives and watermark one derivation needs.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads nothing.

        Returns:
            The watermark and the fold inputs, read in one transaction and ordered by identifier so
            two derivations of one record set fold the same inputs in the same order.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If a stored record no longer decodes as its contract.
        """
        ...

    def stored_gap(self, scope: Scope, key: str) -> StoredGoalGap | None:
        """Read the gap filed under one pinned-version key, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            key: Page key `gap_key` built from the four pinned versions.

        Returns:
            The stored document with its verified hash and update instant, or `None` when this
            scope holds no gap for the key.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored payload no longer decodes, names other versions
                than its key, or disagrees with its stored hash or watermark column.
        """
        ...

    def store_gap(self, scope: Scope, gap: GoalGap, *, stored_at: datetime) -> GoalGapWrite:
        """File one gap under its pinned versions, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            gap: The derived document; its own fields are the row's key, watermark and payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. A stored document with an identical
            content hash is returned unchanged, so a replay writes no second row and does not touch
            the row's instant.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` if the stored row was built at a newer watermark.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        ...


@dataclass(frozen=True, slots=True)
class _Need:
    """One skill the goal's closure needs, with where that need came from.

    Attributes:
        skill_id: Canonical skill the gap reports.
        basis: Basis the item is labelled with: a target's own basis, or the basis of the target
            that pulled this prerequisite in.
        depth: Depth the item is required at; a prerequisite inherits the pulling target's depth.
        label_order: `(basis strength, priority, origin skill id)` — a total order over the labels
            one shared prerequisite may take, so the choice never depends on walk order. It is
            never reported: it exists only to break the tie deterministically.
    """

    skill_id: SkillId
    basis: TargetBasis
    depth: ObjectiveDepth
    label_order: tuple[int, int, str]


@dataclass(frozen=True, slots=True)
class _Coverage:
    """The coverage decision for one skill, before it becomes a gap item.

    Attributes:
        state: Closed gap state the evidence and the profile support.
        evidence_ids: Accepted records that prove coverage, each once; empty unless `state` is
            `evidenced`.
        objective_ids: Objectives addressing the skill, each once.
        reason: Why the state holds, including what remains uncovered.
    """

    state: GoalGapState
    evidence_ids: tuple[EvidenceId, ...]
    objective_ids: tuple[ObjectiveId, ...]
    reason: str


def gap_key(
    goal_version: int,
    graph_version: str,
    profile_version: int,
    policy_version: PolicyVersion,
) -> str:
    """Build the page key one goal gap is filed under.

    Args:
        goal_version: Goal version the gap was derived for.
        graph_version: Reviewed graph document version the closure was read from.
        profile_version: Skill profile version the self-reports came from.
        policy_version: Evidence policy version the coverage was decided under.

    Returns:
        The SHA-256 over the canonical JSON object of the four values: injective, stable across
        processes and fixed in length, so a graph or policy version is addressable as a row key
        without the key itself becoming unbounded text.
    """
    return payload_content_hash(
        {
            "goal_version": goal_version,
            "graph_version": graph_version,
            "policy_version": policy_version,
            "profile_version": profile_version,
        }
    )


def gap_content_hash(gap: GoalGap) -> str:
    """Return the SHA-256 of one gap document's canonical payload bytes.

    Args:
        gap: Derived gap document.

    Returns:
        Sixty-four lowercase hexadecimal characters. Two derivations of one record set at the same
        pins return the same value, which is what makes a replay a no-write and a changed payload a
        change the stored hash cannot hide.
    """
    return payload_content_hash(gap.model_dump(mode="json"))


@dataclass(frozen=True, slots=True)
class GoalGapService:
    """The `derive_goal_gap` operation over five collaborators.

    One instance holds no per-call state and caches neither a version nor a document, so it is safe
    to build per request while the stores, the catalogue and the engine are shared. It is frozen
    because every collaborator is decided once per composition.

    Attributes:
        goals: The journey-scoped, versioned goal store the pinned goal is read through.
        catalog: The composed read-only catalogue the prerequisite closure is read from and the
            graph version is pinned from. Nothing here parses a graph document.
        profiles: The owner-scoped, versioned profile store the `self_reported` states read.
        gaps: The store the derivation's records are read through and its document is cached in.
            It supplies the evidence, observation, objective and watermark inputs from one
            transaction, so this service cannot fold a watermark that does not cover its inputs.
        clock: Source of the commit instant a cache write stamps. It is read at most once per
            derivation, and only after the document is computed, so a replay reads no instant.
    """

    goals: GoalStore
    catalog: GoalCatalog
    profiles: SkillProfileStore
    gaps: GoalGapStore
    clock: Callable[[], datetime]

    def derive(self, scope: Scope, payload: DeriveGoalGapPayload) -> GoalGap:
        """Derive the journey's goal gap and file it under the versions it was read from.

        The order of work is the contract: the scope is proven journey-scoped, the pinned goal and
        profile are read (which is where an unknown version is refused), every derivation input is
        read at one watermark, the document is folded purely, and only a document the stored row
        does not already hold is written.

        Args:
            scope: Journey-scoped authorisation; a gap belongs to one journey.
            payload: The facade-validated `DeriveGoalGapPayload`. It may pin the goal version and
                the profile version; `None` means the current one of each.

        Returns:
            The derived document, which is the stored row unchanged when the pins and the document
            already match it.

        Raises:
            ValueError: If the scope names no journey, the payload is another model, or the
                injected clock returns a naive instant. Each is a caller or composition defect.
            ValidationFailure: `UNKNOWN_REFERENCE` when a goal target is not in the reviewed
                catalogue, and `POLICY_REJECTED` when the owner holds no profile version to pin.
                Nothing is written either way.
            NotFoundFailure: If the journey holds no goal, is not this owner's, or does not hold a
                pinned goal or profile version. A foreign journey and an absent goal answer
                identically.
            ConflictFailure: `STALE_VERSION` if storage already holds a gap at a newer watermark.
            InvalidDocumentFailure: If a stored input or cache row no longer decodes.
        """
        _require_journey(scope)
        goal = self._goal(scope, payload)
        profile = self._profile(scope, payload)
        records = self.gaps.gap_records(scope)
        gap = _derive_gap(goal=goal, profile=profile, records=records, catalog=self.catalog)
        key = gap_key(gap.goal_version, gap.graph_version, gap.profile_version, gap.policy_version)
        stored = self.gaps.stored_gap(scope, key)
        if stored is not None and stored.content_hash == gap_content_hash(gap):
            # The same document at the same pins and watermark: nothing to write and no instant to
            # read, so a replay takes no write lock and cannot move the row's `updated_at`.
            return stored.gap
        instant = self.clock()
        if instant.utcoffset() is None:
            raise ValueError("the goal-gap clock must return a timezone-aware instant")
        return self.gaps.store_gap(scope, gap, stored_at=instant).stored.gap

    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return the one handler this service implements, keyed by its registered name.

        The mapping is closed and holds exactly `derive_goal_gap`, so a composition cannot bind a
        second operation to it; the goal, path and progress operations belong to other cards.

        Returns:
            A read-only mapping of `derive_goal_gap` to the bound method that implements it.
        """
        return MappingProxyType({DERIVE_GOAL_GAP: self._derive})

    def _derive(self, request: OperationRequest) -> GoalGap:
        """Run `derive_goal_gap` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is a `DeriveGoalGapPayload`.

        Returns:
            The derived and cached goal gap.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `derive` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, DeriveGoalGapPayload):
            raise ValueError("derive_goal_gap needs one DeriveGoalGapPayload")
        return self.derive(request.scope, payload)

    def _goal(self, scope: Scope, payload: DeriveGoalGapPayload) -> Goal:
        """Read the goal version the report is derived for.

        Args:
            scope: Journey-scoped authorisation.
            payload: Facade-validated payload carrying the optional goal version pin.

        Returns:
            The pinned version, or the journey's current one when nothing was pinned.

        Raises:
            NotFoundFailure: If the journey holds no goal, or not that version. A foreign journey
                raises the identical argument-less failure.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        pinned = payload.goal_version
        return self.goals.current(scope) if pinned is None else self.goals.version(scope, pinned)

    def _profile(self, scope: Scope, payload: DeriveGoalGapPayload) -> SkillProfileVersion:
        """Read the profile version whose self-reports the report may state.

        Args:
            scope: Owner authorisation; a journey in the scope does not narrow a profile read.
            payload: Facade-validated payload carrying the optional profile version pin.

        Returns:
            The pinned version, or the owner's current one when nothing was pinned.

        Raises:
            NotFoundFailure: If a pinned version is not stored for this owner.
            ValidationFailure: `POLICY_REJECTED` when nothing was pinned and the owner holds no
                profile version at all, because the report cannot name the profile it read (see
                `NO_PROFILE_MESSAGE`). Nothing is written.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        pinned = payload.profile_version
        if pinned is not None:
            return self.profiles.version(scope, pinned)
        try:
            return self.profiles.current(scope)
        except NotFoundFailure as error:
            raise ValidationFailure(
                ErrorCode.POLICY_REJECTED,
                NO_PROFILE_MESSAGE,
                details={"field": "profile_version", "operation": DERIVE_GOAL_GAP},
            ) from error


def _require_journey(scope: Scope) -> None:
    """Refuse an owner-scoped call, which no goal gap can answer.

    Args:
        scope: Authorisation scope the runtime derived from the authenticated caller.

    Raises:
        ValueError: If the scope names no journey. A gap is journey data (ADR-014 §1), so an
            owner-scoped derivation has no goal, no journey-scoped watermark and no row to write;
            that is a composition defect rather than a learner-facing outcome (D-06).
    """
    if scope.journey_id is None:
        raise ValueError(
            "a goal gap belongs to one journey, so every derivation needs a journey-scoped scope; "
            "an owner-scoped scope names no goal to report on (ADR-014 §1)."
        )


def _derive_gap(
    *,
    goal: Goal,
    profile: SkillProfileVersion,
    records: GapRecords,
    catalog: GoalCatalog,
) -> GoalGap:
    """Fold one goal, profile and record set into the gap document, purely.

    Pure: no clock, no store, no model and no mutation. The document's pins are the values this fold
    actually read, and its counts are computed from the items it produced, which is the one relation
    `GoalGap`'s validator enforces.

    Args:
        goal: Pinned goal version whose targets start the closure.
        profile: Pinned profile version whose self-reports may label a skill `self_reported`.
        records: Evidence, observations, objectives and watermark read for the journey.
        catalog: Composed reviewed catalogue the closure and the graph version come from.

    Returns:
        The gap document, its items sorted by `skill_id` and its counts derived from them.

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` when a goal target is not in the reviewed catalogue.
    """
    needs = _closure(goal, catalog)
    live = _live_evidence(records.evidence, _retracted(records))
    levels: Mapping[SkillId, SelfReportedLevel] = {
        skill.skill_id: skill.level for skill in profile.skills
    }
    items = tuple(_item(need, records=records, live=live, profile_levels=levels) for need in needs)
    return GoalGap(
        goal_version=goal.version,
        graph_version=catalog.graph_version(),
        profile_version=profile.version,
        policy_version=EVIDENCE_POLICY_VERSION,
        watermark=records.watermark,
        target_count=len(goal.targets),
        evidenced_count=_count(items, GoalGapState.EVIDENCED),
        missing_count=_count(items, GoalGapState.MISSING),
        unknown_count=_count(items, GoalGapState.UNKNOWN),
        self_reported_count=_count(items, GoalGapState.SELF_REPORTED),
        items=items,
    )


def _retracted(records: GapRecords) -> frozenset[EvidenceId]:
    """Collect the records a retired review withdrew, through the evidence fold's own helper.

    Args:
        records: The derivation's inputs.

    Returns:
        The withdrawn evidence identifiers, so the gap and the I4.03 projection cannot disagree
        about which records a resolution removed from the live set.
    """
    return retracted_evidence(
        ProjectionRecords(
            watermark=records.watermark,
            evidence=records.evidence,
            observations=records.observations,
        )
    )


def _live_evidence(
    evidence: Sequence[AcceptedEvidence], retracted: frozenset[EvidenceId]
) -> tuple[AcceptedEvidence, ...]:
    """Keep only the evidence records no retired review withdrew, in identifier order.

    Args:
        evidence: Every evidence record the journey holds.
        retracted: Records an explicit resolution withdrew.

    Returns:
        The live records, ordered by identifier so two folds of one set fold the same values.
    """
    return tuple(
        sorted(
            (accepted for accepted in evidence if accepted.evidence.id not in retracted),
            key=lambda accepted: accepted.evidence.id,
        )
    )


def _closure(goal: Goal, catalog: GoalCatalog) -> tuple[_Need, ...]:
    """Build the goal's target set plus its transitive prerequisite closure, each skill once.

    The goal's own targets are seated first and keep their basis, depth and priority, so a skill
    that is both a target and somebody's prerequisite is still labelled with the basis the goal
    stated for it (D-27). Every other skill arrives through the reviewed graph and inherits the
    basis and depth of the target that pulled it in; `_pull_prerequisites` keeps the strongest label
    when several targets reach one prerequisite.

    Args:
        goal: The pinned goal version whose targets start the closure.
        catalog: Composed reviewed catalogue; `prerequisites_of` is the only edge source.

    Returns:
        One need per skill, sorted by `skill_id`, so two derivations of one goal produce identical
        items in an identical order.

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` for a target the reviewed catalogue does not hold.
    """
    targets = {target.skill_id: target for target in goal.targets}
    for skill_id in sorted(targets):
        _require_catalogued(catalog, skill_id)
    needs: dict[SkillId, _Need] = {
        skill_id: _target_need(target) for skill_id, target in sorted(targets.items())
    }
    for skill_id in sorted(targets):
        _pull_prerequisites(
            needs,
            catalog,
            from_skill=skill_id,
            label=needs[skill_id],
            targets=frozenset(targets),
            path=frozenset(),
        )
    return tuple(needs[skill_id] for skill_id in sorted(needs))


def _target_need(target: GoalTarget) -> _Need:
    """Return the need one goal target states for its own skill.

    Args:
        target: The goal's `GoalTarget` this need is built from.

    Returns:
        The need carrying the target's own basis and depth, and the label order its priority
        implies.
    """
    return _Need(
        skill_id=target.skill_id,
        basis=target.basis,
        depth=target.depth,
        label_order=(
            _BASIS_STRENGTH[target.basis],
            _PRIORITY_ORDER[target.priority],
            target.skill_id,
        ),
    )


def _pull_prerequisites(
    needs: dict[SkillId, _Need],
    catalog: GoalCatalog,
    *,
    from_skill: SkillId,
    label: _Need,
    targets: frozenset[SkillId],
    path: frozenset[SkillId],
) -> None:
    """Walk one target's prerequisite edges and record every skill they reach.

    The walk carries the *originating* goal target's label, so a prerequisite of a prerequisite is
    labelled with the same basis, depth and priority as the target the whole chain hangs off. A
    prerequisite that is itself a goal target keeps its own label and is not walked further from
    here: its own origin walk already covers what hangs below it, so no chain is labelled twice.
    `path` is the set of skills already walked on this chain — the reviewed graph is acyclic, and
    the guard keeps a damaged document from recursing instead of answering.

    Args:
        needs: Closure built so far, keyed by skill. An entry is replaced only by a stronger label.
        catalog: Composed reviewed catalogue the edges are read from.
        from_skill: Skill whose prerequisites are added now.
        label: The originating target's need, whose basis, depth and order prerequisites take.
        targets: The goal's own target skills, which never take a prerequisite's label.
        path: Skills already walked on this chain.
    """
    if from_skill in path:
        return
    next_path = path | {from_skill}
    for prerequisite in catalog.prerequisites_of(from_skill):
        if prerequisite in targets:
            # A goal target is walked from its own origin, with its own label; continuing this
            # chain through it would let one target relabel another target's foundation.
            continue
        incumbent = needs.get(prerequisite)
        if incumbent is None or label.label_order < incumbent.label_order:
            needs[prerequisite] = _Need(
                skill_id=prerequisite,
                basis=label.basis,
                depth=label.depth,
                label_order=label.label_order,
            )
        _pull_prerequisites(
            needs,
            catalog,
            from_skill=prerequisite,
            label=label,
            targets=targets,
            path=next_path,
        )


def _require_catalogued(catalog: GoalCatalog, skill_id: SkillId) -> None:
    """Refuse a goal target the reviewed catalogue does not hold.

    Args:
        catalog: The composed reviewed catalogue this service was built with.
        skill_id: Canonical skill the goal targets.

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` naming the skill. A gap over a node the reviewed
            catalogue does not know could name neither its prerequisites nor its objectives, and
            ADR-014 §9 asks the goal page to render such a target as not covered rather than have
            the derivation invent a skill, an edge or an item. The detail names the payload field
            and the identifier, never stored content, and nothing is written.
    """
    if skill_id in catalog.seed.by_id:
        return
    raise ValidationFailure(
        ErrorCode.UNKNOWN_REFERENCE,
        f"goal target {skill_id} is not in the reviewed catalogue this build serves, so no gap can "
        "be derived over it; ADR-014 §9 reports an unknown target as not covered instead of "
        "inventing the skill, its prerequisites or its objectives.",
        details={"field": "targets", "record_id": skill_id},
    )


def _item(
    need: _Need,
    *,
    records: GapRecords,
    live: Sequence[AcceptedEvidence],
    profile_levels: Mapping[SkillId, SelfReportedLevel],
) -> GoalGapItem:
    """Report one skill of the closure, with its state, its evidence and the reason for it.

    Args:
        need: The skill and the basis and depth it is required at.
        records: The derivation's inputs; only the objectives are read here.
        live: Live evidence records of the journey, in identifier order.
        profile_levels: Self-reported level per skill the saved profile lists.

    Returns:
        The validated gap item.
    """
    objectives = tuple(
        sorted(
            (objective for objective in records.objectives if objective.target_id == need.skill_id),
            key=lambda objective: objective.id,
        )
    )
    related = tuple(accepted for accepted in live if accepted.evidence.skill_id == need.skill_id)
    coverage = _coverage(
        need, objectives=objectives, related=related, profile_levels=profile_levels
    )
    return GoalGapItem(
        skill_id=need.skill_id,
        basis=need.basis,
        state=coverage.state,
        evidence_ids=coverage.evidence_ids,
        objective_ids=coverage.objective_ids,
        reason=coverage.reason,
    )


def _coverage(
    need: _Need,
    *,
    objectives: Sequence[LearningObjective],
    related: Sequence[AcceptedEvidence],
    profile_levels: Mapping[SkillId, SelfReportedLevel],
) -> _Coverage:
    """Decide one skill's state from its objectives, its live evidence and the profile.

    The order of the decision is the contract's own: evidence first, then the learner's claim, then
    the evidence that fell short, then nothing at all. A self-reported skill that also carries
    accepted evidence is therefore reported as `evidenced`, and a claim without evidence stays
    `self_reported` — neither reading is allowed to override the other.

    Args:
        need: The skill and the depth it is required at.
        objectives: Current objectives addressing the skill, in identifier order.
        related: Live evidence records about the skill, in identifier order.
        profile_levels: Self-reported level per skill the saved profile lists.

    Returns:
        The state, the records that prove it and the reason the report carries.
    """
    objective_ids = tuple(objective.id for objective in objectives)
    demonstrating = tuple(
        accepted
        for accepted in related
        if _demonstrates(accepted, need=need, objectives=objectives)
    )
    if objectives:
        proven: list[EvidenceId] = []
        uncovered: list[ObjectiveId] = []
        for objective in objectives:
            # Every objective addressing the skill must be demonstrated: a target is met only when
            # the whole of what it asks for is shown, so a partial set leaves the skill in the gap.
            proofs = tuple(
                accepted.evidence.id
                for accepted in demonstrating
                if accepted.evidence.objective_id == objective.id
            )
            if proofs:
                proven.extend(proofs)
            else:
                uncovered.append(objective.id)
        if not uncovered:
            return _Coverage(
                state=GoalGapState.EVIDENCED,
                evidence_ids=tuple(sorted(set(proven))),
                objective_ids=objective_ids,
                reason=(
                    "accepted evidence demonstrates every required objective of this skill at the "
                    f"depth the goal asks for ({_rendered(objective_ids)})."
                ),
            )
        if related:
            return _Coverage(
                state=GoalGapState.MISSING,
                evidence_ids=(),
                objective_ids=objective_ids,
                reason=(
                    "accepted evidence exists for this skill but does not cover every required "
                    f"objective at the depth the goal asks for; still uncovered: "
                    f"{_rendered(uncovered)}."
                ),
            )
    elif demonstrating:
        return _Coverage(
            state=GoalGapState.EVIDENCED,
            evidence_ids=tuple(sorted({accepted.evidence.id for accepted in demonstrating})),
            objective_ids=objective_ids,
            reason=(
                "accepted evidence demonstrates this skill, and no objective record "
                "narrows what it must show."
            ),
        )
    level = profile_levels.get(need.skill_id)
    if level is not None:
        return _Coverage(
            state=GoalGapState.SELF_REPORTED,
            evidence_ids=(),
            objective_ids=objective_ids,
            reason=(
                f"the learner self-reports this skill as {level.value}; a self-report is a "
                "starting point and a priority hint, never evidence, so the skill stays "
                "unvalidated (D-26)."
            ),
        )
    if related or demonstrating:
        return _Coverage(
            state=GoalGapState.MISSING,
            evidence_ids=(),
            objective_ids=objective_ids,
            reason=(
                "accepted evidence exists for this skill but none of it demonstrates it at the "
                f"depth the goal asks for ({need.depth}); narrow, partial or assisted work leaves "
                "the skill in the gap."
            ),
        )
    return _Coverage(
        state=GoalGapState.UNKNOWN,
        evidence_ids=(),
        objective_ids=objective_ids,
        reason=(
            "nothing has been gathered about this skill and the learner has not claimed it, so the "
            "gap stays unknown rather than reading as a confirmed gap."
        ),
    )


def _demonstrates(
    accepted: AcceptedEvidence, *, need: _Need, objectives: Sequence[LearningObjective]
) -> bool:
    """Report whether one accepted record demonstrates the skill at the target's depth.

    The gate is the evidence policy's own and this module restates none of it: the record must
    support the claim, its method must be one that can be judged, its assistance must be the kind
    the policy admits for `demonstrated` — unassisted, or hints on a record labelled
    `assisted_validated` (ADR-017 decision 3) — and the evaluation that minted it must have
    published `met`. Only then does the depth comparison run, because a record that demonstrates
    nothing establishes no depth at all.

    Args:
        accepted: The record with the aggregate of the evaluation that minted it.
        need: The skill and the depth it is required at.
        objectives: Current objectives addressing the skill, whose depths the target's depth is
            compared against.

    Returns:
        True only for a demonstration whose objective's depth covers the target's depth — or for
        any demonstration at all when the target states no depth, because then nothing was asked
        for.
    """
    evidence: Evidence = accepted.evidence
    if accepted.aggregate is not RubricOutcome.MET:
        return False
    if not can_support_demonstration(evidence):
        return False
    if evidence.scope != GOAL_GAP_EVIDENCE_SCOPE:
        return False
    if need.depth in UNSTATED_TARGET_DEPTHS:
        # The source stated no depth, so there is nothing to compare; the record still had to pass
        # the policy gate above, which is what keeps a completion from counting here.
        return True
    if evidence.objective_id is None:
        # The record names the skill and no objective, so it carries no depth to compare against a
        # target that asks for one: a skill-level demonstration cannot cover a stated depth.
        return False
    depths = {
        objective.id: objective.depth
        for objective in objectives
        if objective.id == evidence.objective_id
    }
    return depth_covers(depths.get(evidence.objective_id), need.depth)


def _count(items: Sequence[GoalGapItem], state: GoalGapState) -> int:
    """Count the items reported in one state.

    Args:
        items: The gap's items.
        state: State to count.

    Returns:
        How many items carry that state, so a count can only ever describe the list it is stored
        with.
    """
    return sum(1 for item in items if item.state is state)


def _rendered(identifiers: Sequence[str]) -> str:
    """Render identifiers for one reason sentence, bounded to the reason's own length limit.

    Args:
        identifiers: Canonical identifiers to name, already in a deterministic order.

    Returns:
        The identifiers joined by commas, with the remainder summarised by count once more than
        `_REASON_LIST_LIMIT` would be listed, so a skill with many objectives still carries a
        reason inside `GAP_REASON_MAX_LENGTH`.
    """
    if len(identifiers) <= _REASON_LIST_LIMIT:
        return ", ".join(identifiers)
    listed = ", ".join(identifiers[:_REASON_LIST_LIMIT])
    return f"{listed} and {len(identifiers) - _REASON_LIST_LIMIT} more"
