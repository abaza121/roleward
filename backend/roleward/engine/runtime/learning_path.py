"""Derive the deterministic learning path from a stored goal gap (I5.05; ADR-014 §5).

ADR-014 §5 makes the path a deterministic topological order over the reviewed `HAS_PREREQUISITE`
edges, with four step kinds and no model anywhere in the ordering: "the path is keyed by goal
version, graph version, profile version and policy version; rebuilding at the same versions is
identical". This module is that derivation and nothing else. It reads a pinned goal, a pinned
profile and the *stored* goal gap the I5.04 derivation filed, turns every skill the gap does not
report as evidenced into steps, orders them over the prerequisite graph, and returns one immutable
`SkillPathVersion`.

The gap says what is uncovered; the path says in what order to work it
---------------------------------------------------------------------
The gap is the input, not a second coverage decision: this module never re-reads evidence, never
re-classifies a skill and never promotes one. `GoalGapState.EVIDENCED` means the goal's need for a
skill is met, so that skill contributes no step at all; every other state contributes the steps its
own honesty demands, and the table is closed so a new state cannot be added without a decision here.

**`self_reported` gets a `validate` step rather than a silent skip.** A self-report is a claim, not
evidence (D-26; ADR-014 §3), so the learner is asked to confirm the skill once. Nothing else is
added: whether a *failed* validation needs a `learn` step is the path-change insert I5.06 owns, and
adding one now would predict an outcome nobody has observed. A `validate` step therefore stands
alone — it depends on no step of its own skill because there is none to depend on.

**`missing` and `unknown` get `learn`, `practise` and `assess`.** Both states mean the goal needs
the skill and nothing demonstrates it, so the learner studies it, applies it and then demonstrates
it against a rubric. The three steps are chained in that order inside the skill, because applying a
skill before studying it and demonstrating it before applying it are not the same request.

Ordering, and why the closure is walked twice
---------------------------------------------
Two rules produce the order, and both are structural rather than editorial:

* **Inside one skill** each step's prerequisite is the previous step of the same skill, so
  `learn` precedes `practise` precedes `assess`. A lone `validate` step has none.
* **Across skills** the *first* step of a dependant skill names the *last* step of each of its
  prerequisites, so the prerequisite is worked to completion first: `assess` of the foundation
  precedes `learn` of the thing built on it.

The prerequisite relation is taken as its transitive closure restricted to the skills that carry
steps. That restriction is the honest reading of "the prerequisite is fully worked first": when a
middle skill is already evidenced it contributes no step, yet the skill above it still has to wait
for the foundations below the middle one, so the edge is drawn to the nearest skill that actually
has a step. A walk that only looked at direct prerequisites would let a dependant start before a
foundation it transitively needs.

The tie-break is a total order over the skills that are ready at the same moment, and it is the
goal's own vocabulary: essential before desirable before uncertain (`RequirementPriority`), then the
goal's target order, then `skill_id`. A prerequisite that is not itself a target carries the
strongest priority of the goal targets that pull it in, because the goal stated no priority for the
skill itself and the target that needed it is the only statement there is; a skill no reachable
target states a priority for sorts after all three stated ones rather than being given one.

Two refusals, and what this module never does
---------------------------------------------
A cycle in the prerequisite graph is refused with `INVALID_DOCUMENT` naming the cycle, because
IDD §3.3 makes `HAS_PREREQUISITE` acyclic: a cyclic graph has no topological order, so no path can
be derived over it and inventing one would publish an order nothing could satisfy. A skill the
reviewed catalogue does not hold is refused with `UNKNOWN_REFERENCE` naming the skill — ADR-014 §9
calls that outcome `not_covered` and asks for a review request, so the derivation refuses instead of
inventing a step for a node nothing can teach or evidence, or quietly dropping it.

Everything here is pure with respect to authoritative state. It pins the four versions it read
(`goal_version`, `graph_version`, `profile_version`, `policy_version`) and returns version 1 of the
document; the versioned store, the preview and the progress fold are I5.06 and I5.07. It reads no
clock, mints no identifier, writes no row, traverses no graph database, calls no model and computes
no schedule: `objective_ids`, `activity_id` and `minutes` stay empty because a plan does not exist
yet (plan §7.1). The clock is a collaborator only because I5.06's store needs one; this derivation
never reads it, which is what makes two runs byte-identical.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final

from roleward.engine.contracts.base import PolicyVersion
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.goal import Goal
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapState
from roleward.engine.contracts.path import (
    PathStep,
    SkillPathVersion,
    StepKind,
    path_content_hash,
    step_key_for,
)
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.ports.store import (
    ConflictFailure,
    GoalStore,
    NotFoundFailure,
    SkillProfileStore,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.goal_catalog import GoalCatalog
from roleward.engine.runtime.goal_gap import GoalGapStore, gap_key
from roleward.engine.runtime.operation_registry import (
    DERIVE_LEARNING_PATH,
    DeriveLearningPathPayload,
    OperationHandler,
    OperationRequest,
)

#: Version of the path policy this derivation follows (`SkillPathVersion.policy_version`).
#:
#: A documented constant rather than a caller field: the policy decides the selection table, the
#: ordering rule and the tie-break below, so a change to any of them is a new policy version and a
#: path stored under the old one stays explainable. It is independent of the wire-contract version
#: and of the evidence policy version the gap pinned (plan §5).
PATH_POLICY_VERSION: Final[PolicyVersion] = "path-policy/v1"

#: The steps each uncovered gap state contributes, in the order the learner works them.
#:
#: The table is closed and total over `GoalGapState`, so a state is never handled by a fall-through:
#: `evidenced` contributes nothing because the goal's need is met, `self_reported` contributes the
#: single `validate` step ADR-014 §5 asks for instead of a silent skip, and both `missing` and
#: `unknown` contribute the full study-apply-demonstrate chain because in both cases nothing
#: demonstrates the skill today.
_STEPS_BY_STATE: Final[Mapping[GoalGapState, tuple[StepKind, ...]]] = MappingProxyType(
    {
        GoalGapState.EVIDENCED: (),
        GoalGapState.SELF_REPORTED: (StepKind.VALIDATE,),
        GoalGapState.MISSING: (StepKind.LEARN, StepKind.PRACTISE, StepKind.ASSESS),
        GoalGapState.UNKNOWN: (StepKind.LEARN, StepKind.PRACTISE, StepKind.ASSESS),
    }
)

#: Strength order of a stated target priority: essential first, then desirable, then uncertain.
#:
#: PRD US-02 fixes the closed ordering, and the goal runtime keeps its own copy of it private to
#: `goal.py`; this module reaches the same decision without importing a private name, exactly as
#: `goal_gap.py` does for its label order.
_PRIORITY_RANK: Final[Mapping[RequirementPriority, int]] = MappingProxyType(
    {
        RequirementPriority.ESSENTIAL: 0,
        RequirementPriority.DESIRABLE: 1,
        RequirementPriority.UNCERTAIN: 2,
    }
)

#: Rank a skill takes when no reachable goal target states a priority for it.
#:
#: One past `uncertain`, so a skill the goal never ranked sorts after every skill it did rank. It is
#: derived from the table rather than written as `3`, so adding a priority to the vocabulary cannot
#: silently collide with this sentinel.
_UNSTATED_PRIORITY_RANK: Final[int] = len(_PRIORITY_RANK)


def _require_journey(scope: Scope) -> str:
    """Return the journey a path derivation is scoped to.

    Args:
        scope: Authorisation scope the runtime derived from the authenticated caller.

    Returns:
        The journey identifier the goal, the profile read and the stored gap are addressed by.

    Raises:
        ValueError: If the scope names no journey. A path is journey data derived from a
            journey-owned goal and gap (ADR-014 §1), so an owner-scoped call has nothing to answer
            with; that is a caller or composition defect rather than a learner-facing outcome
            (D-06).
    """
    if scope.journey_id is None:
        raise ValueError(
            "a learning path is derived for one journey's goal, so every derivation needs a "
            "journey-scoped scope; an owner-scoped scope names no goal to order (ADR-014 §1)."
        )
    return scope.journey_id


@dataclass(frozen=True, slots=True)
class LearningPathService:
    """The `derive_learning_path` operation over five collaborators.

    One instance holds no per-call state and caches neither a version nor a document, so it is safe
    to build per request while the stores, the catalogue and the engine are shared. It is frozen
    because every collaborator is decided once per composition.

    Attributes:
        goals: The journey-scoped, versioned goal store the pinned goal is read through.
        profiles: The owner-scoped, versioned profile store the pinned profile version is read
            through. The profile's self-reports reach the path through the gap's `self_reported`
            states, and its version is pinned so those `validate` steps stay explainable.
        catalog: The composed read-only catalogue the prerequisite edges, the graph version and the
            reviewed skill identifiers are read from. Nothing here parses a graph document.
        gaps: The store the goal gap is read through. The path is derived from the gap I5.04 filed,
            so this service reads that document rather than re-deriving coverage.
        clock: Source of the commit instant a *stored* path version will be stamped by. This
            derivation never reads it: the versioned apply/store is I5.06's, and reading no instant
            is part of what makes two runs of one record set byte-identical.
    """

    goals: GoalStore
    profiles: SkillProfileStore
    catalog: GoalCatalog
    gaps: GoalGapStore
    clock: Callable[[], datetime]

    def derive(self, scope: Scope, payload: DeriveLearningPathPayload) -> SkillPathVersion:
        """Derive the journey's learning path at the versions the payload pins or the current ones.

        The order of work is the contract: the scope is proven journey-scoped, the pinned goal and
        profile are read (which is where an unknown version is refused), the stored gap at those
        pins is read and its journal head compared with the payload's pin, and the steps are then
        folded purely. Nothing is written at any point, so a refused derivation leaves every stored
        row exactly as it was.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The facade-validated `DeriveLearningPathPayload`. It may pin the goal version,
                the profile version and the journal head of the gap it reviewed; `None` means the
                current goal, the owner's current profile and whatever gap the pins address.

        Returns:
            Version 1 of the derived document, its steps in the deterministic topological order and
            its `content_hash` the digest of exactly those steps.

        Raises:
            ValueError: If the scope names no journey. A caller or composition defect (D-06).
            NotFoundFailure: If the journey holds no goal, is not this owner's, holds no pinned goal
                or profile version, or holds no stored gap at these pins. Every case raises the
                identical argument-less failure, so no absence can be used as an oracle.
            ConflictFailure: `STALE_VERSION` if the payload pinned a gap journal head the stored gap
                does not carry, naming both heads instead of ordering a gap the caller did not read.
            ValidationFailure: `UNKNOWN_REFERENCE` when the gap names a skill the reviewed catalogue
                does not hold, and `INVALID_DOCUMENT` when the prerequisite graph reachable from the
                gap's skills is cyclic. Nothing is written either way.
            InvalidDocumentFailure: If a stored goal, profile or gap row no longer decodes.
        """
        _require_journey(scope)
        goal = self._goal(scope, payload)
        profile = self._profile(scope, payload)
        gap = self._gap(scope, goal=goal, profile=profile, watermark=payload.gap_watermark)
        return _derive_path(goal=goal, profile=profile, gap=gap, catalog=self.catalog)

    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return the one handler this service implements, keyed by its registered name.

        The mapping is closed and holds exactly `derive_learning_path`, so a composition cannot bind
        a second operation to it; the path preview, the path-change apply and the progress fold
        belong to I5.06 and I5.07.

        Returns:
            A read-only mapping of `derive_learning_path` to the bound method that implements it.
        """
        return MappingProxyType({DERIVE_LEARNING_PATH: self._derive})

    def _derive(self, request: OperationRequest) -> SkillPathVersion:
        """Run `derive_learning_path` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is a `DeriveLearningPathPayload`.

        Returns:
            The derived path document.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `derive` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, DeriveLearningPathPayload):
            raise ValueError("derive_learning_path needs one DeriveLearningPathPayload")
        return self.derive(request.scope, payload)

    def _goal(self, scope: Scope, payload: DeriveLearningPathPayload) -> Goal:
        """Read the goal version the path is derived for.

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

    def _profile(self, scope: Scope, payload: DeriveLearningPathPayload) -> SkillProfileVersion:
        """Read the profile version whose self-reports the path's `validate` steps explain.

        Args:
            scope: Owner authorisation; a journey in the scope does not narrow a profile read.
            payload: Facade-validated payload carrying the optional profile version pin.

        Returns:
            The pinned version, or the owner's current one when nothing was pinned.

        Raises:
            NotFoundFailure: If a pinned version is not stored for this owner, and if the owner
                holds no profile at all. A gap cannot exist without one, so the second case is a
                journey whose rows were written out of order; it answers the same not-found a
                foreign journey does rather than inventing a version.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        pinned = payload.profile_version
        return (
            self.profiles.current(scope) if pinned is None else self.profiles.version(scope, pinned)
        )

    def _gap(
        self,
        scope: Scope,
        *,
        goal: Goal,
        profile: SkillProfileVersion,
        watermark: int | None,
    ) -> GoalGap:
        """Read the stored goal gap the path's steps are selected from.

        The gap is addressed by the same four versions the path pins — the goal, the catalogue's
        graph version, the profile and the evidence policy — so the document read is the one derived
        from exactly these inputs. It is not re-derived here: coverage is I5.04's decision, and a
        path that re-folded evidence would be a second, unauditable coverage rule.

        Args:
            scope: Journey-scoped authorisation.
            goal: Pinned goal version whose targets the gap was derived for.
            profile: Pinned profile version the gap's self-reported states came from.
            watermark: Journal head the caller reviewed, or `None` for whatever the stored gap
                carries.

        Returns:
            The stored gap document.

        Raises:
            NotFoundFailure: If the journey holds no gap at these pins. A foreign journey holds no
                row of this owner either, so both answer the identical failure.
            ConflictFailure: `STALE_VERSION` if `watermark` is older or newer than the stored gap's
                own head, naming both.
            InvalidDocumentFailure: If the stored row no longer decodes, or disagrees with its key.
        """
        key = gap_key(
            goal.version,
            self.catalog.graph_version(),
            profile.version,
            EVIDENCE_POLICY_VERSION,
        )
        stored = self.gaps.stored_gap(scope, key)
        if stored is None:
            raise NotFoundFailure()
        if watermark is not None and stored.gap.watermark != watermark:
            # The caller reviewed a different journal head than the one stored, so ordering this gap
            # would answer a question nobody asked: the pinned head travels back instead.
            raise ConflictFailure(
                expected_version=watermark,
                actual_version=stored.gap.watermark,
            )
        return stored.gap


def _derive_path(
    *,
    goal: Goal,
    profile: SkillProfileVersion,
    gap: GoalGap,
    catalog: GoalCatalog,
) -> SkillPathVersion:
    """Fold one goal, profile and stored gap into a path document, purely.

    Pure: no clock, no store, no model and no mutation. Every value of the returned document is
    derived from its arguments, and the version is 1 because a derived path is not yet a stored one
    — assigning the version is the commit's job (I5.06).

    Args:
        goal: Pinned goal version the gap was derived for, read for its targets and their order.
        profile: Pinned profile version whose self-reports the gap reported.
        gap: Stored gap document whose items decide which skills carry steps.
        catalog: Composed reviewed catalogue the closure and the graph version come from.

    Returns:
        Version 1 of the path, its steps in the deterministic order and its content hash the digest
        of those steps.

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` for a gap item the reviewed catalogue does not hold,
            and `INVALID_DOCUMENT` for a cycle in the prerequisite graph.
    """
    _require_catalogued(gap, catalog)
    kinds: dict[str, tuple[StepKind, ...]] = {
        item.skill_id: _STEPS_BY_STATE[item.state] for item in gap.items
    }
    selected = frozenset(skill_id for skill_id, steps in kinds.items() if steps)
    _require_acyclic(sorted(selected), catalog)
    prerequisites: dict[str, tuple[str, ...]] = {
        skill_id: tuple(sorted(_prerequisite_closure(skill_id, catalog) & selected))
        for skill_id in selected
    }
    order = _ordered_skills(
        goal=goal, selected=selected, prerequisites=prerequisites, catalog=catalog
    )
    steps = _steps_in_order(order, kinds=kinds, prerequisites=prerequisites)
    return SkillPathVersion(
        version=1,
        goal_version=goal.version,
        graph_version=catalog.graph_version(),
        profile_version=profile.version,
        policy_version=PATH_POLICY_VERSION,
        steps=steps,
        content_hash=path_content_hash(steps),
    )


def _require_catalogued(gap: GoalGap, catalog: GoalCatalog) -> None:
    """Refuse a gap item the reviewed catalogue this build serves does not hold.

    Args:
        gap: Stored gap document the path is derived from.
        catalog: Composed reviewed catalogue whose seed holds the canonical identifiers.

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` naming the first uncatalogued skill in item order. A
            gap naming a skill the catalogue has lost — a later graph review retired it, or a stored
            row was written by another build — cannot be ordered without inventing an entry for it,
            so ADR-014 §9's `not_covered` outcome is reported as the closed code for a reference
            that resolves to nothing rather than as a step nothing can teach.
    """
    for item in gap.items:
        if item.skill_id in catalog.seed.by_id:
            continue
        raise ValidationFailure(
            ErrorCode.UNKNOWN_REFERENCE,
            f"gap item {item.skill_id} is not in the reviewed catalogue this build serves, so no "
            "path can be derived over it; ADR-014 §9 reports it as not covered instead of "
            "inventing the skill or a step for it.",
            details={"field": "items", "record_id": item.skill_id},
        )


def _require_acyclic(roots: Sequence[str], catalog: GoalCatalog) -> None:
    """Refuse a prerequisite cycle reachable from the skills the path covers.

    The walk is an iterative depth-first search carrying its own path stack, so a cycle is named by
    the chain that closes it rather than by a generic message, and a deep reviewed graph cannot
    exhaust the interpreter's stack. Nodes are coloured white (unvisited), grey (on the path) and
    black (finished); an edge to a grey node is exactly a back edge, which is the cycle.

    Args:
        roots: Skills the path covers, in a deterministic order.
        catalog: Composed reviewed catalogue the edges are read from.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` naming the cycle. A cyclic `HAS_PREREQUISITE` graph
            contradicts IDD §3.3, has no topological order and therefore no path, so the derivation
            refuses rather than publishing an order nothing could satisfy.
    """
    black = 2
    grey = 1
    colour: dict[str, int] = {}
    for root in roots:
        if colour.get(root) == black:
            continue
        colour[root] = grey
        path: list[str] = [root]
        pending: list[tuple[str, Iterator[str]]] = [(root, iter(catalog.prerequisites_of(root)))]
        while pending:
            node, children = pending[-1]
            child = next(children, None)
            if child is None:
                # Every prerequisite of this node was visited, so the node is finished and the path
                # stack shrinks back to its parent.
                pending.pop()
                path.pop()
                colour[node] = black
                continue
            state = colour.get(child)
            if state == grey:
                cycle = (*path[path.index(child) :], child)
                raise ValidationFailure(
                    ErrorCode.INVALID_DOCUMENT,
                    "the reviewed prerequisite graph holds a cycle: "
                    f"{' -> '.join(cycle)}; IDD §3.3 makes HAS_PREREQUISITE acyclic, so no "
                    "topological order and no path exists over it (ADR-014 §5).",
                    details={"field": "items", "record_id": child},
                )
            if state == black:
                continue
            colour[child] = grey
            path.append(child)
            pending.append((child, iter(catalog.prerequisites_of(child))))


def _prerequisite_closure(skill_id: str, catalog: GoalCatalog) -> frozenset[str]:
    """Return every skill one skill transitively depends on, excluding itself.

    Args:
        skill_id: Canonical skill whose prerequisites are collected.
        catalog: Composed reviewed catalogue the edges are read from.

    Returns:
        The transitive prerequisite set. The visited set makes the walk total even over a damaged
        document, and the caller has already refused a cycle, so the result is the honest closure of
        a reviewed acyclic graph. The skill itself is excluded: a graph that reached it again would
        be the cycle already refused above, and a step never depends on its own skill's later work.
    """
    found: set[str] = set()
    pending = list(catalog.prerequisites_of(skill_id))
    while pending:
        current = pending.pop()
        if current in found:
            continue
        found.add(current)
        pending.extend(catalog.prerequisites_of(current))
    found.discard(skill_id)
    return frozenset(found)


def _priority_ranks(goal: Goal, catalog: GoalCatalog) -> Mapping[str, int]:
    """Rank every skill the goal's closure reaches by the priority the goal states for it.

    A target carries its own stated priority. A skill that is only a prerequisite carries the
    strongest priority of the targets that pull it in, because the goal stated none for the skill
    itself and "the target that needed it" is the only statement there is; the comparison is a
    minimum over the rank, so a skill two targets need is ranked by the more urgent one.

    Args:
        goal: Pinned goal version whose targets state the priorities.
        catalog: Composed reviewed catalogue the edges are read from.

    Returns:
        Priority rank per canonical skill, as a read-only mapping. A skill no target reaches keeps
        `_UNSTATED_PRIORITY_RANK`, which is what the tie-break reads for it.
    """
    ranked = frozenset(target.skill_id for target in goal.targets)
    ranks: dict[str, int] = {
        target.skill_id: _PRIORITY_RANK[target.priority] for target in goal.targets
    }
    for target in goal.targets:
        rank = _PRIORITY_RANK[target.priority]
        for skill_id in _prerequisite_closure(target.skill_id, catalog):
            # A target keeps its own priority: it is what the goal stated for that skill, and a
            # prerequisite's rank may never relabel it (the same rule the gap's labels follow).
            if skill_id in ranked:
                continue
            if ranks.get(skill_id, _UNSTATED_PRIORITY_RANK) > rank:
                ranks[skill_id] = rank
    return MappingProxyType(ranks)


def _ordered_skills(
    *,
    goal: Goal,
    selected: frozenset[str],
    prerequisites: Mapping[str, tuple[str, ...]],
    catalog: GoalCatalog,
) -> tuple[str, ...]:
    """Order the skills that carry steps, by dependency and then by the documented tie-break.

    Kahn's algorithm over the selected skills: a skill is ready when every selected skill it
    transitively depends on has already been placed. Among the ready skills the smallest key wins,
    which is what makes the order a property of the goal and the graph rather than of dict order.

    Args:
        goal: Pinned goal version whose targets supply the priority and the target order.
        selected: Skills that carry at least one step.
        prerequisites: Closure of each selected skill, restricted to selected skills.
        catalog: Composed reviewed catalogue the priorities' closure is read from.

    Returns:
        The skills in path order. The graph is acyclic and every skill's prerequisites are a strict
        subset of the closure, so a ready skill always exists and the loop terminates.

    Raises:
        ValueError: If no skill is ready while some remain, which a caller can only reach by passing
            a `prerequisites` mapping that disagrees with the graph. It states a defect rather than
            publishing a partial order.
    """
    ranks = _priority_ranks(goal, catalog)
    target_order = {target.skill_id: index for index, target in enumerate(goal.targets)}
    remaining: dict[str, frozenset[str]] = {
        skill_id: frozenset(prerequisites[skill_id]) for skill_id in selected
    }
    order: list[str] = []
    while remaining:
        ready = [skill_id for skill_id, unmet in remaining.items() if not unmet]
        if not ready:
            raise ValueError(
                "the skill order has no ready skill while some remain, so the prerequisite mapping "
                "disagrees with the reviewed graph"
            )
        # A target sorts by the position the goal lists it in; anything else sorts after every
        # target, because the goal stated no order of its own for it.
        chosen = min(
            ready,
            key=lambda skill_id: (
                ranks.get(skill_id, _UNSTATED_PRIORITY_RANK),
                target_order.get(skill_id, len(goal.targets)),
                skill_id,
            ),
        )
        order.append(chosen)
        del remaining[chosen]
        for skill_id, unmet in remaining.items():
            if chosen in unmet:
                remaining[skill_id] = unmet - {chosen}
    return tuple(order)


def _steps_in_order(
    order: Sequence[str],
    *,
    kinds: Mapping[str, tuple[StepKind, ...]],
    prerequisites: Mapping[str, tuple[str, ...]],
) -> tuple[PathStep, ...]:
    """Emit the steps of one skill order, chaining each skill's work and its prerequisites.

    Args:
        order: Skills in path order.
        kinds: Step kinds each skill contributes, in the order the learner works them.
        prerequisites: Closure of each skill, restricted to the skills that carry steps.

    Returns:
        The steps in path order. Within one skill each step names the previous step of the same
        skill; the first step of a skill names the last step of each skill it depends on, so the
        prerequisite is fully worked first.
    """
    steps: list[PathStep] = []
    emitted: dict[str, int] = {}
    for skill_id in order:
        # The last step of each prerequisite more than satisfies "fully worked first", and it is the
        # only step of that skill a dependant can name once the prerequisite's chain is flat.
        pending = [
            step_key_for(prerequisite, kinds[prerequisite][-1])
            for prerequisite in prerequisites[skill_id]
        ]
        # Ordered by the position each prerequisite step was emitted at, so the dependency list
        # reads in path order instead of in identifier order. Every one was emitted already.
        pending.sort(key=lambda key: emitted[key])
        for kind in kinds[skill_id]:
            key = step_key_for(skill_id, kind)
            steps.append(
                PathStep(
                    step_key=key,
                    skill_id=skill_id,
                    kind=kind,
                    prerequisite_step_keys=tuple(pending),
                )
            )
            emitted[key] = len(steps) - 1
            pending = [key]
    return tuple(steps)
