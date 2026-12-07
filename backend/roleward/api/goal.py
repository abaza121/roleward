"""The goal-layer surface: the one seam the eight journey routes dispatch through.

Six I5 services already answer through the operation catalogue — the goal statement and its target
revisions (I5.02/I5.03), the goal gap (I5.04), the deterministic path (I5.05), the path change
preview and approval (I5.06) and the step-progress fold (I5.07). This module is their transport
half: a frozen `GoalSurface` over the composed operation facade whose methods dispatch the
registered operation with the caller's own scope and hand back the document the engine validated.

**The facade is the only path, and the scope is the caller's own.** Every method takes a `Scope`
first and passes it to the operation unchanged. No method takes an owner, a journey or a version
from a caller value other than the pins the operation's own payload declares, so no request can
reach another owner's journey. A journey-scoped operation proves the journey inside its scoped
statements, which is what makes a foreign journey and an unknown one the identical `NOT_FOUND`.

**No rule is re-implemented here.** Versioning, the expected-version comparison, the `STALE_VERSION`
refusal, the catalogue membership of a skill, the gap's coverage decision, the path's deterministic
order and the change approval's diff comparison are all decided by the engine services the
operations dispatch. This surface validates no payload of its own, writes no SQL, opens no
transaction and reads no clock: it observes each operation's result document and reports the typed
failure it raises, so the one central error mapper renders every refusal.

**The progress read publishes the fold, and one member is deliberately not here yet.** The
`get_progress` operation (I5.07) answers `ProgressCheck`: the pinned path and goal versions, the
watermark, one state per step key, the next step and its reason. The US-14 metrics document
(learning time, tasks completed, attempts and evidence-backed skill states as separate measures) is
I5.08's, and it is not merged on this branch — `roleward.engine.runtime.progress` and its contract
do not exist in this build. The `GET .../path/progress` route therefore publishes
`PathProgressResult` carrying `progress_check` only. When I5.08 merges, its document joins this same
result model as a **second member** beside `progress_check`, and nothing else about the route
changes. The two stay separate members on purpose: a step state is not a skill state (D-29), so a
reader can never mistake a `done` step for a demonstrated skill. This module names the deferral
rather than inventing the missing shape, because a guessed contract here would become a published
document no engine produces.

**The collaborator arrives through one documented seam.** `application_goal_surface` reads the
application's instance from `app.state` under `GOAL_SURFACE_ATTRIBUTE`. `create_app` binds no
implementation today, so a request that reached a goal path through the real factory is a start-up
defect reported as `INTERNAL` rather than a silent `404` — the same defect-not-permission rule
`catalog_service` states.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, cast

from fastapi import Request

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.envelope import OperationResult
from roleward.engine.contracts.goal import Goal
from roleward.engine.contracts.goal_gap import GoalGap
from roleward.engine.contracts.path import (
    PathChangePreview,
    PathChangeRequest,
    ProgressCheck,
    SkillPathVersion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.operation_registry import (
    APPLY_PATH_CHANGE,
    DERIVE_GOAL_GAP,
    DERIVE_LEARNING_PATH,
    EDIT_GOAL_TARGETS,
    GET_GOAL,
    GET_PROGRESS,
    PREVIEW_PATH_CHANGE,
    SET_GOAL,
    ApplyPathChangePayload,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
    EditGoalTargetsPayload,
    GetGoalPayload,
    GetProgressPayload,
    SetGoalPayload,
)

#: Name the application's composed goal surface is stored under on `app.state`.
GOAL_SURFACE_ATTRIBUTE: Final[str] = "goal_surface"

#: Safe text an application without a composed surface reports rather than serving a stale record.
MISSING_GOAL_SURFACE_MESSAGE: Final[str] = (
    "this application holds no goal surface; the mount card composes the operation-backed "
    "implementation onto app.state before the goal router is included"
)

#: The closed options value every dispatch passes. No goal-layer operation declares an option, so
#: this is the one accepted shape and it is built once rather than per request.
_NO_OPTIONS: Final[OperationOptions] = OperationOptions()


class PathProgressResult(StrictModel):
    """Result document of the path-progress read: the step fold, and no skill measure.

    The fold is `get_progress`'s own contract document, published unchanged so a client reads the
    engine's answer rather than a re-derived second shape. It carries the pinned path and goal
    versions, the event watermark it was folded at, one state per step key, the next step and the
    reason — and no percentage, no minutes arithmetic and no skill state (D-29; ADR-014 §7).

    The US-14 metrics document (I5.08) is not part of this model yet: it is not merged on this
    branch, and inventing a member for it would publish a contract no engine produces. When it
    lands it joins this model as a **second member** beside `progress_check`, which is why the two
    are separate members rather than one flattened document: a step state can never be read as a
    skill state.

    Attributes:
        progress_check: The progress fold over one path version.
    """

    progress_check: ProgressCheck


@dataclass(frozen=True, slots=True)
class GoalSurface:
    """The eight goal-layer operations over the one composed operation facade.

    One instance holds the facade and no per-call state, so it is safe to share across requests. It
    is frozen because the facade is decided once per composition: a surface whose facade could be
    swapped between calls would make "which composition answered" an untestable fact of call order.

    Attributes:
        facade: The composition's one entry point. It validates the payload with the registered
            operation's own model, runs the handler with exactly the scope it was given and
            validates the handler's return value against the registered result model, so this
            surface never restates a boundary.
    """

    facade: OperationFacade

    def read_goal(self, scope: Scope) -> Goal:
        """Read the journey's current goal version.

        Args:
            scope: Journey-scoped authorisation the operation proves inside its statements.

        Returns:
            The highest stored goal version as its validated contract document.

        Raises:
            NotFoundFailure: If the journey holds no goal, or is not this owner's. Both raise the
                identical argument-less failure, so absence is not an oracle.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        return self._document(GET_GOAL, scope, GetGoalPayload(), Goal)

    def set_goal(self, scope: Scope, payload: SetGoalPayload) -> Goal:
        """Append one immutable goal version with its derived targets.

        Args:
            scope: Journey-scoped authorisation the row is written under.
            payload: The save document, already validated by the operation's own payload model.

        Returns:
            The committed goal version, or the stored row unchanged on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` when the asserted version is not the stored one.
            ValidationFailure: `UNKNOWN_REFERENCE` for a template slug or snapshot the scope cannot
                resolve, `INVALID_DOCUMENT` for a provenance the goal type does not allow.
            NotFoundFailure: If the journey is not this owner's, or the snapshot is not visible.
        """
        return self._document(SET_GOAL, scope, payload, Goal)

    def edit_goal_targets(self, scope: Scope, payload: EditGoalTargetsPayload) -> Goal:
        """Append one immutable goal version with the learner's target revision applied.

        A removed target deletes no employer record: the requirement stays stored and the gap
        reports it as uncovered, which is the engine's rule and not this surface's.

        Args:
            scope: Journey-scoped authorisation the row is written under.
            payload: The revision, already validated by the operation's own payload model.

        Returns:
            The stored goal version at the next version number.

        Raises:
            ConflictFailure: `STALE_VERSION` when the asserted version is not the stored one.
            ValidationFailure: `UNKNOWN_REFERENCE` for an uncatalogued added skill or a removal the
                goal does not carry, `INVALID_DOCUMENT` for a skill already targeted.
            NotFoundFailure: If the journey holds no goal, or is not this owner's.
        """
        return self._document(EDIT_GOAL_TARGETS, scope, payload, Goal)

    def read_goal_gap(self, scope: Scope, payload: DeriveGoalGapPayload) -> GoalGap:
        """Derive and file the journey's goal gap at the versions the payload pins or the current.

        The four states stay separate: `evidenced`, `missing`, `unknown` and `self_reported`. A
        self-report is never folded into evidence, which is the engine's rule and the reason this
        surface publishes the document rather than a count of its own.

        Args:
            scope: Journey-scoped authorisation; a gap belongs to one journey.
            payload: The pins the caller reviewed, or the current versions when both are `None`.

        Returns:
            The derived document, which is the stored row unchanged when the pins already match it.

        Raises:
            ValidationFailure: `UNKNOWN_REFERENCE` for a target outside the reviewed catalogue,
                `POLICY_REJECTED` when the owner holds no profile version to pin.
            NotFoundFailure: If the journey holds no goal, is not this owner's, or does not hold a
                pinned goal or profile version.
            ConflictFailure: `STALE_VERSION` if storage already holds a gap at a newer watermark.
        """
        return self._document(DERIVE_GOAL_GAP, scope, payload, GoalGap)

    def read_path(self, scope: Scope, payload: DeriveLearningPathPayload) -> SkillPathVersion:
        """Derive the journey's learning path at the versions the payload pins or the current.

        The path is deterministic: rebuilding at the same goal, graph, profile and policy versions
        produces identical steps and an identical `content_hash`, so a client can compare two
        derivations rather than guess whether anything moved.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The pins the caller reviewed, or the current versions when every field is
                `None`.

        Returns:
            The derived document, its steps in the deterministic topological order.

        Raises:
            NotFoundFailure: If the journey holds no goal, no pinned version, or no stored gap at
                these pins. Every case is the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` if the pinned gap watermark is not the stored one.
            ValidationFailure: `UNKNOWN_REFERENCE` for a skill outside the catalogue,
                `INVALID_DOCUMENT` when the reachable prerequisite graph is cyclic.
        """
        return self._document(DERIVE_LEARNING_PATH, scope, payload, SkillPathVersion)

    def read_path_progress(self, scope: Scope, payload: GetProgressPayload) -> ProgressCheck:
        """Fold one journey's step progress at the versions the payload pins or the current ones.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The path and plan versions to fold, or `None` for the current path and the
                active approved plan.

        Returns:
            One `ProgressCheck`: the pinned path and goal versions, the event watermark, one entry
            per step key, the next step and its reason. No step state promotes a skill.

        Raises:
            NotFoundFailure: If the journey holds no such path or plan, identical for a foreign
                journey and an unknown one.
            ConflictFailure: `STALE_VERSION` if the plan version read is not an approved one.
            InvalidDocumentFailure: If a stored row no longer decodes.
        """
        return self._document(GET_PROGRESS, scope, payload, ProgressCheck)

    def preview_path_change(self, scope: Scope, request: PathChangeRequest) -> PathChangePreview:
        """Report what the requested path change would do, writing nothing.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            request: The committed change request: the path version the learner is looking at, the
                goal and profile versions the change is aimed at, and their optional note.

        Returns:
            The read-only difference: added, removed and reordered step keys, the minutes delta and
            the evidence and rubrics the change would touch.

        Raises:
            NotFoundFailure: If the journey holds no stored path, no goal, no pinned version, or no
                stored gap at the candidate's pins.
            ConflictFailure: `STALE_VERSION` if the stated path version is not the stored current
                one; nothing is written.
            ValidationFailure: Whatever the path derivation raises for a gap it cannot order.
        """
        return self._document(PREVIEW_PATH_CHANGE, scope, request, PathChangePreview)

    def apply_path_change(self, scope: Scope, payload: ApplyPathChangePayload) -> SkillPathVersion:
        """Store the path the approved preview describes, or refuse a stale approval.

        The whole preview arrives in the payload, so nothing about the change is retyped by the
        caller: what is applied is exactly the diff the learner reviewed, against the path it
        described.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The reviewed preview, the path version it was computed against and the
                approval itself.

        Returns:
            The stored path version, at the approved version's successor on a first application and
            the already stored successor on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` if the approval names a path version that is neither
                the stored current one nor its applied successor, or if the recomputed diff is not
                the approved one.
            NotFoundFailure: If the journey holds no stored path, goal, profile version or gap.
            ValidationFailure: Whatever the path derivation raises for a gap it cannot order.
        """
        return self._document(APPLY_PATH_CHANGE, scope, payload, SkillPathVersion)

    def _document[DocumentT: StrictModel](
        self, operation: str, scope: Scope, payload: StrictModel, model: type[DocumentT]
    ) -> DocumentT:
        """Dispatch one registered operation and re-validate its result into the typed document.

        Args:
            operation: Registered operation name; a name the catalogue does not declare is a
                `POLICY_REJECTED` the facade raises.
            scope: The caller's own authorisation scope, passed through unchanged.
            payload: The operation's own payload model; the facade validates it again against the
                registered model, so a caller cannot substitute a wider shape.
            model: Result model the operation registers, and therefore the document to read back.

        Returns:
            The result document as its typed model.

        Raises:
            RolewardError: Any typed failure the operation raises, unchanged, so the one central
                error mapper renders its status and this module builds no envelope.
            ValueError: If the envelope carries no result. The facade always sets one for a
                completed operation, so a missing result is a composition defect rather than a
                learner outcome.
        """
        envelope: OperationResult = self.facade.execute(operation, scope, payload, _NO_OPTIONS)
        if envelope.result is None:
            raise ValueError(f"operation {envelope.operation!r} returned no result document")
        return model.model_validate(envelope.result)


def application_goal_surface(request: Request) -> GoalSurface:
    """Return the goal surface the application was composed with.

    Args:
        request: Request being handled. The mount card stores the composed surface on `app.state`,
            so no module-level surface exists and one process cannot serve two databases.

    Returns:
        The application's goal surface. Reading the attribute opens no connection and calls no
        model.

    Raises:
        RuntimeError: If the application holds no surface, which means this router was included by
            an application that did not compose one. That is a start-up defect reported as
            `INTERNAL`, not a learner outcome.

    Notes:
        The value is a `cast` rather than an `isinstance` check for the same reason
        `catalog_service` casts: what matters is the method contracts, and a runtime type check
        would assert the class a test chose rather than what it answers.
    """
    surface: object = getattr(request.app.state, GOAL_SURFACE_ATTRIBUTE, None)
    if surface is None:
        raise RuntimeError(MISSING_GOAL_SURFACE_MESSAGE)
    return cast("GoalSurface", surface)


__all__ = [
    "GOAL_SURFACE_ATTRIBUTE",
    "MISSING_GOAL_SURFACE_MESSAGE",
    "GoalSurface",
    "PathProgressResult",
    "application_goal_surface",
]
