"""Hard journey- and account-scoped deletion of owned rows (I4.07 and I4.09; D-18/D-22).

`delete_journey` is the engine seam an application service or the API calls. It takes the
authenticated `Scope` first, so the journey being deleted is the scope's journey and never a value
from a payload, and it takes the version the learner was looking at, so a journey that changed after
the decision is refused instead of removed. It performs no I/O itself: the one transactional
implementation is a storage port, which X.10 and I4.09 supply.

`delete_account` is the owner-scoped sibling: it removes every journey of the authenticated owner
and each journey's derived inventory, then the credential, the sessions and the retained receipts,
and writes one hashed account receipt. An account deletion names no journey, so an owner scope is
required and a journey-scoped request is refused before storage is called.

What one deletion must leave behind
-----------------------------------
ADR-011's D-18 fixes the inventory. One transaction removes every journey-owned authoritative row
and every derived row built from it:

* `records` — every version of every record the journey owns, not just the current ones;
* `events`, `operation_runs` and `operation_run_checkpoints` — the journal and durable run state;
* `idempotency_keys` — the replay guards of the removed runs;
* `plan_documents`, `notebooks` and `lessons` — the derived documents and projections of the plan;
* `passages` and their `passage_fts` rows — the lexical index cannot outlive its sources;
* `projections` — every derived view, including the export cache and the goal layer's `skill_path`,
  `path_progress` and `goal_gap` rows;
* `goals` — every version of the journey's own goal, which is journey data;
* `spend_ledger` — the accounting rows of the removed runs;
* the `journeys` row itself.

The owner-scoped skill profile is deliberately **not** on that list. ADR-014 §3 makes the profile
the learner's one durable onboarding record, so it outlives a journey: a journey deletion leaves it
and only an account deletion removes it.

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
    DeleteSourceResult,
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
#: The order is the one the data inventory states: journey-scoped families first, with the row each
#: one references ahead of the row that references it, and the `goals` family beside the other
#: journey-owned documents it belongs with. The names are the stored table names, not record types:
#: `records` covers every version of every record type, so recording one count per record type would
#: count the same table family twice. `journeys` is last because it is the row removed after every
#: row that references it.
#:
#: `skill_profiles` is absent on purpose and must stay absent: a profile is owner-scoped (ADR-014
#: §3), so it is not journey data, is never counted by a journey receipt and never removed with a
#: journey. An account receipt states it instead.
JOURNEY_DELETION_TABLES: Final[tuple[str, ...]] = (
    "records",
    "events",
    "operation_runs",
    "operation_run_checkpoints",
    "idempotency_keys",
    "plan_documents",
    "notebooks",
    "lessons",
    "goals",
    "passages",
    "passage_fts",
    "projections",
    "spend_ledger",
    "journeys",
)

#: One count per store family an account deletion removes, in the order a receipt records them.
#:
#: It is the journey inventory followed by the account-owned families: the credential row, every
#: session row, the receipts written before this deletion and finally the owner-scoped skill
#: profile, the one family only an account deletion reaches. Owner-scoped families come last because
#: they are not journey data and a journey receipt never states them. `owners` is deliberately
#: absent: the principal anchor stays so the account receipt written in the same transaction remains
#: readable and scoped to the owner it describes (see `delete_account`).
ACCOUNT_DELETION_TABLES: Final[tuple[str, ...]] = (
    *JOURNEY_DELETION_TABLES,
    "accounts",
    "sessions",
    "deletion_receipts",
    "skill_profiles",
)

#: Safe text a receipt returned by an adapter that does not verify its own contents carries.
INVALID_RECEIPT_MESSAGE: Final[str] = (
    "the journey deletion receipt does not describe the deletion this scope requested, so it "
    "cannot be reported as evidence that the journey was removed"
)

#: Safe text an account receipt that does not describe the requested deletion carries.
INVALID_ACCOUNT_RECEIPT_MESSAGE: Final[str] = (
    "the account deletion receipt does not describe the deletion this scope requested, so it "
    "cannot be reported as evidence that the account was removed"
)

#: The target a journey deletion receipt must state; account deletion is I4.09's own operation.
JOURNEY_DELETION_TARGET: Final[DeletionTarget] = DeletionTarget.JOURNEY

#: The target an account deletion receipt must state.
ACCOUNT_DELETION_TARGET: Final[DeletionTarget] = DeletionTarget.ACCOUNT

#: Safe text a source receipt that does not describe the requested deletion carries.
#:
#: It names the field that disagreed and no row value, so a refusal never restates the source
#: identifier or an identifier the caller did not send.
INVALID_SOURCE_RECEIPT_MESSAGE: Final[str] = (
    "the source deletion result does not describe the deletion this scope requested, so it cannot "
    "be reported as evidence that the source was removed"
)


def receipt_counts(counts: Mapping[str, int]) -> tuple[DeletionCount, ...]:
    """Turn measured journey row counts into the receipt's ordered, complete count list.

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
    return _ordered_counts(counts, inventory=JOURNEY_DELETION_TABLES, operation="journey")


def account_receipt_counts(counts: Mapping[str, int]) -> tuple[DeletionCount, ...]:
    """Turn measured account row counts into the receipt's ordered, complete count list.

    Args:
        counts: Rows removed per store family, keyed by the table names of
            `ACCOUNT_DELETION_TABLES`. A family with no row is present with `0`, never omitted.

    Returns:
        One `DeletionCount` per family, in `ACCOUNT_DELETION_TABLES` order, so two account
        deletions that removed the same rows produce the same receipt bytes.

    Raises:
        ValueError: If a family is missing or a name is not in the inventory. A receipt that
            silently omits a family would understate what was removed.
    """
    return _ordered_counts(counts, inventory=ACCOUNT_DELETION_TABLES, operation="account")


def _ordered_counts(
    counts: Mapping[str, int], *, inventory: tuple[str, ...], operation: str
) -> tuple[DeletionCount, ...]:
    """Order the measured families of one deletion inventory and refuse an incomplete list.

    Args:
        counts: Rows removed per stored table name.
        inventory: The one ordered family list this deletion states.
        operation: Operation name a programming error names, `journey` or `account`.

    Returns:
        One `DeletionCount` per inventory family, in inventory order.

    Raises:
        ValueError: If a family is missing or a name is not in the inventory.
    """
    known = frozenset(inventory)
    missing = tuple(name for name in inventory if name not in counts)
    unexpected = tuple(sorted(name for name in counts if name not in known))
    if missing or unexpected:
        raise ValueError(
            f"a {operation} deletion receipt states every inventory table exactly once; missing "
            f"{missing!r}, unexpected {unexpected!r}"
        )
    return tuple(DeletionCount(table=name, rows=counts[name]) for name in inventory)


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


class AccountDeletionStore(Protocol):
    """The one transactional account-deletion seam (I4.09 implements it over storage).

    One method checks the expected account version inside its own write transaction, removes every
    journey of the owner with the full journey inventory, the credential, the sessions and the
    receipts written before it, and writes one account receipt. Every implementation must apply the
    caller's `Scope` inside every statement, must delete all or nothing, and must begin no
    transaction around an external call — the deletion makes none.
    """

    def delete_account(
        self, scope: Scope, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeletionReceipt:
        """Delete one account's owned data, then write its hashed account receipt.

        Args:
            scope: Owner authorisation. `scope.journey_id` is `None`: an account deletion names no
                journey and removes every journey of this owner.
            expected_version: Account generation the caller last saw. It is compared with the value
                derived from the stored journeys under the write lock, so a changed account is
                refused.
            deleted_at: Commit instant supplied by the caller's clock; it must carry a timezone and
                is the instant the receipt records.

        Returns:
            The account receipt written in the same transaction, with one count per account
            inventory family and the hash of its own contents.

        Raises:
            ValueError: If the scope names a journey, `expected_version` is not positive or
                `deleted_at` is naive. All three are programmer errors, not domain outcomes.
            NotFoundFailure: If the scope names an account this application does not hold. A
                foreign account and a missing one raise the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` if the stored account generation is not
                `expected_version`; nothing is written.
            ValidationFailure: If the storage layer refuses a row and rolls the transaction back;
                the account and all its data remain.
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


def delete_account(
    scope: Scope,
    expected_version: RecordVersion,
    *,
    store: AccountDeletionStore,
    deleted_at: datetime,
) -> DeletionReceipt:
    """Delete one account's journeys and retained data through the supplied store.

    The account comes from the authorisation scope and never from a payload, so this function cannot
    be asked to delete one account while acting under another. `owners` is deliberately not part of
    the transaction: the principal anchor remains to scope the account receipt this deletion writes,
    while the credential row, every session and every journey-scoped row are removed.

    Args:
        scope: Owner authorisation. It must name no journey; a journey-scoped request is the
            separate `delete_journey` operation.
        expected_version: Account generation the caller last saw, compared with the value derived
            from the owner's stored journeys under the write lock.
        store: Transactional account-deletion port, implemented by the SQLite adapter.
        deleted_at: Commit instant from the caller's clock; it must carry a timezone.

    Returns:
        The verified account receipt the store wrote, with one count per inventory family and the
        hash of exactly those contents.

    Raises:
        ValueError: If the scope names a journey, `expected_version` is not positive, or
            `deleted_at` is naive.
        NotFoundFailure: If the scope names an account this application does not hold. A foreign
            account and one that never existed raise the identical argument-less failure.
        ConflictFailure: `STALE_VERSION` if the stored account generation is not
            `expected_version`; the store writes nothing.
        ValidationFailure: If the store refused a row and rolled back, or returned a receipt that
            does not describe this requested deletion.
    """
    if scope.journey_id is not None:
        raise ValueError(
            "an account deletion needs an owner-scoped authorisation; a journey-scoped scope is "
            "delete_journey (I4.07), not this operation."
        )
    if expected_version < 1:
        raise ValueError("an account version is positive; expected_version must be at least 1")
    if deleted_at.utcoffset() is None:
        raise ValueError(
            "deleted_at must carry a timezone; a naive instant would be stored as local time on "
            "one machine and UTC on another"
        )
    receipt = store.delete_account(scope, expected_version, deleted_at=deleted_at)
    return _require_account_receipt(receipt, deleted_at=deleted_at)


class SourceDeletionStore(Protocol):
    """The one transactional source-deletion seam (B5.04 implements it over storage).

    The engine holds no SQL and no driver (ADR-001), so this protocol states only what the runtime
    needs: one method that checks the expected version inside its own write transaction, removes the
    source payload with its passages and its lexical index rows, and returns a content-free receipt.

    Every implementation must apply the caller's `Scope` inside every statement, must delete all or
    nothing, and must begin no transaction around an external call — a source deletion makes none.
    It removes retrieval material and no evidence: an attempt, an evaluation, an observation and a
    projection are outside this inventory.
    """

    def delete_source(
        self, scope: Scope, source_id: str, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeleteSourceResult:
        """Remove one source's payload, passages and index rows, then answer its receipt.

        Args:
            scope: Owner and journey authorisation. `scope.journey_id` is required and every
                statement filters on it, so a source of another journey is invisible.
            source_id: `source:<uuid7>` identifier of the captured source to remove.
            expected_version: Version the learner last read. It is compared with the stored
                `records.version` under the write lock, so a changed source is refused.
            deleted_at: Commit instant supplied by the caller's clock; it must carry a timezone and
                is the instant the receipt records.

        Returns:
            The content-free receipt written by the one transaction, with the echoed identifier and
            the passage and record counts it removed.

        Raises:
            ValueError: If `scope.journey_id` is `None`, `expected_version` is not positive or
                `deleted_at` is naive. All three are programmer errors, not domain outcomes.
            NotFoundFailure: If the scope does not hold that source. A foreign source, a source of
                another journey and an unknown identifier raise the identical argument-less
                failure.
            ConflictFailure: `STALE_VERSION` if the stored source version is not
                `expected_version`; nothing is written.
            ValidationFailure: If storage refused a row and rolled the transaction back; the source,
                its passages and their index rows all remain.
        """
        ...


def delete_source(
    scope: Scope,
    source_id: str,
    expected_version: RecordVersion,
    *,
    store: SourceDeletionStore,
    deleted_at: datetime,
) -> DeleteSourceResult:
    """Remove one source's retrieval material through the supplied store.

    The journey comes from the authorisation scope and never from a payload, so this function cannot
    be asked to delete a source of one journey while acting under another. The caller supplies the
    commit instant and the store, which keeps the function a pure orchestration step: no clock, no
    identifier, no connection and no SQL is created here.

    The result is a receipt rather than a document of the removed content. A source deletion cannot
    return the text it removed, because that would publish exactly what the deletion was asked to
    take away, and historical citations become honestly unavailable instead of silently broken.

    Args:
        scope: Owner and journey authorisation. It must name a journey; an owner-scoped request has
            no single source to address.
        source_id: `source:<uuid7>` identifier of the captured source to remove.
        expected_version: Version the learner last saw, compared with the stored source version.
        store: Transactional source-deletion port, implemented by the SQLite deletion adapter.
        deleted_at: Commit instant from the caller's clock; it must carry a timezone.

    Returns:
        The content-free receipt the store wrote, with the echoed identifier, the removed passage
        and record counts and `citations_available=False`.

    Raises:
        ValueError: If the scope names no journey, `expected_version` is not positive, or
            `deleted_at` is naive.
        NotFoundFailure: If the scope does not hold that source. It is the same failure for a source
            of another journey and for one that never existed.
        ConflictFailure: `STALE_VERSION` if the stored source version is not `expected_version`;
            the store writes nothing.
        ValidationFailure: If the store refused a row and rolled back, or returned a receipt that
            does not describe this requested deletion.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        raise ValueError(
            "a source deletion needs a journey-scoped authorisation; a source belongs to one "
            "journey and an owner-scoped scope names no source to remove."
        )
    if expected_version < 1:
        raise ValueError("a source version is positive; expected_version must be at least 1")
    if deleted_at.utcoffset() is None:
        raise ValueError(
            "deleted_at must carry a timezone; a naive instant would be stored as local time on "
            "one machine and UTC on another"
        )
    receipt = store.delete_source(scope, source_id, expected_version, deleted_at=deleted_at)
    return _require_source_receipt(receipt, source_id=source_id, deleted_at=deleted_at)


def _require_source_receipt(
    receipt: DeleteSourceResult, *, source_id: str, deleted_at: datetime
) -> DeleteSourceResult:
    """Prove a returned receipt describes exactly the source deletion this call requested.

    Args:
        receipt: Receipt the store returned after committing the deletion.
        source_id: Identifier taken from the caller's request.
        deleted_at: Commit instant the caller supplied.

    Returns:
        The receipt unchanged, so the caller receives the value the store wrote.

    Raises:
        ValidationFailure: If the receipt names another source, claims citations are still
            available, or records another instant. Each case is an adapter defect that must not be
            reported as a successful deletion.
    """
    if (
        receipt.source_id != source_id
        or receipt.citations_available is not False
        or receipt.deleted_at != deleted_at
    ):
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_SOURCE_RECEIPT_MESSAGE,
            details={"field": "delete_source_result"},
        )
    return receipt


def _require_account_receipt(receipt: DeletionReceipt, *, deleted_at: datetime) -> DeletionReceipt:
    """Prove a returned receipt describes exactly the account deletion this call requested.

    Args:
        receipt: Receipt the store returned after committing the deletion.
        deleted_at: Commit instant the caller supplied.

    Returns:
        The receipt unchanged, so the caller receives the value the store wrote.

    Raises:
        ValidationFailure: If the target is not an account, the receipt names a journey, its count
            list is not the full inventory in order, its instant is not the commit instant, or its
            hash no longer describes its contents. Each case is an adapter defect that must not be
            reported as a successful deletion.
    """
    if (
        receipt.target is not ACCOUNT_DELETION_TARGET
        or receipt.journey_id is not None
        or tuple(count.table for count in receipt.counts) != ACCOUNT_DELETION_TABLES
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
            INVALID_ACCOUNT_RECEIPT_MESSAGE,
            details={"field": "deletion_receipt"},
        )
    return receipt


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
