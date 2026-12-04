"""Trace redaction and error payloads: identifiers and hashes survive, content never does (T22).

Each test proves one part of C5's contract (plan section 12, ADR-004 "D-06 — error model" and
"Versioning, idempotency and isolation"):

* a poisoned trace keeps only D-04 identifiers, SHA-256 hashes, closed-vocabulary codes, numeric
  versions and timezone-aware timings, and loses a candidate CV line, a prompt, a source excerpt, a
  credential-shaped string and another actor's identifier;
* an allowlisted key that carries text loses the field, so a payload cannot rename a CV line
  `record_id` and survive;
* a credential-shaped value cannot survive *any* allowlisted key, because every key also demands a
  value kind;
* redaction recurses into nested mappings and lists, and a bare scalar is a caller defect;
* an operation-run provenance and a journal event redact field by field with no payload text;
* a typed failure's serialised payload holds no payload, prompt, source, credential or foreign-actor
  text for the validation, not-found, conflict and provider families, and an internal defect exposes
  no error payload at all;
* the D-06 allowlist is enforced at construction: a text-carrying detail key, a nested usage prompt
  and a non-count value are each a `ValueError`, never a client-visible failure.

This module exercises the engine's policy without a database. The cross-actor flows that *raise*
these failures — and the identical not-found payload a foreign identifier and an unknown one produce
— live in `tests/invariants/test_scope_isolation.py`, because scope filtering is what keeps a
foreign identifier out of a trace in the first place; redaction removes content, not rows.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final, cast

import pytest

from roleward.adapters.persistence.sqlite.commit import IdempotencyConflictFailure, OperationRun
from roleward.adapters.persistence.sqlite.guard import GatewayInsideTransactionError
from roleward.adapters.persistence.sqlite.journal import AppendOutsideTransactionError, JournalEvent
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.ports.store import ConflictFailure, InvalidDocumentFailure, NotFoundFailure
from roleward.engine.runtime.errors import (
    D06_ERROR_DETAIL_KEYS,
    NOT_FOUND_MESSAGE,
    ErrorDetails,
    ProviderFailure,
    RolewardError,
)
from roleward.engine.runtime.projection import JourneyMilestone
from roleward.engine.runtime.redaction import (
    KEPT_TRACE_KEYS,
    REDACTION_POLICY_VERSION,
    redact_trace,
)

#: The actor whose trace is redacted, and the other actor whose identifier must never appear in it.
CALLER_OWNER = "owner:b"
FOREIGN_OWNER = "owner:a"

#: A record the caller may see and a record another actor holds: only the first may be named.
CALLER_RECORD = "profile:0190f3a0-0000-7000-8000-0000000000b2"
FOREIGN_RECORD = "profile:0190f3a0-0000-7000-8000-0000000000a2"

#: Correlation identifiers of the trace, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-0000000000b1"
PLAN_ID = "plan:0190f3a0-0000-7000-8000-000000000042"
SOURCE_ID = "source:0190f3a0-0000-7000-8000-000000000009"
EVENT_ID = "event:0190f3a0-0000-7000-8000-000000000003"
RUN_ID = "run:0190f3a0-0000-7000-8000-000000000005"

#: Lowercase hexadecimal SHA-256, the only hash spelling the policy keeps.
CONTENT_HASH = "9f2c4b1a5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708"

#: Fixed instants: no test reads the wall clock, so a rerun cannot change a redacted document.
OCCURRED_AT = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
FINISHED_AT = datetime(2026, 12, 4, 9, 29, 58, tzinfo=UTC)

#: The content the policy must remove, one shape per way untrusted text arrives.
CV_LINE = "Senior Consultant at Northwind; led the payments migration for 40 engineers."
PROMPT = "You are a ruthless interviewer. Grade the attached candidate transcript."
SOURCE_EXCERPT = "Well-architected systems tolerate partial failure; see the reliability chapter."
CREDENTIAL = "sk-live-51H8xQ2eZvKYlo2C9f3d4e5a6b7c8d9e"
BEARER_TOKEN = "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.cGl5bG9hZA.c2ln"

#: Content that must never survive redaction or appear in a serialised error payload.
#:
#: Identifiers are deliberately not here: a D-04 identifier is a correlation value, not content, and
#: redaction keeps it whatever actor it belongs to. Keeping another actor's *row* out of a trace is
#: the scope-filtered read's job (ADR-004), not the redactor's.
CONTENT_FRAGMENTS: Final[tuple[str, ...]] = (
    CV_LINE,
    PROMPT,
    SOURCE_EXCERPT,
    CREDENTIAL,
    BEARER_TOKEN,
)

#: Safe message a typed failure may carry; prose, but engine-authored and content-free.
SAFE_MESSAGE = "The operation input does not satisfy its contract."

#: The one poisoned document every trace assertion starts from.
POISONED_TRACE: Final[Mapping[str, object]] = {
    "record_id": CV_LINE,
    "event_id": EVENT_ID,
    "run_id": CREDENTIAL,
    "owner_id": FOREIGN_OWNER,
    "content_hash": CONTENT_HASH,
    "version": 3,
    "status": "complete",
    "code": "NOT_FOUND",
    "event_type": "plan_approved",
    "occurred_at": "2026-12-04T10:30:00+01:00",
    "cv_line": CV_LINE,
    "prompt": PROMPT,
    "source_excerpt": SOURCE_EXCERPT,
    "authorization": BEARER_TOKEN,
    "nested": {
        "plan_id": PLAN_ID,
        "excerpt": SOURCE_EXCERPT,
        "version": "two years of experience",
        "record_id": CV_LINE,
        "occurred_at": "yesterday morning",
    },
    "references": [
        {"record_id": PLAN_ID, "quote": SOURCE_EXCERPT},
        {"source_id": SOURCE_ID, "title": CV_LINE},
    ],
    "usage": {
        "input_tokens": 120,
        "output_tokens": 80,
        "cost": 3,
        "unknown": False,
        "prompt": PROMPT,
    },
}

#: The whole document the poisoned trace is allowed to keep, after normalising the timing to UTC.
EXPECTED_REDACTED_TRACE: Final[dict[str, object]] = {
    "event_id": EVENT_ID,
    "content_hash": CONTENT_HASH,
    "version": 3,
    "status": "complete",
    "code": "NOT_FOUND",
    "event_type": "plan_approved",
    "occurred_at": OCCURRED_AT.isoformat(),
    "nested": {"plan_id": PLAN_ID},
    "references": [{"record_id": PLAN_ID}, {"source_id": SOURCE_ID}],
    "usage": {"input_tokens": 120, "output_tokens": 80, "cost": 3},
}


def _error_payload(error: RolewardError) -> dict[str, object]:
    """Reduce one typed failure to the payload a caller or the API could observe.

    Args:
        error: Failure raised by the engine or an adapter.

    Returns:
        The closed code, safe message, details and retryability, as a JSON-shaped mapping. Comparing
        this mapping for two failures is what proves they are indistinguishable.
    """
    return {
        "code": error.code.value,
        "message": error.message,
        "details": dict(error.details),
        "retryable": error.retryable,
    }


def _serialised_payload(error: RolewardError) -> str:
    """Render one failure payload as stable text, for a whole-payload comparison.

    Args:
        error: Failure to render.

    Returns:
        The payload's canonical JSON text: keys sorted and no insignificant whitespace, so two
        payloads are equal only when every code, message, detail and flag is equal.
    """
    return json.dumps(_error_payload(error), sort_keys=True, separators=(",", ":"))


def _leaves(value: object) -> list[object]:
    """Collect every scalar leaf of a JSON-shaped value.

    Args:
        value: Redacted document or nested part of one.

    Returns:
        The scalar leaves in document order, so a test can assert no serialised leaf holds content.
    """
    if isinstance(value, Mapping):
        mapping = cast(Mapping[object, object], value)
        return [leaf for item in mapping.values() for leaf in _leaves(item)]
    if isinstance(value, list):
        return [leaf for item in cast(list[object], value) for leaf in _leaves(item)]
    return [value]


def _assert_no_content(document: object) -> None:
    """Fail if a redacted document or a serialised error carries any content fragment.

    Args:
        document: Redacted structure or failure payload to inspect.

    Raises:
        AssertionError: If a fragment appears in the canonical JSON text of the document.
    """
    text = json.dumps(document, sort_keys=True)
    for fragment in CONTENT_FRAGMENTS:
        assert fragment not in text, f"redaction kept {fragment!r}"


def _scalar_field_names(document: Mapping[str, object]) -> set[str]:
    """Collect every field name that holds a scalar anywhere in a redacted document.

    Args:
        document: Redacted document or nested mapping inside one.

    Returns:
        The scalar field names, so a test can prove each kept field is on the allowlist. Container
        keys such as `usage` are not fields of their own; the counts inside them are.
    """
    names: set[str] = set()
    for key, value in document.items():
        if isinstance(value, Mapping):
            names |= _scalar_field_names(cast(Mapping[str, object], value))
        elif isinstance(value, list):
            for item in cast(list[object], value):
                if isinstance(item, Mapping):
                    names |= _scalar_field_names(cast(Mapping[str, object], item))
        else:
            names.add(key)
    return names


def test_the_redacted_trace_keeps_only_identifiers_hashes_codes_versions_and_timings() -> None:
    """T22 redaction: the poisoned trace redacts to exactly the identifiers, hashes and numbers."""
    redacted = redact_trace(POISONED_TRACE)

    assert redacted == EXPECTED_REDACTED_TRACE
    assert _scalar_field_names(redacted) <= KEPT_TRACE_KEYS
    _assert_no_content(redacted)
    assert FOREIGN_OWNER not in json.dumps(redacted)
    assert redact_trace(redacted) == redacted
    assert REDACTION_POLICY_VERSION == 1
    assert all(" " not in leaf for leaf in _leaves(redacted) if isinstance(leaf, str))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        # Each value is the kind a different allowlisted key would demand, placed under this one.
        ("record_id", CV_LINE),
        ("record_id", PROMPT),
        ("event_id", SOURCE_EXCERPT),
        ("run_id", CREDENTIAL),
        ("content_hash", CV_LINE),
        ("content_hash", CREDENTIAL),
        ("version", "two years of experience"),
        ("version", True),
        ("version", -1),
        ("occurred_at", "yesterday morning"),
        ("occurred_at", "2026-12-04T09:30:00"),
        ("status", "CV"),
        ("code", "NOT_A_CODE"),
        ("event_type", PROMPT),
    ],
)
def test_an_allowlisted_key_carrying_text_is_dropped(key: str, value: object) -> None:
    """T22 redaction: an allowlisted key keeps a field only when its value proves the key's kind."""
    assert redact_trace({key: value}) == {}
    _assert_no_content(redact_trace({key: value}))


def test_a_credential_shaped_value_cannot_survive_any_allowed_key() -> None:
    """T22 redaction: every allowlisted key demands a kind a credential cannot take."""
    survivors = {key: redact_trace({key: CREDENTIAL}) for key in sorted(KEPT_TRACE_KEYS)}

    assert [key for key, redacted in survivors.items() if redacted] == []
    assert KEPT_TRACE_KEYS, "the allowlist must not be empty, or this test would prove nothing"


def test_free_text_labels_and_the_principal_identifier_are_not_trace_fields() -> None:
    """T22 redaction: labels and principal identifiers are dropped; the run stays correlatable."""
    labels: Mapping[str, object] = {
        "owner_id": FOREIGN_OWNER,
        "operation": "describe_contracts",
        "prompt_version": "prompt-v1",
        "policy_version": "policy-v1",
        "model": "scripted-gateway-v1",
        "trace_ref": CREDENTIAL,
        "aggregate_type": "plan",
        "aggregate_id": PLAN_ID,
        "event_ids": [EVENT_ID],
    }

    assert redact_trace(labels) == {}
    assert FOREIGN_OWNER not in json.dumps(redact_trace(labels))
    # The same document keeps the run, so a trace-correlated operation is still identifiable.
    assert redact_trace({**labels, "run_id": RUN_ID}) == {"run_id": RUN_ID}


def test_redaction_recurses_into_nested_documents_and_lists() -> None:
    """T22 redaction: recursion is over containers, never over scalars without a key.

    An identifier survives whatever actor it belongs to. Redaction removes content; the
    scope-filtered read is what decides whether the caller may see the row at all.
    """
    document: Mapping[str, object] = {
        "trace": {
            "run_id": RUN_ID,
            "prompt": PROMPT,
            "result": {"plan_id": PLAN_ID, "excerpt": SOURCE_EXCERPT},
            "empty": {"prompt": PROMPT},
        },
        "revisions": [
            {"record_id": CALLER_RECORD, "note": CV_LINE},
            {"record_id": FOREIGN_RECORD, "note": PROMPT},
            {"note": CV_LINE},
        ],
        "event_ids": [EVENT_ID],
        "scalar_text": CV_LINE,
    }

    redacted = redact_trace(document)

    assert redacted == {
        "trace": {"run_id": RUN_ID, "result": {"plan_id": PLAN_ID}},
        "revisions": [{"record_id": CALLER_RECORD}, {"record_id": FOREIGN_RECORD}],
    }
    _assert_no_content(redacted)


def test_an_operation_run_record_is_redacted_field_by_field() -> None:
    """T22 redaction: an operation-run provenance keeps identifiers, timings and usage counts."""
    run = OperationRun(
        run_id=RUN_ID,
        operation="describe_contracts",
        started_at=OCCURRED_AT,
        finished_at=FINISHED_AT,
        duration_ms=2000,
        prompt_version=PROMPT,
        model=CV_LINE,
        policy_version=CREDENTIAL,
        usage={"input_tokens": 120, "output_tokens": 80},
        trace_ref=BEARER_TOKEN,
    )

    redacted = redact_trace(run)

    assert redacted == {
        "run_id": RUN_ID,
        "started_at": OCCURRED_AT.isoformat(),
        "finished_at": FINISHED_AT.isoformat(),
        "duration_ms": 2000,
        "usage": {"input_tokens": 120, "output_tokens": 80},
    }
    _assert_no_content(redacted)


def test_a_journal_event_record_is_redacted_field_by_field() -> None:
    """T22 redaction: a journal event keeps sequence, identifiers and version, never text."""
    event = JournalEvent(
        event_seq=4,
        event_id=EVENT_ID,
        owner_id=FOREIGN_OWNER,
        journey_id=JOURNEY_ID,
        event_type=JourneyMilestone.PLAN_APPROVED,
        aggregate_type="plan",
        aggregate_id=PLAN_ID,
        aggregate_version=1,
        operation_run_id=RUN_ID,
        payload={"plan_id": PLAN_ID, "excerpt": SOURCE_EXCERPT, "prompt": PROMPT},
        occurred_at=OCCURRED_AT,
    )

    redacted = redact_trace(event)

    assert redacted == {
        "event_seq": 4,
        "event_id": EVENT_ID,
        "journey_id": JOURNEY_ID,
        "event_type": "plan_approved",
        "aggregate_version": 1,
        "operation_run_id": RUN_ID,
        "payload": {"plan_id": PLAN_ID},
        "occurred_at": OCCURRED_AT.isoformat(),
    }
    _assert_no_content(redacted)


def test_redact_trace_refuses_a_bare_scalar() -> None:
    """T22 redaction: a scalar is not a trace document, so the caller defect is reported."""
    with pytest.raises(TypeError):
        redact_trace(CV_LINE)


@pytest.mark.parametrize(
    "error",
    [
        InvalidDocumentFailure(
            "the stored payload no longer matches its contract model",
            record_id=CALLER_RECORD,
            field="payload",
        ),
        NotFoundFailure(),
        ConflictFailure(expected_version=1, actual_version=2),
        IdempotencyConflictFailure(operation="describe_contracts"),
        ProviderFailure(
            ErrorCode.INVALID_MODEL_OUTPUT,
            "The model output did not satisfy the required contract after one repair.",
            details={"operation": "describe_contracts"},
        ),
    ],
    ids=["validation", "not-found", "conflict", "idempotency-conflict", "provider"],
)
def test_a_failure_payload_carries_no_payload_prompt_source_or_credential_text(
    error: RolewardError,
) -> None:
    """T22 errors: every family serialises to codes, identifiers and counts with no content."""
    payload = _error_payload(error)

    assert set(error.details) <= D06_ERROR_DETAIL_KEYS
    assert set(payload) == {"code", "message", "details", "retryable"}
    assert isinstance(payload["retryable"], bool)
    _assert_no_content(payload)
    assert FOREIGN_OWNER not in _serialised_payload(error)
    assert FOREIGN_RECORD not in _serialised_payload(error)
    # Details hold identifiers, versions and the structured usage record; prose has no detail key.
    for key, value in error.details.items():
        assert key in D06_ERROR_DETAIL_KEYS
        if isinstance(value, str):
            assert " " not in value, f"the {key!r} detail carries prose"
        if isinstance(value, Mapping):
            assert dict(cast(Mapping[str, object], value)) in (
                {},
                {"input_tokens": 120, "output_tokens": 80},
            )


def test_a_not_found_failure_cannot_carry_a_detail() -> None:
    """T22 errors: the no-oracle rule makes every not-found failure carry no detail at all."""
    error = NotFoundFailure()

    assert _error_payload(error) == {
        "code": "NOT_FOUND",
        "message": NOT_FOUND_MESSAGE,
        "details": {},
        "retryable": False,
    }
    with pytest.raises(TypeError):
        cast(Any, NotFoundFailure)(record_id=FOREIGN_RECORD)


@pytest.mark.parametrize(
    "details",
    [
        {"cv_line": CV_LINE},
        {"prompt": PROMPT},
        {"source_excerpt": SOURCE_EXCERPT},
        {"authorization": BEARER_TOKEN},
        {"owner_id": FOREIGN_OWNER},
        {"payload": {"plan_id": PLAN_ID}},
    ],
)
def test_a_failure_refuses_a_detail_key_outside_the_allowlist(
    details: Mapping[str, object],
) -> None:
    """T22 errors: a raising site cannot attach payload text through a non-allowlisted key."""
    with pytest.raises(ValueError):
        RolewardError(ErrorCode.INVALID_DOCUMENT, SAFE_MESSAGE, details=cast(ErrorDetails, details))


@pytest.mark.parametrize(
    "usage",
    [
        {"prompt": PROMPT},
        {"input_tokens": {"nested": 1}},
        {"input_tokens": -1},
        {"input_tokens": True, "prompt": CV_LINE},
    ],
)
def test_a_usage_detail_refuses_text_and_nesting(usage: Mapping[str, object]) -> None:
    """T22 errors: the structured usage detail holds counts only, one flat level, never text."""
    with pytest.raises(ValueError):
        RolewardError(
            ErrorCode.BUDGET_EXCEEDED,
            SAFE_MESSAGE,
            details=cast(ErrorDetails, {"usage": usage}),
        )


@pytest.mark.parametrize("value", [True, 1.5, None, [1, 2], {"nested": "text"}])
def test_a_scalar_detail_must_be_an_identifier_or_a_count(value: object) -> None:
    """T22 errors: a detail value is text or an integer; nothing else can become one."""
    with pytest.raises(ValueError):
        RolewardError(
            ErrorCode.INVALID_DOCUMENT,
            SAFE_MESSAGE,
            details=cast(ErrorDetails, {"field": value}),
        )


@pytest.mark.parametrize(
    "defect",
    [
        AppendOutsideTransactionError(),
        GatewayInsideTransactionError(),
        RuntimeError(f"{CV_LINE} {CREDENTIAL} {FOREIGN_OWNER}"),
    ],
    ids=["append-guard", "transaction-guard", "unexpected"],
)
def test_an_internal_defect_carries_no_error_payload(defect: Exception) -> None:
    """T22 errors: a defect is not a typed failure, so it exposes no code, details or retry flag.

    `INTERNAL` is the transport's code for an unhandled failure (D-06, plan section 6.6): the API
    maps it to HTTP 500, while the engine never raises it. An unexpected exception therefore reaches
    the transport as a plain `Exception`, and this test fixes the part C5 can prove: a defect has no
    code, no `details` mapping and no retry flag through which content or a coded outcome could be
    serialised, and `INTERNAL` exists for the transport to use rather than as a family the engine
    raises on its defect path.
    """
    assert not isinstance(defect, RolewardError)
    assert not hasattr(defect, "details")
    assert not hasattr(defect, "code")
    assert not hasattr(defect, "retryable")
    assert ErrorCode.INTERNAL.value == "INTERNAL"
