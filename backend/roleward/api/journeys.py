"""Journey application service: the owner-scoped create, resume and list operations of H2.

This module is the application half of PRD US-01 ("register and resume a journey"): it turns the
form a learner submits into a validated `Journey` record plus its `journeys` projection, commits
both through C4's single idempotent commit path, and reads them back inside the caller's
authorisation scope. The transport routes live in `roleward.api.routes.journeys` and the SQL in
`roleward.adapters.persistence.sqlite`; nothing here imports FastAPI.

**The form is not the contract.** PRD US-04 asks the learner for the mode, the start date, exactly
one horizon (`duration_weeks` or `target_date`), weekly hours and an optional total cap. A deadline
within a study week also requires the learner's available minutes for that partial week.

The service limits both horizons before allocating the capacity array. Each full week gets
`hours_per_week * 60` minutes, and the final partial week gets the learner's explicit budget.
A deadline on or before `starts_on` is refused because there is no study week to fill.

`JourneyConstraints` validates the derived horizon and capacity count. The H3 form applies
PRD US-04's local-calendar rule for selecting dates.

**Owner scope comes from the session, never from a body.** Every method takes the `Scope` the H1
dependency derived from the session cookie. The authoritative journey record is owner-scoped: it is
written with `journey_id=None` and read with the same scope. The projection lookup also filters
by owner and supplies the immutable record version for a detail read. A foreign identifier and an
unknown one raise the identical `NOT_FOUND` failure.

**One active journey.** H2 stores journeys with the literal status `active` and the commit path
refuses a second active one for the same account inside its own write transaction. The projection
value below is therefore not a status a client may choose; a later task owns archive, arrow and
reactivation, which is why no status enum is invented here.

**Idempotency without a second rule.** A create mints the journey identifier before the commit, and
the request hash covers that identifier, so a retry has to rebuild the *same* request. The service
therefore asks the commit path for the receipt the key already stored — a read, not a second
idempotency rule — and uses the committed identifier and the journey's recorded creation time. The
commit path still decides replay versus `IDEMPOTENCY_CONFLICT` by comparing request hashes, so the
same key with a different form is a 409 and writes nothing.

**A concurrent create with one key is a replay, not a conflict.** Two attempts can read "no receipt
for this key" at the same time and mint two different journey identifiers, and the commit path then
sees the winner's key with a hash it cannot explain. The service catches that one failure, re-reads
the stored receipt once, rebuilds the request from the values the winner committed and commits
again: the second commit replays the winner's receipt and writes nothing. There is no loop — one
re-read, then the failure stands — and a genuinely different form still rebuilds a different hash
and stays `IDEMPOTENCY_CONFLICT`.

**A replay is reported, not hidden.** Every write returns a `JourneyDetail` whose `replayed` flag is
true when the commit returned an earlier attempt's receipt instead of writing. Both replay paths
(the sequential retry and the concurrent loser) set it, and the route emits no domain telemetry
event for such a result, so a retry is not counted as a second action (H5, findings F-15 and F-16).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from types import MappingProxyType
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.commit import (
    ACTIVE_JOURNEY_STATUS,
    ChangeSet,
    CommitReceipt,
    IdempotencyConflictFailure,
    JourneyProjectionWrite,
    OperationRun,
    RecordChange,
    SqliteCommitter,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.ids import JourneyId, RunId
from roleward.engine.contracts.journey import (
    DAYS_PER_WEEK,
    MINUTES_PER_HOUR,
    Journey,
    JourneyConstraints,
    JourneyMode,
    has_partial_final_week,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, JourneyRecord, StoredRecord

#: Longest accepted journey title, in characters (PRD US-04 form; UI copy in H3).
TITLE_MAX_LENGTH: Final[int] = 120

#: Upper bound on the declared weekly hours a journey may state.
#:
#: PRD US-04 requires positive weekly hours but names no ceiling; a bound is needed because the
#: derived weekly capacity is `hours * 60` and an unbounded value would write an absurd plan budget.
#: 80 hours leaves no room in a week for sleep or anything else, so no honest journey can exceed it.
HOURS_PER_WEEK_MAX: Final[int] = 80

#: Maximum number of weekly capacity entries a journey write may allocate.
MAX_DURATION_WEEKS: Final[int] = 104

#: Default title per mode, used when the form supplies none (PRD US-04 leaves the title optional).
DEFAULT_TITLES: Final[Mapping[JourneyMode, str]] = MappingProxyType(
    {
        JourneyMode.CAREER_TRANSITION: "Career transition journey",
        JourneyMode.INTERVIEW_SPRINT: "Interview sprint journey",
    }
)

#: Operation name a journey create commits under. It is part of the idempotency key's uniqueness.
CREATE_JOURNEY_OPERATION: Final[str] = "create_journey"

#: Operation name a journey update commits under.
UPDATE_JOURNEY_OPERATION: Final[str] = "update_journey"

#: Prefix of a journey identifier (`journey:<lowercase uuid7>`, D-04's instance grammar).
JOURNEY_ID_PREFIX: Final[str] = "journey:"

#: Prefix of an operation run identifier (`run:<lowercase uuid7>`, D-04's instance grammar).
RUN_ID_PREFIX: Final[str] = "run:"

#: Safe text a stored receipt that does not name exactly one journey record carries.
RECEIPT_RECORD_MISMATCH_MESSAGE: Final[str] = (
    "the stored create receipt does not name exactly one journey record; the idempotency or "
    "operation-run row was changed outside the commit path"
)


def utc_now() -> datetime:
    """Return the current instant from the process clock.

    Returns:
        The current timezone-aware UTC instant. It is injected into `JourneyService` so a test can
        freeze the clock, and it is read before the write transaction opens, never inside it.
    """
    return datetime.now(UTC)


def mint_journey_id() -> JourneyId:
    """Mint one journey identifier in D-04's instance grammar.

    Returns:
        `journey:` followed by a lowercase UUIDv7, for example
        `journey:0190f3a0-1111-7000-8000-000000000000`. It is minted before the commit so the
        request, its record version and its projection name one identifier.
    """
    return f"{JOURNEY_ID_PREFIX}{uuid.uuid7()}"


def mint_run_id() -> RunId:
    """Mint one operation run identifier in D-04's instance grammar.

    Returns:
        `run:` followed by a lowercase UUIDv7. The identifier port that will own generation is not
        implemented in this milestone, so the composition root supplies the only implementation the
        API calls, exactly as `roleward.api.app.new_run_id` does for the facade.
    """
    return f"{RUN_ID_PREFIX}{uuid.uuid7()}"


def utc_text(value: datetime) -> str:
    """Render one instant as the ISO-8601 UTC text every journey response carries.

    Args:
        value: Timezone-aware instant, normally a value the store already returned in UTC.

    Returns:
        For example `2026-12-06T09:30:00Z`: the instant in UTC with a `Z` suffix, which is the
        spelling the H2 response contract fixes and the one a browser parses without a local-time
        guess.

    Raises:
        ValueError: If the value carries no timezone; a naive instant has no UTC spelling.
    """
    if value.utcoffset() is None:
        raise ValueError("a journey timestamp must carry a timezone")
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class JourneyForm(BaseModel):
    """The fields PRD US-04 asks a learner for, shared by create and update.

    It is deliberately a plain `BaseModel` rather than the wire `StrictModel`: a request body has no
    `schema_version` to state, and accepting one would invite a client to pin a contract version it
    does not control. Unknown fields are still refused, so a body carrying `owner_id`, `journey_id`
    or `status` is a validation failure instead of an accepted field.

    Attributes:
        title: Optional display title, trimmed by the validator. `None` means "use the mode's
            default"; an empty or whitespace-only title is refused rather than silently replaced.
        mode: Preparation mode (PRD section 1.3).
        starts_on: First day of the first study week.
        duration_weeks: Number of study weeks, for a duration-bound journey.
        target_date: Deadline for a deadline-bound journey. Exactly one of this and
            `duration_weeks` is set.
        final_week_capacity_minutes: Explicit study minutes for a partial final week, if any.
        hours_per_week: Positive weekly study hours, at most `HOURS_PER_WEEK_MAX`.
        total_cap_minutes: Optional hard ceiling on total scheduled minutes, positive when present.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    title: Annotated[str, Field(max_length=TITLE_MAX_LENGTH)] | None = None
    mode: JourneyMode
    starts_on: date
    duration_weeks: Annotated[int, Field(ge=1, le=MAX_DURATION_WEEKS, strict=True)] | None = None
    target_date: date | None = None
    final_week_capacity_minutes: Annotated[int, Field(ge=0, strict=True)] | None = None
    hours_per_week: Annotated[int, Field(ge=1, le=HOURS_PER_WEEK_MAX, strict=True)]
    total_cap_minutes: Annotated[int, Field(ge=1, strict=True)] | None = None

    @field_validator("title")
    @classmethod
    def _trimmed_title(cls, value: str | None) -> str | None:
        """Trim a supplied title and refuse one that is only whitespace.

        Args:
            value: Submitted title, or `None` when the form omitted it.

        Returns:
            The trimmed title, or `None` when it was omitted.

        Raises:
            ValueError: If the title is empty or whitespace once its ends are removed. The message
                names the rule and never repeats the value.
        """
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("a journey title may not be blank")
        return trimmed


class CreateJourneyRequest(JourneyForm):
    """Body of `POST /api/v1/journeys`: the whole US-04 form for a new journey.

    It adds no field to `JourneyForm`; naming the shape is what lets the route document it and the
    service refuse a partial create.
    """


class UpdateJourneyRequest(JourneyForm):
    """Body of `PATCH /api/v1/journeys/{journey_id}`: a full replacement plus the version read.

    Attributes:
        expected_version: Version the client last read. A different stored version is
            `STALE_VERSION` and writes nothing; there is no partial update, because a journey's
            constraints have to stay one coherent set (Engine Spec section 5.2).
    """

    expected_version: Annotated[int, Field(ge=1, strict=True)]


@dataclass(frozen=True, slots=True)
class JourneyDetail:
    """The view one journey detail response reports.

    Attributes:
        journey_id: Journey identifier.
        title: Display title for this version.
        status: Stored journey status; `active` for every journey H2 creates.
        constraints: The authoritative record's frozen constraints, including the full per-week
            capacity and the horizon.
        hours_per_week: Declared whole-week hours, even for a journey shorter than one week.
        final_week_capacity_minutes: Explicit partial-week capacity, or None if absent.
        updated_at: Commit time of this version, timezone-aware.
        version: Record version of this view.
        replayed: True when this view is the receipt of a request that already committed, replayed
            instead of written, so the caller can tell a retry from a new action. A read, a list
            and a first write all report False.
    """

    journey_id: JourneyId
    title: str
    status: str
    constraints: JourneyConstraints
    hours_per_week: int
    final_week_capacity_minutes: int | None
    updated_at: datetime
    version: int
    replayed: bool


@dataclass(frozen=True, slots=True)
class JourneySummary:
    """One entry of the journey list, taken from the typed projection row.

    Attributes:
        journey_id: Journey identifier.
        title: Display title.
        status: Stored journey status.
        mode: Preparation mode.
        target_date: Deadline, or `None` for a duration-bound journey.
        hours_per_week: Declared weekly hours.
        capacity_minutes: Exact per-week capacity in minutes, first week first.
        updated_at: Last change time, timezone-aware.
        version: Projection version of the view.
    """

    journey_id: JourneyId
    title: str
    status: str
    mode: JourneyMode
    target_date: date | None
    hours_per_week: int
    capacity_minutes: tuple[int, ...]
    updated_at: datetime
    version: int


class JourneyService:
    """Journey create, read, list and replace over one database engine.

    One instance wraps one engine for the duration of one request-shaped unit of work and holds no
    state beyond the injected clock and identifier sources, so it may be constructed per request
    while the engine and its pool are shared.

    Attributes:
        _store: Owner-scoped record and projection reads.
        _committer: The single authoritative commit path.
        _clock: Source of every timestamp the service writes, read outside the write transaction.
        _new_journey_id: Source of journey identifiers, injectable for deterministic tests.
        _new_run_id: Source of operation-run identifiers, injectable for deterministic tests.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        clock: Callable[[], datetime] = utc_now,
        new_journey_id: Callable[[], JourneyId] = mint_journey_id,
        new_run_id: Callable[[], RunId] = mint_run_id,
    ) -> None:
        """Bind the service to one engine and its clock and identifier sources.

        Args:
            engine: Engine returned by `create_sqlite_engine`. Constructing the store and the commit
                path opens no connection, so a caller may build the service before a request proves
                it has a session.
            clock: Source of the current instant; defaults to `utc_now`.
            new_journey_id: Source of journey identifiers; defaults to `mint_journey_id`.
            new_run_id: Source of operation-run identifiers; defaults to `mint_run_id`.
        """
        self._store = SqliteRecordStore(engine)
        self._committer = SqliteCommitter(engine)
        self._clock = clock
        self._new_journey_id = new_journey_id
        self._new_run_id = new_run_id

    def create(
        self, scope: Scope, form: CreateJourneyRequest, idempotency_key: str
    ) -> JourneyDetail:
        """Create the account's journey and return its committed view.

        Args:
            scope: Owner-scoped authorisation scope derived from the session; `journey_id` is
                `None`, because the journey does not exist until this call commits.
            form: Validated US-04 form.
            idempotency_key: Caller-supplied replay key, unique per owner and operation.

        Returns:
            The journey as it stands after the commit, or the view the original commit produced when
            this key and form already committed. `replayed` is true for both replay paths.

        Raises:
            InvalidDocumentFailure: If the form names both horizons or neither, if the deadline is
                not after `starts_on`, or if the derived constraints are refused.
            ActiveJourneyConflict: If the account already has an active journey. The commit wrote
                nothing, so the existing journey is untouched.
            IdempotencyConflictFailure: If the key already committed a different form.
            NotFoundFailure: If the identifier a replay names is no longer visible in this scope.
        """
        # An existing receipt supplies the identifier and allows reconstruction of old requests.
        # Fall back to the winning receipt if a concurrent create commits between lookup and write.
        now = self._clock()
        stored = self._committer.stored_receipt(scope, CREATE_JOURNEY_OPERATION, idempotency_key)
        constraints = _derive_constraints(form, stored)
        if stored is None:
            journey_id = self._new_journey_id()
            created_at = now
        else:
            # A retry replays the receipt, so the identifier and the journey's creation time come
            # from what the first attempt committed: rebuilding them from a fresh clock would make
            # the rebuilt request hash differently and turn a replay into a conflict.
            journey_id, created_at = self._replay_identity(scope, stored)
        try:
            return self._commit_and_read(
                scope,
                journey_id,
                _journey_change_set(
                    operation=CREATE_JOURNEY_OPERATION,
                    journey_id=journey_id,
                    created_at=created_at,
                    constraints=constraints,
                    form=form,
                    now=now,
                    new_run_id=self._new_run_id,
                ),
                {journey_id: None},
                idempotency_key,
            )
        except IdempotencyConflictFailure:
            # A concurrent create with this key and form committed between the receipt read above
            # and this commit, so the two requests differ only by the identifier each minted before
            # either wrote. Re-read the winner's receipt once, rebuild the request from the values
            # it committed and commit again: that commit replays the winner's receipt, and a form
            # that really is different rebuilds a different hash and keeps this conflict.
            winner = self._committer.stored_receipt(
                scope, CREATE_JOURNEY_OPERATION, idempotency_key
            )
            if winner is None:
                raise
            journey_id, created_at = self._replay_identity(scope, winner)
            return self._commit_and_read(
                scope,
                journey_id,
                _journey_change_set(
                    operation=CREATE_JOURNEY_OPERATION,
                    journey_id=journey_id,
                    created_at=created_at,
                    constraints=constraints,
                    form=form,
                    now=now,
                    new_run_id=self._new_run_id,
                ),
                {journey_id: None},
                idempotency_key,
            )

    def read(self, scope: Scope, journey_id: JourneyId) -> JourneyDetail:
        """Read one journey the caller's owner holds.

        Args:
            scope: Owner-scoped authorisation scope derived from the session.
            journey_id: Journey to read.

        Returns:
            The journey's constraints from the authoritative record and its status, title and
            version from the projection.

        Raises:
            NotFoundFailure: If the journey does not exist or belongs to another owner. The two
                cases raise the identical failure and are decided inside the statements.
            InvalidDocumentFailure: If the stored record no longer decodes as a journey.
        """
        projection = self._store.read_journey(scope, journey_id)
        # A newer commit may advance the projection while this immutable version is being read.
        record = self._store.read(scope, journey_id, version=projection.version)
        return _detail(
            record,
            title=projection.title,
            status=projection.status,
            updated_at=projection.updated_at,
        )

    def list(self, scope: Scope) -> tuple[JourneySummary, ...]:
        """List every journey the caller's owner holds, newest change first.

        Args:
            scope: Owner-scoped authorisation scope derived from the session.

        Returns:
            One summary per journey, ordered by `updated_at` descending with ties broken by
            `journey_id`, and an empty tuple for an account with no journey.

        Raises:
            InvalidDocumentFailure: If a stored projection row cannot be typed.
        """
        return tuple(_summary(record) for record in self._store.list_journeys(scope))

    def update(
        self,
        scope: Scope,
        journey_id: JourneyId,
        form: UpdateJourneyRequest,
        idempotency_key: str,
    ) -> JourneyDetail:
        """Replace one journey's title and constraints and return the new view.

        Args:
            scope: Owner-scoped authorisation scope derived from the session.
            journey_id: Journey to replace; the owner-scoped read below proves it is the caller's.
            form: Validated US-04 form and the version the client last read.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The journey at the version committed under this key. A replay writes nothing and
            sets `replayed`.

        Raises:
            NotFoundFailure: If the journey does not exist or belongs to another owner.
            ConflictFailure: `STALE_VERSION` if `expected_version` is not the stored version, with
                both versions in the details. Nothing is written.
            InvalidDocumentFailure: If the form's derived constraints are refused, or the stored
                record no longer decodes as a journey.
            IdempotencyConflictFailure: If the key already committed a different form.
        """
        current = _journey_of(self._store.read(scope, journey_id))
        stored = None
        if form.final_week_capacity_minutes is None and has_partial_final_week(
            form.starts_on, form.target_date
        ):
            stored = self._committer.stored_receipt(
                scope, UPDATE_JOURNEY_OPERATION, idempotency_key
            )
        constraints = _derive_constraints(form, stored)
        now = self._clock()
        return self._commit_and_read(
            scope,
            journey_id,
            _journey_change_set(
                operation=UPDATE_JOURNEY_OPERATION,
                journey_id=journey_id,
                created_at=current.created_at,
                constraints=constraints,
                form=form,
                now=now,
                new_run_id=self._new_run_id,
            ),
            {journey_id: form.expected_version},
            idempotency_key,
        )

    def _commit_and_read(
        self,
        scope: Scope,
        journey_id: JourneyId,
        change_set: ChangeSet,
        expected_versions: Mapping[JourneyId, int | None],
        idempotency_key: str,
    ) -> JourneyDetail:
        """Commit one journey change set and return the committed view with its replay flag.

        Args:
            scope: Owner-scoped authorisation scope derived from the session.
            journey_id: Journey the change set writes and the view is read for.
            change_set: Prepared change set; its run carries this attempt's identifier.
            expected_versions: Version this attempt read per record, `None` for a create.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The journey at the committed revision. `replayed` is true when the commit path
            returned an earlier attempt's receipt instead of writing: the receipt names the run
            that actually committed, so a receipt naming any other run is the replay the commit
            path reports when this key and request already committed.
        """
        projection = change_set.journey_projection
        if projection is None:
            raise ValueError("a journey write needs its projection metadata")
        receipt = self._committer.commit(scope, change_set, expected_versions, idempotency_key)
        # The hash verified by commit covers status and title. The immutable row supplies the
        # original constraints and timestamp even after a later write advances the projection.
        record = self._store.read(scope, journey_id, version=receipt.record_versions[journey_id])
        return _detail(
            record,
            title=projection.title,
            status=projection.status,
            updated_at=record.created_at,
            replayed=receipt.run_id != change_set.run.run_id,
        )

    def _replay_identity(self, scope: Scope, receipt: CommitReceipt) -> tuple[JourneyId, datetime]:
        """Return the identifier and creation instant a stored create receipt committed.

        Args:
            scope: Owner-scoped authorisation scope derived from the session.
            receipt: Stored receipt this owner's key already holds, from the pre-commit read or
                from the one re-read after a concurrent conflict.

        Returns:
            The identifier the first attempt minted and the creation instant its record carries.
            Rebuilding the request from these two values is what makes a retry hash exactly like
            the original request.

        Raises:
            RuntimeError: If the receipt does not name exactly one record.
            NotFoundFailure: If the record is no longer visible in this scope, which is the same
                failure any other owner-scoped journey read of it raises.
            InvalidDocumentFailure: If the stored record no longer decodes as a journey.
        """
        journey_id = _committed_journey_id(receipt)
        return journey_id, _recorded_creation_time(self._store.read(scope, journey_id))


def _detail(
    record: StoredRecord[StrictModel],
    *,
    title: str,
    status: str,
    updated_at: datetime,
    replayed: bool = False,
) -> JourneyDetail:
    """Build a detail response from one immutable revision and its display metadata.

    Args:
        record: Versioned record read in the authenticated owner's scope.
        title: Display title for that revision.
        status: Journey lifecycle status for that revision.
        updated_at: Time that revision committed.
        replayed: Whether an existing receipt supplied the revision.

    Returns:
        Journey detail with the declared full-week and explicit final-week budgets.
    """
    journey = _journey_of(record)
    declared = journey.declared_hours_per_week
    capacities = journey.constraints.week_capacity_minutes
    return JourneyDetail(
        journey_id=journey.id,
        title=title,
        status=status,
        constraints=journey.constraints,
        hours_per_week=capacities[0] // MINUTES_PER_HOUR if declared is None else declared,
        final_week_capacity_minutes=None if declared is None else capacities[-1],
        updated_at=updated_at,
        version=record.version,
        replayed=replayed,
    )


def _journey_change_set(
    *,
    operation: str,
    journey_id: JourneyId,
    created_at: datetime,
    constraints: JourneyConstraints,
    form: JourneyForm,
    now: datetime,
    new_run_id: Callable[[], RunId],
) -> ChangeSet:
    """Build the one change set a journey create or replace commits.

    Args:
        operation: `create_journey` or `update_journey`; part of the idempotency key's uniqueness.
        journey_id: Identifier the record version and the projection row both name.
        created_at: Creation instant the record carries. A create stamps the current instant; a
            replace keeps the instant version 1 recorded, because it stays in the payload the
            request hash covers.
        constraints: Validated constraints derived from the form.
        form: Submitted title and declared hours.
        now: Instant of this change, read before the commit opened; it becomes the projection's
            `updated_at` and the run's two timestamps.
        new_run_id: Source of the run identifier.

    Returns:
        A change set with one `Journey` record version, the `journeys` projection row written beside
        it and the operation run, and no journal event: journey create and replace are CRUD, not
        Engine Spec section 3.4 workflow steps.
    """
    return ChangeSet(
        run=_run(operation, now, new_run_id),
        records=(
            RecordChange(
                record_id=journey_id,
                payload=Journey(
                    id=journey_id,
                    constraints=constraints,
                    created_at=created_at,
                    declared_hours_per_week=(
                        form.hours_per_week
                        if form.final_week_capacity_minutes is not None
                        else None
                    ),
                ),
            ),
        ),
        journey_projection=JourneyProjectionWrite(
            status=ACTIVE_JOURNEY_STATUS, title=_title(form), updated_at=now
        ),
    )


def _derive_constraints(
    form: JourneyForm, prior_receipt: CommitReceipt | None
) -> JourneyConstraints:
    """Derive the journey contract from the form the learner submitted.

    Args:
        form: Validated US-04 form.
        prior_receipt: Existing receipt that can authorize reconstructing a legacy retry once
            the committer verifies the original request hash.

    Returns:
        The constraints every plan version of this journey will be validated against, with one
        capacity entry per study week and the form's hours converted to exact minutes.

    Raises:
        InvalidDocumentFailure: If the horizon or partial-week capacity is invalid. The failure
            names the field and never repeats the submitted value.

    Notes:
        The horizon rules live here rather than in a Pydantic model validator because a model-level
        rejection has no field to name, and the API contract says every rejection names one. The
        returned model is then validated by `JourneyConstraints` itself: derivation cannot make an
        unrepresentable horizon (rounding the day count up covers the partial final week by
        construction), so a raise out of this function after the checks would be a defect.
    """
    # Require a single ordered horizon before computing weeks, then bound the allocation.
    duration_weeks = form.duration_weeks
    target_date = form.target_date
    if int(duration_weeks is not None) + int(target_date is not None) != 1:
        raise InvalidDocumentFailure(
            "a journey needs exactly one horizon: duration_weeks or target_date (PRD US-04)",
            field="body.duration_weeks",
        )
    if target_date is not None and target_date <= form.starts_on:
        raise InvalidDocumentFailure(
            "a journey target_date must be later than starts_on; a deadline at or before the "
            "start leaves no study week to fill",
            field="body.target_date",
        )
    weeks = (
        duration_weeks
        if duration_weeks is not None
        else _weeks_until(form.starts_on, _required_date(target_date))
    )
    if weeks > MAX_DURATION_WEEKS:
        raise InvalidDocumentFailure(
            f"a journey may span at most {MAX_DURATION_WEEKS} study weeks",
            field="body.target_date",
        )
    # The final partial week has its own budget. Full weeks all use the declared weekly hours.
    weekly_minutes = form.hours_per_week * MINUTES_PER_HOUR
    final_minutes = _final_week_capacity(form, weekly_minutes, prior_receipt)
    capacities = (weekly_minutes,) * (weeks - 1) + (final_minutes,)
    return JourneyConstraints(
        mode=form.mode,
        starts_on=form.starts_on,
        duration_weeks=duration_weeks,
        target_date=target_date,
        week_capacity_minutes=capacities,
        total_cap_minutes=form.total_cap_minutes,
    )


def _final_week_capacity(
    form: JourneyForm, weekly_minutes: int, prior_receipt: CommitReceipt | None
) -> int:
    """Resolve the final allocation from the explicit study budget or a full week.

    Args:
        form: Submitted horizon and optional partial-week minutes.
        weekly_minutes: Declared minutes in a full week.
        prior_receipt: Existing receipt for a possible legacy replay.

    Returns:
        Exact capacity in the last study week.

    Raises:
        InvalidDocumentFailure: If the submitted partial-week budget is missing or inconsistent.
    """
    field = "body.final_week_capacity_minutes"
    final_minutes = form.final_week_capacity_minutes
    if not has_partial_final_week(form.starts_on, form.target_date):
        if final_minutes is not None:
            raise InvalidDocumentFailure("the journey has no partial final week", field=field)
        return weekly_minutes
    if final_minutes is None:
        # Older requests used the full-week allocation. An existing key can replay it only if
        # commit verifies that the resulting request matches the receipt.
        if prior_receipt is not None:
            return weekly_minutes
        raise InvalidDocumentFailure(
            "enter the study minutes for the partial final week", field=field
        )
    if final_minutes > weekly_minutes:
        raise InvalidDocumentFailure(
            "the final week exceeds the full-week study budget", field=field
        )
    return final_minutes


def _required_date(value: date | None) -> date:
    """Return a deadline the caller has already proved present.

    Args:
        value: The form's deadline, `None` only when a duration was supplied instead.

    Returns:
        The deadline.

    Raises:
        ValueError: If the value is `None`. Reaching this means `_derive_constraints` skipped its
            horizon check, which is a defect rather than a request outcome.
    """
    if value is None:
        raise ValueError("a deadline-bound journey needs a target_date")
    return value


def _weeks_until(starts_on: date, target_date: date) -> int:
    """Return how many study weeks a deadline spans, rounding a partial final week up.

    Args:
        starts_on: First day of the first study week.
        target_date: Deadline, already known to be after `starts_on`.

    Returns:
        The number of calendar weeks between the two dates. `W` weeks cover the elapsed days where
        `(W - 1) * 7 < days <= W * 7`, which is the interval `JourneyConstraints` requires one
        capacity entry per week of. Integer arithmetic is used so no float rounding can cross a week
        boundary.
    """
    days = (target_date - starts_on).days
    return -(-days // DAYS_PER_WEEK)


def _title(form: JourneyForm) -> str:
    """Return the title a journey is stored with.

    Args:
        form: Validated US-04 form, whose title is already trimmed or `None`.

    Returns:
        The supplied title, or the mode's default from `DEFAULT_TITLES`.
    """
    return form.title if form.title is not None else DEFAULT_TITLES[form.mode]


def _run(operation: str, now: datetime, new_run_id: Callable[[], RunId]) -> OperationRun:
    """Build the operation-run provenance one journey commit records.

    Args:
        operation: `create_journey` or `update_journey`.
        now: Instant read before the commit opened; used for both timestamps.
        new_run_id: Source of the run identifier.

    Returns:
        A run with no provider provenance, no reported usage and no measured duration: a
        transactional CRUD write has none of the three, and reporting zero would claim a
        measurement nobody took (T30's unknown-is-not-zero rule).
    """
    return OperationRun(run_id=new_run_id(), operation=operation, started_at=now, finished_at=now)


def _journey_of(record: StoredRecord[StrictModel]) -> Journey:
    """Require one stored record to be the authoritative journey its identifier names.

    Args:
        record: Record the owner-scoped store returned.

    Returns:
        The decoded `Journey` payload.

    Raises:
        InvalidDocumentFailure: If the record holds another contract, which would mean a journey
            identifier points at a document no journey read can explain.
    """
    payload = record.payload
    if not isinstance(payload, Journey):
        raise InvalidDocumentFailure(
            "the stored record for this journey identifier is not a journey",
            record_id=record.record_id,
            field="record_type",
        )
    return payload


def _committed_journey_id(receipt: CommitReceipt) -> JourneyId:
    """Return the identifier a stored create receipt committed.

    Args:
        receipt: Receipt the commit path rebuilt for the caller's key.

    Returns:
        The one journey identifier the receipt's committed versions name.

    Raises:
        RuntimeError: If the receipt does not name exactly one record. A create commits one record,
            so any other shape means the stored receipt was changed outside the commit path; a
            domain failure would misreport it as a request outcome.
    """
    record_versions = receipt.record_versions
    if len(record_versions) != 1:
        raise RuntimeError(RECEIPT_RECORD_MISMATCH_MESSAGE)
    return next(iter(record_versions))


def _recorded_creation_time(record: StoredRecord[StrictModel]) -> datetime:
    """Return the creation instant the journey record itself carries.

    Args:
        record: The current version of the journey the receipt named.

    Returns:
        The payload's `created_at`, which is the instant the first attempt recorded and therefore
        the value a rebuilt request must carry to hash identically.
    """
    return _journey_of(record).created_at


def _summary(record: JourneyRecord) -> JourneySummary:
    """Build one list entry from a typed projection row.

    Args:
        record: `JourneyRecord` the owner-scoped list returned.

    Returns:
        The summary the list response reports for the projection version read by that request.
    """
    return JourneySummary(
        journey_id=record.journey_id,
        title=record.title,
        status=record.status,
        mode=record.mode,
        target_date=record.target_date,
        hours_per_week=record.hours_per_week,
        capacity_minutes=record.capacity_minutes,
        updated_at=record.updated_at,
        version=record.version,
    )
