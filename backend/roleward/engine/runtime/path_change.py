"""Preview one learning-path change, then apply exactly the diff the learner approved (I5.06).

ADR-014 §8 makes a path change a review and then an approval rather than an edit: a learner's goal,
profile or availability can move after the path was derived, so the engine first states what the
change would do and writes nothing, and only an approval of that statement stores a new path. D-40
keeps the vocabulary single — `PathChangePreview` reports additions, removals, reorderings and an
optional minutes delta, the same four words the P.04 plan revision review uses — so this module
adds behaviour, not a second diff shape.

Preview is read-only, apply is one store call
---------------------------------------------
`preview` reads the stored current path, refuses a request whose `expected_path_version` is not that
version (`STALE_VERSION`, before any derivation), re-derives the candidate path from the versions
the request pins through I5.05's `LearningPathService`, and reports the difference between the two.
It writes no row and reads no clock value into the document: `SkillPathVersion` carries no instant,
so a preview is a pure function of the stored rows plus the pins.

`apply` takes the whole preview back — `ApplyPathChangePayload` carries the frozen
`PathChangePreview` rather than a diff a caller could retype — and does exactly three things: it
reads the current path, re-derives the candidate from the *current* goal and profile versions, and
stores the derived document at `current + 1` when the recomputed diff is still the approved one. A
goal or a profile that moved between the preview and the approval therefore produces a different
diff and is refused with `STALE_VERSION`, which is what makes "what is applied is exactly what was
shown" a checked property rather than a promise. Nothing else is written: the goal and profile
versions were already committed by the operations that changed them, prior path versions stay
readable, and the plan, the evidence and the rubrics are untouched. A timed plan change is a
separate approval and is not written here at all.

A declination is not representable
----------------------------------
`ApplyPathChangePayload.approved` is `Literal[True]`, so a declined preview has no payload to travel
in: a client that does not approve simply does not call `apply`, and a caller that never calls
`apply` writes nothing. There is no cancel operation to store and no tombstone to keep, because the
only row this module can write is a path a learner approved.

Replay is the store's own rule, restated once
---------------------------------------------
A retried approval must not create a second path version. `apply` recognises the replay rather than
trusting it: the stored current version is exactly the approved successor, the current goal and
profile still derive that stored path byte for byte, and the diff from the approved version is still
the approved diff. Only then is the stored version returned, with no clock read and no write; any
other disagreement between the approval and the current state is `STALE_VERSION`.

The gap is read for coverage, never re-derived
----------------------------------------------
A removed step can carry accepted evidence, and the preview names those records instead of deleting
anything: the gap I5.04 filed at the candidate's pins is the one document that says which evidence
covers a skill, and re-folding coverage here would be a second, unauditable coverage rule. Rubric
links stay empty because no approved plan exists yet, so no step names an activity (plan §7.1).

Nothing here opens a transaction, runs SQL, mints an identifier or calls a model; the adapter owns
the statements and the short transactions, exactly as `learning_path.py` splits its
responsibilities.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final, Protocol

from roleward.engine.contracts.assessment import EventWatermark
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapState
from roleward.engine.contracts.ids import EvidenceId, RubricId
from roleward.engine.contracts.path import (
    PathChangePreview,
    PathChangeRequest,
    PathStep,
    SkillPathVersion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    ConflictFailure as StaleVersionFailure,
)
from roleward.engine.ports.store import (
    GoalStore,
    NotFoundFailure,
    SkillProfileStore,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.goal_catalog import GoalCatalog
from roleward.engine.runtime.goal_gap import GoalGapStore, gap_key
from roleward.engine.runtime.learning_path import LearningPathService
from roleward.engine.runtime.operation_registry import (
    APPLY_PATH_CHANGE,
    PREVIEW_PATH_CHANGE,
    ApplyPathChangePayload,
    DeriveLearningPathPayload,
    OperationHandler,
    OperationRequest,
)

#: Value the `projections.kind` column holds for one stored learning path (migration 0006).
#:
#: Migration 0006 states the closed `kind` vocabulary and the engine names the value its adapter
#: writes, exactly as `GOAL_GAP_PROJECTION_KIND` does for the I5.04 family; the deletion receipt
#: counts the family under this same value.
SKILL_PATH_PROJECTION_KIND: Final[str] = "skill_path"

#: Safe text a `STALE_VERSION` refusal carries when the approved diff is no longer derivable.
#:
#: The path version still matches in this case: what moved is the goal or the profile the change was
#: aimed at, so the sentence tells a caller to preview again rather than to reload a path version. A
#: version mismatch answers with the store's own `ConflictFailure` instead, whose message is the
#: fixed stale-record sentence and whose details are the two versions. Both are allowlisted facts
#: and neither quotes stored content or learner-written text (D-06).
STALE_PREVIEW_MESSAGE: Final[str] = (
    "The goal or skill profile no longer derives the path change the learner approved, so the "
    "preview is stale; preview the change again before approving it."
)


@dataclass(frozen=True, slots=True)
class StoredSkillPath:
    """One stored `skill_path` row, with its re-verified hash and update instant.

    Attributes:
        path: Decoded path document; its content hash was verified against the stored value.
        content_hash: Stored SHA-256 of the document's canonical payload bytes.
        updated_at: Instant the row was written, timezone-aware.
    """

    path: SkillPathVersion
    content_hash: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class SkillPathWrite:
    """Outcome of storing one path version.

    Attributes:
        stored: The row now visible for the path's own version and pins.
        written: True when this call inserted the row; False when the stored document already held
            this payload, which is what "a replay writes no second path version" means.
    """

    stored: StoredSkillPath
    written: bool


def path_key(path: SkillPathVersion) -> str:
    """Build the page key one path version is filed under.

    Args:
        path: The path document whose row is read or written.

    Returns:
        The SHA-256 over the canonical JSON object of the version the document declares and the
        four versions it was derived from. The path version is part of the key because prior
        versions stay addressable after a change: one journey holds a history of paths, and each
        must be readable at the pins it published rather than replaced by its successor. Folding
        the version in also makes a replay address exactly the row it wrote.
    """
    return payload_content_hash(
        {
            "goal_version": path.goal_version,
            "graph_version": path.graph_version,
            "policy_version": path.policy_version,
            "profile_version": path.profile_version,
            "version": path.version,
        }
    )


class SkillPathStore(GoalGapStore, Protocol):
    """The gap reads a derivation needs, plus the versioned path cache (I5.06; SQLite at X.10).

    The protocol lives in the engine so the runtime holds no SQL: `roleward.adapters.persistence.
    paths` implements it over the frozen `projections` table beside the goal gap it already serves,
    and a test fake can implement the same methods. The three gap methods are inherited unchanged
    because the candidate path is derived from the stored gap I5.04 filed, not from a second read.

    Every method takes the caller's `Scope` first and applies it inside its statement, and every one
    refuses an owner-scoped `Scope`, because a path belongs to a journey.
    """

    def current_path(self, scope: Scope) -> StoredSkillPath | None:
        """Read the highest stored path version of the scope's journey, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.

        Returns:
            The current path version with its verified hash and update instant, or `None` when this
            journey holds no path version yet.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If a stored row no longer decodes, disagrees with its own hash,
                or is filed under a key its document does not name.
        """
        ...

    def stored_path(self, scope: Scope, version: RecordVersion) -> StoredSkillPath | None:
        """Read one exact stored path version of the scope's journey, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            version: Exact path version to read, so a superseded version stays readable after a
                change was applied.

        Returns:
            That version with its verified hash and update instant, or `None` when it is not stored.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If a stored row no longer decodes, disagrees with its own hash,
                or is filed under a key its document does not name.
        """
        ...

    def store_path(
        self,
        scope: Scope,
        path: SkillPathVersion,
        *,
        watermark: EventWatermark,
        stored_at: datetime,
    ) -> SkillPathWrite:
        """File one path version under its own version and pins, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            path: The approved path document; its own fields supply the key and the payload.
            watermark: Journal head the derivation's inputs were read at, which is the head the
                stored gap beside this path carries. The projection table requires one, and a path
                that claimed zero would not name the state it was ordered from.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An existing row with the same content
            hash is returned unchanged, so a replay writes no second row and does not touch the
            row's instant.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the stored row cannot be decoded while comparing.
        """
        ...


@dataclass(frozen=True, slots=True)
class PathChangeService:
    """The `preview_path_change` and `apply_path_change` operations over five collaborators.

    One instance holds no per-call state and caches neither a version nor a document, so it is safe
    to build per request while the stores, the catalogue and the engine are shared. It is frozen
    because every collaborator is decided once per composition.

    Attributes:
        goals: The journey-scoped, versioned goal store the current and pinned goal versions are
            read through. A change is aimed at one of them.
        profiles: The owner-scoped, versioned profile store the `validate` steps come from. Its
            current version is what `apply` re-derives against.
        catalog: The composed read-only catalogue the order and the graph version are read from.
            Nothing here parses a graph document or re-implements the ordering.
        paths: The store the current path is read through and the approved successor is written to.
            It is also the gap store the derivation reads, so the candidate path orders the gap the
            learner reviewed rather than a second coverage decision.
        clock: Source of the commit instant a stored path version is stamped with. `preview` never
            reads it, and `apply` reads it once and only when it is about to write, so a replay and
            a refusal both take no instant.
    """

    goals: GoalStore
    profiles: SkillProfileStore
    catalog: GoalCatalog
    paths: SkillPathStore
    clock: Callable[[], datetime]

    def preview(self, scope: Scope, request: PathChangeRequest) -> PathChangePreview:
        """Report what the requested change would do, writing nothing.

        The order of work is the contract: the scope is proven journey-scoped, the stored current
        path is read and the request's expectation compared with it, and only then is the candidate
        derived from the versions the request pins. A refused preview therefore costs no derivation,
        and an accepted one returns a document that describes the difference between two paths the
        learner can both still read.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            request: The committed `PathChangeRequest`: the path version the learner is looking at,
                the goal and profile versions the change is aimed at, and their optional note.

        Returns:
            The read-only difference: added, removed and reordered step keys, the minutes delta
            (`None` while no plan budgets minutes), and the evidence a removal puts out of this
            path's scope. The request's `availability_minutes` and `note` are the learner's own
            words about a timed plan change, which is a separate approval, so they change no field
            here.

        Raises:
            ValueError: If the scope names no journey. A caller or composition defect (D-06).
            NotFoundFailure: If the journey holds no stored path, no goal, no pinned goal or profile
                version, or no stored gap at the candidate's pins. A foreign journey answers the
                identical argument-less failure.
            ConflictFailure: `STALE_VERSION` if `expected_path_version` is not the stored current
                path version. Nothing is written.
            ValidationFailure: Whatever the I5.05 derivation raises for a gap it cannot order
                (`UNKNOWN_REFERENCE`, `INVALID_DOCUMENT`).
            InvalidDocumentFailure: If a stored goal, profile, gap or path row no longer decodes.
        """
        _require_journey(scope)
        current = self._current_path(scope)
        if current.version != request.expected_path_version:
            # The learner is looking at another path version than the one stored, so a diff against
            # it would describe a change to a path nobody holds: the pins travel back instead.
            raise _stale_path_version(request.expected_path_version, current.version)
        candidate = self._derive(
            scope, goal_version=request.goal_version, profile_version=request.profile_version
        )
        return path_change_preview(
            current=current, candidate=candidate, gap=self._gap(scope, candidate)
        )

    def apply(self, scope: Scope, payload: ApplyPathChangePayload) -> SkillPathVersion:
        """Store the path the approved preview describes, or refuse a stale approval.

        The whole preview arrives in the payload, so nothing about the change is retyped by the
        caller. What is applied is the document the *current* goal and profile versions derive, and
        only when its difference from the approved path version is still the approved diff: a goal
        or profile that moved since the preview therefore cannot be approved by an old diff.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The facade-validated `ApplyPathChangePayload`: the reviewed preview, the path
                version it was computed against, and the approval itself.

        Returns:
            The stored path version, at `expected_path_version + 1` on a first application and the
            already stored successor on a replay.

        Raises:
            ValueError: If the scope names no journey, or the injected clock returns a naive
                instant. Each is a caller or composition defect.
            NotFoundFailure: If the journey holds no stored path, no current goal or profile
                version, or no stored gap at the current pins.
            ConflictFailure: `STALE_VERSION` if the approval names a path version that is neither
                the stored current one nor its already applied successor, or if the recomputed diff
                is not the approved one. Nothing is written either way.
            ValidationFailure: Whatever the I5.05 derivation raises for a gap it cannot order.
            InvalidDocumentFailure: If a stored row no longer decodes.
        """
        _require_journey(scope)
        current = self._current_path(scope)
        expected = payload.expected_path_version
        if current.version != expected:
            # An approval of the version just before the stored one is the replay case; any other
            # disagreement is a stale expectation the caller resolves by previewing again.
            replayed = self._replay(scope, payload, current=current)
            if replayed is not None:
                return replayed
            raise _stale_path_version(expected, current.version)
        # The candidate is derived from the versions in force now, not from the ones the preview
        # pinned: a change is applied to the goal and profile the journey actually has, and the
        # comparison below is what proves those are still the ones the learner reviewed.
        candidate = self._derive(scope)
        gap = self._gap(scope, candidate)
        shown = path_change_preview(current=current, candidate=candidate, gap=gap)
        if shown != payload.preview:
            raise _stale_preview()
        approved = _at_version(candidate, expected + 1)
        instant = self.clock()
        if instant.utcoffset() is None:
            raise ValueError("the path-change clock must return a timezone-aware instant")
        return self.paths.store_path(
            scope, approved, watermark=gap.watermark, stored_at=instant
        ).stored.path

    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return the two handlers this service implements, keyed by their registered names.

        The mapping is closed and holds exactly `preview_path_change` and `apply_path_change`, so a
        composition cannot bind a second operation to it; the progress fold and the catalogue reads
        belong to other cards.

        Returns:
            A read-only mapping of both registered names to the bound methods that implement them.
        """
        return MappingProxyType(
            {PREVIEW_PATH_CHANGE: self._preview, APPLY_PATH_CHANGE: self._apply}
        )

    def _preview(self, request: OperationRequest) -> PathChangePreview:
        """Run `preview_path_change` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is a `PathChangeRequest`.

        Returns:
            The read-only difference the request would make.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `preview` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, PathChangeRequest):
            raise ValueError("preview_path_change needs one PathChangeRequest")
        return self.preview(request.scope, payload)

    def _apply(self, request: OperationRequest) -> SkillPathVersion:
        """Run `apply_path_change` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is an `ApplyPathChangePayload`.

        Returns:
            The stored path version.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `apply` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, ApplyPathChangePayload):
            raise ValueError("apply_path_change needs one ApplyPathChangePayload")
        return self.apply(request.scope, payload)

    def _derive(
        self,
        scope: Scope,
        *,
        goal_version: RecordVersion | None = None,
        profile_version: RecordVersion | None = None,
    ) -> SkillPathVersion:
        """Derive the candidate path through I5.05's service, at the pins the caller names.

        The derivation is reused rather than re-implemented: the selection table, the ordering rule
        and the tie-break are the published ones, so a preview can never describe a path the
        derivation would not publish. The service built here holds no state, so one instance per
        call costs nothing and cannot cache a version between two invocations.

        Args:
            scope: Journey-scoped authorisation.
            goal_version: Goal version to derive for, or `None` for the journey's current one.
            profile_version: Profile version whose self-reports add the `validate` steps, or `None`
                for the owner's current one.

        Returns:
            Version 1 of the derived document, its steps in the deterministic order.

        Raises:
            NotFoundFailure: If a pinned version is not stored, or the journey holds no goal or no
                stored gap at these pins.
            ValidationFailure: Whatever the derivation raises for a gap it cannot order.
            InvalidDocumentFailure: If a stored row no longer decodes.
        """
        payload = DeriveLearningPathPayload(
            goal_version=goal_version,
            profile_version=profile_version,
            gap_watermark=None,
        )
        service = LearningPathService(
            goals=self.goals,
            profiles=self.profiles,
            catalog=self.catalog,
            gaps=self.paths,
            clock=self.clock,
        )
        return service.derive(scope, payload)

    def _gap(self, scope: Scope, path: SkillPathVersion) -> GoalGap:
        """Read the stored gap the change's evidence question is answered from.

        The gap is addressed by the same four versions the path pins, so the document read is the
        one derived from exactly these inputs. It is not re-derived: coverage is I5.04's decision,
        and a preview that re-folded evidence would be a second, unauditable coverage rule.

        Args:
            scope: Journey-scoped authorisation.
            path: Path document whose pins address the gap.

        Returns:
            The stored gap document.

        Raises:
            NotFoundFailure: If the journey holds no gap at these pins.
            InvalidDocumentFailure: If the stored row no longer decodes, or disagrees with its key.
        """
        key = gap_key(
            path.goal_version, path.graph_version, path.profile_version, EVIDENCE_POLICY_VERSION
        )
        stored = self.paths.stored_gap(scope, key)
        if stored is None:
            raise NotFoundFailure()
        return stored.gap

    def _current_path(self, scope: Scope) -> SkillPathVersion:
        """Read the journey's current stored path version.

        Args:
            scope: Journey-scoped authorisation.

        Returns:
            The highest stored path version.

        Raises:
            NotFoundFailure: If the journey holds no path version. A change is reviewed against a
                stored path, so there is nothing to preview before the first derivation.
            InvalidDocumentFailure: If a stored row no longer decodes.
        """
        stored = self.paths.current_path(scope)
        if stored is None:
            raise NotFoundFailure()
        return stored.path

    def _replay(
        self,
        scope: Scope,
        payload: ApplyPathChangePayload,
        *,
        current: SkillPathVersion,
    ) -> SkillPathVersion | None:
        """Return the stored successor when this approval was already applied, else `None`.

        Three checks make the replay safe rather than optimistic, and each one is a property the
        first application left behind: the stored version is exactly the approved successor, the
        current goal and profile still derive that stored path step for step, and the difference
        between the approved version and it is still the approved diff. Any other state — a second
        change applied on top, a goal that moved again, another approval's version — answers
        `None` so the caller raises `STALE_VERSION`.

        Args:
            scope: Journey-scoped authorisation.
            payload: The approval being applied.
            current: The stored current path version.

        Returns:
            The stored successor, without writing a row and without reading a clock, or `None` when
            this approval is not the change that produced the stored version.

        Raises:
            InvalidDocumentFailure: If a stored row no longer decodes.
            NotFoundFailure: If the approved version is no longer stored, or no gap exists at the
                current pins. A stored successor whose predecessor is gone is not a replay.
        """
        expected = payload.expected_path_version
        if current.version != expected + 1:
            return None
        previous = self.paths.stored_path(scope, expected)
        if previous is None:
            return None
        candidate = self._derive(scope)
        if candidate.steps != current.steps or candidate.content_hash != current.content_hash:
            # The stored version is not the document these pins derive, so whatever wrote it was
            # not this approval's derivation.
            return None
        shown = path_change_preview(
            current=previous.path, candidate=current, gap=self._gap(scope, current)
        )
        if shown != payload.preview:
            return None
        return current


def path_change_preview(
    *,
    current: SkillPathVersion,
    candidate: SkillPathVersion,
    gap: GoalGap,
) -> PathChangePreview:
    """Describe exactly how one candidate path differs from the path it would replace.

    Pure: no store, no clock and no mutation of either path. The four words are D-40's own —
    added, removed, reordered and the minutes delta — and each step key is reported under exactly
    one of them, because the contract refuses a step described twice.

    **Added and removed** are set differences over step keys, reported in the order the path they
    come from lists them, so the preview reads in path order rather than in identifier order.

    **Reordered** is a statement about relative order, not about list index: the two paths are
    reduced to the step keys they share, and a key is reordered when its position among those shared
    keys differs. Comparing raw indices would report every surviving step as reordered when an
    earlier step was merely added or removed, which is not a change to that step's order.

    Args:
        current: The stored path version the change is measured against.
        candidate: The path a derivation now produces.
        gap: The stored goal gap at the candidate's pins. It is the only document that states which
            accepted evidence covers a skill, so it is what a removal's affected evidence is read
            from; nothing is deleted and the records stay addressable.

    Returns:
        The preview, addressed to the current path version so an approval can refuse a preview
        computed from another path.

    Raises:
        ValueError: If a path repeats a step key, or a removed step names a plan activity. Both are
            caller defects: a sequence that repeats a key is not a path, and a plan-linked step's
            rubric impact cannot be stated without a rubric port. Neither is a learner-facing
            outcome.
    """
    current_keys = tuple(step.step_key for step in current.steps)
    candidate_keys = tuple(step.step_key for step in candidate.steps)
    _require_unique(current_keys, label="current")
    _require_unique(candidate_keys, label="candidate")
    current_set = frozenset(current_keys)
    candidate_set = frozenset(candidate_keys)
    added = tuple(key for key in candidate_keys if key not in current_set)
    removed = tuple(key for key in current_keys if key not in candidate_set)
    steps_by_key = {step.step_key: step for step in current.steps}
    removed_steps = tuple(steps_by_key[key] for key in removed)
    return PathChangePreview(
        expected_path_version=current.version,
        added=added,
        removed=removed,
        reordered=_reordered_keys(current_keys, candidate_keys, current_set),
        minutes_delta=_minutes_delta(current, candidate),
        affected_evidence_ids=_affected_evidence_ids(removed_steps, gap),
        affected_rubric_ids=_affected_rubric_ids(removed_steps),
    )


def _require_unique(keys: Sequence[str], *, label: str) -> None:
    """Refuse a path that lists one step key twice.

    Args:
        keys: Step keys of one path, in its own order.
        label: Which path was checked, for the failure message.

    Raises:
        ValueError: If a key repeats. `SkillPathVersion` already refuses this, so reaching the check
            means a caller hand-built a step sequence rather than a validated document, and a diff
            over it would report one step twice.
    """
    if len(set(keys)) != len(keys):
        raise ValueError(
            f"the {label} path lists one step key twice; a diff over it would report one step as "
            "two (D-40)."
        )


def _reordered_keys(
    current_keys: Sequence[str],
    candidate_keys: Sequence[str],
    current_set: frozenset[str],
) -> tuple[str, ...]:
    """Return the shared step keys whose relative order changed, in the candidate's own order.

    Args:
        current_keys: Step keys of the stored path, in its order.
        candidate_keys: Step keys of the candidate path, in its order.
        current_set: The stored path's keys, so a candidate key can be tested in constant time.

    Returns:
        The keys present in both paths whose position among the *shared* keys differs, reported in
        candidate order. Keys that were only added or only removed are excluded by construction,
        and both the shared sequences hold exactly the shared keys, so the lookups cannot miss.
    """
    candidate_set = frozenset(candidate_keys)
    shared_current = tuple(key for key in current_keys if key in candidate_set)
    before = {key: position for position, key in enumerate(shared_current)}
    shared_candidate = tuple(key for key in candidate_keys if key in current_set)
    after = {key: position for position, key in enumerate(shared_candidate)}
    # Both shared sequences hold exactly the shared keys, so every lookup below is present.
    return tuple(key for key in shared_candidate if before[key] != after[key])


def _minutes_delta(current: SkillPathVersion, candidate: SkillPathVersion) -> int | None:
    """Return the net change to the rough minute budget, or `None` when there is none to state.

    Args:
        current: The stored path version.
        candidate: The path a derivation now produces.

    Returns:
        The sum of the candidate's step minutes less the current path's, when either path budgets
        minutes at all; `None` otherwise. A path exists before a plan does (plan §7.1), so before
        an approved plan every step's `minutes` is `None` and the honest answer is `None` rather
        than a zero that would claim the change was measured. The authoritative integer minutes
        live on the plan's activities, so this figure is a path hint and never a schedule.
    """
    before = tuple(step.minutes for step in current.steps if step.minutes is not None)
    after = tuple(step.minutes for step in candidate.steps if step.minutes is not None)
    if not before and not after:
        return None
    return sum(after) - sum(before)


def _affected_evidence_ids(removed: Sequence[PathStep], gap: GoalGap) -> tuple[EvidenceId, ...]:
    """Return the accepted evidence a removal puts out of this path's scope.

    Args:
        removed: Steps the change would remove.
        gap: The stored goal gap at the candidate's pins.

    Returns:
        The evidence records the candidate gap reports as covering a removed step's skill, each
        once and in identifier order. Only an `evidenced` gap item carries records — the contract
        refuses evidence beside any other state — so the case this reports is the one that matters
        most: work the learner has now demonstrated, whose study steps therefore leave the path.

        A step removed because its target left the goal reports nothing here, because the candidate
        gap derived from the current pins carries no item for a skill the goal no longer names, and
        this service holds no record port to read evidence for a skill outside the gap. Nothing is
        deleted either way: the record stays addressable and readable by version, which is the
        property ADR-014 §8 requires, and a removal only ever states that a record no longer
        supports a step of this path.
    """
    covered = {item.skill_id: item for item in gap.items if item.state is GoalGapState.EVIDENCED}
    affected: set[EvidenceId] = set()
    for step in removed:
        item = covered.get(step.skill_id)
        if item is not None:
            affected.update(item.evidence_ids)
    return tuple(sorted(affected))


def _affected_rubric_ids(removed: Sequence[PathStep]) -> tuple[RubricId, ...]:
    """Return the rubrics whose activity a removal would re-place, which is none before a plan.

    Args:
        removed: Steps the change would remove.

    Returns:
        An empty tuple. A step links to a rubric only through the plan activity that schedules it,
        and no approved plan exists at this milestone, so no step names an activity and no rubric is
        affected. The field is part of one frozen diff vocabulary (D-40) and stays declared here so
        the preview a learner reads has one shape before and after a plan exists.

    Raises:
        ValueError: If a removed step names an activity. That state means a plan was linked to a
            path, and this service holds no rubric port to resolve it: reporting "no rubric
            affected" would understate the change's impact, so the defect is stated rather than
            hidden. Wiring the plan-linked revision surface is what supplies those records.
    """
    scheduled = tuple(step.step_key for step in removed if step.activity_id is not None)
    if scheduled:
        raise ValueError(
            "a removed path step names a plan activity, and this service holds no rubric port to "
            "state which rubric the change re-places; the preview cannot report the impact of a "
            "plan-linked step until that port is composed (D-40)."
        )
    return ()


def _at_version(path: SkillPathVersion, version: RecordVersion) -> SkillPathVersion:
    """Re-stamp one derived document as the version a commit is about to store.

    Args:
        path: The derived document, which always declares version 1 because a derivation versions
            nothing (I5.05).
        version: The stored version this commit assigns, `current + 1`.

    Returns:
        The same steps and pins at the given version. The document is rebuilt through the contract
        so its own validators run again — the content hash still describes exactly these steps,
        and the prerequisite structure is still a topological order — instead of a copy bypassing
        them.

    Raises:
        ValidationError: If the given version is not a record version.
    """
    return SkillPathVersion(
        version=version,
        goal_version=path.goal_version,
        graph_version=path.graph_version,
        profile_version=path.profile_version,
        policy_version=path.policy_version,
        steps=path.steps,
        content_hash=path.content_hash,
    )


def _stale_path_version(expected: RecordVersion, actual: RecordVersion) -> StaleVersionFailure:
    """Build the `STALE_VERSION` refusal for an approval or request of another path version.

    Args:
        expected: Path version the caller named.
        actual: Path version actually stored.

    Returns:
        The store's own retryable stale-version conflict naming both versions, which are the only
        facts it carries: its message is fixed safe text, so no stored content and no
        learner-written note can reach a client or a log through it (D-06). A path version is
        addressed exactly like a stored record version, so the family's shared refusal is the right
        one rather than a second sentence saying the same thing.
    """
    return StaleVersionFailure(expected_version=expected, actual_version=actual)


def _stale_preview() -> ConflictFailure:
    """Build the `STALE_VERSION` refusal for an approved diff the pins no longer derive.

    Returns:
        The retryable conflict whose only detail names the payload field that went stale. The goal
        and profile versions are not reported: the diff, not a version number, is what moved, and a
        caller reloads the preview rather than a path version.
    """
    return ConflictFailure(
        ErrorCode.STALE_VERSION,
        STALE_PREVIEW_MESSAGE,
        details={"field": "preview"},
        retryable=True,
    )


def _require_journey(scope: Scope) -> None:
    """Refuse an owner-scoped request, which no path change can answer.

    Args:
        scope: Authorisation scope the runtime derived from the authenticated caller.

    Raises:
        ValueError: If the scope names no journey. A path is journey data (ADR-014 §1), so an
            owner-scoped preview has no stored path to describe and no row to write; that is a
            composition defect rather than a learner-facing outcome (D-06).
    """
    if scope.journey_id is None:
        raise ValueError(
            "a learning path belongs to one journey, so every path change needs a journey-scoped "
            "scope; an owner-scoped scope names no path to change (ADR-014 §1)."
        )
