"""Allowlisted, local-only telemetry: one event per request and one per domain action.

H5 (backlog S1-05) adds the sink `docs/privacy/data-inventory.md` already described as missing, and
this module is the whole of it. Five rules define what a record may say, and they are enforced here
rather than trusted to the call sites that happen to be careful today.

* **A closed vocabulary.** `TelemetryEvent` is the complete set of events. There is no
  caller-supplied event name, no free-text field and no payload member: a record is a timestamp, a
  correlation identifier and the few typed facts its event is allowed to carry. `TelemetryRecord`
  refuses an unknown field and refuses mutation, and `ALLOWED_FIELDS` is the one per-event
  allowlist, so a field an event does not carry is refused at construction and a mistake is a
  failing test rather than a value in a file.
* **Server-chosen values only.** A route is the matched route template
  (`/api/v1/journeys/{journey_id}`) or the fixed `<unmatched>` string, never the requested path, a
  path parameter, the query string, a header, a cookie or a body. A domain event carries its event,
  time, request identifier, route template and response status: never an email, an owner or journey
  identifier, a title, a constraint, a session token or a CSRF value.
* **Local and opt-in.** `LocalJsonlSink` appends one canonical JSON object per line to
  `<storage_path>/telemetry/events-YYYY-MM-DD.jsonl`, the file named by the record's UTC day. It
  creates the directory on the first write and never at import, at application construction or at
  startup. `NullSink` is the `off` mode and is the default, so the default configuration has no
  sink, no file, no directory and no new log line.
* **A sink failure never fails a request.** `emit` is the one deliberate catch in this module: it
  logs a fixed warning naming only the event and never the path or the exception text. Telemetry is
  diagnostic state, and a full disk or a denied directory must not turn an answered request into a
  500.
* **No transport, no job, no table.** Nothing here opens a socket, starts a thread, schedules work
  or writes to the database. `purge_expired` implements D-09's 30-day telemetry value as a callable
  helper that takes its window from the caller's settings (B5.01 passes
  `ROLEWARD_RETENTION_TELEMETRY_DAYS`); nothing schedules it.

The typed error code is the only fact a failure record adds beyond the request event's own fields.
`record_error_code` stores it on the request state from `roleward.api.errors`, and
`recorded_error_code` reads it back in the middleware. The message, the traceback, the body and the
rejected values never reach a record; they belong to the failure envelope and the existing log.

Card X.05 extends the vocabulary to the I2–I4 domain actions without changing the rules above. Each
operation that commits something worth counting has one event, and the events carry only
server-chosen facts: the matched route template, the status the route answers with, the registered
operation name (a lowercase identifier from the closed catalogue) and — on the retrieval event — a
non-negative integer count. There is still no text field: no learner message, answer, query,
title, rationale, source excerpt, email, owner or journey identifier, and no provider or source
content. A budget refusal reuses the typed `error_code`, so X.11 can count refusals without
content. `get_next_action` and `get_readiness` are pure reads and write only their request event,
exactly as `/healthz` does.

Card X5.07 closes the vocabulary over the I5 domain actions — onboarding, skill profile, goal,
learning path and path change — and each of those nine events is a two-field domain event: the
matched route template and the status the route answers with. No I5 event may carry a skill
identifier, a goal title, note text or a profile level, because `ALLOWED_FIELDS` lists no such key
for any of them; learner content is refused at construction rather than by a call site's care. The
inventory above is therefore still exact: a record is a timestamp, a correlation identifier and the
few typed facts its event's row allows.
"""

from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Final, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.types import Scope

from roleward.api.settings import TelemetryMode
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.runtime.operation_registry import OPERATION_NAME_RULE

#: Logger carrying the one warning a failed sink write produces.
TELEMETRY_LOGGER_NAME: Final[str] = "roleward.api.telemetry"

#: Fixed warning text of a sink failure. It names the event in `extra` and nothing else: neither the
#: exception text nor a path may leave the process through a log line.
TELEMETRY_WRITE_FAILED_MESSAGE: Final[str] = "telemetry_write_failed"

#: Application state attribute `create_app` stores the sink on.
SINK_STATE_ATTRIBUTE: Final[str] = "telemetry_sink"

#: Request state attribute the error handlers record the typed failure code on.
ERROR_CODE_STATE_KEY: Final[str] = "error_code"

#: Directory, relative to `ROLEWARD_STORAGE_PATH`, holding the event files.
TELEMETRY_DIRECTORY_NAME: Final[str] = "telemetry"

#: Prefix and suffix of one event file; the UTC day sits between them.
EVENT_FILE_PREFIX: Final[str] = "events-"
EVENT_FILE_SUFFIX: Final[str] = ".jsonl"

#: One event file's name: `events-YYYY-MM-DD.jsonl`.
EVENT_FILE_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^{EVENT_FILE_PREFIX}(\d{{4}}-\d{{2}}-\d{{2}}){re.escape(EVENT_FILE_SUFFIX)}$"
)

#: D-09's telemetry retention value, in days. It is provisional pending legal review (ADR-007) and
#: is the default window `purge_expired` applies when its caller names none.
TELEMETRY_RETENTION_DAYS: Final[int] = 30

#: Fixed route value for a request no route matched. A raw path never reaches a record.
UNMATCHED_ROUTE: Final[str] = "<unmatched>"

#: First status code that makes a request event `request_failed` rather than `request_completed`.
FAILED_STATUS_FLOOR: Final[int] = 400

#: Longest route template and method a record accepts. Both are bounded so one crafted request
#: cannot grow a line, and the method bound matches the access log's own limit.
ROUTE_MAX_LENGTH: Final[int] = 200
METHOD_MAX_LENGTH: Final[int] = 16

#: Shape a correlation identifier has before it may be written. It is the same shape
#: `roleward.api.middleware` accepts in the inbound header, restated here because the middleware
#: imports this module and importing it back would be a cycle.
REQUEST_ID_PATTERN: Final[str] = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"

#: Field names a record may carry besides its three required ones. `ALLOWED_FIELDS` says which of
#: them each event may actually carry. `operation` is a registered name from the closed catalogue,
#: never caller text, and `count` is a bounded whole number whose meaning the event's row documents.
OPTIONAL_FIELD_NAMES: Final[tuple[str, ...]] = (
    "method",
    "route",
    "status_code",
    "duration_ms",
    "error_code",
    "operation",
    "count",
)

#: Largest integer a `count` field may carry. It is a server-chosen fact, not caller input, but the
#: bound keeps one crafted value from growing a line and makes the field's type unambiguous.
MAX_EVENT_COUNT: Final[int] = 1_000_000
_TELEMETRY_LOGGER: Final[logging.Logger] = logging.getLogger(TELEMETRY_LOGGER_NAME)


class TelemetryEvent(StrEnum):
    """Closed set of events this build writes (backlog S1-05; card X.05).

    `request_completed` and `request_failed` describe one finished HTTP request; the other events
    are the fixed domain actions an account, a journey or a study loop can perform. Adding a member
    is an inventory change: the data inventory, the allowlist below and the sign-off review move
    with it.
    """

    REQUEST_COMPLETED = "request_completed"  # A request answered with a status below 400.
    REQUEST_FAILED = "request_failed"  # A request answered with a 4xx or 5xx status.
    ACCOUNT_REGISTERED = "account_registered"  # A registration committed.
    SESSION_STARTED = "session_started"  # A sign-in minted a session.
    SESSION_ENDED = "session_ended"  # A sign-out deleted its session.
    JOURNEY_CREATED = "journey_created"  # A journey create committed.
    JOURNEY_UPDATED = "journey_updated"  # A journey replace committed.
    # I2–I4 domain actions (plan §7.3). Each is emitted after its operation committed; a read that
    # changes nothing emits no domain event.
    PLAN_GENERATED = "plan_generated"  # A plan draft and its document were committed.
    PLAN_APPROVED = "plan_approved"  # A plan version became the active one.
    SOURCE_PACK_PREPARED = "source_pack_prepared"  # A source pack version was committed.
    NOTEBOOK_SOURCES_SELECTED = "notebook_sources_selected"  # A notebook revision committed.
    RETRIEVAL_COMPLETED = "retrieval_completed"  # A retrieval manifest was built; counts passages.
    LESSON_MATERIALISED = "lesson_materialised"  # A lesson version was frozen.
    STUDY_SESSION_STARTED = "study_session_started"  # A study session was opened or resumed.
    TUTOR_TURN_COMMITTED = "tutor_turn_committed"  # A validated tutor turn was committed.
    ATTEMPT_SUBMITTED = "attempt_submitted"  # An immutable attempt was saved.
    ATTEMPT_ASSESSED = "attempt_assessed"  # An evaluation of one attempt was committed.
    EVALUATION_REVIEWED = "evaluation_reviewed"  # A dispute or correction was recorded.
    EXPOSURE_RECORDED = "exposure_recorded"  # Reading-only exposure evidence was committed.
    JOURNEY_EXPORTED = "journey_exported"  # A journey export was committed.
    JOURNEY_DELETED = "journey_deleted"  # A journey deletion committed.
    BUDGET_REFUSED = "budget_refused"  # A per-owner or live budget stopped an operation.
    # I5 domain actions (plan §7.4). Each is emitted after its operation committed; a read that
    # changes nothing emits no domain event.
    ONBOARDING_STEP_REACHED = "onboarding_step_reached"  # An onboarding step was entered.
    ONBOARDING_STEP_COMPLETED = "onboarding_step_completed"  # An onboarding answer committed.
    SKILL_PROFILE_SAVED = "skill_profile_saved"  # A skill profile version committed.
    GOAL_SAVED = "goal_saved"  # A goal create or replace committed.
    GOAL_TARGETS_REVISED = "goal_targets_revised"  # A goal's targets were revised.
    LEARNING_PATH_DERIVED = "learning_path_derived"  # A path version was derived.
    PATH_CHANGE_PREVIEWED = "path_change_previewed"  # A path change preview was stored.
    PATH_CHANGE_APPLIED = "path_change_applied"  # A previewed path change was applied.
    PATH_STEP_SKIPPED = "path_step_skipped"  # A path step was skipped and recorded.


#: Events a route or operation emits once its authoritative action succeeded. A request event is
#: never emitted from a route: only the middleware knows the final status of the response.
DOMAIN_EVENTS: Final[frozenset[TelemetryEvent]] = frozenset(
    {
        TelemetryEvent.ACCOUNT_REGISTERED,
        TelemetryEvent.SESSION_STARTED,
        TelemetryEvent.SESSION_ENDED,
        TelemetryEvent.JOURNEY_CREATED,
        TelemetryEvent.JOURNEY_UPDATED,
        TelemetryEvent.PLAN_GENERATED,
        TelemetryEvent.PLAN_APPROVED,
        TelemetryEvent.SOURCE_PACK_PREPARED,
        TelemetryEvent.NOTEBOOK_SOURCES_SELECTED,
        TelemetryEvent.RETRIEVAL_COMPLETED,
        TelemetryEvent.LESSON_MATERIALISED,
        TelemetryEvent.STUDY_SESSION_STARTED,
        TelemetryEvent.TUTOR_TURN_COMMITTED,
        TelemetryEvent.ATTEMPT_SUBMITTED,
        TelemetryEvent.ATTEMPT_ASSESSED,
        TelemetryEvent.EVALUATION_REVIEWED,
        TelemetryEvent.EXPOSURE_RECORDED,
        TelemetryEvent.JOURNEY_EXPORTED,
        TelemetryEvent.JOURNEY_DELETED,
        TelemetryEvent.BUDGET_REFUSED,
        TelemetryEvent.ONBOARDING_STEP_REACHED,
        TelemetryEvent.ONBOARDING_STEP_COMPLETED,
        TelemetryEvent.SKILL_PROFILE_SAVED,
        TelemetryEvent.GOAL_SAVED,
        TelemetryEvent.GOAL_TARGETS_REVISED,
        TelemetryEvent.LEARNING_PATH_DERIVED,
        TelemetryEvent.PATH_CHANGE_PREVIEWED,
        TelemetryEvent.PATH_CHANGE_APPLIED,
        TelemetryEvent.PATH_STEP_SKIPPED,
    }
)

#: Fields one request event carries: the request's method, matched template, status and duration.
_REQUEST_EVENT_FIELDS: Final[frozenset[str]] = frozenset(
    {"method", "route", "status_code", "duration_ms"}
)

#: Fields an account or journey domain event carries: only its route template and the status.
_DOMAIN_EVENT_FIELDS: Final[frozenset[str]] = frozenset({"route", "status_code"})

#: Fields an operation domain event carries: the route template, the status and the registered
#: operation name, so a count can be attributed without a request path or any content.
_OPERATION_EVENT_FIELDS: Final[frozenset[str]] = _DOMAIN_EVENT_FIELDS | {"operation"}

#: The one per-event allowlist: exactly one row per `TelemetryEvent`. A record carrying a field
#: outside its row is refused at construction, and `tests/security/test_telemetry.py` fails if a new
#: event is added without a row here.
ALLOWED_FIELDS: Final[Mapping[TelemetryEvent, frozenset[str]]] = MappingProxyType(
    {
        TelemetryEvent.REQUEST_COMPLETED: _REQUEST_EVENT_FIELDS,
        # The typed code is the only failure-only field; it is absent when the failure path has no
        # D-06 code (a framework status such as 405).
        TelemetryEvent.REQUEST_FAILED: _REQUEST_EVENT_FIELDS | {"error_code"},
        TelemetryEvent.ACCOUNT_REGISTERED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.SESSION_STARTED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.SESSION_ENDED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.JOURNEY_CREATED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.JOURNEY_UPDATED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.PLAN_GENERATED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.PLAN_APPROVED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.SOURCE_PACK_PREPARED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.NOTEBOOK_SOURCES_SELECTED: _OPERATION_EVENT_FIELDS,
        # A retrieval is the one read whose size is worth counting: the count is the passages kept.
        TelemetryEvent.RETRIEVAL_COMPLETED: _OPERATION_EVENT_FIELDS | {"count"},
        TelemetryEvent.LESSON_MATERIALISED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.STUDY_SESSION_STARTED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.TUTOR_TURN_COMMITTED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.ATTEMPT_SUBMITTED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.ATTEMPT_ASSESSED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.EVALUATION_REVIEWED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.EXPOSURE_RECORDED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.JOURNEY_EXPORTED: _OPERATION_EVENT_FIELDS,
        TelemetryEvent.JOURNEY_DELETED: _OPERATION_EVENT_FIELDS,
        # A refusal is the one operation event that records why, so X.11 can count refusals by
        # event without storing a request path, a ceiling or any content.
        TelemetryEvent.BUDGET_REFUSED: _OPERATION_EVENT_FIELDS | {"error_code"},
        # The I5 actions count a commit and carry nothing about the learner: no skill identifier,
        # goal title, note text or profile level is allowed by these rows, so the allowlist is what
        # refuses learner content rather than each call site's own care.
        TelemetryEvent.ONBOARDING_STEP_REACHED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.ONBOARDING_STEP_COMPLETED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.SKILL_PROFILE_SAVED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.GOAL_SAVED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.GOAL_TARGETS_REVISED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.LEARNING_PATH_DERIVED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.PATH_CHANGE_PREVIEWED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.PATH_CHANGE_APPLIED: _DOMAIN_EVENT_FIELDS,
        TelemetryEvent.PATH_STEP_SKIPPED: _DOMAIN_EVENT_FIELDS,
    }
)


class TelemetryRecord(BaseModel):
    """One allowlisted telemetry event, frozen, closed and carrying no contract version.

    Every member is either a server-chosen identifier, a closed enum value or a number. There is
    deliberately no message, payload, detail, label, actor or free-text member: a value this model
    cannot express is a value no sink can receive.

    It does not derive from `roleward.engine.contracts.base.StrictModel`: a telemetry line is not a
    versioned wire contract and a `schema_version` member would be a key outside the allowlist. The
    two rules that matter are kept — an unknown field is refused (`extra="forbid"`) and an instance
    cannot be mutated (`frozen=True`) — so the closed vocabulary is enforced exactly once, here.

    Attributes:
        event: Which event this record reports; selects the rest of the allowlist.
        occurred_at: Timezone-aware instant of the event, normalised to UTC. It also names the file
            the local sink appends to.
        request_id: Correlation identifier `RequestIdMiddleware` assigned, never a D-04 record
            identifier and never persisted anywhere else.
        method: Sanitised, bounded HTTP method of a request event.
        route: Matched route template, or `<unmatched>`. Never a requested path.
        status_code: Final HTTP status the client received.
        duration_ms: Whole milliseconds the request took.
        error_code: Typed D-06 code of a failure the error handlers mapped.
        operation: Registered operation name an operation-level event belongs to, from the closed
            catalogue. It is server vocabulary, never caller text.
        count: Non-negative whole number whose meaning the event's allowlist row states; the
            retrieval event uses it for the passages one manifest kept.

    Raises:
        pydantic.ValidationError: If an event outside the enum, a field name the model does not
            define, or a field the event's allowlist excludes is supplied.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, validate_assignment=False)

    event: TelemetryEvent
    occurred_at: datetime
    request_id: Annotated[str, StringConstraints(min_length=1, pattern=REQUEST_ID_PATTERN)]
    method: Annotated[str, StringConstraints(max_length=METHOD_MAX_LENGTH)] | None = None
    route: Annotated[str, StringConstraints(min_length=1, max_length=ROUTE_MAX_LENGTH)] | None = (
        None
    )
    status_code: Annotated[int, Field(ge=100, le=599, strict=True)] | None = None
    duration_ms: Annotated[int, Field(ge=0, strict=True)] | None = None
    error_code: ErrorCode | None = None
    operation: (
        Annotated[
            str,
            StringConstraints(min_length=1, max_length=64, pattern=OPERATION_NAME_RULE),
        ]
        | None
    ) = None
    count: Annotated[int, Field(ge=0, le=MAX_EVENT_COUNT, strict=True)] | None = None

    @field_validator("occurred_at")
    @classmethod
    def _aware_utc(cls, value: datetime) -> datetime:
        """Normalise the instant to UTC and refuse a naive one.

        Args:
            value: Submitted instant.

        Returns:
            The same instant with a UTC `tzinfo`.

        Raises:
            ValueError: If the value carries no timezone. A naive instant cannot be placed on the
                UTC day boundary that names the sink file, so it is refused rather than guessed.
        """
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _refuse_fields_the_event_does_not_carry(self) -> Self:
        """Refuse a populated field outside this event's allowlist.

        Returns:
            This validated record.

        Raises:
            ValueError: If a field the model defines holds a value the event's row in
                `ALLOWED_FIELDS` does not list. Pydantic reports it as a `ValidationError`, which is
                what keeps a wrongly-populated event from ever reaching a sink.
        """
        allowed = ALLOWED_FIELDS[self.event]
        carried = {name for name in OPTIONAL_FIELD_NAMES if getattr(self, name) is not None}
        refused = sorted(carried - allowed)
        if refused:
            raise ValueError(f"{self.event.value} does not carry {', '.join(refused)}")
        return self


def canonical_json(record: TelemetryRecord) -> str:
    """Render one record as the canonical single-line JSON a sink stores.

    Args:
        record: Validated record to render.

    Returns:
        The record as UTF-8 JSON with sorted keys, compact separators and only the fields it
        actually carries. Two runs over the same record produce the same bytes, which is what makes
        a diff, a scan and a rotation check meaningful.
    """
    payload = record.model_dump(mode="json", exclude_none=True)
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def event_file_name(occurred_at: datetime) -> str:
    """Return the file one event belongs in, named by its UTC day.

    Args:
        occurred_at: Timezone-aware instant of the event.

    Returns:
        A file name in the form `events-YYYY-MM-DD.jsonl`.
    """
    return f"{EVENT_FILE_PREFIX}{occurred_at.astimezone(UTC).date().isoformat()}{EVENT_FILE_SUFFIX}"


class TelemetrySink(ABC):
    """Destination of validated records: the only boundary telemetry is written through."""

    @abstractmethod
    def write(self, record: TelemetryRecord) -> None:
        """Store one record.

        Args:
            record: Validated record whose fields are already allowlisted for its event.

        Raises:
            OSError: When the destination cannot be written. `emit` catches it, because a
                diagnostic write must never fail the request that produced the event.
        """


class NullSink(TelemetrySink):
    """The `off` mode: accept every record and write nothing, creating no file and no directory."""

    def write(self, record: TelemetryRecord) -> None:
        """Discard one record.

        Args:
            record: Record that would have been written; unused, and never inspected.
        """
        del record


@dataclass(frozen=True, slots=True)
class LocalJsonlSink(TelemetrySink):
    """Append one canonical JSON object per line to a UTC-dated file inside `directory`.

    Attributes:
        directory: Directory holding the event files. It is created on the first write rather than
            when the sink is built, so a configuration that never emits an event creates nothing.
    """

    directory: Path

    def write(self, record: TelemetryRecord) -> None:
        """Append one record as a single canonical JSON line.

        Args:
            record: Validated record; its UTC day selects the file it is appended to.

        Raises:
            OSError: When the directory or the file cannot be written. `emit` reports it once with
                fixed text and the request keeps its own outcome.
        """
        self.directory.mkdir(parents=True, exist_ok=True)
        # `newline="\n"` keeps the record separator a single LF on every platform: a translated
        # CRLF would make the same event two different byte sequences per operating system.
        with (self.directory / event_file_name(record.occurred_at)).open(
            "a", encoding="utf-8", newline="\n"
        ) as handle:
            handle.write(f"{canonical_json(record)}\n")

    def purge_expired(
        self, now: datetime, retention_days: int = TELEMETRY_RETENTION_DAYS
    ) -> tuple[Path, ...]:
        """Delete the event files whose UTC day is older than the retention window.

        Args:
            now: Current timezone-aware instant. The retention window is measured against its UTC
                date.
            retention_days: Window in whole days, defaulting to this module's reviewed
                `TELEMETRY_RETENTION_DAYS`. B5.01's purge passes the configured
                `ROLEWARD_RETENTION_TELEMETRY_DAYS`, so the one module that knows the event-file
                convention stays the one module that deletes a file; a second implementation in
                `roleward.dev.retention` would be the same pattern written twice. The default keeps
                every existing caller's behaviour byte-identical.

        Returns:
            The deleted files, in name order, so an operator command can report what it removed. A
            file dated exactly `retention_days` days ago is inside the window and stays.

        Raises:
            ValueError: If `now` carries no timezone.

        Notes:
            This is a callable helper and nothing schedules it: D-09 leaves the purge unscheduled
            and ADR-007 records that no purge job exists, so only B5.01's explicit command reaches
            it. A name this module did not write is left alone rather than guessed at or deleted.
        """
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("purge_expired needs a timezone-aware instant")
        cutoff = now.astimezone(UTC).date() - timedelta(days=retention_days)
        removed: list[Path] = []
        for path in sorted(self.directory.glob(f"{EVENT_FILE_PREFIX}*{EVENT_FILE_SUFFIX}")):
            day = _event_file_day(path.name)
            if day is None or day >= cutoff:
                continue
            path.unlink(missing_ok=True)
            removed.append(path)
        return tuple(removed)


def _event_file_day(name: str) -> date | None:
    """Read the UTC day out of one event file's name.

    Args:
        name: File name to interpret.

    Returns:
        The day the name records, or `None` when the name is not one this module writes.
    """
    match = EVENT_FILE_PATTERN.fullmatch(name)
    if match is None:
        return None
    try:
        return date.fromisoformat(match.group(1))
    except ValueError:
        return None


def build_sink(mode: TelemetryMode, storage_path: Path) -> TelemetrySink:
    """Select the sink one configuration asks for, touching no filesystem.

    Args:
        mode: Closed telemetry mode from `Settings`.
        storage_path: Directory private artefacts live under; the sink writes its files in a
            `telemetry` directory inside it.

    Returns:
        A `LocalJsonlSink` for `local`, and `NullSink` for `off`. Building either opens no file,
        creates no directory and opens no connection; the directory appears with the first record.
    """
    if mode is TelemetryMode.LOCAL:
        return LocalJsonlSink(storage_path / TELEMETRY_DIRECTORY_NAME)
    return NullSink()


def emit(record: TelemetryRecord, *, app: Starlette) -> None:
    """Write one record to the application's sink, keeping the request working when that fails.

    Args:
        record: Validated record to write.
        app: Application whose `telemetry_sink` state `create_app` configured.

    Notes:
        This is the module's one deliberate catch, and it is here because a sink failure is an
        environment problem — a full disk, a read-only directory, a permission revoked at runtime —
        while the request that triggered it has already been answered correctly. Letting the
        failure escape would turn a diagnostic write into a 500 the caller can neither cause nor
        fix. The warning names the event and nothing else: a path and an exception message are
        exactly the values this module promises not to keep.
    """
    try:
        _sink_of(app).write(record)
    except OSError:
        _TELEMETRY_LOGGER.warning(
            TELEMETRY_WRITE_FAILED_MESSAGE, extra={"event": record.event.value}
        )


def _sink_of(app: Starlette) -> TelemetrySink:
    """Return the sink an application holds, or the off sink when it holds none.

    Args:
        app: Application the request belongs to.

    Returns:
        The configured sink.

    Notes:
        An application built without `create_app` holds no sink. Writing nothing is the correct
        degradation: telemetry never fails a request, and `off` is the same behaviour.
    """
    candidate: object = getattr(app.state, SINK_STATE_ATTRIBUTE, None)
    return candidate if isinstance(candidate, TelemetrySink) else NullSink()


def route_template(scope: Scope) -> str:
    """Return the route template matched for a request, or `UNMATCHED_ROUTE`.

    Args:
        scope: ASGI scope of the request. Starlette stores the matched route under `scope["route"]`
            before it calls the handler, so the middleware reads the template the router itself
            matched rather than anything the caller wrote.

    Returns:
        The route's path template, for example `/api/v1/journeys/{journey_id}`, or the fixed
        `<unmatched>` string when no route matched. The requested path, its parameters and its query
        string are never returned.
    """
    candidate: object = scope.get("route")
    path: object = getattr(candidate, "path", None)
    if isinstance(path, str) and path:
        return path
    return UNMATCHED_ROUTE


def record_error_code(request: Request, code: ErrorCode) -> None:
    """Record the typed code of a failure the error handlers are about to render.

    Args:
        request: Request being answered.
        code: Code the failure envelope carries for this request.

    Notes:
        Only the closed code travels. The message, the allowlisted details, the rejected body and a
        traceback stay in the response and the existing logs; none of them is telemetry.
    """
    setattr(request.state, ERROR_CODE_STATE_KEY, code)


def recorded_error_code(request: Request) -> ErrorCode | None:
    """Return the typed error code recorded for a request, when the handlers mapped one.

    Args:
        request: Request whose response is already known.

    Returns:
        The recorded `ErrorCode`, or `None` for a request that succeeded or failed through a path no
        D-06 code describes, such as the framework's 405.
    """
    candidate: object = getattr(request.state, ERROR_CODE_STATE_KEY, None)
    return candidate if isinstance(candidate, ErrorCode) else None


def request_event(
    *,
    request_id: str,
    method: str,
    route: str,
    status_code: int,
    duration_ms: float,
    error_code: ErrorCode | None = None,
    occurred_at: datetime | None = None,
) -> TelemetryRecord:
    """Build the one request event of a finished request.

    Args:
        request_id: Correlation identifier the request middleware assigned.
        method: Sanitised, bounded request method; the access log already limits it.
        route: Matched route template, or `UNMATCHED_ROUTE`.
        status_code: Final HTTP status the client received.
        duration_ms: Wall time of the request in milliseconds; rounded to a whole millisecond.
        error_code: Typed code a failure handler recorded, when one did.
        occurred_at: Instant to record; defaults to now.

    Returns:
        `request_failed` above the failure floor and `request_completed` below it, carrying exactly
        the fields that event allows.
    """
    failed = status_code >= FAILED_STATUS_FLOOR
    return TelemetryRecord(
        event=TelemetryEvent.REQUEST_FAILED if failed else TelemetryEvent.REQUEST_COMPLETED,
        occurred_at=occurred_at if occurred_at is not None else datetime.now(UTC),
        request_id=request_id,
        method=method,
        route=route,
        status_code=status_code,
        duration_ms=round(duration_ms),
        # A success never carries a code, and a failure path without one records none rather than
        # inventing a value.
        error_code=error_code if failed else None,
    )


def emit_domain_event(
    request: Request,
    event: TelemetryEvent,
    *,
    status_code: int,
    replayed: bool = False,
    operation: str | None = None,
    count: int | None = None,
) -> None:
    """Emit one fixed domain event after its authoritative action succeeded.

    Args:
        request: Request that performed the action. Its correlation identifier and matched route
            template are recorded, and the application it belongs to supplies the sink.
        event: One of `DOMAIN_EVENTS`; a request event is never emitted from a route.
        status_code: Status the route answers with after the commit.
        replayed: True when the service answered from a receipt that already committed this
            request instead of performing a new action. A replay writes no record and is not an
            error: the caller received the same answer the first attempt produced.
        operation: Registered operation name the event belongs to, or `None` for an account or
            journey route event, whose row allows only the route and the status.
        count: Non-negative whole number the event's row derives, for example the passages a
            retrieval kept. `None` when the row allows no count.

    Raises:
        ValueError: If `event` is not a domain event. Raising is deliberate: only the middleware
            knows a request's final status, so a route asking for a request event is a defect that
            must fail loudly rather than write a record that guesses.
        pydantic.ValidationError: If a fact is supplied that the event's allowlist row excludes. A
            mistake is a failing test rather than a value in a file; every caller passes facts its
            own event's row states.

    Notes:
        Nothing that identifies the actor or the record travels: no email, owner or journey
        identifier, title, constraint, session token or CSRF value. The event is emitted after the
        commit, so a refused request produces only its request event.

        `replayed` suppresses the record rather than adding a field to it: a domain event counts an
        action, and a retried create or replace performed none. The request event the middleware
        writes still reports the retry, so the retry remains visible without inflating the action
        count. The default exists because only the two journey routes can replay; the three
        authentication routes report an action on every call, since none of them can answer from a
        stored receipt: a repeated registration is a `POLICY_REJECTED` failure, a sign-in mints a
        fresh session and a sign-out needs the session it deletes.
    """
    if event not in DOMAIN_EVENTS:
        raise ValueError(f"{event.value} is not a domain event")
    if replayed:
        return
    request_id: object = getattr(request.state, "request_id", None)
    # `RequestIdMiddleware` always sets this before a handler runs. Abandoning the event rather than
    # raising keeps a completed action from turning into a 500 over a correlation identifier.
    if not isinstance(request_id, str) or not request_id:
        return
    emit(
        TelemetryRecord(
            event=event,
            occurred_at=datetime.now(UTC),
            request_id=request_id,
            route=route_template(request.scope),
            status_code=status_code,
            operation=operation,
            count=count,
        ),
        app=request.app,
    )
