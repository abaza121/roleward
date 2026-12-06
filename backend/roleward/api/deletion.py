"""The deletion wire documents and the seam the journey-delete route is served through.

I4.07 removes one journey and every derived row it owns in one transaction and writes a hashed
receipt. The card owns no route and is not bound to the application, so this module states what the
transport says on the wire and the protocol the mount card implements over storage. It defines no
route and mounts nothing, so importing it has no side effect and `create_app` still exposes no
deletion path. The one framework type it names is the request its accessor reads `app.state` from.

**The journey comes from the path and the scope, never from the body.** A body naming the journey it
deletes would be an authorisation bypass: the caller could send one journey's identifier while
acting under another. The request model therefore declares only the version the learner last saw and
the confirmation flag, and the journey is the one `journey_scope` bound from the session and the
path.

**A deletion is never accidental.** `confirmed` is `Literal[True]`: the request model refuses a
missing flag and a `false` one before any service is called, so no code path can execute an
unconfirmed deletion and believe it was confirmed. The confirmation is the second, explicit act
PRD US-17 requires beside the destructive verb; the transport cannot construct an unconfirmed
deletion at all.

**The receipt is the one value that survives.** `DeletionReceipt` counts rows per store family and
records the digest of its own contents, and the contract makes no private payload representable: it
has no field for a title, a response, a source excerpt, a locator or a learner address. The wire
therefore publishes the receipt unchanged; there is no second document to keep in step with it, and
nothing in a deletion answer can disclose what was deleted.

**The seam I4.09 extends, rather than a closed module.** Account deletion removes every journey of
one owner plus credentials and sessions, is named by no journey and is scoped to the owner alone. It
reuses everything this module states: the same confirmation model (an expected account version and
`confirmed: true`), the same router with the `/api/v1` prefix so its `/account` path joins the same
mounted surface, the same `DeletionConfirmationBody`, the same body bound and the same typed
refusals, and the same `DeletionResult` document because the receipt's own target says whether a
journey or an account was removed. I4.09 adds `delete_account` to this protocol and one route to
this router; it needs no second protocol, body reader or tag. `ACCOUNT_DELETION_PATH` and
`ACCOUNT_DELETION_OPERATION` name the route and operation, so the two cards cannot invent
different spellings of the same thing.
"""

from __future__ import annotations

from typing import Final, Literal, Protocol, cast, runtime_checkable

from fastapi import Request
from pydantic import field_validator

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.deletion import DeletionReceipt
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope

#: Name the composed deletion surface is stored under on `app.state`.
DELETION_SURFACE_ATTRIBUTE: Final[str] = "deletion_surface"

#: Safe text an application without a composed surface reports at start-up rather than per request.
MISSING_DELETION_SURFACE_MESSAGE: Final[str] = (
    "this application holds no deletion surface; the mount card composes the storage-backed "
    "implementation onto app.state before the deletion router is included"
)

#: Path the journey-delete route carries under the router's `/api/v1` prefix.
JOURNEY_DELETION_PATH: Final[str] = "/journeys/{journey_id}"

#: Path I4.09's account deletion will carry under the same router prefix and the same router.
#:
#: It is stated here, beside the journey path, because the two routes must stay one mounted surface:
#: X.10 includes this router once, and I4.09 adds its account route to it rather than creating a
#: second router the mount card would have to know about.
ACCOUNT_DELETION_PATH: Final[str] = "/account"

#: Registered operation name of the journey deletion the receipt is returned for.
JOURNEY_DELETION_OPERATION: Final[str] = "delete_journey"

#: Registered operation name I4.09 registers for account deletion.
ACCOUNT_DELETION_OPERATION: Final[str] = "delete_account"

#: Largest JSON body one deletion accepts, in bytes.
#:
#: A deletion request states one positive version and one flag, so 4 KiB covers the JSON envelope,
#: escaping and whitespace with room to spare while keeping the read bounded.
MAX_DELETION_BODY_BYTES: Final[int] = 4 * 1024


class DeletionConfirmationBody(StrictModel):
    """One confirmed deletion request: the version the learner saw and the confirmation flag.

    The model carries no journey, owner, account, run or replay-key member, so a caller cannot widen
    its own scope or choose which record is removed. I4.09's account deletion reuses this same model
    with the account version in the version field: the shape of a confirmed deletion is one shape,
    whichever target it removes.

    Attributes:
        expected_version: Version the learner last saw. A different stored version is
            `STALE_VERSION` with both versions and nothing is removed, so a journey that changed
            after the decision cannot be deleted by an earlier confirmation.
        confirmed: Always true. A missing flag and a `false` one are refused by this model before a
            service is called, so an unconfirmed deletion is not representable.
    """

    expected_version: RecordVersion
    confirmed: Literal[True]

    @field_validator("expected_version", mode="before")
    @classmethod
    def _version_is_an_integer(cls, value: object) -> object:
        """Refuse a boolean where a record version belongs.

        Args:
            value: Candidate version exactly as the request body carried it.

        Returns:
            The value unchanged, for the version field to validate.

        Raises:
            ValueError: If the value is a boolean, because `true` would otherwise be read as the
                expected version one.
        """
        if isinstance(value, bool):
            raise ValueError("a record version is a positive integer")
        return value


class DeletionResult(StrictModel):
    """The verified receipt one deletion returns, for a journey or for an account.

    One document serves both targets because the receipt itself says which one it removed:
    `DeletionReceipt.target` is `journey` or `account`, so a second document per target would only
    repeat that fact and risk disagreeing with it. I4.09's account deletion therefore answers this
    same document from its own route.

    Attributes:
        run_id: Operation run that committed the deletion.
        receipt: The receipt written in the same transaction, with one count per inventory family,
            the target and journey it removed, the instant it committed and the digest of exactly
            those values. It carries no private payload at all.
    """

    run_id: RunId
    receipt: DeletionReceipt


@runtime_checkable
class DeletionSurface(Protocol):
    """The deletion operation the transport calls (X.10 implements this over the deletion store).

    Every method takes the caller's `Scope` first and applies it inside the one write transaction it
    runs, so a journey belonging to another owner and one that never existed are the identical
    `NotFoundFailure`. No method takes a journey or a version from a caller value that the route
    has not already proved, and no method holds a transaction across an external call — a deletion
    makes none.

    Every refusal is a typed `RolewardError`, so the one central error mapper renders each status,
    and no route invents an envelope.
    """

    def delete_journey(self, scope: Scope, *, expected_version: RecordVersion) -> DeletionResult:
        """Delete one journey and its derived rows, then return the receipt it wrote.

        The implementation calls the engine's `roleward.engine.runtime.deletion.delete_journey` over
        the store the repository supplies and stamps the commit instant from its own clock, so the
        inventory, the expected-version guard, the single transaction and the self-describing
        receipt are the engine's own.

        Args:
            scope: Owner and journey authorisation. The journey is the scope's own and is required;
                an owner-scoped request is an account deletion and belongs to I4.09.
            expected_version: Version the learner last saw, compared with the stored journey version
                under the write lock.

        Returns:
            The verified receipt, with the deletion's run and one count per inventory family.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have. A foreign
                journey and a missing one raise the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` if the stored journey version is not the expected one;
                nothing is removed.
            ValidationFailure: `INVALID_DOCUMENT` if storage refused a row and rolled the
                transaction back, so no partial deletion is ever reported as success.
        """
        ...

    def delete_account(self, scope: Scope, *, expected_version: RecordVersion) -> DeletionResult:
        """Delete one account's journeys and retained data, then return the receipt it wrote.

        The implementation calls the engine's `roleward.engine.runtime.deletion.delete_account`
        over the store the repository supplies and stamps the commit instant from its own clock, so
        the inventory, the expected-version guard, the single transaction and the self-describing
        receipt are the engine's own.

        Args:
            scope: Owner authorisation. It must name no journey; the account is the session's owner
                and every journey of that owner is removed.
            expected_version: Account generation the caller last saw, compared with the value
                derived from the stored journeys under the write lock.

        Returns:
            The verified receipt, with the deletion's run and one count per account inventory
            family. The receipt's target is `account` and it names no journey.

        Raises:
            NotFoundFailure: If the scope names an account this application does not hold. A foreign
                account and a missing one raise the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` if the stored account generation is not the expected
                one; nothing is removed.
            ValidationFailure: `INVALID_DOCUMENT` if storage refused a row and rolled the
                transaction back, so no partial deletion is ever reported as success.
        """
        ...


def application_deletion_surface(request: Request) -> DeletionSurface:
    """Return the deletion surface the application was composed with.

    Args:
        request: Request being handled. X.10 stores the composed surface on `app.state` beside the
            engine, so no module-level surface exists and one process cannot serve two databases.

    Returns:
        The application's deletion surface. Reading the attribute opens no connection and writes
        nothing.

    Raises:
        RuntimeError: If the application holds no surface, which means the router was included by
            an application that did not compose one. That is a start-up defect reported as
            `INTERNAL`, not a learner outcome.

    Notes:
        The returned value is a `cast` rather than an `isinstance` check because `DeletionSurface`
        is a structural protocol: a runtime check would assert method names, not their contracts,
        and would still let a wrong implementation through. A test application installs its own
        implementation on the same attribute and this accessor serves it unchanged.
    """
    surface: object = getattr(request.app.state, DELETION_SURFACE_ATTRIBUTE, None)
    if surface is None:
        raise RuntimeError(MISSING_DELETION_SURFACE_MESSAGE)
    return cast("DeletionSurface", surface)


__all__ = [
    "ACCOUNT_DELETION_OPERATION",
    "ACCOUNT_DELETION_PATH",
    "DELETION_SURFACE_ATTRIBUTE",
    "DeletionConfirmationBody",
    "DeletionSurface",
    "JOURNEY_DELETION_OPERATION",
    "JOURNEY_DELETION_PATH",
    "DeletionResult",
    "MAX_DELETION_BODY_BYTES",
    "application_deletion_surface",
]
