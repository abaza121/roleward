"""Set and read the journey's versioned goal, with its targets derived from reviewed material.

The goal is the statement everything downstream derives from: the gap (I5.04) classifies the goal's
targets, the path (I5.05) orders them, and every plan pins the goal version it was aimed at. This
module is the engine half of that record and nothing else — it reads the current version, refuses a
stale expectation, derives one target per skill from reviewed material only, and appends one
immutable `Goal` through the store port.

Where a target comes from decides what may be claimed about it (D-27; ADR-014 §2)
------------------------------------------------------------------------------------
The goal's closed type decides the provenance, and this module never mixes the three sources:

* **`project` and `new_stack`** are built from a reviewed goal template named by the payload. The
  template's document version is pinned from the catalogue the handler read, never from the caller,
  so a goal cannot claim a template version this build does not serve. Every template target
  becomes one target with the type's basis — `project_template` or `stack_template` — carrying the
  template's priority, depth and stated action. No template target is ever an employer requirement.
* **`role`** may name the journey's saved job snapshot. When it does, this module proves that
  snapshot is one the journey already saved and reads the `requirement:` records minted from it,
  one target per mapped canonical skill with the `job_requirement` basis and that requirement's
  identifier *and* record version pinned. Only that basis is ever shown as employer-stated.
* **Nothing is ever invented.** A template slug the catalogue does not carry, or a requirement
  identifier this scope cannot see, is a typed refusal (`UNKNOWN_REFERENCE`/`NOT_FOUND`) rather than
  an empty or guessed goal. A requirement that mapped no canonical skill contributes no target: it
  is not a skill, so it is not promoted into one.

A revision changes the target set and nothing else (I5.03; ADR-014 §4)
---------------------------------------------------------------------
`edit_targets` appends one goal version whose target set differs by the skills the learner added and
removed. It keeps the statement, the provenance and the pinned versions of the version it replaces,
and it touches nothing else: removing an employer target leaves the requirement record, its evidence
and the reviewer's decision exactly as they were, and the gap (I5.04) is what then reports that
requirement as uncovered by the learner's choice. The learner may add only a canonical skill the
reviewed catalogue already holds (ADR-014 §9), whether or not the goal's own type would have derived
it, and removing a target the goal does not carry is a refusal rather than a silent no-op.

Absence is a state, not a gap to fill (I5.02 decision; PRD US-24 AC5, US-26)
--------------------------------------------------------------------------
A role goal whose snapshot exists but whose Job Analyst run has not produced requirements yet is
saved with **no** targets. It does not borrow a project or new-stack template (the `Goal` validator
forbids a role goal naming one) and it does not invent a skill: the absent requirement basis is
exactly what the goal page and the gap report as unfinished work, and the gap answers `not_covered`
(I5.04) rather than the goal claiming coverage it cannot derive.

Scope, versions and what this module never does
-----------------------------------------------
* **The journey comes from `Scope`.** `SetGoalPayload` and `GetGoalPayload` carry no owner or
  journey field, so a request cannot state somebody else's goal, and an owner-scoped scope is
  refused with `ValueError` because there is no owner-wide goal to answer with.
* **One immutable version per save.** The expectation is checked against the stored current version
  before any clock read and before anything is written; the next version is `current + 1` (or `1`),
  and a replay returns the row the store already holds.
* **Absence is not an oracle.** A foreign journey and a journey with no goal raise the identical
  argument-less `NotFoundFailure` the store defines (D-06/T22).
* **One row family.** `set_goal` writes one `goals` row: no plan, no path, no gap, no projection, no
  event, no record row, and it reads neither the skill profile nor any evidence.
* Nothing here opens a transaction, runs SQL, mints an identifier or calls a model; the adapter owns
  the statement and the short write transaction, exactly as `skill_profile.py` splits its
  responsibilities.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.goal import Goal, GoalTarget, GoalType, TargetBasis
from roleward.engine.contracts.requirements import Requirement, RequirementPriority
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    GoalStore,
    NotFoundFailure,
    RecordStore,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.goal_catalog import GoalCatalog
from roleward.engine.runtime.goal_templates import GoalTemplate, GoalTemplateType
from roleward.engine.runtime.operation_registry import (
    EDIT_GOAL_TARGETS,
    GET_GOAL,
    SET_GOAL,
    EditGoalTargetsPayload,
    GetGoalPayload,
    OperationHandler,
    OperationRequest,
    SetGoalPayload,
)

#: Depth a job-derived target records when its requirement states no expected depth.
#:
#: `GoalTarget.depth` is required while `Requirement.target_depth` is optional, so a requirement
#: that states no depth still becomes a target — dropping it would hide an employer requirement —
#: and the
#: target says honestly that no depth was stated. The job analysis mints every requirement with
#: `target_depth=None` today, so this is the ordinary case rather than an edge one. This mirrors
#: `api.analysis.UNSTATED_ASSERTED_LEVEL`: one fixed sentence, claiming nothing the record does not.
UNSTATED_TARGET_DEPTH: Final[str] = (
    "the saved requirement states no expected depth, so the goal asks for it at an open depth"
)

#: Priority a learner-added target records, and the reason it is the uncertain one.
#:
#: A revision answers *which skills the goal wants*, not how strongly one of them bears on
#: readiness: `EditGoalTargetsPayload` carries no priority field, so the learner stated none.
#: Recording such a target as `essential` would inflate the readiness denominator and present a
#: learner's own interest as an employer requirement, while `desirable` would state a priority
#: nobody stated either. PRD US-02's `uncertain` is the label for exactly that case, so it is the
#: only honest value.
LEARNER_ADDED_PRIORITY: Final[RequirementPriority] = RequirementPriority.UNCERTAIN

#: Depth a learner-added target records when the revision states none.
#:
#: `GoalTarget.depth` is required and `EditGoalTargetsPayload` carries no depth field, so a target
#: added from the catalogue would otherwise have to invent one. `apply` is the depth a path step
#: ends at, not a statement the learner made, so this second fixed sentence is used instead of
#: `UNSTATED_TARGET_DEPTH`: that one speaks about a saved requirement, and a learner-added target
#: has no requirement behind it. It mirrors `UNSTATED_ASSERTED_LEVEL` in `api.analysis`: one
#: sentence, identical on every such target, claiming nothing the revision does not.
LEARNER_UNSTATED_TARGET_DEPTH: Final[str] = (
    "the learner stated no expected depth for this skill, so the goal asks for it at an open depth"
)

#: Basis a template-derived goal's targets carry, by goal type (ADR-014 §2).
#:
#: `role` is deliberately absent: a role goal is built from an employer advert, so it has no
#: template basis and never names one.
_TEMPLATE_BASES: Final[Mapping[GoalType, TargetBasis]] = MappingProxyType(
    {
        GoalType.PROJECT: TargetBasis.PROJECT_TEMPLATE,
        GoalType.NEW_STACK: TargetBasis.STACK_TEMPLATE,
    }
)

#: Template document type each template-derived goal type must name, in the loader's own vocabulary.
_TEMPLATE_TYPES: Final[Mapping[GoalType, GoalTemplateType]] = MappingProxyType(
    {
        GoalType.PROJECT: GoalTemplateType.PROJECT,
        GoalType.NEW_STACK: GoalTemplateType.NEW_STACK,
    }
)

#: Strength order used when two requirements of one snapshot map the same skill.
#:
#: A goal targets each skill once (D-27), so the derivation has to choose; it keeps the strongest
#: stated priority, then the lowest requirement identifier, so the same stored requirements always
#: produce the same target. The requirement the goal did not pick stays stored and reviewed: only
#: the goal's own target set is narrowed, never the employer record.
_PRIORITY_RANK: Final[Mapping[RequirementPriority, int]] = MappingProxyType(
    {
        RequirementPriority.ESSENTIAL: 0,
        RequirementPriority.DESIRABLE: 1,
        RequirementPriority.UNCERTAIN: 2,
    }
)

#: Canonical prefix a template target must carry to become a goal target.
#:
#: `GoalTarget.skill_id` is a `SkillId`, so a reviewed template's `concept:` target cannot be a goal
#: target. It is left absent rather than relabelled as a skill: relabelling would invent a canonical
#: identifier, and refusing the whole goal would retire a reviewed template one concept target at a
#: time. The template still derives every one of its skill targets.
_GOAL_TARGET_PREFIX: Final[str] = "skill:"


def _require_journey(scope: Scope) -> str:
    """Return the journey a goal operation is scoped to.

    Args:
        scope: Authorisation scope the runtime derived from the authenticated caller.

    Returns:
        The journey identifier a goal belongs to.

    Raises:
        ValueError: If the scope names no journey. A goal is journey data (ADR-014 §1), so an
            owner-scoped call has no record to read or write; that is a caller/composition defect,
            not a learner-facing outcome (D-06).
    """
    if scope.journey_id is None:
        raise ValueError(
            "a goal is journey data, so every goal operation needs a journey-scoped scope; an "
            "owner-scoped scope names no goal to set or read (ADR-014 §1)."
        )
    return scope.journey_id


@dataclass(frozen=True, slots=True)
class GoalService:
    """The two goal operations over one store port, one catalogue and one record store.

    One instance holds no per-call state and caches neither a version nor a template, so it is safe
    to build per request while the store, the catalogue and the engine are shared. It is frozen
    because every collaborator is decided once per composition.

    Attributes:
        goals: The journey-scoped, versioned goal store the operations read and append through.
        catalog: The composed read-only catalogue that pins the graph version and resolves the
            reviewed template a project or new-stack goal names.
        records: Scope-filtered record store the role path reads its job snapshot and requirement
            records through. It is read only when the goal is a role goal naming a snapshot.
        clock: Source of the commit instant a save stamps. `Goal` carries no instant field (X5.03
            froze it without one), so the immutable row's `created_at` is stamped by the adapter,
            which the composition constructs from this same source. It is read once per accepted
            save, after the expectation check, and a naive instant is refused as a composition
            defect; a refused save therefore never consults it.
    """

    goals: GoalStore
    catalog: GoalCatalog
    records: RecordStore
    clock: Callable[[], datetime]

    def set(self, scope: Scope, payload: SetGoalPayload) -> Goal:
        """Append one immutable goal version with its derived targets.

        The order of work is the contract: the scope is proven to be journey-scoped, the stored
        current version is read and the caller's expectation compared, the targets are derived from
        reviewed material (which is where an unknown template or an invisible snapshot is refused),
        and only then is the commit instant read and the version appended.

        Args:
            scope: Journey-scoped authorisation the row is written under.
            payload: The facade-validated `SetGoalPayload`. Its goal type and provenance pair are
                already checked, so this method does not repeat them; the template's document
                version is deliberately absent from it and is pinned here.

        Returns:
            The stored goal version. On a replay of a version the store already holds this is that
            row unchanged.

        Raises:
            ValueError: If the scope names no journey, or the injected clock returns a naive
                instant. Both are caller/composition defects rather than learner outcomes (D-06).
            ConflictFailure: `STALE_VERSION` when the asserted version is not the stored one,
                including a supplied version when the journey holds no goal and `None` when it does.
                Both versions travel in the allowlisted details and nothing is written.
            ValidationFailure: `UNKNOWN_REFERENCE` when a project or new-stack goal names a slug no
                reviewed template carries, and when a role goal names a record that is not a saved
                captured source. Nothing is written either way.
            NotFoundFailure: If the scope's journey is not this owner's, or the named job snapshot
                is not visible in the scope. Identical to what a read raises (D-06).
        """
        _require_journey(scope)
        # The expectation check runs before anything else observable, so a stale save reads no clock
        # and writes nothing; `0` is the store's own spelling of "no version exists".
        current = self._current_or_none(scope)
        current_version = 0 if current is None else current.version
        expected_version = 0 if payload.expected_version is None else payload.expected_version
        if expected_version != current_version:
            raise ConflictFailure(
                expected_version=expected_version,
                actual_version=current_version,
            )
        template_slug, template_version = self._template_provenance(payload)
        targets = self._targets(scope, payload)
        instant = self.clock()
        if instant.utcoffset() is None:
            raise ValueError("the goal clock must return a timezone-aware instant")
        return self.goals.append(
            scope,
            Goal(
                type=payload.type,
                title=payload.title,
                outcome=payload.outcome,
                job_snapshot_ref=payload.job_snapshot_ref,
                template_slug=template_slug,
                template_version=template_version,
                graph_version=self.catalog.graph_version(),
                version=current_version + 1,
                targets=targets,
            ),
        )

    def edit_targets(self, scope: Scope, payload: EditGoalTargetsPayload) -> Goal:
        """Append one immutable goal version with the learner's target revision applied.

        The order of work is the contract: the scope is proven to be journey-scoped, the stored
        current version is read (a journey with no goal is `NOT_FOUND`, identical to a foreign one,
        because a revision needs a target set to revise), the caller's expectation is compared
        with it, the revised target set is built — which is where an uncatalogued added skill or a
        removed target the goal does not carry is refused — and only then is the commit instant
        read and the version appended.

        Args:
            scope: Journey-scoped authorisation the row is written under.
            payload: The facade-validated `EditGoalTargetsPayload`. Its own validator already proved
                the identifier grammar, the disjointness of the two lists and that the revision
                changes something; this method proves catalogue membership and that the removal
                addresses a target this goal actually carries.

        Returns:
            The stored goal version: the previous statement and provenance with the revised target
            set, at the next version number.

        Raises:
            ValueError: If the scope names no journey, or the injected clock returns a naive
                instant. Both are caller/composition defects rather than learner outcomes (D-06).
            ConflictFailure: `STALE_VERSION` when the asserted version is not the stored one, with
                both versions in the allowlisted details. Nothing is written and no instant is read.
            ValidationFailure: `UNKNOWN_REFERENCE` when an added skill is not in the reviewed
                catalogue, and when a removal names a skill this goal does not carry;
                `INVALID_DOCUMENT` when an added skill is already a target of this goal. Nothing is
                written either way.
            NotFoundFailure: If the journey holds no goal, and if it is not this owner's, with the
                identical argument-less failure in both cases (D-06/T22).
        """
        _require_journey(scope)
        # A revision is read-then-append, so absence is `NOT_FOUND` rather than the first save's
        # `STALE_VERSION`: there is no target set to revise, and the store refuses a foreign journey
        # with the identical failure, so neither case can be told from the other.
        current = self.goals.current(scope)
        if payload.expected_version != current.version:
            raise ConflictFailure(
                expected_version=payload.expected_version,
                actual_version=current.version,
            )
        targets = self._revised_targets(current, payload)
        instant = self.clock()
        if instant.utcoffset() is None:
            raise ValueError("the goal clock must return a timezone-aware instant")
        # Every field but the target set and the version is carried over unchanged, so a revision
        # cannot silently re-state the goal's title, outcome, template pin or graph pin.
        return self.goals.append(
            scope,
            Goal(
                type=current.type,
                title=current.title,
                outcome=current.outcome,
                job_snapshot_ref=current.job_snapshot_ref,
                template_slug=current.template_slug,
                template_version=current.template_version,
                graph_version=current.graph_version,
                version=current.version + 1,
                targets=targets,
            ),
        )

    def read(self, scope: Scope) -> Goal:
        """Read the journey's current goal version.

        Args:
            scope: Journey-scoped authorisation; the journey is the whole scope of a goal.

        Returns:
            The highest stored version as its validated contract document.

        Raises:
            ValueError: If the scope names no journey.
            NotFoundFailure: If the journey holds no goal and if it is not the owner's, with the
                identical argument-less failure in both cases.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        return self.goals.current(scope)

    def read_version(self, scope: Scope, version: int) -> Goal:
        """Read one exact goal version the journey holds.

        Args:
            scope: Journey-scoped authorisation; both key columns are applied in the statement.
            version: Exact version to read. An older version stays readable after a newer one was
                appended, which is what lets a gap, path or plan pin the goal it was derived from.

        Returns:
            The stored version as its validated contract document.

        Raises:
            ValueError: If the scope names no journey, or `version` is not a positive integer.
            NotFoundFailure: If that version is not stored for the journey. Another journey's
                version and a version that was never written raise the identical failure.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        return self.goals.version(scope, version)

    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return one handler per goal operation, keyed by registered name.

        The mapping is closed and holds exactly `set_goal`, `edit_goal_targets` and `get_goal`, so a
        composition cannot bind a fourth name to this service; the gap, path and progress
        derivations are other cards' operations.

        Returns:
            A read-only mapping of `set_goal`, `edit_goal_targets` and `get_goal` to the bound
            methods that implement them.
        """
        return MappingProxyType(
            {SET_GOAL: self._set, EDIT_GOAL_TARGETS: self._edit_targets, GET_GOAL: self._read}
        )

    def _set(self, request: OperationRequest) -> Goal:
        """Run `set_goal` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is a `SetGoalPayload`.

        Returns:
            The committed goal version.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `set` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, SetGoalPayload):
            raise ValueError("set_goal needs one SetGoalPayload")
        return self.set(request.scope, payload)

    def _edit_targets(self, request: OperationRequest) -> Goal:
        """Run `edit_goal_targets` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is an `EditGoalTargetsPayload`.

        Returns:
            The committed goal version with the revised target set.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `edit_targets` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, EditGoalTargetsPayload):
            raise ValueError("edit_goal_targets needs one EditGoalTargetsPayload")
        return self.edit_targets(request.scope, payload)

    def _read(self, request: OperationRequest) -> Goal:
        """Run `get_goal` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is an empty `GetGoalPayload`; the journey
                is the whole scope, so there is nothing else to read from it.

        Returns:
            The journey's current goal version.

        Raises:
            ValueError: If the payload is another model.
            RolewardError: Whatever `read` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, GetGoalPayload):
            raise ValueError("get_goal needs one GetGoalPayload")
        return self.read(request.scope)

    def _current_or_none(self, scope: Scope) -> Goal | None:
        """Read the current goal version, mapping the store's absence to `None`.

        Args:
            scope: Journey-scoped authorisation. The store raises the same not-found for a journey
                of another owner, which this method reports as absence, exactly as a first save
                reads a journey that holds nothing: a supplied expectation is then refused as the
                retryable `STALE_VERSION`, and a first save reaches the store's own journey guard,
                which raises the identical `NOT_FOUND` before any row is written. A foreign journey
                is therefore never written to and never distinguishable from an empty one.

        Returns:
            The stored current version, or `None` when the journey holds none.

        Raises:
            InvalidDocumentFailure: If a stored version no longer decodes. A damaged row is not
                absence, so it is never swallowed into a first save.
        """
        try:
            return self.goals.current(scope)
        except NotFoundFailure:
            return None

    def _template_provenance(self, payload: SetGoalPayload) -> tuple[str | None, int | None]:
        """Resolve the template pair one goal version records.

        Args:
            payload: Facade-validated payload; only a project or new-stack goal names a template.

        Returns:
            `(None, None)` for a role goal, and for a template-derived goal the slug the caller
            named beside the document version the catalogue serves — pinned here so no caller can
            claim a template version this build does not hold.

        Raises:
            ValidationFailure: `UNKNOWN_REFERENCE` when the catalogue carries no such slug. An
                empty goal with no targets would report the goal as already met, so the refusal
                names the slug the caller sent rather than answering with nothing.
        """
        if payload.type is GoalType.ROLE:
            return (None, None)
        slug = payload.template_slug
        if slug is None:
            # `SetGoalPayload` refuses this for a template-derived type already; stating it here
            # keeps the database write unreachable even if that validator ever changes.
            raise ValidationFailure(
                ErrorCode.UNKNOWN_REFERENCE,
                "a project or new_stack goal is built from a reviewed goal template, and none was "
                "named; without one there is no reviewed source for its targets (ADR-014 §1).",
                details={"field": "template_slug"},
            )
        return (slug, self.catalog.template_version())

    def _targets(self, scope: Scope, payload: SetGoalPayload) -> tuple[GoalTarget, ...]:
        """Derive the goal's targets from the reviewed material its type allows.

        Args:
            scope: Journey-scoped authorisation the record reads run inside.
            payload: Facade-validated payload whose type decides the source.

        Returns:
            One target per skill, sorted by `skill_id`: from the reviewed template for a project or
            new-stack goal, from the journey's analysed job requirements for a role goal that names
            a snapshot, and empty for a role goal that names none.

        Raises:
            ValidationFailure: `UNKNOWN_REFERENCE` for an unknown template slug, a template of
                another goal type, or a named record that is not a captured source.
            NotFoundFailure: If a named job snapshot is not visible in the scope.
        """
        if payload.type is GoalType.ROLE:
            return self._job_targets(scope, payload.job_snapshot_ref)
        template = self._template(payload)
        return _template_targets(template, basis=_TEMPLATE_BASES[payload.type])

    def _template(self, payload: SetGoalPayload) -> GoalTemplate:
        """Resolve the reviewed template a project or new-stack goal names.

        Args:
            payload: Facade-validated payload carrying `template_slug`.

        Returns:
            The template the catalogue holds under that slug.

        Raises:
            ValidationFailure: `UNKNOWN_REFERENCE` when no reviewed template carries the slug, and
                `INVALID_DOCUMENT` when the template serves the other template-derived goal type —
                a project goal built from a stack template would label its targets with the wrong
                basis, and a stack goal built from a project template likewise.
        """
        slug = payload.template_slug
        if slug is None:
            # Unreachable through `set`, which resolves the provenance pair first; kept so this
            # helper cannot answer with a template nobody named.
            raise ValidationFailure(
                ErrorCode.UNKNOWN_REFERENCE,
                "a project or new_stack goal names the reviewed template it is built from "
                "(ADR-014 §1).",
                details={"field": "template_slug"},
            )
        try:
            template = self.catalog.template(slug)
        except KeyError as error:
            raise ValidationFailure(
                ErrorCode.UNKNOWN_REFERENCE,
                f"no reviewed goal template carries the slug {slug!r}, so the goal's targets "
                "cannot be derived; ADR-014 §9 forbids inventing a template or its targets.",
                details={"field": "template_slug"},
            ) from error
        expected = _TEMPLATE_TYPES[payload.type]
        if template.type is not expected:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT,
                f"template {slug!r} serves a {template.type.value} goal, but the goal is a "
                f"{payload.type.value} goal; a template's targets carry the basis of the goal type "
                "it was reviewed for, so the two must agree (ADR-014 §2).",
                details={"field": "template_slug"},
            )
        return template

    def _job_targets(self, scope: Scope, snapshot_ref: str | None) -> tuple[GoalTarget, ...]:
        """Derive a role goal's targets from the requirements of its saved job snapshot.

        Args:
            scope: Journey-scoped authorisation; the snapshot and the requirement records are read
                inside it.
            snapshot_ref: `source:<uuid7>` identifier of the journey's saved job text, or `None`
                when the goal was stated before any advert was saved.

        Returns:
            One `job_requirement` target per mapped canonical skill, sorted by `skill_id`, each
            pinning the requirement identifier and record version it came from. Empty when no
            snapshot is named and when the snapshot has no requirements yet.

        Raises:
            ValidationFailure: `UNKNOWN_REFERENCE` when the named record is not a captured source,
                so it cannot be a saved job text.
            NotFoundFailure: If the named snapshot is not visible in this scope — a foreign
                journey's source and an unknown identifier raise the identical failure.
        """
        if snapshot_ref is None:
            # A learner may state a role goal before saving an advert. Nothing is borrowed from a
            # template to fill the gap: the goal records that it derives no targets (I5.02).
            return ()
        self._require_saved_source(scope, snapshot_ref)
        return _requirement_targets(
            self.records.list(scope, RecordType.REQUIREMENT), snapshot_ref=snapshot_ref
        )

    def _revised_targets(
        self, current: Goal, payload: EditGoalTargetsPayload
    ) -> tuple[GoalTarget, ...]:
        """Build the target set one revision produces from the version it revises.

        Args:
            current: The stored goal version the revision was asserted against.
            payload: Facade-validated revision, already proven to be one non-empty, disjoint change.

        Returns:
            The carried targets with the removed ones dropped and the added ones appended as
            `learner_added`, sorted by `skill_id` as `Goal` and the derived target sets are.

        Raises:
            ValidationFailure: `UNKNOWN_REFERENCE` when a removal names a skill this goal does not
                carry or an addition is not in the reviewed catalogue; `INVALID_DOCUMENT` when an
                addition is already a target of this goal. None of the three is a silent drop: the
                revision either applies to the goal the learner read or it writes nothing.
        """
        carried = {target.skill_id: target for target in current.targets}
        for skill_id in payload.remove_skill_ids:
            if skill_id not in carried:
                raise ValidationFailure(
                    ErrorCode.UNKNOWN_REFERENCE,
                    f"goal version {current.version} carries no target for {skill_id}, so there is "
                    "nothing to remove; silently ignoring the name would report a revision that "
                    "never happened (ADR-014 §4).",
                    details={"field": "remove_skill_ids"},
                )
        for skill_id in payload.add_skill_ids:
            _require_catalogued_skill(self.catalog, skill_id)
            if skill_id in carried:
                raise ValidationFailure(
                    ErrorCode.INVALID_DOCUMENT,
                    f"goal version {current.version} already targets {skill_id}; a goal targets "
                    "each skill once (D-27), so a revision adds only a skill the goal does not "
                    "carry.",
                    details={"field": "add_skill_ids"},
                )
        removed = frozenset(payload.remove_skill_ids)
        kept = tuple(target for target in current.targets if target.skill_id not in removed)
        # A learner-added target names the catalogue entry and the learner's own action only: it has
        # no requirement behind it, so it carries neither `source_ref` nor `source_version`, and its
        # priority and depth are the fixed honest defaults documented beside the two constants.
        added = tuple(
            GoalTarget(
                skill_id=skill_id,
                basis=TargetBasis.LEARNER_ADDED,
                priority=LEARNER_ADDED_PRIORITY,
                depth=LEARNER_UNSTATED_TARGET_DEPTH,
                learner_action=payload.learner_action,
            )
            for skill_id in payload.add_skill_ids
        )
        return tuple(sorted((*kept, *added), key=lambda target: target.skill_id))

    def _require_saved_source(self, scope: Scope, snapshot_ref: str) -> None:
        """Prove one named snapshot is a captured source this journey already saved.

        Args:
            scope: Journey-scoped authorisation the read runs inside.
            snapshot_ref: Record identifier the payload named.

        Returns:
            Nothing; the call succeeds only when the record exists in the scope as a captured
            source.

        Raises:
            ValidationFailure: `UNKNOWN_REFERENCE` when the record exists but is not a captured
                source, so it cannot be the saved job text a role goal targets.
            NotFoundFailure: If the record is not visible in this scope, which is the identical
                failure an unknown identifier raises (D-06/T22).
        """
        stored = self.records.read(scope, snapshot_ref)
        if not isinstance(stored.payload, CapturedSourceRecord):
            raise ValidationFailure(
                ErrorCode.UNKNOWN_REFERENCE,
                f"record {snapshot_ref} is not a saved captured source, so a role goal cannot "
                "target it; a role goal names the source:<uuid7> snapshot the journey saved "
                "(ADR-014 §1).",
                details={"field": "job_snapshot_ref", "record_id": snapshot_ref},
            )


def _require_catalogued_skill(catalog: GoalCatalog, skill_id: str) -> None:
    """Refuse an added skill the reviewed catalogue this service reads does not hold.

    The payload's own validator resolves the identifier against the committed seed already, so this
    is the service's independent proof rather than a second copy of one rule: a handler reached with
    a payload built by other means still cannot write a target nothing can teach or evidence
    (ADR-014 §9). The catalogue the service was composed with decides, exactly as it decides the
    graph version a goal pins.

    Args:
        catalog: The composed reviewed catalogue of this service instance.
        skill_id: Canonical `skill:` identifier the revision adds.

    Raises:
        ValidationFailure: `UNKNOWN_REFERENCE` when no reviewed entry carries the identifier. The
            detail names the payload field and never the stored content, and nothing is written.
    """
    if skill_id not in catalog.seed.by_id:
        raise ValidationFailure(
            ErrorCode.UNKNOWN_REFERENCE,
            f"{skill_id} is not in the reviewed catalogue this build serves, so it cannot become a "
            "goal target; ADR-014 §9 allows a learner to add only canonical skills the reviewed "
            "catalogue already holds.",
            details={"field": "add_skill_ids"},
        )


def _template_targets(template: GoalTemplate, *, basis: TargetBasis) -> tuple[GoalTarget, ...]:
    """Turn one reviewed template into the goal targets it states.

    Args:
        template: Template the catalogue resolved, whose targets are already sorted by `skill_id`.
        basis: `PROJECT_TEMPLATE` or `STACK_TEMPLATE`, decided by the goal's own type.

    Returns:
        One target per template target whose identifier is a `skill:` value, carrying the
        template's priority and depth and its stated action as `learner_action`. No `source_ref` or
        `source_version` is set: a template target is inferred preparation advice, and carrying a
        requirement reference would claim employer provenance it does not have (D-27).
    """
    targets: list[GoalTarget] = []
    for target in template.targets:
        if not target.skill_id.startswith(_GOAL_TARGET_PREFIX):
            # A `concept:` target cannot be a goal target: `GoalTarget.skill_id` is a `SkillId`.
            # Leaving it absent keeps the identifier honest; relabelling it would invent a skill.
            continue
        targets.append(
            GoalTarget(
                skill_id=target.skill_id,
                basis=basis,
                priority=target.priority,
                depth=target.depth,
                learner_action=target.rationale,
            )
        )
    return tuple(sorted(targets, key=lambda target: target.skill_id))


def _requirement_targets(
    requirements: tuple[StoredRecord[StrictModel], ...], *, snapshot_ref: str
) -> tuple[GoalTarget, ...]:
    """Turn the requirements of one job snapshot into `job_requirement` targets.

    Args:
        requirements: Current `RecordType.REQUIREMENT` records of the scope, as the scoped store
            listed them. Each carries the decoded contract document and the record version.
        snapshot_ref: Snapshot the goal named; requirements of any other snapshot are ignored.

    Returns:
        One target per mapped canonical skill, sorted by `skill_id`, each pinning the requirement
        identifier and record version. A requirement that mapped no skill contributes nothing: it is
        not a canonical skill, so it is not invented into one. When two requirements of the snapshot
        map the same skill, the strongest stated priority wins and the lower identifier breaks the
        tie, so the target set is reproducible from the stored records.
    """
    chosen: dict[str, tuple[tuple[int, str], GoalTarget]] = {}
    for record in requirements:
        requirement = record.payload
        if not isinstance(requirement, Requirement) or requirement.snapshot_id != snapshot_ref:
            continue
        rank = (_PRIORITY_RANK[requirement.priority], requirement.id)
        for skill_id in requirement.mapped_skill_ids:
            incumbent = chosen.get(skill_id)
            # The first requirement for a skill is kept until a stronger one arrives; the comparison
            # is total (priority rank, then identifier), so the same records always choose the same.
            if incumbent is not None and incumbent[0] <= rank:
                continue
            chosen[skill_id] = (
                rank,
                GoalTarget(
                    skill_id=skill_id,
                    basis=TargetBasis.JOB_REQUIREMENT,
                    priority=requirement.priority,
                    # The requirement's own depth when it states one, and one fixed sentence when it
                    # states none: a requirement is never silently dropped for lacking a depth.
                    depth=requirement.target_depth or UNSTATED_TARGET_DEPTH,
                    source_ref=requirement.id,
                    source_version=record.version,
                ),
            )
    return tuple(chosen[skill_id][1] for skill_id in sorted(chosen))
