"""Hard, journey-scoped deletion of one journey and every derived row it owns (I4.07; D-18).

`delete_journey` is the engine seam an application service or the API calls. It takes the
authenticated `Scope` first, so the journey being deleted is the scope's journey and never a value
from a payload, and it takes the version the learner was looking at, so a journey that changed after
the decision is refused instead of removed. It performs no I/O itself: the one transactional
implementation is a storage port, which X.10 and I4.09 supply.

What one deletion must leave behind
-----------------------------------
ADR-011's D-18 fixes the inventory. One transaction removes every journey-owned authoritative row
and every derived row built from it:

* `records` — every version of every record the journey owns, not just the current ones;
* `events`, `operation_runs` and `operation_run_checkpoints` — the journal and durable run state;
* `idempotency_keys` — the replay guards of the removed runs;
* `plan_documents`, `notebooks` and `lessons` — the derived documents and projections of the plan;
* `passages` and their `passage_fts` rows — the lexical index cannot outlive its sources;
* `projections` — every derived view, including the export cache;
* `spend_ledger` — the accounting rows of the removed runs;
* the `journeys` row itself.

The shared catalog (`canonical_entries`, `canonical_aliases`) and public or owner-scoped sources
are not journey-owned, so they stay byte for byte. A row whose `journey_id` is `NULL` is outside
this deletion even when its owner is the journey's owner, which is what "public sources stay"
means in a schema whose sources are ordinary `records` rows.

A receipt, never a payload
--------------------------
`DeletionReceipt` already types the one row that survives (plan §7.2; ADR-011 D-18): one count
per store table, the target, the journey identifier and the deletion instant. Its hash is computed
over exactly those values, so a later reader can prove the counts were not edited. This module does
not enumerate the hash or its payload again; it reuses `deletion_receipt_hash` and the contract's
`DeletionReceipt.build`, and it verifies the receipt an adapter returns before handing it on. The
receipt carries no title, payload, excerpt, locator or claim: it is scoped to the owner by the row
that stores it, and it is written after the journey row is gone.

The inventory vocabulary
------------------------
`JOURNEY_DELETION_TABLES` is the one ordered list of families a journey receipt counts. The
adapter measures each family and passes the counts through `receipt_counts`, which refuses a
missing or unexpected table and fixes the order. The receipt therefore states every family, even
one that held no row, in one deterministic order on every run.

Errors
------
A journey the caller's owner or scope cannot see raises the argument-less `NotFoundFailure`, so a
second actor deleting an existing journey identifier receives exactly the response an identifier
that never existed receives (D-06; T22). A stale expected version raises `ConflictFailure` with
`STALE_VERSION` and the two versions in its allowlisted details, and nothing is written. A storage
failure that rolls the transaction back is a `ValidationFailure`: no partial deletion is ever
reported as success.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Final, Protocol

from roleward.engine.contracts.deletion import (
    DeletionCount,
    DeletionReceipt,
    DeletionTarget,
    deletion_receipt_hash,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import ValidationFailure

#: One count per store family a journey deletion touches, in the order a receipt records them.
#:
#: The names are the stored table names, not record types: `records` covers every version of every
#: record type, so recording one count per record type would count the same table family twice.
#: `journeys` is last because it is the row removed after every row that references it.
JOURNEY_DELETION_TABLES: Final[tuple[str, ...]] = (
    "records",
    "events",
    "operation_runs",
    "operation_run_checkpoints",
    "idempotency_keys",
    "plan_documents",
    "notebooks",
    "lessons",
    "passages",
    "passage_fts",
    "projections",
    "spend_ledger",
    "journeys",
)

#: Safe text a receipt returned by an adapter that does not verify its own contents carries.
INVALID_RECEIPT_MESSAGE: Final[str] = (
    "the journey deletion receipt does not describe the deletion this scope requested, so it "
    "cannot be reported as evidence that the journey was removed"
)

#: The target a journey deletion receipt must state; account deletion is I4.09's own operation.
JOURNEY_DELETION_TARGET: Final[DeletionTarget] = DeletionTarget.JOURNEY


def receipt_counts(counts: Mapping[str, int]) -> tuple[DeletionCount, ...]:
    """Turn measured row counts into the receipt's ordered, complete count list.

    Args:
        counts: Rows removed per store family, keyed by the table names of
            `JOURNEY_DELETION_TABLES`. A family with no row is present with `0`, never omitted.

    Returns:
        One `DeletionCount` per family, in `JOURNEY_DELETION_TABLES` order, so two deletions that
        removed the same rows produce the same receipt bytes.

    Raises:
        ValueError: If a family is missing or a name is not in the inventory. Both are programmer
            errors in the adapter: a receipt that silently omits a family would understate what was
            removed.
    """
    inventory = frozenset(JOURNEY_DELETION_TABLES)
    missing = tuple(name for name in JOURNEY_DELETION_TABLES if name not in counts)
    unexpected = tuple(sorted(name for name in counts if name not in inventory))
    if missing or unexpected:
        raise ValueError(
            "a journey deletion receipt states every inventory table exactly once; missing "
            f"{missing!r}, unexpected {unexpected!r}"
        )
    return tuple(DeletionCount(table=name, rows=counts[name]) for name in JOURNEY_DELETION_TABLES)


class JourneyDeletionStore(Protocol):
    """The one transactional deletion seam (X.10 and I4.09 implement it over storage).

    The engine holds no SQL and no driver (ADR-001), so this protocol states only what the runtime
    needs: one method that checks the expected version inside its own write transaction, removes
    the inventory and writes the receipt. Every implementation must apply the caller's `Scope`
    inside every statement, must delete all or nothing, and must begin no transaction around an
    external call — the deletion makes none.
    """

    def delete_journey(
        self, scope: Scope, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeletionReceipt:
        """Delete one journey and its derived rows, then write its hashed receipt.

        Args:
            scope: Owner and journey authorisation. `scope.journey_id` is the journey removed and
                `scope.owner_id` the owner the receipt is scoped to; a foreign journey is invisible.
            expected_version: Journey version the caller last saw. It is compared with the stored
                `journeys.version` under the write lock, so a changed journey is refused.
            deleted_at: Commit instant supplied by the caller's clock; it must carry a timezone and
                is the instant the receipt records.

        Returns:
            The receipt written in the same transaction, with one count per inventory family and
            the hash of its own contents.

        Raises:
            ValueError: If `scope.journey_id` is `None`, `expected_version` is not positive or
                `deleted_at` is naive. All three are programmer errors, not domain outcomes.
            NotFoundFailure: If the scope names a journey this owner does not have. A foreign
                journey and a missing one raise the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` if the stored journey version is not
                `expected_version`; nothing is written.
            ValidationFailure: If the storage layer refuses a row and rolls the transaction back;
                the journey and all its data remain.
        """
        ...


def delete_journey(
    scope: Scope,
    expected_version: RecordVersion,
    *,
    store: JourneyDeletionStore,
    deleted_at: datetime,
) -> DeletionReceipt:
    """Delete one journey and its derived data through the supplied store.

    The journey comes from the authorisation scope and never from a payload (plan §5), so this
    function cannot be asked to delete one journey while acting under another. The caller supplies
    the commit instant and the store, which keeps the function a pure orchestration step: no clock,
    no identifier and no connection is created here.

    Args:
        scope: Owner and journey authorisation. It must name a journey; an owner-scoped request is
            an account deletion and belongs to I4.09's separate operation.
        expected_version: Version the learner last saw, compared with the stored journey version.
        store: Transactional deletion port, implemented by the SQLite adapter and by I4.09.
        deleted_at: Commit instant from the caller's clock; it must carry a timezone.

    Returns:
        The verified receipt the store wrote, with one count per inventory family and the hash of
        exactly those contents.

    Raises:
        ValueError: If the scope names no journey, `expected_version` is not positive, or
            `deleted_at` is naive.
        NotFoundFailure: If the scope names a journey this owner does not have. It is the same
            failure for a foreign journey and for one that never existed.
        ConflictFailure: `STALE_VERSION` if the stored journey version is not `expected_version`;
            the store writes nothing.
        ValidationFailure: If the store refused a row and rolled back, or returned a receipt that
            does not describe this requested deletion.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        raise ValueError(
            "a journey deletion needs a journey-scoped authorisation; an owner-scoped scope is an "
            "account deletion (I4.09), not this operation."
        )
    if expected_version < 1:
        raise ValueError("a journey version is positive; expected_version must be at least 1")
    if deleted_at.utcoffset() is None:
        raise ValueError(
            "deleted_at must carry a timezone; a naive instant would be stored as local time on "
            "one machine and UTC on another"
        )
    receipt = store.delete_journey(scope, expected_version, deleted_at=deleted_at)
    return _require_receipt(receipt, journey_id=journey_id, deleted_at=deleted_at)


def _require_receipt(
    receipt: DeletionReceipt, *, journey_id: str, deleted_at: datetime
) -> DeletionReceipt:
    """Prove a returned receipt describes exactly the deletion this call requested.

    Args:
        receipt: Receipt the store returned after committing the deletion.
        journey_id: Journey identifier taken from the authorisation scope.
        deleted_at: Commit instant the caller supplied.

    Returns:
        The receipt unchanged, so the caller receives the value the store wrote.

    Raises:
        ValidationFailure: If the target is not a journey, the receipt names another journey, its
            count list is not the full inventory in order, its instant is not the commit instant,
            or its hash no longer describes its contents. Each case is an adapter defect that must
            not be reported as a successful deletion.
    """
    if (
        receipt.target is not JOURNEY_DELETION_TARGET
        or receipt.journey_id != journey_id
        or tuple(count.table for count in receipt.counts) != JOURNEY_DELETION_TABLES
        or receipt.deleted_at != deleted_at
        or receipt.receipt_hash
        != deletion_receipt_hash(
            target=receipt.target,
            journey_id=receipt.journey_id,
            counts=receipt.counts,
            deleted_at=receipt.deleted_at,
        )
    ):
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_RECEIPT_MESSAGE,
            details={"field": "deletion_receipt"},
        )
    return receipt
