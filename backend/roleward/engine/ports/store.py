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

Captured sources and the single-version rule
-------------------------------------------
Engine Spec section 3.1 keeps the exact normalised text with the snapshot version, while
`SourceSnapshot` carries the metadata and an opaque content hash. `CapturedSourceRecord` is the
stored document that holds both halves, and it is registered as `RecordType.SOURCE` so the existing
scoped `put`, `read` and commit path persist and return a captured source without a second storage
path. `require_single_version` states the one rule every write path shares: a captured source has
exactly one immutable version, and changed content is a new `source:<uuid7>` identifier rather than
version 2. The partial unique index `uq_records_source_single_version` remains the backstop, so a
second version is refused as a typed document failure instead of surfacing as a driver error.

`CapturedSourceCommitter` is the commit half ingestion needs: an attempt that mints a run identity
and writes one immutable snapshot, plus a receipt lookup so a retry replays the first attempt
instead of writing a second row. Both methods take the caller's `Scope` first and apply it inside
the statement they run, exactly like every read on `RecordStore`.

`AnalysisReviewCommitter` is the same shape for a learner review: `commit_review` writes the
reviewed gap analysis version and the reviewed profile version that carries the correction in one
transaction under one idempotency key, and `stored_review` reads the receipt that key already
committed. `ChangedInputRef` is how a committed review states the analysis and profile versions it
changed, which is what a later plan-approval check compares its pinned inputs against (T10). The
review adds no record type and no field: it is a new version of the two records the contracts
already define, so this port states only the request, the result and the two methods.

Goal layer
----------
`SkillProfileStore` and `GoalStore` are the two versioned stores the I5 goal layer commits through,
and they are deliberately separate from `RecordStore`: a skill profile is owner-scoped and a goal is
journey-scoped, neither is a `RecordType`, and both are stored in their own tables
(`skill_profiles`, `goals`) rather than in `records` (plan §7.2; D-33). Both state only three
methods — current, exact version, append — and both share three rules: a stored version is
immutable, a replay of an already-stored version returns that version instead of writing a second
row, and a foreign scope raises the identical argument-less `NotFoundFailure` a scope that holds
nothing raises. No implementation lives here: I5.01 and I5.02 own the adapters, so this module stays
free of a driver and of the tables themselves.

Errors
------
The D-06 families live in `roleward.engine.runtime.errors` (B5): that module owns `RolewardError`,
the six families and the allowlisted detail keys, and this port re-exports the names its callers
already import, so no caller or adapter changes an import:

* `NotFoundFailure` is the family class unchanged. Its constructor takes no arguments, so the row a
  caller may not see and the row that does not exist produce the identical failure.
* `ConflictFailure` and `InvalidDocumentFailure` are the family classes narrowed to the shape this
  port states: the two record versions a stale write reports, and a safe message plus an optional
  record identifier and column for stored content that no longer decodes.

Both subclasses keep the store's own detail allowlist (`STORE_ERROR_DETAIL_KEYS`) inside the D-06
set, and the base class enforces it, so no failure can carry payload text, prompts, source excerpts
or another actor's identifiers.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, ClassVar, Final, Literal, Protocol, cast

from pydantic import Field, StringConstraints

from roleward.engine.contracts.assessment import Attempt, Evaluation, Observation
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.claim import CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import Evidence
from roleward.engine.contracts.gap_analysis import GAP_ANALYSIS_SCHEMA_VERSION, GapAnalysis
from roleward.engine.contracts.goal import Goal
from roleward.engine.contracts.ids import JourneyId, PersistedId, RunId
from roleward.engine.contracts.journey import Journey, JourneyMode
from roleward.engine.contracts.notebook import LessonSourcePack, NotebookNote, StudySession
from roleward.engine.contracts.planning import Activity, LearningObjective, PlanVersion, Rubric
from roleward.engine.contracts.profile import CandidateProfileVersion, Experience
from roleward.engine.contracts.requirements import GapRecord, Requirement
from roleward.engine.contracts.scope import OwnerId, Scope
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.contracts.sources import CapturedPreviewLineage, SourceSnapshot
from roleward.engine.runtime import errors as runtime_errors
from roleward.engine.runtime.errors import (
    NOT_FOUND_MESSAGE as NOT_FOUND_MESSAGE,
)
from roleward.engine.runtime.errors import (
    STALE_VERSION_MESSAGE as STALE_VERSION_MESSAGE,
)
from roleward.engine.runtime.errors import (
    ErrorDetailValue,
)
from roleward.engine.runtime.errors import (
    NotFoundFailure as NotFoundFailure,
)

#: Detail keys a store failure may carry: the D-06 allowlist narrowed to what the store can state.
#:
#: `field` names a column, `record_id` names a record the caller can already see, and the two
#: version keys are integers. Payload text, prompts, source excerpts and another actor's
#: identifiers are never allowed here, so adding a key means proving its value cannot carry any of
#: them.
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


class ConflictFailure(runtime_errors.ConflictFailure):
    """A write expected a version the stored record does not have; nothing was written.

    The D-06 `ConflictFailure` family narrowed to the two facts a stale write states: the caller's
    expected version, the version actually stored and the create case (expected `0`, meaning "the
    caller believed no version existed"). Both are integers on the D-06 allowlist and neither is
    payload text.

    Attributes:
        code: Always `STALE_VERSION`.
        message: The fixed safe sentence in `STALE_VERSION_MESSAGE`.
        details: `expected_version` and `actual_version`, both non-negative integers.
        retryable: Always True: a caller that reloads the current version may retry the write.
    """

    detail_keys: ClassVar[frozenset[str]] = STORE_ERROR_DETAIL_KEYS

    def __init__(self, *, expected_version: int, actual_version: int) -> None:
        """Build a stale-version failure from the two versions that disagreed.

        Args:
            expected_version: Version the caller asserted, or `0` when it asserted no version
                existed yet.
            actual_version: Version stored when the check ran, or `0` when no version exists.

        Raises:
            ValueError: If either version is negative, which no record version can be.
        """
        super().__init__(
            ErrorCode.STALE_VERSION,
            STALE_VERSION_MESSAGE,
            details={"expected_version": expected_version, "actual_version": actual_version},
            retryable=True,
        )


class InvalidDocumentFailure(runtime_errors.ValidationFailure):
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

    detail_keys: ClassVar[frozenset[str]] = STORE_ERROR_DETAIL_KEYS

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
        details: dict[str, ErrorDetailValue] = {}
        if record_id is not None:
            details["record_id"] = record_id
        if field is not None:
            details["field"] = field
        super().__init__(ErrorCode.INVALID_DOCUMENT, message, details=details, retryable=False)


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
    therefore versioned like any other record here. `CLAIM` is the contract-version-2 prefix plan
    §5 F-03 added, so a claim is a stored record with its own identity rather than a child of a
    profile version.

    One type can hold more than one contract version: `GAP` names the `gap:<uuid7>` identifier
    space, and a stored `gap` row decodes as `GapRecord` when it declares version 1 and as
    `GapAnalysis` when it declares version 2. A schema version is a version of the same record,
    not a second identifier space, so the record type does not change when a gap gains its typed
    basis.

    `JobSnapshot` is deliberately absent: D-04 gives the posting no prefix and B2 identifies it by
    its `source:<uuid7>` snapshot, whose identifier space belongs to the captured source record
    this store supports. Two record types sharing one identifier space would collide on the
    `(record_id, version)` key, so the job snapshot is attached through its source record rather
    than stored as a second type.

    Attributes:
        JOURNEY: A `Journey` contract record; the authoritative journey, beside the `journeys` read
            model the shell reads.
        PROFILE: A reviewed `CandidateProfileVersion` baseline.
        EXPERIENCE: One `Experience` claim with its source attribution.
        REQUIREMENT: One `Requirement` extracted from a job snapshot.
        GAP: One gap record in the `gap:<uuid7>` identifier space: `GapRecord` at contract version
            1, `GapAnalysis` at contract version 2.
        CLAIM: One `CompetencyClaim`: a private, unassessed claim in the contract-version-2
            `claim:<uuid7>` identifier space.
        OBJECTIVE: One `LearningObjective` with its canonical slug identifier.
        PLAN: One immutable `PlanVersion`.
        ACTIVITY: One scheduled `Activity`.
        EVIDENCE: One `Evidence` record with its provenance.
        SOURCE: One immutable `CapturedSourceRecord`: a captured private text with its snapshot
            metadata. It is stored under D-04's `source` prefix and never gains a second version.
        RUBRIC: One frozen `Rubric` of one activity, stored under its canonical `rubric:<slug>`
            identifier (plan §7.1). A rubric change is a new record version, never an edit.
        PACK: One immutable `LessonSourcePack` in the `pack:<uuid7>` identifier space (LKRES §3).
            A refresh or selection change is a new pack version, so a citation can pin one.
        SESSION: One resumable `StudySession` in the `session:<uuid7>` identifier space. Tutor turns
            stay append-only `events`; this record holds the lesson pin, last-turn pointer and
            draft, so no conversation table is needed (plan §7.2).
        ATTEMPT: One immutable `Attempt` in the `attempt:<uuid7>` identifier space. A retry of the
            same submission keeps its identifier; a new attempt is a new one (Engine Spec §4.5).
        EVALUATION: One immutable `Evaluation` in the `evaluation:<uuid7>` identifier space,
            judged against the rubric version the attempt names.
        OBSERVATION: One typed, scoped `Observation` in the `observation:<uuid7>` identifier space,
            carrying its evidence, attempt references and lifecycle status (IDD §5.3).
        NOTE: One private `NotebookNote` in the `note:<uuid7>` identifier space. A note is never
            assessment evidence and cannot be decoded as an `Evidence` record (LKRES §3, §8).
    """

    JOURNEY = "journey"
    PROFILE = "profile"
    EXPERIENCE = "experience"
    REQUIREMENT = "requirement"
    GAP = "gap"
    CLAIM = "claim"
    OBJECTIVE = "objective"
    PLAN = "plan"
    ACTIVITY = "activity"
    EVIDENCE = "evidence"
    SOURCE = "source"
    RUBRIC = "rubric"
    PACK = "pack"
    SESSION = "session"
    ATTEMPT = "attempt"
    EVALUATION = "evaluation"
    OBSERVATION = "observation"
    NOTE = "note"


#: Stored record types that carry exactly one immutable version (D-04 `source` prefix).
#:
#: A captured source is read once and then fixed: its `records` row is the snapshot, and changing
#: the content is a *new* `source:<uuid7>` identifier rather than version 2 of the same one (Engine
#: Spec section 3.1, "immutable version"). The set is expressed in stored record-type strings
#: because that is what `records.record_type` holds and what `uq_records_source_single_version` is
#: predicated on; `RecordType.SOURCE` names the same value one indirection away.
SINGLE_VERSION_RECORD_TYPES: Final[frozenset[str]] = frozenset({RecordType.SOURCE.value})

#: Safe text an attempt to append a second version of a captured source carries.
SINGLE_VERSION_MESSAGE: Final[str] = (
    "a captured source has exactly one immutable version; changed content is recorded as a new "
    "snapshot with its own source:<uuid7> identifier, never as a second version of this one"
)


def require_single_version(record_type: str, record_id: str, *, stored_version: int) -> None:
    """Refuse a second version of a record type that is captured once and never superseded.

    Args:
        record_type: Stored record type of the payload about to be written.
        record_id: Record the caller wants to version again; an allowlisted detail value the caller
            already holds, so it never reveals another actor's identifier.
        stored_version: Version already stored for that identifier.

    Raises:
        InvalidDocumentFailure: If `record_type` is in `SINGLE_VERSION_RECORD_TYPES` and a version
            already exists. The partial unique index `uq_records_source_single_version` would refuse
            the insert anyway, but as a driver error no caller may see (D-06 rule 3); refusing here
            writes nothing and states the rule the index enforces.

    Notes:
        The check belongs to the write path rather than to a caller: every write path runs it after
        its expected-version checks, so a stale attempt on an immutable record still receives the
        retryable `STALE_VERSION` it can act on, and only a well-formed attempt to append version 2
        is refused as the document defect it is. `stored_version` is a version `records` already
        holds, so it is positive by construction and is not re-validated here.
    """
    if record_type in SINGLE_VERSION_RECORD_TYPES:
        raise InvalidDocumentFailure(SINGLE_VERSION_MESSAGE, record_id=record_id, field="version")


def _lineage_is_absent(lineage: CapturedPreviewLineage | None) -> bool:
    """Tell Pydantic whether a captured lineage must be left out of the stored payload.

    Args:
        lineage: Lineage carried by a captured source, or `None` when none was recorded.

    Returns:
        True only when there is no lineage. An absent lineage is omitted from the canonical payload
        so a source captured before lineage existed still decodes to the same bytes and content
        hash; a present lineage is always serialised.
    """
    return lineage is None


class CapturedSourceRecord(StrictModel):
    """The persisted document of one captured private source: snapshot metadata and exact text.

    `SourceSnapshot` deliberately carries no text (Engine Spec section 3.1 keeps the text with the
    snapshot version; `roleward.engine.runtime.input_text.CapturedSource` is that text half). A
    stored source therefore needs one document that holds both, and this is it: the contract's
    metadata nested unchanged beside the exact stored text. It is a persisted shape, not a wire
    contract, so it is not exported to the schema set and no transport sends it.

    The two hashes are distinct on purpose. `snapshot.content_hash` is the SHA-256 of `text`'s
    stored UTF-8 bytes, computed by `NormalisedText`; `records.content_hash` is the SHA-256 of this
    document's canonical JSON, which is what proves the row was not changed outside the store. The
    text hash is re-verified through `verify_text_hash` on every scoped read, so no duplicated
    hashing rule lives here.

    Attributes:
        snapshot: The `SourceSnapshot` contract record: identifier, version, kind, locator, access
            and reuse state, text hash, retrieval time, applicability and visibility.
        text: The exact stored text: LF line endings, untrimmed and Unicode-composed as submitted.
        lineage: How the text relates to the preview it was confirmed from, or `None` for a pasted
            text and for every row written before the field existed. It is omitted from the
            canonical payload while absent, so an older row keeps its stored content hash.
    """

    snapshot: SourceSnapshot
    text: Annotated[str, StringConstraints(min_length=1)]
    lineage: CapturedPreviewLineage | None = Field(default=None, exclude_if=_lineage_is_absent)


#: The explicit record-type-to-model mapping. A stored type that is not a key here is refused on
#: read and a payload whose model is not a value here is refused on write: the store never guesses
#: which contract a payload belongs to, because a guess would decode one record as another.


#: The earlier gap-analysis contract version this store still decodes (ADR-017 decision 2).
#:
#: Version 3 of `GapAnalysis` is a strict superset of version 2: it adds `suspected` to the closed
#: `GapClassification` vocabulary and adds no field, required or otherwise, so every version-2
#: payload is also a valid version-3 payload. The tolerance is deliberately narrow. It names one
#: earlier version of one record whose two documents were compared, rather than a rule that any
#: declared version decodes as the newest one, so a version this store has no such relation to —
#: version 1's `GapRecord` shape, version 4 and beyond — is still refused.
_LEGACY_GAP_ANALYSIS_SCHEMA_VERSION: Final[Literal[2]] = 2

#: Contract versions `GapRecordModel` decodes as `GapAnalysis`: the tolerant pair and no others.
_GAP_ANALYSIS_VERSIONS: Final[frozenset[int]] = frozenset(
    {_LEGACY_GAP_ANALYSIS_SCHEMA_VERSION, GAP_ANALYSIS_SCHEMA_VERSION}
)


class GapRecordModel:
    """Registry entry for the `gap:` identifier space, which three contract versions share.

    `GapRecord` and `GapAnalysis` are schema versions of one record, so the stored record type
    cannot select between them; the contract version the stored payload declares does. This entry
    is the only place that choice is made, which is why the identifier space can gain a version
    without a second record type, a second `record_id` or a database migration.

    Keeping the entry shaped like a model class — one `model_validate` call — is deliberate: the
    adapter's decode path calls every registry value the same way, so no registry entry needs a
    special case and no caller can bypass the version check.
    """

    @classmethod
    def model_validate(cls, payload: object) -> GapRecord | GapAnalysis:
        """Decode one stored gap payload as the contract version it declares.

        Args:
            payload: Stored JSON payload of a `gap:` record, of unknown shape because the column
                is unvalidated JSON until a model has accepted it.

        Returns:
            `GapRecord` for a version-1 payload and `GapAnalysis` for a version-2 or version-3
            one. A version-2 payload decodes through the version-3 model because version 3 only
            widens a closed enum; see `_decode_gap_analysis`.

        Raises:
            InvalidDocumentFailure: If the payload is not an object, declares no positive integer
                `schema_version`, or declares a version this store does not decode. The message
                names the versions it supports and carries no payload text.
            ValidationError: If the payload matches the version's model shape poorly; the adapter
                reports it as the same typed document failure.
        """
        declared = _declared_schema_version(payload)
        if declared == CONTRACT_SCHEMA_VERSION:
            return GapRecord.model_validate(payload)
        if declared in _GAP_ANALYSIS_VERSIONS:
            return _decode_gap_analysis(payload, declared=declared)
        raise InvalidDocumentFailure(
            "the stored gap record declares a contract version this store does not decode; a gap "
            f"decodes as version {CONTRACT_SCHEMA_VERSION} (GapRecord) or as version "
            f"{_LEGACY_GAP_ANALYSIS_SCHEMA_VERSION} to {GAP_ANALYSIS_SCHEMA_VERSION} "
            "(GapAnalysis)",
            field="schema_version",
        )


def _decode_gap_analysis(payload: object, *, declared: int) -> GapAnalysis:
    """Decode one stored version-2 or version-3 gap analysis with the current record model.

    Version 3 is a strict superset of version 2: it adds `suspected` to the closed
    `GapClassification` vocabulary and adds no field, required or otherwise. Every version-2
    document is therefore a version-3 document, and the current model is the correct decoder for
    both; the narrower tolerance is stated on `_LEGACY_GAP_ANALYSIS_SCHEMA_VERSION`.

    Args:
        payload: Stored JSON payload of a `gap:` record, already proved to be an object.
        declared: Contract version the payload declared, already read from it.

    Returns:
        The analysis, stamped with the version its stored bytes declare rather than with the
        current one. The stamp is what keeps the payload's canonical form — and with it the row's
        stored content hash — exactly as written, because the adapter re-hashes the decoded payload
        and reports a mismatch as a row changed outside the store. The rest of the record is the
        current contract's either way: a version-2 payload carries no field the version-3 model
        lacks, and the one member it leaves out of the enum is the version-3 addition.

    Raises:
        ValidationError: If the payload does not match the current record's shape; the adapter
            reports it as the same typed document failure.
    """
    current = cast(Mapping[object, object], payload)
    analysis = GapAnalysis.model_validate(
        {**current, "schema_version": GAP_ANALYSIS_SCHEMA_VERSION}
    )
    if declared == GAP_ANALYSIS_SCHEMA_VERSION:
        return analysis
    # `GapAnalysis.schema_version` is the current version's literal, so an earlier declared version
    # is restored after validation instead of being re-validated: re-stamping the payload would
    # change the bytes the stored hash covers and read as tampering.
    return analysis.model_copy(update={"schema_version": declared})


def _declared_schema_version(payload: object) -> int:
    """Read the contract version a stored payload declares.

    Args:
        payload: Stored JSON payload; an object with a positive integer `schema_version`.

    Returns:
        The declared version as a plain integer.

    Raises:
        InvalidDocumentFailure: If the payload is not a JSON object or its `schema_version` is not
            a positive integer. A version is never defaulted here: defaulting would decode an
            unversioned row as the oldest contract instead of reporting the defect.
    """
    if not isinstance(payload, Mapping):
        raise InvalidDocumentFailure(
            "the stored payload is not a JSON object, so it declares no contract version",
            field="payload",
        )
    declared = cast(Mapping[object, object], payload).get("schema_version")
    # `bool` is an `int` subclass, and `true` is not a contract version; it is refused explicitly.
    if not isinstance(declared, int) or isinstance(declared, bool) or declared < 1:
        raise InvalidDocumentFailure(
            "the stored payload declares no positive integer schema_version, so the store cannot "
            "select the contract that decodes it",
            field="schema_version",
        )
    return declared


#: One registry entry: a contract model class, or the version dispatch for an identifier space two
#: contract versions share. Both answer `model_validate(payload)`.
type RecordModelEntry = type[StrictModel] | type[GapRecordModel]

RECORD_MODELS: Final[Mapping[RecordType, RecordModelEntry]] = MappingProxyType(
    {
        RecordType.JOURNEY: Journey,
        RecordType.PROFILE: CandidateProfileVersion,
        RecordType.EXPERIENCE: Experience,
        RecordType.REQUIREMENT: Requirement,
        RecordType.GAP: GapRecordModel,
        RecordType.CLAIM: CompetencyClaim,
        RecordType.OBJECTIVE: LearningObjective,
        RecordType.PLAN: PlanVersion,
        RecordType.ACTIVITY: Activity,
        RecordType.EVIDENCE: Evidence,
        RecordType.SOURCE: CapturedSourceRecord,
        RecordType.RUBRIC: Rubric,
        RecordType.PACK: LessonSourcePack,
        RecordType.SESSION: StudySession,
        RecordType.ATTEMPT: Attempt,
        RecordType.EVALUATION: Evaluation,
        RecordType.OBSERVATION: Observation,
        RecordType.NOTE: NotebookNote,
    }
)


def _record_types_by_model() -> dict[type[StrictModel], RecordType]:
    """Invert the record registry, keeping two contract versions of one record type distinct.

    Deriving the map from `RECORD_MODELS` means a registry entry cannot be added on one side only.
    The two versions of the `gap:` identifier space are named explicitly: `GapRecordModel` is the
    registry's dispatch entry, not a contract model, and both versions of that record store under
    `GAP`.

    Returns:
        Contract model class to stored record type, covering every plain model in `RECORD_MODELS`
        plus both versions of the shared `gap:` identifier space.
    """
    by_model: dict[type[StrictModel], RecordType] = {}
    for record_type, entry in RECORD_MODELS.items():
        # The gap entry is the version dispatch class; its two models are added below.
        if issubclass(entry, StrictModel):
            by_model[entry] = record_type
    by_model[GapRecord] = RecordType.GAP
    by_model[GapAnalysis] = RecordType.GAP
    return by_model


#: Reverse lookup so `put` derives the stored type from the payload's own model class instead of
#: asking the caller to repeat it, which is the one way the two could disagree.
_RECORD_TYPES_BY_MODEL: Final[Mapping[type[StrictModel], RecordType]] = MappingProxyType(
    _record_types_by_model()
)


def record_type_of(payload: StrictModel) -> RecordType:
    """Return the record type registered for one contract payload.

    Args:
        payload: Validated contract model about to be stored.

    Returns:
        The `RecordType` whose registered model is exactly this payload's class. A version-2
        `GapAnalysis` resolves to `GAP`, the same record type its version-1 `GapRecord` uses, so a
        new schema version never opens a second identifier space.

    Raises:
        InvalidDocumentFailure: If the class is not registered, for example a contract model this
            store does not persist. Guessing a type would store a record under a contract it does
            not satisfy.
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


@dataclass(frozen=True, slots=True)
class SourceCommitRequest:
    """One captured source snapshot the commit path should write under its idempotency key.

    A plain value prepared before the transaction opens, exactly like the adapter's `ChangeSet`: it
    holds validated values and no connection, timestamp source or callback. The ingestion service
    builds it after normalising the text, so the write transaction contains only the version check,
    the single insert, the receipt and the operation-run row.

    Attributes:
        operation: Registered operation name the commit is made under; part of the idempotency
            key's uniqueness and of the run row's provenance.
        idempotency_key: Caller-supplied replay key, unique per owner and operation.
        record: The captured source document to persist: snapshot metadata plus exact text.
        run_id: `run:<uuid7>` identifier minted for this attempt. A replay returns the first
            attempt's identifier instead of writing this one.
        started_at: When the operation started, timezone-aware.
        finished_at: When the operation produced its request, timezone-aware. It becomes the
            stored record's creation time and the snapshot's retrieval time on a first attempt.
    """

    operation: str
    idempotency_key: str
    record: CapturedSourceRecord
    run_id: RunId
    started_at: datetime
    finished_at: datetime


@dataclass(frozen=True, slots=True)
class CommittedSource:
    """The stored result of one captured-source commit or replay.

    A replay returns the first attempt's values, so two calls a caller cannot tell apart produce an
    equal result. `snapshot.id` is the application-issued identity: a changed text is a *new*
    snapshot with a new identifier, never a second version of this one.

    Attributes:
        run_id: Run identifier of the attempt that committed the snapshot; on a replay, the
            original attempt's identifier rather than the retry's.
        snapshot: The stored snapshot metadata. Its `content_hash` is the hash of the exact stored
            text and `version` is the immutable snapshot version, always `1`.
        version: Record version the commit assigned; a captured source is always version `1`.
        created_at: Commit time the stored row carries, timezone-aware.
        replayed: True when this result came from a stored receipt instead of a new write.
    """

    run_id: RunId
    snapshot: SourceSnapshot
    version: int
    created_at: datetime
    replayed: bool


class CapturedSourceCommitter(Protocol):
    """The commit boundary a captured-source write needs, implemented by the SQLite adapter.

    Two methods, deliberately narrow: read the receipt a key already stored, and commit one
    immutable snapshot. Both take the caller's `Scope` first and apply it inside the statement, so a
    foreign owner or journey is the same `NOT_FOUND` an equivalent read raises, and neither method
    can be called without the authorisation scope the runtime derived.
    """

    def stored_source_commit(
        self, scope: Scope, operation: str, idempotency_key: str
    ) -> CommittedSource | None:
        """Read the snapshot one idempotency key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to; the lookup is filtered on it.
            operation: Registered operation name the key was used with.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The committed snapshot and the original receipt's values, or `None` when this key has
            not committed in the scope yet. Reading changes nothing.

        Raises:
            NotFoundFailure: If the stored receipt names a snapshot that is no longer visible in
                the scope, which is the same failure a read of that identifier raises.
            InvalidDocumentFailure: If the stored receipt or the stored source document no longer
                decodes; either row was changed outside the commit path.
        """
        ...

    def commit_source(self, scope: Scope, request: SourceCommitRequest) -> CommittedSource:
        """Commit one captured source snapshot idempotently.

        Args:
            scope: Owner and optional journey the snapshot is scoped to; the row's scope columns
                are written from here and never from the document.
            request: Prepared operation metadata and the captured source document.

        Returns:
            The committed snapshot, or the identical stored result when this key and request
            already committed. Nothing is written on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` if the identifier already carries a version;
                `IDEMPOTENCY_CONFLICT` if the key already committed a different request. Nothing is
                written either way.
            NotFoundFailure: If the scope names a journey this owner does not have, or the snapshot
                identifier belongs to another owner. Identical to what a read raises (D-06).
            InvalidDocumentFailure: If a second version of the snapshot would be written, or a
                stored receipt no longer matches its response hash.
        """
        ...


@dataclass(frozen=True, slots=True)
class ChangedInputRef:
    """One authoritative input version a committed operation changed.

    A review is a change to the analysis the learner read and to the profile that records the
    correction, so both are inputs a generated plan pins. Stating the identifier, the record type
    and the new version lets the plan side compare its pinned input versions with what is current
    and refuse a stale approval (T10, Engine Spec §4.2 `approve_plan`) without re-reading either
    record or guessing which of the two changed.

    Attributes:
        record_id: D-04 identifier of the record the operation versioned.
        record_type: Registered record type of that identifier, so a caller never has to infer the
            kind from the identifier's prefix.
        version: Version the commit assigned, positive and monotonic for that record.
    """

    record_id: PersistedId
    record_type: RecordType
    version: int

    def __post_init__(self) -> None:
        """Refuse a reference that does not name a committed version.

        Raises:
            ValueError: If `version` is not a positive integer. A committed version is at least 1,
                and `0` would silently mean "no version", which no approval check can compare.
        """
        if isinstance(self.version, bool) or self.version < 1:
            raise ValueError("a changed input reference names a positive committed record version")


@dataclass(frozen=True, slots=True)
class ReviewCommitRequest:
    """One review a committed operation should write under its idempotency key.

    A plain value prepared before the transaction opens, exactly like `SourceCommitRequest`: it
    holds validated models and the caller's clock values, never a connection or a callback. Both
    reviewed records travel together because a review that wrote only the analysis would leave the
    profile without the correction the learner made, and one that wrote only the profile would
    leave the mapping at its unreviewed state.

    Attributes:
        operation: Registered operation name the commit is made under; `review_analysis` for the
            engine's review operation, and part of the idempotency key's uniqueness.
        idempotency_key: Caller-supplied replay key, unique per owner and operation.
        run_id: `run:<uuid7>` identifier minted for this attempt. A retry mints a fresh one and the
            stored receipt keeps the original.
        started_at: When the operation started, timezone-aware.
        finished_at: When the operation produced its request, timezone-aware; it becomes the
            committed rows' creation time on a first attempt.
        analysis: Reviewed version-2 gap analysis to store under its own `gap:<uuid7>` identifier.
        profile: Reviewed candidate profile version that carries the correction.
        expected_analysis_version: Analysis version the learner reviewed. A different stored
            version is `STALE_VERSION` and nothing is written.
        expected_profile_version: Profile version the caller last read, or `None` when it asserts
            no profile version exists yet.
        policy_version: Version of the review policy that produced the reviewed records, or
            `None` when the caller records none. It is run provenance, not part of the request.
    """

    operation: str
    idempotency_key: str
    run_id: RunId
    started_at: datetime
    finished_at: datetime
    analysis: GapAnalysis
    profile: CandidateProfileVersion
    expected_analysis_version: int
    expected_profile_version: int | None
    policy_version: str | None = None


@dataclass(frozen=True, slots=True)
class CommittedReview:
    """The stored result of one review commit or replay.

    A replay returns the first attempt's values, so two calls a caller cannot tell apart produce an
    equal result. The two versions are the ones the commit assigned, never a value re-derived from
    the request.

    Attributes:
        run_id: Run identifier of the attempt that committed the review; on a replay, the original
            attempt's identifier rather than the retry's.
        analysis_version: Version the commit assigned to the reviewed gap analysis.
        profile_version: Version the commit assigned to the reviewed profile.
        changed_input_refs: The analysis and profile versions this commit changed, in a stable
            order, for a later approval check to compare (T10).
        replayed: True when this result came from a stored receipt instead of a new write.
    """

    run_id: RunId
    analysis_version: int
    profile_version: int
    changed_input_refs: tuple[ChangedInputRef, ...]
    replayed: bool


class AnalysisReviewCommitter(Protocol):
    """The commit boundary a versioned learner review needs, implemented by the SQLite adapter.

    Two methods, deliberately narrow: read the receipt a key already stored, and commit one review.
    Both take the caller's `Scope` first and apply it inside the statement they run, so a foreign
    owner or journey is the same `NOT_FOUND` an equivalent read raises, and neither method can be
    called without the authorisation scope the runtime derived.
    """

    def stored_review(
        self, scope: Scope, operation: str, idempotency_key: str
    ) -> CommittedReview | None:
        """Read the review one idempotency key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to; the lookup is filtered on it.
            operation: Registered operation name the key was used with.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The committed versions and changed input references, or `None` when this key has not
            committed in the scope yet. Reading changes nothing.

        Raises:
            InvalidDocumentFailure: If the stored receipt does not name exactly one `gap:` record
                and one `profile:` record, or cannot be rebuilt from its stored rows. Either means
                the row was changed outside the commit path.
        """
        ...

    def commit_review(self, scope: Scope, request: ReviewCommitRequest) -> CommittedReview:
        """Commit one review idempotently, in one transaction with its receipt and run row.

        Args:
            scope: Owner and optional journey the reviewed records are scoped to; the rows' scope
                columns are written from here and never from a payload.
            request: Prepared reviewed records, expected versions and operation metadata.

        Returns:
            The committed versions and changed input references, or the identical stored result
            when this key and request already committed. Nothing is written on a replay.

        Raises:
            ConflictFailure: `STALE_VERSION` if either expected version does not match the stored
                one, with both versions in the allowlisted details, and `IDEMPOTENCY_CONFLICT` if
                the key already committed a different request. Nothing is written either way.
            NotFoundFailure: If the scope names a journey this owner does not have, or a record
                identifier belongs to another owner. Identical to what a read raises (D-06).
            InvalidDocumentFailure: If the receipt that stored the key does not name the records
                this request names, or a stored row no longer decodes.
            ValueError: If the request is malformed: a repeated identifier, a non-positive expected
                version, a naive timestamp, or an analysis that records no review decision. A
                caller defect, not a domain outcome (D-06).
        """
        ...


class SkillProfileStore(Protocol):
    """The owner-scoped, versioned store the skill-profile operation and adapters need.

    Three methods and no more: read the current profile version, read one exact version, and append
    a new one. The profile is owner-scoped (ADR-015 §3), so `scope.journey_id` is ignored here: a
    profile outlives any single journey and a journey-scoped scope is still the owner's one profile.

    The contract every implementation keeps:

    * **A version is immutable.** `append` writes a new row keyed by `(owner_id, version)` and never
      edits one already stored, so a plan, path or gap that pinned version 2 keeps reading it.
    * **A replay returns the stored version.** Appending a profile whose `version` is already stored
      returns that stored version rather than raising or writing a second, identical row, so a
      retried save is not a conflict the learner has to resolve.
    * **A foreign scope is the identical `NOT_FOUND`.** A profile read for another owner raises the
      argument-less `NotFoundFailure` that an owner with no profile raises: the failure cannot tell
      the two cases apart (D-06/T22).
    """

    def current(self, scope: Scope) -> SkillProfileVersion:
        """Read the highest stored profile version of the scope's owner.

        Args:
            scope: Owner authorisation; the owner is the whole scope of a profile.

        Returns:
            The current version as the validated `SkillProfileVersion` document.

        Raises:
            NotFoundFailure: If the owner holds no profile version, with the same argument-less
                failure a foreign scope raises. Nothing is read and no identifier is reported.
            InvalidDocumentFailure: If the stored payload no longer decodes as the contract it was
                written under.
        """
        ...

    def version(self, scope: Scope, version: int) -> SkillProfileVersion:
        """Read one exact stored profile version of the scope's owner.

        Args:
            scope: Owner authorisation; a journey in the scope does not narrow a profile read.
            version: Exact version to read; an older version stays readable after a newer one is
                appended, which is what lets a derived document pin it.

        Returns:
            The stored version as the validated `SkillProfileVersion` document.

        Raises:
            NotFoundFailure: If that version is not stored in the scope. A version of another owner
                and a version that was never written raise the identical failure.
            InvalidDocumentFailure: If the stored payload no longer decodes.
            ValueError: If `version` is not a positive integer. A caller defect, not a domain
                outcome (D-06).
        """
        ...

    def append(self, scope: Scope, profile: SkillProfileVersion) -> SkillProfileVersion:
        """Append one immutable profile version and return the version now stored.

        Args:
            scope: Owner authorisation the row's scope column is written from; never a payload
                value.
            profile: Already-validated profile version, including the version number the caller
                asserts.

        Returns:
            The stored version. When the asserted version is already stored this is that row
            unchanged and nothing is written, so a replay is not a conflict.

        Raises:
            ConflictFailure: `STALE_VERSION` if a different version is stored and the caller's
                assertion does not follow it, with both versions in the allowlisted details.
                Nothing is written.
            NotFoundFailure: If the scope's owner does not exist. Identical to what a read raises.
            InvalidDocumentFailure: If the stored row that would be replaced or matched cannot be
                decoded, or the payload is not a `SkillProfileVersion`.
            ValueError: If the profile is naive or its version is not positive (D-06 caller
                defect).
        """
        ...


class GoalStore(Protocol):
    """The journey-scoped, versioned store the goal operations and adapters need.

    Three methods and no more: read the current goal version of a journey, read one exact version,
    and append a new one. A goal is journey data (ADR-014 §1), so `scope.journey_id` is required and
    every statement filters it; an owner-scoped scope cannot name a goal.

    The contract every implementation keeps is the same three rules `SkillProfileStore` states: a
    stored version is immutable, a replay of an already-stored version returns that version instead
    of writing a second row, and a journey of another owner is the identical argument-less
    `NOT_FOUND` a journey that does not exist raises (D-06/T22).
    """

    def current(self, scope: Scope) -> Goal:
        """Read the highest stored goal version of the scope's journey.

        Args:
            scope: Journey-scoped authorisation; the journey is the whole scope of a goal.

        Returns:
            The current version as the validated `Goal` document.

        Raises:
            ValueError: If the scope names no journey. An owner-scoped goal read is a caller
                defect: there is no owner-wide goal to answer with.
            NotFoundFailure: If the journey holds no goal version, with the same argument-less
                failure a foreign journey raises.
            InvalidDocumentFailure: If the stored payload no longer decodes as its contract.
        """
        ...

    def version(self, scope: Scope, version: int) -> Goal:
        """Read one exact stored goal version of the scope's journey.

        Args:
            scope: Journey-scoped authorisation; the statement filters both scope columns.
            version: Exact version to read, so a path or gap derived from an earlier goal keeps
                reading the goal it pinned.

        Returns:
            The stored version as the validated `Goal` document.

        Raises:
            ValueError: If the scope names no journey, or `version` is not a positive integer.
            NotFoundFailure: If that version is not stored in the scope. A version of another
                journey and a version that was never written raise the identical failure.
            InvalidDocumentFailure: If the stored payload no longer decodes.
        """
        ...

    def append(self, scope: Scope, goal: Goal) -> Goal:
        """Append one immutable goal version and return the version now stored.

        Args:
            scope: Journey-scoped authorisation the row's scope columns are written from; never a
                payload value.
            goal: Already-validated goal version, including the version number the caller asserts.

        Returns:
            The stored version. When the asserted version is already stored this is that row
            unchanged and nothing is written, so a replay is not a conflict.

        Raises:
            ValueError: If the scope names no journey, or the goal is malformed (D-06 caller
                defect).
            ConflictFailure: `STALE_VERSION` if a different version is stored and the caller's
                assertion does not follow it, with both versions in the allowlisted details.
                Nothing is written.
            NotFoundFailure: If the scope names a journey this owner does not have. Identical to
                what a read raises.
            InvalidDocumentFailure: If the stored row that would be replaced or matched cannot be
                decoded, or the payload is not a `Goal`.
        """
        ...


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
            InvalidDocumentFailure: If the payload's model has no registered record type, if the
                record's committed versions already use a different type, or if the record type has
                exactly one immutable version and a version already exists (see
                `require_single_version`): a record keeps one contract for its whole life and a
                captured source is never superseded. Nothing is written.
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

    def list_journeys(self, scope: Scope) -> tuple[JourneyRecord, ...]:
        """List the journeys one owner holds, newest change first.

        Args:
            scope: Owner the caller is authorised for. `journey_id` narrows the list to that one
                journey when it is set; an owner-scoped call lists every journey of the owner.

        Returns:
            The typed projection rows, ordered by `updated_at` descending with ties broken by
            `journey_id` ascending, so the same stored state always produces the same order. An
            owner with no journey receives an empty tuple rather than a failure.

        Raises:
            InvalidDocumentFailure: If a stored column of a listed journey cannot be typed.
        """
        ...
