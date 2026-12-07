"""The goal-layer surface: the one seam the nine journey routes dispatch through.

Six I5 services already answer through the operation catalogue — the goal statement and its target
revisions (I5.02/I5.03), the goal gap (I5.04), the deterministic path (I5.05), the path change
preview and approval (I5.06) and the step-progress fold (I5.07). This module is their transport
half: a frozen `GoalSurface` over the composed operation facade whose methods dispatch the
registered operation with the caller's own scope and hand back the document the engine validated.

**A skip is the one write beside the fold.** `skip_path_step` appends one `path_step_skipped`
journal event — the type I5.07's fold already reads — and answers the refreshed `ProgressCheck`, so
the page needs no second read. It writes no step row, no evidence and no skill projection, and a
repeated call is a replay rather than a second event. Only a `validate` step can be skipped,
because that is the one kind whose purpose is to confirm a self-report (ADR-014 §5).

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

**The progress read publishes two documents, and they stay apart.** `GET .../path/progress` answers
`PathProgressResult` with two members. `progress_check` is the `get_progress` operation's fold
(I5.07): the pinned path and goal versions, the watermark, one state per step key, the next step and
its reason. `progress_report` is the US-14 read (I5.08): the learning time, the planned and
completed activity counts, the attempt and accepted-judgement counts, and one evidence-linked row
per stored skill-state projection with its `demonstrated`, `needs_review` and `not_assessed` totals.

They are separate members on purpose, and that separation is the point of the read rather than a
layout choice. A step state is not a skill state (D-29): `done` means the step's own kind of work
was recorded, and it never demonstrates the skill the step teaches. A client therefore cannot read
a completed step as a promoted skill, because no member of this document holds both vocabularies.
The two documents are the engine's own contracts published unchanged — neither is re-declared here
— so a client reads exactly what the operations validated.

**The collaborator arrives through one documented seam.** `application_goal_surface` reads the
application's instance from `app.state` under `GOAL_SURFACE_ATTRIBUTE`. `create_app` composes that
instance over the composition's one facade and publishes it before this router is included, so a
goal path through the real factory answers the registered operation rather than a stale record. An
application built without the binding reports a start-up defect as `INTERNAL` rather than a silent
`404` — the same defect-not-permission rule `catalog_service` states.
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
    SKIP_PATH_STEP,
    ApplyPathChangePayload,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
    EditGoalTargetsPayload,
    GetGoalPayload,
    GetProgressPayload,
    SetGoalPayload,
    SkipPathStepPayload,
)
from roleward.engine.runtime.progress import ProgressReport, ProgressReportService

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
    """Result document of the path-progress read: the step fold and the US-14 report.

    Both members are the engine's own contract documents, published unchanged rather than
    re-declared here, so a client reads exactly what the two operations validated.

    They are deliberately not flattened into one document. `progress_check` reports what happened to
    each *step* of the path, where `done` is defined by the step's kind; `progress_report` reports
    the learner's *skill* evidence and their separate activity, attempt and minute metrics. A step
    state never promotes a skill (D-29), so keeping the two members apart is what makes that
    impossible to misread: no member of this document holds a step state and a skill state together.

    Attributes:
        progress_check: The `get_progress` fold over one path version: its pins, its watermark, one
            state per step key, the next step and the reason.
        progress_report: The US-14 read: learning minutes, planned and completed activity counts,
            attempt and accepted-judgement counts, and one evidence-linked row per skill state with
            its `demonstrated`, `needs_review` and `not_assessed` totals.
    """

    progress_check: ProgressCheck
    progress_report: ProgressReport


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
        progress: The US-14 read, which is not a catalogue operation: it reports the metrics of one
            journey's approved plan and stored skill states rather than one operation's result
            document. It shares the journey-scoped read I5.07 folds, so the two members of
            `PathProgressResult` are computed from one store rather than two adapters that could
            disagree.
    """

    facade: OperationFacade
    progress: ProgressReportService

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
        """Read the journey's learning path at the versions the payload pins or the current ones.

        The path is deterministic: rebuilding at the same goal, graph, profile and policy versions
        produces identical steps and an identical `content_hash`, so a client can compare two
        derivations rather than guess whether anything moved.

        **The current read files what it derives.** With every field `None` the handler runs the
        filing read: it derives the path and, when the journey holds no stored version at those
        pins, files the derived document as its first stored version — so the progress fold and the
        change approval, which both pin a *stored* version, have one to pin. A repeated read at the
        same pins answers that row unchanged, byte for byte. A read that **pins** anything reviews a
        proposed derivation and files nothing, and a refused derivation writes nothing either. The
        commit clock is read only when a row is about to be written.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The pins the caller reviewed, or the current versions when every field is
                `None`.

        Returns:
            The stored path version: the derived document's steps and pins at the version the read
            files, or the already stored document when the pins have not moved.

        Raises:
            NotFoundFailure: If the journey holds no goal, no pinned version, or no stored gap at
                these pins. Every case is the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` if the pinned gap watermark is not the stored one.
            ValidationFailure: `UNKNOWN_REFERENCE` for a skill outside the catalogue,
                `INVALID_DOCUMENT` when the reachable prerequisite graph is cyclic.
        """
        return self._document(DERIVE_LEARNING_PATH, scope, payload, SkillPathVersion)

    def read_path_progress(
        self, scope: Scope, payload: GetProgressPayload
    ) -> tuple[ProgressCheck, ProgressReport]:
        """Fold the step progress and report the US-14 metrics, as two separate documents.

        The two answers are read from the same journey scope but describe different things, and
        neither is derived from the other: the fold reads the recorded step facts, and the report
        reads the approved plan's activities and the stored skill-state projections. Both are
        returned rather than merged, so a caller cannot present a step state as a skill state.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The path and plan versions to fold, or `None` for the current path and the
                active approved plan. The report always describes the journey's current path and
                approved plan, because US-14's metrics are a whole-journey statement; only the fold
                honours a thread, so a step state recorded against an earlier path stays readable
                without relabelling the metrics.

        Returns:
            The fold as `ProgressCheck` — the pinned path and goal versions, the watermark, one
            entry per step key, the next step and its reason — and the report as `ProgressReport` —
            the learning minutes, the activity and attempt counts, and one evidence-linked row per
            stored skill state. No step state promotes a skill.

        Raises:
            NotFoundFailure: If the journey holds no such path or plan, identical for a foreign
                journey and an unknown one.
            ConflictFailure: `STALE_VERSION` if the plan version read is not an approved one.
            InvalidDocumentFailure: If a stored row no longer decodes.
        """
        fold = self._document(GET_PROGRESS, scope, payload, ProgressCheck)
        return fold, self.progress.read(scope)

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

    def skip_path_step(self, scope: Scope, payload: SkipPathStepPayload) -> ProgressCheck:
        """Record one `validate` step skip and answer the fold it leaves behind.

        A skip is a learner act, not a state change: the surface passes the step key, the path
        version and the learner's own reason through, and what it returns is the progress fold
        re-read **after** the event committed. The page therefore renders the server's answer and
        never patches its own copy of the fold, which is what keeps a step state the engine's
        decision rather than the browser's.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The step key, the path version it is recorded against, the learner's optional
                reason and their optional second statement of the expected version.

        Returns:
            The refreshed `ProgressCheck`: the pins, the watermark, one state per step key, the
            next step and its reason. The skipped step reports the reason that was recorded.

        Raises:
            NotFoundFailure: If the journey is foreign or unknown, or if the step key is not one the
                current path carries. Every case raises the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` when the stated path version is not the current one.
            PermissionFailure: `POLICY_REJECTED` when the step's kind is not `validate`, or when the
                step is already skipped against another path version.
            InvalidDocumentFailure: If a stored row no longer decodes.
        """
        return self._document(SKIP_PATH_STEP, scope, payload, ProgressCheck)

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
