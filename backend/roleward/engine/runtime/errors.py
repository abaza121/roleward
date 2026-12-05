"""The engine's D-06 error model: one closed code, six families, allowlisted details.

D-06 (plan section 17.3, ADR-004) fixes three rules that this module implements once for the whole
engine:

* **Typed, not textual.** `ErrorCode` from `roleward.engine.contracts.enums` is the wire
  vocabulary; `RolewardError` carries it as a field, so no raising site and no catching site spells
  a code as a string.
* **Families, not a code comparison.** Six thin subclasses — `ValidationFailure`, `NotFoundFailure`,
  `PermissionFailure`, `ConflictFailure`, `ProviderFailure`, `BudgetFailure` — let a caller catch a
  class instead of comparing `code` values. They add no behaviour beyond their documented code set
  and, for `NotFoundFailure`, a constructor that cannot carry details.
* **Safe by construction.** `details` accepts only the D-06 allowlist: `field`, `record_id`,
  `operation`, `expected_version`, `actual_version`, `limit`, `retry_after_seconds` and `usage`.
  A key outside it, an empty message or a negative count is a programmer error and raises
  `ValueError`, never a learner-facing failure. Payload text, prompts, source excerpts, provider
  secrets and another actor's identifiers therefore cannot reach a client or a log through an error.

The engine does not know HTTP status codes. `CODE_TO_STATUS` is F1's single mapping from a code to a
status and lives in the API, not here; a test asserts this module exposes no such table, so the
transport stays replaceable and the mapping stays exhaustive in one place.

This module imports only the standard library and `roleward.engine.contracts`, so the error model is
usable from the engine, a port, an adapter or the API without dragging in a transport or a database.
The one exception in the repository is `NotFoundFailure`'s *shape*: the no-existence-oracle rule
(D-06, ADR-004) makes every not-found failure identical, so its constructor takes no arguments at
all.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import ClassVar, Final, cast

from roleward.engine.contracts.enums import ErrorCode

#: Detail keys an error may carry, exactly as D-06 and ADR-004 list them.
#:
#: The allowlist is the redaction boundary: every permitted key holds an engine-chosen identifier, a
#: version number, a count or a usage record, so an error can be logged and rendered without risking
#: prompt, payload, provider or other-actor text. `usage` is the one structured key; it holds the
#: reported usage figures and their `unknown` flag, never the prompt they belong to.
D06_ERROR_DETAIL_KEYS: Final[frozenset[str]] = frozenset(
    {
        "field",
        "record_id",
        "operation",
        "expected_version",
        "actual_version",
        "limit",
        "retry_after_seconds",
        "usage",
    }
)

#: Safe text every not-found failure carries. It names no identifier and no record type, so a record
#: outside the caller's scope and a record that does not exist are indistinguishable (D-06).
NOT_FOUND_MESSAGE: Final[str] = "The requested record is not available."

#: Safe text a stale-version failure carries by default; the versions travel in `details` instead.
STALE_VERSION_MESSAGE: Final[str] = (
    "The record changed since it was read; reload the current version and retry."
)

#: Field names the structured `usage` detail may carry.
#:
#: The detail holds the figures of the envelope's `Usage` model and nothing else, so a nested key
#: can never become a hiding place for prompt text or a provider message.
USAGE_DETAIL_KEYS: Final[frozenset[str]] = frozenset(
    {"input_tokens", "output_tokens", "cost", "unknown"}
)

#: One allowlisted detail value.
#:
#: Scalars are identifiers, versions and counts; the mapping form exists only for `usage`, whose
#: figures may be `None` when the provider reported nothing and whose `unknown` flag is a boolean.
#: A boolean is rejected at the top level because a boolean where an identifier or a count belongs
#: is almost certainly a defect, while inside `usage` it is the documented shape.
type ErrorDetailValue = str | int | Mapping[str, str | int | bool | None]

#: The immutable detail mapping an error exposes.
type ErrorDetails = Mapping[str, ErrorDetailValue]


def _checked_details(
    details: Mapping[str, object], allowlist: frozenset[str]
) -> dict[str, ErrorDetailValue]:
    """Validate error details against an allowlist and the scalar rules D-06 fixes.

    Args:
        details: Candidate facts gathered by a raising site, typed `object` because this function
            is the boundary that proves each value is a permitted scalar.
        allowlist: Key set this error class may carry; `D06_ERROR_DETAIL_KEYS` unless a subclass
            narrows it further.

    Returns:
        A plain mutable copy of the validated details, for `MappingProxyType` to wrap.

    Raises:
        ValueError: If a key is not in `allowlist`, a value is a boolean or a type no error detail
            may hold, or an integer is negative. Every case is a defect at the raising site, not a
            domain outcome, so it is reported as a programmer error rather than as a failure a
            learner could see.
    """
    checked: dict[str, ErrorDetailValue] = {}
    for key, value in details.items():
        if key not in allowlist:
            raise ValueError(f"error detail {key!r} is not allowlisted")
        # `bool` is an `int` subclass; a boolean in detail position is almost certainly a mistake.
        if isinstance(value, bool) or not isinstance(value, (str, int, Mapping)):
            raise ValueError(f"error detail {key!r} must be a string, an integer or a mapping")
        if isinstance(value, int) and value < 0:
            raise ValueError(f"error detail {key!r} must not be negative")
        if isinstance(value, Mapping):
            # The narrowing copy gives the loop variables a type: a bare `Mapping` hit here is
            # `Mapping[Unknown, Unknown]`, which neither strict checker accepts as input.
            checked[key] = _checked_usage(cast(Mapping[object, object], value))
            continue
        checked[key] = value
    return checked


def _checked_usage(value: Mapping[object, object]) -> dict[str, str | int | bool | None]:
    """Validate the structured `usage` detail: one flat level of scalars, nothing nested.

    Args:
        value: Candidate usage record, for example `{"input_tokens": 120, "unknown": False}`,
            typed `object` on both sides because this function is the boundary that narrows it.

    Returns:
        A plain dictionary of the same entries, so the wrapped detail is not a caller-owned object.

    Raises:
        ValueError: If a key is not text, a value is not text, an integer, a boolean or `None`, or
            an integer is negative. Nesting is refused: a usage record has one flat shape, and
            anything deeper could smuggle free-form content past the redaction boundary.
    """
    checked: dict[str, str | int | bool | None] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            raise ValueError("usage detail keys must be strings")
        if key not in USAGE_DETAIL_KEYS:
            raise ValueError(f"usage detail {key!r} is not allowlisted")
        if item is not None and not isinstance(item, (str, int, bool)):
            raise ValueError(
                f"usage detail {key!r} must be a string, an integer, a boolean or None"
            )
        if isinstance(item, int) and not isinstance(item, bool) and item < 0:
            raise ValueError(f"usage detail {key!r} must not be negative")
        checked[key] = item
    return checked


class RolewardError(Exception):
    """Base of every typed engine failure: a closed code, safe text, allowlisted details.

    D-06 keeps domain control flow out of the built-ins: a `ValueError`, `KeyError` or
    `AssertionError` escaping an operation is a bug, while a `RolewardError` is a documented outcome
    the API can map to a status and a learner-safe message. Any code may be raised with the base
    class, while the six family subclasses exist so callers can catch a class instead of comparing
    `code` values.

    Attributes:
        code: Closed error code from `ErrorCode`; the one value the API maps to a status.
        message: Safe human-readable summary containing no payload, prompt, provider or other-actor
            text. It is also `str(error)`.
        details: Immutable mapping whose keys are all in the class's `detail_keys` allowlist.
        retryable: Whether the caller may retry the same request unchanged. Inherited from D-06's
            per-code column and stated by the raising site, because the same code is conditional in
            some flows.
        detail_keys: Detail allowlist this class enforces; `D06_ERROR_DETAIL_KEYS` unless a
            subclass narrows it. It is a class attribute rather than a parameter so the boundary is
            a property of the error type, not of one raising site.
    """

    code: ErrorCode
    message: str
    details: ErrorDetails
    retryable: bool

    detail_keys: ClassVar[frozenset[str]] = D06_ERROR_DETAIL_KEYS

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: ErrorDetails | None = None,
        retryable: bool = False,
    ) -> None:
        """Build one typed engine failure with safe text and allowlisted details.

        Args:
            code: Closed error code the API will map to a status.
            message: Safe summary text; it must not quote payload, prompt, source or provider text.
            details: Optional structured facts; keys are checked against `detail_keys`.
            retryable: Whether the caller may retry the same request. Defaults to False because
                most failures are not transient.

        Raises:
            ValueError: If `message` is empty after trimming, a detail key is not allowlisted, or a
                detail value breaks the scalar rules. Each case is a programmer error at the raising
                site, not a domain outcome.
        """
        checked_message = message.strip()
        if not checked_message:
            raise ValueError("a roleward error needs a non-empty safe message")
        super().__init__(checked_message)
        self.code = code
        self.message = checked_message
        self.details = MappingProxyType(_checked_details(details or {}, self.detail_keys))
        self.retryable = retryable


class ValidationFailure(RolewardError):
    """Input or stored content does not satisfy its contract (`INVALID_DOCUMENT` and friends).

    The family covers every D-06 validation outcome: `INVALID_DOCUMENT` for a document that fails
    its strict model or an invariant, `UNKNOWN_REFERENCE` for a reference to something that does not
    exist and `AMBIGUOUS_ENTITY` for a reference that resolves to more than one record. CP9's two
    transport refusals belong here for the same reason, because a request can fail its contract
    before any document is parsed: `PAYLOAD_TOO_LARGE` (413) for a body past its byte cap and
    `UNSUPPORTED_MEDIA_TYPE` (415) for one declared as a type the route does not read. The relevant
    `field` travels in `details`; the offending value never does.
    """


class NotFoundFailure(RolewardError):
    """The record is unavailable in the caller's scope, or does not exist at all.

    The constructor takes no arguments on purpose. D-06 requires "not yours" and "does not exist" to
    be indistinguishable, so this failure carries no detail an observer could use as an existence
    oracle: every instance has the same class, code, message, empty details and `retryable=False`.
    A scope-filtered lookup that finds nothing raises it; it is never raised for a record the caller
    can see.
    """

    def __init__(self) -> None:
        """Build the one not-found failure a scope-filtered lookup can raise."""
        super().__init__(ErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE, details=None, retryable=False)


class PermissionFailure(RolewardError):
    """A caller may not perform this action, or has not authenticated at all.

    `ACCESS_DENIED` is reserved for policy denials that do not depend on a record existing (a closed
    journey, a disabled feature, a request whose CSRF token does not match) so it can never confirm
    that a foreign record exists. `UNAUTHENTICATED` reports that no valid session was presented;
    it maps to 401 and carries the generic sentence that never says whether an account exists, so it
    is the one code an unauthenticated client may receive for any credential problem.
    `POLICY_REJECTED` reports a request that the operation catalogue or a policy refuses, such as an
    unregistered operation name. `operation` is the detail key both cases use.
    """


class ConflictFailure(RolewardError):
    """A version or idempotency expectation no longer holds (`STALE_VERSION` and friends).

    `expected_version` and `actual_version` are the allowlisted facts a stale write reports; an
    idempotency conflict carries the operation and key context instead and no payload text. A caller
    that reloads and retries may succeed, which is why the raising site normally passes
    `retryable=True`.
    """


class ProviderFailure(RolewardError):
    """A model or source provider failed (`INVALID_MODEL_OUTPUT` and the unavailable codes).

    `INVALID_MODEL_OUTPUT` is not retryable: the bounded repair was already attempted. The
    unavailable codes are the transient members of the family and are raised with
    `retryable=True`. Provider messages never travel in `message`; adapters translate their own
    exceptions into this family first (D-06 rule 3).
    """


class BudgetFailure(RolewardError):
    """A declared budget was exhausted (`BUDGET_EXCEEDED`).

    Token, cost and time budgets share the code. The relevant `limit` and, for a time budget,
    `retry_after_seconds` travel in `details`; the usage that exhausted the budget travels as the
    `usage` detail.
    """
