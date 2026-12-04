"""Operation envelope models shared by the engine and the HTTP layer.

Engine Spec section 4.1 and plan section 8 define one envelope for every operation: operation name,
run identifier, closed status, typed result, warnings, references and actual usage. The models are
immutable and reject unknown fields, so an adapter cannot smuggle extra keys into a response.

Usage is always present. A provider that reports nothing is recorded as `unknown=True` with
`cost=None`, never as zero (Engine Spec section 4.4; plan section 7). The result payload is opaque
to the envelope because each operation validates it with its own strict model first; it is typed as
a JSON object so no untyped value crosses the boundary.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from pydantic import Field, JsonValue, StringConstraints

from .base import StrictModel
from .enums import OperationStatus
from .ids import EvidenceId, InstanceId, RunId, SourceId

#: Operation-specific result payload, already validated by the operation's own strict model.
type OperationPayload = dict[str, JsonValue]

#: Monotonic record version assigned by a commit; versions are positive integers.
type RecordVersion = Annotated[int, Field(ge=1)]


class Usage(StrictModel):
    """Provider usage actually reported for one operation.

    Attributes:
        input_tokens: Prompt tokens the provider reported, or `None` when it reported none.
        output_tokens: Completion tokens the provider reported, or `None` when it reported none.
        cost: Provider-reported cost as a non-negative decimal amount, or `None` when unreported.
        unknown: True when at least one usage figure was not reported. Callers must treat the
            missing figures as unknown, never as zero.
    """

    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cost: Decimal | None = Field(default=None, ge=0)
    unknown: bool


class Warning(StrictModel):
    """One non-fatal warning attached to an operation result.

    The fields mirror the safe part of the error model (D-06, plan section 17.3): a stable code and
    a message safe to show a learner. Payload text, prompts, source excerpts, provider detail and
    another actor's identifiers never belong here. `code` stays a plain string because no
    specification defines a closed warning catalogue yet; freezing an invented one would be worse
    than leaving it open.

    Attributes:
        code: Machine-readable warning code chosen by the emitting operation.
        message: Safe human-readable text containing no secrets and no other actor's content.
    """

    code: Annotated[str, StringConstraints(min_length=1)]
    message: Annotated[str, StringConstraints(min_length=1)]


class CommitReceipt(StrictModel):
    """Receipt for one atomically committed change set.

    Attributes:
        commit_id: Application-assigned identifier of the commit. D-04 fixes no grammar for it, so
            it stays an opaque non-empty string rather than an invented identifier type.
        record_versions: New monotonic version per committed scoped record, keyed by instance
            record ID; canonical shared records carry graph versions instead.
    """

    commit_id: Annotated[str, StringConstraints(min_length=1)]
    record_versions: dict[InstanceId, RecordVersion]


class OperationRefs(StrictModel):
    """Identifiers an operation result points back to.

    Attributes:
        source_ids: Source snapshot IDs the result was derived from, in citation order.
        evidence_ids: Evidence IDs the result supports or relies on.
        commit: Commit receipt when the operation wrote authoritative state, otherwise `None`.
    """

    source_ids: tuple[SourceId, ...]
    evidence_ids: tuple[EvidenceId, ...]
    commit: CommitReceipt | None


class OperationResult(StrictModel):
    """The single envelope every engine operation returns (Engine Spec section 4.1).

    Attributes:
        operation: Registered operation name, for example `describe_contracts`.
        run_id: Operation run identifier (`run:<uuid7>`) correlating logs, usage and commits.
        status: Closed operation status; only `complete` and `partial` carry a real result.
        result: Operation-specific payload already validated by its own strict model, or `None`
            when the operation produced no result.
        warnings: Non-fatal warnings in emission order; empty when none applied.
        refs: Source, evidence and commit references.
        usage: Actual provider usage, with `unknown=True` when nothing was reported.
    """

    operation: Annotated[str, StringConstraints(min_length=1)]
    run_id: RunId
    status: OperationStatus
    result: OperationPayload | None
    warnings: tuple[Warning, ...]
    refs: OperationRefs
    usage: Usage
