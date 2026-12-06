"""The progress and readiness wire documents and the seam their two routes are served through.

I4.05 folds two derived views from the authoritative records of one approved plan: the next action a
learner should work on next (`get_next_action`) and the readiness report whose denominator is the
job's own requirements (`get_readiness`). Neither card owns a route and neither is bound to the
application: this module states the one protocol the two reads are served through. It defines no
route and mounts nothing, so importing it has no side effect and `create_app` still exposes no
readiness path. The one framework type it names is the request its accessor reads `app.state` from.

**The documents are the engine's own results.** Both views are already closed contract models with
no percentage, no score and no hiring probability anywhere: `NextActionReport` carries a plan
version, a watermark and the activity a learner should work on with its reason and evidence, and
`ReadinessReport` carries one row per explicit employer requirement with its coverage, evidence and
review flag. Re-deriving a second wire shape here would let the two disagree, so the routes publish
those models unchanged and the mount card binds one implementation over the readiness port.

**Both reads file a derived cache row.** `get_next_action` and `get_readiness` store their result in
the `projections` cache keyed by the plan version and the journal watermark, so a read that repeats
an already-folded view writes nothing and a fold at a newer watermark replaces the older row. This
is derived state, not authoritative state: the report can be rebuilt from the records it names, and
no plan, requirement, objective or evidence record is written by either read. The transport
therefore treats both as safe reads with no CSRF check and no replay key, which is exactly what a
browser needs to refresh a dashboard.

**Nothing private is on the wire.** A readiness row carries a requirement identifier, its priority,
a closed coverage value, accepted evidence identifiers, objective identifiers and a reason — never a
CV line, a source excerpt or a private note. A recommendation carries the activity identifier, its
title, its exact minutes, the reason it comes next and the evidence that motivated it. Neither view
carries a model narrative: `narration` stays `None`, because this operation calls no model and no
narrative could upgrade a row (IDD §7.3).

**A refusal is typed, never a guess.** An absent plan version, a journey of another owner, a
journey with no active plan and a plan version still in draft are `NotFoundFailure` and
`PermissionFailure` respectively, raised by the implementation inside its scoped statements. The
transport adds no existence check of its own, so "not yours" and "does not exist" stay the identical
answer D-06 requires.
"""

from __future__ import annotations

from typing import Final, Protocol, cast, runtime_checkable

from fastapi import Request

from roleward.engine.contracts.assessment import ReadinessReport
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.operation_registry import NextActionReport

#: Name the composed readiness surface is stored under on `app.state`.
READINESS_SURFACE_ATTRIBUTE: Final[str] = "readiness_surface"

#: Safe text an application without a composed surface reports at start-up rather than per request.
MISSING_READINESS_SURFACE_MESSAGE: Final[str] = (
    "this application holds no readiness surface; the mount card composes the storage-backed "
    "implementation onto app.state before the readiness router is included"
)


@runtime_checkable
class ReadinessSurface(Protocol):
    """The two derived reads the transport calls (X.10 implements this over the readiness port).

    Every method takes the caller's `Scope` first and applies it inside the statements it runs, so a
    journey belonging to another owner and one that never existed are the identical
    `NotFoundFailure`. Neither method takes an owner or a journey from a caller value, and neither
    takes a replay key: both are reads that fold and cache derived state idempotently.

    Every refusal is a typed `RolewardError`, so the one central error mapper renders each status,
    and no route invents an envelope.
    """

    def next_action(self, scope: Scope, plan_version: RecordVersion | None) -> NextActionReport:
        """Fold and cache the one activity the learner should work on next.

        The implementation calls the engine's `get_next_action` through its facade, so the published
        recommendation order and the evidence-linked reason are the engine's own. The result is
        pinned to the approved plan version and the journal watermark it was read at.

        Args:
            scope: Owner and journey the recommendation belongs to; the journey must be set.
            plan_version: Exact approved plan version to answer from, or `None` for the journey's
                active version.

        Returns:
            The recommendation report; `next_action` is `None` when every scheduled activity's
            objectives are demonstrated or the plan schedules none.

        Raises:
            NotFoundFailure: If the journey holds no approved plan or no record at the pinned
                version. A foreign journey and an unknown version answer identically.
            ValidationFailure: `POLICY_REJECTED` when the named plan version is not approved, so a
                draft can never be recommended from.
            ConflictFailure: `STALE_VERSION` if storage already holds a recommendation at a newer
                watermark; the cache never moves backwards.
            InvalidDocumentFailure: If a stored input or cache row no longer decodes.
        """
        ...

    def readiness(self, scope: Scope, plan_version: RecordVersion | None) -> ReadinessReport:
        """Fold and cache one deterministic readiness report for an approved plan version.

        The implementation calls the engine's `get_readiness` through its facade, so the per-
        requirement coverage, the review flag and the counts are the engine's own. `narration` is
        always `None`: this read calls no model, and no model may upgrade a coverage row.

        Args:
            scope: Owner and journey the report belongs to; the journey must be set.
            plan_version: Exact approved plan version to report on, or `None` for the active one.

        Returns:
            The report with one row per explicit requirement, the same next action the progress read
            selects, the evidence policy version and the watermark its inputs were read at.

        Raises:
            NotFoundFailure: If the journey holds no approved plan or no record at the pinned
                version, identical to an absent one.
            ValidationFailure: `POLICY_REJECTED` when the named plan version is not approved or the
                job states no explicit requirement, so inferred topics never form the denominator.
            ConflictFailure: `STALE_VERSION` if storage already holds a report at a newer watermark.
            InvalidDocumentFailure: If a stored input or cache row no longer decodes.
        """
        ...


def application_readiness_surface(request: Request) -> ReadinessSurface:
    """Return the readiness surface the application was composed with.

    Args:
        request: Request being handled. X.10 stores the composed surface on `app.state` beside the
            engine, so no module-level surface exists and one process cannot serve two databases.

    Returns:
        The application's readiness surface. Reading the attribute opens no connection and calls no
        model.

    Raises:
        RuntimeError: If the application holds no surface, which means the router was included by
            an application that did not compose one. That is a start-up defect reported as
            `INTERNAL`, not a learner outcome.

    Notes:
        The returned value is a `cast` rather than an `isinstance` check because `ReadinessSurface`
        is a structural protocol: a runtime check would assert method names, not their contracts,
        and would still let a wrong implementation through. A test application installs its own
        implementation on the same attribute and this accessor serves it unchanged.
    """
    surface: object = getattr(request.app.state, READINESS_SURFACE_ATTRIBUTE, None)
    if surface is None:
        raise RuntimeError(MISSING_READINESS_SURFACE_MESSAGE)
    return cast("ReadinessSurface", surface)


__all__ = [
    "READINESS_SURFACE_ATTRIBUTE",
    "ReadinessSurface",
    "application_readiness_surface",
]
