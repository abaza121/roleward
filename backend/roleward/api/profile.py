"""The skill-profile surface: the one seam the two owner-scoped profile routes dispatch through.

The profile is the durable onboarding record that outlives any single journey (ADR-014 §3;
ADR-015 §3; D-26). I5.01 already implements both operations — `save_skill_profile` and
`get_skill_profile` — behind the operation catalogue, and this module is the transport's half of
that: two frozen methods that dispatch the registered operation with the caller's scope and hand
back the result document the engine validated, and nothing else.

**The facade is the only path, and the scope is the caller's own.** Every method takes a `Scope`
first and passes it to the operation unchanged. Neither method takes an owner, a journey or a
version from a caller value, so a profile cannot be read or written for somebody else; the owner
arrives from the session through `principal_scope`, exactly as plan §5 requires. The profile is not
journey data, so a journey-scoped scope reads the same record — the engine states that rule and this
module does not restate it.

**No rule is re-implemented here.** The expected-version comparison, the `STALE_VERSION` refusal,
the catalogue membership of a self-reported skill and the immutability of a version are all decided
by the engine service the operation dispatches. This surface validates nothing of its own, writes no
SQL, opens no transaction and reads no clock: it observes the operation's result and reports the
typed failure it raises.

**A self-report is never evidence.** Nothing here can promote a skill: `SkillProfileVersion` carries
a closed `SelfReportedLevel` and no `SkillState`, no `EvidenceId` and no proficiency score, so the
document this surface returns has no field an evidence claim could occupy. That is a property of the
frozen contract rather than of this projection, which is why this module adds no field to it.

**The collaborator arrives through one documented seam.** `ProfileSurface` is the structural
protocol; `application_profile_surface` reads the application's instance from `app.state` under
`PROFILE_SURFACE_ATTRIBUTE`. `create_app` composes that instance over the composition's one facade
and publishes it before this router is included, so a request that reached either path through the
real factory answers the registered operation rather than a stale record. An application built
without the binding reports a start-up defect as `INTERNAL` rather than a silent `404` — the same
defect-not-permission rule `catalog_service` states.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, cast

from fastapi import Request

from roleward.engine.contracts.envelope import OperationResult
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.operation_registry import (
    GET_SKILL_PROFILE,
    SAVE_SKILL_PROFILE,
    GetSkillProfilePayload,
    SaveSkillProfilePayload,
)

#: Name the application's composed profile surface is stored under on `app.state`.
#:
#: The mount card (W5.09a) binds the composed instance here; this module only names the attribute,
#: so the reader below and the binding cannot drift apart.
PROFILE_SURFACE_ATTRIBUTE: Final[str] = "profile_surface"

#: Safe text an application without a composed surface reports rather than serving a stale record.
#:
#: It names a composition defect, never a learner outcome: a router included by an application that
#: bound no surface is an application built wrongly, so it fails loudly instead of reporting that
#: this caller has no profile.
MISSING_PROFILE_SURFACE_MESSAGE: Final[str] = (
    "this application holds no skill-profile surface; the mount card composes the operation-backed "
    "implementation onto app.state before the profile router is included"
)


#: The closed options value every dispatch passes. Neither profile operation declares an option, so
#: this is the one accepted shape and it is built once rather than per request.
_NO_OPTIONS: Final[OperationOptions] = OperationOptions()


@dataclass(frozen=True, slots=True)
class ProfileSurface:
    """The two owner-scoped profile operations over the one composed operation facade.

    One instance holds the facade and no per-call state, so it is safe to share across requests. It
    is frozen because the facade is decided once per composition: a surface whose facade could be
    swapped between calls would make "which composition answered" an untestable fact of call order.

    Every method takes the caller's `Scope` first and never an owner from a payload, so the owner a
    profile is read or written for is the session's own. Every refusal is a typed `RolewardError`
    the engine raised, so the one central error mapper renders its status and this module invents no
    envelope.

    Attributes:
        facade: The composition's one entry point. It validates the payload with the registered
            operation's own model, runs the handler with exactly the scope it was given and
            validates the handler's return value against the registered result model, so this
            surface never restates a boundary.
    """

    facade: OperationFacade

    def read_skill_profile(self, scope: Scope) -> SkillProfileVersion:
        """Read the caller's current profile version.

        Args:
            scope: Owner authorisation derived from the session. A journey in it is ignored, because
                a profile belongs to its owner and outlives any single journey.

        Returns:
            The highest stored version as its validated contract document.

        Raises:
            NotFoundFailure: If the owner holds no profile version. The failure is argument-less and
                identical to the one a foreign owner's read raises, so absence is not an oracle.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        return self._document(GET_SKILL_PROFILE, scope, GetSkillProfilePayload())

    def save_skill_profile(
        self, scope: Scope, payload: SaveSkillProfilePayload
    ) -> SkillProfileVersion:
        """Append one immutable profile version at the version the learner expects.

        Args:
            scope: Owner authorisation the row is written under; its journey, if any, is ignored.
            payload: The already-validated save document. Its skills are canonically ordered and
                present in the reviewed catalogue because the operation's own model proved both, so
                this surface re-checks neither.

        Returns:
            The committed profile version, or the stored row unchanged on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` when the asserted version is not the stored one, with
                both versions in the allowlisted details and nothing written.
            NotFoundFailure: If the scope's owner does not exist, identical to what a read raises.
            InvalidDocumentFailure: If a stored profile version no longer decodes.
        """
        return self._document(SAVE_SKILL_PROFILE, scope, payload)

    def _document(self, operation: str, scope: Scope, payload: object) -> SkillProfileVersion:
        """Dispatch one registered operation and re-validate its result into the document.

        Args:
            operation: Registered operation name; a name the catalogue does not declare is a
                `POLICY_REJECTED` the facade raises.
            scope: The caller's own authorisation scope, passed through unchanged.
            payload: The operation's own payload model; the facade validates it against the
                registered model, so a caller cannot substitute a wider shape.

        Returns:
            The result document as `SkillProfileVersion`.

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
        return SkillProfileVersion.model_validate(envelope.result)


def application_profile_surface(request: Request) -> ProfileSurface:
    """Return the profile surface the application was composed with.

    Args:
        request: Request being handled. The mount card stores the composed surface on `app.state`,
            so no module-level surface exists and one process cannot serve two databases.

    Returns:
        The application's profile surface. Reading the attribute opens no connection and calls no
        model.

    Raises:
        RuntimeError: If the application holds no surface, which means this router was included by
            an application that did not compose one. That is a start-up defect reported as
            `INTERNAL`, not a learner outcome.

    Notes:
        The value is a `cast` rather than an `isinstance` check for the same reason
        `catalog_service` casts: the protocol states two method contracts, and a runtime type check
        would assert the class a test chose rather than what it answers.
    """
    surface: object = getattr(request.app.state, PROFILE_SURFACE_ATTRIBUTE, None)
    if surface is None:
        raise RuntimeError(MISSING_PROFILE_SURFACE_MESSAGE)
    return cast("ProfileSurface", surface)


__all__ = [
    "MISSING_PROFILE_SURFACE_MESSAGE",
    "PROFILE_SURFACE_ATTRIBUTE",
    "ProfileSurface",
    "application_profile_surface",
]
