"""Trace redaction: keep identifiers, hashes, codes, versions and timings; drop every content field.

Where this policy lives
-----------------------
The engine may import only the standard library, pydantic and `roleward.engine` modules, and the
adapters and the transport may import the engine (ADR-001, `tests/architecture/test_boundaries.py`).
A redaction policy is engine policy: H5's privacy-safe tracing and F1's error handler both need it,
and a copy in `roleward.adapters` could not be used from the engine without reversing that
dependency. This module is therefore the one place the policy is written; it is a pure function of a
JSON-shaped document and reads no database, transport, clock or environment.

Why the allowlist holds facts, not just key names
-------------------------------------------------
D-06 allows error details to name identifiers, codes and versions only, and the same rule makes a
trace safe. A key allowlist alone is not enough: a payload can call a CV line `record_id`. Every
allowed key therefore also states the *kind* of value it may carry, and the value must prove it:

* identifiers match D-04's persisted grammars (an instance prefix plus a lowercase UUIDv7, or a
  canonical prefix plus a slug), so a credential-shaped string, prose or a temporary model
  identifier cannot pass;
* hashes are sixty-four lowercase hexadecimal characters;
* codes are members of the closed `ErrorCode`, `OperationStatus` and `JourneyMilestone`
  vocabularies;
* versions, sequence numbers, counts and durations are non-negative integers, never booleans;
* timings are timezone-aware ISO-8601 instants, normalised to UTC.

A document whose allowed key carries the wrong kind of value loses the field instead of keeping the
text, and a scalar that survives no allowed key is dropped. The result is JSON-shaped and total: one
malformed field can never make redaction fail, because a failure path must not depend on the shape
of the content it is trying to remove.

Deliberate omissions
--------------------
Free-text provenance is dropped even where a human might find it useful: `prompt_version`, `model`,
`policy_version`, `operation`, `aggregate_type` and `trace_ref` are labels by shape, so no check can
tell `prompt-v1` from a credential without borrowing a closed vocabulary this milestone does not
have. They stay in `operation_runs` on the server, which is access-controlled; a trace correlates
with them through `run_id`. Principal identifiers (`owner_id`) are dropped too: D-05 leaves the
principal's shape to the authentication adapter, so no shape proves a value under that key is not
text, and a trace needs the run, not the person.

Redaction is not authorisation. A scope-filtered read has already decided which rows a caller may
see before anything is redacted (ADR-004); this function cannot and must not be the only control
that keeps one actor's record out of another actor's trace. It removes *content* from a document an
authorised process already holds.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final, cast

from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import (
    CANONICAL_ID_PREFIXES,
    CANONICAL_SLUG_PATTERN,
    INSTANCE_ID_PREFIXES,
    UUID7_PATTERN,
)
from roleward.engine.runtime.projection import JourneyMilestone

#: Version of the redaction policy below. A change to an allowlisted key or a value grammar is a
#: policy change, and a trace that records this number can be interpreted later without guessing.
REDACTION_POLICY_VERSION: Final[int] = 1

#: A content hash or request hash: lowercase hexadecimal SHA-256 (C2's one hash spelling).
_HASH_REGEX: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$")

#: D-04's two persisted identifier grammars, combined into the one check a trace field must pass.
#:
#: Reusing `roleward.engine.contracts.ids` keeps this module from declaring a second identifier
#: grammar: a value that is not a persisted identifier is not kept, and a grammar change in the
#: contract cannot silently leave a stale copy here.
_IDENTIFIER_REGEX: Final[re.Pattern[str]] = re.compile(
    rf"^(?:{'|'.join((*INSTANCE_ID_PREFIXES, *CANONICAL_ID_PREFIXES))}):"
    rf"(?:{UUID7_PATTERN}|{CANONICAL_SLUG_PATTERN})$"
)

#: Keys whose value must be a D-04 identifier.
#:
#: The set is derived from the identifier vocabulary (`<prefix>_id`) and names the store's and the
#: journal's correlation columns explicitly. `owner_id` is absent on purpose; see the module
#: docstring.
TRACE_IDENTIFIER_KEYS: Final[frozenset[str]] = frozenset(
    {f"{prefix}_id" for prefix in (*INSTANCE_ID_PREFIXES, *CANONICAL_ID_PREFIXES)}
    | {"record_id", "commit_id", "request_id", "operation_run_id"}
)

#: Keys whose value must be sixty-four lowercase hexadecimal characters.
TRACE_HASH_KEYS: Final[frozenset[str]] = frozenset(
    {"content_hash", "request_hash", "response_hash", "payload_hash"}
)

#: Keys whose value must be a member of the closed `ErrorCode` vocabulary.
TRACE_CODE_KEYS: Final[frozenset[str]] = frozenset({"code", "error_code"})

#: Keys whose value must be a member of the closed `OperationStatus` vocabulary.
TRACE_STATUS_KEYS: Final[frozenset[str]] = frozenset({"status"})

#: Keys whose value must be a member of the closed `JourneyMilestone` vocabulary.
TRACE_MILESTONE_KEYS: Final[frozenset[str]] = frozenset({"event_type"})

#: Keys whose value must be a non-negative integer: versions, sequence numbers, counts and budgets.
TRACE_COUNT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "version",
        "schema_version",
        "event_seq",
        "aggregate_version",
        "expected_version",
        "actual_version",
        "limit",
        "retry_after_seconds",
        "duration_ms",
        "input_tokens",
        "output_tokens",
        "cost",
        "events_applied",
        "watermark",
    }
)

#: Keys whose value must be a timezone-aware ISO-8601 instant.
TRACE_TIMING_KEYS: Final[frozenset[str]] = frozenset(
    {"started_at", "finished_at", "occurred_at", "created_at", "updated_at"}
)

#: Every key the policy may keep. A key outside this set is traversed only as a container.
KEPT_TRACE_KEYS: Final[frozenset[str]] = (
    TRACE_IDENTIFIER_KEYS
    | TRACE_HASH_KEYS
    | TRACE_CODE_KEYS
    | TRACE_STATUS_KEYS
    | TRACE_MILESTONE_KEYS
    | TRACE_COUNT_KEYS
    | TRACE_TIMING_KEYS
)

#: Sentinel for "this field was dropped", distinct from every JSON-shaped value including `None`.
_DROPPED: Final[object] = object()


def redact_trace(record: object) -> dict[str, object]:
    """Return a JSON-shaped copy of one trace document with every content field dropped.

    Args:
        record: One trace document: a mapping of JSON-shaped values, or a dataclass record such as
            an operation-run provenance or a journal event. Typed `object` because this function is
            the boundary that narrows it.

    Returns:
        A plain dictionary holding only the allowlisted facts whose values proved their kind, in
        the input's key order. Nested mappings are recursed into at any depth; a list keeps only the
        redacted mappings it holds, because a bare scalar element carries no key to check.

    Raises:
        TypeError: If `record` is neither a mapping nor a dataclass instance. A bare scalar is a
            caller defect: there is no document to redact, and guessing one would hide the bug.
    """
    mapping = _as_mapping(record)
    if mapping is None:
        raise TypeError(
            "redact_trace needs a JSON object or a dataclass record such as an operation run; a "
            "bare scalar is not a trace document"
        )
    return _redact_document(mapping)


def _as_mapping(value: object) -> Mapping[object, object] | None:
    """View one record or mapping as the name-to-value document the policy walks.

    Args:
        value: Candidate document, record or nested value.

    Returns:
        The mapping to redact, or `None` when the value is neither a mapping nor a dataclass
        instance. A dataclass is read field by field rather than through `dataclasses.asdict`,
        which deep-copies its values and cannot copy the read-only mapping a journal event holds.
        Keys are typed `object` because a mapping read from untrusted input may hold any key, and
        the redaction loop is where a non-text key is refused.
    """
    if is_dataclass(value) and not isinstance(value, type):
        record_fields: dict[object, object] = {
            field.name: getattr(value, field.name) for field in fields(value)
        }
        return record_fields
    if isinstance(value, Mapping):
        return cast(Mapping[object, object], value)
    return None


def _redact_document(document: Mapping[object, object]) -> dict[str, object]:
    """Redact every field of one mapping, dropping the keys whose value does not survive.

    Args:
        document: One mapping of a trace document or a nested container.

    Returns:
        The surviving keys, in input order. A key that is not text cannot be matched against the
        allowlist, so it is dropped rather than interpolated.
    """
    redacted: dict[str, object] = {}
    for key, value in document.items():
        if not isinstance(key, str):
            continue
        field = _redact_field(key, value)
        if field is not _DROPPED:
            redacted[key] = field
    return redacted


def _redact_field(key: str, value: object) -> object:
    """Redact one field according to the kind its key allows.

    Args:
        key: Field name from the document.
        value: Field value, of any type the caller's document holds.

    Returns:
        The normalised value when it proves its key's kind, `_DROPPED` otherwise. An allowlisted
        key never falls through to the container branch: a mapping where a version belongs is a
        wrong-kind value, not a nested document to walk.
    """
    if key in TRACE_IDENTIFIER_KEYS:
        return _identifier_value(value)
    if key in TRACE_HASH_KEYS:
        return _hash_value(value)
    if key in TRACE_CODE_KEYS:
        return _closed_value(value, ErrorCode)
    if key in TRACE_STATUS_KEYS:
        return _closed_value(value, OperationStatus)
    if key in TRACE_MILESTONE_KEYS:
        return _closed_value(value, JourneyMilestone)
    if key in TRACE_COUNT_KEYS:
        return _count_value(value)
    if key in TRACE_TIMING_KEYS:
        return _timing_value(value)
    return _container_value(value)


def _identifier_value(value: object) -> object:
    """Keep a value only when it is a D-04 persisted identifier.

    Args:
        value: Candidate identifier, typed `object` because the document is untrusted.

    Returns:
        The identifier text unchanged, or `_DROPPED`. Tests for the prefix vocabulary and both
        bodies come from `roleward.engine.contracts.ids`, so prose, a temporary model identifier
        and any credential-shaped string fail here even under an identifier key.
    """
    if not isinstance(value, str) or _IDENTIFIER_REGEX.fullmatch(value) is None:
        return _DROPPED
    return value


def _hash_value(value: object) -> object:
    """Keep a value only when it is a lowercase hexadecimal SHA-256.

    Args:
        value: Candidate hash, typed `object` because the document is untrusted.

    Returns:
        The hash text unchanged, or `_DROPPED`; a payload excerpt under a hash key is dropped.
    """
    if not isinstance(value, str) or _HASH_REGEX.fullmatch(value) is None:
        return _DROPPED
    return value


def _closed_value[VocabularyT: StrEnum](value: object, vocabulary: type[VocabularyT]) -> object:
    """Keep a value only when it is a member of one closed vocabulary.

    Args:
        value: Candidate code, status or milestone, typed `object` because the document is
            untrusted.
        vocabulary: `StrEnum` class whose members the value must belong to.

    Returns:
        The member's plain string value, so the result is JSON-shaped, or `_DROPPED`. Membership is
        the check: a free-form code string is not a code this repository defines.
    """
    if not isinstance(value, str):
        return _DROPPED
    try:
        return vocabulary(value).value
    except ValueError:
        return _DROPPED


def _count_value(value: object) -> object:
    """Keep a value only when it is a non-negative integer that is not a boolean.

    Args:
        value: Candidate version, sequence number, count or duration.

    Returns:
        The integer unchanged, or `_DROPPED`. `bool` is an `int` subclass and would read as a
        version, so it is excluded explicitly.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return _DROPPED
    return value


def _timing_value(value: object) -> object:
    """Keep a value only when it is a timezone-aware instant, normalised to UTC ISO-8601 text.

    Args:
        value: Candidate timestamp, as aware `datetime` or ISO-8601 text.

    Returns:
        The instant in UTC as ISO-8601 text, or `_DROPPED`. A naive instant is dropped: without an
        offset it could mean two different moments on two machines.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return _DROPPED
    else:
        return _DROPPED
    if parsed.utcoffset() is None:
        return _DROPPED
    return parsed.astimezone(UTC).isoformat()


def _container_value(value: object) -> object:
    """Recurse into a nested mapping, dataclass or list; drop every other value.

    Args:
        value: Value under a key the policy does not allowlist directly, such as `trace`, `payload`
            or `result`.

    Returns:
        The redacted mapping or list when it keeps at least one field, `_DROPPED` otherwise. A
        scalar under an unknown key never survives, so a wrapper key cannot smuggle text, while a
        nested identifier still does.
    """
    mapping = _as_mapping(value)
    if mapping is not None:
        redacted = _redact_document(mapping)
        return redacted if redacted else _DROPPED
    if isinstance(value, (list, tuple)):
        items = [
            kept
            for item in cast(Sequence[object], value)
            if (kept := _container_value(item)) is not _DROPPED
        ]
        return items if items else _DROPPED
    return _DROPPED
