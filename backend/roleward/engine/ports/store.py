"""The scope-aware record store port and Roleward's single canonical payload encoding.

`RecordStore` is what the engine's commit path and the application shell depend on: versioned
records read and listed inside an authorisation scope, written with an optimistic version check, and
the typed `journeys` read model the shell needs before a plan exists. The adapter that implements it
lives in `roleward.adapters.persistence.sqlite.store`. Nothing here imports a driver, a web
framework or an adapter, so the engine can be exercised against a fake and B5's boundary test stays
true.

Scope and the no-existence-oracle rule
--------------------------------------
Scope is applied inside every statement, never after a fetch. A read filters `owner_id` and, when
`Scope.journey_id` is set, `journey_id`; a list does the same. A record that belongs to another
owner and a record that does not exist therefore raise the *same* `NotFoundFailure`, which takes no
arguments: it cannot carry an identifier or any other detail that would tell the two cases apart
(D-06/T22, plan section 6.6). `Scope` comes from the authenticated invocation and never from a
payload, and no contract model in this package has an owner or journey field.

Transaction boundary
--------------------
Writes are optimistic. `put` compares the caller's expected version, inserts the new row and then
points the previous row's `superseded_by` at the new version, all inside one transaction. The
boundary belongs to the adapter, not to this port:
`roleward.adapters.persistence.sqlite.store.write_transaction` is the only place in the codebase
that opens `BEGIN IMMEDIATE`, and no model, search or HTTP call may run inside it. A caller prepares
the contract payload, the timestamp and the expected version first; `put` receives only
already-validated models. Read-only work uses an ordinary deferred transaction and never commits.

Canonical payload encoding
--------------------------
`canonical_json_bytes` is the repository's one canonical JSON encoder: UTF-8, object keys sorted by
Unicode code point, `","`/`":"` separators with no insignificant whitespace, `ensure_ascii=False`,
and only JSON primitives, arrays and objects. Floating-point values are refused rather than
serialised, so no spelling of `1.0`, `-0.0`, NaN or an overflowing exponent can differ between
platforms; every stored amount in these contracts is an integer (minutes, counts, versions).

`payload_content_hash` is lowercase hexadecimal SHA-256 over exactly those bytes. It is computed
from the payload *value*, never from a driver's serialisation, so SQLAlchemy's key order and spacing
cannot change it and two processes agree on the same record. C4 reuses these two helpers for its
request hash instead of defining a second canonical encoder; the algorithm and encoding are stated
here once, and this module is the place to change them.

Errors
------
B5 adds `roleward.engine.runtime.errors` as the canonical home of the D-06 exception families. Until
it lands, this module carries the three failures the store itself needs — `NotFoundFailure`,
`ConflictFailure` for `STALE_VERSION` and `InvalidDocumentFailure` for `INVALID_DOCUMENT` — so an
adapter can raise a typed, transport-free failure today (the same precedent B4 set with
`ModelGatewayError`). The names are permanent: callers import them from here, and B5 replaces these
classes with imports from `errors.py` and re-exports the same names from this module. Each failure
carries a closed `ErrorCode`, a safe message, details restricted to the D-06 allowlist and an
explicit `retryable` flag; there is deliberately no shared base class and no HTTP mapping.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Protocol, cast

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import Evidence
from roleward.engine.contracts.ids import JourneyId, PersistedId
from roleward.engine.contracts.journey import Journey, JourneyMode
from roleward.engine.contracts.planning import Activity, LearningObjective, PlanVersion
from roleward.engine.contracts.profile import CandidateProfileVersion, Experience
from roleward.engine.contracts.requirements import GapRecord, Requirement
from roleward.engine.contracts.scope import OwnerId, Scope

#: Safe text every not-found failure carries. It names no identifier and no record type, so a
#: record outside the caller's scope and a record that does not exist are indistinguishable (D-06).
NOT_FOUND_MESSAGE: Final[str] = "The requested record is not available."

#: Safe text every stale-version failure carries; the versions themselves travel in `details`.
STALE_VERSION_MESSAGE: Final[str] = (
    "The record changed since it was read; reload the current version and retry."
)

#: Detail keys a store failure may carry: the D-06 allowlist narrowed to what the store can state.
#:
#: `field` names a column, `record_id` names a record the caller can already see, and the two
#: version keys are integers. Payload text, prompts, source excerpts and another actor's identifiers
#: are never allowed here, so adding a key means proving its value cannot carry any of them.
STORE_ERROR_DETAIL_KEYS: Final[frozenset[str]] = frozenset(
    {"field", "record_id", "expected_version", "actual_version"}
)

#: Hash algorithm for `content_hash`, stated once so C4's request hash reuses it rather than
#: choosing a second one (ADR-002, plan section 6.4).
HASH_ALGORITHM: Final[str] = "sha256"

#: Encoding of the canonical JSON bytes the hash covers.
CANONICAL_JSON_ENCODING: Final[str] = "utf-8"

#: Separator pair of the canonical JSON text: no whitespace between items or around a colon.
CANONICAL_JSON_SEPARATORS: Final[tuple[str, str]] = (",", ":")


class NotFoundFailure(Exception):
    """The record is unavailable in the caller's scope, or does not exist at all.

    Attributes:
        code: Always `NOT_FOUND`; a foreign record and a missing record share it (D-06).
        message: The fixed safe sentence in `NOT_FOUND_MESSAGE`.
        details: Always empty. A detail here would be the existence oracle this class exists to
            prevent, which is also why the constructor accepts no arguments.
        retryable: Always False; retrying the same unscoped lookup cannot succeed.
    """

    code: ErrorCode
    message: str
    details: Mapping[str, str | int]
    retryable: bool

    def __init__(self) -> None:
        """Build the one not-found failure a scope-filtered lookup can raise."""
        super().__init__(NOT_FOUND_MESSAGE)
        self.code = ErrorCode.NOT_FOUND
        self.message = NOT_FOUND_MESSAGE
        # An empty mapping proxy: the failure is identical whichever record was asked for.
        self.details = MappingProxyType({})
        self.retryable = False


class ConflictFailure(Exception):
    """A write expected a version the stored record does not have; nothing was written.

    The caller's expected version, the version actually stored and the create case (expected `0`,
    meaning "the caller believed no version existed") are integers on the D-06 allowlist. No payload
    text travels here.

    Attributes:
        code: Always `STALE_VERSION`.
        message: The fixed safe sentence in `STALE_VERSION_MESSAGE`.
        details: `expected_version` and `actual_version`, both non-negative integers.
        retryable: Always True: a caller that reloads the current version may retry the write.
    """

    code: ErrorCode
    message: str
    details: Mapping[str, str | int]
    retryable: bool

    def __init__(self, *, expected_version: int, actual_version: int) -> None:
        """Build a stale-version failure from the two versions that disagreed.

        Args:
            expected_version: Version the caller asserted, or `0` when it asserted no version
                existed yet.
            actual_version: Version stored when the check ran, or `0` when no version exists.

        Raises:
            ValueError: If either version is negative, which no record version can be.
        """
        super().__init__(STALE_VERSION_MESSAGE)
        self.code = ErrorCode.STALE_VERSION
        self.message = STALE_VERSION_MESSAGE
        self.details = MappingProxyType(
            _checked_details(
                {"expected_version": expected_version, "actual_version": actual_version}
            )
        )
        self.retryable = True


class InvalidDocumentFailure(Exception):
    """Stored content no longer matches the contract it was written under.

    Raised for a payload that fails its contract model, a `content_hash` that no longer matches the
    payload, an unsupported record type and a malformed `journeys` read-model column. The message is
    composed here from schema vocabulary and a field name, never from the stored text.

    Attributes:
        code: Always `INVALID_DOCUMENT`.
        message: Safe text naming the failed check; it never quotes a payload value.
        details: `record_id` and/or `field` when the raiser knows them, both allowlisted.
        retryable: Always False; the stored document has to be repaired or the record rewritten.
    """

    code: ErrorCode
    message: str
    details: Mapping[str, str | int]
    retryable: bool

    def __init__(
        self, message: str, *, record_id: str | None = None, field: str | None = None
    ) -> None:
        """Build a document-integrity failure with optional allowlisted details.

        Args:
            message: Safe summary naming the failed check, with no stored text in it.
            record_id: Record the failure is about, when the raiser knows it.
            field: Stored column or contract field that failed, when the raiser knows it.

        Raises:
            ValueError: If `message` is empty after trimming. That is a defect at the raising site,
                not a stored-document defect, so it is not reported as one.
        """
        checked_message = message.strip()
        if not checked_message:
            raise ValueError("a document failure needs a non-empty safe message")
        super().__init__(checked_message)
        details: dict[str, str | int] = {}
        if record_id is not None:
            details["record_id"] = record_id
        if field is not None:
            details["field"] = field
        self.code = ErrorCode.INVALID_DOCUMENT
        self.message = checked_message
        self.details = MappingProxyType(_checked_details(details))
        self.retryable = False


def _checked_details(details: Mapping[str, object]) -> dict[str, str | int]:
    """Validate failure details against the store's D-06 allowlist.

    Args:
        details: Candidate structured facts gathered by a raising site. Values are typed as
            `object` because this check is the boundary that proves they are safe scalars.

    Returns:
        A plain copy of the validated details for `MappingProxyType` to wrap.

    Raises:
        ValueError: If a key is not allowlisted, or a value is a bool, a negative integer or not a
            string or integer. A `bool` is an `int` subclass, so it is rejected explicitly rather
            than stored as a version number.
    """
    checked: dict[str, str | int] = {}
    for key, value in details.items():
        if key not in STORE_ERROR_DETAIL_KEYS:
            raise ValueError(f"store error detail {key!r} is not allowlisted")
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise ValueError(f"store error detail {key!r} must be a string or an integer")
        if isinstance(value, int) and value < 0:
            raise ValueError(f"store error detail {key!r} must not be negative")
        checked[key] = value
    return checked


def canonical_json_bytes(value: object) -> bytes:
    """Encode one JSON-shaped value as the canonical bytes `content_hash` is computed over.

    The encoding is fixed in the module docstring: UTF-8, keys sorted, no insignificant whitespace,
    non-ASCII text written as UTF-8. Two processes that hold the same payload value produce the same
    bytes, which is what makes a stored `content_hash` verifiable after a restart and on another
    platform.

    Args:
        value: JSON-shaped value — `None`, `bool`, `int`, `str`, list/tuple, or a mapping whose
            keys are strings. It is typed `object` because this function is the boundary that
            validates it.

    Returns:
        The canonical JSON text encoded as UTF-8.

    Raises:
        InvalidDocumentFailure: If the value carries a float, a non-string mapping key, or a type
            that JSON cannot represent. Floats are refused on purpose: they have no single canonical
            spelling across platforms, and every amount in these contracts is an integer.
        ValueError: Never for a permitted value; `json.dumps` cannot fail once the value has been
            narrowed to JSON primitives with `allow_nan=False`.
    """
    primitives = _json_primitives(value)
    text = json.dumps(
        primitives,
        sort_keys=True,
        separators=CANONICAL_JSON_SEPARATORS,
        ensure_ascii=False,
        allow_nan=False,
    )
    return text.encode(CANONICAL_JSON_ENCODING)


def payload_content_hash(payload: object) -> str:
    """Compute the lowercase hexadecimal SHA-256 hash of a payload's canonical bytes.

    Args:
        payload: JSON-shaped payload value; typically `model.model_dump(mode="json")`.

    Returns:
        Sixty-four lowercase hexadecimal characters, the value stored in `records.content_hash`.

    Raises:
        InvalidDocumentFailure: If the payload cannot be encoded canonically; see
            `canonical_json_bytes`.
    """
    return hashlib.new(HASH_ALGORITHM, canonical_json_bytes(payload)).hexdigest()


def _json_primitives(value: object) -> object:
    """Narrow a value to the JSON primitives the canonical encoder accepts.

    Args:
        value: Candidate value from a contract dump or a caller's request description.

    Returns:
        The same value with tuples turned into lists and mappings into plain dictionaries, so
        `json.dumps` sees only JSON types. The narrowing is what lets the encoder stay total.

    Raises:
        InvalidDocumentFailure: If the value is a float, a mapping with a non-string key, or any
            other type JSON cannot represent without an implementation-defined extension.
    """
    # `bool` is checked before `int` on purpose: the order documents that both are accepted, and
    # neither is treated as a float by accident.
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        raise InvalidDocumentFailure(
            "canonical payloads carry no floating-point value; store an integer amount instead"
        )
    if isinstance(value, Mapping):
        # The narrowing copy gives the loop variables a type: a bare `Mapping` hit here is
        # `Mapping[Unknown, Unknown]`, which no strict checker accepts as object input.
        mapping = cast(Mapping[object, object], value)
        primitives: dict[str, object] = {}
        for key, item in mapping.items():
            if not isinstance(key, str):
                raise InvalidDocumentFailure("canonical payload object keys must be strings")
            primitives[key] = _json_primitives(item)
        return primitives
    if isinstance(value, (list, tuple)):
        sequence = cast(Sequence[object], value)
        return [_json_primitives(item) for item in sequence]
    raise InvalidDocumentFailure(
        "the payload value is not representable as canonical JSON; only JSON primitives, arrays "
        "and objects are accepted"
    )


class RecordType(StrEnum):
    """Record types this store can decode, one per contract model it supports.

    Each member value is the D-04 identifier prefix of the record it stores, so
    `records.record_type` reads like the identifier it belongs to. `OBJECTIVE` is the one canonical
    (slug) prefix among them; `LearningObjective` identifiers persist across plan revisions and are
    therefore versioned like any other record here.

    `JobSnapshot` is deliberately absent: D-04 gives the posting no prefix and B2 identifies it by
    its `source:<uuid7>` snapshot, whose identifier space belongs to the source records E1 adds.
    Two record types sharing one identifier space would collide on the `(record_id, version)` key,
    so the job snapshot is attached through its source record rather than stored as a second type.

    Attributes:
        JOURNEY: A `Journey` contract record; the authoritative journey, beside the `journeys` read
            model the shell reads.
        PROFILE: A reviewed `CandidateProfileVersion` baseline.
        EXPERIENCE: One `Experience` claim with its source attribution.
        REQUIREMENT: One `Requirement` extracted from a job snapshot.
        GAP: One `GapRecord` classification.
        OBJECTIVE: One `LearningObjective` with its canonical slug identifier.
        PLAN: One immutable `PlanVersion`.
        ACTIVITY: One scheduled `Activity`.
        EVIDENCE: One `Evidence` record with its provenance.
    """

    JOURNEY = "journey"
    PROFILE = "profile"
    EXPERIENCE = "experience"
    REQUIREMENT = "requirement"
    GAP = "gap"
    OBJECTIVE = "objective"
    PLAN = "plan"
    ACTIVITY = "activity"
    EVIDENCE = "evidence"


#: The explicit record-type-to-model mapping. A stored type that is not a key here is refused on
#: read and a payload whose model is not a value here is refused on write: the store never guesses
#: which contract a payload belongs to, because a guess would decode one record as another.
RECORD_MODELS: Final[Mapping[RecordType, type[StrictModel]]] = MappingProxyType(
    {
        RecordType.JOURNEY: Journey,
        RecordType.PROFILE: CandidateProfileVersion,
        RecordType.EXPERIENCE: Experience,
        RecordType.REQUIREMENT: Requirement,
        RecordType.GAP: GapRecord,
        RecordType.OBJECTIVE: LearningObjective,
        RecordType.PLAN: PlanVersion,
        RecordType.ACTIVITY: Activity,
        RecordType.EVIDENCE: Evidence,
    }
)

#: Reverse lookup so `put` derives the stored type from the payload's own model class instead of
#: asking the caller to repeat it, which is the one way the two could disagree.
_RECORD_TYPES_BY_MODEL: Final[Mapping[type[StrictModel], RecordType]] = MappingProxyType(
    {model: record_type for record_type, model in RECORD_MODELS.items()}
)


def record_type_of(payload: StrictModel) -> RecordType:
    """Return the record type registered for one contract payload.

    Args:
        payload: Validated contract model about to be stored.

    Returns:
        The `RecordType` whose registered model is exactly this payload's class.

    Raises:
        InvalidDocumentFailure: If the class is not registered, for example a B2 source record
            whose type E1 adds. Guessing a type would store a record under a contract it does not
            satisfy.
    """
    try:
        return _RECORD_TYPES_BY_MODEL[type(payload)]
    except KeyError as error:
        raise InvalidDocumentFailure(
            f"{type(payload).__name__} has no registered record type; the store decodes only the "
            "record types in RECORD_MODELS",
            field="payload",
        ) from error


@dataclass(frozen=True, slots=True)
class StoredRecord[RecordModelT: StrictModel]:
    """One committed version of one scoped record, already decoded through its contract model.

    Attributes:
        record_id: D-04 identifier of the record; the same value for every version of it.
        record_type: Registered record type the payload was decoded as.
        version: Monotonic version assigned by the commit that wrote this row; positive.
        schema_version: Contract version the payload was written under, taken from the model.
        owner_id: Owner the row is scoped to; the scope's owner, never a payload value.
        journey_id: Journey the row is scoped to, or `None` for an owner-scoped record.
        content_hash: Stored SHA-256 of the canonical payload bytes, already re-verified on read.
        created_at: Commit timestamp the caller supplied, in UTC.
        payload: The decoded contract model; never a loose dictionary.
    """

    record_id: PersistedId
    record_type: RecordType
    version: int
    schema_version: int
    owner_id: OwnerId
    journey_id: JourneyId | None
    content_hash: str
    created_at: datetime
    payload: RecordModelT


@dataclass(frozen=True, slots=True)
class JourneyRecord:
    """Typed row of the `journeys` read model the application shell and S1 read.

    The table is a projection, not the authoritative record: the `Journey` contract is stored in
    `records` under `RecordType.JOURNEY`, and this model exists so a shell can show a journey and
    resume it without decoding a payload. Every field is the stored column, typed: minutes stay
    integers, the deadline is a date and the timestamps are timezone-aware.

    Attributes:
        journey_id: `journey:<uuid7>` identifier of the journey.
        owner_id: Owner the journey belongs to; the scope's owner, never a payload value.
        mode: Preparation mode (PRD section 1.3).
        status: Journey lifecycle status. A plain string because no contract defines a closed
            journey-status vocabulary yet; H2 owns it, and inventing one here would be a contract
            version event (plan section 5).
        title: Human-readable title shown in the shell.
        target_date: Deadline in the learner's calendar, or `None` for a duration-bound journey.
        hours_per_week: Declared weekly hours; the table's positive integer.
        capacity_minutes: Explicit per-week capacity in exact integer minutes, first week first.
        updated_at: Last change time, timezone-aware.
        version: Optimistic version of the projection row.
    """

    journey_id: JourneyId
    owner_id: OwnerId
    mode: JourneyMode
    status: str
    title: str
    target_date: date | None
    hours_per_week: int
    capacity_minutes: tuple[int, ...]
    updated_at: datetime
    version: int


class RecordStore(Protocol):
    """What the engine and the shell need from authoritative, scope-filtered record storage.

    Every method takes the caller's `Scope` first and applies it inside the statement it runs. The
    protocol is structural, so a test fake or a future storage adapter implements it without
    inheriting from anything here.
    """

    def read(
        self, scope: Scope, record_id: PersistedId, version: int | None = None
    ) -> StoredRecord[StrictModel]:
        """Read one record version inside the scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            record_id: Record to read.
            version: Exact version to read, or `None` for the current (highest) version.

        Returns:
            The decoded record. Its `content_hash` has been recomputed and matched against the
            stored value before it is returned.

        Raises:
            NotFoundFailure: If no such version is visible in the scope. A record owned by someone
                else and an unknown identifier raise the identical failure.
            InvalidDocumentFailure: If the stored payload no longer matches its contract model or
                its content hash, or its record type is not supported.
        """
        ...

    def list(self, scope: Scope, record_type: RecordType) -> tuple[StoredRecord[StrictModel], ...]:
        """List the current versions of one record type inside the scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            record_type: Type to list; the type must be one `RECORD_MODELS` registers.

        Returns:
            Current versions only, ordered by `record_id` for a deterministic page; a superseded
            version is history and is read with `read(version=...)`.

        Raises:
            InvalidDocumentFailure: If a stored payload or record type does not decode.
        """
        ...

    def put(
        self,
        scope: Scope,
        record_id: PersistedId,
        payload: StrictModel,
        *,
        created_at: datetime,
        expected_version: int | None,
    ) -> int:
        """Commit one new version of a record inside one write transaction.

        Args:
            scope: Owner and optional journey the record is scoped to; the row's scope columns are
                written from here and never from the payload.
            record_id: Record to create or supersede.
            payload: Validated contract model; its class selects the record type.
            created_at: Commit timestamp supplied by the caller's clock; it must be timezone-aware.
            expected_version: Current version the caller last read, or `None` when it asserts the
                record does not exist yet.

        Returns:
            The new, monotonically incremented version.

        Raises:
            NotFoundFailure: If `expected_version` is given but no version is visible in the scope,
                if `expected_version` is `None` and the identifier already exists outside the
                scope, or if the scope names a journey this owner does not have. Every case raises
                the same failure a read would.
            ConflictFailure: If the stored version differs from `expected_version`, including a
                create request for a record that already exists. Nothing is written.
            InvalidDocumentFailure: If the payload's model has no registered record type, or if
                the record's committed versions already use a different type: a record keeps one
                contract for its whole life. Nothing is written.
            ValueError: If `created_at` is naive or `expected_version` is not positive. Those are
                caller defects, not domain outcomes (D-06).
        """
        ...

    def read_journey(self, scope: Scope, journey_id: JourneyId) -> JourneyRecord:
        """Read one journey through the typed `journeys` read model.

        Args:
            scope: Owner the caller is authorised for. A journey-bound scope also constrains the
                result to its own journey, expressed in the statement rather than checked after.
            journey_id: Journey to read.

        Returns:
            The typed projection row.

        Raises:
            NotFoundFailure: If the journey is not visible in the scope, identical to the failure
                an unknown identifier raises.
            InvalidDocumentFailure: If a stored column cannot be typed, for example a fractional
                weekly capacity.
        """
        ...
