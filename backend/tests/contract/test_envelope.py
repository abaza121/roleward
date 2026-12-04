"""Envelope contract tests: construction, round-trip, strictness and honest usage.

The envelope is the one shape every operation returns (Engine Spec section 4.1, plan section 8).
These tests prove it round-trips through JSON without losing types, rejects unknown fields, stays
frozen, requires every section, and never reports missing provider usage as zero.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.envelope import (
    CommitReceipt,
    OperationRefs,
    OperationResult,
    Usage,
    Warning,
)

#: Identifiers used by the synthetic envelope fixtures; all are valid D-04 values.
RUN_ID = "run:0190f3a0-2222-7000-8000-abcdefabcdef"
SOURCE_ID = "source:0190f3a0-3333-7000-8000-abcdefabcdef"
EVIDENCE_ID = "evidence:0190f3a0-4444-7000-8000-abcdefabcdef"
JOURNEY_ID = "journey:0190f3a0-5555-7000-8000-abcdefabcdef"


def _complete_envelope() -> OperationResult:
    """Build one fully populated synthetic envelope for the round-trip tests.

    Returns:
        A complete envelope carrying a warning, both reference kinds, a commit receipt and
        reported usage with a decimal cost.
    """
    return OperationResult(
        operation="describe_contracts",
        run_id=RUN_ID,
        status=OperationStatus.COMPLETE,
        result={"contracts": 13, "schema_version": 1},
        warnings=(
            Warning(code="CONTRACT_GAP", message="Synthetic warning used by the envelope test."),
        ),
        refs=OperationRefs(
            source_ids=(SOURCE_ID,),
            evidence_ids=(EVIDENCE_ID,),
            commit=CommitReceipt(
                commit_id="commit-fixture-0001",
                record_versions={JOURNEY_ID: 1},
            ),
        ),
        usage=Usage(
            input_tokens=120,
            output_tokens=30,
            cost=Decimal("0.0042"),
            unknown=False,
        ),
    )


def test_complete_envelope_round_trips_through_json() -> None:
    """Dumping and re-validating a complete envelope preserves every value and type."""
    original = _complete_envelope()
    restored = OperationResult.model_validate_json(original.model_dump_json())

    assert restored == original
    assert restored.schema_version == 1
    assert restored.status is OperationStatus.COMPLETE
    assert restored.refs.source_ids == (SOURCE_ID,)
    assert restored.refs.commit is not None
    assert restored.refs.commit.record_versions == {JOURNEY_ID: 1}
    assert restored.usage.cost == Decimal("0.0042")


def test_envelope_rejects_unknown_fields() -> None:
    """An adapter cannot smuggle an undefined key into a response."""
    payload: dict[str, object] = _complete_envelope().model_dump(mode="python")
    payload["debug"] = "not part of the contract"
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        OperationResult.model_validate(payload)


def test_envelope_is_frozen() -> None:
    """A constructed envelope cannot be mutated."""
    envelope = _complete_envelope()
    with pytest.raises(ValidationError, match="frozen"):
        envelope.operation = "other_operation"


def test_envelope_requires_every_section() -> None:
    """The envelope has no optional sections: usage, references and status are always present."""
    payload: dict[str, object] = _complete_envelope().model_dump(mode="python")
    del payload["usage"]
    with pytest.raises(ValidationError):
        OperationResult.model_validate(payload)


def test_unknown_usage_is_null_not_zero() -> None:
    """Missing usage is recorded as unknown with null figures, never as zero (plan section 7)."""
    usage = Usage(unknown=True)
    assert usage.input_tokens is None
    assert usage.output_tokens is None
    assert usage.cost is None
    assert '"unknown":true' in usage.model_dump_json()
    assert '"cost":null' in usage.model_dump_json()


def test_usage_rejects_negative_figures() -> None:
    """Tokens and cost are non-negative; a negative report is a contract violation."""
    with pytest.raises(ValidationError):
        Usage(input_tokens=-1, output_tokens=None, cost=None, unknown=True)
    with pytest.raises(ValidationError):
        Usage(input_tokens=None, output_tokens=None, cost=Decimal("-0.01"), unknown=False)


def test_commit_receipt_rejects_invalid_keys_and_versions() -> None:
    """Receipt keys are instance record IDs and committed versions are positive."""
    with pytest.raises(ValidationError):
        CommitReceipt(commit_id="commit-fixture-0001", record_versions={"skill:api": 1})
    with pytest.raises(ValidationError):
        CommitReceipt(commit_id="commit-fixture-0001", record_versions={JOURNEY_ID: 0})


def test_warning_requires_safe_non_empty_text() -> None:
    """A warning always carries a code and a message, both non-empty."""
    with pytest.raises(ValidationError):
        Warning(code="", message="Synthetic warning.")
    with pytest.raises(ValidationError):
        Warning(code="CONTRACT_GAP", message="")


def test_operation_status_must_be_a_known_value() -> None:
    """The status field is the closed `OperationStatus` vocabulary, not free text."""
    with pytest.raises(ValidationError):
        OperationResult.model_validate(
            {
                "operation": "describe_contracts",
                "run_id": RUN_ID,
                "status": "succeeded",
                "result": None,
                "warnings": (),
                "refs": {"source_ids": (), "evidence_ids": (), "commit": None},
                "usage": {"unknown": True},
            }
        )
