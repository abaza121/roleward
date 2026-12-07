"""Save and read the owner-scoped, immutable skill profile (ADR-014 §3; ADR-015 §3; D-26).

The profile is the one durable onboarding record that outlives a single goal: a learner states the
skills they already have, the learner keeps that record when they abandon the rail before a journey
exists, and every later flow — the gap, the path, the golden journeys — pins a profile version. This
module is the engine half of that record and nothing else: it reads the current version, refuses a
stale expectation, builds the next immutable `SkillProfileVersion` from the already-validated
payload and appends it through the store port.

Four rules are the contract and none of them is negotiable:

* **A self-report is never evidence.** Saving a profile writes one row in one table and no evidence
  record, no projection and no journal event. `SelfReportedLevel` never satisfies a prerequisite,
  never removes a path step and never appears as a projected skill state, so a save that wrote a
  projection would be a different operation than this one.
* **The owner comes from `Scope`.** The service takes the scope as its own argument and never reads
  an owner from a payload: `SaveSkillProfilePayload` and `GetSkillProfilePayload` have no owner,
  journey or scope field, so a request cannot name somebody else's profile. `scope.journey_id` is
  deliberately ignored — a profile outlives any single journey and a journey-scoped scope is still
  the owner's one profile.
* **A version is immutable.** A correction appends `current + 1`; nothing is edited in place and no
  older version stops being readable, so a document derived from version 2 keeps reading version 2.
* **Absence is not an oracle.** A read raises the argument-less `NotFoundFailure` for a version the
  owner does not hold, and the store raises the same failure for another owner's version, so the two
  cases are indistinguishable (D-06/T22).

The one instant a save needs comes from the injected clock, read once and only after the expectation
check has passed, so a refused save reads no clock. Nothing here opens a transaction, writes SQL,
mints an identifier, mints a run identifier, calls a model or reads wall-clock time; the adapter
owns the statement and the short write transaction, exactly as `readiness.py` and `planning.py`
split their responsibilities.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType

from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.ports.store import ConflictFailure, NotFoundFailure, SkillProfileStore
from roleward.engine.runtime.operation_registry import (
    GET_SKILL_PROFILE,
    SAVE_SKILL_PROFILE,
    GetSkillProfilePayload,
    OperationHandler,
    OperationRequest,
    SaveSkillProfilePayload,
)


@dataclass(frozen=True, slots=True)
class SkillProfileService:
    """The two goal-layer profile operations over one store port and one clock.

    One instance holds no per-call state and caches no version, so it is safe to build per request
    while the store and its engine are shared. It is frozen because both collaborators are decided
    once per composition: a service whose store could be swapped between calls would make "which
    store answered" an untestable fact of call order.

    Attributes:
        store: The owner-scoped, versioned profile store the operations read and append through.
        clock: Source of the one commit instant a save stamps on the version it appends. It must
            return a timezone-aware instant; the model refuses a naive one.
    """

    store: SkillProfileStore
    clock: Callable[[], datetime]

    def save(self, scope: Scope, payload: SaveSkillProfilePayload) -> SkillProfileVersion:
        """Append one immutable profile version at the version the learner expects.

        The expectation is checked against the stored current version before any instant is read and
        before anything is written: `expected_version=None` is accepted only when the owner holds no
        version yet, and a supplied version must equal the stored one. The next version is then
        `current + 1` (or `1`), carrying the payload's skills and corrections exactly as validation
        left them, and it is appended through the store.

        Args:
            scope: Owner authorisation the row is written under. Its journey, if any, is ignored: a
                profile belongs to its owner and outlives any single journey.
            payload: The facade-validated `SaveSkillProfilePayload`. Its skills are already proven
                to be canonical catalogue entries in ascending identifier order, so this method
                performs no second catalogue or ordering check.

        Returns:
            The version the store reports. On a first write that is the version built here; when the
            asserted version is already stored — a retried save whose expectation was read before
            the first commit landed — it is the stored row unchanged, so the learner sees the same
            profile rather than an error.

        Raises:
            ConflictFailure: `STALE_VERSION` when the asserted version is not the stored one,
                including a supplied version when no profile exists and `None` when one does. Both
                versions travel in the allowlisted details and nothing is written.
            NotFoundFailure: If the scope's owner does not exist. Identical to what a profile read
                raises, so the failure cannot be used to probe accounts.
            InvalidDocumentFailure: If a stored profile version no longer decodes as its contract.
            ValueError: If the injected clock returns a naive instant. That is a composition defect,
                not a learner-facing outcome (D-06).
        """
        current = self._current_or_none(scope)
        # `0` is the store's own spelling of "no version exists", so a `None` expectation and an
        # absent profile compare equal in one comparison and both mismatch cases fall out of it.
        current_version = 0 if current is None else current.version
        expected_version = 0 if payload.expected_version is None else payload.expected_version
        if expected_version != current_version:
            raise ConflictFailure(
                expected_version=expected_version,
                actual_version=current_version,
            )
        instant = self.clock()
        if instant.utcoffset() is None:
            raise ValueError("the skill-profile clock must return a timezone-aware instant")
        return self.store.append(
            scope,
            SkillProfileVersion(
                version=current_version + 1,
                skills=payload.skills,
                corrections=payload.corrections,
                updated_at=instant,
            ),
        )

    def read(self, scope: Scope) -> SkillProfileVersion:
        """Read the owner's current profile version.

        Args:
            scope: Owner authorisation. A journey-scoped scope reads the same profile, because the
                profile is not journey data.

        Returns:
            The highest stored version as its validated contract document.

        Raises:
            NotFoundFailure: If the owner holds no profile version. The failure is argument-less and
                identical to the one a foreign owner's read raises, so absence is not an oracle.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        return self.store.current(scope)

    def read_version(self, scope: Scope, version: int) -> SkillProfileVersion:
        """Read one exact profile version the owner holds.

        Args:
            scope: Owner authorisation; a journey in the scope does not narrow the read.
            version: Exact version to read. An older version stays readable after a newer one was
                appended, which is what lets a document pin the version it was derived from.

        Returns:
            The stored version as its validated contract document.

        Raises:
            NotFoundFailure: If that version is not stored for the owner. A version of another owner
                and a version that was never written raise the identical failure.
            InvalidDocumentFailure: If the stored payload no longer decodes.
            ValueError: If `version` is not a positive integer. A caller defect, not a domain
                outcome (D-06); the store states it, so this method does not restate the rule.
        """
        return self.store.version(scope, version)

    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return one handler per profile operation, keyed by registered name.

        The mapping is closed and holds exactly the two names this service implements, so a caller
        cannot bind a third operation to it and the composition binds only what exists. Each handler
        narrows the facade-validated payload to its own model and passes the request's scope
        through, which is the only path an owner can reach a profile by.

        Returns:
            A read-only mapping of `save_skill_profile` and `get_skill_profile` to the bound methods
            that implement them.
        """
        return MappingProxyType(
            {
                SAVE_SKILL_PROFILE: self._save,
                GET_SKILL_PROFILE: self._read,
            }
        )

    def _save(self, request: OperationRequest) -> SkillProfileVersion:
        """Run `save_skill_profile` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is a `SaveSkillProfilePayload`.

        Returns:
            The version the store reports, which is the committed profile version.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect rather than a
                caller outcome.
            RolewardError: Whatever `save` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, SaveSkillProfilePayload):
            raise ValueError("save_skill_profile needs one SaveSkillProfilePayload")
        return self.save(request.scope, payload)

    def _read(self, request: OperationRequest) -> SkillProfileVersion:
        """Run `get_skill_profile` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is an empty `GetSkillProfilePayload`; the
                owner is the whole scope, so there is nothing else to read from it.

        Returns:
            The owner's current profile version.

        Raises:
            ValueError: If the payload is another model. The read takes no field, so a payload that
                is not this model cannot have been produced by the catalogue.
            RolewardError: Whatever `read` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, GetSkillProfilePayload):
            raise ValueError("get_skill_profile needs one GetSkillProfilePayload")
        return self.read(request.scope)

    def _current_or_none(self, scope: Scope) -> SkillProfileVersion | None:
        """Read the current version, mapping the store's absence to `None`.

        Args:
            scope: Owner authorisation. A profile read never reports the owner, so the store's
                `NotFoundFailure` can only mean "this owner holds no version yet".

        Returns:
            The stored current version, or `None` when the owner holds none.

        Raises:
            InvalidDocumentFailure: If a stored version no longer decodes. A damaged row is not
                absence, so it is never swallowed into a first save.
        """
        try:
            return self.store.current(scope)
        except NotFoundFailure:
            return None
